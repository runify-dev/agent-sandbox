#!/bin/sh
# xlsx 技能的测试（agent-sandbox 加的，不是上游文件）：构建镜像时用沙箱用户运行，失败则构建失败。
# 覆盖 SKILL.md 里的主流程：openpyxl 写公式 → recalc.py 重算并报告错误 → markitdown 读取
set -eu
s=/opt/skills/xlsx/scripts
t=$(mktemp -d)
trap 'rm -rf "$t"' EXIT
cd "$t"
fail() { echo "xlsx 测试失败：$1" >&2; cat "$t/log" >&2 2>/dev/null || true; exit 1; }

python3 -I - <<'PY'
import openpyxl
wb = openpyxl.Workbook()
ws = wb.active
ws.title = "销售"
ws.append(["地区", "收入", "成本", "利润"])
for r, (name, a, b) in enumerate([("华东", 120, 80), ("华南", 90, 70)], start=2):
    ws.append([name, a, b, "=B%d-C%d" % (r, r)])
ws["D4"] = "=SUM(D2:D3)"
wb.save("ok.xlsx")
ws["E2"] = "=B2/0"
wb.save("bad.xlsx")
PY

python3 "$s/recalc.py" ok.xlsx 60 > out.json 2> log || fail "recalc.py 重算"
python3 -I - <<'PY' || fail "recalc.py 的结果不对：$(cat out.json)"
import json, openpyxl
r = json.load(open("out.json"))
assert r["status"] == "success", r
assert openpyxl.load_workbook("ok.xlsx", data_only=True)["销售"]["D4"].value == 60
PY

python3 "$s/recalc.py" bad.xlsx 60 > out.json 2> log || true
python3 -I -c 'import json; r = json.load(open("out.json")); assert r["status"] == "errors_found" and "#DIV/0!" in json.dumps(r), r' \
    || fail "recalc.py 没报出 #DIV/0!：$(cat out.json)"

markitdown ok.xlsx > out.md 2> log || fail "markitdown 读取"
grep -q "华东" out.md || fail "markitdown 输出里没有中文内容"

echo "xlsx ok"
