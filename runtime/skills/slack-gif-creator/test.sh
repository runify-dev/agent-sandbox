#!/bin/sh
# slack-gif-creator 技能的测试（agent-sandbox 加的，不是上游文件）：构建镜像时用沙箱用户运行，失败则构建失败。
# 覆盖 SKILL.md 里的主流程：GIFBuilder 生成表情动图 → easing / frame_composer → 中文文字 → validators
set -eu
t=$(mktemp -d)
trap 'rm -rf "$t"' EXIT
cd "$t"
python3 -I - <<'PY' || { echo "slack-gif-creator 测试失败" >&2; exit 1; }
import sys
sys.path.insert(0, "/opt/skills/slack-gif-creator")
from core.gif_builder import GIFBuilder
from core.easing import interpolate
from core.frame_composer import create_gradient_background, draw_star
from core.validators import validate_gif
from PIL import Image, ImageDraw, ImageFont

font = ImageFont.truetype("/usr/share/fonts/truetype/wqy/wqy-microhei.ttc", 28)
b = GIFBuilder(width=128, height=128, fps=10)
for i in range(12):
    frame = create_gradient_background(128, 128, (255, 200, 80), (255, 90, 60))
    y = interpolate(10, 60, i / 11, easing="bounce_out")
    draw_star(frame, (64, int(y)), 20, fill_color=(255, 255, 255))
    ImageDraw.Draw(frame).text((64, 105), "加油", font=font, fill=(255, 255, 255), anchor="mm",
                               stroke_width=2, stroke_fill=(0, 0, 0))
    b.add_frame(frame)
b.save("emoji.gif", num_colors=48, optimize_for_emoji=True, remove_duplicates=True)

g = Image.open("emoji.gif")
assert g.size == (128, 128) and g.n_frames > 1, (g.size, g.n_frames)
passes, info = validate_gif("emoji.gif", is_emoji=True, verbose=False)
assert passes, info
PY
echo "slack-gif-creator ok"
