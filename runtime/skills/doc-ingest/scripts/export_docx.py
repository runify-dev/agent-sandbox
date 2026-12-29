"""把提取结果（blocks.jsonl、images/）写成 Word。由 doc_ingest.py 的 docx 命令调用"""
import io
import re
import zipfile
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

FONT = "微软雅黑"
TEXT_W, MAX_H = 16.0, 20.0  # 版心宽、图片最高（厘米）
MAX_PX = 1600  # 图片长边超过它就缩小，A4 版心里看不出差别
GREY = RGBColor(0x80, 0x80, 0x80)


def clean(s):
    """去掉 XML 不允许的控制字符，PPT 里的软换行（\\x0b）换成空格"""
    return re.sub(r"[\x00-\x08\x0e-\x1f\ufffe\uffff]", "", s.replace("\x0b", " ").replace("\x0c", " "))


def cells(line):
    return [clean(c.strip().replace("\\|", "|")) for c in re.split(r"(?<!\\)\|", line.strip())[1:-1]]


def set_font(style, size=None, color=None):
    style.font.name = FONT
    style.element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), FONT)
    for k in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
        style.element.rPr.rFonts.attrib.pop(qn(k), None)
    if size:
        style.font.size = Pt(size)
    if color is not None:
        style.font.color.rgb = color


def shade(props, fill):
    e = OxmlElement("w:shd")
    for k, v in (("w:val", "clear"), ("w:color", "auto"), ("w:fill", fill)):
        e.set(qn(k), v)
    props.append(e)


def picture(path):
    """→ (图片数据, 宽, 高)。照片存成 JPEG，截图、有透明底的存成 PNG，取小的；动图只取第一帧"""
    from PIL import Image
    with Image.open(path) as im:
        im.seek(0)
        im.load()
        alpha = im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info
        im = im.convert("RGBA" if alpha else "RGB")
    w, h = im.size
    im.thumbnail((MAX_PX, MAX_PX))
    out = []
    solid = not alpha or im.getchannel("A").getextrema()[0] == 255
    for kind, ok in (("PNG", True), ("JPEG", solid)):
        if ok:
            b = io.BytesIO()
            (im.convert("RGB") if kind == "JPEG" else im).save(b, kind, **({"quality": 85} if kind == "JPEG" else {"optimize": False}))
            out.append(b)
    best = min(out, key=lambda b: b.getbuffer().nbytes)
    best.seek(0)
    return best, w, h


