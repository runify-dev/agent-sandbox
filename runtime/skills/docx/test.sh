#!/bin/sh
# docx 技能的测试（agent-sandbox 加的，不是上游文件）：构建镜像时用沙箱用户运行，失败则构建失败。
# 覆盖 SKILL.md 里的主流程：docx-js 生成中文文档 → validate.py → soffice.py 转 PDF → comment.py / merge_runs.py
set -eu
s=/opt/skills/docx/scripts
t=$(mktemp -d)
trap 'rm -rf "$t"' EXIT
cd "$t"
fail() { echo "docx 测试失败：$1" >&2; cat "$t/log" >&2 2>/dev/null || true; exit 1; }

cat > gen.js <<'JS'
const fs = require("fs");
const { Document, Packer, Paragraph, TextRun, HeadingLevel, Table, TableRow, TableCell, WidthType, Footer, PageNumber, AlignmentType } = require("docx");
const font = { ascii: "Arial", hAnsi: "Arial", eastAsia: "宋体" };
const cell = (t) => new TableCell({ width: { size: 4680, type: WidthType.DXA }, children: [new Paragraph(t)] });
const doc = new Document({
  styles: {
    default: { document: { run: { font, size: 24, language: { value: "en-US", eastAsia: "zh-CN" } } } },
    paragraphStyles: [{ id: "Heading1", name: "Heading 1", basedOn: "Normal", next: "Normal", quickFormat: true,
      run: { font: { ascii: "Arial", hAnsi: "Arial", eastAsia: "黑体" }, size: 32, bold: true },
      paragraph: { spacing: { before: 240, after: 240 }, outlineLevel: 0 } }],
  },
  sections: [{
    properties: { page: { size: { width: 11906, height: 16838 }, margin: { top: 1440, right: 1440, bottom: 1440, left: 1440 } } },
    footers: { default: new Footer({ children: [new Paragraph({ alignment: AlignmentType.CENTER, children: [new TextRun({ children: ["第 ", PageNumber.CURRENT, " 页"] })] })] }) },
    children: [
      new Paragraph({ heading: HeadingLevel.HEADING_1, children: [new TextRun("季度经营报告")] }),
      new Paragraph({ children: [new TextRun("本季度收入同比增长 12%，"), new TextRun("这是同一段里的第二个 run。")] }),
      new Table({ width: { size: 9360, type: WidthType.DXA }, columnWidths: [4680, 4680],
        rows: [new TableRow({ children: [cell("地区"), cell("收入")] }), new TableRow({ children: [cell("华东"), cell("120 万")] })] }),
    ],
  }],
});
Packer.toBuffer(doc).then((b) => fs.writeFileSync("报告.docx", b));
JS
node gen.js > log 2>&1 || fail "docx-js 生成文档（require('docx') 要能直接找到）"

python3 "$s/office/validate.py" 报告.docx > log 2>&1 || fail "validate.py 没通过"

python3 "$s/office/soffice.py" --headless --convert-to pdf 报告.docx > log 2>&1 || fail "soffice.py 转 PDF"
pdftotext 报告.pdf - | grep -q "季度经营报告" || fail "PDF 里没有中文标题"
pdffonts 报告.pdf | grep -q WenQuanYi || fail "PDF 没有用文泉驿渲染中文"

python3 "$s/comment.py" 报告.docx "这个数字要再核对" -o 批注.docx > log 2>&1 || fail "comment.py 加批注"
python3 -I -c 'import zipfile,sys; z = zipfile.ZipFile(sys.argv[1]); assert "这个数字要再核对" in z.read("word/comments.xml").decode()' 批注.docx \
    || fail "批注没写进 comments.xml"
python3 "$s/merge_runs.py" 报告.docx -o merged.docx > log 2>&1 || fail "merge_runs.py"
python3 "$s/office/validate.py" merged.docx > log 2>&1 || fail "merge_runs.py 的输出没通过 validate.py"

echo "docx ok"
