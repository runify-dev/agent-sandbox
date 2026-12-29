"""PDF 和图片 → 页面块。全部在沙箱里完成，不联网、不依赖别的服务。

每页先得到「带坐标的文字行 + 表格 + 图片区域」：有文字层的页取文字层，扫描页用 RapidOCR（PP-OCR 的 ONNX 模型，CPU）。
之后的版面分析两种来源共用：分栏、合并段落、认标题、认代码、去页眉页脚。
坐标都换算成占页面宽高的比例（0～1）；字号换算成占页面高度的比例。
"""
import collections
import hashlib
import html
import json
import os
import re
import statistics
import subprocess
import time
import unicodedata

CJK = r"\u3400-\u9fff\uf900-\ufaff"
PROMPT = re.compile(r"(?:mysq[l1I|]\s?>|->\s|\$ \w|# \w+ -|>>> )")
SQL = re.compile(r"(?:SELECT|INSERT INTO|UPDATE|DELETE FROM|CREATE (?:TABLE|INDEX|VIEW|DATABASE|TRIGGER|PROCEDURE)|ALTER TABLE|DROP|EXPLAIN|SHOW|SET|GRANT|LOAD DATA)\b")
CAPTION = re.compile(r"(?:(?:表|图|附表|附图)\s*\d+|(?:Table|Figure|Fig\.?)\s*\d+)", re.I)
CHAPTER = re.compile(r"第\s*[\d一二三四五六七八九十百]+\s*[章编篇]|附录\s*[A-Z\d一二三四五六七八九十]?|Chapter \d+|Appendix [A-Z]", re.I)
NUMBERED = re.compile(rf"(?:\d{{1,2}}(?:\.\d{{1,2}}){{1,3}}[.、]?\s*[{CJK}A-Za-z]|第[\d一二三四五六七八九十百]+[章节编篇]|[一二三四五六七八九十]{{1,3}}、|[（(][一二三四五六七八九十]{{1,3}}[)）])")
BULLET = re.compile(r"[•●■◆▪▶►➢✓◦○·\uf06c\uf0b7\uf06e]\s*")
ITEM = re.compile(r"(?:\d{1,2}[.、)）]\s*\D|[（(]\d{1,2}[)）]|[a-zA-Z][.)]\s|[①-⑳])")
MONO = re.compile(r"mono|courier|consol|menlo|typewriter|lettergothic|andale|cmtt|sourcecode|\bcode", re.I)
LOW = 0.8  # 识别置信度低于它的行要人核对
END = re.compile(r"[。；;，,、]$|[^.]\.(?:\[[\d,\-–]+\])?$")
TITLES = re.compile(r"(?:摘\s*要|引\s*言|前\s*言|绪\s*论|结\s*论|致\s*谢|目\s*录|附\s*录|参\s*考\s*文\s*献|abstract|introduction|(?:materials and )?methods|results|discussion|conclusions?|references|bibliography|"
                    r"acknowledge?ments?|appendix|contents|author contributions)[:：]?", re.I)


def nospace(s):
    return re.sub(r"\s", "", s)


def is_cjk(s):
    return bool(re.search(rf"[{CJK}]", s))


def width_of(s):
    """按全角字算的宽度"""
    return sum(1 if unicodedata.east_asian_width(c) in "WF" else 0.5 for c in s)


# ---------------------------------------------------------------- OCR

class Ocr:
    """RapidOCR，用到时才加载。实测 1 核每页约 3 秒，内存峰值约 0.6GB"""
    engine = None
    cache = None  # 图片识别结果的缓存目录：同一张图（logo、背景）只识别一次

    @classmethod
    def get(cls):
        if cls.engine is None:
            import logging
            import cv2
            os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")  # 要在加载之前设置
            import onnxruntime
            onnxruntime.set_default_logger_severity(3)
            from rapidocr import RapidOCR
            logging.getLogger("RapidOCR").setLevel(logging.ERROR)
            n = max(1, min(4, cpu_limit()))
            cv2.setNumThreads(n)
            cls.engine = RapidOCR(params={"Global.log_level": "error", "EngineConfig.onnxruntime.intra_op_num_threads": n,
                                          "EngineConfig.onnxruntime.inter_op_num_threads": 1})
        return cls.engine

    @classmethod
    def read(cls, img):
        """→ [(四点框, 文字, 置信度)…]，坐标是像素"""
        # 三个开关每次都要写全：RapidOCR 会沿用上一次调用的值
        r = cls.get()(img, use_det=True, use_cls=False, use_rec=True)
        give_back()
        if getattr(r, "boxes", None) is None or not r.txts:  # 空白页
            return []
        return [(b, t, float(s)) for b, t, s in zip(r.boxes.tolist(), r.txts, r.scores) if t.strip()]

    @classmethod
    def line(cls, img):
        r = cls.get()(img, use_det=False, use_cls=False, use_rec=True)
        return (r.txts[0], float(r.scores[0])) if r.txts else ("", 0.0)


def cpu_limit():
    """容器的 CPU 配额，os.cpu_count() 看到的是宿主机的核数"""
    try:
        with open("/sys/fs/cgroup/cpu.max") as f:
            q, p = f.read().split()
        if q != "max":
            return max(1, round(int(q) / int(p)))
    except (OSError, ValueError):
        pass
    return os.cpu_count() or 1


def ocr_lines(img):
    """整页识别；歪着扫的先转正再识别。返回 (行, 用来做版面分析的图)"""
    import cv2
    import numpy as np
    got = Ocr.read(img)
    if len(got) >= 3:
        def slope(b):
            return np.degrees(np.arctan2(b[1][1] - b[0][1], b[1][0] - b[0][0]))
        tall = sum((b[3][1] - b[0][1]) > 1.8 * (b[1][0] - b[0][0]) and len(t) > 2 for b, t, _ in got)
        long = [slope(b) for b, t, _ in got if b[1][0] - b[0][0] > 0.15 * img.shape[1]]
        turned = None
        if tall > 0.6 * len(got):  # 横着扫的
            a, z = (np.ascontiguousarray(np.rot90(img, k)) for k in (1, 3))
            ra, rz = Ocr.read(a), Ocr.read(z)
            score = [sum(s * len(t) for _, t, s in r) for r in (ra, rz)]
            return (to_lines(ra, a), a) if score[0] >= score[1] else (to_lines(rz, z), z)
        if long and 0.7 < abs(statistics.median(long)) < 20:
            h, w = img.shape[:2]
            m = cv2.getRotationMatrix2D((w / 2, h / 2), statistics.median(long), 1)
            turned = cv2.warpAffine(img, m, (w, h), borderValue=(255, 255, 255))
        if turned is not None:
            return to_lines(Ocr.read(turned), turned), turned
    return to_lines(got, img), img


def stroke(gray, b):
    """笔画粗细：墨迹面积比轮廓面积。正文在 1.0～1.15，粗体在 1.3 以上"""
    import cv2
    import numpy as np
    h, w = gray.shape
    c = gray[int(b[1] * h):int(b[3] * h) + 1, int(b[0] * w):int(b[2] * w) + 1]
    if c.shape[0] < 8 or c.shape[1] < 8:
        return 0.0
    ink = (cv2.threshold(c, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1] > 0).astype(np.uint8)
    core = int(cv2.erode(ink, np.ones((3, 3), np.uint8)).sum())
    return int(ink.sum()) / max(1, int(ink.sum()) - core)


