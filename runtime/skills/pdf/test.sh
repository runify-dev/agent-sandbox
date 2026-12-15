#!/bin/sh
# pdf 技能的测试（agent-sandbox 加的，不是上游文件）：构建镜像时用沙箱用户运行，失败则构建失败。
# 覆盖 SKILL.md / FORMS.md 里的主流程：reportlab 写中文 → pypdf / qpdf 合并 → pdfplumber 读表 → 表单脚本 → pdf-lib
set -eu
s=/opt/skills/pdf/scripts
t=$(mktemp -d)
trap 'rm -rf "$t"' EXIT
cd "$t"
fail() { echo "pdf 测试失败：$1" >&2; cat "$t/log" >&2 2>/dev/null || true; exit 1; }

python3 -I - > log 2>&1 <<'PY' || fail "reportlab 生成中文 PDF 和表单"
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import SimpleDocTemplate, Paragraph, Table
from reportlab.pdfgen import canvas
pdfmetrics.registerFont(TTFont("WQY", "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc", subfontIndex=0))
styles = getSampleStyleSheet()
for n in ("Normal", "Title"):
    styles[n].fontName = "WQY"
    styles[n].wordWrap = "CJK"
doc = SimpleDocTemplate("报告.pdf", pagesize=A4)
doc.build([Paragraph("季度经营报告", styles["Title"]), Paragraph("中文段落自动换行。" * 20, styles["Normal"]),
           Table([["地区", "收入"], ["华东", "120"]], style=[("FONTNAME", (0, 0), (-1, -1), "WQY"), ("GRID", (0, 0), (-1, -1), 0.5, "black")])])
c = canvas.Canvas("表单.pdf", pagesize=A4)
c.setFont("WQY", 12)
c.drawString(72, 760, "姓名：")
c.acroForm.textfield(name="name", x=120, y=750, width=200, height=20)
c.acroForm.checkbox(name="agree", x=120, y=710, size=14)
c.save()
PY
pdftotext 报告.pdf - | grep -q "季度经营报告" || fail "PDF 里没有中文文字"
pdffonts 报告.pdf | grep -qiE "wenquanyi|wqy" || fail "PDF 没有嵌入文泉驿字体：$(pdffonts 报告.pdf)"

python3 -I - > log 2>&1 <<'PY' || fail "pypdf 合并 / pdfplumber 读表"
from pypdf import PdfReader, PdfWriter
import pdfplumber
w = PdfWriter()
for f in ("报告.pdf", "表单.pdf"):
    for p in PdfReader(f).pages:
        w.add_page(p)
w.write("merged.pdf")
assert len(PdfReader("merged.pdf").pages) == 2
with pdfplumber.open("报告.pdf") as pdf:
    rows = [r for p in pdf.pages for tb in p.extract_tables() for r in tb]
assert ["华东", "120"] in rows, rows
PY
qpdf --empty --pages 报告.pdf 表单.pdf -- q.pdf > log 2>&1 || fail "qpdf 合并"

python3 "$s/check_fillable_fields.py" 表单.pdf > log 2>&1 || fail "check_fillable_fields.py"
grep -qi "has fillable" log || fail "check_fillable_fields.py 没认出可填表单"
python3 "$s/extract_form_field_info.py" 表单.pdf fields.json > log 2>&1 || fail "extract_form_field_info.py"
python3 -I - <<'PY' || fail "生成 field_values.json"
import json
f = {x["field_id"]: x for x in json.load(open("fields.json"))}
json.dump([{"field_id": "name", "page": 1, "value": "张三"},
           {"field_id": "agree", "page": 1, "value": f["agree"]["checked_value"]}], open("values.json", "w"), ensure_ascii=False)
PY
python3 "$s/fill_fillable_fields.py" 表单.pdf values.json filled.pdf > log 2>&1 || fail "fill_fillable_fields.py"
python3 -I -c 'from pypdf import PdfReader; v = PdfReader("filled.pdf").get_fields()["name"].get("/V"); assert v == "张三", v' \
    || fail "表单没填进去"
mkdir img
python3 "$s/convert_pdf_to_images.py" filled.pdf img > log 2>&1 || fail "convert_pdf_to_images.py"
ls img/*.png > /dev/null 2>&1 || fail "convert_pdf_to_images.py 没生成图片"

cat > lib.js <<'JS'
const { PDFDocument } = require("pdf-lib");
const fs = require("fs");
(async () => {
  const doc = await PDFDocument.load(fs.readFileSync("报告.pdf"));
  doc.addPage();
  fs.writeFileSync("lib.pdf", await doc.save());
})().catch((e) => { console.error(e); process.exit(1); });
JS
node lib.js > log 2>&1 || fail "pdf-lib（require('pdf-lib') 要能直接找到）"
[ "$(pdfinfo lib.pdf | awk '/^Pages:/{print $2}')" = 2 ] || fail "pdf-lib 加页后应该是 2 页"

tesseract --list-langs 2>/dev/null | grep -q chi_sim || fail "tesseract 没有简体中文语言包"

echo "pdf ok"
