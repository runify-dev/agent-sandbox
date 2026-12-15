#!/bin/sh
# svg-creation 技能的测试（agent-sandbox 加的，不是上游文件）：构建镜像时用沙箱用户运行，失败则构建失败。
# SKILL.md 和 references 里每个完整的 SVG 示例都要通过 svgkit.py 检查并能渲染；危险内容要被拦下；逐帧合成 GIF
set -eu
k=/opt/skills/svg-creation/scripts/svgkit.py
t=$(mktemp -d)
trap 'rm -rf "$t"' EXIT
cd "$t"
fail() { echo "svg-creation 测试失败：$1" >&2; cat "$t/log" >&2 2>/dev/null || true; exit 1; }
command -v rsvg-convert > /dev/null || fail "没有 rsvg-convert"

python3 -I - > log 2>&1 <<'PY' || fail "上游示例检查或渲染"
import glob, re, sys
sys.path.insert(0, "/opt/skills/svg-creation/scripts")
from svgkit import check, render
n = 0
for f in ["/opt/skills/svg-creation/SKILL.md"] + sorted(glob.glob("/opt/skills/svg-creation/references/*.md")):
    for block in re.findall(r"```(?:svg|xml|html)?\n(<svg\b.*?</svg>)\s*\n```", open(f, encoding="utf-8").read(), re.S):
        errs = [m for lvl, m in check(block) if lvl == "error"]
        assert not errs, (f, errs, block[:200])
        assert render(block, 200).width == 200
        n += 1
assert n >= 15, n
print("示例", n, "个")
PY

cat > ok.svg <<'SVG'
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 240" role="img"><title>测试</title>
<rect width="400" height="240" rx="16" fill="#1a2332"/><circle cx="90" cy="120" r="50" fill="#f1faee">
<animate attributeName="r" values="40;50;40" dur="2s" repeatCount="indefinite"/></circle>
<text x="250" y="130" font-size="32" fill="#f1faee" text-anchor="middle"
 font-family="'Microsoft YaHei','PingFang SC','WenQuanYi Micro Hei',sans-serif">代码画图</text></svg>
SVG
python3 "$k" check ok.svg > log 2>&1 || fail "正常的 SVG 没通过检查"
grep -q "含动画" log || fail "没提示含动画"
python3 -I -c 'from PIL import Image; assert Image.open("ok.png").size == (800, 480)' || fail "预览 PNG 尺寸不对"

printf '%s' '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><text x="1" y="5">中文</text></svg>' > cjk.svg
python3 "$k" check cjk.svg --no-render > log 2>&1 || fail "缺中文字体只应该是提醒"
grep -q "没有指定中文字体" log || fail "没提醒中文字体"

for bad in '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><script>alert(1)</script></svg>' \
           '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10" onload="x()"/>' \
           '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 10 10"><image xlink:href="https://example.com/a.png"/></svg>' \
           '<svg xmlns="http://www.w3.org/2000/svg"><rect width="5" height="5"/></svg>' \
           '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><rect id="a"/><rect id="a"/></svg>' \
           '<svg viewBox="0 0 10 10"'; do
    printf '%s' "$bad" > bad.svg
    if python3 "$k" check bad.svg > log 2>&1; then fail "应该检查不通过：$bad"; fi
done

python3 -I - > log 2>&1 <<'PY' || fail "frames_to_gif"
import sys
sys.path.insert(0, "/opt/skills/svg-creation/scripts")
from svgkit import frames_to_gif
from PIL import Image
frames = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128"><circle cx="64" cy="%d" r="20" fill="#2d8b8b"/></svg>'
          % (30 + i * 5) for i in range(12)]
frames_to_gif(frames, "out/ball.gif", width=128, fps=12)
g = Image.open("out/ball.gif")
assert g.size == (128, 128) and g.n_frames == 12, (g.size, g.n_frames)
PY

echo "svg-creation ok"
