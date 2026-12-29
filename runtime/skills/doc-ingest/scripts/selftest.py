"""doc-ingest 的自测，在当前目录里写临时文件。由 test.sh 调用"""
import http.server
import io
import json
import os
import re
import subprocess
import sys
import threading
import zipfile
from pathlib import Path

import pypdf

sys.path.insert(0, str(Path(__file__).parent))
sys.dont_write_bytecode = True
import doc_ingest as D  # noqa: E402

TOOL = Path(__file__).with_name("doc_ingest.py")


def txt(s):
    return [{"type": "text", "content": s}]


def block(t, s, **k):
    return {"type": t, "content": txt(s), **k}


TABLE = ("<table><tr><td rowspan=2>区域</td><td rowspan=2>城市</td><td colspan=2>销售额</td></tr><tr><td>一季度</td><td>二季度</td></tr>"
         "<tr><td rowspan=2>华东区</td><td>上海</td><td>1,286.50</td><td><eq>1 9 . 7 5 \\pm 1 0 . 8</eq></td></tr>"
         "<tr><td>杭州</td><td>873.20</td><td>a|b</td></tr></table>")
MIDDLE = {
    "metadata": {"producer": {"version": "test"}}, "extensions": {"mineru": {"parse_mode": "ocr"}},
    "pages": [
        {"page_idx": 0, "blocks": [
            block("header", "内部资料"), block("doc_title", "差旅费用管理办法", level=1),
            block("paragraph_title", "第一章 总则", level=2),
            block("text", "第一条 为规范差旅费用管理，制定本办法。"),
            block("text", "第二条 本办法适用于全体员工，外聘顾问的差旅费用按合"),
            block("page_footnote", "脚注：本办法经总经理办公会审议。"), block("page_number", "1")]},
        {"page_idx": 1, "blocks": [
            block("text", "同约定执行。", continues_prev=True),
            block("paragraph_title", "第二章 标准", level=2),
            {"type": "text", "content": txt("第四条 不良反应率为") + [{"type": "equation_inline", "content": "1 1 . 2 \\% . ^ { [ 2 7 ] }"}]
             + txt("，公式") + [{"type": "equation_inline", "content": "\\frac{a}{b}"}] + txt("保留。")},
            block("paragraph_title", "表1", level=2),
            {"type": "table", "content": [{"type": "table_body", "content": TABLE}]},
            {"type": "image", "content": [{"type": "image_body", "image_path": "images/x.webp", "content": ""},
                                          {"type": "image_caption", "content": txt("图1 流程图")}]},
            block("paragraph_title", "参考文献", level=2), block("ref_text", "[1] 某文献。")]},
    ]}


def long_page(k, total):
    """分批测试用：每批的第 k 页。每批第一页都把章标题认成文档标题，最后一页的段落没写完"""
    head = [block("doc_title", f"标题{k}", level=1)] if k == 0 else []
    tail = "这一页最后一段没有写完，要接到下一页，凑够二十个字的长度" if k == total - 1 else "这一段写完了。"
    return {"page_idx": k, "blocks": [block("text", "接着上一页的内容。")] + head + [
        {"type": "image", "content": [{"type": "image_body", "image_path": f"images/page_{k}_image_1.webp", "content": ""}]},
        block("text", tail)]}


class Batch(http.server.BaseHTTPRequestHandler):
    """分批测试的假服务：按收到的 PDF 页数返回结果"""
    tasks, lose, hold = {}, set(), set()

    log_message = lambda self, *a: None

    def reply(self, body, code=200):
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert req["page_range"] == "", "已经切成小份，不应该再传页码"
        t = f"t{len(self.tasks) + 1}"
        self.tasks[t] = 0
        self.reply({"task_id": t, "status": "waiting-file", "files": [{"upload": {"url": f"http://x/v1/up/{t}", "headers": {}}}]})

    def do_PUT(self):
        t = self.path.rsplit("/", 1)[1]
        self.tasks[t] = len(pypdf.PdfReader(io.BytesIO(self.rfile.read(int(self.headers["Content-Length"])))).pages)
        self.reply({})

    def do_GET(self):
        t = self.path.split("/")[3]
        if t in self.lose:  # 服务重启后任务丢失
            return self.reply({"error": {"message": "not found"}}, 404)
        if self.path.endswith("/content"):
            n, buf = self.tasks[t], io.BytesIO()
            with zipfile.ZipFile(buf, "w") as z:
                z.writestr("middle_json.json", json.dumps({"metadata": {"producer": {}}, "extensions": {"mineru": {"parse_mode": "ocr"}},
                                                           "pages": [long_page(k, n) for k in range(n)]}))
                for k in range(n):
                    z.writestr(f"images/page_{k}_image_1.webp", b"img")
            return self.reply(buf.getvalue())
        st = "running" if t in self.hold else "completed"
        self.reply({"task_id": t, "status": st, "files": [{"status": st, "result_url": f"http://x/v1/files/{t}/content"}]})


