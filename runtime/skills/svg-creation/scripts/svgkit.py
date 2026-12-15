#!/usr/bin/env python3
"""SVG 检查、渲染和合成 GIF（agent-sandbox 加的，不是上游文件）。

命令行：
    python3 svgkit.py check <file.svg> [--width 800] [-o preview.png] [--no-render]
        检查 SVG，有错误时退出码为 1；默认渲染成同名 .png 放在 SVG 旁边。

在 Python 里用：
    sys.path.insert(0, "/opt/skills/svg-creation/scripts")
    from svgkit import check, render, frames_to_gif
    problems = check(svg_text)                      # [(级别, 说明)]，级别是 error / warning / note
    img = render(svg_text, width=800)               # PIL.Image（RGBA）
    frames_to_gif([svg1, svg2, ...], "out.gif", width=256, fps=12)
"""
import argparse
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile

from defusedxml import ElementTree as ET

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
CJK_RE = re.compile(r"[㐀-鿿豈-﫿　-〿＀-￯]")
CJK_FONTS = ("yahei", "pingfang", "wenquanyi", "noto sans cjk", "noto sans sc", "source han",
             "simhei", "simsun", "heiti", "songti", "黑体", "宋体", "雅黑", "苹方")
ANIM_TAGS = {"animate", "animateTransform", "animateMotion", "set"}


def _local(tag):
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _font_of(el, parents):
    """元素实际继承到的 font-family（属性或 style 里写的），找不到返回空串。"""
    for node in [el] + parents:
        ff = node.get("font-family") or ""
        m = re.search(r"font-family\s*:\s*([^;]+)", node.get("style") or "")
        if m:
            ff = m.group(1)
        if ff:
            return ff
    return ""


def check(svg_text):
    """检查 SVG 文本，返回 [(级别, 说明)]。"""
    out = []
    try:
        root = ET.fromstring(svg_text.encode("utf-8") if isinstance(svg_text, str) else svg_text)
    except Exception as e:  # defusedxml 会拒绝实体扩展等危险内容
        return [("error", "不是合法的 XML：%s" % e)]
    if root.tag != "{%s}svg" % SVG_NS:
        out.append(("error", '根元素要是 <svg xmlns="%s">' % SVG_NS))
    if not root.get("viewBox"):
        out.append(("error", "根元素缺少 viewBox"))
    css = " ".join((el.text or "") for el in root.iter() if _local(el.tag) == "style")
    if re.search(r"@import|url\(\s*['\"]?(https?:|//)", css):
        out.append(("error", "<style> 里引用了外部资源（@import 或 url(http…)）"))
    ids, animated, cjk_unfonted = {}, False, set()
    stack = [(root, [])]
    while stack:
        el, parents = stack.pop()
        tag = _local(el.tag)
        if tag in ("script", "foreignObject", "iframe"):
            out.append(("error", "不能有 <%s>" % tag))
        if tag in ANIM_TAGS:
            animated = True
        for k, v in el.attrib.items():
            name = _local(k)
            if name.lower().startswith("on"):
                out.append(("error", "<%s> 上有事件属性 %s" % (tag, name)))
            if name == "href" and v and not v.startswith("#") and not v.startswith("data:image/"):
                out.append(("error", "<%s> 引用了外部资源 %s" % (tag, v[:80])))
            if name == "id":
                ids[v] = ids.get(v, 0) + 1
        if tag in ("text", "tspan", "textPath") and CJK_RE.search(el.text or ""):
            ff = _font_of(el, parents).lower()
            if not any(f in ff for f in CJK_FONTS):
                cjk_unfonted.add((el.text or "").strip()[:20])
        for child in el:
            stack.append((child, [el] + parents))
    for k, n in ids.items():
        if n > 1:
            out.append(("error", "id=%s 重复了 %d 次" % (k, n)))
    if cjk_unfonted:
        out.append(("warning", "中文文字没有指定中文字体（%s），建议 font-family 写 "
                    "'Microsoft YaHei','PingFang SC','WenQuanYi Micro Hei',sans-serif" % "、".join(sorted(cjk_unfonted))))
    if animated or "@keyframes" in css:
        out.append(("note", "含动画：渲染出来的是初始状态，要在浏览器里打开才能看到动画"))
    return out


