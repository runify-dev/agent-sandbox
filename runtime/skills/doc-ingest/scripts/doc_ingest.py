#!/usr/bin/env python3
"""doc-ingest：把文档提取成 Markdown，再切成知识库分段。

原则：正文只在文件之间流动，不打印到终端（打印的内容会进模型上下文，费 token）；
模型只看目录、统计和少量抽样，决定参数。

  extract  调用文档提取服务（MinerU），产出 content.md、blocks.jsonl、images/
  outline  看目录和抽样
  split    按标题和长度切分，产出 chunks.jsonl
  check    完整性检查，写回 info.json 的 status
  show     看指定的几段
  merge / cut  手工调整分段边界

分段记录的是在 content.md 里的起止位置，check 据此逐字核对：分段 + 明确排除的部分 = 全文。
"""
import argparse
import collections
import csv
import hashlib
import html
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
import unicodedata
import urllib.error
import urllib.request
import zipfile
from html.parser import HTMLParser
from pathlib import Path

VERSION = "1.3"
SLIDE_EXT = {".ppt", ".pptx", ".odp"}
TEXT_EXT = {".md", ".markdown", ".txt"}
CSV_EXT = {".csv", ".tsv"}
SERVICE_EXT = {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".gif",
               ".doc", ".docx", ".ppt", ".pptx", ".xls", ".xlsx", ".rtf", ".odt", ".ods", ".odp",
               ".epub", ".ofd", ".html", ".htm"}
NOISE = {"header", "footer", "page_number", "aside_text", "page_header", "page_footer"}
DEFAULT_EXCLUDE = ["参考文献", "References", "Bibliography", "书末索引"]
CJK = r"\u3400-\u9fff\uf900-\ufaff"
EXIT_RUNNING = 3


def die(msg, code=1):
    print("错误：" + msg, file=sys.stderr)
    sys.exit(code)


def clip(s, n):
    s = re.sub(r"\s+", " ", s).strip()
    return s if len(s) <= n else s[: n - 1] + "…"


# ---------------------------------------------------------------- 文件读写

def read_jsonl(p):
    with open(p, encoding="utf-8") as f:
        return [json.loads(x) for x in f if x.strip()]


def write_atomic(p, text):
    tmp = Path(str(p) + ".tmp")
    # newline=""：不做换行转换，保证偏移和文件内容一致
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    os.replace(tmp, p)


