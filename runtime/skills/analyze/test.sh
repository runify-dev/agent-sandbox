#!/bin/sh
# analyze 技能的测试（agent-sandbox 加的，不是上游文件）：检查补充说明里写的"已预装"都真的可用，
# 并用 DuckDB 直接查 CSV、pandas 读 Excel（数据技能共同依赖的基本能力）。
set -eu
t=$(mktemp -d)
trap 'rm -rf "$t"' EXIT
cd "$t"
python3 - <<'PY' || { echo "analyze 测试失败：预装的数据分析库不可用" >&2; exit 1; }
import pandas as pd, numpy, scipy.stats, sklearn, sympy, matplotlib, seaborn, plotly, duckdb, openpyxl
df = pd.DataFrame({"地区": ["上海", "杭州", "上海"], "收入": [1.5, 2.0, 3.0]})
df.to_csv("s.csv", index=False, encoding="utf-8-sig")
df.to_excel("s.xlsx", index=False)
r = duckdb.sql("select 地区, sum(收入) as 收入 from read_csv_auto('s.csv') group by 1 order by 1").fetchall()
assert r == [("上海", 4.5), ("杭州", 2.0)], r
assert pd.read_excel("s.xlsx")["收入"].sum() == 6.5
assert scipy.stats.ttest_ind([1, 2, 3, 4], [5, 6, 7, 8]).pvalue < 0.05
PY
echo "analyze ok"
