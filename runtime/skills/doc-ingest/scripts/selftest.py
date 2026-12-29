"""doc-ingest 的自测，在当前目录里现场生成各种文件再提取，会真的运行 OCR。由 test.sh 调用"""
import json
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.dont_write_bytecode = True
import doc_ingest as D  # noqa: E402
import parse_office  # noqa: E402
import parse_pdf  # noqa: E402

TOOL = Path(__file__).with_name("doc_ingest.py")


def txt(s):
    return [{"type": "text", "content": s}]


def block(t, s, **k):
    return {"type": t, "content": txt(s), **k}


def code(s):
    return {"type": "code", "content": s}


def test_code():
    # 跨页的语句、命令和它的输出接在一起；引导句不当标题；页边码和表格边框去掉
    long_sql = "CREATE TABLE t (\n" + "".join(f"  col_{i} varchar(64) NOT NULL,\n" for i in range(60))
    margin = {"bbox": [0.9, 0.3, 0.95, 0.32]}
    pages = [
        {"page_idx": 9, "blocks": [block("paragraph_title", "1.1 建表", level=2), block("paragraph_title", "以下面的语句为例：", level=2),
                                   code(long_sql), block("text", "162", **margin)]},
        {"page_idx": 10, "blocks": [code("  KEY (col 1)\n) ENGINE=InnoDB"), block("text", "164", **margin), block("text", "163 说明文字，0R 是认错的。"),
                                    code("mysq1> SELECT 5o;\n+----+\n十----十"), code("| 50 |")]}]
    blocks, removed, _ = D.from_pages(pages, True)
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
    blocks, _, _ = D.from_pages([{"page_idx": 9, "blocks": [
        h("5.5 维护"), block("text", "160", **m1), block("text", "161", **m2), h("161 5.5.3 减少碎片"), block("text", "正文。"), h("行碎片"),
        block("text", "正文。"), h("mysql> ALTER TABLE t;"), h("这是一整句话，不是标题。"), h("5.6 总结"), block("text", "正文。"),
        h("查询优化"), h("6.1 为什么慢"), block("text", "正文。"), h("参考文献"), block("text", "甲。")]}], True)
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


def font(size):
    from PIL import ImageFont
    path = subprocess.run(["fc-match", "-f", "%{file}", "sans:lang=zh-cn"], capture_output=True, text=True).stdout
    return ImageFont.truetype(path, size)


def draw_page():
    """画一页「扫描件」：双栏正文、有合并单元格的表格、页眉页码。返回图片"""
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (1240, 1754), "white")
    g = ImageDraw.Draw(im)

    def put(x, y, t, size=26, w=0):
        g.text((x, y), t, "black", font(size), stroke_width=w)
    put(500, 60, "内部资料", 20)
    put(380, 130, "差旅费用管理办法", 52, 1)
    left = ["第一条 为规范公司差旅费用管理，合理控", "制成本，结合公司实际情况，制定本办法，", "请各部门遵照执行。",
            "第二条 本办法适用于总部和各分公司的全", "体员工，外聘顾问的差旅费用按照合同的约", "定执行。"]
    right = ["第三条 单程超过1200公里的，可以乘坐飞", "机经济舱，其他情况应当优先选择高铁二等", "座出行。",
             "第四条 住宿费在限额以内据实报销，一线", "城市每晚不超过650元，其他地区每晚不超", "过350元。"]
    for i, (a, b) in enumerate(zip(left, right)):
        put(100, 280 + i * 48, a)
        put(660, 280 + i * 48, b)
    xs, ys = [100, 380, 660, 940, 1140], [700, 770, 840, 910]
    for y in ys:
        g.line((xs[0] if y != 840 else xs[1], y, xs[-1], y), "black", 3)
    for x in xs:
        g.line((x, ys[0], x, ys[-1]), "black", 3)
    for i, row in enumerate([["区域", "城市", "一季度", "二季度"], ["", "上海", "1286.50", "1402.75"], ["", "杭州", "873.20", "815.60"]]):
        for x, t in zip(xs, row):
            put(x + 30, ys[i] + 20, t)
    put(130, 820, "华东区")
    put(600, 1680, "7", 22)
    return im


