#!/bin/sh
# build-dashboard 技能的测试（agent-sandbox 加的，不是上游文件）：构建镜像时用沙箱用户运行，失败则构建失败。
# 用 SKILL.md 模板里的 CDN 引用写一个中文仪表盘 → inline_assets.py 内嵌 Chart.js → webshot 截图，
# 检查图表真的画出来了；再检查 webshot 能报出脚本错误和被拦下的外网资源。
set -eu
K=/opt/skills/build-dashboard
t=$(mktemp -d)
trap 'rm -rf "$t"' EXIT
cd "$t"
fail() { echo "build-dashboard 测试失败：$1" >&2; cat "$t/log" >&2 2>/dev/null || true; exit 1; }

grep -o '<script src="https://cdn.jsdelivr.net/npm/[^>]*></script>' "$K/SKILL.md" | sort -u > head.txt
[ "$(wc -l < head.txt)" -eq 2 ] || fail "SKILL.md 模板里应该有两个 CDN 脚本：$(cat head.txt)"

{
cat <<'HTML'
<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="UTF-8"><title>销售看板</title>
HTML
cat head.txt
cat <<'HTML'
<style>
body { margin: 0; background: #0b1530; color: #e6edf7;
       font-family: -apple-system, 'PingFang SC', 'Microsoft YaHei', 'WenQuanYi Micro Hei', sans-serif; }
.kpi { display: inline-block; margin: 16px; font-size: 40px; }
.box { width: 560px; height: 320px; display: inline-block; margin: 16px; }
</style></head><body>
<h1>华东区销售看板</h1>
<div class="kpi">营业收入 <b id="rev"></b> 万元</div>
<div class="box"><canvas id="line"></canvas></div>
<div class="box"><canvas id="pie"></canvas></div>
<script>
const DATA = [
  {month: "2026-01-01", region: "上海", revenue: 120}, {month: "2026-02-01", region: "上海", revenue: 135},
  {month: "2026-03-01", region: "上海", revenue: 160}, {month: "2026-01-01", region: "杭州", revenue: 80},
  {month: "2026-02-01", region: "杭州", revenue: 95},  {month: "2026-03-01", region: "杭州", revenue: 110}];
Chart.defaults.animation = false;
Chart.defaults.color = '#e6edf7';
document.getElementById('rev').textContent = DATA.reduce((s, r) => s + r.revenue, 0).toLocaleString('zh-CN');
const regions = [...new Set(DATA.map(r => r.region))];
new Chart(document.getElementById('line'), {type: 'line', data: {datasets: regions.map((g, i) => ({
  label: g, borderColor: ['#22d3ee', '#f59e0b'][i], backgroundColor: ['#22d3ee', '#f59e0b'][i], borderWidth: 4,
  data: DATA.filter(r => r.region === g).map(r => ({x: r.month, y: r.revenue}))}))},
  options: {scales: {x: {type: 'time', time: {unit: 'month'}}}}});
new Chart(document.getElementById('pie'), {type: 'doughnut', data: {labels: regions, datasets: [{
  data: regions.map(g => DATA.filter(r => r.region === g).reduce((s, r) => s + r.revenue, 0)),
  backgroundColor: ['#22d3ee', '#f59e0b']}]}});
</script></body></html>
HTML
} > dash.html

python3 "$K/scripts/inline_assets.py" dash.html > log 2>&1 || fail "inline_assets.py"
grep -q "cdn.jsdelivr" dash.html && fail "内嵌后还有 CDN 引用"
grep -q "Chart.js v4.5.1" dash.html || fail "Chart.js 没有内嵌进去"

webshot dash.html -o shot.png --width 1280 --height 720 > log 2>&1 || fail "webshot 截图（退出码 $?）"
grep -q "被拦下\|控制台错误" log && fail "页面不该有外网请求或控制台错误"
python3 - <<'PY' || fail "截图里看不到图表（青色线条和橙色扇区都应该有）"
import numpy as np
from PIL import Image
im = Image.open("shot.png").convert("RGB")
assert im.size == (1280, 720), im.size
r, g, b = np.asarray(im).astype(int).transpose(2, 0, 1)
cyan = int(((r < 90) & (g > 180) & (b > 200)).sum())                     # #22d3ee
orange = int(((r > 220) & (g > 130) & (g < 180) & (b < 60)).sum())       # #f59e0b
assert cyan > 500 and orange > 500, (cyan, orange)
PY

# webshot 要能报出脚本错误（退出码 2）和外网资源
printf '<html><body><script>undefinedFunction()</script></body></html>' > bad.html
set +e; webshot bad.html -o bad.png > log 2>&1; rc=$?; set -e
[ "$rc" -eq 2 ] || fail "页面有脚本错误时 webshot 退出码应该是 2，实际 $rc"
printf '<html><head><script src="https://cdn.example.com/x.js"></script></head><body>hi</body></html>' > ext.html
webshot ext.html -o ext.png > log 2>&1 || true
grep -q "cdn.example.com" log || fail "webshot 没有报出被拦下的外网资源"
python3 "$K/scripts/inline_assets.py" ext.html > log 2>&1 && fail "inline_assets.py 应该对剩下的外部脚本报错"
webshot dash.html --pdf dash.pdf > log 2>&1 || fail "webshot 导出 PDF"
[ "$(head -c 4 dash.pdf)" = "%PDF" ] || fail "导出的不是 PDF"

echo "build-dashboard ok"
