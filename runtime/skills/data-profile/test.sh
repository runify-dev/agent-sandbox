#!/bin/sh
# data-profile 的测试：构建镜像时运行，失败则镜像构建失败
set -eu
here=$(dirname "$(readlink -f "$0")")
run="$here/run.sh"
t=$(mktemp -d)
trap 'rm -rf "$t"' EXIT

python3 -I - "$t" <<'EOF'
import sys, datetime as dt
import openpyxl
t = sys.argv[1]

wb = openpyxl.Workbook()
ws = wb.active
ws.title = "明细"
ws["A1"] = "2024 年销售明细"
ws.merge_cells("A1:E1")
ws.append([])
ws.append(["日期", "区域", "订单号", "金额", "备注"])
regions = ["华东", "华南", "华北"]
for i in range(30):
    ws.append([dt.datetime(2024, 1, 1) + dt.timedelta(days=i), regions[i % 3],
               "%08d" % (1000 + i), 100.5 + i, None])
ws.append(["合计", None, None, "=SUM(D4:D33)", None])
ws2 = wb.create_sheet("客户")
ws2.append(["客户", "电话"])
ws2.append(["张三", "13800000000"])
ws2.append(["李四", "13900000000"])
wb.save(t + "/sales.xlsx")

with open(t + "/gbk.tsv", "w", encoding="gbk") as f:
    f.write("姓名\t城市\t年龄\n")
    for i in range(10):
        f.write("用户%d\t北京\t%d\n" % (i, 20 + i))
EOF

fail() { echo "data-profile 测试失败：$1" >&2; echo "----" >&2; cat "$t/out" >&2; exit 1; }
expect() { grep -qF -- "$1" "$t/out" || fail "输出里没有：$1"; }

"$run" "$t/sales.xlsx" > "$t/out"
expect "2 张工作表：明细、客户"
expect "## 工作表 明细：31 行 × 5 列，表头 第 3 行（自动识别），数据在第 4-34 行"
expect "header=2"
expect "| A | 日期 | 日期 |"
expect "2024-01-01 ~ 2024-01-30"
expect "华东(10)"
expect "| C | 订单号 | 文本型数字 |"
expect "| E | 备注 | 全空 |"
expect "合并单元格（A1:E1）"
expect "表头上方有 1 行标题/说明：2024 年销售明细"
expect "最后一行像是合计行（Excel 第 34 行）"
expect "## 工作表 客户：2 行 × 2 列，表头 第 1 行"

"$run" "$t/sales.xlsx" --sheet 2 --json > "$t/out"
python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1])); assert [s["sheet"] for s in d["sheets"]]==["客户"], d' "$t/out" \
    || fail "--sheet 2 --json"

"$run" "$t/gbk.tsv" > "$t/out"
expect "编码 gb18030"
expect "分隔符 \\t"
expect "encoding='gb18030', sep='\\t', header=0"
expect "| 3 | 年龄 | 整数 | 10 | 0 | 10 | 20 ~ 29"

"$run" "$t/sales.xlsx" --header 0 --sheet 客户 > "$t/out"
expect "表头 无"
grep -q "没找到表头" "$t/out" && fail "--header 0 不该提示没找到表头"

echo "data-profile ok"
