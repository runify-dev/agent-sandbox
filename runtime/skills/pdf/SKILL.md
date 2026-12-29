---
name: pdf
description: "处理 PDF 文件：读取和提取文字、表格、图片，合并、拆分、旋转、加水印、加密解密，用 reportlab 生成 PDF，填写 PDF 表单，扫描件 OCR（中文 chi_sim）。用户提到 PDF 文件或要生成 PDF 时使用。 Use this skill whenever the user wants to do anything with PDF files. This includes reading or extracting text/tables from PDFs, combining or merging multiple PDFs into one, splitting PDFs apart, rotating pages, adding watermarks, creating new PDFs, filling PDF forms, encrypting/decrypting PDFs, extracting images, and OCR on scanned PDFs to make them searchable. If the user mentions a .pdf file or asks to produce one, use this skill."
related: docx, data-visualization, theme-factory, canvas-design, xlsx, analyze, doc-ingest
license: Complete terms in LICENSE.txt
---
<!--
本文件改编自 Anthropic 的 pdf 技能（https://github.com/anthropics/skills/tree/c82f95bc9d46711013adb11f692bcd915f559ce0/skills/pdf），Apache License 2.0，许可证见同目录 LICENSE.txt。
agent-sandbox 的修改：frontmatter 加了 related（常配合的技能，ctx skills 搜索结果里列出）；补充说明末尾加了“要配合的其他技能”一表；description 前加了中文描述（ctx skills 搜索用）；脚本路径改成 /opt/skills/pdf/ 下的绝对路径；
"依赖缺了就安装"改成禁止安装（依赖都预装在镜像里）；末尾加了"agent-sandbox 补充说明"一节。OCR 处加了指向 doc-ingest 的说明。正文其余内容未改。
-->

# PDF Processing Guide

## Overview

This guide covers essential PDF processing operations using Python libraries and command-line tools. For advanced features, JavaScript libraries, and detailed examples, see REFERENCE.md. If you need to fill out a PDF form, read FORMS.md and follow its instructions.

## Quick Start

```python
from pypdf import PdfReader, PdfWriter

# Read a PDF
reader = PdfReader("document.pdf")
print(f"Pages: {len(reader.pages)}")

# Extract text
text = ""
for page in reader.pages:
    text += page.extract_text()
```

## Python Libraries

### pypdf - Basic Operations

#### Merge PDFs
```python
from pypdf import PdfWriter, PdfReader

writer = PdfWriter()
for pdf_file in ["doc1.pdf", "doc2.pdf", "doc3.pdf"]:
    reader = PdfReader(pdf_file)
    for page in reader.pages:
        writer.add_page(page)

with open("merged.pdf", "wb") as output:
    writer.write(output)
```

#### Split PDF
```python
reader = PdfReader("input.pdf")
for i, page in enumerate(reader.pages):
    writer = PdfWriter()
    writer.add_page(page)
    with open(f"page_{i+1}.pdf", "wb") as output:
        writer.write(output)
```

#### Extract Metadata
```python
reader = PdfReader("document.pdf")
meta = reader.metadata
print(f"Title: {meta.title}")
print(f"Author: {meta.author}")
print(f"Subject: {meta.subject}")
print(f"Creator: {meta.creator}")
```

#### Rotate Pages
```python
reader = PdfReader("input.pdf")
writer = PdfWriter()

page = reader.pages[0]
page.rotate(90)  # Rotate 90 degrees clockwise
writer.add_page(page)

with open("rotated.pdf", "wb") as output:
    writer.write(output)
```

### pdfplumber - Text and Table Extraction

#### Extract Text with Layout
```python
import pdfplumber

with pdfplumber.open("document.pdf") as pdf:
    for page in pdf.pages:
        text = page.extract_text()
        print(text)
```

#### Extract Tables
```python
with pdfplumber.open("document.pdf") as pdf:
    for i, page in enumerate(pdf.pages):
        tables = page.extract_tables()
        for j, table in enumerate(tables):
            print(f"Table {j+1} on page {i+1}:")
            for row in table:
                print(row)
```

#### Advanced Table Extraction
```python
import pandas as pd

with pdfplumber.open("document.pdf") as pdf:
    all_tables = []
    for page in pdf.pages:
        tables = page.extract_tables()
        for table in tables:
            if table:  # Check if table is not empty
                df = pd.DataFrame(table[1:], columns=table[0])
                all_tables.append(df)

# Combine all tables
if all_tables:
    combined_df = pd.concat(all_tables, ignore_index=True)
    combined_df.to_excel("extracted_tables.xlsx", index=False)
```

### reportlab - Create PDFs

#### Basic PDF Creation
```python
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

c = canvas.Canvas("hello.pdf", pagesize=letter)
width, height = letter

# Add text
c.drawString(100, height - 100, "Hello World!")
c.drawString(100, height - 120, "This is a PDF created with reportlab")

# Add a line
c.line(100, height - 140, 400, height - 140)

# Save
c.save()
```