def test_scan():
    im = draw_page()
    im.save("scan.png")
    im.save("scan.pdf", resolution=150)
    for f in ("scan.png", "scan.pdf"):
        out = run("extract", f)
        assert "制定本办法" not in out, "提取时把正文打印出来了"
        d = f + ".ingest"
        c = Path(d, "content.md").read_text(encoding="utf-8")
        flat = re.sub(r"\s", "", c)
        assert re.search(r"^# 差旅费用管理办法", c, re.M), c
        assert "结合公司实际情况，制定本办法，请各部门遵照执行。" in flat and flat.index("第二条") < flat.index("第三条"), "双栏的顺序不对：" + c
        assert "| 华东区 | 上海 | 1286.50 | 1402.75 |" in c and "| 华东区 | 杭州 | 873.20 | 815.60 |" in c, "表格不对：" + c
        assert info(d)["extract"]["mode"] == "ocr" and not Path(d, "parts").exists() and not Path(d, "task.json").exists()
        run("split", d)
        assert info(d)["result"]["coverage_ok"]
    # 没跑完：退出码 3；再运行接着做，做过的页不重做
    im.save("two.pdf", resolution=150, save_all=True, append_images=[im.rotate(2, fillcolor="white")])
    assert "已处理 0/2 页" in run("extract", "two.pdf", "--wait", -1, code=3)
    parts = Path("two.pdf.ingest", "parts")
    parts.joinpath("1.json").write_text(json.dumps({"kind": "ocr", "aspect": 1.4, "tables": [], "figs": [], "lines": [
        {"b": [0.1, 0.3, 0.9, 0.32], "t": "这一页已经处理过。", "s": 0.015, "c": 0.5}]}), encoding="utf-8")
    run("extract", "two.pdf")
    c = Path("two.pdf.ingest", "content.md").read_text(encoding="utf-8")
    assert "这一页已经处理过。" in c and c.count("差旅费用管理办法") == 1, "已经完成的页又做了一遍"
    assert "| 华东区 | 杭州 | 873.20 | 815.60 |" in c, "歪着扫的页没有转正：" + c
    assert "识别把握低" in run("split", "two.pdf.ingest") and info("two.pdf.ingest")["status"] == "needs_review"


def test_pdf():
    """有文字层的 PDF：直接取原文，去掉页眉页脚，认出标题、代码缩进、跨页段落和表格"""
    from weasyprint import HTML
    page = "<p>这是一段用来占位置的正文，说明这一节要讲的内容，长度要超过一行，这样才能看出换行以后有没有正确接起来。</p>"
    HTML(string="""<style>@page{size:A5;margin:2cm;@top-center{content:"内部培训教材";font-size:8pt}@bottom-center{content:counter(page);font-size:8pt}}
      body{font:10pt sans-serif}pre{font-family:monospace;font-size:8pt}td,th{border:1px solid;padding:3px}</style><h1>数据库手册</h1><h2>1.1 建表</h2>""" + page * 9
      + "<pre>CREATE TABLE t (\n  col_1 int NOT NULL,\n  KEY(col_1)\n);</pre><h2>1.2 对比</h2>" + page * 5
      + "<table><tr><th>名称</th><th>数量</th><th>单价</th></tr><tr><td>甲</td><td>10</td><td>2.50</td></tr><tr><td>乙</td><td>20</td><td>3.75</td></tr></table>" + page * 6).write_pdf("text.pdf")
    run("extract", "text.pdf")
    d = "text.pdf.ingest"
    c, i = Path(d, "content.md").read_text(encoding="utf-8"), info(d)
    assert re.findall(r"^#+ .*", c, re.M) == ["# 数据库手册", "## 1.1 建表", "## 1.2 对比"], re.findall(r"^#+ .*", c, re.M)
    assert "```\nCREATE TABLE t (\n  col_1 int NOT NULL,\n  KEY(col_1)\n);\n```" in c, c
    assert "| 名称 | 数量 | 单价 |\n| --- | --- | --- |\n| 甲 | 10 | 2.50 |" in c, c
    assert c.count("有没有正确接起来。") == 20 and "内部培训教材" not in c, "段落没有接好，或页眉没去掉"
    assert i["extract"]["mode"] == "txt" and i["file"]["pages"] >= 2 and i["extract"]["text_layer"]["number_recall"] == 1, i
    assert "共" in run("extract", "text.pdf", "--pages", "90-95", "--force", code=1)
    run("extract", "text.pdf", "--pages", "2", "-o", "part.ingest")
    assert {b["page"][0] for b in D.read_jsonl(Path("part.ingest/blocks.jsonl"))} == {2}