def mark_bold(lines, gray):
    import cv2
    import numpy as np
    # 照片一边亮一边暗，先除以背景亮度
    paper = cv2.blur(cv2.dilate(gray, np.ones((15, 15), np.uint8)), (51, 51))
    gray = cv2.divide(gray, np.maximum(paper, 1), scale=255)
    got = [stroke(gray, q["b"]) for q in lines]
    usual = statistics.median(got) if got else 1
    for q, v in zip(lines, got):
        q["bold"] = v > max(1.25, 1.2 * usual) and len(q["t"]) > 1


def to_lines(got, img):
    h, w = img.shape[:2]
    out = []
    for b, t, s in got:
        xs, ys = [p[0] for p in b], [p[1] for p in b]
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        n = width_of(t)
        # 识别框的高度随内容变，按宽度除以字数更准；短的和拉丁文为主的用高度
        size = (x1 - x0) / n if n >= 6 and len(re.findall(rf"[{CJK}]", t)) > 0.6 * len(t) else (y1 - y0) * 0.74
        out.append({"b": [x0 / w, y0 / h, x1 / w, y1 / h], "t": t.strip(), "s": round(min(size, (y1 - y0)) / h, 5), "c": round(s, 3)})
    return out


# ---------------------------------------------------------------- 文字层

def text_layer(src, a, z):
    """{页码: [文字片段]}。用 pdftohtml 是因为它一次给出坐标、字号和字体，而且很快"""
    r = subprocess.run(["pdftohtml", "-xml", "-i", "-stdout", "-enc", "UTF-8", "-f", str(a), "-l", str(z), str(src)],
                       capture_output=True, timeout=900)
    out, fonts, page, W, H = {}, {}, None, 1, 1
    for x in r.stdout.decode("utf-8", "replace").split("\n"):
        m = re.search(r'<page number="(\d+)".*?height="(\d+)" width="(\d+)"', x)
        if m:
            page, H, W = int(m[1]), int(m[2]) or 1, int(m[3]) or 1
            out[page] = []
            continue
        m = re.search(r'<fontspec id="(\d+)" size="(-?\d+)" family="([^"]*)"', x)
        if m:
            fonts[m[1]] = (abs(int(m[2])), m[3])
            continue
        m = re.match(r'<text top="(-?\d+)" left="(-?\d+)" width="(-?\d+)" height="(-?\d+)" font="(\d+)">(.*)</text>', x)
        if not m or page is None:
            continue
        t = html.unescape(re.sub(r"<[^>]+>", "", m[6])).replace("\xa0", " ")
        top, left, wd, ht = (int(m[i]) for i in range(1, 5))
        if not t.strip() or wd <= 0 or left >= W or top >= H:
            continue
        size, fam = fonts.get(m[5], (ht, ""))
        out[page].append({"b": [left / W, top / H, (left + wd) / W, (top + ht) / H], "t": t, "s": round(min(size, ht * 1.2) / H, 5),
                          "bold": "<b>" in m[6] or bool(re.search(r"bold|heavy|black|[-,](?:bd|hv|md|demi)|simhei|黑体", fam, re.I)), "mono": bool(MONO.search(fam))})
    return out


def merge_segments(segs, gap=0.9, aspect=1.4):
    """文字层里一行常被字体切成好几段，接成整行；隔得远的（另一栏、表格的另一格）不接"""
    rows = []
    for s in sorted(segs, key=lambda s: (s["b"][1] + s["b"][3]) / 2):
        mid = (s["b"][1] + s["b"][3]) / 2
        for r in reversed(rows[-12:]):
            if r["y0"] <= mid <= r["y1"] or s["b"][1] <= r["mid"] <= s["b"][3]:
                r["it"].append(s)
                if s["b"][3] - s["b"][1] > r["y1"] - r["y0"]:
                    r.update(y0=s["b"][1], y1=s["b"][3], mid=mid)
                break
        else:
            rows.append({"y0": s["b"][1], "y1": s["b"][3], "mid": mid, "it": [s]})
    out = []
    for r in rows:
        cur = None
        for s in sorted(r["it"], key=lambda s: s["b"][0]):
            em = max(s["s"], cur["s"] if cur else 0) * aspect  # 字号是占页高的比例，换成占页宽的
            d = s["b"][0] - cur["b"][2] if cur else 9
            if cur is None or d > gap * em or (cur["mono"] and s["mono"] and d > 2 * em):
                cur = {**s, "n": len(s["t"].strip()), "sz": collections.Counter({s["s"]: len(s["t"])}), "bn": s["bold"] * len(s["t"]), "mn": s["mono"] * len(s["t"])}
                out.append(cur)
                continue
            sep = " " if d > 0.18 * em and not cur["t"].endswith(" ") and not s["t"].startswith(" ") and not (is_cjk(cur["t"][-1:]) and is_cjk(s["t"][:1])) else ""
            cur["t"] += sep + s["t"]
            cur["b"] = [cur["b"][0], min(cur["b"][1], s["b"][1]), max(cur["b"][2], s["b"][2]), max(cur["b"][3], s["b"][3])]
            cur["sz"][s["s"]] += len(s["t"])
            cur["bn"] += s["bold"] * len(s["t"])
            cur["mn"] += s["mono"] * len(s["t"])
            cur["s"] = cur["sz"].most_common(1)[0][0]
    for x in out:
        n = max(1, len(x["t"]))
        x["bold"], x["mono"] = x.pop("bn") > 0.6 * n, x.pop("mn") > 0.6 * n
        x.pop("sz"), x.pop("n")
        if not x["mono"]:
            x["t"] = x["t"].strip()
    return out


# ---------------------------------------------------------------- 图像：表格线、图片区域

