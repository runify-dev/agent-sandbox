#!/usr/bin/env python3
"""webfetch：用 crawl4ai（无界面 Chromium）打开网页，去掉导航、广告等，正文转成 Markdown。

用法：
    webfetch https://example.com/article              # 正文打印出来（太长会截断，并提示全文存在哪）
    webfetch URL1 URL2 URL3                           # 一次读几篇，并发打开
    webfetch URL -o article.md                        # 全文存成文件（只打印开头）
    webfetch URL --full                               # 不过滤，整页转 Markdown（正文被误删时用）
    webfetch URL --selector "article"                 # 只要这个 CSS 选择器里的内容
    webfetch URL --wait-for ".comment-list"           # 等这个元素出现再取（内容是脚本加载出来的）
    webfetch URL --links                              # 同时列出页面里的链接（顺着往下读时用）
    webfetch URL --json                               # 输出 JSON，给脚本用

页面里的脚本会执行，所以动态加载的网页也能读。读 PDF、Word 等文件请用 curl 下载后交给对应技能。
沙箱通过白名单代理上网：网站不在白名单里会直接报出来，这时告诉用户需要管理员放行或由用户批准这个域名，不要反复重试。
退出码：0 全部成功；1 全部失败；2 部分失败；4 有网站被白名单拦下（同时有其他失败时也是 4）。
"""
import argparse
import asyncio
import json
import os
import re
import sys
from urllib.parse import urlparse

DEFAULT_MAX_CHARS = 12000


def proxy_from_env():
    """白名单代理的地址。Chromium 不读 HTTPS_PROXY 环境变量，要显式传给浏览器"""
    for k in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        if os.environ.get(k):
            return os.environ[k]
    return ""


def egress_reason(url):
    """页面打不开时问一下白名单代理具体原因。返回 (是否被白名单拦下, 说明)，代理没说什么时说明为空。

    代理的错误：HTTPS 写在 CONNECT 响应的状态行里（sandbox egress denied [50001]: ...），
    普通 HTTP 是 JSON，都带 X-Sandbox-Code 头。denied 是白名单拦截，error 是连不上目标（50004）等
    """
    proxy = proxy_from_env()
    if not proxy or not url.startswith(("http://", "https://")):
        return False, ""
    import httpx
    text = ""
    try:
        # 用 GET 不用 HEAD：普通 HTTP 的说明在响应体里，HEAD 没有响应体。只有代理的错误响应才读响应体
        with httpx.Client(proxy=proxy, timeout=10, follow_redirects=False) as c, c.stream("GET", url) as r:
            if r.headers.get("X-Sandbox-Code"):
                try:
                    r.read()
                    text = r.json().get("message", "")
                except ValueError:
                    pass
    except httpx.ProxyError as e:
        text = str(e)
    except Exception:
        return False, ""
    m = re.search(r"sandbox egress (denied|error) \[(\d+)\]: ([^\r\n]+)", text)
    if not m:
        return False, ""
    return m.group(1) == "denied", f"[{m.group(2)}] {m.group(3)}"


# Chromium 常见的网络错误，换成能看懂的说明
NET_ERRORS = {
    "ERR_NAME_NOT_RESOLVED": "域名解析失败：网址写错了，或者这个网站不存在",
    "ERR_CONNECTION_REFUSED": "对方拒绝连接：网站没有在这个端口提供服务",
    "ERR_CONNECTION_TIMED_OUT": "连接超时：网站没有响应",
    "ERR_TIMED_OUT": "连接超时：网站没有响应",
    "ERR_CONNECTION_RESET": "连接被重置：网站或中间网络断开了连接",
    "ERR_CONNECTION_CLOSED": "连接被关闭",
    "ERR_TUNNEL_CONNECTION_FAILED": "代理没能连到这个网站",
    "ERR_PROXY_CONNECTION_FAILED": "连不上沙箱的出网代理",
    "ERR_SSL_PROTOCOL_ERROR": "HTTPS 握手失败",
    "ERR_TOO_MANY_REDIRECTS": "重定向次数太多",
    "ERR_ABORTED": "页面加载被中断（可能是文件下载链接，PDF 等请用 curl 下载）",
}