def write_jsonl(p, rows):
    write_atomic(p, "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))


def load_info(d):
    p = d / "info.json"
    if not p.is_file():
        die(f"{d} 里没有 info.json，先运行 doc-ingest extract")
    return json.loads(p.read_text(encoding="utf-8"))


def save_info(d, info):
    write_atomic(d / "info.json", json.dumps(info, ensure_ascii=False, indent=2) + "\n")


def load_content(d):
    with open(d / "content.md", encoding="utf-8", newline="") as f:
        return f.read()


def need_chunks(d):
    if not (d / "chunks.jsonl").is_file():
        die("还没有分段，先运行 doc-ingest split")
    return read_jsonl(d / "chunks.jsonl")


# ---------------------------------------------------------------- 提取服务客户端

def service_url():
    url = os.environ.get("DOC_PARSE_URL", "").strip()
    if url:
        return url.rstrip("/")
    # 沙箱服务注入的转发提示，形如 sandbox-egress-proxy:8889->mineru:8000
    for hint in os.environ.get("SANDBOX_TCP_FORWARDS", "").split(","):
        src, _, dst = hint.strip().partition("->")
        if dst.split(":")[0] == "mineru":
            return "http://" + src
    die("没有配置文档提取服务：沙箱里既没有 DOC_PARSE_URL，SANDBOX_TCP_FORWARDS 里也没有转发到 mineru 的端口。"
        "这要由管理员部署，不要自己安装 OCR 工具代替，告诉用户即可")


# 转发是内网直连，不能走沙箱的 HTTP 代理
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def api(method, url, data=None, headers=None, timeout=60, raw=False):
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with _opener.open(req, timeout=timeout) as r:
            body = r.read()
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")
        try:
            detail = json.loads(detail)["error"]["message"]
        except (ValueError, KeyError, TypeError):
            pass
        err = RuntimeError(f"提取服务返回 {e.code}：{clip(str(detail), 300)}")
        err.code = e.code
        raise err from None
    except (urllib.error.URLError, OSError) as e:
        err = RuntimeError(f"连不上提取服务 {url.split('/v1')[0]}：{getattr(e, 'reason', e)}。可能没有启动，告诉用户联系管理员")
        err.code = 0
        raise err from None
    return body if raw else json.loads(body)


def on_base(base, url):
    """服务返回的上传、下载地址只取路径部分：主机名是它自己看到的，沙箱里不一定能用"""
    return base + re.sub(r"^[a-z]+://[^/]+", "", url)


def parse_pages(spec, total):
    """"1-5,8" → [1,2,3,4,5,8]；空串是全部。写法不对或超出范围时返回 None，交给服务去判断"""
    if not spec:
        return list(range(1, total + 1))
    out = []
    for x in spec.split(","):
        m = re.fullmatch(r"\s*(\d+)\s*(?:-\s*(\d+)\s*)?", x)
        if not m or not 1 <= int(m[1]) <= int(m[2] or m[1]) <= total:
            return None
        out += range(int(m[1]), int(m[2] or m[1]) + 1)
    return sorted(set(out))


def spec_of(pages):
    return compact(pages, limit=10 ** 6).replace("、", ",")


def pdf_page_count(src):
    try:
        r = subprocess.run(["pdfinfo", str(src)], capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return 0
    m = re.search(rb"^Pages:\s+(\d+)", r.stdout, re.M)
    return int(m[1]) if m else 0


def plan_batches(src, pages, size):
    """长 PDF 按页分批，返回 [[页码…]…]；不需要分批或数不出页数时返回 [None]，整份一次处理"""
    if src.suffix.lower() != ".pdf" or size <= 0:
        return [None]
    nums = parse_pages(pages, pdf_page_count(src))
    if not nums or len(nums) <= size:
        return [None]
    # 最后一批太小就并进前一批
    n = max(1, round(len(nums) / size)) if len(nums) % size < size // 3 else -(-len(nums) // size)
    step = -(-len(nums) // n)
    return [nums[i:i + step] for i in range(0, len(nums), step)]


def cut_pdf(src, nums, dst):
    """只上传这一批的页，不重复上传整份文件。退出码 3 是有警告但已写出"""
    try:
        r = subprocess.run(["qpdf", str(src), "--pages", ".", spec_of(nums), "--", str(dst)], capture_output=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return r.returncode in (0, 3) and dst.is_file()


def submit(base, src, pages, ocr):
    size = src.stat().st_size
    body = {"tier": "basic", "ocr_mode": ocr, "page_range": pages,
            # 不把原文件名传给服务：日志里不留用户的文件名
            "files": [{"file_name": "document" + src.suffix.lower(), "bytes": size}]}
    task = api("POST", f"{base}/v1/tasks", json.dumps(body).encode(), {"Content-Type": "application/json"})
    up = task["files"][0]["upload"]
    with open(src, "rb") as f:
        headers = {**up["headers"], "Content-Length": str(size)}
        headers.setdefault("Content-Type", "application/octet-stream")
        api("PUT", on_base(base, up["url"]), f, headers, timeout=600)
    return task["task_id"]


def run_service(src, d, pages, ocr, wait, sha, size):
    """返回 [(这一批的原始页码或 None, 结果 zip 的内容)…] 和解析信息。
    没在 wait 秒内完成时退出码 3；做完的批次存在 parts/，同样的命令再运行一次会接着做"""
    base = service_url()
    state, parts = d / "task.json", d / "parts"
    want = {"pages": pages, "ocr": ocr, "sha256": sha, "batch": size}
    st = json.loads(state.read_text(encoding="utf-8")) if state.is_file() else {}
    if st.get("want") != want:
        shutil.rmtree(parts, ignore_errors=True)
        st = {"want": want, "batches": [{"pages": x} for x in plan_batches(src, pages, size)], "parse": {}}
    parts.mkdir(exist_ok=True)
    todo = st["batches"]

    def save():
        write_atomic(state, json.dumps(st))

    def label(b):
        return f"第 {compact(b['pages'])} 页" if b["pages"] else ""
    t0 = time.time()
    try:
        for i, b in enumerate(todo):
            out = parts / f"{i}.zip"
            if b.get("done") and out.is_file():
                continue
            tries = lost = resubmit = 0
            while True:
                task = None
                if b.get("task_id"):
                    try:
                        task = api("GET", f"{base}/v1/tasks/{b['task_id']}")
                    except RuntimeError as e:
                        # 404：服务重启过或结果过期，重新提交这一批
                        if e.code != 404:
                            raise
                if task is None or task["status"] in ("failed", "canceled", "waiting-file"):
                    piece, spec = src, pages
                    if b["pages"]:
                        spec = spec_of(b["pages"])
                        cut = parts / "batch.pdf"
                        cut.unlink(missing_ok=True)
                        b["cut"] = cut_pdf(src, b["pages"], cut)
                        if b["cut"]:
                            piece, spec = cut, ""
                    b["task_id"] = submit(base, piece, spec, ocr)
                    (parts / "batch.pdf").unlink(missing_ok=True)
                    save()
                    task = {"status": "pending"}
                while task["status"] not in ("completed", "partial", "failed", "canceled"):
                    if time.time() - t0 > wait:
                        word = "排队中" if task["status"] == "pending" else "处理中"
                        done = f"，已完成 {i}/{len(todo)} 批" if len(todo) > 1 else ""
                        print(f"还没完成（{word}{done}，这次等了 {int(time.time() - t0)} 秒）。再运行一次同样的命令会接着做，不会重新开始")
                        sys.exit(EXIT_RUNNING)
                    time.sleep(1.5)
                    try:
                        task, lost = api("GET", f"{base}/v1/tasks/{b['task_id']}"), 0
                    except RuntimeError as e:
                        # 服务可能正在重启：连不上先等一会儿；重启后任务没了就重新提交这一批
                        lost += 1
                        if e.code == 404 and lost <= 40:
                            task = {"status": "lost"}
                            break
                        if e.code not in (0, 502, 503) or lost > 40:
                            raise
                if task["status"] == "lost":
                    b.pop("task_id", None)
                    resubmit += 1
                    if resubmit > 2:
                        die("提取服务反复丢失任务，可能内存不足在不断重启，告诉用户联系管理员")
                    continue
                f = task["files"][0]
                if f["status"] == "completed" and f.get("result_url"):
                    break
                b.pop("task_id", None)
                save()
                tries += 1
                if tries > 1 or len(todo) == 1:
                    why = (f.get("error") or {}).get("message") or task["status"]
                    die(f"提取失败{('（' + label(b) + '）') if label(b) else ''}：{why}。"
                        + ("前面的批次已保存，再运行一次会从这一批重试；一直失败就用 --pages 跳过这几页，并告诉用户"
                           if len(todo) > 1 else "文件可能损坏或加了密码"))
            tmp = parts / "part.tmp"
            tmp.write_bytes(api("GET", on_base(base, f["result_url"]), timeout=600, raw=True))
            os.replace(tmp, out)
            b["done"] = True
            st["parse"] = f.get("parse") or {}
            save()
    except RuntimeError as e:
        die(str(e))
    return [(b["pages"] if b.get("cut") else None, (parts / f"{i}.zip").read_bytes()) for i, b in enumerate(todo)], st["parse"]


# ---------------------------------------------------------------- 渲染：MinerU 的块 → 文本

SYMBOLS = {"pm": "±", "times": "×", "leq": "≤", "le": "≤", "geq": "≥", "ge": "≥", "neq": "≠", "ne": "≠",
           "approx": "≈", "sim": "~", "cdot": "·", "circ": "°", "mu": "μ", "alpha": "α", "beta": "β",
           "gamma": "γ", "delta": "δ", "Delta": "Δ", "%": "%", "$": "$", "&": "&", "_": "_", "#": "#"}
SUPER = str.maketrans("0123456789+-", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻")


def simplify_math(s):
    r"""OCR 常把普通数字当成公式（如 1 1 . 2 \%），搜索时会找不到。能还原成普通文字的就还原，真公式返回 None"""
    t = re.sub(r"\\(?:left|right)(?![a-zA-Z])|\\[,;:! ]", "", s)
    t = re.sub(r"\\(?:mathrm|text|mathbf|mathit|textbf|textit)\s*\{([^{}]*)\}", lambda m: m.group(1).strip(), t)
    t = re.sub(r"\\([a-zA-Z]+|[%$&_#])", lambda m: SYMBOLS.get(m.group(1), m.group(0)), t)
    t = re.sub(r"\s+", "", t)
    t = re.sub(r"\^\{?(\[[\d,\-–]+\])\}?", r"\1", t)             # 引用角标 ^{[27]}
    t = re.sub(r"\^\{?([+-]?\d+)\}?", lambda m: m.group(1).translate(SUPER), t)
    if re.search(r"[\\{}^_]", t):
        return None
    # 连着两个以上字母运算的多半是真公式；只还原以数字为主的
    if not re.search(r"\d", t) or re.search(r"[A-Za-z]{1,}[=+*/][A-Za-z]", t):
        return None
    return t


def clean_math_in(s):
    def sub(m):
        inner = m.group(1)
        if not re.search(r"\\|\^|\d\s+[\d.]", inner):
            return m.group(0)
        plain = simplify_math(inner)
        return m.group(0) if plain is None else plain
    return re.sub(r"\$([^$\n]{1,120})\$", sub, s)


def inline(c):
    if c is None:
        return ""
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return "".join(inline(x) for x in c)
    t = c.get("type")
    body = c.get("content", "")
    if t == "equation_inline":
        plain = simplify_math(body if isinstance(body, str) else inline(body))
        return plain if plain is not None else f"${inline(body).strip()}$"
    return inline(body)


def list_lines(c):
    out = []
    for x in c if isinstance(c, list) else [c]:
        if isinstance(x, dict) and x.get("type") == "list":
            out += ["  " + y for y in list_lines(x.get("content", []))]
        else:
            s = inline(x).strip()
            if s:
                out.append(s)
    return out


class TableParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows, self.cell, self.eq = [], None, None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "tr":
            self.rows.append([])
        elif tag in ("td", "th"):
            if not self.rows:
                self.rows.append([])

            def span(k):
                v = a.get(k) or "1"
                return min(max(int(v), 1), 1000) if v.isdigit() else 1
            self.cell = {"t": "", "r": span("rowspan"), "c": span("colspan"), "h": tag == "th"}
            self.rows[-1].append(self.cell)
        elif tag == "eq" and self.cell is not None:
            self.eq = len(self.cell["t"])
        elif tag in ("br", "p", "li") and self.cell is not None and self.cell["t"]:
            self.cell["t"] += " "

    def handle_endtag(self, tag):
        if tag == "eq" and self.cell is not None and self.eq is not None:
            t = self.cell["t"]
            plain = simplify_math(t[self.eq:])
            self.cell["t"] = t[:self.eq] + (f"${t[self.eq:].strip()}$" if plain is None else plain)
            self.eq = None
        elif tag in ("td", "th"):
            self.cell = self.eq = None

    def handle_data(self, data):
        if self.cell is not None:
            self.cell["t"] += data


def parse_table(src):
    """HTML 表格 → (标题行, 表头, 数据行)。合并单元格展开成每行都有值，这样单独一行也看得懂；
    多层表头压成一行（销售额 / 一季度）"""
    p = TableParser()
    p.feed(src)
    rows = [r for r in p.rows if r]
    if not rows:
        return "", [], []
    width = max(sum(c["c"] for c in r) for r in rows)
    title = ""
    if len(rows) > 1 and len(rows[0]) == 1 and rows[0][0]["c"] >= width > 1:
        title = re.sub(r"\s+", " ", rows[0][0]["t"]).strip()
        rows = rows[1:]
    if all(c["h"] for c in rows[0]):
        nhead = next((i for i, r in enumerate(rows) if not all(c["h"] for c in r)), len(rows))
    elif any(c["c"] > 1 for c in rows[0]):
        nhead = max(c["r"] for c in rows[0])
    else:
        nhead = 1
    nhead = min(nhead, len(rows))
    grid = [[] for _ in rows]
    held = {}  # (行, 列) → 上面合并下来的值
    for i, r in enumerate(rows):
        col, cells = 0, list(r)
        while cells or (i, col) in held:
            if (i, col) in held:
                grid[i].append(held.pop((i, col)))
                col += 1
                continue
            c = cells.pop(0)
            t = clean_math_in(re.sub(r"\s+", " ", c["t"]).strip())
            # 占满整行的小标题只写一次
            whole = i >= nhead and len(r) == 1 and c["c"] >= width
            for k in range(c["c"]):
                v = "" if whole and k else t
                grid[i].append(v)
                for j in range(1, c["r"]):
                    held[(i + j, col + k)] = v
            col += c["c"]
    n = max(len(r) for r in grid)
    grid = [r + [""] * (n - len(r)) for r in grid]
    head = []
    for k in range(n):
        parts = []
        for r in grid[:nhead]:
            if r[k] and r[k] not in parts:
                parts.append(r[k])
        head.append(" / ".join(parts))
    return title, head, [r for r in grid[nhead:] if any(r)]


def md_row(cells):
    return "| " + " | ".join(c.replace("|", "\\|") for c in cells) + " |"


def table_md(head, rows):
    return "\n".join([md_row(head), "|" + " --- |" * len(head)] + [md_row(r) for r in rows])


CAPTION = re.compile(r"^(?:表|图|附表|附图|Table|Figure|Fig\.?)\s*[\dA-Z一二三四五六七八九十]+(?:[-.]\d+)*[.:：、]?$", re.I)


def render(b):
    """一个块 → {type, level, text, images, table_head}；文字为空返回 None"""
    t, c = b.get("type", "text"), b.get("content", "")
    out = {"type": "text", "level": None, "images": []}
    if t in ("doc_title", "paragraph_title"):
        s = re.sub(r"\s+", " ", inline(c)).strip()
        if not s:
            return None
        # 引导句、整句话、命令行都不是标题
        if is_intro(s) or PROMPT.match(s) or re.search(r"[。；]$", s) or (len(s) > 40 and "，" in s):
            out["text"] = s
            return out
        out.update(type="heading", level=0 if t == "doc_title" else max(1, (b.get("level") or 2) - 1), text=s)
        return out
    if t in ("table", "image", "chart"):
        cap, body, foot = [], [], []
        for x in c if isinstance(c, list) else []:
            xt = x.get("type", "")
            if x.get("image_path"):
                out["images"].append(x["image_path"])
            if xt == "table_body":
                title, head, rows = parse_table(x.get("content") or "")
                if head:
                    head, rows = clean_grid(head, rows)
                if title:
                    cap.append(title)
                if head:
                    body.append(table_md(head, rows))
            elif xt.endswith("_body"):
                s = inline(x.get("content")).strip()
                if s:
                    body.append(s)
            else:
                s = inline(x.get("content")).strip()
                if s:
                    (foot if xt.endswith("footnote") else cap).append(s)
        if t != "table":
            body = [f"![](images/{Path(p).name})" for p in out["images"]] + body
        elif not body:  # 没认出结构的表格，至少留下图片
            body = [f"![](images/{Path(p).name})" for p in out["images"]]
        out["type"] = "table" if t == "table" else "image"
        # 图的说明放在图后面，和原文一致；表的标题在表前面
        parts = [" ".join(cap)] + body if t == "table" else body + [" ".join(cap)]
        out["text"] = "\n\n".join(x for x in parts + [" ".join(foot)] if x)
    elif t == "list":
        out.update(type="list", text="\n".join(list_lines(c)))
    elif t in ("equation", "equation_interline", "interline_equation"):
        out["text"] = f"$$\n{inline(c).strip().strip('$').strip()}\n$$"
    elif t.startswith("code") or t == "algorithm":
        body = clean_code(inline(c)).strip("\n")
        if not body.strip():
            return None
        out.update(type="code", text="```\n" + body + "\n```")
    else:
        out["type"] = {"page_footnote": "footnote", "ref_text": "reference"}.get(t, "text")
        out["text"] = re.sub(r"[ \t]*\n[ \t]*", " ", inline(c)).strip()
    return out if out["text"].strip() else None


BORDER = re.compile(r"[\s+十|\-—_=]*")


def is_border(s):
    """命令行表格的边框，如 +-----+------+，OCR 常把 + 认成 十"""
    return bool(BORDER.fullmatch(s)) and "-" in s and bool(re.search(r"[+十|]", s))


def clean_code(t):
    """只去掉确定没有信息的东西，不猜内容：命令行表格的边框、连续空行；mysql> 提示符认错的改回来"""
    lines = [x for x in t.split("\n") if not is_border(x)]
    t = re.sub(r"\n{3,}", "\n\n", "\n".join(lines))
    return re.sub(r"^(\s*)mysq[1I|]\s?>", r"\1mysql>", t, flags=re.M)


def clean_grid(head, rows):
    """修正两种稳定出现的表格识别错误，并去掉命令行表格的边框残留"""
    if any(all(is_border(c) or not c for c in r) and any(r) for r in rows):
        def tidy(c):
            return re.sub(r"(?:\s*\|+|\s+I|\s+[1I|]?\s*-*[+十])$", "", c).strip()
        rows = [r for r in rows if not all(is_border(c) or not c for c in r)]
        rows = [[tidy(c) for c in r] for r in rows if any(c and c != h for c, h in zip(r, head))]  # 重复的表头也去掉
        head = [tidy(c) for c in head]
    n = len(head)
    h = n // 2
    # 第一行数据接在了表头后面，表头自己又重复了一次
    if n % 2 == 0 and n >= 4 and rows and all(head[:h]) and not any(head[h:]) and rows[0][:h] == head[:h] and any(rows[0][h:]) \
            and all(not any(r[h:]) for r in rows[1:]):
        return head[:h], [rows[0][h:]] + [r[:h] for r in rows[1:]]
    if n % 2 == 0 and n >= 4 and rows and all(head) and all(not any(r[n // 2:]) and any(r[:n // 2]) for r in rows):
        head, rows = head[:n // 2], [head[n // 2:]] + [r[:n // 2] for r in rows]
    # 1 000 000 被拆成两列：右边一列没有表头，并且全是三位数字
    k = 1
    while k < len(head):
        if not head[k] and rows and all(re.fullmatch(r"\d{1,3}(?: \d{3})*", r[k - 1]) and re.fullmatch(r"\d{3}(?: \d{3})*", r[k]) for r in rows):
            rows = [r[:k - 1] + [r[k - 1] + " " + r[k]] + r[k + 1:] for r in rows]
            head = head[:k] + head[k + 1:]
        else:
            k += 1
    return head, rows


def is_intro(s):
    """「以下面的查询为例：」这种引出下文的句子，常被认成标题"""
    return bool(re.search(r"[:：]$", s) and re.search(r"以下|如下|下面|下列|例如|为例|所示|包括", s)
                and not re.match(rf"第[{NUM}]+[章节条]|\d+(?:\.\d+)+", s))


def join_text(a, b):
    if re.search(r"[A-Za-z]-$", a) and re.match(r"[a-z]", b):
        return a[:-1] + b
    if re.search(rf"[{CJK}，。、；：（《“]$", a) or re.match(rf"[{CJK}，。、；：）》”]", b):
        return a + b
    return a + " " + b


CODE_TEX = re.compile(r"\\(?:texttt|mathtt|mathsf|tt)\b|\\text\s*\{\s*->")


def tex_to_code(t):
    """被认成公式的等宽字体代码（{ \\tt S E L E C T ~ …}）尽量还原成普通文字；还原不出像样的结果时返回 None"""
    t = re.sub(r"\\(?:begin|end)\s*\{[a-z]+\*?\}|\\tag\s*\{[^{}]*\}|&", " ", t)
    t = re.sub(r"\\\\", "\n", t)
    t = t.replace("\\_", "_").replace("\\ldots", "...").replace("\\star", "*").replace("~", "\x01")
    t = re.sub(r"_\s*\{\s*_?\s*\}", "_", t)
    t = re.sub(r"\\(?:quad|qquad|[ ,;:!])", "\x01", t)
    t = re.sub(r"\\[a-zA-Z]+", " ", t)
    for _ in range(6):  # 花括号里一个字母一个空格，去掉空格就是一个词
        t2 = re.sub(r"\{([^{}]*)\}", lambda m: "\x01" + re.sub(r"[ \t]+", "", m.group(1)) + "\x01", t)
        if t2 == t:
            break
        t = t2
    t = re.sub(r"(?<=\b\w) (?=\w\b)", "", t).replace("^", "")
    t = "\n".join(re.sub(r"[ \x01]+", " ", x).strip() for x in t.split("\n"))
    t = re.sub(r" ?_ ?", "_", re.sub(r"\n{2,}", "\n", t)).strip()
    words = re.findall(r"\w+", t)
    single = sum(len(w) == 1 and w.isalpha() for w in words)
    return t if len(words) >= 3 and single <= 0.25 * len(words) and not re.search(r"[\\{}]", t) else None


class TextLayer:
    """按坐标从 PDF 自带的文字层取原文。代码、命令行输出用它最准：不受识别错误影响，页面右边被裁掉的部分也在"""

    def __init__(self, src):
        self.src, self.size = src, {}
        try:
            r = subprocess.run(["pdfinfo", "-f", "1", "-l", "100000", str(src)], capture_output=True, timeout=120)
        except (OSError, subprocess.TimeoutExpired):
            return
        rot = {int(p) for p, v in re.findall(rb"^Page\s+(\d+) rot:\s+(\d+)", r.stdout, re.M) if int(v)}
        for p, w, h in re.findall(rb"^Page\s+(\d+) size:\s+([\d.]+) x ([\d.]+)", r.stdout, re.M):
            if int(p) not in rot:
                self.size[int(p)] = (float(w), float(h))

    def get(self, page, bbox):
        if page not in self.size or not bbox or max(bbox) > 1.01:
            return ""
        w, h = self.size[page]
        # 识别框常偏窄，左边放宽一些，免得丢掉行首字母
        x, y = max(0, int(bbox[0] * w) - 15), max(0, int(bbox[1] * h) - 2)
        cmd = ["pdftotext", "-enc", "UTF-8", "-layout", "-f", str(page), "-l", str(page), "-x", str(x), "-y", str(y),
               "-W", str(int(w * 2)), "-H", str(int((bbox[3] - bbox[1]) * h) + 5), str(self.src), "-"]
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            return ""
        lines = [x.rstrip() for x in r.stdout.decode("utf-8", "replace").replace("\f", "").split("\n")]
        lines = [x for x in lines if x]
        pad = min((len(x) - len(x.lstrip()) for x in lines), default=0)
        return "\n".join(x[pad:] for x in lines)


PROMPT = re.compile(r"(?:mysq[l1I|]\s?>|->\s)")


def code_area(b, others):
    """代码块上下延伸到相邻的块为止：识别框之间漏掉的代码行也在文字层里，中间不会有别的内容"""
    x = b.get("bbox")
    if not x or max(x) > 1.01:
        return None
    above = [o["bbox"][3] for o in others if o is not b and o.get("bbox") and o["bbox"][3] <= x[1] + 0.01]
    below = [o["bbox"][1] for o in others if o is not b and o.get("bbox") and o["bbox"][1] >= x[3] - 0.01]
    top = min(x[1], max(above) + 0.004) if above else min(x[1], 0.05)
    end = max(x[3], min(below) - 0.004) if below else max(x[3], 0.94)
    # 并排的两栏里，上下的空隙可能是另一栏的内容，不延伸
    wide = x[2] - x[0] > 0.35 or not any(o is not b and o.get("bbox") and o["bbox"][1] < x[3] and o["bbox"][3] > x[1] for o in others)
    return [x[0], top, x[2], end] if wide else x


def fix_code(b, r, page, layer, others=()):
    """代码块和被认成公式的代码：有文字层就取原文，没有就尽量还原，并标记出来供检查"""
    raw = r["text"]
    if r["type"] == "text" and PROMPT.match(raw) and not re.search(rf"[{CJK}]", raw):
        r = {**r, "type": "code", "text": "```\n" + clean_code(raw) + "\n```"}
        raw = r["text"]
    if not CODE_TEX.search(raw) and r["type"] != "code":
        return r
    inner = re.sub(r"^```\n|\n```$", "", raw)
    tex = bool(CODE_TEX.search(raw))
    # 正文里夹一个公式的不动，只处理整块都是公式的
    if tex and r["type"] != "code" and re.search(rf"[{CJK}]", raw):
        return r
    if layer:
        t = layer.get(page, code_area(b, others))
        # 取到的要和识别结果大致是同一段内容；公式形式的无从比较，只要求是正常文字
        same = norm(t)
        ok = len(same) >= 4 and "\ufffd" not in t
        if ok and not tex:
            ok = len(same) >= 0.6 * len(norm(inner)) and numbers(t).total() >= 0.5 * numbers(inner).total()
        if ok:
            return {**r, "type": "code", "text": "```\n" + clean_code(t).strip("\n") + "\n```"}
    if tex:
        t = tex_to_code(inner.strip().strip("$").strip())
        if t:
            return {**r, "type": "code", "text": "```\n" + clean_code(t) + "\n```", "flag": "公式还原"}
        return {**r, "flag": "公式"}
    return r


def in_margin(b):
    x = b.get("bbox")
    return bool(x) and max(x) <= 1.01 and x[2] - x[0] < 0.09 and (x[0] > 0.84 or x[2] < 0.1)


def open_code(t):
    """代码没写完：括号没配上，或停在逗号上"""
    t = re.sub(r"'[^'\n]*'", "", t.removeprefix("```\n").removesuffix("\n```")).rstrip()
    return (t.count("(") > t.count(")") or t.endswith(",")) and not re.search(r"^\s*\.\.\.\s*$", t, re.M)


def join_code(a, z):
    """接上两块代码；分界处重复取到的同一行只留一份"""
    x, y = a.removesuffix("\n```").split("\n"), z.removeprefix("```\n").split("\n")
    while len(x) > 1 and y and norm(x[-1]) and norm(x[-1]) == norm(y[0]):
        y.pop(0)
    return "\n".join(x + y)


def follows(a, z):
    """z 是不是 a 的后续：语句没写完，或者 a 是命令、z 是它的输出"""
    if re.match(r"```\n\s*(?:mysql>|CREATE |SELECT |ALTER |INSERT |UPDATE )", z):
        return False
    return open_code(a) or bool(re.search(r"^mysql>", a, re.M))


def from_middle(mid, sheets=None, layer=None, paged=False):
    blocks, notes, removed = [], [], []
    page_chars, marks = [], []
    for i, pg in enumerate(mid["pages"]):
        page = pg.get("page_idx", i) + 1
        n = pics = 0
        first = True  # 这一页的第一个正文块
        if sheets and i < len(sheets):  # Excel：每个工作表一页，表名当标题
            blocks.append({"type": "heading", "level": 1, "text": sheets[i], "images": [], "page": [page, page]})
        for b in pg.get("blocks", []):
            r = render(b)
            if r is None:
                continue
            if paged:
                r = fix_code(b, r, page, layer, pg["blocks"])
            n += len(re.sub(r"\s", "", re.sub(r"!\[\]\([^)]*\)", "", r["text"])))
            pics += len(r["images"]) if r["type"] != "table" else 0
            r["page"] = [page, page]
            digits = re.fullmatch(r"\d{1,4}", r["text"])
            margin = paged and in_margin(b) and (digits or r["type"] == "image")
            if b.get("type") in NOISE or margin:
                if digits and b.get("type") != "page_number":
                    marks.append((page, int(r["text"])))
                removed.append({"page": page, "type": "margin" if margin else b["type"], "text": r["text"]})
                continue
            if r["type"] == "text" and paged and re.match(r"注\s?\d+\s*[:：]", r["text"]) and (b.get("bbox") or [0, 0])[1] > 0.6:
                r["type"] = "footnote"
            if r["type"] == "footnote":  # 脚注夹在正文中间会打断句子，统一放到文末
                notes.append(r)
                continue
            # 文档标题只会在开头几页；后面的章标题、侧栏标题也常被认成文档标题，会错挂在所有段的标题路径上
            if paged and page > 3 and r["type"] == "heading" and r["level"] == 0:
                r["level"] = 1
            prev = blocks[-1] if blocks else None
            if b.get("continues_prev") and r["type"] in ("text", "reference"):
                same = next((x for x in reversed(blocks) if x["type"] == r["type"]), None)
                if same:
                    same["text"] = join_text(same["text"], r["text"])
                    same["page"][1] = page
                    first = False
                    continue
            turned = first and prev and prev["page"][1] == page - 1
            if paged and prev and prev["type"] == r["type"] and (turned or r["type"] == "code"):
                a, z = prev["text"], r["text"]
                if r["type"] == "code":
                    if follows(a, z):
                        prev["text"] = join_code(a, z)
                        prev.update({k: r[k] for k in ("flag",) if k in r})
                    else:
                        a = None
                elif len(a) > 20 and re.search(rf"[{CJK}，、]$", a) and re.match(rf"[{CJK}A-Za-z“‘（(《]", z) \
                        and not re.match(r"[图表注]\s?\d", a) and not re.match(r"[图表注]\s?\d", z):
                    prev["text"] = join_text(a, z)
                else:
                    a = None
                if a is not None:
                    prev["page"][1] = page
                    first = False
                    continue
            first = False
            # "表 1" 被认成标题时，并进后面的表格
            if r["type"] in ("table", "image") and prev and prev["type"] == "heading" and CAPTION.match(prev["text"]):
                r["text"] = blocks.pop()["text"] + "\n\n" + r["text"]
            blocks.append(r)
        page_chars.append({"page": page, "chars": n, "images": pics})
    blocks = strip_marks(blocks, marks, removed)
    if paged:
        blocks = mark_chapters(blocks, removed)
    return blocks + notes, removed, page_chars


def strip_marks(blocks, marks, removed):
    """译著页边常印着原书页码，有的会粘在段落开头。它和 PDF 页码的差在整本书里会慢慢变，
    所以拿前后十几页里已经认出来的页边码作参照；印在页脚的页码差值固定，不算"""
    printed = collections.Counter(int(x["text"]) - x["page"] for x in removed if x["type"] == "page_number" and x["text"].isdigit())
    printed = printed.most_common(1)[0][0] if printed else None
    marks = [(p, v - p) for p, v in marks if v - p != printed]
    out = []
    for b in blocks:
        out.append(b)
        if b["type"] not in ("text", "heading", "code"):
            continue
        # 代码块里只认三位数以上的，小数字可能是行号
        m = re.match(r"(```\n)(\d{3,4})(?: +(?=\S))", b["text"]) if b["type"] == "code" else re.match(r"()(\d{1,4})(?: (?=\S)|$)", b["text"])
        page = b["page"][0]
        if m and sum(abs(p - page) <= 15 and abs(d - (int(m[2]) - page)) <= 2 for p, d in marks) >= 2:
            removed.append({"page": page, "type": "margin", "text": m[2]})
            b["text"] = m[1] + b["text"][m.end():]
            if not b["text"]:
                out.pop()
    return out


CHAPTER = re.compile(r"第\s*[\d一二三四五六七八九十]{1,3}\s*章|附录\s*[A-Z\d一二三四五六七八九十]?|Chapter \d+|Appendix [A-Z]", re.I)
INDEX_TITLE = "书末索引"


def mark_chapters(blocks, removed):
    """「附录A」「第5章」常单独印在标题上方，被当成页眉去掉了。用它认出章标题，
    否则附录没有编号的小节会全部挂到最后一章下面。书末索引也单独标出来，默认不入库"""
    label, index = {}, set()
    for x in removed:
        t = x["text"].strip()
        if CHAPTER.fullmatch(t):
            label.setdefault(x["page"], re.sub(r"\s+", " ", t))
        elif t.lower() in ("索引", "index"):
            index.add(x["page"])
    letters = {b["text"] for b in blocks if b["type"] == "heading" and b["page"][0] in index and re.fullmatch(r"[A-Z]", b["text"])}
    if len(index) < 3 or len(letters) < 5:  # 讲数据库索引的章节，页眉也可能是「索引」
        index = set()
    out, seen, state = [], set(), None  # state: 索引还没到 / 在索引里 / 过了
    for b in blocks:
        page = b["page"][0]
        if b["type"] != "footnote" and index:
            if state is None and page in index:
                out.append({"type": "heading", "level": 1, "text": INDEX_TITLE, "images": [], "page": [page, page], "chapter": INDEX_TITLE})
                state = "in"
            elif state == "in" and page > max(index) and b["type"] == "heading":
                b.update(level=1, chapter=b["text"])
                state = "after"
        if page in label and page not in seen and page not in index and b["type"] != "image":
            if b["type"] == "heading":
                name = label[page]
                b.update(level=1, chapter=name)
                if not b["text"].startswith(name):
                    b["text"] = f"{name} {b['text']}"
            seen.add(page)
        out.append(b)
    return out


def slide_info(src):
    """每页的标题和是否隐藏。很多 PPT 的标题只是放在页面上方的普通文本框，没有用标题占位符，
    所以按位置和字号认；同一行的几个文本框（「某公司」「客户背景」）合成一个标题。读不了时返回空"""
    try:
        import pptx
        deck = pptx.Presentation(str(src))
        height = deck.slide_height or 1
        out = {}
        for n, slide in enumerate(deck.slides, 1):
            rows = []

            def walk(shapes, fx=lambda v: v, fy=lambda v: v):
                for s in shapes:
                    x, y = fx(s.left or 0), fy(s.top or 0)
                    if s.shape_type == 6:  # 组合里的坐标是另一套，换算回页面上的
                        off, ext = s._element.grpSpPr.find(".//{*}chOff"), s._element.grpSpPr.find(".//{*}chExt")
                        if off is None or ext is None:
                            walk(s.shapes, fx, fy)
                            continue
                        kx = (s.width or 0) / (int(ext.get("cx")) or 1)
                        ky = (s.height or 0) / (int(ext.get("cy")) or 1)
                        ox, oy, gx, gy = int(off.get("x")), int(off.get("y")), s.left or 0, s.top or 0
                        walk(s.shapes, lambda v, f=fx, k=kx, o=ox, g=gx: f(g + (v - o) * k), lambda v, f=fy, k=ky, o=oy, g=gy: f(g + (v - o) * k))
                        continue
                    if not s.has_text_frame:
                        continue
                    text = re.sub(r"\s+", " ", s.text_frame.text).strip()
                    if CJK_ONLY.search(text):  # 竖排的「目 录」
                        text = re.sub(r"(?<=[\u4e00-\u9fff]) (?=[\u4e00-\u9fff]$)", "", text) if len(text) <= 4 else text
                    if len(re.sub(r"[\W\d_]", "", text)) < 2 or len(text) > 60 or re.fullmatch(r"\S*(?:www\.|://|@)\S*", text):
                        continue
                    size = max((r.font.size.pt for p in s.text_frame.paragraphs for r in p.runs if r.font.size), default=0)
                    main = s.is_placeholder and s.placeholder_format.type in (1, 3)  # TITLE、CENTER_TITLE
                    rows.append((y / height, x, size, text, main))
            walk(slide.shapes)
            top = [r for r in rows if r[4]] or [r for r in rows if r[3].lower() in ("目录", "contents", "agenda")] or [r for r in rows if r[0] < 0.25]
            big = max((r[2] for r in top or rows), default=0)
            # 上方没有就取全页最大的字，如封面、目录、结束页
            pool = [r for r in top if not r[2] or r[2] > 0.6 * big] or [r for r in rows if r[2] == big]
            parts = []
            if pool:
                y = min(r[0] for r in pool)
                parts = [r[3] for r in sorted(pool, key=lambda r: r[1]) if abs(r[0] - y) < 0.04]
                if len("".join(parts)) > 60:
                    parts = parts[:1]
            out[n] = {"parts": parts, "hidden": slide._element.get("show") == "0"}
        return out
    except Exception:  # 老格式 .ppt、.odp，或者文件不规范：退回用提取结果里的第一行当标题
        return {}


CJK_ONLY = re.compile(r"^[\u4e00-\u9fff ]+$")
AUTO_ALT = re.compile(r"(?:\n\n[^\n]*)?\n\n(?:AI 生成的内容可能不正确。?|AI-generated content may be incorrect\.?)"
                      r"|\n\n[^\n]*(?:已自动生成说明|Description automatically generated)[^\n]*")


def by_slide(blocks, slides, removed):
    """PPT 一页讲一件事：每页一个标题，备注放回所在的页。隐藏页、重复页在这里做标记，分段时排除"""
    pages = {}
    for b in blocks:
        pages.setdefault(b["page"][0], []).append(b)
    out, seen, seen_notes = [], {}, set()
    for n in sorted(pages):
        meta = slides.get(n, {"parts": [], "hidden": False})
        body, notes = [], []
        for b in pages[n]:
            if b["type"] == "footnote":
                notes.append(b)
            elif not b["images"] and not norm(b["text"]):  # 用来画边框的空表格
                removed.append({"page": n, "type": "empty", "text": b["text"]})
            else:
                if b["type"] == "heading":
                    b.update(type="text", level=None)
                body.append(b)
        parts = meta["parts"]
        if not parts:
            first = next((b["text"] for b in body if b["type"] == "text" and len(b["text"]) <= 40 and len(re.sub(r"[\W\d_]", "", b["text"])) >= 2), None)
            parts = [first] if first else []
        # 标题移到最前面，正文里不再重复
        for x in {norm(p) for p in parts}:
            hit = next((b for b in body if b["type"] in ("text", "list") and norm(b["text"]) == x), None)
            if hit:
                body.remove(hit)
        title = " ".join(re.sub(r"\s+", " ", p) for p in parts) or f"第 {n} 页"
        head = {"type": "heading", "level": 0 if n == 1 and parts else 1, "text": title, "images": [], "page": [n, n], "slide": True}
        key = norm(title + "".join(re.sub(r"!\[\]\([^)]*\)", "", b["text"]) for b in body))
        mark = {}
        if meta["hidden"]:
            mark["skip"] = "隐藏页"
        elif len(key) >= 10 and key in seen and not notes:
            mark["skip"] = "重复页"
        else:
            seen.setdefault(key, n)
        said = "\n\n".join(b["text"] for b in notes)
        if notes and norm(said) in seen_notes and not meta["hidden"]:
            removed.append({"page": n, "type": "repeated_note", "text": said})
        elif notes:
            if not meta["hidden"]:
                seen_notes.add(norm(said))
            for i, b in enumerate(notes):
                b.update(type="text", text=("备注：" if i == 0 else "") + b["text"])
            body += notes
        for b in [head] + body:
            b.update(mark)
            out.append(b)
    return out


def decode(raw):
    for enc in ("utf-8-sig", "gb18030", "utf-16"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            pass
    return raw.decode("utf-8", "replace"), "utf-8(有乱码)"


def from_text(s):
    blocks, buf, fence = [], [], False

    def flush():
        t = "\n".join(buf).strip("\n")
        buf.clear()
        if t.strip():
            kind = "table" if re.match(r"\s*\|.*\|\s*\n\s*\|[\s:|-]+\|", t) else \
                "list" if re.match(r"\s*(?:[-*+]|\d+[.)])\s", t) else "text"
            blocks.append({"type": kind, "level": None, "text": t, "images": [], "page": [1, 1]})
    for line in s.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if re.match(r"\s*(```|~~~)", line):
            fence = not fence
        m = None if fence else re.match(r"(#{1,6})\s+(.+?)\s*#*$", line)
        if m:
            flush()
            blocks.append({"type": "heading", "level": len(m.group(1)) - 1, "text": m.group(2), "images": [], "page": [1, 1]})
        elif not line.strip() and not fence:
            flush()
        else:
            buf.append(line)
    flush()
    return blocks


def write_content(d, blocks):
    """拼成 content.md，并记下每个块的起止位置"""
    parts, pos = [], 0
    for i, b in enumerate(blocks):
        t = b.pop("text")
        if b["type"] == "heading":
            t = "#" * min(b["level"] + 1, 6) + " " + t
        if parts:
            parts.append("\n\n")
            pos += 2
        b.update(id=i, start=pos, end=pos + len(t))
        parts.append(t)
        pos += len(t)
    write_atomic(d / "content.md", "".join(parts))
    write_jsonl(d / "blocks.jsonl", blocks)
    return pos


def pdf_text_pages(src):
    """PDF 自带的文字层，用来反查提取有没有漏。没有 pdftotext 或打不开时返回空"""
    try:
        r = subprocess.run(["pdftotext", "-enc", "UTF-8", str(src), "-"], capture_output=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        return []
    return r.stdout.decode("utf-8", "replace").split("\f")[:-1] if r.returncode == 0 else []


def norm(s):
    s = unicodedata.normalize("NFKC", s)
    return "".join(ch for ch in s if ch.isalnum())


def numbers(s):
    return collections.Counter(re.findall(r"\d+(?:\.\d+)?", unicodedata.normalize("NFKC", s)))


def compare_text_layer(src, text, page_chars):
    layer = pdf_text_pages(src)
    if len(layer) < len(page_chars) or not page_chars:
        return None
    layer = [layer[p["page"] - 1] for p in page_chars if p["page"] <= len(layer)]
    total = sum(len(norm(x)) for x in layer)
    if total < 80 * len(layer):
        return {"text_layer": False}
    low = [p["page"] for p, x in zip(page_chars, layer) if len(norm(x)) > 100 and p["chars"] < 0.7 * len(norm(x))]
    want, got = numbers("\n".join(layer)), numbers(text)
    miss = want - got
    return {"text_layer": True, "low_pages": low,
            "number_recall": round(1 - sum(miss.values()) / max(1, sum(want.values())), 4),
            "missing_numbers": [k for k, _ in miss.most_common(8)]}


def read_result(data, d, nums, by_page, tag):
    """解开一批的结果：图片写到 images/，返回 middle_json。nums 是这一批各页在原文件里的页码"""
    mid, rename = None, {}

    def new_name(base):
        # 服务按页序从 0 编号，改成原文件的页码，和分段里的页码对得上，各批之间也不会重名
        m = re.match(r"page_(\d+)_(.+)", base) if by_page else None
        if not m:
            return tag + base
        k = int(m[1])
        return f"p{nums[k] if nums and k < len(nums) else k + 1}_{m[2]}"
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for n in z.namelist():
            base = n.rsplit("/", 1)[-1]
            if base == "middle_json.json" or base.endswith("_middle.json"):
                mid = json.loads(z.read(n))
            elif re.search(r"(^|/)images/[^/]+$", n):  # 只取文件名，不信任压缩包里的路径
                (d / "images").mkdir(exist_ok=True)
                rename[base] = new_name(base)
                (d / "images" / rename[base]).write_bytes(z.read(n))
    if mid is None:
        die("提取服务的结果里没有 middle_json，服务版本可能不对，告诉用户联系管理员")

    def walk(x):
        if isinstance(x, dict):
            if isinstance(x.get("image_path"), str):
                base = x["image_path"].rsplit("/", 1)[-1]
                x["image_path"] = "images/" + rename.get(base, base)
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(mid["pages"])
    if nums:
        for i, pg in enumerate(mid["pages"]):
            k = pg.get("page_idx", i)
            pg["page_idx"] = nums[k] - 1 if k < len(nums) else k
    return mid


def cmd_extract(a):
    src = Path(a.file)
    if not src.is_file():
        die(f"没有这个文件：{src}")
    ext = src.suffix.lower()
    if ext not in TEXT_EXT | CSV_EXT | SERVICE_EXT:
        die(f"不支持 {ext or '没有扩展名的'} 文件。支持 PDF、图片、Word、PPT、Excel、CSV、HTML、EPUB、Markdown、TXT；压缩包先解压")
    d = Path(a.out) if a.out else src.with_name(src.name + ".ingest")
    sha = hashlib.sha256()
    with open(src, "rb") as f:
        for part in iter(lambda: f.read(1 << 20), b""):
            sha.update(part)
    sha = sha.hexdigest()
    opts = {"pages": a.pages, "ocr": a.ocr}
    if (d / "info.json").is_file() and not a.force:
        info = load_info(d)
        if info["file"]["sha256"] == sha and info["extract"]["options"] == opts:
            print("文件没有变化，沿用上次的提取结果（要重新提取加 --force）")
            return summary(d, info)
        if info["file"]["sha256"] != sha and not a.out and info["file"]["name"] != src.name:
            die(f"{d} 是另一个文件的结果，用 -o 指定别的目录")
    d.mkdir(parents=True, exist_ok=True)

    removed, page_chars, engine, layer = [], [], "local", None
    if ext in TEXT_EXT:
        s, enc = decode(src.read_bytes())
        blocks = from_text(s)
        engine = f"local({enc})"
    elif ext in CSV_EXT:
        s, enc = decode(src.read_bytes())
        delim = "\t" if ext == ".tsv" else ","
        rows = [[re.sub(r"\s+", " ", c).strip() for c in r] for r in csv.reader(io.StringIO(s), delimiter=delim)]
        rows = [r for r in rows if any(r)]
        if not rows:
            die("表格是空的")
        n = max(map(len, rows))
        rows = [r + [""] * (n - len(r)) for r in rows]
        blocks = [{"type": "table", "level": None, "text": table_md(rows[0], rows[1:]), "images": [], "page": [1, 1]}]
        engine = f"local({enc})"
    else:
        results, parse = run_service(src, d, a.pages, a.ocr, a.wait, sha, a.batch)
        shutil.rmtree(d / "images", ignore_errors=True)
        mid = None
        for i, (nums, data) in enumerate(results):
            part = read_result(data, d, nums, ext == ".pdf" or ext in SLIDE_EXT, f"b{i + 1}_" if len(results) > 1 else "")
            if mid is None:
                mid = part
            else:
                mid["pages"] += part["pages"]
        del results
        mode = ((mid.get("extensions") or {}).get("mineru") or {}).get("parse_mode")
        paged = ext == ".pdf"
        sheets = None
        if ext == ".xlsx":
            try:
                import openpyxl
                wb = openpyxl.load_workbook(src, read_only=True)
                sheets = wb.sheetnames if len(wb.sheetnames) == len(mid["pages"]) else None
                wb.close()
            except Exception:  # 只是补表名，失败不影响提取
                sheets = None
        # OCR 模式下的文字层（如果有）是别的软件识别的，不一定可靠，不用
        blocks, removed, page_chars = from_middle(mid, sheets, TextLayer(src) if paged and mode == "txt" else None, paged)
        for b in blocks:
            if b["type"] == "image" and not paged:
                b["text"] = AUTO_ALT.sub("", b["text"])
        if ext in SLIDE_EXT:
            blocks = by_slide(blocks, slide_info(src) if ext == ".pptx" else {}, removed)
        engine = "mineru " + str(parse.get("parser_version") or mid["metadata"]["producer"].get("version", ""))
        opts_mode = mode
    if not any(b["type"] != "heading" for b in blocks):
        (d / "task.json").unlink(missing_ok=True)
        shutil.rmtree(d / "parts", ignore_errors=True)
        die("没有提取到正文。可能是空文件、加密文件或纯图片内容；PDF 可以加 --ocr ocr 再试")
    write_jsonl(d / "removed.jsonl", removed)
    chars = write_content(d, blocks)
    content = load_content(d)
    if ext == ".pdf":
        layer = compare_text_layer(src, content + "\n".join(r["text"] for r in removed), page_chars)
    for f in ("chunks.jsonl", "excluded.json", "task.json"):
        (d / f).unlink(missing_ok=True)
    shutil.rmtree(d / "parts", ignore_errors=True)
    info = {
        "doc_id": sha[:12],
        "file": {"name": src.name, "sha256": sha, "type": ext[1:], "bytes": src.stat().st_size,
                 "pages": len(page_chars) or None},
        "extract": {"engine": engine, "options": opts, "mode": opts_mode if page_chars else "text",
                    "chars": chars, "removed": dict(collections.Counter(r["type"] for r in removed)),
                    "text_layer": layer,
                    # 只有以图为主、几乎没有文字的页才记
                    "sparse_pages": [p["page"] for p in page_chars if p["chars"] < 50]
                    if ext == ".pdf" else picture_pages(content, read_jsonl(d / "blocks.jsonl")) if ext in SLIDE_EXT else []},
        "split": None, "result": None, "status": "extracted", "kb_document_id": None,
    }
    save_info(d, info)
    summary(d, info)


def picture_pages(content, blocks):
    """标题以外几乎没有字、只有图片的 PPT 页；图里的字不会提取。封面本来字就少，不算"""
    n, pics = collections.Counter(), set()
    for b in blocks:
        if b.get("skip"):
            continue
        if b["images"]:
            pics.add(b["page"][0])
        if b["type"] != "heading":
            n[b["page"][0]] += 20 * (b["page"][0] == 1) + len(norm(re.sub(r"!\[\]\([^)]*\)", "", content[b["start"]:b["end"]])))
    return [p for p in sorted(pics) if n[p] < 20]


def summary(d, info):
    f, e = info["file"], info["extract"]
    kinds = collections.Counter(b["type"] for b in read_jsonl(d / "blocks.jsonl"))
    names = {"heading": "标题", "text": "段落", "table": "表格", "image": "图片", "list": "列表",
             "footnote": "脚注", "reference": "参考文献条目", "code": "代码"}
    print(f"目录：{d}")
    print(f"{f['name']}：{str(f['pages']) + ' 页，' if f['pages'] else ''}{e['chars']} 字，"
          + "，".join(f"{names.get(k, k)} {v}" for k, v in kinds.most_common()))
    if e["mode"] == "ocr":
        print("方式：OCR（扫描件）。金额、日期、编号可能认错，关键数据要对照原图")
    if e["removed"]:
        print(f"去掉了页眉页脚等 {sum(e['removed'].values())} 处（留底在 removed.jsonl）")
    for w in extract_warnings(info):
        print("注意：" + w)
    print(f"下一步：doc-ingest outline {d}")


def extract_warnings(info):
    e, out = info["extract"], []
    if e["sparse_pages"] and "." + info["file"]["type"] in SLIDE_EXT:
        out.append(f"第 {compact(e['sparse_pages'])} 页除了标题几乎只有图片，图里的字没有转成文字，搜不到")
    elif e["sparse_pages"]:
        out.append(f"第 {compact(e['sparse_pages'])} 页几乎没有文字，可能是空白页、整页图片或漏提取")
    t = e.get("text_layer") or {}
    if t.get("low_pages"):
        out.append(f"第 {compact(t['low_pages'])} 页提取的字数明显少于 PDF 文字层")
    if t.get("text_layer") and t["number_recall"] < 0.95:
        out.append(f"PDF 文字层里的数字有 {1 - t['number_recall']:.0%} 没对上，如 {'、'.join(t['missing_numbers'][:6])}"
                   "（也可能是图表里的刻度）")
    return out


def compact(nums, limit=12):
    """[1,2,3,7] → 1-3、7"""
    out, i = [], 0
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        out.append(str(nums[i]) if i == j else f"{nums[i]}-{nums[j]}")
        i = j + 1
    return "、".join(out[:limit]) + (f" 等 {len(nums)} 处" if len(out) > limit else "")


# ---------------------------------------------------------------- 分段

NUM = "一二三四五六七八九十百零〇\\d"


def heading_level(text, level):
    """编号比识别出来的级别可靠：PDF 里各级标题常被认成同一级"""
    if level == 0:
        return 0
    if re.match(rf"第[{NUM}]+[编篇部]", text):
        return 1
    if re.match(rf"第[{NUM}]+章", text):
        return 2
    if re.match(rf"第[{NUM}]+节", text):
        return 3
    if re.match(rf"第[{NUM}]+条", text):
        return 4
    m = re.match(r"(\d{1,2}(?:\.\d{1,2})*)[.、．]?(?=\s|[^\d.%])", text)
    if m:
        return 1 + m.group(1).count(".") + 1
    if re.match(r"[一二三四五六七八九十]+、", text):
        return 2
    if re.match(r"[（(][一二三四五六七八九十]+[）)]", text):
        return 3
    return level + 1


BACK_MATTER = re.compile(r"附录|参考文献|致谢|索引$|后记|结语|(?:references|bibliography|acknowledge?ments?|appendix)\b", re.I)


def heading_levels(content, blocks, pats=()):
    """每个标题的级别。PDF 里「5.5.3 减少碎片」和它下面没有编号的「行碎片」常被认成同一级，
    把没有编号的放到最近的编号标题下面；紧挨着新一章第一节的（6.1 前面的「查询性能优化」）是章标题"""
    heads = []
    for b in blocks:
        t = re.sub(r"^#+ ", "", content[b["start"]:b["end"]])
        if b["type"] == "heading" or (b["type"] == "text" and len(t) <= 60 and any(x.search(t) for x in pats)):
            m = re.match(r"(\d{1,2})(?:\.\d{1,2})+(?!\d)", t)
            heads.append((b, t, m and m[1]))
    out, last = {}, None  # last: (原级别, 换算后的级别, 章号)
    for i, (b, t, chapter) in enumerate(heads):
        if b.get("slide"):  # PPT 每页的标题都是同一级，第一页的标题是整份的标题
            out[b["id"]] = 2 if b["level"] else 0
            continue
        raw = b["level"] if b["level"] is not None else 1
        lv = heading_level(t, raw)
        if b.get("chapter"):
            n = re.search(r"\d+", b["chapter"])
            lv = 2
            last = (raw, lv, n[0] if n else b["chapter"])
        elif chapter:
            last = (raw, lv, chapter)
        elif last and b["type"] == "heading" and lv == raw + 1 and raw == last[0] and not BACK_MATTER.match(t):
            nxt = heads[i + 1][2] if i + 1 < len(heads) else None
            lv = 2 if nxt and nxt != last[2] else last[1] + 1
        out[b["id"]] = lv
    return out


def sentences(content, s, e, limit):
    """把过长的段落按句子切成不超过 limit 的几块；单句仍超长时按逗号、最后按长度切"""
    cuts, pos = [], s
    while e - pos > limit:
        win = content[pos:pos + limit]
        best = 0
        for pat in (r"[。！？；!?;][”’」』）)]*|\n|(?<=[a-z\])\d])\.(?=\s)", r"[，,、：:]", r"\s"):
            hits = [m.end() for m in re.finditer(pat, win)]
            hits = [h for h in hits if h >= limit * 0.3]
            if hits:
                best = hits[-1]
                break
        pos += best or limit
        cuts.append(pos)
    edges = [s] + cuts + [e]
    return list(zip(edges, edges[1:]))


def table_units(content, s, e, limit):
    """超长表格按行切，每块重复表头"""
    text = content[s:e]
    m = re.search(r"^\|.*\|\n\|(?: ?:?-{3,}:? ?\|)+(?=\n|$)", text, re.M)
    if e - s <= limit or not m:
        return [(s, e, "")]
    lead = text[:m.start()].strip()
    head = m.group(0)
    prefix = (clip(lead, 120) + "\n\n" if lead else "") + head + "\n"
    out, begin, pos = [], s, s + m.end()
    for line in re.finditer(r"\n[^\n]*", text[m.end():]):
        end = s + m.end() + line.end()
        if end - begin > limit and pos > s + m.end() and pos > begin:
            out.append((begin, pos, prefix if out else ""))
            begin = pos
        pos = end
    out.append((begin, e, prefix if out else ""))
    return out


def code_units(content, s, e, limit):
    """代码块和独立公式不从中间切开；实在太长时在行尾切（优先空行、分号结尾），每块补全 ``` 围栏"""
    text = content[s:e]
    m = re.match(r"(```[^\n]*\n)(.*)\n```$", text, re.S)
    if e - s <= limit or not m:
        return [(s, e, "", "")]
    out, begin, stop = [], s, s + m.end(2)
    while stop - begin > limit:
        win = content[begin:begin + limit]
        hits = []
        for pat in (r"\n[ \t]*\n", r";[ \t]*\n", r"\n"):
            hits = [h.end() for h in re.finditer(pat, win) if h.end() >= limit * 0.3]
            if hits:
                break
        cut = begin + (hits[-1] if hits else limit)
        out.append((begin, cut, m.group(1) if out else "", "```"))
        begin = cut
    out.append((begin, e, m.group(1) if out else "", ""))
    return out


def auto_limit(content):
    cjk = len(re.findall(f"[{CJK}]", content))
    return 800 if cjk > 0.2 * max(1, len(re.sub(r"\s", "", content))) else 2000


def build_chunks(content, blocks, p):
    limit, small = p["max_chars"], p["min_chars"]
    pats = [re.compile(x) for x in p["heading_patterns"]]
    drop = [x.strip().lower() for x in p["exclude"]]
    levels = heading_levels(content, blocks, pats)
    slides, base_limit, long_page = any(b.get("slide") for b in blocks), limit, {}
    for b in blocks if slides else ():
        long_page[b["page"][0]] = long_page.get(b["page"][0], 0) + b["end"] - b["start"] + 2
    path, chunks, excluded = [], [], []   # path: [(level, title)]
    cur, pending, skip_level, notes_path = [], [], None, []

    def titles():
        return [t for _, t in path]

    def rooted():
        return bool(path) and path[0][0] == 0

    def flush():
        if cur:
            # 路径取正文所在的章节：开头可能连着文档标题、上级标题
            chunks.append({"units": list(cur), "path": next((u["path"] for u in cur if not u["head"]), cur[-1]["path"])})
            cur.clear()

    def size():
        return cur[-1]["end"] - cur[0]["start"] if cur else 0

    glue = False
    for b in blocks:
        s, e, text = b["start"], b["end"], content[b["start"]:b["end"]]
        head = b["type"] == "heading"
        title = re.sub(r"^#+ ", "", text)
        if b.get("skip") and not (b["skip"] == "隐藏页" and p.get("include_hidden")):
            excluded.append({"start": s, "end": e, "reason": b["skip"]})
            continue
        if slides:  # 略长的一页不拆开
            limit = base_limit * 1.5 if long_page[b["page"][0]] <= base_limit * 1.5 else base_limit
        if not head and b["type"] == "text" and len(text) <= 60 and any(x.search(text) for x in pats):
            head, title = True, text
        if head:
            lv = levels[b["id"]]
            if skip_level is not None and lv > skip_level:
                excluded.append({"start": s, "end": e, "reason": "章节"})
                continue
            skip_level = None
            bare = re.sub(r"^[\d.\s、一二三四五六七八九十]+", "", title).strip(" :：").lower()
            flush()
            glue = False
            while path and path[-1][0] >= lv:
                path.pop()
            if bare in drop or title.strip().lower() in drop:
                excluded.append({"start": s, "end": e, "reason": "章节"})
                skip_level = lv
                continue
            path.append((lv, title))
            pending.append({"start": s, "end": e, "prefix": "", "suffix": "", "b": b, "path": titles(), "head": True, "root": rooted()})
            continue
        if b["type"] == "footnote":
            if skip_level is not None:
                skip_level = None
            if "脚注" in drop or "footnotes" in drop:
                excluded.append({"start": s, "end": e, "reason": "脚注"})
                continue
            if path != [(9, "脚注")]:
                flush()
                root = [x for x in path if x[0] == 0]
                path[:] = [(9, "脚注")]
                notes_path = [t for _, t in root] + ["脚注"]
        elif skip_level is not None:
            excluded.append({"start": s, "end": e, "reason": "章节"})
            continue
        here = notes_path if b["type"] == "footnote" else titles()
        if b["type"] == "table":
            parts = [(*x, "") for x in table_units(content, s, e, p["max_table"])]
        elif b["type"] == "code" or text.startswith(("```", "$$")):
            parts = code_units(content, s, e, p["max_table"])
        else:
            parts = [(x, y, "", "") for x, y in sentences(content, s, e, limit)] if e - s > limit * 1.2 else [(s, e, "", "")]
        for x, y, prefix, suffix in parts:
            u = {"start": x, "end": y, "prefix": prefix, "suffix": suffix, "b": b, "path": here, "head": False, "root": rooted()}
            if pending:
                cur.extend(pending)
                pending.clear()
            only_head = all(k["head"] for k in cur)
            gap = cur and excluded and any(cur[-1]["end"] <= z["start"] < x for z in excluded[-50:])
            if cur and (gap or prefix or (not only_head and not glue and y - cur[0]["start"] > limit)):
                flush()
            cur.append(u)
            if suffix:  # 补过围栏的半块后面不能再接别的内容
                flush()
                glue = False
                continue
            tail = content[x:y].rstrip()
            # "应提交以下材料：" 不能和后面的清单分开
            glue = b["type"] in ("text", "list") and tail.endswith(("：", ":")) and size() < limit * 1.5
    if pending:
        cur.extend(pending)
    flush()

    limit = base_limit
    # 太短的段并到同一上级标题下的相邻段
    def common(a, b):
        out = []
        for x, y in zip(a, b):
            if x != y:
                break
            out.append(x)
        return out

    def fits(a, b):
        ua, ub = a["units"], b["units"]
        if any(u["prefix"] for u in ub) or ua[-1]["suffix"] or any(ua[-1]["end"] <= z["start"] < ub[0]["start"] for z in excluded):
            return False
        if (a["path"][-1:] == ["脚注"]) != (b["path"][-1:] == ["脚注"]):
            return False
        if slides and ua[-1]["b"]["page"][0] != ub[-1]["b"]["page"][0]:  # PPT 不跨页合并
            return False
        pa, pb, total = a["path"], b["path"], ub[-1]["end"] - ua[0]["start"]
        if pa == pb:
            return total <= limit * 1.25
        # 不同小节只有同属一个章节时才合并，不跨章；文档标题不算章节
        base = len(common(pa, pb))
        rooted = ua[0]["root"]
        siblings = len(pa) == len(pb) == base + 1 and base > (1 if rooted else 0)
        # 标题后面的导语可以并进第一个小节
        lead = base == len(pa) < len(pb)
        return (siblings or lead) and total <= limit
    i = 0
    while i < len(chunks):
        c = chunks[i]
        if c["units"][-1]["end"] - c["units"][0]["start"] < small:
            for a, b in ((i, i + 1), (i - 1, i)):
                if a >= 0 and b < len(chunks) and fits(chunks[a], chunks[b]):
                    m = {"units": chunks[a]["units"] + chunks[b]["units"], "path": common(chunks[a]["path"], chunks[b]["path"])
                         or chunks[a]["path"]}
                    chunks[a:b + 1] = [m]
                    i = max(a - 1, -1)
                    break
        i += 1
    return [make_chunk(content, c["units"][0]["start"], c["units"][-1]["end"], c["units"][0]["prefix"], c["path"],
                       [u["b"] for u in c["units"]], c["units"][-1]["suffix"]) for c in chunks], excluded


def make_chunk(content, s, e, prefix, path, blocks, suffix=""):
    kinds = {b["type"] for b in blocks if b["type"] != "heading"}
    return {"id": 0, "heading_path": path, "text": prefix + content[s:e] + suffix, "prefix": prefix, "suffix": suffix, "start": s, "end": e,
            "pages": [min(b["page"][0] for b in blocks), max(b["page"][1] for b in blocks)],
            "type": kinds.pop() if len(kinds) == 1 else "mixed" if kinds else "heading",
            "images": sorted({f"images/{Path(i).name}" for b in blocks for i in b["images"]})}


def number(chunks):
    for i, c in enumerate(chunks, 1):
        c["id"] = i
    return chunks


def sizes(chunks):
    n = sorted(len(c["text"]) for c in chunks)
    return f"{len(chunks)} 段，每段 {n[0]}～{n[-1]} 字，中位数 {n[len(n) // 2]} 字"


def cmd_split(a):
    d = Path(a.dir)
    info, content = load_info(d), load_content(d)
    for x in a.heading_pattern:
        try:
            re.compile(x)
        except re.error as e:
            die(f"标题规则 {x!r} 不是合法的正则：{e}")
    mx = a.max_chars or auto_limit(content)
    if mx < 100:
        die("--max-chars 不能小于 100")
    exclude = [] if a.exclude == "" else re.split(r"[,，]", a.exclude) if a.exclude else DEFAULT_EXCLUDE
    p = {"max_chars": mx, "min_chars": a.min_chars if a.min_chars is not None else mx // 8,
         "max_table": a.max_table or mx * 3, "heading_patterns": a.heading_pattern, "exclude": exclude}
    blocks = read_jsonl(d / "blocks.jsonl")
    if any(b.get("skip") for b in blocks):
        p["include_hidden"] = a.include_hidden
    if (info.get("split") or {}).get("manual"):
        print("注意：重新分段会丢掉之前的手工调整（merge / cut）")
    chunks, excluded = build_chunks(content, blocks, p)
    if not chunks:
        die("没有分出任何段，检查 --exclude 是不是把正文排除了")
    write_jsonl(d / "chunks.jsonl", number(chunks))
    write_atomic(d / "excluded.json", json.dumps(excluded))
    info["split"] = {"version": VERSION, **p, "manual": 0}
    info["status"] = "split"
    save_info(d, info)
    print(sizes(chunks) + f"（上限 {mx}）")
    named = [x for x in excluded if x["reason"] not in ("隐藏页", "重复页")]
    if named:
        print(f"按 --exclude 排除了 {sum(x['end'] - x['start'] for x in named)} 字（{'、'.join(exclude)}），不入库")
    for why, how in (("隐藏页", "放映时不显示，要入库加 --include-hidden"), ("重复页", "和前面的页内容相同")):
        nums = sorted({b["page"][0] for b in blocks if b.get("skip") == why})
        if nums and any(x["reason"] == why for x in excluded):
            print(f"{why}没有入库：第 {compact(nums, 40)} 页（{how}）")
    print()
    run_check(d, info, content, chunks)


def cmd_merge(a):
    d = Path(a.dir)
    info, content, chunks = load_info(d), load_content(d), need_chunks(d)
    m = re.fullmatch(r"(\d+)-(\d+)", a.range)
    if not m or not 1 <= int(m[1]) < int(m[2]) <= len(chunks):
        die(f"范围写成 3-4 这样，编号在 1～{len(chunks)} 之间")
    i, j = int(m[1]) - 1, int(m[2])
    part = chunks[i:j]
    for x, y in zip(part, part[1:]):
        if content[x["end"]:y["start"]].strip():
            die("这几段中间有被排除的内容，不能合并")
    first = part[0]
    first.update(end=part[-1]["end"], suffix=part[-1].get("suffix", ""),
                 text=first["prefix"] + content[first["start"]:part[-1]["end"]] + part[-1].get("suffix", ""),
                 pages=[min(c["pages"][0] for c in part), max(c["pages"][1] for c in part)],
                 type=first["type"] if len({c["type"] for c in part}) == 1 else "mixed",
                 images=sorted({x for c in part for x in c["images"]}))
    chunks[i:j] = [first]
    finish_manual(d, info, content, chunks, f"合并完成，新编号 {i + 1}")


def cmd_cut(a):
    d = Path(a.dir)
    info, content, chunks = load_info(d), load_content(d), need_chunks(d)
    if not 1 <= a.id <= len(chunks):
        die(f"编号在 1～{len(chunks)} 之间")
    c = chunks[a.id - 1]
    body = content[c["start"]:c["end"]]
    if body.count(a.before) != 1:
        die(f"这一段里「{clip(a.before, 30)}」出现了 {body.count(a.before)} 次，要写一段只出现一次的原文")
    k = body.index(a.before)
    if k == 0:
        die("切点就在这一段的开头")
    blocks = read_jsonl(d / "blocks.jsonl")
    mid = c["start"] + k

    def piece(s, e, prefix, suffix=""):
        hit = [b for b in blocks if b["start"] < e and b["end"] > s]
        return make_chunk(content, s, e, prefix, c["heading_path"], hit, suffix)
    left_end = c["start"] + len(body[:k].rstrip())
    # 从代码块中间切开时，两边都补全围栏
    inside = (c["prefix"] + body[:k]).count("```") % 2 == 1
    chunks[a.id - 1:a.id] = [piece(c["start"], left_end, c["prefix"], "\n```" if inside else ""),
                             piece(mid, c["end"], "```\n" if inside else "", c.get("suffix", ""))]
    finish_manual(d, info, content, chunks, f"切成 {a.id} 和 {a.id + 1} 两段")


def finish_manual(d, info, content, chunks, msg):
    write_jsonl(d / "chunks.jsonl", number(chunks))
    info["split"]["manual"] = info["split"].get("manual", 0) + 1
    print(msg + "，后面的编号已顺延\n")
    run_check(d, info, content, chunks)


# ---------------------------------------------------------------- 检查

def cn2int(s):
    if s.isdigit():
        return int(s)
    dg = {c: i for i, c in enumerate("零一二三四五六七八九")}
    dg["〇"] = 0
    total = cur = 0
    for ch in s:
        if ch in "十百":
            total += (cur or 1) * (10 if ch == "十" else 100)
            cur = 0
        elif ch in dg:
            cur = dg[ch]
        else:
            return None
    return total + cur


def article_gaps(content):
    """第 N 条编号是否连续；只看行首，正文里引用的"按第五条"不算"""
    nums = [cn2int(x) for x in re.findall(rf"^(?:#+ )?第([{NUM}]+)条", content, re.M)]
    nums = [x for x in nums if x]
    out = []
    for a, b in zip(nums, nums[1:]):
        if b != a + 1 and b != 1:  # 从 1 重新开始是另一份附件
            out.append(f"第{a}条后面是第{b}条")
    return out


def coverage(content, chunks, excluded):
    """分段 + 排除的部分，按位置首尾相接后要等于全文（只允许段间空白），并且每段文字和原文一致"""
    spans = sorted([(c["start"], c["end"], c["id"]) for c in chunks] + [(x["start"], x["end"], 0) for x in excluded])
    errs, pos = [], 0
    for s, e, i in spans:
        if s < pos:
            errs.append(f"段 {i} 和前面重叠")
        if content[pos:s].strip():
            errs.append(f"段 {i} 前面漏了 {len(content[pos:s].strip())} 字")
        pos = max(pos, e)
    if content[pos:].strip():
        errs.append(f"结尾漏了 {len(content[pos:].strip())} 字")
    for c in chunks:
        if c["text"] != c["prefix"] + content[c["start"]:c["end"]] + c.get("suffix", ""):
            errs.append(f"段 {c['id']} 的文字和原文不一致")
    return errs


# 单词开头的 O 认成 0：0R、0PTIMIZE；数字里的 0 认成 o：5o；引号里单独一个 O 多半是 0
CONFUSED = re.compile(r"(?<![\w.])0(?:R|RDER|N|PTIMIZE|FFSET|UTER|UT|VER|PTION|LD)(?![a-z0-9])|(?<![\w.])\d+[oO]\d*(?!\w)|'[oO]'"
                      r"|DEFAULT(?=\s*,?\s*(?:\n|$))|DEFAULT ?'(?=\s*(?:\n|$))|·(?=\w)")


def split_names(content):
    """全文里出现过的 a_b 这类名字，去掉下划线后的写法 → 原名；
    还有 mysq1 → mysql 这类 1/l、0/O、I/l 认混的词：换回来的写法在全文里更常见才算"""
    names = set(re.findall(r"(?<![\w])[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+(?!\w)", content))
    out = {n.replace("_", " "): n for n in names if len(n) >= 6}
    words = collections.Counter(re.findall(r"[A-Za-z0-9]+", content))
    for w, n in words.items():
        if len(w) < 3 or w.isdigit():
            continue
        for a, z in ("1l", "0O", "0o", "Il"):
            t = w.replace(a, z)
            if t != w and t.isalpha() and words[t] >= 2 and words[t] > n:
                out[w] = t
    return out


def code_issues(text, names, ocr):
    """可能认错的代码。只标出来不自动改：改错了比不改更难发现"""
    out = []
    fences = re.findall(r"```[^\n]*\n(.*?)(?:\n```|$)", text, re.S)
    if CODE_TEX.search(text):
        out.append("代码被认成公式")
    if ocr:
        hits = [m.group(0).strip() or "·" for m in CONFUSED.finditer("\n".join(fences))]
        hits += [m.group(0) for m in re.finditer(r"(?<![\w.])0(?:R|PTIMIZE|RDER|FFSET)(?![a-z0-9])", re.sub(r"```.*?```", "", text, flags=re.S))]
        code = " ".join(fences)
        hits += [k for k in names if re.search(rf"(?<![A-Za-z0-9]){re.escape(k)}(?![A-Za-z0-9])", code)]
        if hits:
            out.append("可能认错：" + "、".join(list(dict.fromkeys(hits))[:4]))
    if any(open_code(x) for x in fences):
        out.append("代码不完整")
    return out


DEPEND = re.compile(r"(?:但是|但|然而|因此|所以|而且|并且|其中|此外|上述|前述|该[^\s]{0,4}(?:应|的)|其(?:他|余|中)?[^\s]{0,3}(?:应|的))")


def suspicious(c, limit, names=(), ocr=False):
    why = code_issues(c["text"], names, ocr)
    if re.search(r"[:：]\n\n!\[\]\([^)]*\)(?!\n\n(?:图|Fig))", c["text"]):
        why.append("引出的内容只有图片")
    return why + shape_issues(c, limit)


def shape_issues(c, limit):
    body = re.sub(r"^#+ .*$", "", c["text"][len(c["prefix"]):], flags=re.M).strip()
    why = []
    if not body:
        return ["只有标题"]
    if c["type"] in ("table", "image", "code", "footnote", "reference", "list"):
        return why
    last = body.rsplit("\n", 1)[-1].strip()
    if last.endswith(("：", ":", "，", ",", "、")):
        why.append("结尾没说完")
    elif len(last) > 25 and not re.search(r"[。！？；.!?;…:|)）\]】”\"'》>$`][*\s]*$", last):
        why.append("结尾没有句号")
    if body == c["text"][len(c["prefix"]):].strip():  # 不是从标题开始的段
        # 中文文档里以 customer_id 这类名字开头是正常的
        if (re.match(r"[a-z]", body) and not re.search(rf"[{CJK}]", body[:40])) or re.match(r"[，。、；：,.;:）)]", body):
            why.append("从句子中间开始")
        elif DEPEND.match(body):
            why.append("开头依赖上文")
    if len(c["text"]) > limit * 1.6 and "```" not in c["text"]:  # 代码不切开，允许长一些
        why.append("过长")
    return why


LOOP = re.compile(r"((?:\\\w+ ?)?\{ ?[^{}]{0,12}\}? ?)\1{9,}")  # 识别陷入重复：\small { \small { \small { …

SHAPE = {"只有标题", "结尾没说完", "结尾没有句号", "从句子中间开始", "开头依赖上文", "过长"}


def run_check(d, info, content, chunks):
    excluded = json.loads((d / "excluded.json").read_text()) if (d / "excluded.json").is_file() else []
    limit = info["split"]["max_chars"]
    hard = coverage(content, chunks, excluded)
    bad = len(re.findall("[\ufffd\ue000-\uf8ff\x00-\x08\x0b\x0c\x0e-\x1f]", content))
    review = extract_warnings(info)
    if bad > max(3, len(content) * 0.002):
        review.append(f"有 {bad} 个乱码字符")
    gaps = article_gaps(content)
    if gaps:
        review.append("条款编号不连续：" + "；".join(gaps[:5]) + (f" 等 {len(gaps)} 处" if len(gaps) > 5 else ""))
    # 有文字层的 PDF 里也会有图片形式的代码，同样是 OCR 出来的
    ocr = info["extract"]["engine"].startswith("mineru") and (info["file"]["type"] == "pdf" or info["extract"].get("mode") == "ocr")
    names = split_names(content)
    sus = {c["id"]: suspicious(c, limit, names, ocr) for c in chunks}
    if "." + info["file"]["type"] in SLIDE_EXT:  # PPT 的要点本来就没有句号
        sus = {k: [x for x in v if x != "结尾没有句号"] for k, v in sus.items()}
    sus = {k: v for k, v in sus.items() if v}
    flags = {b["start"]: b["flag"] for b in read_jsonl(d / "blocks.jsonl") if b.get("flag")}
    for c in chunks:
        if any(c["start"] <= x < c["end"] and v == "公式还原" for x, v in flags.items()):
            sus.setdefault(c["id"], []).insert(0, "代码由公式还原")
        if LOOP.search(c["text"]):
            sus.setdefault(c["id"], []).insert(0, "代码或公式识别成了乱码")
    shape = [k for k, v in sus.items() if any(x in SHAPE for x in v)]
    if len(shape) > max(2, 0.2 * len(chunks)):
        review.append(f"断句可疑的段占 {len(shape) / len(chunks):.0%}，分段规则可能不合适，调整参数重新 split")
    sus = dict(sorted(sus.items()))
    code = [k for k, v in sus.items() if any(x.startswith(("代码", "可能认错")) for x in v)]
    if code:
        review.append(f"代码可能有错，对照原文件核对这些段：{compact(code)}")
    pics = [k for k, v in sus.items() if "引出的内容只有图片" in v]
    if pics:
        review.append(f"引出的内容只有图片，没有转成文字，搜不到，涉及这些段：{compact(pics)}")
    info["result"] = {"chunks": len(chunks), "coverage_ok": not hard, "suspicious_chunks": list(sus),
                      "review": review}
    info["status"] = "failed" if hard else "needs_review" if review else "ok"
    save_info(d, info)
    print("内容完整性：" + ("通过，分段加上明确排除的部分和全文逐字一致" if not hard else "不通过：" + "；".join(hard[:5])))
    for r in review:
        print("需核对：" + r)
    if sus:
        print(f"可疑段 {len(sus)} 个（用 doc-ingest show {d} 编号 查看）：")
        for k, v in list(sus.items())[:15]:
            c = chunks[k - 1]
            print(f"  {k}  第{c['pages'][0]}页  {'、'.join(v)}  …{clip(c['text'], 10 ** 9)[-24:]}")
        if len(sus) > 15:
            print(f"  另有 {len(sus) - 15} 个，编号见 info.json")
    print(f"状态：{info['status']}")


def cmd_check(a):
    d = Path(a.dir)
    info, chunks = load_info(d), need_chunks(d)
    print(sizes(chunks))
    run_check(d, info, load_content(d), chunks)
    if info["status"] == "failed":
        sys.exit(1)


# ---------------------------------------------------------------- 查看

def cmd_outline(a):
    d = Path(a.dir)
    info, content = load_info(d), load_content(d)
    blocks = read_jsonl(d / "blocks.jsonl")
    heads = [i for i, b in enumerate(blocks) if b["type"] == "heading"]
    paged = bool(info["file"]["pages"])
    print(f"{info['file']['name']}：{len(content)} 字，标题 {len(heads)} 个。默认每段上限 {auto_limit(content)} 字")
    shown, levels = heads, heading_levels(content, blocks)
    if len(heads) > a.limit:  # 标题太多时先舍掉最深的级别
        lv = {i: levels[blocks[i]["id"]] for i in heads}
        for deepest in range(max(lv.values()), 0, -1):
            keep = [i for i in heads if lv[i] < deepest]
            if len(keep) <= a.limit:
                shown = keep or heads
                break
        shown = shown[: a.limit]
        print(f"（只列出 {len(shown)} 个上级标题）")
    for i in shown:
        b = blocks[i]
        t = re.sub(r"^#+ ", "", content[b["start"]:b["end"]])
        nxt = next((blocks[j]["start"] for j in heads if j > i), len(content))
        print("  " * levels[b["id"]] + clip(t, 50) + f"  [{'p%d, ' % b['page'][0] if paged else ''}{nxt - b['end']} 字]" + (f"  {b['skip']}" if b.get("skip") else ""))
    body = [b for b in blocks if b["type"] == "text" and b["end"] - b["start"] > 20]
    if body:
        print("\n正文抽样：")
        for k in sorted({len(body) // 6, len(body) // 2, len(body) * 5 // 6}):
            print("- " + clip(content[body[k]["start"]:body[k]["end"]], 100))
    if len(heads) < 2 and len(content) > 3000:
        print("\n几乎没有识别出标题：看看抽样里有没有「第X条」「一、」这类规律，用 --heading-pattern 指定")
    print(f"\n下一步：doc-ingest split {d}")


def cmd_show(a):
    d = Path(a.dir)
    load_info(d)
    chunks = need_chunks(d)
    ids = []
    for x in a.ids:
        m = re.fullmatch(r"(\d+)(?:-(\d+))?", x)
        if not m:
            die("编号写成 5 或 5-7")
        ids += range(int(m[1]), int(m[2] or m[1]) + 1)
    ids = [i for i in dict.fromkeys(ids) if 1 <= i <= len(chunks)]
    if not ids:
        die(f"编号在 1～{len(chunks)} 之间")
    if len(ids) > 6:
        print(f"一次最多看 6 段，只显示前 6 段")
    for i in ids[:6]:
        c = chunks[i - 1]
        t = c["text"]
        if len(t) > a.chars:
            half = a.chars // 2
            t = t[:half] + f"\n……（中间省略 {len(t) - 2 * half} 字）……\n" + t[-half:]
        print(f"=== 段 {i}  {' > '.join(c['heading_path']) or '（无标题）'}  第{c['pages'][0]}-{c['pages'][1]}页  {len(c['text'])} 字")
        print(t + "\n")


def main():
    ap = argparse.ArgumentParser(prog="doc-ingest", description="把文档提取成 Markdown 并切成知识库分段（正文不打印，省 token）")
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="命令")
    p = sub.add_parser("extract", help="提取文字、表格、图片")
    p.add_argument("file")
    p.add_argument("-o", "--out", help="结果目录，默认 <文件名>.ingest")
    p.add_argument("--pages", default="", help="只处理 PDF 的某些页，如 1-20 或 1-5,8")
    p.add_argument("--ocr", choices=["auto", "ocr", "txt"], default="auto", help="ocr：强制 OCR（文字层是乱码时）")
    p.add_argument("--wait", type=int, default=240, help="最多等多少秒，没完成时退出码 3，再运行一次接着等")
    p.add_argument("--batch", type=int, default=24, help="PDF 超过多少页就分批处理，默认 24，0 表示不分批")
    p.add_argument("--force", action="store_true", help="文件没变也重新提取")
    p.set_defaults(f=cmd_extract)
    p = sub.add_parser("outline", help="看目录和抽样")
    p.add_argument("dir")
    p.add_argument("--limit", type=int, default=60)
    p.set_defaults(f=cmd_outline)
    p = sub.add_parser("split", help="分段并检查")
    p.add_argument("dir")
    p.add_argument("--max-chars", type=int, help="每段上限，默认中文 800、英文 2000")
    p.add_argument("--min-chars", type=int, help="短于它的段并到相邻段，默认上限的 1/8")
    p.add_argument("--max-table", type=int, help="表格超过它才按行拆，默认上限的 3 倍")
    p.add_argument("--heading-pattern", action="append", default=[], metavar="正则", help="把匹配的短段落当标题，可写多次，如 '^第.{1,4}条'")
    p.add_argument("--exclude", metavar="标题,标题", help="不入库的章节，默认 参考文献,References,Bibliography,书末索引；写成空串表示都要")
    p.add_argument("--include-hidden", action="store_true", help="PPT 的隐藏页也入库，默认不入库")
    p.set_defaults(f=cmd_split)
    p = sub.add_parser("check", help="重新检查完整性")
    p.add_argument("dir")
    p.set_defaults(f=cmd_check)
    p = sub.add_parser("show", help="看指定的几段")
    p.add_argument("dir")
    p.add_argument("ids", nargs="+", metavar="编号")
    p.add_argument("--chars", type=int, default=400, help="每段最多显示多少字")
    p.set_defaults(f=cmd_show)
    p = sub.add_parser("merge", help="合并相邻的段")
    p.add_argument("dir")
    p.add_argument("range", metavar="3-4")
    p.set_defaults(f=cmd_merge)
    p = sub.add_parser("cut", help="把一段切成两段")
    p.add_argument("dir")
    p.add_argument("id", type=int)
    p.add_argument("--before", required=True, metavar="原文", help="从这段原文前面切开")
    p.set_defaults(f=cmd_cut)
    a = ap.parse_args()
    a.f(a)


if __name__ == "__main__":
    try:
        main()
        sys.stdout.flush()
    except BrokenPipeError:  # 输出接了 head，对方先关了；结果文件在打印前已经写好
        os.dup2(os.open(os.devnull, os.O_WRONLY), 1)
