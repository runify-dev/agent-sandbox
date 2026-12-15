#!/usr/bin/env python3
"""把仪表盘 HTML 里从 CDN 加载的 Chart.js 换成内嵌的本地副本（agent-sandbox 加的，不是上游文件）。

上游模板用 <script src="https://cdn.jsdelivr.net/npm/chart.js@4.5.1" ...> 加载图表库，
在断网的沙箱和内网里打不开。本脚本把这些标签换成 assets/ 里同版本文件的内容（与 CDN 的 SRI 哈希一致），
生成的 HTML 不依赖任何网络。其他外部脚本、样式表会列出来提醒，不会改动。

用法：python3 inline_assets.py dashboard.html [-o 输出.html]   （不给 -o 就原地改写）
退出码：0 成功；1 页面里还有内嵌不了的外部资源。
"""
import argparse
import os
import re
import sys

ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "assets")
# CDN 包名 → 本地文件（版本必须是 4.x / 3.x，与本地副本一致）
LIBS = {
    "chart.js": ("chart.umd.min.js", r"4(\.\d+){0,2}"),
    "chartjs-adapter-date-fns": ("chartjs-adapter-date-fns.bundle.min.js", r"3(\.\d+){0,2}"),
}
SCRIPT_RE = re.compile(r"<script\b[^>]*\bsrc\s*=\s*[\"']([^\"']+)[\"'][^>]*>\s*</script>", re.I)
CDN_RE = re.compile(r"^https?://(?:cdn\.jsdelivr\.net/npm|unpkg\.com)/(@?[^@/]+)(?:@([^/]+))?(/.*)?$")
# 页面加载时要联网取的资源：脚本、样式表、图片、CSS 里的 url()/@import（普通超链接 <a href> 不算）
EXTERNAL_RE = re.compile(
    r"""<(?:script|img|iframe|source)\b[^>]*\bsrc\s*=\s*["'](https?://[^"']+)["']"""
    r"""|<link\b[^>]*\bhref\s*=\s*["'](https?://[^"']+)["']"""
    r"""|(?:url\(|@import\s+)["']?(https?://[^"')\s]+)""", re.I)


def main():
    ap = argparse.ArgumentParser(description="把 CDN 上的 Chart.js 换成内嵌的本地副本")
    ap.add_argument("html")
    ap.add_argument("-o", "--output")
    a = ap.parse_args()

    with open(a.html, encoding="utf-8") as f:
        html = f.read()
    replaced = []

    def repl(m):
        url = m.group(1)
        c = CDN_RE.match(url)
        if not c or c.group(1) not in LIBS:
            return m.group(0)
        name, version = c.group(1), c.group(2) or ""
        local, pattern = LIBS[name]
        if version and not re.fullmatch(pattern, version):
            sys.exit(f"{url}：本地只有 {name} {pattern[0]}.x，请把版本改成和模板一致")
        with open(os.path.join(ASSETS, local), encoding="utf-8") as f:
            code = f.read().replace("</script", "<\\/script")
        replaced.append(f"{name}@{version or '最新'}")
        return f"<script>/* {name}（内嵌，离线可用） */\n{code}\n</script>"

    html = SCRIPT_RE.sub(repl, html)
    with open(a.output or a.html, "w", encoding="utf-8") as f:
        f.write(html)
    print("已内嵌：" + ("、".join(replaced) if replaced else "无（页面里没有 CDN 上的 Chart.js）"))

    left = sorted({u for groups in EXTERNAL_RE.findall(html) for u in groups if u})
    if left:
        print("还有外部资源，断网时加载不了，请改成内嵌或删掉：", *left, sep="\n  ", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
