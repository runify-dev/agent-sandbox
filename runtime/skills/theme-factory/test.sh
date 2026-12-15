#!/bin/sh
# theme-factory 技能的测试（agent-sandbox 加的，不是上游文件）：构建镜像时用沙箱用户运行，失败则构建失败。
# SKILL.md 列出的 10 个主题都有对应文件，色值和字体都写全了；theme-showcase.pdf 能打开
set -eu
python3 -I - <<'PY' || { echo "theme-factory 测试失败" >&2; exit 1; }
import re, pathlib
from pypdf import PdfReader
root = pathlib.Path("/opt/skills/theme-factory")
names = re.findall(r"^\d+\. \*\*(.+?)\*\* - ", (root / "SKILL.md").read_text(), re.M)   # 主题列表："1. **Ocean Depths** - …"
assert len(names) == 10, names
for n in names:
    f = root / "themes" / (n.lower().replace(" ", "-") + ".md")
    text = f.read_text()
    assert len(re.findall(r"`#[0-9a-fA-F]{6}`", text)) >= 4, f
    assert "**Headers**" in text and "**Body Text**" in text, f
assert len(PdfReader(root / "theme-showcase.pdf").pages) >= 1
PY
echo "theme-factory ok"
