#!/bin/sh
# 构建镜像时用 root 运行：把 manim_zh_tex 装成 manim 插件，并生成 LaTeX 专用的文泉驿字体副本。说明见 manim_zh_tex.py 开头。
set -eu
here=$(dirname "$0")
site=$(python3 -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')

# 插件：模块 + 带 entry point 的 dist-info（manim 用 importlib.metadata 按 "manim.plugins" 组查找）
install -m 644 "$here/manim_zh_tex.py" "$site/manim_zh_tex.py"
info="$site/manim_zh_tex-1.0.dist-info"
mkdir -p "$info"
printf 'Metadata-Version: 2.1\nName: manim-zh-tex\nVersion: 1.0\nSummary: agent-sandbox: Chinese and Unicode symbols in manim Tex/MathTex via xelatex + xeCJK\n' > "$info/METADATA"
printf '[manim.plugins]\nmanim_zh_tex = manim_zh_tex\n' > "$info/entry_points.txt"
printf 'manim_zh_tex.py,,\nmanim_zh_tex-1.0.dist-info/METADATA,,\nmanim_zh_tex-1.0.dist-info/entry_points.txt,,\nmanim_zh_tex-1.0.dist-info/RECORD,,\n' > "$info/RECORD"

# 字体：文泉驿微米黑去掉竖排度量表（vhea / vmtx），dvisvgm 3.0.3 读 xdv 时就不会把汉字往下挪。
# 放在 fontconfig 不扫描的目录，只给 LaTeX 按路径用，不会在 fc-list 和 Text 的字体里多出一个同名字体
mkdir -p /opt/manim-zh-tex/fonts
python3 - <<'PY'
from fontTools.ttLib import TTCollection

collection = TTCollection("/usr/share/fonts/truetype/wqy/wqy-microhei.ttc")
font = next(f for f in collection.fonts if f["name"].getDebugName(1) == "WenQuanYi Micro Hei")
for tag in ("vhea", "vmtx", "VORG"):
    if tag in font:
        del font[tag]
font.save("/opt/manim-zh-tex/fonts/WQYMicroHei-TeX.ttf")
PY
chmod -R a+rX /opt/manim-zh-tex