def test_office():
    from docx import Document
    from docx.oxml import OxmlElement, parse_xml
    from docx.oxml.ns import nsdecls, qn
    import openpyxl
    assert [parse_office.cn_num(n) for n in (1, 10, 11, 20, 21, 101, 110, 115)] == ["一", "十", "十一", "二十", "二十一", "一百零一", "一百一十", "一百一十五"]
    # Word：自动编号、修订、图中文字
    doc = Document()
    num = doc.part.numbering_part._element
    num.insert(0, parse_xml(f'<w:abstractNum {nsdecls("w")} w:abstractNumId="90"><w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="chineseCounting"/>'
                            '<w:lvlText w:val="第%1条"/></w:lvl></w:abstractNum>'))
    num.append(parse_xml(f'<w:num {nsdecls("w")} w:numId="90"><w:abstractNumId w:val="90"/></w:num>'))
    for t in ("为规范管理，制定本办法。", "本办法适用于全体员工。"):
        q = doc.add_paragraph(t)._p.get_or_add_pPr()
        q.append(parse_xml(f'<w:numPr {nsdecls("w")}><w:ilvl w:val="0"/><w:numId w:val="90"/></w:numPr>'))
    q = doc.add_paragraph("保留的字")
    gone = OxmlElement("w:del")
    run_ = OxmlElement("w:r")
    text = OxmlElement("w:delText")
    text.text = "删掉的字"
    run_.append(text)
    gone.append(run_)
    q._p.append(gone)
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (700, 200), "white")
    ImageDraw.Draw(im).text((40, 70), "审批流程示意图", "black", font(48))
    im.save("pic.png")
    doc.add_picture("pic.png")
    doc.save("num.docx")
    run("extract", "num.docx")
    c = Path("num.docx.ingest/content.md").read_text(encoding="utf-8")
    assert "第一条 为规范管理" in c and "第二条 本办法适用" in c, "自动编号丢了：" + c
    assert "保留的字" in c and "删掉的字" not in c and "图中文字：审批流程示意图" in c, c
    # Excel：表名、合并单元格、百分比、日期、没有计算结果的公式
    import datetime
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "销售"
    for row in (["区域", "城市", "占比", "日期"], ["华东", "上海", 0.125, datetime.date(2026, 3, 1)], [None, "杭州", 0.5, datetime.date(2026, 3, 2)], [], ["备注：未经审计"]):
        ws.append(row)
    ws.merge_cells("A2:A3")
    for x in ("C2", "C3"):
        ws[x].number_format = "0.0%"
    ws2 = wb.create_sheet("合计")
    ws2.append(["项目", "金额"])
    ws2.append(["总计", "=1+1"])
    wb.save("s.xlsx")
    assert "工作表 合计" in run("extract", "s.xlsx")
    c = Path("s.xlsx.ingest/content.md").read_text(encoding="utf-8")
    assert "## 销售" in c and "| 华东 | 上海 | 12.5% | 2026-03-01 |\n| 华东 | 杭州 | 50.0% | 2026-03-02 |" in c and "\n\n备注：未经审计" in c, c
    # 网页、EPUB
    page = "<html><body><nav>导航</nav><h1>指南</h1><p>第一段<b>加粗</b>。</p><ul><li>甲<ul><li>乙</li></ul></li></ul><table><tr><th>名</th><th>值</th></tr><tr><td>a</td><td>1</td></tr></table><img src='../../etc/passwd'></body></html>"
    Path("w.html").write_text(page, encoding="utf-8")
    with zipfile.ZipFile("w.epub", "w") as z:
        z.writestr("META-INF/container.xml", '<container><rootfiles><rootfile full-path="O/c.opf"/></rootfiles></container>')
        z.writestr("O/c.opf", '<package><manifest><item id="a" href="a.xhtml"/></manifest><spine><itemref idref="a"/></spine></package>')
        z.writestr("O/a.xhtml", page)
    for f in ("w.html", "w.epub"):
        run("extract", f)
        c = Path(f + ".ingest/content.md").read_text(encoding="utf-8")
        assert c == "# 指南\n\n第一段加粗。\n\n- 甲\n  - 乙\n\n| 名 | 值 |\n| --- | --- |\n| a | 1 |", c
    # 老格式要转换；损坏的文件说清楚
    subprocess.run(["soffice", "--headless", "-env:UserInstallation=file://" + os.getcwd() + "/lo", "--convert-to", "doc", "num.docx"], capture_output=True, timeout=120)
    run("extract", "num.doc")
    assert "第一条 为规范管理" in Path("num.doc.ingest/content.md").read_text(encoding="utf-8")
    Path("bad.docx").write_bytes(b"not a zip")
    assert "打不开" in run("extract", "bad.docx", code=1)


