#!/bin/sh
# canvas-design 技能的测试（agent-sandbox 加的，不是上游文件）：构建镜像时用沙箱用户运行，失败则构建失败。
# 检查 canvas-fonts 里的每款字体 Pillow 和 reportlab 都能加载，并画一张中英混排的 PNG 和 PDF
set -eu
t=$(mktemp -d)
trap 'rm -rf "$t"' EXIT
cd "$t"
fail() { echo "canvas-design 测试失败：$1" >&2; cat "$t/log" >&2 2>/dev/null || true; exit 1; }

python3 -I - > log 2>&1 <<'PY' || fail "绘制海报"
import glob, os
from PIL import Image, ImageDraw, ImageFont
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

fonts = sorted(glob.glob("/opt/skills/canvas-design/canvas-fonts/*.ttf"))
assert len(fonts) >= 30, len(fonts)
for f in fonts:                                   # 每款字体两个库都要能用
    ImageFont.truetype(f, 24)
    pdfmetrics.registerFont(TTFont(os.path.basename(f)[:-4], f))

zen = "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"
jura = "/opt/skills/canvas-design/canvas-fonts/Jura-Light.ttf"
img = Image.new("RGB", (1080, 1920), (18, 24, 38))
d = ImageDraw.Draw(img)
for i in range(40):
    d.ellipse([540 - i * 12, 700 - i * 12, 540 + i * 12, 700 + i * 12], outline=(45 + i * 4, 139, 139), width=2)
d.text((540, 1450), "潮汐研究所", font=ImageFont.truetype(zen, 120), fill=(241, 250, 238), anchor="mm")
d.text((540, 1580), "TIDAL INSTITUTE · 2026", font=ImageFont.truetype(jura, 40), fill=(168, 218, 220), anchor="mm")
img.save("poster.png")

pdfmetrics.registerFont(TTFont("WQY-Zen", zen, subfontIndex=0))
c = canvas.Canvas("poster.pdf", pagesize=A4)
c.setFont("WQY-Zen", 48); c.drawCentredString(A4[0] / 2, 500, "潮汐研究所")
c.setFont("Jura-Light", 18); c.drawCentredString(A4[0] / 2, 460, "TIDAL INSTITUTE")
c.save()
PY
pdftotext poster.pdf - | grep -q "潮汐研究所" || fail "PDF 里没有中文"
pdffonts poster.pdf | grep -qi jura || fail "PDF 没有嵌入 canvas-fonts 的字体"
python3 -I -c 'from PIL import Image; assert Image.open("poster.png").size == (1080, 1920)' || fail "PNG 尺寸不对"

echo "canvas-design ok"
