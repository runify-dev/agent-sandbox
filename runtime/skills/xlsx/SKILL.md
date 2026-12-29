---
name: xlsx
description: "创建、读取、编辑、修复 Excel 表格（.xlsx / .xlsm / .csv / .tsv）：生成带公式、格式、图表的表格，清洗整理数据，修改用户上传的表格，公式重算和错误检查（recalc），财务模型，表格格式转换。交付物是 Excel 表格文件时使用。 Use this skill any time a spreadsheet file is the primary input or output. This means any task where the user wants to: open, read, edit, or fix an existing .xlsx, .xlsm, .xltx, .csv, or .tsv file (e.g., adding columns, computing formulas, formatting, charting, cleaning messy data); create a new spreadsheet from scratch or from other data sources; or convert between tabular file formats. Trigger especially when the user references a spreadsheet file by name or path — even casually (like \'the xlsx in my downloads\') — and wants something done to it or produced from it. Also trigger for cleaning or restructuring messy tabular data files (malformed rows, misplaced headers, junk data) into proper spreadsheets. The deliverable must be a spreadsheet file. Do NOT trigger when the primary deliverable is a Word document, HTML report, standalone Python script, database pipeline, or Google Sheets API integration, even if tabular data is involved."
related: explore-data, analyze, financial-statements, variance-analysis, pdf, data-visualization, web-research, doc-ingest
license: Complete terms in LICENSE.txt
---
<!--
本文件改编自 Anthropic 的 xlsx 技能（https://github.com/anthropics/skills/tree/c82f95bc9d46711013adb11f692bcd915f559ce0/skills/xlsx），Apache License 2.0，许可证见同目录 LICENSE.txt。
agent-sandbox 的修改：frontmatter 加了 related（常配合的技能，ctx skills 搜索结果里列出）；补充说明末尾加了“要配合的其他技能”一表；description 前加了中文描述（ctx skills 搜索用）；脚本路径改成 /opt/skills/xlsx/ 下的绝对路径；
"依赖缺了就安装"改成禁止安装（依赖都预装在镜像里）；末尾加了"agent-sandbox 补充说明"一节。正文其余内容未改。
-->

# XLSX creation, editing, and analysis

| Task | Approach |
|---|---|
| **Create** or **edit** with formulas/formatting | `openpyxl` — see gotchas below |
| **Bulk data** in or out | `pandas` (`read_excel`, `to_excel`) |
| **Quick look** at a sheet | `markitdown file.xlsx` — `## SheetName` per sheet; reads `.xlsm` too. No cell coordinates, so don't plan edits from it |
| **Read** a model (formulas *and* values) | two `load_workbook` passes — see gotchas |

> `openpyxl`, `pandas`, and `markitdown` are preinstalled — write the script and import directly. Never run `pip install`（本沙箱禁止安装，见末尾补充说明）.