def test_logo_title():
    """标题旁边的 logo 里有名字，并进标题；整页是图的页用图里最大的字当标题"""
    from PIL import Image, ImageDraw
    from pptx import Presentation
    from pptx.util import Pt
    for name, size, text, px in (("logo.png", (400, 120), "星河银行", 80), ("full.png", (1200, 675), "年度数据总览", 90)):
        im = Image.new("RGB", size, "white")
        g = ImageDraw.Draw(im)
        g.text((20, 10), text, "black", font(px))
        if name == "full.png":
            for i, t in enumerate(("客户数量", "员工人数", "分支机构", "累计下载", "营业收入")):
                g.text((60 + 220 * i, 400), t, "black", font(30))
        im.save(name)
    deck = Presentation()
    W, H = deck.slide_width, deck.slide_height
    s = deck.slides.add_slide(deck.slide_layouts[6])
    s.shapes.add_picture("logo.png", int(W * 0.1), int(H * 0.05), int(W * 0.2), int(H * 0.08))
    for y, t, z in ((0.05, "客户背景", 32), (0.4, "这家银行有很多分支机构。", 18)):
        box = s.shapes.add_textbox(int(W * 0.31), int(H * y), int(W * 0.3), int(H * 0.08))
        box.text_frame.text = t
        box.text_frame.paragraphs[0].runs[0].font.size = Pt(z)
    s = deck.slides.add_slide(deck.slide_layouts[6])
    s.shapes.add_picture("full.png", 0, 0, W, H)
    deck.save("logo.pptx")
    assert "第 2 页整页是图片" in run("extract", "logo.pptx")
    c = Path("logo.pptx.ingest/content.md").read_text(encoding="utf-8")
    assert re.findall(r"^#+ (.*)", c, re.M) == ["星河银行 客户背景", "年度数据总览"], c