def build(d, content, blocks, levels, out):
    """写出 out，返回 {"images", "repeated", "failed"}。blocks 里带 skip 的（隐藏页、重复页）不写"""
    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21), Cm(29.7)
    sec.left_margin = sec.right_margin = Cm(2.5)
    sec.top_margin = sec.bottom_margin = Cm(2.2)
    set_font(doc.styles["Normal"], 10.5)
    doc.styles["Normal"].paragraph_format.space_after = Pt(4)
    set_font(doc.styles["Title"], 20, RGBColor(0, 0, 0))
    for i, size in enumerate((16, 14, 12, 11, 10.5, 10.5), 1):
        set_font(doc.styles[f"Heading {i}"], size, RGBColor(0x1F, 0x3B, 0x73))
    stat = {"images": 0, "repeated": 0, "failed": []}
    want, used = [], {}  # want: 应该出现在 Word 里的文字，按顺序

    def para(text, style=None):
        text = clean(text)
        want.append(text)
        return doc.add_paragraph(text, style=style)

    row = []  # 正在并排放小图的那一段

    def image(rel, scale):
        path = d / rel
        if not path.is_file():
            stat["failed"].append(rel)
            return
        key = path.read_bytes()
        key = (len(key), hash(key))
        if key in used:  # 每页都有的 logo、反复出现的图标只放一次
            stat["repeated"] += 1
            return
        used[key] = True
        try:
            data, w, h = picture(path)
            # PPT 里的图按它在页面上占的宽度，截图稍微放大一些，不然看不清
            cm = TEXT_W * min(1, scale * (1.3 if scale > 0.2 else 1)) if scale else w * 2.54 / 120
            cm = max(0.6, min(TEXT_W, cm, MAX_H * w / h))
            small = cm <= 5
            if not (small and row and row[1] + cm <= TEXT_W and row[0]._p.getnext() is doc.element.body.sectPr):
                p = doc.add_paragraph()
                p.alignment = WD_ALIGN_PARAGRAPH.LEFT if small else WD_ALIGN_PARAGRAPH.CENTER
                row[:] = [p, 0]
            run = row[0].add_run()
            run.add_picture(data, width=Cm(cm))
            if small:
                row[0].add_run("  ")
            row[1] += cm + 0.3
            stat["images"] += 1
        except Exception:  # EMF、WMF 等 Pillow 打不开的格式
            stat["failed"].append(rel)

    def table(lines):
        rows = [cells(x) for x in lines if not re.fullmatch(r"\s*\|(?:\s*:?-+:?\s*\|)+\s*", x)]
        n = max(map(len, rows))
        t = doc.add_table(rows=len(rows), cols=n, style="Table Grid")
        size = Pt(9 if n <= 6 else 7.5)
        for i, (r, row) in enumerate(zip(rows, t.rows)):
            for v, c in zip(r, row.cells):
                want.append(v)
                p = c.paragraphs[0]
                p.paragraph_format.space_after = Pt(0)
                run = p.add_run(v)
                run.font.size = size
                if i == 0:
                    run.bold = True
                    shade(c._tc.get_or_add_tcPr(), "E8EEF7")
        head = OxmlElement("w:tblHeader")
        t.rows[0]._tr.get_or_add_trPr().append(head)  # 跨页时重复表头
        doc.add_paragraph().paragraph_format.space_after = Pt(2)

    for b in blocks:
        if b.get("skip"):
            continue
        s, kind = content[b["start"]:b["end"]], b["type"]
        if kind == "heading":
            lv = levels.get(b["id"], 1)
            s = re.sub(r"^#+ ", "", s)
            p = para(s, "Title" if lv == 0 else f"Heading {min(max(lv - 1, 1), 6)}")
            if b.get("slide") and lv:
                run = p.add_run(f"　第 {b['page'][0]} 页")
                run.font.size, run.font.color.rgb, run.bold = Pt(9), GREY, False
        elif kind == "code":
            p = para(re.sub(r"\A\s*```[^\n]*\n|\n```\s*\Z", "", s))
            for run in p.runs:
                run.font.name, run.font.size = "Consolas", Pt(9)
            shade(p._p.get_or_add_pPr(), "F4F4F4")
        elif kind == "list":
            for line in s.split("\n"):
                m = re.match(r"(\s*)([-*+])\s+(.*)", line)
                depth = min((len(line) - len(line.lstrip())) // 2, 2)
                if m:
                    para(m[3], "List Bullet" + ("" if not depth else f" {depth + 1}"))
                elif line.strip():
                    para(line.strip()).paragraph_format.left_indent = Cm(0.75 * (depth + 1))
        else:
            rows = []
            for line in s.split("\n") + [""]:
                if kind == "table" and line.lstrip().startswith("|"):
                    rows.append(line)
                    continue
                if rows:
                    table(rows)
                    rows = []
                m = re.fullmatch(r"\s*!\[[^\]]*\]\(([^)]+)\)\s*", line)
                if m:
                    image(m[1], b.get("scale"))
                elif line.strip():
                    p = para(line.strip())
                    if kind == "image" and line.startswith("图中文字："):
                        for run in p.runs:
                            run.font.size, run.font.color.rgb = Pt(8), GREY
    tmp = Path(str(out) + ".tmp")
    doc.save(tmp)
    lost = verify(tmp, want)
    tmp.replace(out)
    return {**stat, "lost": lost}


def verify(path, want):
    """重新打开写好的文件，按顺序逐段核对文字，返回没找到的"""
    with zipfile.ZipFile(path) as z:
        if z.testzip():
            return ["文件损坏"]
    doc = Document(path)

    def flat(s):
        return re.sub(r"\s+", "", s)
    have = flat("".join(t.text or "" for t in doc.element.body.iter(qn("w:t"))))
    pos, lost = 0, []
    for s in map(flat, want):
        k = have.find(s, pos)
        if k < 0:
            lost.append(s[:30])
        else:
            pos = k + len(s)
    return lost