> Script paths below are absolute paths under `/opt/skills/xlsx/` (agent-sandbox: upstream used paths relative to this skill's directory).

## Requirements for every output

- **Professional font** (Arial, Times New Roman) throughout, unless the user says otherwise.
- **Zero formula errors.** Never ship while `recalc.py` reports `errors_found`; the one exception is under `not_computed` below. If you think an error predates you, prove it: load the *original* with `data_only=True` and look at that cell. An error you introduced looks exactly like one you inherited.
- **Use formulas, never hardcoded results.** Write `sheet['B10'] = '=SUM(B2:B9)'`, not the Python-computed total. The sheet must recalculate when its inputs change.
- **Follow the user's spec literally.** Exact tab names, exact column headers, and the formula they spelled out. A redesign that computes something else fails, however elegant.
- **Document every assumption and hardcoded number** where the reader will see it — a cell comment, or an adjacent cell at a table's end. Cite a real source when one exists (`Source: Company 10-K, FY2024, Page 45, Revenue Note, [SEC EDGAR URL]`); when the number came from the user, say so plainly.
- **A workbook *you create* for someone to fill in** needs a short legend naming which cells to edit, and one example row of realistic values showing the expected format. Never add such a row to a file you were asked to edit.
- **Editing an existing file: match its conventions exactly.** They override every guideline here. Find its designated input cells first — a distinct font color, fill, or shading marks them — write only there, and leave every existing formula untouched.

## Recalculate (mandatory whenever the file contains formulas)

openpyxl writes formulas as strings with **no cached values**. Until you recalculate, every
formula cell reads back as `None` to anything reading cached values — `pandas`,
`load_workbook(data_only=True)`, and most previewers.

```bash
python3 /opt/skills/xlsx/scripts/recalc.py output.xlsx [timeout_seconds]   # default 30
```

LibreOffice computes the formulas **on a copy**, only their values go into your file, and you get JSON:
`status` (`success` | `errors_found`), `total_formulas`, `total_errors`, and an
`error_summary` naming up to 100 cells per error type (`locations_truncated` says how many it
withheld — trust `total_errors`, not the length of the list). Fix what it names and run it
again. **JSON with an `error` key instead of a `status` means nothing was recalculated**, and
only that case exits non-zero — `errors_found` exits 0, so never treat a clean exit as a clean
workbook.

**A green recalc proves your formulas *evaluate*, not that they are *right*.** An off-by-one
range or a reference to the wrong row yields a clean, error-free file with wrong numbers.
Write 2–3 formulas first and check they pull the values you expect, before building out a grid.

**`not_computed` lists formulas LibreOffice cannot evaluate, even on `success`**: a function it lacks
(`_xlfn.XLOOKUP`, `_xlfn.LET`…) or a link to another workbook (`='[1]Returns Analysis'!$B$2`). They
keep what they held: after an openpyxl save, nothing until Excel opens it. For their numbers sooner,
read the original with `data_only=True`; keep the formulas. A sound formula depending on a listed one,
directly or not, reports `#NAME?` too: leave it and tell the user. A cell that tests one
(`IFERROR(B1,0)`) gets LibreOffice's fallback, and a kept value may be stale: say so. After editing
sheet XML, delete each changed formula's `<v>`: a mistake that keeps its value is listed, not reported.

## Choosing formulas that survive verification

LibreOffice implements fewer functions than Excel, and a formula it cannot evaluate has no value
until Excel opens the file.

- **Prefer Excel-2007-era functions** — `SUMIFS`, `INDEX`, `MATCH`, `IFERROR`, `SUMPRODUCT` — which need no prefix.
- **Six post-2007 functions work, but only with an `_xlfn.` prefix**, because openpyxl writes your formula into the XML verbatim and Excel stores post-2007 names prefixed (its UI hides the prefix): `_xlfn.TEXTJOIN`, `_xlfn.CONCAT`, `_xlfn.IFS`, `_xlfn.SWITCH`, `_xlfn.MAXIFS`, `_xlfn.MINIFS`. Written bare, each yields `#NAME?`.
- **Never use `XLOOKUP`, `XMATCH`, `SORT`, `FILTER`, `UNIQUE`, or `SEQUENCE`.** The runtime's LibreOffice cannot evaluate them, and one that can fills only the top-left cell of their result, since an openpyxl-written file has no spill metadata. Use `INDEX`/`MATCH` for lookups, and sort, filter, and de-duplicate in Python before writing the cells.
- A missing `)` is reported as `unbalanced brackets`. Too few arguments (`=ROUND(A1)`) is not: LibreOffice returns a value, and Excel may offer to repair the file.

## openpyxl gotchas

- **Reading a model takes two loads.** `data_only=True` yields cached values with the formulas gone; the default yields formula strings with no values. One pass cannot give you both.
- **`data_only=True` is destructive if you save.** That workbook has no formulas left, so saving replaces every one with a literal — permanently.
- **`data_only=True` on a file openpyxl just wrote returns `None` everywhere** — run `recalc.py` first. (A formula whose result is `""` also reads back as `None`.)
- **Merged cells: write the top-left anchor only.** Every other cell in the range is a `MergedCell` whose `.value` is read-only.
- **`.xlsm` loses its macros unless you pass `keep_vba=True`** to `load_workbook`.
- **A sheet name containing a space must be quoted** in a cross-sheet reference: `='Assumptions Inputs'!$B$5`. Unquoted, it evaluates to `#VALUE!`.
- **Saving an upload drops its text boxes, shapes and slicers.** First search `xl/drawings/` for `<xdr:sp ` (with the space) and look for an `xl/slicers/` part; if found, tell the user or edit the sheet XML directly.
- **Nothing mends a malformed workbook**: an unclosed quote in a number format (`'0.00 "USD'`), a defined name starting with `=`, or duplicate or empty table headers are saved as written, and Excel may offer to repair the file.
- **Partly bold or italic cell text is flattened** unless `load_workbook(rich_text=True)`; such a `.value` is then a `CellRichText`, not a `str`.
- **Every new formula needs its own `number_format`** (date, %, currency): nothing infers it, so a date shows as `45337` and 30% as `0.3`.
- **On every new chart set `chart.roundedCorners = False`, `.overlay = False` on its legend and on each title you gave it (`chart.legend`, `chart.title`, `chart.x_axis.title`…), and, if it has axes (not pie or doughnut), `chart.x_axis.delete = False` and `chart.y_axis.delete = False`**, or Excel may draw the title or legend over the plot, round the frame, or draw no axes.
- **With a `DateAxis`, set `chart.y_axis.crossAx = 500`**, or Excel may offer to repair the file.

## Financial models

Unless the user says otherwise, or the existing file already does something else.

**Color:** blue text (`0,0,255`) for hardcoded inputs and scenario levers · black for formulas ·
green (`0,128,0`) for links to another sheet · red (`255,0,0`) for links to another file ·
yellow fill (`255,255,0`) for key assumptions and cells the user should fill in.

**Numbers:** currency `$#,##0`, with the unit named in the header (`Revenue ($mm)`) · zeros
render as `-`, including in percentages (`$#,##0;($#,##0);-`) · negatives in parentheses ·
percentages `0.0%`, **stored as fractions** (`0.15` renders `15.0%`; storing `15` renders
`1500.0%`) · valuation multiples `0.0x` · years as text (`"2024"`, never `2,024`).

**Structure:** every assumption in its own labeled cell, referenced by the formulas that use it
(`=B5*(1+$B$6)`, never `=B5*1.05`) · formulas consistent across every projection period, since a
lone edited cell mid-row is the commonest silent error · guard denominators that can be zero.

## Dependencies

`openpyxl`, `pandas`, `markitdown` (pip, preinstalled（本沙箱禁止安装，见末尾补充说明）) · LibreOffice (`soffice`, auto-configured for sandboxed environments via `/opt/skills/xlsx/scripts/office/soffice.py`)

## agent-sandbox 补充说明

本节是 agent-sandbox 加的，说明这个技能在本沙箱里怎么用；和上文冲突时以本节为准。

- **当前目录是 `/opt/workspace`**，脚本用上文写的绝对路径 `/opt/skills/xlsx/scripts/...` 运行。交付文件放在 `output/` 下，完成后调用 `upload` 上传。
- **依赖都已预装，禁止安装**：不要运行 `npm install`、`pip install`。上文说"require / import 失败时再安装"的地方，在这里改为：失败就如实告诉用户缺什么。
- **Node 脚本**：npm 包装在全局目录，已通过 `NODE_PATH` 配好，脚本放在 `scripts/` 或 `output/` 下都能直接 `require('…')`。用 CommonJS 的 `require`，不要用 ESM 的 `import … from`（ESM 不读 `NODE_PATH`，会找不到模块）；脚本文件用 `.js` 扩展名。
- **LibreOffice**：用 `python3 /opt/skills/xlsx/scripts/office/soffice.py --headless --convert-to pdf <文件>` 转换（每次用独立的临时配置，可以并发）。转出的 PDF 写在当前目录，用 `--outdir` 指定其他目录。
- **看渲染效果**：上文让你把文档渲染成图片再看。能查看图片就照做；不能查看图片时，至少用文字检查（`pandoc -t plain`、`pdftotext`、`slide_text.py`）确认内容完整、没有乱码。
- **中文字体**：沙箱里只有文泉驿（WenQuanYi Micro Hei / Zen Hei）和 DejaVu 字体。文档里写的字体名由用户的 Office 渲染，本地预览（转 PDF、转图片）时会被替换成文泉驿，字宽可能不同，排版检查要留余量。
- **中文表格**：上文要求用 Arial / Times New Roman，中文用户没指定时，中文内容可以用 `微软雅黑` 或 `等线`（`Font(name="微软雅黑")`），数字列仍可用 Arial。
- **读取用户上传的表格**：中文 Excel 常见标题行在表头上方、合并单元格、数字存成文本、最后一行是合计。先用 `markitdown` 或 pandas（`header=None` 看前几行）摸清结构再写处理脚本。CSV 可能是 GBK 编码：`pd.read_csv(path, encoding="gb18030")`。
- `recalc.py` 的 JSON 里 `status` 是 `errors_found` 时退出码也是 0，一定要看 JSON 内容。
- **要配合的其他技能**：做 Excel 常要用到下面这些技能，用到哪个再读它的 `SKILL.md`（`/opt/skills/<技能名>/SKILL.md`），不用的不读。它们产出的中间文件（图片、数据）放在 `assets/` 或 `scripts/` 下，不要放进 `output/`，否则会被当成交付文件。

  | 需要 | 技能 | 怎么接到 Excel 里 |
  |---|---|---|
  | 要提取全文、分段、导入知识库，或识别图片里的文字 | `doc-ingest` | 不用本技能的读取方法，直接 `doc-ingest extract 文件`，再按它的步骤分段和检查 |
  | 表格里的图表 | （本技能） | 用 openpyxl 原生图表（上文写了要设的选项），能跟数据联动；**不要**用 matplotlib 画成图片插进表格 |
  | 拿到一份陌生的表，先摸清结构和数据质量 | `explore-data` | 先摸清表头行、合并单元格、空值和异常值，再写处理脚本 |
  | 要回答"为什么变了""哪组更好"这类问题 | `analyze` | 结论写进单独的"说明"工作表；表格本身仍按本技能写公式、格式 |
  | 财务报表、预算与实际差异 | `financial-statements`、`variance-analysis` | 按它们的科目口径、勾稽关系和差异拆解组织表格，再用本技能写公式和格式 |
  | PDF 里的表格要转成 Excel | `pdf` | 用 pdf 技能里的 pdfplumber 提取表格，再按本技能整理格式、写公式、`recalc.py` 检查 |
  | 用户只要单独的图表图片，或 Excel 没有的图表类型 | `data-visualization` | 画成 PNG 单独交付，不往表格里插 |
  | 要从网上查数据填表 | `web-research` | 查到的数字填进表格，来源写在单独一列或"说明"工作表里 |