#### Create PDF with Multiple Pages
```python
from reportlab.lib.pagesizes import letter
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, PageBreak
from reportlab.lib.styles import getSampleStyleSheet

doc = SimpleDocTemplate("report.pdf", pagesize=letter)
styles = getSampleStyleSheet()
story = []

# Add content
title = Paragraph("Report Title", styles['Title'])
story.append(title)
story.append(Spacer(1, 12))

body = Paragraph("This is the body of the report. " * 20, styles['Normal'])
story.append(body)
story.append(PageBreak())

# Page 2
story.append(Paragraph("Page 2", styles['Heading1']))
story.append(Paragraph("Content for page 2", styles['Normal']))

# Build PDF
doc.build(story)
```

#### Subscripts and Superscripts

**IMPORTANT**: Never use Unicode subscript/superscript characters (₀₁₂₃₄₅₆₇₈₉, ⁰¹²³⁴⁵⁶⁷⁸⁹) in ReportLab PDFs. The built-in fonts do not include these glyphs, causing them to render as solid black boxes.

Instead, use ReportLab's XML markup tags in Paragraph objects:
```python
from reportlab.platypus import Paragraph
from reportlab.lib.styles import getSampleStyleSheet

styles = getSampleStyleSheet()

# Subscripts: use <sub> tag
chemical = Paragraph("H<sub>2</sub>O", styles['Normal'])

# Superscripts: use <super> tag
squared = Paragraph("x<super>2</super> + y<super>2</super>", styles['Normal'])
```

For canvas-drawn text (not Paragraph objects), manually adjust font the size and position rather than using Unicode subscripts/superscripts.

## Command-Line Tools

### pdftotext (poppler-utils)
```bash
# Extract text
pdftotext input.pdf output.txt

# Extract text preserving layout
pdftotext -layout input.pdf output.txt

# Extract specific pages
pdftotext -f 1 -l 5 input.pdf output.txt  # Pages 1-5
```

### qpdf
```bash
# Merge PDFs
qpdf --empty --pages file1.pdf file2.pdf -- merged.pdf

# Split pages
qpdf input.pdf --pages . 1-5 -- pages1-5.pdf
qpdf input.pdf --pages . 6-10 -- pages6-10.pdf

# Rotate pages
qpdf input.pdf output.pdf --rotate=+90:1  # Rotate page 1 by 90 degrees

# Remove password
qpdf --password=mypassword --decrypt encrypted.pdf decrypted.pdf
```

### pdftk (if available)
```bash
# Merge
pdftk file1.pdf file2.pdf cat output merged.pdf

# Split
pdftk input.pdf burst

# Rotate
pdftk input.pdf rotate 1east output rotated.pdf
```

## Common Tasks

### Extract Text from Scanned PDFs
```python
# pytesseract and pdf2image are preinstalled (agent-sandbox); for Chinese use lang="chi_sim+eng"
import pytesseract
from pdf2image import convert_from_path

# Convert PDF to images
images = convert_from_path('scanned.pdf')

# OCR each page
text = ""
for i, image in enumerate(images):
    text += f"Page {i+1}:\n"
    text += pytesseract.image_to_string(image, lang="chi_sim+eng")
    text += "\n\n"

print(text)
```

### Add Watermark
```python
from pypdf import PdfReader, PdfWriter

# Create watermark (or load existing)
watermark = PdfReader("watermark.pdf").pages[0]

# Apply to all pages
reader = PdfReader("document.pdf")
writer = PdfWriter()

for page in reader.pages:
    page.merge_page(watermark)
    writer.add_page(page)

with open("watermarked.pdf", "wb") as output:
    writer.write(output)
```

### Extract Images
```bash
# Using pdfimages (poppler-utils)
pdfimages -j input.pdf output_prefix

# This extracts all images as output_prefix-000.jpg, output_prefix-001.jpg, etc.
```

### Password Protection
```python
from pypdf import PdfReader, PdfWriter

reader = PdfReader("input.pdf")
writer = PdfWriter()

for page in reader.pages:
    writer.add_page(page)

# Add password
writer.encrypt("userpassword", "ownerpassword")

with open("encrypted.pdf", "wb") as output:
    writer.write(output)
```

## Quick Reference

| Task | Best Tool | Command/Code |
|------|-----------|--------------|
| Merge PDFs | pypdf | `writer.add_page(page)` |
| Split PDFs | pypdf | One page per file |
| Extract text | pdfplumber | `page.extract_text()` |
| Extract tables | pdfplumber | `page.extract_tables()` |
| Create PDFs | reportlab | Canvas or Platypus |
| Command line merge | qpdf | `qpdf --empty --pages ...` |
| OCR scanned PDFs | `doc-ingest` 技能（agent-sandbox） | `doc-ingest extract file.pdf`，见末尾补充说明 |
| Fill PDF forms | pdf-lib or pypdf (see FORMS.md) | See FORMS.md |

## Next Steps

- For advanced pypdfium2 usage, see REFERENCE.md
- For JavaScript libraries (pdf-lib), see REFERENCE.md
- If you need to fill out a PDF form, follow the instructions in FORMS.md
- For troubleshooting guides, see REFERENCE.md

## agent-sandbox 补充说明

本节是 agent-sandbox 加的，说明这个技能在本沙箱里怎么用；和上文冲突时以本节为准。