def test_batches():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Batch)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    env = {"DOC_PARSE_URL": f"http://127.0.0.1:{srv.server_port}"}
    w = pypdf.PdfWriter()
    for _ in range(40):
        w.add_blank_page(200, 200)
    w.write("long.pdf")
    # 第 5-34 页共 30 页，每批 10 页。第二批停在处理中：退出码 3，第一批不重做
    args = ("extract", "long.pdf", "--pages", "5-34", "--batch", "12")
    Batch.hold = {"t2"}
    assert "已完成 1/3 批" in run(*args, "--wait", 2, code=3, **env)
    # 服务重启，第二批的任务丢了：只重新提交这一批
    Batch.hold, Batch.lose = set(), {"t2"}
    run(*args, **env)
    assert [Batch.tasks[t] for t in ("t1", "t2", "t3", "t4")] == [10, 10, 10, 10] and len(Batch.tasks) == 4, Batch.tasks
    d = Path("long.pdf.ingest")
    c = (d / "content.md").read_text(encoding="utf-8")
    assert re.findall(r"!\[\]\(images/p(\d+)_", c) == [str(i) for i in range(5, 35)], "图片名要用原文件的页码"
    assert len(list((d / "images").iterdir())) == 30 and not (d / "parts").exists() and not (d / "task.json").exists()
    assert c.count("长度接着上一页的内容。") == 2, "批次交界处的段落没有接上"
    assert len(re.findall(r"^## 标题0$", c, re.M)) == 3, "第 3 页以后的标题不能当成文档标题"
    run("split", d)
    assert info(d)["result"]["coverage_ok"] and chunks(d)[-1]["pages"][1] == 34
    # 分批规则：不超过上限不分；最后一批太小就并掉
    sizes = lambda n, size: [len(x) for x in D.plan_batches(Path("long.pdf"), f"1-{n}", size) if x]
    assert sizes(24, 24) == [] and sizes(26, 24) == [26] and sizes(40, 12) == [10] * 4 and sizes(40, 0) == []
    assert D.parse_pages("1-3,7", 9) == [1, 2, 3, 7] and D.parse_pages("8-12", 9) is None


def code(s):
    return {"type": "code", "content": [{"type": "code_body", "content": s}]}


