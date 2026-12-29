"""Word、PPT、Excel、HTML、EPUB → 页面块（和 parse_pdf 的输出同一种格式）。直接读文件里的文字，不经过 OCR；
插在文档里的图片用 RapidOCR 识别图中文字。老格式（.doc .ppt .xls .rtf .odt …）先用 LibreOffice 转成新格式。
"""
import html
import posixpath
import re
import subprocess
import tempfile
import zipfile
from pathlib import Path

import parse_pdf

CONVERT = {".doc": "docx", ".rtf": "docx", ".odt": "docx", ".ppt": "pptx", ".odp": "pptx", ".xls": "xlsx", ".ods": "xlsx"}
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"


def convert(src, ext, tmp):
    """LibreOffice 转格式。每次用单独的配置目录，几个转换同时跑不会互相卡住"""
    out = Path(tmp) / "out"
    # 转成 document.xxx 再处理：文件名里有特殊字符也不影响
    copy = Path(tmp) / ("document" + ext)
    copy.write_bytes(Path(src).read_bytes())
    try:
        r = subprocess.run(["soffice", f"-env:UserInstallation=file://{tmp}/profile", "--headless", "--convert-to", CONVERT[ext],
                            "--outdir", str(out), str(copy)], capture_output=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise RuntimeError(f"{ext} 转换失败：{type(e).__name__}") from None
    got = out / ("document." + CONVERT[ext])
    if not got.is_file():
        raise RuntimeError(f"{ext} 转换失败，文件可能损坏或加了密码：{r.stderr.decode('utf-8', 'replace')[-200:]}")
    return got


class Pictures:
    """存图片并识别图中的文字"""

    def __init__(self, d):
        self.dir, self.cache, self.n, self.names = d / "images", d / "parts", 0, {}
        self.dir.mkdir(parents=True, exist_ok=True)

    def block(self, data, ext, page=None):
        ext = (ext or "png").lower().lstrip(".").replace("jpeg", "jpg")
        if ext not in ("png", "jpg", "gif", "bmp", "tif", "tiff", "webp"):
            return None  # EMF、WMF 矢量图认不了，也没法在知识库里显示
        segs = parse_pdf.read_picture(data, self.cache)
        key = hash(data)
        if key not in self.names:
            self.n += 1
            self.names[key] = f"{f'p{page}_' if page else ''}img{self.n}.{ext}"
            (self.dir / self.names[key]).write_bytes(data)
        c = [{"type": "image_body", "image_path": "images/" + self.names[key]}]
        rows = [" ".join(q["t"] for q in sorted(r, key=lambda q: q["b"][0])) for r in parse_pdf.rows_of(segs)]
        if sum(parse_pdf.is_code(t, True) for t in rows) and sum(parse_pdf.is_code(t) for t in rows) >= 0.6 * len(rows):
            return {"type": "code", "content": "\n".join(rows), "ocr": True}
        return {"type": "image", "content": c, "segs": segs}


def add_captions(pages, every=True):
    """给图片配上图中文字。every 为假时，页面自己有足够的文字，软件截图里的字（按钮、菜单、演示数据）就不入库，只留底。
    左侧菜单这类词会在很多张截图里反复出现，要看完全部图片才认得出"""
    pics = [b for p in pages for b in p["blocks"] if b.get("segs")]
    seen = {}
    for b in pics:
        if parse_pdf.is_screenshot(b["segs"]):
            for q in b["segs"]:
                k = parse_pdf.menu_key(q["t"])
                if k and parse_pdf.width_of(k) <= 8:
                    seen.setdefault(k, set()).add(b["content"][0]["image_path"])
    menu = {k for k, v in seen.items() if len(v) >= 4}
    for p in pages:
        own = sum(len(re.findall(r"\w", str(b["content"]))) for b in p["blocks"] if b["type"] in ("text", "list", "code"))
        for b in list(p["blocks"]):
            segs = b.pop("segs", None)
            text = parse_pdf.picture_text(segs, menu) if segs else ""
            if len(re.sub(r"\W", "", text)) < 4:
                continue
            if not every and own >= 60 and parse_pdf.is_screenshot(segs):
                p["blocks"].append({"type": "screenshot_text", "content": text})
                continue
            b["content"].append({"type": "image_caption", "content": "图中文字：" + text})
            b["ocr"] = True


def table_block(rows, caption=""):
    """rows: [[(文字, 占几行, 占几列)…]…]"""
    if not any(t.strip() for r in rows for t, _, _ in r):
        return None
    body = "".join("<tr>" + "".join(f'<td rowspan="{a}" colspan="{b}">{html.escape(t)}</td>' for t, a, b in r) + "</tr>" for r in rows if r)
    c = [{"type": "table_caption", "content": caption}] if caption else []
    return {"type": "table", "content": c + [{"type": "table_body", "content": f"<table>{body}</table>"}]}


# ---------------------------------------------------------------- Word

CN = "零一二三四五六七八九"


def cn_num(n):
    if n < 10:
        return CN[n]
    if n < 20:
        return "十" + (CN[n - 10] if n > 10 else "")
    if n < 100:
        return CN[n // 10] + "十" + (CN[n % 10] if n % 10 else "")
    if n < 1000:
        rest = n % 100
        return CN[n // 100] + "百" + ("" if not rest else ("零" + CN[rest] if rest < 10 else ("一" if rest < 20 else "") + cn_num(rest)))
    return str(n)


def roman(n):
    out = ""
    for v, s in ((1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"), (50, "l"), (40, "xl"), (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i")):
        while n >= v:
            out, n = out + s, n - v
    return out


def letters(n):
    return chr(97 + (n - 1) % 26) * ((n - 1) // 26 + 1) if n > 0 else ""


def number_as(fmt, n):
    return {"upperRoman": lambda: roman(n).upper(), "lowerRoman": lambda: roman(n), "upperLetter": lambda: letters(n).upper(), "lowerLetter": lambda: letters(n),
            "chineseCounting": lambda: cn_num(n), "chineseCountingThousand": lambda: cn_num(n), "japaneseCounting": lambda: cn_num(n), "taiwaneseCountingThousand": lambda: cn_num(n),
            "decimalZero": lambda: f"{n:02d}", "decimalEnclosedCircle": lambda: chr(0x245f + n) if 0 < n <= 20 else str(n),
            "decimalEnclosedCircleChinese": lambda: chr(0x245f + n) if 0 < n <= 20 else str(n)}.get(fmt, lambda: str(n))()


class Numbering:
    """「第一条」「1.2.3」常是 Word 自动编的，不在文字里，要自己数出来"""

    def __init__(self, doc):
        self.abs, self.num, self.count, self.started = {}, {}, {}, set()
        try:
            root = doc.part.numbering_part._element
        except (KeyError, NotImplementedError, AttributeError):
            return
        for x in root.findall(W + "abstractNum"):
            lv = {}
            for y in x.findall(W + "lvl"):
                lv[int(y.get(W + "ilvl"))] = self.level(y)
            self.abs[x.get(W + "abstractNumId")] = lv
        for x in root.findall(W + "num"):
            a = x.find(W + "abstractNumId")
            over = {}
            for y in x.findall(W + "lvlOverride"):
                k = int(y.get(W + "ilvl"))
                if y.find(W + "lvl") is not None:
                    over[k] = self.level(y.find(W + "lvl"))
                elif y.find(W + "startOverride") is not None:
                    over[k] = {"start": int(y.find(W + "startOverride").get(W + "val"))}
            self.num[x.get(W + "numId")] = (a.get(W + "val") if a is not None else None, over)

    @staticmethod
    def level(y):
        def val(tag, default):
            e = y.find(W + tag)
            return default if e is None else e.get(W + "val", default)
        return {"start": int(val("start", "1")), "fmt": val("numFmt", "decimal"), "text": val("lvlText", ""), "legal": y.find(W + "isLgl") is not None}

    def label(self, num, k):
        """→ (编号文字, 是不是项目符号)"""
        if num not in self.num:
            return "", False
        a, over = self.num[num]
        levels = {i: {**v, **over.get(i, {})} for i, v in self.abs.get(a, {}).items()}
        if k not in levels:
            return "", False
        # 同一个抽象编号的各处接着数；带重新开始标记的 num 第一次出现时重数
        n = self.count.setdefault(a, {})
        if "start" in over.get(k, {}) and (num, k) not in self.started:
            n.pop(k, None)
        self.started.add((num, k))
        n[k] = n[k] + 1 if k in n else levels[k]["start"]
        for i in [i for i in n if i > k]:
            del n[i]
        lv = levels[k]
        if lv["fmt"] == "bullet":
            return "", True
        if lv["fmt"] == "none":
            return "", False

        def sub(m):
            i = int(m[1]) - 1
            v = n.setdefault(i, levels.get(i, {"start": 1})["start"])
            return number_as("decimal" if lv["legal"] else levels.get(i, lv)["fmt"], v)
        return re.sub(r"%(\d)", sub, lv["text"]), False


def math_text(e):
    """公式里的结构尽量用普通写法表示"""
    tag = e.tag.rsplit("}", 1)[-1]

    def part(name):
        x = e.find(M + name)
        return "" if x is None else "".join(math_text(c) for c in x)
    if tag == "t":
        return e.text or ""
    if tag == "f":
        a, b = part("num"), part("den")
        return f"{a if len(a) < 2 or a.isalnum() else f'({a})'}/{b if len(b) < 2 or b.isalnum() else f'({b})'}"
    if tag in ("sSup", "sSub", "sSubSup"):
        sub, sup = part("sub"), part("sup")
        return part("e") + (f"_{sub}" if sub else "") + (f"^{sup if len(sup) < 2 else f'({sup})'}" if sup else "")
    if tag == "rad":
        return f"√({part('e')})"
    if tag == "d":
        return f"({''.join(math_text(c) for c in e if not c.tag.endswith('dPr'))})"
    return "".join(math_text(c) for c in e if not c.tag.endswith("Pr"))


class Docx:
    def __init__(self, src, d):
        import docx
        self.doc = docx.Document(str(src))
        self.pics, self.blocks, self.numbers = Pictures(d), [], Numbering(self.doc)
        self.styles = {s.style_id: s for s in self.doc.styles}
        self.notes = self.read_notes()

    def read_notes(self):
        out = {}
        for rel in self.doc.part.rels.values():
            kind = rel.reltype.rsplit("/", 1)[-1]
            if kind in ("footnotes", "endnotes") and not rel.is_external:
                from lxml import etree
                root = etree.fromstring(rel.target_part.blob, etree.XMLParser(resolve_entities=False, no_network=True))
                for x in root:
                    if x.get(W + "type") in (None, "normal"):
                        out[(kind[:-1], x.get(W + "id"))] = "".join(t.text or "" for t in x.iter(W + "t")).strip()
        return out

    def chain(self, sid):
        """样式和它继承的样式"""
        seen = set()
        while sid and sid in self.styles and sid not in seen:
            seen.add(sid)
            s = self.styles[sid]._element
            yield s
            b = s.find(W + "basedOn")
            sid = b.get(W + "val") if b is not None else None

    def prop(self, p, path):
        """段落自己的属性优先，没有再找样式"""
        ppr = p.find(W + "pPr")
        sid = None
        if ppr is not None:
            x = ppr.find("/".join(W + t for t in path))
            if x is not None:
                return x
            s = ppr.find(W + "pStyle")
            sid = s.get(W + "val") if s is not None else None
        for s in self.chain(sid):
            x = s.find("/".join([W + "pPr"] + [W + t for t in path]))
            if x is not None:
                return x
        return None

    def text(self, e, out, drawings):
        """按顺序收集文字；删除的修订、域代码不要；文本框和图片单独返回"""
        for c in e:
            t = c.tag
            if not isinstance(t, str) or t in (W + "del", W + "moveFrom", W + "instrText", W + "pPr", W + "rPr", MC + "Fallback"):
                continue
            if t == W + "t":
                out.append(c.text or "")
            elif t == W + "tab":
                out.append(" ")
            elif t in (W + "br", W + "cr"):
                if c.get(W + "type") not in ("page", "column"):
                    out.append("\n")
            elif t == W + "noBreakHyphen":
                out.append("-")
            elif t == M + "oMath":
                out.append(math_text(c))
            elif t in (W + "footnoteReference", W + "endnoteReference"):
                n = self.notes.get((t.rsplit("}", 1)[-1][:-9], c.get(W + "id")))
                if n:
                    self.used.append(n)
                    out.append(f"[注{len(self.used)}]")
            elif t in (W + "drawing", W + "pict", W + "object"):
                drawings.append(c)
            else:
                self.text(c, out, drawings)

    def paragraph(self, p, cell=False):
        out, drawings = [], []
        self.text(p, out, drawings)
        t = re.sub(r"[ \t\u3000\xa0]+", " ", "".join(out)).strip()
        label, bullet = "", False
        num = self.prop(p, ["numPr", "numId"])
        if num is not None and num.get(W + "val") not in (None, "0") and t:
            lv = self.prop(p, ["numPr", "ilvl"])
            label, bullet = self.numbers.label(num.get(W + "val"), int(lv.get(W + "val")) if lv is not None else self.style_level(p, num.get(W + "val")))
        if label:
            t = label + ("" if re.search(r"[、）)]$", label) else " ") + t
        if cell:
            return t, drawings
        if t:
            lvl = self.prop(p, ["outlineLvl"])
            lvl = int(lvl.get(W + "val")) if lvl is not None else 9
            sid = p.find(f"{W}pPr/{W}pStyle")
            names = [(s.find(W + "name").get(W + "val") or "").lower() for s in self.chain(sid.get(W + "val") if sid is not None else None) if s.find(W + "name") is not None]
            if not any(names) or not names[0].startswith("toc"):  # Word 生成的目录不要
                if "title" in names:
                    self.blocks.append({"type": "doc_title", "content": t})
                elif lvl < 9:
                    self.blocks.append({"type": "paragraph_title", "level": lvl + 2, "content": t})
                elif bullet:
                    self.blocks.append({"type": "list", "content": ["- " + t]})
                else:
                    self.blocks.append({"type": "text", "content": t, "look": self.look(p, names, bool(label))})
        self.drawn(drawings)

    def style_level(self, p, num):
        """样式里写了编号但没写级别：看编号定义里哪一级绑定了这个样式"""
        s = p.find(f"{W}pPr/{W}pStyle")
        if s is not None and num in self.numbers.num:
            for x in self.doc.part.numbering_part._element.findall(W + "abstractNum"):
                if x.get(W + "abstractNumId") == self.numbers.num[num][0]:
                    for y in x.findall(W + "lvl"):
                        z = y.find(W + "pStyle")
                        if z is not None and z.get(W + "val") == s.get(W + "val"):
                            return int(y.get(W + "ilvl"))
        return 0

    def look(self, p, names, numbered):
        """没用标题样式时，靠外观猜：字号、加粗、居中"""
        size, bold, n = 0, 0, 0
        for r in p.iter(W + "r"):
            k = sum(len(t.text or "") for t in r.iter(W + "t"))
            rp = r.find(W + "rPr")
            sz = rp.find(W + "sz") if rp is not None else None
            b = rp.find(W + "b") if rp is not None else None
            size = max(size, int(float(sz.get(W + "val", 0))) if sz is not None else 0)
            bold += k if b is not None and b.get(W + "val") not in ("0", "false") else 0
            n += k
        jc = self.prop(p, ["jc"])
        return {"size": size, "bold": n > 0 and bold > 0.8 * n, "center": jc is not None and jc.get(W + "val") == "center", "numbered": numbered}

    def drawn(self, drawings):
        for x in drawings:
            for y in x.iter():
                if y.tag == W + "txbxContent":
                    if not any(z.tag == MC + "Fallback" for z in y.iterancestors()):
                        self.body(y)
                elif y.tag in (A + "blip", "{urn:schemas-microsoft-com:vml}imagedata"):
                    rid = y.get(R + "embed") or y.get(R + "id")
                    part = self.doc.part.related_parts.get(rid) if rid else None
                    if part is not None and not any(z.tag == MC + "Fallback" for z in y.iterancestors()):
                        b = self.pics.block(part.blob, str(part.partname).rsplit(".", 1)[-1])
                        if b:
                            self.blocks.append(b)

    def table(self, tbl):
        rows, held, drawings = [], {}, []
        for tr in tbl.iter(W + "tr"):
            if next(tr.iterancestors(W + "tbl")) is not tbl:
                continue
            row, col = [], 0
            g = tr.find(f"{W}trPr/{W}gridBefore")
            if g is not None:
                row.append(["", 1, int(g.get(W + "val"))])
                col += int(g.get(W + "val"))
            cells = [c for c in tr.iter(W + "tc") if next(c.iterancestors(W + "tr")) is tr]
            for tc in cells:
                pr = tc.find(W + "tcPr")
                span = pr.find(W + "gridSpan") if pr is not None else None
                span = int(span.get(W + "val")) if span is not None else 1
                vm = pr.find(W + "vMerge") if pr is not None else None
                if vm is not None and vm.get(W + "val") != "restart" and col in held:
                    held[col][1] += 1
                    col += span
                    continue
                t = []
                for p in tc.iter(W + "p"):  # 嵌套的表格也摊平成文字
                    if any(z.tag == W + "txbxContent" for z in p.iterancestors()):
                        continue
                    s, dr = self.paragraph(p, cell=True)
                    drawings += dr
                    if s:
                        t.append(s)
                cell = [" ".join(t), 1, span]
                if vm is not None:
                    held[col] = cell
                else:
                    held.pop(col, None)
                row.append(cell)
                col += span
            rows.append(row)
        if len(rows) == 1 and len(rows[0]) == 1:  # 只有一格的表格是用来加框的
            t = rows[0][0][0]
            if t:
                self.blocks.append({"type": "text", "content": t})
        else:
            b = table_block(rows)
            if b:
                self.blocks.append(b)
        self.drawn(drawings)

    def body(self, e):
        for c in e:
            if c.tag == W + "p":
                self.paragraph(c)
            elif c.tag == W + "tbl":
                self.table(c)
            elif c.tag in (W + "sdt", W + "ins", W + "customXml", W + "smartTag"):
                g = c.find(f"{W}sdtPr/{W}docPartObj/{W}docPartGallery")
                if g is None or g.get(W + "val") != "Table of Contents":
                    self.body(c.find(W + "sdtContent") if c.tag == W + "sdt" and c.find(W + "sdtContent") is not None else c)

    def run(self):
        self.used = []
        self.body(self.doc.element.body)
        self.guess_headings()
        lists = []
        for b in self.blocks:  # 连着的列表项合成一个列表
            if b["type"] == "list" and lists and lists[-1]["type"] == "list":
                lists[-1]["content"] += b["content"]
            else:
                lists.append(b)
        lists += [{"type": "page_footnote", "content": f"[注{i}] {t}"} for i, t in enumerate(self.used, 1)]
        return [{"page_idx": 0, "blocks": lists}]

    def guess_headings(self):
        """整份没有用标题样式的文档，按外观认标题"""
        if sum(b["type"] == "paragraph_title" for b in self.blocks) >= 2:
            return
        text = [b for b in self.blocks if b["type"] == "text" and "look" in b]
        sizes = {}
        for b in text:
            sizes[b["look"]["size"]] = sizes.get(b["look"]["size"], 0) + len(b["content"])
        body = max(sizes, key=sizes.get, default=0)
        for i, b in enumerate(text):
            t, k = b["content"], b["look"]
            if parse_pdf.width_of(t) > 40 or parse_pdf.END.search(t) or re.search(r"[：:]$", t):
                continue
            m = re.match(r"第[\d一二三四五六七八九十百]+([编篇章节])", t)
            big = body and k["size"] > 1.1 * body
            if i < 3 and big and k["center"] and not m and not any(x["type"] == "doc_title" for x in self.blocks):
                b["type"] = "doc_title"
            elif m:
                b.update(type="paragraph_title", level=3 if m[1] == "节" else 2)
            elif (k["bold"] or big) and re.match(r"[一二三四五六七八九十]+、|\d{1,2}(?:\.\d{1,2})*[.、\s]", t) or big and k["bold"]:
                b.update(type="paragraph_title", level=2 + min(3, len(re.findall(r"\.\d", t.split(" ")[0]))))


# ---------------------------------------------------------------- PPT

def chart_block(chart):
    """图表的数据就在文件里，转成表格比看图准"""
    try:
        cats, series = [], []
        for plot in chart.plots:
            cats = cats or [" / ".join(map(str, c)) if isinstance(c, tuple) else str(c) for c in (plot.categories.flattened_labels if plot.categories.depth > 1 else plot.categories)]
            series += [(s.name or "", list(s.values)) for s in plot.series]
        title = chart.chart_title.text_frame.text.strip() if chart.has_title and chart.chart_title.has_text_frame else ""
    except Exception:  # 散点图等没有分类的，或数据不完整
        return None
    if not series:
        return None
    n = max(len(cats), max(len(v) for _, v in series))

    def show(v):
        return "" if v is None else f"{v:.10g}" if isinstance(v, float) else str(v)
    rows = [[("", 1, 1)] + [(s, 1, 1) for s, _ in series]]
    rows += [[(cats[i] if i < len(cats) else "", 1, 1)] + [(show(v[i]) if i < len(v) else "", 1, 1) for _, v in series] for i in range(n)]
    return table_block(rows, title)


def logo_text(items, title, pics):
    """标题只有「客户背景」「是什么？」，名字在紧挨着的 logo 里：认出来并进标题。items: [(x0, y0, x1, y1, 图片数据)…]"""
    x0, y0, x1, y1 = title
    for a, b, c, e, data in items:
        near = min(abs(x0 - c), abs(a - x1)) < 0.04 or a < x0 < c
        if abs((b + e) - (y0 + y1)) / 2 < 0.05 and e - b < 0.14 and c - a < 0.25 and near:
            segs = [q for q in parse_pdf.read_picture(data, pics.cache, logo=True) if len(re.sub(r"[\W\d_]", "", q["t"])) >= 2]
            if segs:
                big = max(segs, key=lambda q: q["b"][3] - q["b"][1])
                return re.sub(r"[®™©]", "", big["t"]).strip(), (a + c) / 2 < (x0 + x1) / 2
    return None


def pptx(src, d, slides):
    import pptx as lib
    deck = lib.Presentation(str(src))
    pics, pages = Pictures(d), []
    width, height = deck.slide_width or 1, deck.slide_height or 1
    for n, slide in enumerate(deck.slides, 1):
        items, logos = [], []

        def walk(shapes, fx=lambda v: v, fy=lambda v: v):
            for s in shapes:
                x, y = fx(s.left or 0), fy(s.top or 0)
                if s.shape_type == 6:
                    # 组合里的坐标是另一套，换算回页面上的；一个组合当成一个整体排序
                    off, ext = s._element.grpSpPr.find(".//{*}chOff"), s._element.grpSpPr.find(".//{*}chExt")
                    if off is None or ext is None:
                        walk(s.shapes, fx, fy)
                        continue
                    kx, ky = (s.width or 0) / (int(ext.get("cx")) or 1), (s.height or 0) / (int(ext.get("cy")) or 1)
                    ox, oy, gx, gy = int(off.get("x")), int(off.get("y")), s.left or 0, s.top or 0
                    walk(s.shapes, lambda v, f=fx, k=kx, o=ox, g=gx: f(g + (v - o) * k), lambda v, f=fy, k=ky, o=oy, g=gy: f(g + (v - o) * k))
                    continue
                w, h = fx((s.left or 0) + (s.width or 0)) - x, fy((s.top or 0) + (s.height or 0)) - y
                got = []
                if s._element.xpath(".//p:cNvPr[@hidden='1']"):
                    continue
                if getattr(s, "has_table", False) and s.has_table:
                    rows = [[(re.sub(r"\s+", " ", c.text).strip(), c.span_height, c.span_width) for c in r.cells if not c.is_spanned] for r in s.table.rows]
                    got.append(table_block(rows))
                elif getattr(s, "has_chart", False) and s.has_chart:
                    got.append(chart_block(s.chart))
                elif s.has_text_frame:
                    if s.is_placeholder and s.placeholder_format.type in (13, 15, 16):  # 页码、页脚、日期
                        continue
                    lines = []
                    for p in s.text_frame.paragraphs:
                        t = re.sub(r"[ \t\u3000\xa0]+", " ", "".join(x.text or "" if x.tag == A + "t" else "\n" for x in p._p.iter(A + "t", A + "br"))).strip()
                        if t:
                            lines.append(("  " * (p.level or 0) if p.level else "") + re.sub(r"\s*\n\s*", " ", t))
                    if len(lines) > 1:
                        got.append({"type": "list", "content": [x if re.match(r"\s*[-•·\d（(①-⑳]", x) else re.sub(r"^(\s*)", r"\1- ", x) for x in lines]})
                    elif lines:
                        got.append({"type": "text", "content": lines[0].strip()})
                for blip in s._element.iter(A + "blip"):  # 图片，或用图片填充的形状
                    try:
                        part = slide.part.related_part(blip.get(R + "embed"))
                        got.append(pics.block(part.blob, str(part.partname).rsplit(".", 1)[-1], n))
                        got[-1]["scale"] = round(w / width, 3)  # 占页面宽度的比例，导出 Word 时按它定大小
                        logos.append((x / width, y / height, (x + w) / width, (y + h) / height, part.blob))
                    except (KeyError, AttributeError, TypeError):
                        pass
                for rel in s._element.iter("{http://schemas.openxmlformats.org/drawingml/2006/diagram}relIds"):  # SmartArt
                    try:
                        from lxml import etree
                        root = etree.fromstring(slide.part.related_part(rel.get(R + "dm")).blob, etree.XMLParser(resolve_entities=False, no_network=True))
                        lines = ["".join(t.text or "" for t in p.iter(A + "t")).strip() for p in root.iter(A + "p")]
                        got.append({"type": "list", "content": ["- " + t for t in lines if t]} if any(lines) else None)
                    except (KeyError, AttributeError):
                        pass
                for b in got:
                    if b:
                        items.append((x / width, y / height, (x + w) / width, (y + h) / height, b))
        walk(slide.shapes)
        blocks = [b for *_, b in reading_order(items)]
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
            t = slide.notes_slide.notes_text_frame.text.strip()
            for x in re.split(r"[\n\v]+", t):
                if x.strip():
                    blocks.append({"type": "page_footnote", "content": x.strip()})
        info = slides.setdefault(n, {"parts": [], "hidden": False})
        text = [b for b in blocks if b["type"] in ("text", "list")]
        lines = [t for b in text for t in (b["content"] if b["type"] == "list" else [b["content"]])]
        segs = [q for b in blocks for q in b.get("segs", ())]
        if len(info["parts"]) == 1 and info.get("box") and not info["hidden"]:
            name = logo_text(logos, info["box"], pics)
            if name and name[0].lower() not in info["parts"][0].lower():
                info["parts"].insert(0 if name[1] else 1, name[0])
        if len("".join(lines)) < 20 and len(segs) >= 5:
            info["look"] = "picture"  # 整页是一张图
            if not info["parts"]:
                big = [q for q in segs if len(re.sub(r"[\W\d_]", "", q["t"])) >= 4 and parse_pdf.width_of(q["t"]) <= 30 and q["b"][2] - q["b"][0] > q["b"][3] - q["b"][1]]
                info["parts"] = [max(big, key=lambda q: q["b"][3] - q["b"][1])["t"]] if big else []
        elif len(slide._element.xpath(".//p:cxnSp")) >= 5 or len(lines) >= 25 and sum(parse_pdf.width_of(t.lstrip(" -")) <= 10 for t in lines) > 0.8 * len(lines):
            info["look"] = "diagram"  # 流程图、架构图
        pages.append({"page_idx": n - 1, "blocks": blocks})
    return pages


def is_picture(i):
    return isinstance(i[4], dict) and i[4]["type"] == "image"


def split_columns(items):
    """分成左右几栏。中间的装饰图会挡住空白，去掉图片再试一次，图片归到最近的一栏"""
    cols = gaps(items, 0)
    if len(cols) > 1 and all(len(c) > 1 for c in cols):
        return cols
    text = [i for i in items if not is_picture(i)]
    cols = gaps(text, 0) if len(text) < len(items) else []
    if len(cols) < 2 or not all(len(c) > 1 for c in cols):
        return None
    for i in items:
        if is_picture(i):
            mid = (i[0] + i[2]) / 2
            min(cols, key=lambda c: max(0, min(x[0] for x in c) - mid, mid - max(x[2] for x in c))).append(i)
    return cols


def gaps(items, axis):
    """沿一个方向按空白切开：axis 0 切成左右几块，1 切成上下几块"""
    parts, end = [], None
    for i in sorted(items, key=lambda i: (i[axis], i[1 - axis])):
        if end is None or i[axis] >= end - 0.004:
            parts.append([])
        parts[-1].append(i)
        end = i[axis + 2] if end is None else max(end, i[axis + 2])
    return parts


def reading_order(items):
    """并排的几张卡片各自读完，再读下一张。从上往下切成几行，连续的几行如果能一起分成左右几栏
    （每栏不止一块），就按栏读；标题、底部说明这类通栏的行单独读"""
    if len(items) < 2:
        return items
    rows = gaps(items, 1)
    if len(rows) == 1:
        cols = split_columns(items) or gaps(items, 0)
        if len(cols) == 1:
            return sorted(items, key=lambda i: (round(i[1] / 0.03), i[0]))
        return [x for c in cols for x in reading_order(c)]
    out, k = [], 0
    while k < len(rows):
        for z in range(len(rows), k, -1):
            group = [x for r in rows[k:z] for x in r]
            cols = split_columns(group) if z - k > 1 else None
            if z - k == 1:
                out += reading_order(group)
            elif cols:
                for c in cols:
                    out += reading_order(c)
            else:
                continue
            k = z
            break
    return out


# ---------------------------------------------------------------- Excel

def show_cell(c):
    v, f = c.value, (c.number_format or "").split(";")[0]
    if v is None:
        return ""
    if isinstance(v, bool):
        return "是" if v else "否"
    if hasattr(v, "strftime"):
        if type(v).__name__ == "time":
            return v.strftime("%H:%M:%S").removesuffix(":00")
        date = f"{v.year}-{v.month:02d}-{v.day:02d}"
        return date + (v.strftime(" %H:%M") if getattr(v, "hour", 0) or getattr(v, "minute", 0) else "")
    if isinstance(v, (int, float)):
        if "%" in f:
            m = re.search(r"\.(0+)%", f)
            return f"{v * 100:.{len(m[1]) if m else 0}f}%"
        if isinstance(v, float):
            m = re.search(r"\.(0+)", f)
            return f"{v:.{len(m[1])}f}" if m else f"{v:.12g}"
        if re.fullmatch(r"0{2,}", f):  # 补零的编号
            return str(v).zfill(len(f))
    return re.sub(r"\s+", " ", str(v)).strip()


def xlsx(src, d):
    """每个工作表一页，表名当标题；中间隔着空行的几块当成几个表"""
    import openpyxl
    book = openpyxl.load_workbook(str(src), data_only=True)
    raw = None
    pages, empty = [], []
    for i, ws in enumerate(book.worksheets):
        merged, inner = {}, set()
        for r in ws.merged_cells.ranges:
            merged[(r.min_row, r.min_col)] = (r.max_row, r.max_col)
            inner |= {(a, b) for a in range(r.min_row, r.max_row + 1) for b in range(r.min_col, r.max_col + 1)} - {(r.min_row, r.min_col)}
        grid = {}
        for row in ws.iter_rows():
            for c in row:
                if c.value is None:
                    continue
                t = show_cell(c)
                if t:
                    grid[(c.row, c.column)] = t
        if raw is None:
            raw = openpyxl.load_workbook(str(src))
        # 公式没有保存计算结果（程序生成的文件常这样）：记下来，调用方提示
        if any(c.data_type == "f" and (c.row, c.column) not in grid and ws.cell(c.row, c.column).value is None
               for row in raw.worksheets[i].iter_rows() for c in row):
            empty.append(ws.title)
        used = sorted({r for r, _ in grid} | {r for (a, b), (z, _) in merged.items() if (a, b) in grid for r in range(a, z + 1)})
        blocks = [{"type": "paragraph_title", "level": 2, "content": ws.title}]
        parts = []
        for r in used:
            if parts and r == parts[-1][-1] + 1:
                parts[-1].append(r)
            else:
                parts.append([r])
        for part in parts:
            cols = sorted({c for r, c in grid if part[0] <= r <= part[-1]})
            if not cols:
                continue
            keep = [c for c in range(cols[0], cols[-1] + 1) if c in cols or any(a <= part[-1] and z >= part[0] and b < c <= y for (a, b), (z, y) in merged.items())]
            rows = []
            for r in part:
                row = []
                for c in keep:
                    if (r, c) in inner:
                        continue
                    z, y = merged.get((r, c), (r, c))
                    row.append((grid.get((r, c), ""), min(z, part[-1]) - r + 1, sum(c <= k <= y for k in keep)))
                rows.append(row)
            solo = [t for r in rows for t, _, _ in r if t]
            if len(solo) == 1 or len(cols) == 1 and len(part) <= 3:  # 单独的说明文字
                blocks.append({"type": "text", "content": " ".join(solo)})
            else:
                b = table_block(rows)
                if b:
                    blocks.append(b)
        pages.append({"page_idx": i, "blocks": blocks})
    return pages, empty


# ---------------------------------------------------------------- HTML、EPUB

def html_blocks(text, read=None, pics=None):
    from bs4 import BeautifulSoup, NavigableString, Tag
    soup = BeautifulSoup(text, "lxml")
    for x in soup(["script", "style", "noscript", "template", "nav", "svg", "head"]):
        x.decompose()
    root = soup.find("main") or (soup.find_all("article")[0] if len(soup.find_all("article")) == 1 else None) or soup.body or soup
    if len(root.get_text(strip=True)) < 0.3 * len(soup.get_text(strip=True)):
        root = soup.body or soup
    out, buf = [], []
    block = {"p", "div", "section", "article", "main", "header", "footer", "aside", "ul", "ol", "dl", "table", "pre", "blockquote", "figure", "h1", "h2", "h3", "h4", "h5", "h6",
             "form", "li", "dt", "dd", "details", "summary", "fieldset", "hr", "address", "body", "figcaption"}

    def flush():
        t = re.sub(r"\s+", " ", "".join(buf)).strip()
        buf.clear()
        if t:
            out.append({"type": "text", "content": t})

    def items(e, depth=0):
        got = []
        for li in e.find_all("li", recursive=False):
            sub = [x.extract() for x in li.find_all(["ul", "ol"])]
            t = re.sub(r"\s+", " ", li.get_text(" ", strip=True))
            if t:
                got.append("  " * depth + (f"{len([g for g in got if not g.startswith('  ' * (depth + 1))]) + 1}. " if e.name == "ol" else "- ") + t)
            for s in sub:
                got += items(s, depth + 1)
        return got

    def walk(e):
        for c in list(e.children):
            if isinstance(c, NavigableString):
                if type(c) is NavigableString:
                    buf.append(str(c))
                continue
            if not isinstance(c, Tag):
                continue
            if c.name == "br":
                buf.append(" ")
            elif c.name == "img":
                data = read(c.get("src") or "") if read and pics else None
                b = pics.block(data, (c.get("src") or "").rsplit(".", 1)[-1]) if data else None
                if b:
                    flush()
                    out.append(b)
            elif c.name not in block:
                walk(c)
            else:
                flush()
                if re.fullmatch(r"h[1-6]", c.name):
                    t = re.sub(r"\s+", " ", c.get_text(" ", strip=True))
                    if t:
                        out.append({"type": "paragraph_title", "level": int(c.name[1]) + 1, "content": t})
                elif c.name in ("ul", "ol") and not c.find(["table", "pre", "img"]):
                    got = items(c)
                    if got:
                        out.append({"type": "list", "content": got})
                elif c.name == "table" and not c.find("table"):
                    rows = [[(re.sub(r"\s+", " ", x.get_text(" ", strip=True)), span(x, "rowspan"), span(x, "colspan")) for x in tr.find_all(["td", "th"])] for tr in c.find_all("tr")]
                    cap = c.find("caption")
                    b = table_block(rows, cap.get_text(" ", strip=True) if cap else "")
                    if b:
                        out.append(b)
                elif c.name == "pre":
                    t = c.get_text().strip("\n")
                    if t.strip():
                        out.append({"type": "code", "content": t})
                else:
                    walk(c)
                    flush()
    walk(root)
    flush()
    tops = [b for b in out if b["type"] == "paragraph_title" and b["level"] == 2]
    if len(tops) == 1:  # 只有一个一级标题，就是文档标题
        tops[0]["type"] = "doc_title"
    return out


def span(x, k):
    v = x.get(k) or "1"
    return min(max(int(v), 1), 1000) if v.isdigit() else 1


def web(src, d, decode):
    root = Path(src).parent.resolve()

    def read(ref):
        """只读网页旁边的图片：不联网，也不读目录以外的文件"""
        if ref.startswith("data:image/") and ";base64," in ref[:80]:
            import base64
            try:
                return base64.b64decode(ref.split(",", 1)[1])
            except ValueError:
                return None
        if not ref or re.match(r"[a-z]+:|//", ref, re.I):
            return None
        from urllib.parse import unquote
        p = (root / unquote(ref.split("?")[0].split("#")[0])).resolve()
        return p.read_bytes() if p.is_relative_to(root) and p.is_file() else None
    return [{"page_idx": 0, "blocks": html_blocks(decode(Path(src).read_bytes()), read, Pictures(d))}]


def epub(src, d, decode):
    """按书脊的顺序，一个章节文件一页"""
    from bs4 import BeautifulSoup
    pics, pages = Pictures(d), []
    with zipfile.ZipFile(src) as z:
        names = set(z.namelist())
        root = re.search(r'full-path="([^"]+)"', z.read("META-INF/container.xml").decode("utf-8", "replace"))[1]
        opf = BeautifulSoup(z.read(root), "xml")
        items = {i.get("id"): i for i in opf.find_all("item")}
        for ref in opf.find_all("itemref"):
            i = items.get(ref.get("idref"))
            if i is None or "nav" in (i.get("properties") or "").split():
                continue
            from urllib.parse import unquote
            name = posixpath.normpath(posixpath.join(posixpath.dirname(root), unquote(i.get("href"))))
            if name not in names:
                continue

            def read(x, base=posixpath.dirname(name)):
                p = posixpath.normpath(posixpath.join(base, unquote(x)))
                return z.read(p) if p in names else None
            pages.append({"page_idx": len(pages), "blocks": html_blocks(decode(z.read(name)), read, pics)})
    return pages


# ---------------------------------------------------------------- 入口

def parse(src, ext, d, decode, slide_info, image_text="auto"):
    """→ (页面块, PPT 每页的标题和隐藏状态, 提示)。老格式转换后的文件放在临时目录，用完就删"""
    with tempfile.TemporaryDirectory() as tmp:
        if ext in CONVERT:
            src = convert(src, ext, tmp)
            ext = src.suffix
        slides, warn = {}, []
        if ext == ".docx":
            pages = Docx(src, d).run()
        elif ext == ".pptx":
            slides = slide_info(src)
            pages = pptx(src, d, slides)
        elif ext in (".xlsx", ".xlsm"):
            pages, empty = xlsx(src, d)
            if empty:
                warn.append(f"工作表 {'、'.join(empty[:5])} 里有公式没有保存计算结果，这些格子是空的；用 Excel 打开另存一次再提取")
        elif ext == ".epub":
            pages = epub(src, d, decode)
        else:
            pages = web(src, d, decode)
        add_captions(pages, ext != ".pptx" or image_text == "all")
        return pages, slides, warn