def describe_error(msg):
    msg = msg or ""
    m = re.search(r"net::(ERR_[A-Z_]+)", msg)
    if m:
        code = m.group(1)
        if code.startswith("ERR_CERT_"):
            return f"网站的 HTTPS 证书有问题（{code}）"
        return f"{NET_ERRORS.get(code, '网络错误')}（{code}）"
    if re.search(r"Timeout \d+ms exceeded|timed? ?out", msg, re.I):
        return "页面加载超时：网站太慢，可以加大 --timeout 再试一次"
    lines = [l.strip() for l in msg.splitlines() if l.strip() and not l.strip().startswith(("Unexpected error in", "Code context", "File "))]
    return (lines[0] if lines else "打开失败")[:300]


def build_configs(a):
    from crawl4ai import BrowserConfig, CacheMode, CrawlerRunConfig
    from crawl4ai.content_filter_strategy import PruningContentFilterLXML
    from crawl4ai.markdown_generation_strategy import DefaultMarkdownGenerator

    browser = dict(headless=True, verbose=False, viewport_width=1280, viewport_height=900,
                   extra_args=["--disable-dev-shm-usage"])
    proxy = proxy_from_env()
    if proxy:
        browser["proxy_config"] = {"server": proxy}
    md = DefaultMarkdownGenerator(
        content_filter=None if a.full else PruningContentFilterLXML(threshold=0.45, threshold_type="dynamic"),
        options={"ignore_images": True, "body_width": 0},
    )
    run = dict(
        cache_mode=CacheMode.BYPASS,
        markdown_generator=md,
        page_timeout=a.timeout * 1000,
        remove_overlay_elements=True,
        excluded_tags=["nav", "footer", "aside", "form", "script", "style", "noscript"] if not a.full else [],
        verbose=False,
    )
    if a.selector:
        run["css_selector"] = a.selector
    if a.wait_for:
        run["wait_for"] = "css:" + a.wait_for
    return BrowserConfig(**browser), CrawlerRunConfig(**run)


async def crawl(urls, a):
    from crawl4ai import AsyncWebCrawler

    browser_cfg, run_cfg = build_configs(a)
    async with AsyncWebCrawler(config=browser_cfg) as crawler:
        if len(urls) == 1:
            return [await crawler.arun(urls[0], config=run_cfg)]
        return await crawler.arun_many(urls, config=run_cfg)


def pick_markdown(r, full):
    m = r.markdown
    if m is None:
        return ""
    # crawl4ai 的结果对象本身是 str 的子类（值是整页 Markdown），所以先看有没有 raw_markdown 属性
    if not hasattr(m, "raw_markdown"):
        return clean(str(m))
    text = "" if full else (m.fit_markdown or "")
    # 过滤后几乎没剩东西（列表页、表格页常这样）时退回整页
    if len(text.strip()) < 200:
        text = m.raw_markdown or text
    return clean(text)


