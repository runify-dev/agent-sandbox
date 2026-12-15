---
name: data-profile
description: 快速探查 Excel / CSV 的结构：有哪些工作表、表头在第几行、每列的类型、空值、取值范围，以及合并单元格、文本型数字、合计行等问题。拿到用户的表格、写处理脚本之前先用它摸清数据
---
## 什么时候用
用户上传了 xlsx / xls / xlsb / ods / csv / tsv，要做统计、清洗、出报表、导入数据库之前。
先跑一次，比自己用 pandas 打印 head 更快，也不会把大表整个打出来。

## 用法
```bash
data-profile uploads/销售明细.xlsx                 # 所有工作表
data-profile uploads/销售明细.xlsx --sheet 2       # 只看第 2 张（也可以写表名）
data-profile uploads/data.csv --rows 10            # 多预览几行
data-profile uploads/data.xlsx --header 4          # 自动识别的表头不对时，手动指定第 4 行
data-profile uploads/data.xlsx --json              # 输出 JSON，给脚本用
```
其他选项：`--max-cols`（默认最多列 40 列）、`--encoding`、`--sep`（CSV 自动识别不对时指定）。

## 输出怎么用
- 每张表的第一行给出行列数、表头行号（和 Excel 的行号一致）、数据所在的行。
- `读取：` 后面是可以直接抄进脚本的 `pd.read_excel(...)` / `pd.read_csv(...)`，已经带上了正确的 header、编码和分隔符。
- 列表格：列号（Excel 字母）、列名、类型、非空数、空值数、不同值个数，数值和日期给范围，取值少的文本列给出每个值的个数。
- `注意：` 列出要在处理脚本里处理的问题：
  - 合并单元格：读出来只有左上角有值，用 `df[列].ffill()` 补齐
  - 文本型数字 / 文本型日期：先 `pd.to_numeric(s.str.replace(",", ""), errors="coerce")` / `pd.to_datetime(s, errors="coerce")`
  - 合计行：统计前去掉，否则金额会翻倍
  - 表头上方的标题行、两级表头、首尾空格、全空的列

## 注意
- 表头是按"前 30 行里第一个几乎全是文本、不重复、占满表格宽度的行"识别的。表头是数字（如年份 2023、2024）时可能识别不到，用 `--header` 指定。
- 很大的文件（几十万行）读取要十几秒以上；只关心某一张表时加 `--sheet`。
- 只读文件，不修改任何内容。