- **当前目录是 `/opt/workspace`**，脚本用上文写的绝对路径 `/opt/skills/pdf/scripts/...` 运行。交付文件放在 `output/` 下，完成后调用 `upload` 上传。
- **依赖都已预装，禁止安装**：不要运行 `npm install`、`pip install`。上文说"require / import 失败时再安装"的地方，在这里改为：失败就如实告诉用户缺什么。
- **Node 脚本**：npm 包装在全局目录，已通过 `NODE_PATH` 配好，脚本放在 `scripts/` 或 `output/` 下都能直接 `require('…')`。用 CommonJS 的 `require`，不要用 ESM 的 `import … from`（ESM 不读 `NODE_PATH`，会找不到模块）；脚本文件用 `.js` 扩展名。
- **LibreOffice**：用 `python3 /opt/skills/pdf/scripts/office/soffice.py --headless --convert-to pdf <文件>` 转换（每次用独立的临时配置，可以并发）。转出的 PDF 写在当前目录，用 `--outdir` 指定其他目录。
- **看渲染效果**：上文让你把文档渲染成图片再看。能查看图片就照做；不能查看图片时，至少用文字检查（`pandoc -t plain`、`pdftotext`、`slide_text.py`）确认内容完整、没有乱码。
- **中文字体**：沙箱里只有文泉驿（WenQuanYi Micro Hei / Zen Hei）和 DejaVu 字体。文档里写的字体名由用户的 Office 渲染，本地预览（转 PDF、转图片）时会被替换成文泉驿，字宽可能不同，排版检查要留余量。
- **reportlab 写中文**：内置字体没有中文字形，中文会变成黑块或空白。先注册文泉驿字体，再在样式里用它：
  ```python
  from reportlab.pdfbase import pdfmetrics
  from reportlab.pdfbase.ttfonts import TTFont
  pdfmetrics.registerFont(TTFont("WQY", "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc", subfontIndex=0))
  pdfmetrics.registerFont(TTFont("WQY-Bold", "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc", subfontIndex=0))
  c.setFont("WQY", 12)                          # canvas
  styles["Normal"].fontName = "WQY"             # Platypus：Normal、Title、Heading1… 每个用到的样式都要改
  ```
  中文段落在 Paragraph 里要能自动换行，给样式加 `wordWrap="CJK"`。
- **OCR**：把扫描件、图片转成文字用 `doc-ingest` 技能（RapidOCR，中文识别率更高，能还原表格和双栏），不要用上文的 pytesseract 示例。只有要给扫描件加一层可搜索的文字、输出仍是 PDF 时才用 `pytesseract.image_to_pdf_or_hocr(image, lang="chi_sim+eng", extension="pdf")`；`pytesseract`、`pdf2image` 已预装。
- FORMS.md 里的 `convert_pdf_to_images.py <pdf> <目录>` 不会创建输出目录，先 `mkdir -p <目录>`。
- **命令行**：`qpdf`、`pdftotext`、`pdfimages`、`pdftoppm` 可用；`pdftk` 没有安装，用 qpdf 或 pypdf 代替。
- **没有 PyMuPDF（fitz）**，不要安装；渲染页面用 `pdftoppm` 或 pypdfium2。
- REFERENCE.md 里 pdf-lib 的例子是 ESM 写法（`import { PDFDocument } from 'pdf-lib'`），在这里改成 `const { PDFDocument } = require('pdf-lib')`。
- **要配合的其他技能**：生成 PDF 常要用到下面这些技能，用到哪个再读它的 `SKILL.md`（`/opt/skills/<技能名>/SKILL.md`），不用的不读。它们产出的中间文件（图片、数据）放在 `assets/` 或 `scripts/` 下，不要放进 `output/`，否则会被当成交付文件。

  | 需要 | 技能 | 怎么接到 PDF 里 |
  |---|---|---|
  | 要提取全文、分段、导入知识库，或识别扫描件、图片里的文字 | `doc-ingest` | 不用本技能的读取方法，直接 `doc-ingest extract 文件`，再按它的步骤分段和检查 |
  | 排版复杂的报告（目录、页眉页脚、多级标题、长表格） | `docx` | 先按 docx 技能做成 Word，再用 `soffice.py --convert-to pdf` 转 PDF，比用 reportlab 手排省事 |
  | 图表 | `data-visualization` | 用 matplotlib 画成 PNG（`dpi=200`）存到 `assets/`，reportlab 里用 `platypus.Image(路径, width, height)` 插入，宽度不超过页面可用宽度 |
  | 配色 | `theme-factory` | 颜色用在标题、表头底纹、强调文字上；中文字体只有文泉驿，按上文注册 |
  | 海报、封面、宣传单这类视觉作品 | `canvas-design` | 直接按它的步骤输出 PDF，不用本技能排版 |
  | PDF 里的表格要交付成 Excel | `xlsx` | 用上文的 pdfplumber 提取表格，再按 xlsx 技能写成规范的 Excel |
  | 用户上传了数据，要做成 PDF 报告 | `analyze` | 先算出结论和数字写进 `scripts/data.json`，再排版 |
