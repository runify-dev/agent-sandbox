#!/usr/bin/env python3
"""websearch：用部署在沙箱服务旁边的 SearXNG 搜索网页，不需要任何搜索 API 的 key。

用法：
    websearch "沪深300 2026年 走势"                    # 默认 10 条
    websearch "python 3.14 release notes" -n 5 --lang en
    websearch "新能源汽车 补贴 政策" --time month      # 只要最近一个月的
    websearch "装修 合同 范本" --site gov.cn           # 只搜某个网站
    websearch "大模型 评测" --page 2                   # 第二页
    websearch "..." --json                             # 输出 JSON，给脚本用

搜到的只是标题、网址和摘要。要读正文，用 webfetch 打开网址。

SearXNG 的地址：环境变量 SEARXNG_URL；没有时从 SANDBOX_TCP_FORWARDS 里找转发到 searxng 的端口
（docker-compose 默认配了 8888=searxng:8080，沙箱里就是 http://sandbox-egress-proxy:8888）。
退出码：0 有结果；1 搜索服务不可用或出错；3 没有搜到结果。
"""
import argparse
import json
import os
import sys
import textwrap

TIME_RANGES = ("day", "week", "month", "year")


def searxng_url():
    url = os.environ.get("SEARXNG_URL", "").strip()
    if url:
        return url.rstrip("/")
    # 沙箱服务注入的转发提示，形如 sandbox-egress-proxy:8888->searxng:8080,sandbox-egress-proxy:5432->10.0.0.8:5432
    for hint in os.environ.get("SANDBOX_TCP_FORWARDS", "").split(","):
        listen, _, target = hint.strip().partition("->")
        if target.split(":")[0].lower() in ("searxng", "searx") and listen:
            return "http://" + listen
    return ""


def fail(msg, code=1):
    print(f"websearch: {msg}", file=sys.stderr)
    sys.exit(code)


def search(base, a):
    import httpx

    q = a.query
    if a.site:
        q += f" site:{a.site}"
    params = {"q": q, "format": "json", "pageno": a.page, "safesearch": 0}
    if a.lang:
        params["language"] = a.lang
    if a.time:
        params["time_range"] = a.time
    if a.engines:
        params["engines"] = a.engines
    # trust_env=False：SearXNG 是 TCP 转发过来的内网地址，不能走白名单代理（代理会拒绝内网地址）
    try:
        with httpx.Client(trust_env=False, timeout=a.timeout) as c:
            r = c.get(base + "/search", params=params, headers={"Accept": "application/json"})
    except (httpx.ConnectError, httpx.RemoteProtocolError, httpx.ReadError) as e:
        # TCP 转发先接受连接再去连 SearXNG，连不上时直接断开：沙箱这边看到的是"服务端断开"而不是"拒绝连接"
        fail(f"连不上搜索服务 {base}（{e or type(e).__name__}）。SearXNG 可能没有启动，请让管理员检查 docker compose 里的 searxng 服务")
    except httpx.TimeoutException:
        fail(f"搜索服务 {base} 超时（{a.timeout} 秒），稍后再试，或减少 --engines")
    except httpx.HTTPError as e:
        fail(f"请求搜索服务失败：{e}")
    if r.status_code == 403:
        fail("搜索服务拒绝了 JSON 请求：SearXNG 的 settings.yml 里 search.formats 要包含 json")
    if r.status_code == 429:
        fail("搜索服务限流了（429）：SearXNG 的 server.limiter 要关掉，或者稍后再试")
    if r.status_code != 200:
        fail(f"搜索服务返回 HTTP {r.status_code}：{r.text[:200]}")
    try:
        return r.json()
    except ValueError:
        fail(f"搜索服务返回的不是 JSON：{r.text[:200]}")


def main():
    ap = argparse.ArgumentParser(prog="websearch", description="用 SearXNG 搜索网页（不需要 API key），返回标题、网址和摘要")
    ap.add_argument("query", help="搜索词")
    ap.add_argument("-n", "--num", type=int, default=10, help="最多返回几条，默认 10")
    ap.add_argument("--lang", help="结果语言，如 zh-CN、en，默认由搜索引擎决定")
    ap.add_argument("--time", choices=TIME_RANGES, help="只要最近一天 / 一周 / 一月 / 一年的结果")
    ap.add_argument("--site", help="只搜这个网站，如 gov.cn、github.com")
    ap.add_argument("--engines", help="指定搜索引擎，逗号分隔，如 bing,baidu（默认用 SearXNG 里启用的全部）")
    ap.add_argument("--page", type=int, default=1, help="第几页，默认 1")
    ap.add_argument("--timeout", type=float, default=20, help="超时秒数，默认 20")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    a = ap.parse_args()

    base = searxng_url()
    if not base:
        fail("没有配置搜索服务：沙箱里既没有 SEARXNG_URL，SANDBOX_TCP_FORWARDS 里也没有转发到 searxng 的端口。"
             "请让管理员按 README「网页搜索」一节部署 SearXNG")

    data = search(base, a)
    results = []
    for it in data.get("results", []):
        url = it.get("url")
        if not url:
            continue
        results.append({
            "title": (it.get("title") or "").strip(),
            "url": url,
            "snippet": " ".join((it.get("content") or "").split()),
            "engines": it.get("engines") or ([it["engine"]] if it.get("engine") else []),
            "published": it.get("publishedDate") or "",
        })
        if len(results) >= a.num:
            break
    # unresponsive_engines：[[引擎, 原因], ...]，全部失败时这是唯一的线索
    broken = [f"{e[0]}（{e[1]}）" for e in data.get("unresponsive_engines", []) if isinstance(e, list) and len(e) >= 2]

    if a.json:
        print(json.dumps({"query": a.query, "results": results, "unresponsive_engines": broken,
                          "suggestions": data.get("suggestions", [])}, ensure_ascii=False, indent=2))
        sys.exit(0 if results else 3)

    if not results:
        msg = f"没有搜到「{a.query}」的结果"
        if broken:
            msg += "；这些搜索引擎没有响应：" + "、".join(broken)
        if data.get("suggestions"):
            msg += "；可以试试：" + "、".join(data["suggestions"][:5])
        fail(msg, 3)

    for i, r in enumerate(results, 1):
        meta = ", ".join(r["engines"])
        if r["published"]:
            meta += f", {r['published'][:10]}"
        print(f"{i}. {r['title'] or '(无标题)'}")
        print(f"   {r['url']}")
        if r["snippet"]:
            print(textwrap.indent(textwrap.fill(r["snippet"][:300], 100), "   "))
        print(f"   [{meta}]")
    if broken:
        print(f"\n（没有响应的搜索引擎：{'、'.join(broken)}）")


if __name__ == "__main__":
    main()