def _rsvg(svg_bytes, width):
    exe = shutil.which("rsvg-convert")
    if not exe:
        return None
    args = [exe, "-f", "png"] + (["-w", str(int(width))] if width else [])
    r = subprocess.run(args, input=svg_bytes, capture_output=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError("rsvg-convert 渲染失败：%s" % r.stderr.decode("utf-8", "replace").strip()[:300])
    return r.stdout


def _soffice(svg_bytes):
    """没有 rsvg-convert 时用 LibreOffice 兜底（滤镜、遮罩支持较差）。"""
    here = os.path.dirname(os.path.abspath(__file__))
    wrapper = "/opt/skills/docx/scripts/office/soffice.py"
    if not os.path.exists(wrapper):
        raise RuntimeError("没有 rsvg-convert，也没有 LibreOffice，无法渲染")
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, "in.svg")
        with open(src, "wb") as f:
            f.write(svg_bytes)
        subprocess.run([sys.executable, wrapper, "--headless", "--convert-to", "png", "--outdir", d, src],
                       capture_output=True, timeout=180, cwd=here)
        png = os.path.join(d, "in.png")
        if not os.path.exists(png):
            raise RuntimeError("LibreOffice 渲染失败")
        with open(png, "rb") as f:
            return f.read()


def render(svg_text, width=None):
    """把 SVG 文本渲染成 PIL.Image（RGBA）。width 为输出宽度（像素），高度按 viewBox 比例。"""
    from PIL import Image
    data = svg_text.encode("utf-8") if isinstance(svg_text, str) else svg_text
    png = _rsvg(data, width)
    if png is None:
        png = _soffice(data)
    img = Image.open(io.BytesIO(png)).convert("RGBA")
    if width and img.width != int(width):
        img = img.resize((int(width), round(img.height * int(width) / img.width)), Image.LANCZOS)
    return img


def frames_to_gif(frames, path, width=256, fps=12, background=(255, 255, 255), loop=0):
    """逐帧 SVG 文本 → GIF。透明部分铺上 background。"""
    from PIL import Image
    if not frames:
        raise ValueError("frames 是空的")
    imgs = []
    for s in frames:
        im = render(s, width)
        bg = Image.new("RGBA", im.size, background + (255,))
        imgs.append(Image.alpha_composite(bg, im).convert("RGB"))
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    imgs[0].save(path, save_all=True, append_images=imgs[1:], duration=max(20, round(1000 / fps)),
                 loop=loop, optimize=True, disposal=2)
    return path


def main(argv=None):
    ap = argparse.ArgumentParser(prog="svgkit.py", description="检查并渲染 SVG")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check", help="检查 SVG，并渲染成 PNG 预览")
    c.add_argument("svg")
    c.add_argument("--width", type=int, default=800, help="预览图宽度，默认 800")
    c.add_argument("-o", "--output", help="预览图路径，默认和 SVG 同名的 .png")
    c.add_argument("--no-render", action="store_true", help="只检查，不渲染")
    a = ap.parse_args(argv)

    with open(a.svg, "rb") as f:
        data = f.read()
    problems = check(data)
    for level, msg in problems:
        print({"error": "错误", "warning": "注意", "note": "提示"}[level] + "：" + msg)
    errors = [p for p in problems if p[0] == "error"]
    print("大小：%d 字节" % len(data))
    if not errors and not a.no_render:
        out = a.output or os.path.splitext(a.svg)[0] + ".png"
        img = render(data, a.width)
        img.save(out)
        print("预览：%s（%d×%d）" % (out, img.width, img.height))
    print("检查未通过" if errors else "检查通过")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
