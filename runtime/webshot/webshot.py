#!/usr/bin/env python3
"""webshot：用镜像里的无界面 Chromium 打开本地 HTML，截图或导出 PDF。

给 agent 检查自己做出来的网页、仪表盘、大屏、交互图表、HTML 海报用：截图后用读图看效果，
同时打印页面的脚本错误和加载失败的资源，HTML 写错了能马上发现。

用法：
    webshot page.html                         # 截首屏，存为 page.png（1440×900）
    webshot page.html -o shot.png --full-page # 截整页
    webshot dash.html --width 1920 --height 1080
    webshot page.html --pdf page.pdf          # 导出 PDF（A4，保留背景色）
    webshot page.html --selector "#chart"     # 只截某个元素

退出码：0 正常；1 打不开或截图失败；2 页面有未捕获的脚本错误（截图仍会生成）。
沙箱不能随便联网：页面里引用的外网资源（CDN 脚本、网络字体、图片）会被直接拦下并列出来，
需要的话把它们改成内嵌或本地文件。
"""
import argparse
import os
import sys
from urllib.parse import urlparse

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "[::1]"}


def to_url(target):
    if "://" in target:
        return target
    path = os.path.abspath(target)
    if not os.path.exists(path):
        sys.exit(f"文件不存在：{target}")
    return "file://" + path


def main():
    ap = argparse.ArgumentParser(prog="webshot", description="用无界面 Chromium 给本地 HTML 截图或导出 PDF")
    ap.add_argument("target", help="HTML 文件路径，或 http://localhost 上的地址")
    ap.add_argument("-o", "--output", help="截图路径（.png / .jpg），默认和 HTML 同名的 .png")
    ap.add_argument("--width", type=int, default=1440, help="视口宽度，默认 1440")
    ap.add_argument("--height", type=int, default=900, help="视口高度，默认 900")
    ap.add_argument("--scale", type=float, default=1, help="设备像素比，2 = 高清图，默认 1")
    ap.add_argument("--full-page", action="store_true", help="截整页而不只是首屏")
    ap.add_argument("--selector", help="只截这个 CSS 选择器匹配的第一个元素")
    ap.add_argument("--wait", type=int, default=1500, help="页面加载完后再等多少毫秒（等动画、图表渲染），默认 1500")
    ap.add_argument("--pdf", help="导出 PDF 到这个路径（不截图，除非同时给 -o）")
    ap.add_argument("--timeout", type=int, default=30000, help="打开页面的超时毫秒数，默认 30000")
    a = ap.parse_args()

    from playwright.sync_api import sync_playwright

    url = to_url(a.target)
    shot = a.output
    if not shot and not a.pdf:
        base = os.path.splitext(a.target)[0] if "://" not in a.target else "webshot"
        shot = base + ".png"

    page_errors, console_errors, blocked, failed = [], [], [], []

    def route(r):
        u = urlparse(r.request.url)
        if u.scheme in ("http", "https", "ws", "wss") and u.hostname not in LOCAL_HOSTS:
            blocked.append(r.request.url)
            return r.abort()
        return r.continue_()

    with sync_playwright() as p:
        # 外层容器已经隔离，Chromium 自己的沙箱在 cap-drop ALL 下起不来，所以 --no-sandbox；
        # /dev/shm 很小，--disable-dev-shm-usage 让它改用 /tmp
        browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"])
        page = browser.new_page(viewport={"width": a.width, "height": a.height}, device_scale_factor=a.scale)
        page.route("**/*", route)
        page.on("pageerror", lambda e: page_errors.append(str(e)))
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
        page.on("requestfailed", lambda r: failed.append(r.url) if r.url not in blocked else None)
        try:
            page.goto(url, wait_until="load", timeout=a.timeout)
            try:
                page.wait_for_load_state("networkidle", timeout=5000)
            except Exception:
                pass
            page.wait_for_timeout(a.wait)
            if shot:
                if a.selector:
                    el = page.query_selector(a.selector)
                    if el is None:
                        sys.exit(f"页面里找不到 {a.selector}")
                    el.screenshot(path=shot)
                else:
                    page.screenshot(path=shot, full_page=a.full_page)
            if a.pdf:
                page.emulate_media(media="print")
                page.pdf(path=a.pdf, format="A4", print_background=True)
        except SystemExit:
            raise
        except Exception as e:
            print(f"截图失败：{e}", file=sys.stderr)
            return 1
        finally:
            browser.close()

    for path in (shot, a.pdf):
        if path:
            print(f"已保存 {path}")
    if blocked:
        print("被拦下的外网资源（沙箱不能联网，请改成内嵌或本地文件）：", *sorted(set(blocked)), sep="\n  ")
    if failed:
        print("加载失败的资源：", *sorted(set(failed)), sep="\n  ")
    if console_errors:
        print("控制台错误：", *console_errors[:20], sep="\n  ")
    if page_errors:
        print("页面脚本错误（页面可能没画完整）：", *page_errors[:20], sep="\n  ", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
