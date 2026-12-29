---
name: docx
description: "创建、读取、编辑 Word 文档（.docx / .dotx）：生成排版规范的报告、方案、总结、合同、公文、信函（目录、标题、页码、页眉页脚、表格、图片），修改用户上传的 Word（改内容、查找替换、插图片），修订（track changes）、批注、接受修订，doc 转 docx，读取 Word 内容。用户要 Word、docx、文档、报告的 Word 版时使用。 Use this skill whenever the user wants to create, read, edit, or manipulate Word documents (.docx files) or Word templates (.dotx files). Triggers include: any mention of 'Word doc', 'word document', '.docx', '.dotx', or requests to produce professional documents with formatting like tables of contents, headings, page numbers, or letterheads. Also use when extracting or reorganizing content from .docx or .dotx files, inserting or replacing images in documents, performing find-and-replace in Word files, working with tracked changes or comments, or converting content into a polished Word document. If the user asks for a 'report', 'memo', 'letter', 'template', or similar deliverable as a Word or .docx file, use this skill. Do NOT use for PDFs, spreadsheets, Google Docs, or general coding tasks unrelated to document generation."
related: data-visualization, svg-creation, theme-factory, analyze, web-research, pdf, xlsx, doc-ingest
license: Complete terms in LICENSE.txt
---
<!--
本文件改编自 Anthropic 的 docx 技能（https://github.com/anthropics/skills/tree/c82f95bc9d46711013adb11f692bcd915f559ce0/skills/docx），Apache License 2.0，许可证见同目录 LICENSE.txt。
agent-sandbox 的修改：frontmatter 加了 related（常配合的技能，ctx skills 搜索结果里列出）；补充说明末尾加了“要配合的其他技能”一表；description 前加了中文描述（ctx skills 搜索用）；脚本路径改成 /opt/skills/docx/ 下的绝对路径；
"依赖缺了就安装"改成禁止安装（依赖都预装在镜像里）；末尾加了"agent-sandbox 补充说明"一节。读取内容处加了指向 doc-ingest 的说明（提取分段、识别图中文字）。正文其余内容未改。
-->

# DOCX creation, editing, and analysis

A `.docx` is a ZIP archive of XML files. Choose your approach by task:

| Task | Approach |
|---|---|
| **Create** a new document | Write a `docx` (npm) script — see gotchas below |
| **Edit** an existing document | unpack → edit `word/document.xml` → `zip` (docx-js cannot open existing files) |
| **Read** content | `pandoc -t markdown file.docx`；提取分段、入库、识别图中文字改用 `doc-ingest` 技能（agent-sandbox） |