def clean(text):
    """去掉对阅读没用的链接：javascript: 链接只留文字，没有文字的链接整个删掉"""
    text = re.sub(r"\[([^\]\n]*)\]\(javascript:(?:\\.|[^)\\\n])*\)", r"\1", text)  # 链接里的括号转义成了 \( \)
    text = re.sub(r"\[\s*\]\([^)\n]*\)", "", text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def normalize(url):
    if "://" in url or url.startswith("raw:"):
        return url
    if os.path.exists(url):
        return "file://" + os.path.abspath(url)
    return "https://" + url


def main():
    ap = argparse.ArgumentParser(prog="webfetch", description="打开网页，正文转成 Markdown（crawl4ai + 无界面 Chromium）")
    ap.add_argument("urls", nargs="+", metavar="URL", help="网址，可以一次给多个；也可以是本地 HTML 文件")
    ap.add_argument("-o", "--output", help="把全文存到这个文件（只有一个网址时）；多个网址时用 -d")
    ap.add_argument("-d", "--dir", help="把每篇全文存到这个目录，文件名按网址生成")
    ap.add_argument("--max-chars", type=int, default=DEFAULT_MAX_CHARS,
                    help=f"每篇最多打印多少字符，默认 {DEFAULT_MAX_CHARS}；0 表示不限制")
    ap.add_argument("--full", action="store_true", help="不过滤，整页转 Markdown")
    ap.add_argument("--selector", help="只取这个 CSS 选择器里的内容")
    ap.add_argument("--wait-for", help="等这个 CSS 选择器的元素出现再取内容")
    ap.add_argument("--links", action="store_true", help="同时列出页面里的链接")
    ap.add_argument("--timeout", type=int, default=30, help="每个页面的超时秒数，默认 30")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    a = ap.parse_args()
    if a.output and len(a.urls) > 1:
        ap.error("多个网址时用 -d 目录，不能用 -o")

    urls = [normalize(u) for u in a.urls]
    os.environ.setdefault("CRAWL4_AI_BASE_DIRECTORY", os.path.join(os.environ.get("HOME", "/tmp"), ".crawl4ai"))
    os.environ.setdefault("CRAWL4AI_NO_CLOUD_NOTICE", "1")  # 不打印 crawl4ai 云服务的广告横幅
    # Playwright 的 Node 驱动看到 HTTP_PROXY 会打印 "EnvHttpProxyAgent is experimental" 警告，对读网页没有意义
    os.environ.setdefault("NODE_NO_WARNINGS", "1")
    results = asyncio.run(crawl(urls, a))
    by_url = {}
    for r in results:
        by_url.setdefault(r.url, r)

    out, n_fail, n_denied = [], 0, 0
    for u in urls:
        r = by_url.get(u) or next((x for x in results if getattr(x, "url", None) == u), None)
        item = {"url": u, "ok": False}
        if r is None:
            item["error"] = "没有返回结果"
        elif not r.success or (r.status_code or 200) >= 400:
            item["error"] = f"HTTP {r.status_code}" if r.success else describe_error(r.error_message)
            item["status"] = r.status_code
            denied, reason = egress_reason(u)
            if denied:
                item["error"] = "被沙箱白名单拦下：" + reason
                item["egress_denied"] = urlparse(u).hostname
            elif reason:
                item["error"] += "；代理的说明：" + reason
        else:
            text = pick_markdown(r, a.full)
            item.update(ok=True, status=r.status_code, final_url=r.redirected_url or u,
                        title=((r.metadata or {}).get("title") or "").strip(), markdown=text)
            if a.links:
                links = r.links or {}
                item["links"] = [{"text": (l.get("text") or "").strip()[:80], "href": l.get("href")}
                                 for kind in ("internal", "external") for l in links.get(kind, []) if l.get("href")]
        if not item["ok"]:
            n_fail += 1
            n_denied += "egress_denied" in item
        out.append(item)

    for it in out:
        if not it["ok"] or not (a.output or a.dir):
            continue
        path = a.output or os.path.join(a.dir, slug(it["url"]) + ".md")
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(f"# {it['title']}\n\n来源：{it['final_url']}\n\n{it['markdown']}\n")
        it["saved_to"] = path

    if a.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        for i, it in enumerate(out):
            if i:
                print("\n" + "=" * 80 + "\n")
            print_item(it, a.max_chars)

    if n_denied:
        sys.exit(4)
    sys.exit(0 if n_fail == 0 else (1 if n_fail == len(out) else 2))


def slug(url):
    p = urlparse(url)
    s = re.sub(r"[^\w.-]+", "_", (p.netloc + p.path).strip("/"))[:120].strip("_")
    return s or "page"


def print_item(it, max_chars):
    if not it["ok"]:
        print(f"打开失败：{it['url']}\n  {it['error']}")
        if it.get("egress_denied"):
            print(f"  需要管理员把 {it['egress_denied']} 加进白名单，或由用户批准访问这个网站；不要重试")
        return
    print(f"# {it['title'] or '(无标题)'}")
    print(f"来源：{it['final_url']}")
    text = it["markdown"]
    print(f"长度：{len(text)} 字符" + (f"，全文已存到 {it['saved_to']}" if it.get("saved_to") else ""))
    print()
    if max_chars and len(text) > max_chars:
        print(text[:max_chars])
        hint = f"全文见 {it['saved_to']}" if it.get("saved_to") else "要全文请加 -o 存成文件再分段读"
        print(f"\n……（只显示了前 {max_chars} 字符，共 {len(text)} 字符；{hint}）")
    elif not text:
        print("（页面上没有取到文字：可能是内容靠脚本加载，试试 --wait-for；或者是图片 / 视频页面）")
    else:
        print(text)
    if it.get("links"):
        print(f"\n## 页面链接（{len(it['links'])} 个，最多列 60 个）")
        for l in it["links"][:60]:
            print(f"- [{l['text'] or '链接'}]({l['href']})")


if __name__ == "__main__":
    main()
