#!/bin/sh
# data-visualization 技能的测试（agent-sandbox 加的，不是上游文件）：构建镜像时用沙箱用户运行，失败则构建失败。
# 运行 SKILL.md 里的样式代码后画中文图，确认没有缺字（中文不会变方块）；plotly 存成离线 HTML 并截图。
set -eu
K=/opt/skills/data-visualization
t=$(mktemp -d)
trap 'rm -rf "$t"' EXIT
cd "$t"
fail() { echo "data-visualization 测试失败：$1" >&2; cat "$t/log" >&2 2>/dev/null || true; exit 1; }

awk '/^### Setup and Style/{f=1} f && /^```python/{c=1; next} c && /^```/{exit} c' "$K/SKILL.md" > setup.py
grep -q "plt.style.use" setup.py || fail "没从 SKILL.md 取到样式代码"
cat setup.py - > chart.py <<'PY'
import warnings
warnings.simplefilter("error")   # 缺字形时 matplotlib 会发警告，这里当成错误
df = pd.DataFrame({"月份": ["1月", "2月", "3月", "4月"], "收入": [120, 135, 160, 150]})
fig, ax = plt.subplots()
ax.bar(df["月份"], df["收入"], color=PALETTE_CATEGORICAL[0])
ax.set_title("华东区月度收入（万元）")
ax.set_ylabel("收入（万元）")
plt.savefig("bar.png", dpi=80, bbox_inches="tight")
sns.set_theme(style="whitegrid")
plt.rcParams.update({"font.sans-serif": ["WenQuanYi Micro Hei", "DejaVu Sans"], "axes.unicode_minus": False})
fig, ax = plt.subplots()
sns.lineplot(data=df, x="月份", y="收入", ax=ax)
ax.set_title("趋势")
plt.savefig("line.png", dpi=80, bbox_inches="tight")

import plotly.express as px
fig = px.line(df, x="月份", y="收入", title="交互式趋势")
fig.write_html("interactive_chart.html", include_plotlyjs=True)
PY
python3 chart.py > log 2>&1 || fail "按 SKILL.md 的样式画中文图（有缺字警告或报错）"
# plotly.js 内部带着地图数据的默认地址 cdn.plot.ly/un/（只有画地图才会去取），所以只查有没有外链脚本
grep -q '<script[^>]*src="http' interactive_chart.html && fail "plotly HTML 不该从 CDN 加载 plotly.js"
grep -q "plotly.js v" interactive_chart.html || fail "plotly.js 没有内嵌进 HTML"
webshot interactive_chart.html -o plotly.png --width 900 --height 500 > log 2>&1 || fail "webshot 截 plotly 图"
grep -q "被拦下" log && fail "plotly HTML 不该请求外网"
echo "data-visualization ok"