def test_docx():
    """一条命令得到 Word：标题、表格、列表、图片都在，隐藏页默认不放，文字缺了会报错"""
    import export_docx
    from docx import Document
    from PIL import Image
    from pptx import Presentation
    from pptx.util import Pt
    Image.new("RGB", (900, 500), "navy").save("big.png")
    Image.new("RGB", (400, 400), "red").save("icon.png")
    deck = Presentation()
    W, H = deck.slide_width, deck.slide_height
    for k, title in enumerate(("季度汇报", "销售数据", "内部备用页")):
        s = deck.slides.add_slide(deck.slide_layouts[6])
        for y, t, z in ((0.05, title, 32), (0.2, f"第{k}页的正文|有竖线\x0b和软换行", 16)):
            box = s.shapes.add_textbox(int(W * 0.1), int(H * y), int(W * 0.7), int(H * 0.1))
            box.text_frame.text = t
            box.text_frame.paragraphs[0].runs[0].font.size = Pt(z)
        s.shapes.add_picture("icon.png", int(W * 0.9), int(H * 0.05), int(W * 0.05))
        if k == 1:
            s.shapes.add_picture("big.png", int(W * 0.1), int(H * 0.6), int(W * 0.5))
            t = s.shapes.add_table(2, 2, int(W * 0.1), int(H * 0.35), int(W * 0.5), int(H * 0.15)).table
            for i, v in enumerate(("地区", "金额", "华东|沪", "1,234.50")):
                t.cell(i // 2, i % 2).text = v
        if k == 2:
            s._element.set("show", "0")
    deck.save("word.pptx")
    out = run("docx", "word.pptx")
    assert "文字核对：通过" in out and "隐藏页没有放进去：第 3 页" in out and "outline" not in out and "只放一次，省掉 1 张" in out, out
    doc = Document("output/word.docx")
    text = "\n".join(p.text for p in doc.paragraphs)
    assert "销售数据" in text and "内部备用页" not in text and "第1页的正文|有竖线" in text, text
    assert [c.text for r in doc.tables[0].rows for c in r.cells] == ["地区", "金额", "华东|沪", "1,234.50"]
    sizes = sorted(round(x.width.cm, 1) for x in doc.inline_shapes)
    assert len(sizes) == 2 and sizes[0] < 1.5 and 8 < sizes[1] <= 16, sizes
    assert "没有放进去" not in run("docx", "word.pptx.ingest", "-o", "all.docx", "--include-hidden")
    assert "内部备用页" in "".join(p.text for p in Document("all.docx").paragraphs)
    assert export_docx.verify("all.docx", ["销售数据", "没有这句话"]) == ["没有这句话"]


def test_picture_order():
    """PPT 并排的几块各自读完再读下一块"""
    items = [(0.1, 0.1, 0.9, 0.2, "题"), (0.1, 0.3, 0.4, 0.4, "左1"), (0.6, 0.3, 0.9, 0.4, "右1"), (0.1, 0.45, 0.4, 0.8, "左2"), (0.6, 0.5, 0.9, 0.8, "右2")]
    assert [i[4] for i in parse_office.reading_order(items)] == ["题", "左1", "左2", "右1", "右2"]
    # 中间的装饰图挡住了两栏之间的空白，也要按栏读
    pic = {"type": "image"}
    items = [(0.1, 0.1, 0.3, 0.2, "甲"), (0.6, 0.1, 0.9, 0.2, "乙"), (0.1, 0.25, 0.45, 0.5, "甲的要点"), (0.4, 0.15, 0.65, 0.7, pic), (0.6, 0.25, 0.9, 0.5, "乙的要点")]
    assert [i[4] for i in parse_office.reading_order(items) if i[4] is not pic] == ["甲", "甲的要点", "乙", "乙的要点"]

    def seg(t, x, y, w=0.1):
        return {"t": t, "b": [x, y, x + w, y + 0.03]}
    # 图中文字：刻度去掉；表格按行读，重复的值保留；界面截图去掉按钮
    axis = [seg(t, 0.0, 0.1 + i * 0.1) for i, t in enumerate(("300-", "200-", "100-", "0"))]
    assert parse_pdf.picture_text(axis + [seg("销售额趋势", 0.4, 0.02)]) == "销售额趋势"
    assert len(parse_pdf.ticks([seg(t, 0, i / 9) for i, t in enumerate(("2021", "2022", "2023", "2024"))])) == 0, "年份不是刻度"
    table = [seg(t, x, y) for y, r in ((0.1, ("编号", "库存", "状态")), (0.2, ("C1", "3050", "正常")), (0.3, ("C2", "2100", "正常"))) for x, t in zip((0, 0.4, 0.8), r)]
    assert parse_pdf.picture_text(table) == "编号 库存 状态 C1 3050 正常 C2 2100 正常"
    shot = [seg("保存", 0.1, 0.9), seg("取消", 0.3, 0.9), seg("规则名称", 0.1, 0.1)]
    assert parse_pdf.is_screenshot(shot) and parse_pdf.picture_text(shot) == "规则名称"
    # 截图所在的页有正文就不入库，只留底；没有正文的页保留
    for body, kind in (("正文" * 40, "screenshot_text"), ("短", "image")):
        page = {"blocks": [{"type": "text", "content": body}, {"type": "image", "content": [{"type": "image_body", "image_path": "images/x.png"}], "segs": list(shot)}]}
        parse_office.add_captions([page], False)
        assert page["blocks"][-1]["type"] == kind and "规则名称" in str(page["blocks"][-1]["content"]), page
    assert parse_pdf.columns([[{"b": [0, 0, 0.2, 0]}, {"b": [0.5, 0, 0.7, 0]}]], 0.05) == [[0, 0.2], [0.5, 0.7]]


def run(*a, code=0, **env):
    r = subprocess.run([sys.executable, str(TOOL), *map(str, a)], capture_output=True, text=True,
                       env={**os.environ, **env})
    out = r.stdout + r.stderr
    assert r.returncode == code, f"{a} 退出码 {r.returncode}，应为 {code}\n{out}"
    return out


def chunks(d):
    return [json.loads(x) for x in Path(d, "chunks.jsonl").read_text(encoding="utf-8").splitlines()]


def info(d):
    return json.loads(Path(d, "info.json").read_text(encoding="utf-8"))


def main():
    from docx import Document
    doc = Document()
    doc.add_heading("差旅费用管理办法", 0)
    doc.add_heading("第一章 总则", 1)
    doc.add_paragraph("第一条 为规范差旅费用管理，制定本办法。")
    doc.add_paragraph("第二条 本办法适用于全体员工，外聘顾问的差旅费用按合同约定执行。")
    doc.add_heading("第二章 标准", 1)
    doc.add_paragraph("第四条 标准见下表。")
    t = doc.add_table(4, 4)
    for r_, row in enumerate([["区域", "城市", "销售额", ""], ["", "", "一季度", "二季度"], ["华东区", "上海", "1,286.50", "a|b"], ["", "杭州", "873.20", "0"]]):
        for c_, v in enumerate(row):
            t.cell(r_, c_).text = v
    for a, b in (((0, 0), (1, 0)), ((0, 1), (1, 1)), ((0, 2), (0, 3)), ((2, 0), (3, 0))):
        t.cell(*a).merge(t.cell(*b))
    doc.add_heading("参考文献", 1)
    doc.add_paragraph("[1] 某文献。")
    doc.sections[0].header.paragraphs[0].text = "内部资料"
    doc.save("a.docx")
    out = run("extract", "a.docx")
    assert "制定本办法" not in out, "提取时把正文打印出来了"
    d = "a.docx.ingest"
    c = Path(d, "content.md").read_text(encoding="utf-8")
    assert "| 区域 | 城市 | 销售额 / 一季度 | 销售额 / 二季度 |" in c, "多层表头不对"
    assert "| 华东区 | 杭州 | 873.20 | 0 |" in c and "a\\|b" in c, "合并单元格没有展开"
    assert "内部资料" not in c
    assert "沿用上次" in run("extract", "a.docx")

    out = run("split", d)
    cs, inf = chunks(d), info(d)
    assert inf["result"]["coverage_ok"] and "第2条后面是第4条" in out and inf["status"] == "needs_review"
    assert all("某文献" not in x["text"] for x in cs), "参考文献应该默认排除"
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
    test_code()
    test_slides()
    test_picture_order()
    test_logo_title()
    test_docx()
    test_office()
    test_pdf()
    test_scan()

    # 出错时说清楚原因
    Path("d.zip").write_bytes(b"x")
    assert "不支持" in run("extract", "d.zip", code=1)


main()