def test_code():
    # 被认成公式的代码：没有文字层就尽量还原并标记；认不出来的保留原样，也要报出来
    tex = r"\mathsf { S E L E C T } ^ { * } \mathsf { F R O M } \mathsf { p a y } \mathsf { W H E R E } \mathsf { s t a f f } _ { \_ } \mathsf { i d } = 2"
    assert D.tex_to_code(tex) == "SELECT * FROM pay WHERE staff_id = 2", D.tex_to_code(tex)
    assert D.tex_to_code(r"\frac { a } { b } + \texttt { x } \texttt { y } \texttt { z }") is None

    # 有文字层就取原文，并补上识别框之间漏掉的行
    class Layer:
        def get(self, page, box):
            return "mysql> SELECT a_b\n    -> FROM t;" if box[1] < 0.2 and box[3] > 0.45 else ""
    page = {"page_idx": 0, "blocks": [
        block("text", "查询如下：", bbox=[0.1, 0.05, 0.9, 0.1]),
        {"type": "equation", "content": r"\tt m y s q l > S E L E C T", "bbox": [0.1, 0.15, 0.9, 0.2]},
        block("text", "后面的正文。", bbox=[0.1, 0.5, 0.9, 0.6])]}
    b = D.from_middle({"pages": [page]}, None, Layer(), True)[0]
    assert b[1]["type"] == "code" and "SELECT a_b\n    -> FROM t;" in b[1]["text"], b

    # 跨页的语句、命令和它的输出接在一起；引导句不当标题；页边码和表格边框去掉
    long_sql = "CREATE TABLE t (\n" + "".join(f"  col_{i} varchar(64) NOT NULL,\n" for i in range(60))
    margin = {"bbox": [0.9, 0.3, 0.95, 0.32]}
    mid = {"pages": [
        {"page_idx": 9, "blocks": [block("paragraph_title", "1.1 建表", level=2), block("paragraph_title", "以下面的语句为例：", level=2),
                                   code(long_sql), block("text", "162", **margin)]},
        {"page_idx": 10, "blocks": [code("  KEY (col 1)\n) ENGINE=InnoDB"), block("text", "164", **margin), block("text", "163 说明文字，0R 是认错的。"),
                                    code("mysq1> SELECT 5o;\n+----+\n十----十"), code("| 50 |")]}]}
    blocks, removed, _ = D.from_middle(mid, None, None, True)
    kinds = [x["type"] for x in blocks]
    assert kinds == ["heading", "text", "code", "text", "code"], kinds
    assert blocks[2]["text"].count("```") == 2 and blocks[2]["page"] == [10, 11]
    assert blocks[3]["text"].startswith("说明文字") and [r["text"] for r in removed] == ["162", "164", "163"]
    assert blocks[4]["text"] == "```\nmysql> SELECT 5o;\n| 50 |\n```", blocks[4]["text"]

    # 分段：代码不从中间切开；实在太长才切，两边都补全围栏，并且仍然逐字对得上
    d = Path("code.ingest")
    d.mkdir()
    D.write_content(d, blocks)
    content, rows = D.load_content(d), D.read_jsonl(d / "blocks.jsonl")
    p = {"max_chars": 800, "min_chars": 100, "max_table": 2400, "heading_patterns": [], "exclude": []}
    for table, parts in ((2400, 1), (900, 3)):
        cs, ex = D.build_chunks(content, rows, {**p, "max_table": table})
        D.number(cs)
        assert not D.coverage(content, cs, ex) and all(c["text"].count("```") % 2 == 0 for c in cs), table
        assert sum("varchar" in c["text"] for c in cs) == parts, (table, [len(c["text"]) for c in cs])
        assert all(c["heading_path"] == ["1.1 建表"] for c in cs)
    names = D.split_names(content)
    why = "；".join(x for c in cs for x in D.code_issues(c["text"], names, True))
    assert "5o" in why and "0R" in why and "col 1" not in why, why
    assert D.code_issues("```\nSELECT city demo\n```", {"city demo": "city_demo"}, True) == ["可能认错：city demo"]
    assert D.code_issues("```\nf(a,\n```", {}, False) == ["代码不完整"]
    names = D.split_names("mysql mysql mysql tbl tbl tbl1 col1 t1 mysq1 tb1")
    assert names == {"mysq1": "mysql", "tb1": "tbl"}, names
    assert D.code_issues("```\nls vg-backup_mysq1\n```", names, True) == ["可能认错：mysq1"]

    # 标题：没有编号的小标题挂在编号标题下面；页边码去掉；整句话和命令行不当标题
    def h(s):
        return block("paragraph_title", s, level=2)
    m1, m2 = ({"bbox": [0.9, y, 0.95, y + 0.02]} for y in (0.2, 0.4))
    blocks, _, _ = D.from_middle({"pages": [{"page_idx": 9, "blocks": [
        h("5.5 维护"), block("text", "160", **m1), block("text", "161", **m2), h("161 5.5.3 减少碎片"), block("text", "正文。"), h("行碎片"),
        block("text", "正文。"), h("mysql> ALTER TABLE t;"), h("这是一整句话，不是标题。"), h("5.6 总结"), block("text", "正文。"),
        h("查询优化"), h("6.1 为什么慢"), block("text", "正文。"), h("参考文献"), block("text", "甲。")]}]}, None, None, True)
    d = Path("head.ingest")
    d.mkdir()
    D.write_content(d, blocks)
    content, rows = D.load_content(d), D.read_jsonl(d / "blocks.jsonl")
    lv = D.heading_levels(content, rows)
    got = [(content[b["start"]:b["end"]].lstrip("# "), lv[b["id"]]) for b in rows if b["type"] == "heading"]
    assert got == [("5.5 维护", 3), ("5.5.3 减少碎片", 4), ("行碎片", 5), ("5.6 总结", 3), ("查询优化", 2), ("6.1 为什么慢", 3), ("参考文献", 2)], got

    # 页边码和 PDF 页码的差会慢慢变，印在页脚的页码不能当参照；正文开头的普通数字不能去掉
    def t(s, page):
        return {"type": "text", "level": None, "text": s, "images": [], "page": [page, page]}
    marks = [(p, p - 37) for p in range(50, 400)] + [(p, p - 32 + p // 100) for p in range(50, 400, 4)]
    nums = [{"page": p, "type": "page_number", "text": str(p - 37)} for p in range(50, 400)]
    rows = D.strip_marks([t("20 概述", 52), t("330 插件", 359), t("322 个连接", 359), t("5 个步骤", 359)], marks, nums)
    assert [b["text"] for b in rows] == ["概述", "插件", "322 个连接", "5 个步骤"], rows

    # 附录、章的编号单独印在页眉里；书末索引单独标出来，后面的内容不受影响
    def hd(s, page):
        return {"type": "heading", "level": 1, "text": s, "images": [], "page": [page, page]}
    noise = [{"page": 5, "type": "header", "text": "第5章"}, {"page": 9, "type": "header", "text": "附录A"}] + [{"page": p, "type": "footer", "text": "索引"} for p in (12, 13, 14)]
    body = [hd("高性能的索引", 5), hd("小故事", 5), hd("5.1 基础", 5), t("正文。", 5), hd("分支", 9), t("正文。", 9), hd("总结", 10), t("正文。", 10)]
    tail = [x for i, k in enumerate("ABCDE") for x in (hd(k, 12 + i // 2), t("ab tool, 51", 12 + i // 2))] + [hd("关于作者", 15), t("作者。", 15)]
    d = Path("chap.ingest")
    d.mkdir()
    D.write_content(d, D.mark_chapters(body + tail, noise))
    content, rows = D.load_content(d), D.read_jsonl(d / "blocks.jsonl")
    lv = D.heading_levels(content, rows)
    got = {content[b["start"]:b["end"]].lstrip("# "): lv[b["id"]] for b in rows if b["type"] == "heading"}
    assert got == {"第5章 高性能的索引": 2, "小故事": 3, "5.1 基础": 3, "附录A 分支": 2, "总结": 3, "书末索引": 2, **dict.fromkeys("ABCDE", 3), "关于作者": 2}, got
    p = {"max_chars": 800, "min_chars": 0, "max_table": 2400, "heading_patterns": [], "exclude": D.DEFAULT_EXCLUDE}
    text = "".join(c["text"] for c in D.build_chunks(content, rows, p)[0])
    assert "ab tool" not in text and "作者。" in text, text
    assert D.mark_chapters([hd("索引", 12), t("正文。", 13)], noise[2:])[0]["text"] == "索引", "讲索引的章节不能当成书末索引"
    assert D.LOOP.search(r"\small { " * 12) and not D.LOOP.search(r"\frac { a } { b } \mathsf { x } \mathsf { y }")

    # 表格：1 000 000 被拆成两列、第一行数据接在表头后面
    assert D.clean_grid(["行数", "", "秒"], [["1 000", "000", "137"], ["3 000", "000", "180"]]) == (["行数", "秒"], [["1 000 000", "137"], ["3 000 000", "180"]])
    assert D.clean_grid(["名", "数", "", ""], [["名", "数", "a", "1"], ["b", "2", "", ""]]) == (["名", "数"], [["a", "1"], ["b", "2"]])
    keep = (["姓名", "", "电话"], [["张三", "123", "456"]])
    assert D.clean_grid(*keep) == keep, "普通表格不能动"


def test_slides():
    from pptx import Presentation
    from pptx.util import Pt
    deck = Presentation()
    W, H = deck.slide_width, deck.slide_height

    def add(items, hidden=False):
        s = deck.slides.add_slide(deck.slide_layouts[6])
        for x, y, size, text in items:
            box = s.shapes.add_textbox(int(W * x), int(H * y), W // 4, H // 12)
            box.text_frame.text = text
            box.text_frame.paragraphs[0].runs[0].font.size = Pt(size)
        if hidden:
            s._element.set("show", "0")
        return s
    add([(0.1, 0.5, 60, "智能问数系统"), (0.1, 0.7, 40, "2026 年 3 月")])
    add([(0.1, 0.3, 90, "1"), (0.3, 0.4, 100, "目录"), (0.6, 0.2, 50, "产品介绍"), (0.6, 0.1, 50, "www.example.com")])
    add([(0.4, 0.05, 48, "客户背景"), (0.1, 0.06, 40, "某某医药"), (0.1, 0.02, 14, "内部资料"), (0.1, 0.4, 24, "公司介绍")])
    add([(0.1, 0.05, 48, "隐藏的页")], hidden=True)
    s = add([(0.1, 0.4, 24, "正文")])
    g = s.shapes.add_group_shape()
    box = g.shapes.add_textbox(0, 0, W // 4, H // 12)
    box.text_frame.text = "组合里的标题"
    deck.save("deck.pptx")
    info = D.slide_info("deck.pptx")
    assert [info[n]["parts"] for n in range(1, 6)] == [["智能问数系统"], ["目录"], ["某某医药", "客户背景"], ["隐藏的页"], ["组合里的标题"]], info
    assert [n for n in info if info[n]["hidden"]] == [4]
    assert D.slide_info("no.ppt") == {}

    def b(page, text, kind="text", images=()):
        return {"type": kind, "level": 1 if kind == "heading" else None, "text": text, "images": list(images), "page": [page, page]}
    pic = "![](images/p6_1.png)"
    assert D.AUTO_ALT.sub("", pic + "\n\n图形用户界面, 表格\n\nAI 生成的内容可能不正确。") == pic
    same = [b(p, "目录", "text") for p in (2,)] + [b(2, "产品介绍"), b(2, "客户案例和更多内容")]
    again = [b(7, "目录"), b(7, "产品介绍"), b(7, "客户案例和更多内容")]
    long = "这是一句足够长的正文，用来把这一页撑到上限附近。"
    blocks = [b(1, "智能问数系统"), b(1, "2026 年 3 月")] + same + [b(3, "01", "heading"), b(3, "客户背景"), b(3, "某某医药"), b(3, "| | |", "table"), *[b(3, long) for _ in range(12)]]
    blocks += [b(4, "隐藏的页"), b(4, "不该入库"), b(5, "组合里的标题"), *[b(5, long) for _ in range(40)], b(6, pic, "image", ["images/p6_1.png"])] + again
    blocks += [b(3, "讲稿甲", "footnote"), b(5, "讲稿甲", "footnote")]
    removed = []
    info[7] = {"parts": ["目录"], "hidden": False}
    rows = D.by_slide(blocks, info, removed)
    d = Path("deck.ingest")
    d.mkdir()
    D.write_content(d, rows)
    content, rows = D.load_content(d), D.read_jsonl(d / "blocks.jsonl")
    p = {"max_chars": 250, "min_chars": 100, "max_table": 750, "heading_patterns": [], "exclude": []}
    for hidden in (False, True):
        cs, ex = D.build_chunks(content, rows, {**p, "include_hidden": hidden})
        D.number(cs)
        assert not D.coverage(content, cs, ex)
        assert all(c["pages"][0] == c["pages"][1] for c in cs), "一段不能跨页"
        assert ("不该入库" in "".join(c["text"] for c in cs)) == hidden
    cs = D.build_chunks(content, rows, p)[0]
    assert [sum(c["pages"][0] == n for c in cs) for n in (1, 2, 3, 4, 6, 7)] == [1, 1, 1, 0, 1, 0], [c["pages"] for c in cs]
    assert sum(c["pages"][0] == 5 for c in cs) > 2, "很长的一页要拆开"
    three = next(c for c in cs if c["pages"][0] == 3)
    assert three["heading_path"] == ["智能问数系统", "某某医药 客户背景"] and three["text"].count("客户背景") == 1 and "备注：讲稿甲" in three["text"], three
    assert sorted(x["type"] for x in removed) == ["empty", "repeated_note"], removed
    assert D.picture_pages(content, rows) == [6]


class Fake(http.server.BaseHTTPRequestHandler):
    status, uploaded, created = "completed", b"", 0

    def log_message(self, *a):
        pass

    def reply(self, body, code=200):
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def body(self):
        return self.rfile.read(int(self.headers.get("Content-Length", 0)))

    def do_POST(self):
        name = json.loads(self.body())["files"][0]["file_name"]
        assert name == "document.pdf", name  # 不把用户的文件名传给服务
        Fake.created += 1
        self.reply({"task_id": "t1", "status": "waiting-file", "files": [
            {"file_id": "f1", "file_name": name, "status": "waiting-file",
             "upload": {"url": "http://unreachable.invalid/v1/tasks/t1/uploads/f1", "headers": {}, "expires_at": 0}}]})

    def do_PUT(self):
        Fake.uploaded = self.body()
        self.reply({"task_id": "t1", "file_id": "f1", "status": "pending"})

    def do_GET(self):
        if self.path.endswith("/content"):
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as z:
                z.writestr("middle_json.json", json.dumps(MIDDLE))
                z.writestr("images/x.webp", b"img")
                z.writestr("../evil/images/y.webp", b"img")
            return self.reply(buf.getvalue())
        self.reply({"task_id": "t1", "status": Fake.status, "files": [
            {"file_id": "f1", "file_name": "document.pdf", "status": Fake.status, "parse": {"tier": "basic", "parser_version": "test"},
             "result_url": "http://unreachable.invalid/v1/files/f1/content"}]})


def run(*a, code=0, **env):
    r = subprocess.run([sys.executable, str(TOOL), *map(str, a)], capture_output=True, text=True,
                       env={**os.environ, "HTTP_PROXY": "http://127.0.0.1:1", **env})
    out = r.stdout + r.stderr
    assert r.returncode == code, f"{a} 退出码 {r.returncode}，应为 {code}\n{out}"
    return out


def chunks(d):
    return [json.loads(x) for x in Path(d, "chunks.jsonl").read_text(encoding="utf-8").splitlines()]


def info(d):
    return json.loads(Path(d, "info.json").read_text(encoding="utf-8"))


def main():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    env = {"DOC_PARSE_URL": "", "SANDBOX_TCP_FORWARDS": f"x:1->searxng:8080,127.0.0.1:{srv.server_port}->mineru:8000"}
    Path("a.pdf").write_bytes(b"%PDF-fake")

    # 没跑完：退出码 3；再运行接着等，不重新提交
    Fake.status = "running"
    assert "接着做" in run("extract", "a.pdf", "--wait", 0, code=3, **env)
    Fake.status = "completed"
    out = run("extract", "a.pdf", **env)
    assert Fake.created == 1 and Fake.uploaded == b"%PDF-fake"
    assert "制定本办法" not in out, "提取时把正文打印出来了"
    d = "a.pdf.ingest"
    c = Path(d, "content.md").read_text(encoding="utf-8")
    assert "按合同约定执行。" in c, "跨页的段落没有接上"
    assert "11.2%.[27]" in c and "19.75±10.8" in c, "被拆开的数字没有还原"
    assert "$\\frac{a}{b}$" in c, "真公式不应该改动"
    assert "| 区域 | 城市 | 销售额 / 一季度 | 销售额 / 二季度 |" in c, "多层表头不对"
    assert "| 华东区 | 杭州 | 873.20 | a\\|b |" in c, "合并单元格没有展开"
    assert "内部资料" not in c and "内部资料" in Path(d, "removed.jsonl").read_text(encoding="utf-8")
    assert sorted(p.name for p in Path(d, "images").iterdir()) == ["x.webp", "y.webp"] and not Path("evil").exists()
    assert "沿用上次" in run("extract", "a.pdf", **env)

    out = run("split", d)
    cs, inf = chunks(d), info(d)
    assert inf["result"]["coverage_ok"] and "第2条后面是第4条" in out and inf["status"] == "needs_review"
    assert all("某文献" not in x["text"] for x in cs), "参考文献应该默认排除"
    assert any(x["heading_path"][-1] == "脚注" for x in cs)
    assert not any("第一条" in x["text"] and "第四条" in x["text"] for x in cs), "跨章合并了"
    assert any("某文献" in x["text"] for x in (run("split", d, "--exclude", ""), chunks(d))[1])

    # 手工调整后仍然完整；改坏了要能查出来
    n = len(chunks(d))
    run("cut", d, 1, "--before", "第二条")
    assert len(chunks(d)) == n + 1 and chunks(d)[1]["text"].startswith("第二条")
    run("merge", d, "1-2")
    assert len(chunks(d)) == n and info(d)["result"]["coverage_ok"]
    run("cut", d, 1, "--before", "没有这句话", code=1)
    good = Path(d, "chunks.jsonl").read_text(encoding="utf-8")
    Path(d, "chunks.jsonl").write_text(good.replace("第一条 为规范", "第一条 规范"), encoding="utf-8")
    assert "不一致" in run("check", d, code=1) and info(d)["status"] == "failed"
    Path(d, "chunks.jsonl").write_text("".join(good.splitlines(True)[1:]), encoding="utf-8")
    assert "漏了" in run("check", d, code=1)

    # 长文、长表格、引导句，纯本地
    para = "这是一句用来凑长度的话，说明切分只会落在句号后面。" * 60
    Path("b.md").write_text("# 手册\n\n## 1. 说明\n\n" + para + "\n\n## 2. 材料\n\n" + "前文。" * 250 + "\n\n应提交以下材料：\n\n- 审批单\n- 发票\n",
                            encoding="utf-8")
    run("extract", "b.md")
    run("split", "b.md.ingest")
    cs = chunks("b.md.ingest")
    assert all(x["text"].rstrip().endswith(("。", "发票")) for x in cs), [x["text"][-20:] for x in cs]
    assert any("应提交以下材料：\n\n- 审批单" in x["text"] for x in cs), "引导句和清单被分开了"
    Path("c.csv").write_bytes(("部门,金额\r\n" + "".join(f"研发{i}部,{i * 100}\r\n" for i in range(400))).encode("gb18030"))
    run("extract", "c.csv")
    run("split", "c.csv.ingest", "--max-table", 1000)
    cs = chunks("c.csv.ingest")
    assert len(cs) > 3 and all("| 部门 | 金额 |\n| --- | --- |" in x["text"] for x in cs), "拆开的表格没有重复表头"
    assert sum(len(re.findall(r"^\| 研发", x["text"], re.M)) for x in cs) == 400

    # 手工从代码块中间切开，两边都补全围栏，再合并回来和原来一样
    Path("e.md").write_text("## 1. 代码\n\n```\nselect 1;\nselect 2;\n```\n", encoding="utf-8")
    run("extract", "e.md")
    run("split", "e.md.ingest")
    whole = chunks("e.md.ingest")[0]["text"]
    run("cut", "e.md.ingest", 1, "--before", "select 2")
    assert [x["text"].count("```") for x in chunks("e.md.ingest")] == [2, 2] and info("e.md.ingest")["result"]["coverage_ok"]
    run("merge", "e.md.ingest", "1-2")
    assert chunks("e.md.ingest")[0]["text"] == whole
    test_batches()
    test_code()
    test_slides()

    # 出错时说清楚原因
    assert "没有配置文档提取服务" in run("extract", "a.pdf", "--force", code=1, DOC_PARSE_URL="", SANDBOX_TCP_FORWARDS="")
    assert "连不上提取服务" in run("extract", "a.pdf", "--force", code=1, DOC_PARSE_URL="http://127.0.0.1:1")
    Path("d.zip").write_bytes(b"x")
    assert "不支持" in run("extract", "d.zip", code=1)


main()