def rules(gray):
    """横线、竖线的掩膜"""
    import cv2
    h, w = gray.shape
    ink = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 25, 12)
    hor = cv2.morphologyEx(ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (max(20, w // 22), 1)))
    ver = cv2.morphologyEx(ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(16, h // 60))))
    return hor, ver


def cluster(vals, tol):
    out = []
    for v in sorted(vals):
        if out and v - out[-1][-1] <= tol:
            out[-1].append(v)
        else:
            out.append([v])
    return [sum(c) / len(c) for c in out]


def grid_tables(hor, ver, lines, pick):
    """有框线的表格：线围出来的每个空白区域是一格，合并单元格自然就是大一些的格子。
    pick(框) 重新取一小块里的文字，用在一行字跨了几格的时候"""
    import cv2
    import numpy as np
    h, w = hor.shape
    net = cv2.dilate(cv2.bitwise_or(hor, ver), np.ones((3, 3), np.uint8), iterations=1)
    n, _, st, _ = cv2.connectedComponentsWithStats(net, connectivity=8)
    out = []
    for k in range(1, n):
        x, y, bw, bh = (int(v) for v in st[k][:4])
        if bw < 0.15 * w or bh < 0.02 * h:
            continue
        pad = np.pad(255 - net[y:y + bh, x:x + bw], 1, constant_values=255)
        m, _, cs, _ = cv2.connectedComponentsWithStats((pad > 0).astype(np.uint8), connectivity=4)
        cells = []
        for j in range(1, m):
            cx, cy, cw, ch, area = (int(v) for v in cs[j])
            if cx <= 0 or cy <= 0 or cw < 10 or ch < 8 or area < 0.7 * cw * ch:
                continue
            cells.append((x + cx - 1, y + cy - 1, x + cx + cw - 1, y + cy + ch - 1))
        if len(cells) < 4 or sum((c[2] - c[0]) * (c[3] - c[1]) for c in cells) < 0.6 * bw * bh:
            continue  # 方框之间有大片空当：示意图、流程图
        xs = cluster([c[0] for c in cells] + [c[2] for c in cells], 9)
        ys = cluster([c[1] for c in cells] + [c[3] for c in cells], 7)

        def at(v, seq):
            return min(range(len(seq)), key=lambda i: abs(seq[i] - v))
        grid = {}
        for c in cells:
            # 相邻两格之间隔着线宽，边界聚到一起后，序号就是行列号
            grid[(at(c[1], ys), at(c[0], xs))] = [at(c[3], ys), at(c[2], xs), []]
        rows, cols = sorted({r for r, _ in grid}), sorted({c for _, c in grid})
        if len(rows) < 2 or len(cols) < 2:
            continue
        # 算上合并的，每行每列都该有格子；示意图的方框对不齐，补不满
        filled = sum(sum(a <= v < z[0] for v in rows) * sum(b <= v < z[1] for v in cols) for (a, b), z in grid.items())
        if filled < 0.85 * len(rows) * len(cols):
            continue
        box = [x / w, y / h, (x + bw) / w, (y + bh) / h]
        inside = [q for q in lines if inside_box(q["b"], box)]
        if not inside:
            continue
        spots = {key: (xs[key[1]] / w, ys[key[0]] / h, xs[v[1]] / w, ys[v[0]] / h) for key, v in grid.items()}
        used = []
        for q in inside:
            b, cy = q["b"], (q["b"][1] + q["b"][3]) / 2
            hit = [key for key, s in spots.items() if s[1] <= cy <= s[3] and min(b[2], s[2]) - max(b[0], s[0]) > 0.25 * min(b[2] - b[0], s[2] - s[0])]
            if not hit:
                continue
            used.append(q)
            if len(hit) == 1:
                grid[max(hit, key=lambda key: min(b[2], spots[key][2]) - max(b[0], spots[key][0]))][2].append(q)
                continue
            for key in hit:
                s = spots[key]
                t = pick([max(b[0] - 0.005, s[0]), b[1], min(b[2] + 0.005, s[2]), b[3]])
                if t.strip():
                    grid[key][2].append({**q, "t": t, "b": [max(b[0], s[0]), b[1], min(b[2], s[2]), b[3]]})
        if sum(bool(v[2]) for v in grid.values()) < 0.45 * len(grid):
            continue  # 多半是流程图或图表
        body = ""
        for r in rows:
            body += "<tr>"
            for c in cols:
                if (r, c) not in grid:
                    continue
                r2, c2, qs = grid[(r, c)]
                rs, cp = sum(r <= v < r2 for v in rows) or 1, sum(c <= v < c2 for v in cols) or 1
                body += f'<td rowspan="{rs}" colspan="{cp}">{html.escape(cell_text(qs))}</td>'
            body += "</tr>"
        out.append({"b": box, "html": f"<table>{body}</table>", "used": used})
    return out


def cell_text(qs):
    out = ""
    for r in rows_of(qs):
        t = " ".join(q["t"].strip() for q in sorted(r, key=lambda q: q["b"][0]))
        out = t if not out else out + ("" if is_cjk(out[-1]) and is_cjk(t[:1]) else " ") + t
    return out


def inside_box(b, box, share=0.6):
    w, h = min(b[2], box[2]) - max(b[0], box[0]), min(b[3], box[3]) - max(b[1], box[1])
    return w > 0 and h > 0 and w * h > share * max(1e-9, (b[2] - b[0]) * (b[3] - b[1]))


def rows_of(lines):
    """按高度分行"""
    rows = []
    for q in sorted(lines, key=lambda q: (q["b"][1] + q["b"][3]) / 2):
        mid = (q["b"][1] + q["b"][3]) / 2
        first = rows[-1][0]["b"] if rows else None
        if rows and mid - (first[1] + first[3]) / 2 < 0.42 * max(first[3] - first[1], q["b"][3] - q["b"][1]):
            rows[-1].append(q)
        else:
            rows.append([q])
    return rows


def columns(rows, least):
    """几行文字的 x 投影里共同的空白把它们分成几列，返回列的边界"""
    spans = sorted((q["b"][0], q["b"][2]) for r in rows for q in r)
    cols = []
    for a, z in spans:
        if cols and a - cols[-1][1] < least:
            cols[-1][1] = max(cols[-1][1], z)
        else:
            cols.append([a, z])
    return cols


def rows_to_html(rows, cols):
    grid = []
    for r in rows:
        cells = [[] for _ in cols]
        for q in r:
            mid = (q["b"][0] + q["b"][2]) / 2
            cells[min(range(len(cols)), key=lambda i: 0 if cols[i][0] <= mid <= cols[i][1] else min(abs(mid - cols[i][0]), abs(mid - cols[i][1])))].append(q)
        t = [cell_text(c) for c in cells]
        # 第一列空着、只有一两格有字的行，是上一行的续行
        if grid and not t[0] and sum(map(bool, t)) <= max(1, len(t) // 3) and len(grid) > 1:
            grid[-1] = [(a + " " + b).strip() for a, b in zip(grid[-1], t)]
        else:
            grid.append(t)
    return "<table>" + "".join("<tr>" + "".join(f"<td>{html.escape(c)}</td>" for c in r) + "</tr>" for r in grid) + "</table>"


def open_tables(hor, lines, aspect):
    """没有竖线的表格：三线表看横线，完全没有线的看连续多行能不能对齐成三列以上"""
    import cv2
    h, w = hor.shape
    n, _, st, _ = cv2.connectedComponentsWithStats(cv2.dilate(hor, cv2.getStructuringElement(cv2.MORPH_RECT, (9, 3))), connectivity=8)
    bars = sorted((int(s[1]) / h, int(s[0]) / w, (int(s[0]) + int(s[2])) / w) for s in st[1:] if s[2] > 0.22 * w and s[3] < 0.012 * h)
    out, left = [], list(lines)

    def take(rows, box, least_cols):
        em = statistics.median(q["s"] for r in rows for q in r) * aspect
        cols = columns(rows, 0.7 * em)
        full = sum(len(r) >= 2 for r in rows)
        if len(cols) < least_cols or full < 0.6 * len(rows):
            return False
        used = [q for r in rows for q in r]
        head = 0
        while head < len(rows) - 2 and len(rows[head]) == 1:
            head += 1
        out.append({"b": box, "html": rows_to_html(rows[head:], cols), "used": used, "cap": " ".join(cell_text(r) for r in rows[:head])})
        gone = {id(q) for q in used}
        left[:] = [q for q in left if id(q) not in gone]
        return True
    i = 0
    while i < len(bars):
        group = [bars[i]]
        for b in bars[i + 1:]:
            if abs(b[1] - group[0][1]) < 0.02 and abs(b[2] - group[0][2]) < 0.02:
                group.append(b)
        if len(group) >= 3 or (len(group) == 2 and group[1][0] - group[0][0] > 0.05):
            x0, x1, y0, y1 = group[0][1], group[0][2], group[0][0], group[-1][0]
            qs = [q for q in left if y0 - 0.002 <= (q["b"][1] + q["b"][3]) / 2 <= y1 + 0.002 and q["b"][0] >= x0 - 0.01 and q["b"][2] <= x1 + 0.01]
            rows = rows_of(qs)
            if len(rows) >= 2 and max(width_of(q["t"]) for q in qs) < 60 and take(rows, [x0, y0, x1, y1], 2):
                i = max(bars.index(b) for b in group) + 1
                continue
        i += 1
    # 没有线：连续 4 行以上、每行 3 格以上的短文字，列对得齐
    run = []
    for r in rows_of(left) + [[]]:
        near = not run or not r or min(q["b"][1] for q in r) - max(q["b"][3] for q in run[-1]) < 2.2 * max(q["b"][3] - q["b"][1] for q in run[-1])
        if len(r) >= 3 and near and not any(q.get("mono") for q in r) and statistics.mean(width_of(q["t"]) for q in r) <= 14:
            run.append(r)
            continue
        if len(run) >= 4:
            em = statistics.median(q["s"] for x in run for q in x) * aspect
            cols = columns(run, 0.6 * em)
            if len(cols) >= 3 and sum(len(x) for x in run) >= 0.7 * len(run) * len(cols):
                qs = [q for x in run for q in x]
                take(run, [min(q["b"][0] for q in qs), min(q["b"][1] for q in qs), max(q["b"][2] for q in qs), max(q["b"][3] for q in qs)], 3)
        run = [r] if len(r) >= 3 else []
    return out


def figures(gray, lines, tables, scanned):
    """去掉文字、表格后还剩大片墨迹的区域：照片、统计图、流程图、截图"""
    import cv2
    import numpy as np
    h, w = gray.shape
    paper = float(np.percentile(gray, 90))
    ink = ((gray < paper - 28) * 255).astype(np.uint8)
    for b in [q["b"] for q in lines] + [t["b"] for t in tables]:
        ink[max(0, int(b[1] * h) - 2):int(b[3] * h) + 3, max(0, int(b[0] * w) - 3):int(b[2] * w) + 4] = 0
    edge = max(3, w // 100)
    ink[:edge], ink[-edge:], ink[:, :edge], ink[:, -edge:] = 0, 0, 0, 0
    ink = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    blob = cv2.dilate(ink, cv2.getStructuringElement(cv2.MORPH_RECT, (max(9, w // 45), max(9, h // 60))))
    n, lab, st, _ = cv2.connectedComponentsWithStats(blob, connectivity=8)
    out = []
    tall = 2.5 * statistics.median([(q["b"][3] - q["b"][1]) * h for q in lines] or [h * 0.012])
    for k in range(1, n):
        x, y, bw, bh, _ = (int(v) for v in st[k])
        if bw < 0.1 * w or bh < 0.035 * h or bw * bh < 0.008 * w * h:
            continue
        part = ink[y:y + bh, x:x + bw]
        m = max(w // 40, 8) + 6
        core = part[m:-m, m:-m] if min(bw, bh) > 3 * m else part
        if (core > 0).mean() < 0.006:  # 只有一圈边框：代码框、提示框，里面的字照常处理
            continue
        # 剩下的笔画都不比一行字高：命令行表格的 +---+ 边框、没识别出来的零星文字，不是图。
        # 有文字层的页不能这样判断：没有对应文字的墨迹可能是截成图片的代码
        if scanned and cv2.connectedComponentsWithStats(part, connectivity=8)[2][1:, 3].max(initial=0) < tall:
            continue
        out.append([x / w, y / h, (x + bw) / w, (y + bh) / h])
    # 坐标轴刻度、图例这类短字紧挨着图，也算图的一部分
    em = statistics.median([q["b"][3] - q["b"][1] for q in lines] or [0.012])
    small = [q for q in lines if width_of(q["t"]) <= 9 and not CAPTION.match(q["t"]) and not END.search(q["t"]) and not NUMBERED.match(q["t"]) and not TITLES.fullmatch(q["t"].strip())
             and not q.get("bold")]
    for b in out:
        for _ in range(4):
            for q in small:
                x = q["b"]
                if x[0] < b[2] + 1.5 * em and x[2] > b[0] - 1.5 * em and x[1] < b[3] + 0.8 * em and x[3] > b[1] - 0.8 * em:
                    b[:] = [min(b[0], x[0]), min(b[1], x[1]), max(b[2], x[2]), max(b[3], x[3])]
    # 同一张图的几块合起来
    done = False
    while not done:
        done = True
        for i in range(len(out)):
            for j in range(i + 1, len(out)):
                a, b = out[i], out[j]
                if min(a[2], b[2]) - max(a[0], b[0]) > -0.01 and min(a[3], b[3]) - max(a[1], b[1]) > -0.008:
                    out[i] = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]
                    del out[j]
                    done = False
                    break
            if not done:
                break
    return out


# ---------------------------------------------------------------- 一页

def is_code(t, strong=False):
    """像不像一行代码。strong 只认确定的：命令提示符、SQL 语句开头"""
    if PROMPT.match(t.strip()) or (SQL.match(t.strip()) and not is_cjk(t)):
        return True
    if strong or is_cjk(t):
        return False
    return bool(re.search(r"[;{}=<>|\\]|\(.*\)|\w_\w|^\s*[-+]{3,}|^\s*#|,$|^\*{5,}|^\s*\w+: ", t)) or len(t.split()) <= 3


def mark_code(lines, cjk_page):
    """没有字体信息时（扫描件），从确定是代码的行往下延伸到下一行中文为止"""
    lines = [q for q in lines if not (q.get("img") and q.get("code"))]
    if any(q.get("mono") for q in lines):
        for q in lines:
            q["code"] = bool(q.get("mono")) and not (is_cjk(q["t"]) and len(re.findall(rf"[{CJK}]", q["t"])) > 0.5 * len(q["t"]))
        return
    on, last = False, None
    for r in rows_of(lines):
        t = " ".join(q["t"] for q in sorted(r, key=lambda q: q["b"][0]))
        y = min(q["b"][1] for q in r)
        high = max(q["b"][3] - q["b"][1] for q in r)
        if is_code(t, strong=True) and not re.search(rf"[{CJK}].*[，。：]", t):
            on = True
        elif not on or (is_cjk(t) and not re.match(r"\s*(?:--|#|/\*)", t)) or (last is not None and y - last > 2.4 * high) or not (cjk_page or is_code(t)):
            on = False
        if on:
            for q in r:
                q["code"] = True
        last = max(q["b"][3] for q in r)


def parse_page(kind, segs, img, save_figure, sharper=None, pick=None):
    """一页 → 可存盘的中间结果。img 是 RGB 图，kind 是 text（有文字层）或 ocr"""
    import cv2
    if kind == "ocr":
        lines, img = ocr_lines(img)
    gray = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
    h, w = gray.shape
    aspect = h / w
    if kind == "text":
        lines = merge_segments(segs, aspect=aspect)
        for q in lines:
            if not q["mono"]:
                q["t"] = re.sub(r" {2,}", " ", q["t"])
    else:
        mark_bold(lines, gray)
    hor, ver = rules(gray)
    
    def reread(b):
        crop = img[int(b[1] * h):int(b[3] * h) + 1, int(b[0] * w) + 2:int(b[2] * w) - 1]
        return Ocr.line(crop)[0] if crop.size and crop.shape[1] > 6 else ""
    tables = grid_tables(hor, ver, lines, reread if kind == "ocr" else pick)
    used = {id(q) for t in tables for q in t["used"]}
    lines = [q for q in lines if id(q) not in used]
    more = open_tables(hor, [q for q in lines if not is_code(q["t"], True)], aspect)
    used = {id(q) for t in more for q in t["used"]}
    lines, tables = [q for q in lines if id(q) not in used], tables + more
    figs = []
    for box in figures(gray, lines, tables, kind == "ocr"):
        crop = img[int(box[1] * h):int(box[3] * h) + 1, int(box[0] * w):int(box[2] * w) + 1]
        inner = [q for q in lines if inside_box(q["b"], box)]
        # 图里的字：扫描页已经识别过；有文字层的页，图是另外嵌进去的，要单独识别
        if kind == "text" and not inner and crop.shape[0] > 40 and crop.shape[1] > 120:
            crop = sharper(box) if sharper else crop
            for q in to_lines(Ocr.read(crop), crop):
                b = q["b"]
                q["b"] = [box[0] + b[0] * (box[2] - box[0]), box[1] + b[1] * (box[3] - box[1]), box[0] + b[2] * (box[2] - box[0]), box[1] + b[3] * (box[3] - box[1])]
                q["s"] = round(q["s"] * (box[3] - box[1]), 5)
                q["img"] = True
                inner.append(q)
        elif len(inner) > 0.5 * len(lines) and sum(len(q["t"]) for q in inner) > 200:
            continue  # 圈进了大半页正文，不是图
        rows = [" ".join(q["t"] for q in sorted(r, key=lambda q: q["b"][0])) for r in rows_of(inner)]
        if inner and sum(is_code(t, True) for t in rows) and sum(is_code(t) for t in rows) >= 0.6 * len(rows):
            lines += [{**q, "code": True} for q in inner if q.get("img")]  # 截成图片的代码，当代码处理
            continue
        gone = {id(q) for q in inner}
        lines = [q for q in lines if id(q) not in gone]
        figs.append({"b": box, "file": save_figure(crop, len(figs) + 1), "t": " ".join(q["t"] for r in rows_of(inner) for q in sorted(r, key=lambda q: q["b"][0]) if q.get("c", 1) >= 0.7)})
    return {"kind": kind, "aspect": round(aspect, 4), "lines": [{k: ([round(v, 5) for v in x] if k == "b" else x) for k, x in q.items()} for q in lines],
            "tables": [{"b": t["b"], "html": t["html"], "cap": t.get("cap", "")} for t in tables], "figs": figs}


# ---------------------------------------------------------------- 整份：页眉页脚、阅读顺序、段落、标题

def furniture(pages):
    """页眉、页脚、页码：贴着页面上下边、在很多页重复出现，或者是和 PDF 页码差值固定的数字"""
    edge = {}
    for n, p in pages.items():
        rows = rows_of(p["lines"])
        edge[n] = [(r, k) for k, part in (("header", rows[:2]), ("footer", rows[-2:])) for r in part
                   if (r[0]["b"][1] < 0.1 if k == "header" else r[0]["b"][3] > 0.9)]

    def key(r):
        return re.sub(r"\d+", "#", re.sub(r"[\W_]", "", "".join(q["t"] for q in sorted(r, key=lambda q: q["b"][0]))))
    seen = collections.Counter(k for rows in edge.values() for k in {key(r) for r, _ in rows} if k)
    off = collections.Counter()
    for n, rows in edge.items():
        for r, _ in rows:
            for m in {int(x) for q in r for x in re.findall(r"^\d{1,4}\b|\b\d{1,4}$", q["t"].strip())}:
                off[m - n] += 1
    fixed = off.most_common(1)[0] if off else (None, 0)
    fixed = fixed[0] if fixed[1] >= max(3, 0.25 * len(pages)) else None
    need = 3 if len(pages) > 5 else 2
    out = {}
    for n, rows in edge.items():
        for r, kind in rows:
            t = " ".join(q["t"] for q in sorted(r, key=lambda q: q["b"][0])).strip()
            k = key(r)
            number = re.fullmatch(r"(?:第\s*)?[-—–\s]*(?:\d{1,4}|[ivxlc]{1,7})[-—–\s]*(?:页)?(?:\s*[/／共]\s*(?:共\s*)?\d{1,4}\s*页?)?", t, re.I)
            ends = {int(x) for x in re.findall(r"^\d{1,4}\b|\b\d{1,4}$", t)}
            if number and (fixed is None or not t.isdigit() or int(t) - n == fixed or len(pages) < 4):
                what = "page_number"
            elif len(pages) > 1 and k not in ("", "#") and seen[k] >= need and len(t) < 90:
                what = kind
            elif fixed is not None and n + fixed in ends and len(t) < 60:
                what = kind
            else:
                continue
            for q in r:
                out[id(q)] = what
    return out


def gutter(items, em):
    """把一片内容分成左右两栏的空白在哪。通栏的标题、图表允许跨过它"""
    if len(items) < 6:
        return None
    x0, x1 = min(i["b"][0] for i in items), max(i["b"][2] for i in items)
    best = None
    for k in range(20, 81):
        g = x0 + (x1 - x0) * k / 100
        left = [i for i in items if i["b"][2] <= g + 0.2 * em]
        right = [i for i in items if i["b"][0] >= g - 0.2 * em]
        cross = len(items) - len(left) - len(right)
        if len(left) < 3 or len(right) < 3 or cross > 0.45 * len(items):
            continue
        # 两栏要有一段是并排的，而且每栏都有够宽的行，否则是表单或列表
        top, end = max(min(i["b"][1] for i in s) for s in (left, right)), min(max(i["b"][3] for i in s) for s in (left, right))
        wide = min(statistics.median(i["b"][2] - i["b"][0] for i in s) for s in (left, right))
        if end - top < 3 * em or wide < 0.16 * (x1 - x0):
            continue
        d = min(i["b"][0] for i in right) - max(i["b"][2] for i in left)
        if d < 0.8 * em and d < 0.012:
            continue
        score = (cross, -d)
        if best is None or score < best[0]:
            best = (score, g)
    return best and best[1]


def ordered(items, em, depth=0):
    """阅读顺序：通栏内容把页面分成几段，每段里先左栏后右栏。返回 [[同一栏的块]…]"""
    items = sorted(items, key=lambda i: (i["b"][1], i["b"][0]))
    g = gutter(items, em) if depth < 3 else None
    if g is None:
        return [items] if items else []
    out, band = [], []

    def flush():
        if band:
            for side in ([i for i in band if (i["b"][0] + i["b"][2]) / 2 < g], [i for i in band if (i["b"][0] + i["b"][2]) / 2 >= g]):
                out.extend(ordered(side, em, depth + 1))
            band.clear()
    for i in items:
        if i["b"][0] < g - 0.2 * em and i["b"][2] > g + 0.2 * em:
            flush()
            if out and out[-1] and out[-1][-1].get("cross"):
                out[-1].append(i)
            else:
                out.append([i])
            i["cross"] = True
        else:
            band.append(i)
    flush()
    return out


def code_text(rows, aspect):
    """按坐标还原代码的缩进和对齐"""
    qs = [q for r in rows for q in r]
    unit = statistics.median((q["b"][2] - q["b"][0]) / max(1, width_of(q["t"]) * 2) for q in qs)
    left = min(q["b"][0] + (len(q["t"]) - len(q["t"].lstrip())) * unit for q in qs)
    out = []
    for r in rows:
        s = ""
        for q in sorted(r, key=lambda q: q["b"][0]):
            t = q["t"]
            col = round((q["b"][0] - left) / unit) + (len(t) - len(t.lstrip()))
            t = t.strip().replace("·", " ") if "c" in q else t.strip()
            # 识别框的左边有一两个字符的误差：行首小的偏移不算缩进
            if not s and col < 2:
                col = 0
            now = int(width_of(s) * 2)
            s += " " * (max(col - now, 1) if s else max(0, min(col, 40))) + t
        out.append(s)
    return "\n".join(out)


def join(a, b):
    if re.search(r"[A-Za-z]-$", a) and re.match(r"[a-z]", b):
        return a[:-1] + b
    if re.search(rf"[{CJK}，。、；：（《“？！]$", a) or re.match(rf"[{CJK}，。、；：）》”？！]", b):
        return a + b
    return a + " " + b


def assemble(pages):
    """{页码: parse_page 的结果} → [{"page_idx", "blocks"}]"""
    noise = furniture(pages)
    weigh = collections.Counter()
    for p in pages.values():
        for q in p["lines"]:
            if id(q) not in noise and not q.get("mono"):
                weigh[round(q["s"], 3)] += len(q["t"])
    body = weigh.most_common(1)[0][0] if weigh else 0.012
    # 相邻几档合起来看，识别出来的字号会抖动
    near = {s: sum(v for t, v in weigh.items() if abs(t - s) <= 0.0011) for s in weigh}
    body = max(near, key=near.get) if near else body
    bold_body = sum(len(q["t"]) for p in pages.values() for q in p["lines"] if q.get("bold")) > 0.5 * max(1, sum(weigh.values()))
    out, first = [], min(pages) if pages else 1
    for n in sorted(pages):
        p = pages[n]
        up = 1.3 if p["kind"] == "ocr" else 1.13
        em = body * p["aspect"]
        blocks, main = [], []
        for q in p["lines"]:
            if id(q) in noise:
                blocks.append({"type": noise[id(q)], "content": q["t"].strip(), "bbox": q["b"]})
            elif re.fullmatch(r"\d{1,4}", q["t"].strip()) and q["b"][2] - q["b"][0] < 0.09 and (q["b"][0] > 0.84 or q["b"][2] < 0.12):
                blocks.append({"type": "text", "content": q["t"].strip(), "bbox": q["b"]})  # 印在页边的原书页码
            else:
                main.append(q)
        cjk_page = sum(len(re.findall(rf"[{CJK}]", q["t"])) for q in main) > 0.15 * max(1, sum(len(q["t"]) for q in main))
        items = main + [{"b": t["b"], "table": t["html"], "cap": t["cap"]} for t in p["tables"]] + [{"b": f["b"], "fig": f} for f in p["figs"]]
        for col in ordered(items, em):
            mark_code([q for q in col if "t" in q], cjk_page)
            blocks += column_blocks(col, em, body, up, p["aspect"], bold_body, n == first, p["kind"])
        out.append({"page_idx": n - 1, "blocks": blocks})
    size_levels(out)
    return out


def column_blocks(col, em, body, up, aspect, bold_body, first_page, kind):
    out, cur, code = [], [], []
    text = sorted((q for q in col if "t" in q and not q.get("code")), key=lambda q: q["b"][1])
    left = min((q["b"][0] for q in text), default=0)
    # 少数伸出去的行不能当右边界
    ends = sorted(q["b"][2] for q in text)
    right = ends[int(len(ends) * 0.85)] if ends else 1
    # 拍歪的照片右边界是斜的，一行有没有写满要和上下几行比
    edge = {id(q): min(right, max(x["b"][2] for x in text[max(0, i - 3):i + 4])) for i, q in enumerate(text)}
    steps = [b["b"][1] - a["b"][1] for a, b in zip(text, text[1:]) if 0 < b["b"][1] - a["b"][1] < 3.5 * body]
    lead = statistics.median(steps) if steps else 1.6 * body

    def box(qs):
        return [min(q["b"][0] for q in qs), min(q["b"][1] for q in qs), max(q["b"][2] for q in qs), max(q["b"][3] for q in qs)]

    def flush_code():
        if code:
            rows = rows_of(code)
            t = code_text(rows, aspect)
            low = [q["t"].strip() for q in code if q.get("c", 1) < LOW and len(q["t"].strip()) > 2 and re.search(r"\w", q["t"])]
            out.append({"type": "code", "content": t, "bbox": box(code), **({"low": low} if low else {})})
            code.clear()

    def flush():
        if not cur:
            return
        t = ""
        for q in cur:
            t = join(t, q["t"].strip()) if t else q["t"].strip()
        size = statistics.median(q["s"] for q in cur)
        top = first_page and size >= 1.45 * body and width_of(t) >= (3 if is_cjk(t) else 6) and not NUMBERED.match(t)
        b = {"type": "text", "content": t, "bbox": box(cur), "size": size}
        low = [q["t"].strip() for q in cur if q.get("c", 1) < LOW and len(q["t"].strip()) > 1]
        if low:
            b["low"] = low
        big = size >= up * body
        # 只加粗、没变大的，要自成一段并且短
        bold = all(q.get("bold") for q in cur) and not bold_body
        short = width_of(t) <= (90 if top else 45) and len(cur) <= (5 if top else 3)
        alone = len(cur) == 1 and cur[0]["b"][2] < right - 2 * em
        numbered = NUMBERED.match(t) and width_of(t) <= 40 and alone and (kind == "ocr" or bold or size > 1.04 * body or re.match(r"第[\d一二三四五六七八九十百]+[章节编篇]", t))
        known = TITLES.fullmatch(t) and alone
        ok = short and not (re.search(r"[=<>]", t) and not is_cjk(t)) and not re.match(r"[a-z\"“(（]", t) and not (re.search(r":\s*\S", t) and not big and not numbered) and not END.search(t) and not CAPTION.match(t) and not is_code(t, True) and len(re.findall(rf"[A-Za-z{CJK}]", t)) >= (2 if is_cjk(t) else 4) and not BULLET.match(t)
        if (ok and (big or bold or numbered) or known) and not re.match(r"注\s?\d", t):
            # 扫描件里只凭字大认出来的，可能是图表里的字
            b.update(type="paragraph_title", weak=kind == "ocr" and not bold and not numbered and not known)
            if top:
                b["title"] = True
        elif size < 0.9 * body and b["bbox"][1] > 0.6 and re.match(r"(?:注\s?\d+\s*[:：]|\[\d+\]|[*†‡①-⑳]|\d{1,2}\s)", t):
            b["type"] = "page_footnote"
        elif BULLET.match(t):
            b.update(type="list", content=["- " + BULLET.sub("", t, count=1)])
        out.append(b)
        cur.clear()
    prev = None
    for q in col:
        if "table" in q or "fig" in q:
            flush()
            flush_code()
            if "table" in q:
                out.append({"type": "table", "bbox": q["b"], "content": ([{"type": "table_caption", "content": q["cap"]}] if q["cap"] else []) + [{"type": "table_body", "content": q["table"]}]})
            else:
                f = q["fig"]
                c = [{"type": "image_body", "image_path": "images/" + f["file"]}]
                if len(nospace(f["t"])) >= 4:
                    c.append({"type": "image_caption", "content": "图中文字：" + f["t"]})
                out.append({"type": "image", "bbox": q["b"], "content": c})
            prev = None
            continue
        if q.get("code"):
            flush()
            if code and q["b"][1] - max(x["b"][3] for x in code) > 3 * body:
                flush_code()
            code.append(q)
            prev = None
            continue
        flush_code()
        if cur and prev:
            same_row = abs(q["b"][1] - prev["b"][1]) < 0.5 * body
            gap = q["b"][1] - prev["b"][1]
            t = q["t"].strip()
            indent = q["b"][0] - left > 1.2 * em and prev["b"][0] - left < 0.6 * em
            ended = prev["b"][2] < edge.get(id(prev), right) - 2.5 * em
            resized = abs(q["s"] - prev["s"]) > (0.28 if kind == "ocr" else 0.1) * body
            title = max(q["s"], prev["s"]) >= up * body
            lone = len(cur) == 1 and ended and TITLES.fullmatch(prev["t"].strip()) or len(cur) == 1 and ended and re.match(r"\d{1,2}(?:\.\d{1,2}){1,3}\.?\s*\D", prev["t"].strip()) and width_of(prev["t"]) <= 40
            style = lone or bool(q.get("bold")) != bool(prev.get("bold")) and (ended or bool(prev.get("bold")))
            if not same_row and (gap > 1.45 * lead and gap > 1.7 * max(q["s"], prev["s"]) or resized or style or BULLET.match(t) or ITEM.match(t) and ended
                                 or CAPTION.match(t) or NUMBERED.match(t) and ended or re.match(r"注\s?\d+\s*[:：]", t)
                                 or (not title and (indent or ended and (not is_cjk(t) and not is_cjk(prev["t"]) and END.search(prev["t"].strip()) or is_cjk(prev["t"]))))):
                flush()
        cur.append(q)
        prev = q
    flush()
    flush_code()
    # 「第 5 章」和下一行的章名是同一个标题
    i = 0
    while i + 1 < len(out):
        a, b = out[i], out[i + 1]
        if a["type"] == b["type"] == "paragraph_title" and CHAPTER.fullmatch(a["content"]) and b["bbox"][1] - a["bbox"][3] < 8 * body:
            a.update(content=a["content"] + " " + b["content"], size=max(a["size"], b["size"]), bbox=[min(a["bbox"][0], b["bbox"][0]), a["bbox"][1], max(a["bbox"][2], b["bbox"][2]), b["bbox"][3]])
            del out[i + 1]
            continue
        i += 1
    return out


def size_levels(pages):
    """标题多数带编号的（5.3.1），级别由编号决定，其余都给同一级，由后面的步骤挂到编号标题下面；
    没有编号的按字号排，最大的在最上面"""
    heads = [b for p in pages for b in p["blocks"] if b["type"] == "paragraph_title"]
    if not heads:
        return
    tops = [b for b in heads if b.get("title")]
    if tops:  # 只有一个文档标题：第一页上最大的
        best = max(tops, key=lambda b: b["size"])
        if best["size"] >= 1.1 * max((b["size"] for b in heads if b is not best), default=0) or len(pages) < 40:
            best["type"] = "doc_title"
            heads.remove(best)
    numbered = sum(bool(re.match(r"\d{1,2}(?:\.\d{1,2})+|第.{1,4}[章节条]", b["content"])) for b in heads)
    if heads and numbered >= 0.25 * len(heads):
        for b in heads:
            b["level"] = 2
            t = b["content"].strip()
            word = re.fullmatch(r"[A-Za-z]+", t) and not TITLES.fullmatch(t)
            if (b.get("weak") or word) and not CHAPTER.match(t):  # 正经标题都有编号，它多半是图表里的字
                b["type"] = "text"
        return
    sizes = []
    for s in sorted((b["size"] for b in heads), reverse=True):
        if not sizes or s < sizes[-1] * 0.9:
            sizes.append(s)
    for b in heads:
        b["level"] = 2 + min(2, next(i for i, s in enumerate(sizes) if b["size"] >= s * 0.9))


# ---------------------------------------------------------------- 入口

def parse(src, d, nums, ocr, wait, is_pdf, stop):
    """逐页处理，每页的结果存在 parts/，超时就停，同样的命令再运行一次会接着做。返回 (页面块, 模式)"""
    import cv2
    import numpy as np
    parts, images = d / "parts", d / "images"
    parts.mkdir(exist_ok=True)
    images.mkdir(exist_ok=True)
    t0, pages, layer, doc = time.time(), {}, {}, None
    todo = [n for n in nums if not (parts / f"{n}.json").is_file()]
    if is_pdf and todo:
        import pypdfium2 as pdfium
        doc = pdfium.PdfDocument(str(src))
        if ocr != "ocr":
            layer = text_layer(src, todo[0], todo[-1])
    done = len(nums) - len(todo)
    for n in todo:
        if time.time() - t0 > wait:
            stop(done, len(nums), int(time.time() - t0))
        segs = layer.get(n, [])
        words = "".join(s["t"] for s in segs)
        junk = len(re.findall("[\ufffd\ue000-\uf8ff\x00-\x08]", words))
        kind = "text" if len(nospace(words)) >= 12 and junk < 0.1 * len(words) else "ocr"
        sharper = pick = None
        if is_pdf:
            page = doc[n - 1]
            w, h = page.get_size()
            long = 1650 if kind == "ocr" else 1250
            img = np.ascontiguousarray(page.render(scale=long / max(w, h, 1), rev_byteorder=True).to_numpy()[:, :, :3])
            page.close()

            def sharper(box, n=n, k=2200 / max(w, h, 1)):  # 图里的字小，单独用高一些的分辨率
                big = np.ascontiguousarray(doc[n - 1].render(scale=k, rev_byteorder=True).to_numpy()[:, :, :3])
                H, W = big.shape[:2]
                return big[int(box[1] * H):int(box[3] * H) + 1, int(box[0] * W):int(box[2] * W) + 1].copy()

            def pick(box, n=n, w=w, h=h):
                t = doc[n - 1].get_textpage().get_text_bounded(box[0] * w, (1 - box[3]) * h, box[2] * w, (1 - box[1]) * h)
                return re.sub(r"\s+", " ", t).strip()
        else:
            img = load_image(src, n)
        if kind == "ocr" and ocr == "txt":
            kind = "text"

        def save(crop, k, n=n):
            name = f"p{n}_{k}.jpg"
            cv2.imencode(".jpg", cv2.cvtColor(crop, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tofile(str(images / name))
            return name
        got = parse_page(kind, segs, img, save, sharper, pick)
        tmp = parts / f"{n}.tmp"
        tmp.write_text(json.dumps(got, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, parts / f"{n}.json")
        done += 1
    for n in nums:
        pages[n] = json.loads((parts / f"{n}.json").read_text(encoding="utf-8"))
    mode = "ocr" if sum(p["kind"] == "ocr" for p in pages.values()) > 0.5 * len(pages) else "txt"
    return assemble(pages), mode, [n for n, p in pages.items() if p["kind"] == "ocr"]


def give_back():
    """每页的图大小不一，识别完把空闲内存还给系统，长文档的占用才不会越涨越高"""
    import ctypes
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):
        pass


def load_image(src, frame=1, longest=2000):
    """按拍照方向转正，太大的缩小；透明背景垫成白色"""
    import numpy as np
    from PIL import Image, ImageOps
    with Image.open(src) as im:
        im.seek(frame - 1)
        im = ImageOps.exif_transpose(im)
        if im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGBA")
            im = Image.alpha_composite(Image.new("RGBA", im.size, "white"), im)
        im = im.convert("RGB")
        # 识别时的内存峰值跟像素数走，200 万像素约 0.6GB
        k = min(1, longest / max(im.size), (2.0e6 / (im.size[0] * im.size[1])) ** 0.5)
        im.thumbnail((max(1, int(im.size[0] * k)), max(1, int(im.size[1] * k))))
        return np.array(im)


def image_frames(src):
    from PIL import Image
    with Image.open(src) as im:
        return getattr(im, "n_frames", 1) if src.suffix.lower() in (".tif", ".tiff") else 1


def read_picture(data, cache, logo=False):
    """文档里插的图 → 图里的文字 [{"t", "b"}…]，b 是占图片宽高的比例。太小的图标不识别；同一张图只识别一次。
    logo：标题旁边的小图，小一些也识别"""
    import io
    key = cache / f"img_{hashlib.sha1(data).hexdigest()[:20]}{'_logo' if logo else ''}.json"
    if key.is_file():
        return json.loads(key.read_text(encoding="utf-8"))
    got = []
    try:
        img = load_image(io.BytesIO(data))
        if img.shape[0] >= (30 if logo else 120) and img.shape[1] >= (80 if logo else 240) and img.std() > 8:
            got = [{"t": q["t"], "b": q["b"]} for q in to_lines(Ocr.read(img), img) if q["c"] >= 0.75]
    except Exception:  # 认不出的图片格式（EMF 等）
        got = []
    cache.mkdir(exist_ok=True)
    key.write_text(json.dumps(got, ensure_ascii=False), encoding="utf-8")
    return got


# ---------------------------------------------------------------- 图中文字的整理

BUTTONS = re.compile(r"[\W\dQ十日目]*(?:取消|保存|确定|确认|提交|发送|新建(?:对话)?|编辑|删除|搜索.{0,4}|设置|关闭|返回|更多|导出|导入|刷新|登录|退出(?:登录)?|添加.{0,3}|查看|"
                     r"上一步|下一步|重置|操作|收起|展开|启用|停用|开启|快捷提问|继续提问|对话列表|请输入.*|请选择.*|选择.{0,3}|按下?\s*Enter.*)[\W\dVv√]*")


def ticks(segs):
    """坐标轴刻度：对齐的一串数字，从大到小或从小到大，间隔是 1、2、2.5、5 乘 10 的幂。返回要去掉的序号。年份不算"""
    nums = []
    for i, q in enumerate(segs):
        m = re.fullmatch(r"(-?[\d,]+(?:\.\d+)?)\s*[-–—_]?", q["t"].strip())
        if m and m[1].strip(",-"):
            nums.append((i, float(m[1].replace(",", "")), q["b"]))
    out = set()
    for along, edge in ((1, 2), (1, 0), (0, 1)):  # 竖轴右对齐、左对齐；横轴
        for _, _, base in nums:
            line = sorted((x for x in nums if abs(x[2][edge] - base[edge]) < 0.015), key=lambda x: x[2][along])
            v = [x[1] for x in line]
            if len(v) < 4 or all(1900 <= x <= 2100 for x in v):
                continue
            d = [b - a for a, b in zip(v, v[1:])]
            if not (all(x > 0 for x in d) or all(x < 0 for x in d)):
                continue
            step = min(map(abs, d))
            if float(f"{step:e}".split("e")[0]) in (1, 2, 2.5, 5) and all(abs(x / step - round(x / step)) < 1e-6 for x in v):
                out |= {x[0] for x in line}
    return out


def order_segments(segs):
    """图里并排的几块各自读完；像表格那样每行都对齐的，还是一行一行读"""
    if len(segs) < 3:
        return sorted(segs, key=lambda q: (q["b"][1], q["b"][0]))

    def gaps(axis, least):
        parts, end = [], None
        for q in sorted(segs, key=lambda q: q["b"][axis]):
            if end is None or q["b"][axis] > end + least:
                parts.append([])
            parts[-1].append(q)
            end = max(end or 0, q["b"][axis + 2])
        return parts
    cols = gaps(0, 0.02)
    if len(cols) > 1:
        def level(q, c):
            y, h = (q["b"][1] + q["b"][3]) / 2, q["b"][3] - q["b"][1]
            return any(abs((x["b"][1] + x["b"][3]) / 2 - y) < 0.4 * h for x in c)
        # 相邻两栏的行对得齐，是表格或「名称 数值」，合在一起按行读
        parts = [cols[0]]
        for c in cols[1:]:
            few, other = sorted((parts[-1], c), key=len)
            if sum(level(q, other) for q in few) >= 0.6 * len(few):
                parts[-1] = parts[-1] + c
            else:
                parts.append(c)
        if len(parts) > 1:
            return [q for c in parts for q in order_segments(c)]
    rows = gaps(1, 0.03)
    if 1 < len(rows) < len(segs):
        return [q for r in rows for q in order_segments(r)]
    return [q for r in rows_of(segs) for q in sorted(r, key=lambda q: q["b"][0])]


def is_screenshot(segs):
    """软件界面的截图：至少有两个按钮"""
    return len({q["t"] for q in segs if BUTTONS.fullmatch(q["t"])}) >= 2


def picture_text(segs, menu=()):
    """图中文字整理成一行：去掉坐标刻度、零星符号和重复的长句；软件截图再去掉按钮和 menu 里的菜单词"""
    ui, drop, seen, out = is_screenshot(segs), ticks(segs), set(), []
    keep = [q for i, q in enumerate(segs) if i not in drop and not (ui and (BUTTONS.fullmatch(q["t"]) or menu_key(q["t"]) in menu))]
    for q in order_segments(keep):
        t = q["t"].strip()
        words = re.sub(r"[\W_]", "", t)
        if not words or len(words) == 1 and not words.isdigit() and not is_cjk(words):
            continue
        if width_of(words) >= 6:  # 短的可能是表格里重复的值，不能去
            if words in seen:
                continue
            seen.add(words)
        out.append(t)
    return " ".join(out)


def menu_key(t):
    """菜单词前面的小图标常被认成一个字或符号，比对时去掉"""
    return re.sub(r"^[\W\d]*(?:[QVv日目十口回]\s?)?|\W+$", "", t.strip())