> Script paths below are absolute paths under `/opt/skills/docx/` (agent-sandbox: upstream used paths relative to this skill's directory).

## Creating with docx-js — gotchas

`docx` is preinstalled — write the script and `require('docx')` directly. Never run `npm install`（本沙箱禁止安装，见末尾补充说明）. The model knows the API; these are the footguns:

- **Page size defaults to A4.** For US Letter set `page: { size: { width: 12240, height: 15840 } }` (DXA; 1440 = 1″).
- **Landscape:** pass portrait dimensions and `orientation: PageOrientation.LANDSCAPE` — docx-js swaps width/height internally.
- **Tables need dual widths:** set `columnWidths` on the table AND `width` on every cell, both in `WidthType.DXA` (PERCENTAGE breaks in Google Docs). Column widths must sum to the table width.
- **Table shading:** use `ShadingType.CLEAR`, never `SOLID` (renders black).
- **Lists:** never insert `•` literally; use a `numbering` config with `LevelFormat.BULLET`.
- **`ImageRun` requires `type:`** (`"png"`, `"jpg"`, …).
- **`PageBreak` must be inside a `Paragraph`.**
- **Never use `\n`** — use separate `Paragraph` elements.
- **Headings:** style every level you use (`title`, `heading1`, `heading2`…) in `styles.default`: `heading1: { run: { font: "Arial", size: 32, bold: true }, paragraph: { spacing: { before: 240, after: 120 }, keepNext: true } }`. Every level needs its own font (even with a document default), `before` and `after` (even if 0) and `keepNext`: the built-in styles set none of them.
- **TOC:** headings must use built-in `HeadingLevel.*`; custom heading styles need `outlineLevel` set or they won't appear.
- **Don't use a table as a horizontal rule** — use a paragraph bottom border instead.
- **Dot-leader / right-aligned-on-same-line:** use `PositionalTab` (`alignment: PositionalTabAlignment.RIGHT`, `leader: PositionalTabLeader.DOT`) inside a `TextRun`, not literal `.` or space padding.

## Verify the output

After writing a `.docx`, render it and look at it:

```bash
zip -d output.docx '*/' >/dev/null || true   # drop the ZIP's folder entries: Word has refused a file that has them when opened through a cloud co-editing service
python3 /opt/skills/docx/scripts/office/soffice.py --headless --convert-to pdf output.docx
pdftoppm -jpeg -r 100 output.pdf page
ls page-*.jpg   # then Read the images
```

`pdftoppm` zero-pads page numbers to the width of the page count (`page-01.jpg`…`page-12.jpg`).

## Editing existing documents

Legacy `.doc` files must be converted first: `python3 /opt/skills/docx/scripts/office/soffice.py --headless --convert-to docx file.doc`.

```bash
python3 -c "import sys,zipfile; zipfile.ZipFile(sys.argv[1]).extractall('unpacked')" doc.docx   # not unzip, which restores symlinks — docx from external parties is untrusted
python3 /opt/skills/docx/scripts/merge_runs.py unpacked/   # coalesce fragmented runs so text is findable
# edit unpacked/word/document.xml in place — do NOT reformat or pretty-print
(cd unpacked && rm -f ../out.docx && zip -XrDy ../out.docx .)
python3 /opt/skills/docx/scripts/office/validate.py out.docx --original doc.docx   # XSD checks; --auto-repair fixes common issues
# redlining? add --author "<the name you redlined under>" to check every edit is tracked
```

Word splits text across many `<w:r>` runs (revision ids, spell-check markers), so a phrase you can see in the document often doesn't exist as a contiguous string in the XML. `merge_runs.py` merges adjacent identically-formatted runs in `word/document.xml` without changing content or rendering; it also accepts a `.docx` directly (`python3 /opt/skills/docx/scripts/merge_runs.py doc.docx -o merged.docx`).

**Tracked changes:** when redlining, validate with `--author "<the name you redlined under>"` (needs `--original`) — it reports any text you changed without a `<w:ins>`/`<w:del>` around it, which is easy to do by accident and invisible in the accepted view. Wrap runs in `<w:ins>`/`<w:del>` with `w:id`, `w:author`, `w:date` attributes. Inside `<w:del>`, the text element is `<w:delText>`, not `<w:t>`. A deleted paragraph mark (`<w:pPr><w:rPr><w:del w:id=".." w:author=".." w:date=".."/></w:rPr></w:pPr>`) means "merge this paragraph into the next" — so deleting a paragraph outright is that plus a `<w:del>` around every run. The `<w:del/>` must come before the rPr's other children; their order is schema-enforced.

To produce a clean copy with all tracked changes accepted: `python3 /opt/skills/docx/scripts/accept_changes.py in.docx out.docx`.

Accepting a deleted paragraph mark should join that paragraph to the one below it, so a paragraph whose runs are *all* deleted vanishes. Word does this; `accept_changes.py` and `pandoc --track-changes=accept` don't always. Both fail the same way — they strip the deleted text but leave the emptied paragraph behind, which reads as a stray empty bullet when it was auto-numbered:

- `pandoc --track-changes=accept` never joins the paragraphs.
- `accept_changes.py` (LibreOffice) joins them correctly, except when the deleted paragraph is followed by an empty spacer paragraph.

An empty bullet in either view is an artifact of that view, not a defect in the document. Check paragraph deletions in the XML.

## Comments

Comments require six cross-linked files. Use the helper — directory mode when you'll also be editing `document.xml` (saves an unzip/rezip cycle), `.docx`-direct mode otherwise:

```bash
# Against an already-unpacked directory (preferred when also placing markers)
python3 /opt/skills/docx/scripts/comment.py unpacked/ "Fees & expenses cap is too low"
python3 /opt/skills/docx/scripts/comment.py unpacked/ "Agreed" --parent 0

# Against a .docx directly
python3 /opt/skills/docx/scripts/comment.py contract.docx "This cap is too low" -o annotated.docx
```

The script writes `comments.xml`, `commentsExtended.xml`, `commentsIds.xml`, `commentsExtensible.xml`, the relationships, and the content-type overrides. Comment IDs are auto-assigned. It then prints the `<w:commentRangeStart>`/`<w:commentRangeEnd>`/`<w:commentReference>` snippet to add to `word/document.xml` so the comment anchors to specific text — until you place those markers, the comment exists but is not visible.

## Dependencies

`docx` (npm, preinstalled（本沙箱禁止安装，见末尾补充说明）) · `pandoc` · LibreOffice (`soffice`) · `pdftoppm` (Poppler)

## agent-sandbox 补充说明

本节是 agent-sandbox 加的，说明这个技能在本沙箱里怎么用；和上文冲突时以本节为准。

- **当前目录是 `/opt/workspace`**，脚本用上文写的绝对路径 `/opt/skills/docx/scripts/...` 运行。交付文件放在 `output/` 下，完成后调用 `upload` 上传。
- **依赖都已预装，禁止安装**：不要运行 `npm install`、`pip install`。上文说"require / import 失败时再安装"的地方，在这里改为：失败就如实告诉用户缺什么。
- **Node 脚本**：npm 包装在全局目录，已通过 `NODE_PATH` 配好，脚本放在 `scripts/` 或 `output/` 下都能直接 `require('…')`。用 CommonJS 的 `require`，不要用 ESM 的 `import … from`（ESM 不读 `NODE_PATH`，会找不到模块）；脚本文件用 `.js` 扩展名。
- **LibreOffice**：用 `python3 /opt/skills/docx/scripts/office/soffice.py --headless --convert-to pdf <文件>` 转换（每次用独立的临时配置，可以并发）。转出的 PDF 写在当前目录，用 `--outdir` 指定其他目录。
- **看渲染效果**：上文让你把文档渲染成图片再看。能查看图片就照做；不能查看图片时，至少用文字检查（`pandoc -t plain`、`pdftotext`、`slide_text.py`）确认内容完整、没有乱码。
- **中文字体**：沙箱里只有文泉驿（WenQuanYi Micro Hei / Zen Hei）和 DejaVu 字体。文档里写的字体名由用户的 Office 渲染，本地预览（转 PDF、转图片）时会被替换成文泉驿，字宽可能不同，排版检查要留余量。
- **中文 Word**：上文例子用的 Arial 没有中文字形。给中文单独指定字体，并把语言标成中文：
  ```js
  styles: { default: { document: { run: {
    font: { ascii: "Arial", hAnsi: "Arial", eastAsia: "宋体" },   // 正文常用 宋体，标题常用 黑体
    language: { value: "en-US", eastAsia: "zh-CN" },
    size: 24,                                                      // 小四 12pt；五号是 21
  } } } }
  ```
  标题样式（heading1 …）也要各自写同样形式的 `font`。用户没指定时：正文 宋体 + Arial / Times New Roman，标题 黑体。
- **要配合的其他技能**：写 Word 常要用到下面这些技能，用到哪个再读它的 `SKILL.md`（`/opt/skills/<技能名>/SKILL.md`），不用的不读。它们产出的中间文件（图片、数据）放在 `assets/` 或 `scripts/` 下，不要放进 `output/`，否则会被当成交付文件。

  | 需要 | 技能 | 怎么接到 Word 里 |
  |---|---|---|
  | 要提取全文、分段、导入知识库，或识别图片里的文字 | `doc-ingest` | 不用本技能的读取方法，直接 `doc-ingest extract 文件`，再按它的步骤分段和检查 |
  | 图表 | `data-visualization` | Word 这里没有可用的原生图表：用 matplotlib 画成 PNG（宽约 6.3 英寸、`dpi=200`，中文字体按它的说明）存到 `assets/`，用 `ImageRun` 插入（要写 `type: "png"`），宽度不超过版心 |
  | 流程图、架构图、示意图 | `svg-creation` | 画好 SVG 后用 `svgkit.py check 图.svg --width 1600 -o assets/图.png` 渲染成 PNG 再插入 |
  | 配色 | `theme-factory` | 主题色用在标题样式、表头底纹（`shading.fill`）、强调文字上，不带 `#`；字体按它的中文对照 |
  | 用户上传了 Excel、CSV，要写成分析报告 | `analyze` | 先算出结论和数字写进 `scripts/data.json`，生成脚本里的数字都从这个文件来；同一段计算不要反复运行 |
  | 查资料、政策、最新数据 | `web-research` | 查到的事实写进正文，出处放脚注或文末"参考资料" |
  | 素材是 PDF | `pdf` | 用它读出 PDF 的文字和表格。Word 转 PDF 直接用本技能的 `soffice.py`，不需要 pdf 技能 |
  | 明细数据要单独交付 Excel | `xlsx` | Word 里只放汇总表，完整明细按 xlsx 技能做成 Excel 一起交付 |
