"""data-profile：快速探查 Excel / CSV 的结构。

列出有哪些工作表、每张表的行列数、表头在第几行、每列的类型、空值、取值示例，
以及常见的坑（合并单元格、文本型数字、合计行、空列）。用来在写处理脚本之前摸清数据。

用法见 data-profile --help 或同目录的 SKILL.md。
"""
import argparse
import csv
import datetime as dt
import io
import json
import math
import os
import re
import sys

import pandas as pd

EXCEL_EXTS = {".xlsx", ".xlsm", ".xls", ".xlsb", ".ods"}
TEXT_EXTS = {".csv", ".tsv", ".txt"}
HEADER_SCAN_ROWS = 30   # 表头只在前 30 行里找
TYPE_SAMPLE = 5000      # 推断类型最多看这么多个值
TOTAL_WORDS = ("合计", "总计", "小计", "total", "sum")

PLAIN_NUM_RE = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")
NUM_RE = re.compile(r"^[+-]?(\d{1,3}(,\d{3})+|\d+)(\.\d+)?%?$|^[+-]?\.\d+%?$")
DATE_RE = re.compile(
    r"^\d{4}[-/.年]\d{1,2}([-/.月]\d{1,2}日?)?([ T]\d{1,2}:\d{2}(:\d{2})?)?$|^\d{8}$")


# ---------- 读取 ----------

def sniff_encoding(raw):
    try:
        raw.decode("utf-8")
        return "utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8"
    except UnicodeDecodeError:
        pass
    try:
        import chardet
        guess = (chardet.detect(raw[:200000]) or {}).get("encoding") or ""
    except Exception:
        guess = ""
    guess = guess.lower()
    # chardet 常把中文报成 gb2312 / gbk，统一用超集 gb18030，避免生僻字解码失败
    if guess in ("gb2312", "gbk", "gb18030", "") or guess.startswith("iso-8859") or guess == "windows-1252":
        try:
            raw.decode("gb18030")
            return "gb18030"
        except UnicodeDecodeError:
            pass
    return guess or "latin-1"


def read_text_table(path, encoding=None, sep=None):
    with open(path, "rb") as f:
        raw = f.read()
    enc = encoding or sniff_encoding(raw)
    text = raw.decode(enc, errors="replace")
    if sep is None:
        sample = text[:20000]
        try:
            sep = csv.Sniffer().sniff(sample, delimiters=",\t;|").delimiter
        except csv.Error:
            sep = "\t" if path.lower().endswith(".tsv") else ","
    df = pd.read_csv(io.StringIO(text), sep=sep, header=None, dtype=str,
                     keep_default_na=False, na_values=[""], skip_blank_lines=False,
                     engine="python", on_bad_lines="warn")
    info = {"encoding": enc, "sep": {"\t": "\\t"}.get(sep, sep)}
    return {"(文本表格)": df}, info


def read_excel(path, sheet=None):
    sheets = pd.read_excel(path, sheet_name=sheet if sheet is not None else None, header=None)
    if not isinstance(sheets, dict):
        sheets = {sheet: sheets}
    return sheets, {}


def merged_ranges(path):
    """xlsx 的合并单元格：{表名: ["A1:C1", ...]}。其他格式或文件太大时返回空。"""
    if os.path.splitext(path)[1].lower() not in (".xlsx", ".xlsm") or os.path.getsize(path) > 30 * 1024 * 1024:
        return {}
    try:
        import openpyxl
        wb = openpyxl.load_workbook(path, read_only=False, data_only=True)
    except Exception:
        return {}
    out = {}
    for ws in wb.worksheets:
        rs = [str(r) for r in ws.merged_cells.ranges]
        if rs:
            out[ws.title] = rs
    return out


# ---------- 值的分类 ----------

def is_blank(v):
    if v is None:
        return True
    if isinstance(v, float) and math.isnan(v):
        return True
    if v is pd.NaT:
        return True
    if isinstance(v, str) and not v.strip():
        return True
    return False


def classify(v, text_table=False):
    """把单个值归到：bool / int / float / date / num_text / date_text / text

    text_table=True 时（CSV 全按字符串读进来）普通数字算 int / float，
    因为 pd.read_csv 会自动解析它们；带千分位逗号或 % 的仍算文本型数字。
    """
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, (int,)) or (hasattr(v, "dtype") and str(getattr(v, "dtype", "")).startswith("int")):
        return "int"
    if isinstance(v, float):
        return "int" if v.is_integer() else "float"
    if isinstance(v, (dt.datetime, dt.date, pd.Timestamp)):
        return "date"
    if isinstance(v, dt.time):
        return "time"
    s = str(v).strip()
    if text_table and PLAIN_NUM_RE.match(s):
        return "float" if any(c in s for c in ".eE") else "int"
    if NUM_RE.match(s):
        return "num_text"
    if DATE_RE.match(s):
        return "date_text"
    if s.lower() in ("true", "false", "是", "否"):
        return "bool_text"
    return "text"


TYPE_NAMES = {
    "bool": "布尔", "int": "整数", "float": "小数", "date": "日期", "time": "时间",
    "num_text": "文本型数字", "date_text": "文本型日期", "bool_text": "文本型布尔", "text": "文本",
}


def to_number(v):
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    s = str(v).strip().replace(",", "")
    pct = s.endswith("%")
    try:
        x = float(s.rstrip("%"))
    except ValueError:
        return None
    return x / 100 if pct else x


def short(v, width=30):
    if isinstance(v, pd.Timestamp):
        v = v.strftime("%Y-%m-%d %H:%M:%S").replace(" 00:00:00", "")
    elif isinstance(v, float) and v.is_integer():
        v = int(v)
    s = str(v).replace("\n", "⏎").replace("|", "\\|")
    return s if len(s) <= width else s[:width - 1] + "…"


# ---------- 表头和数据区 ----------

def detect_header(df):
    """返回表头所在的行下标（0 起），没有表头返回 None。

    从上往下找第一行满足：非空格子占数据区宽度的六成以上、且几乎都是文本、互不重复，
    下面还有数据。标题行（只占一两个格子）、说明行会被跳过。
    """
    n = min(len(df), HEADER_SCAN_ROWS)
    if n == 0:
        return None
    width = 0
    for i in range(min(len(df), HEADER_SCAN_ROWS + 50)):
        width = max(width, sum(0 if is_blank(v) else 1 for v in df.iloc[i]))
    if width == 0:
        return None
    for i in range(n):
        vals = [v for v in df.iloc[i] if not is_blank(v)]
        if len(vals) < max(1, math.ceil(width * 0.6)) or i + 1 >= len(df):
            continue
        kinds = [classify(v) for v in vals]
        texty = sum(1 for k in kinds if k in ("text", "bool_text"))
        if texty / len(vals) >= 0.8 and len(set(map(str, vals))) == len(vals):
            return i
    return None


def make_columns(header_vals, ncols):
    names, seen = [], {}
    for j in range(ncols):
        v = header_vals[j] if header_vals is not None else None
        name = ("列%d" % (j + 1)) if v is None or is_blank(v) else str(v).strip()
        if name in seen:
            seen[name] += 1
            name = "%s.%d" % (name, seen[name])
        else:
            seen[name] = 0
        names.append(name)
    return names


def col_letter(j):
    s = ""
    j += 1
    while j:
        j, r = divmod(j - 1, 26)
        s = chr(65 + r) + s
    return s


def profile_sheet(name, raw, header_row, rows_preview, max_cols, is_excel):
    raw = raw.dropna(how="all", axis=1) if raw.shape[1] else raw
    # 记住原始列号，方便用户回到 Excel 里定位
    orig_cols = list(raw.columns)
    raw.columns = range(raw.shape[1])
    if raw.empty:
        return {"sheet": name, "empty": True}

    auto = header_row is None
    if auto:
        h = detect_header(raw)
    else:
        h = None if header_row == 0 else header_row - 1
    header_vals = list(raw.iloc[h]) if h is not None else None
    data = raw.iloc[(h + 1) if h is not None else 0:].copy()
    data.columns = make_columns(header_vals, raw.shape[1])
    # 去掉末尾的全空行
    nonempty = data.notna().any(axis=1) & data.apply(lambda r: any(not is_blank(v) for v in r), axis=1)
    if nonempty.any():
        last = nonempty[nonempty].index[-1]
        data = data.loc[:last]
    warnings = []
    blank_rows = int((~nonempty.loc[data.index]).sum()) if len(data) else 0
    if blank_rows:
        warnings.append("数据中间有 %d 个空行" % blank_rows)
    if h is not None and h > 0:
        above = [" ".join(short(v, 40) for v in raw.iloc[i] if not is_blank(v)) for i in range(h)]
        above = [a for a in above if a]
        if above:
            warnings.append("表头上方有 %d 行标题/说明：%s" % (len(above), "；".join(above[:3])))
    if h is not None and h + 1 < len(raw):
        nxt = [v for v in raw.iloc[h + 1] if not is_blank(v)]
        if len(nxt) >= 2 and data.shape[0] > 1 and all(classify(v) == "text" for v in nxt):
            warnings.append("表头下一行也全是文本，可能是两级表头（第 %d、%d 行）" % (h + 1, h + 2))
    # 合计行
    if len(data):
        last_row = data.iloc[-1]
        if any(isinstance(v, str) and any(w in v.strip().lower() for w in TOTAL_WORDS) for v in last_row):
            warnings.append("最后一行像是合计行（Excel 第 %d 行），统计时注意排除" % (data.index[-1] + 1))

    cols = []
    for j, cname in enumerate(data.columns):
        if j >= max_cols:
            break
        s = data[cname]
        vals = [v for v in s.tolist() if not is_blank(v)]
        nn = len(vals)
        info = {
            "col": col_letter(orig_cols[j]) if is_excel and isinstance(orig_cols[j], int) else str(j + 1),
            "name": cname, "non_null": nn, "null": int(len(s) - nn),
        }
        if nn == 0:
            info["type"] = "全空"
            cols.append(info)
            continue
        sample = vals if nn <= TYPE_SAMPLE else vals[:: max(1, nn // TYPE_SAMPLE)][:TYPE_SAMPLE]
        counts = {}
        for v in sample:
            k = classify(v, not is_excel)
            counts[k] = counts.get(k, 0) + 1
        main = max(counts, key=counts.get)
        share = counts[main] / len(sample)
        kinds = {"int", "float"}
        if set(counts) <= kinds:
            main, share = ("float" if "float" in counts else "int"), 1.0
        tname = TYPE_NAMES[main]
        if share < 0.95:
            others = sorted(((c, TYPE_NAMES[k]) for k, c in counts.items() if k != main), reverse=True)
            tname += "（混合：" + "、".join("%s %d%%" % (n, round(c * 100 / len(sample))) for c, n in others[:2]) + "）"
        info["type"] = tname
        try:
            info["unique"] = int(pd.Series([str(v) for v in vals]).nunique())
        except Exception:
            pass
        if main in ("int", "float", "num_text"):
            nums = [x for x in (to_number(v) for v in vals) if x is not None]
            if nums:
                info["min"], info["max"] = min(nums), max(nums)
                info["sum"] = sum(nums)
        elif main in ("date", "date_text"):
            ds = pd.to_datetime(pd.Series([str(v) for v in vals]), errors="coerce", format="mixed")
            ds = ds.dropna()
            if len(ds):
                info["min"], info["max"] = ds.min().strftime("%Y-%m-%d"), ds.max().strftime("%Y-%m-%d")
        if main == "text" and info.get("unique", nn) <= min(12, nn // 2):
            vc = pd.Series([str(v).strip() for v in vals]).value_counts()
            info["values"] = {k: int(c) for k, c in vc.items()}
        else:
            seen, ex = set(), []
            for v in vals:
                key = str(v)
                if key not in seen:
                    seen.add(key)
                    ex.append(short(v, 24))
                if len(ex) >= 3:
                    break
            info["examples"] = ex
        if main == "num_text":
            warnings.append("「%s」是文本型数字，计算前要转成数值（pd.to_numeric，注意千分位逗号和 %%）" % cname)
        if main == "date_text":
            warnings.append("「%s」是文本型日期，用 pd.to_datetime 转换" % cname)
        if any(isinstance(v, str) and v != v.strip() for v in sample):
            info["whitespace"] = True
        cols.append(info)

    empty_cols = [c["name"] for c in cols if c.get("type") == "全空"]
    if empty_cols:
        warnings.append("全空的列：%s" % "、".join(empty_cols[:10]))
    ws_cols = [c["name"] for c in cols if c.get("whitespace")]
    if ws_cols:
        warnings.append("这些列的文本有首尾空格，匹配/分组前先 strip：%s" % "、".join(ws_cols[:10]))
    if h is None and auto:
        warnings.append("没找到表头，列名用 列1、列2…；如果有表头请用 --header <行号> 指定")

    preview = []
    for _, r in data.head(rows_preview).iterrows():
        preview.append([short(v) if not is_blank(v) else "" for v in list(r)[:max_cols]])

    return {
        "sheet": name,
        "rows": int(len(data)),
        "cols": int(data.shape[1]),
        "header_row": (h + 1) if h is not None else None,
        "header_auto": auto,
        "data_rows": [int(data.index[0]) + 1, int(data.index[-1]) + 1] if len(data) else None,
        "columns": cols,
        "cols_truncated": max(0, data.shape[1] - max_cols),
        "preview": preview,
        "warnings": warnings,
    }


# ---------- 输出 ----------

def fmt_num(x):
    if isinstance(x, float):
        if x.is_integer() and abs(x) < 1e15:
            return "{:,}".format(int(x))
        return "{:,.2f}".format(x) if abs(x) >= 1 else "{:.4g}".format(x)
    return str(x)


def pandas_hint(path, sheet, header_row, is_excel, read_info):
    p = repr(path)
    if is_excel:
        args = [p, "sheet_name=%r" % sheet]
        args.append("header=%d" % (header_row - 1) if header_row else "header=None")
        return "pd.read_excel(%s)" % ", ".join(args)
    args = [p]
    if read_info.get("encoding") not in ("utf-8", None):
        args.append("encoding=%r" % read_info["encoding"])
    if read_info.get("sep") not in (",", None):
        args.append("sep=%r" % ("\t" if read_info["sep"] == "\\t" else read_info["sep"]))
    args.append("header=%d" % (header_row - 1) if header_row else "header=None")
    return "pd.read_csv(%s)" % ", ".join(args)


def render_text(result):
    out = []
    f = result["file"]
    out.append("# %s" % f["path"])
    meta = ["大小 %s" % f["size"]]
    if f.get("encoding"):
        meta.append("编码 %s" % f["encoding"])
    if f.get("sep"):
        meta.append("分隔符 %s" % f["sep"])
    if result.get("sheet_names"):
        meta.append("%d 张工作表：%s" % (len(result["sheet_names"]), "、".join(result["sheet_names"])))
    out.append("，".join(meta))
    for s in result["sheets"]:
        out.append("")
        if s.get("empty"):
            out.append("## 工作表 %s：空" % s["sheet"])
            continue
        hr = ("第 %d 行" % s["header_row"]) if s["header_row"] else "无"
        hr += "（自动识别）" if s["header_auto"] and s["header_row"] else ""
        dr = s["data_rows"]
        out.append("## 工作表 %s：%d 行 × %d 列，表头 %s%s" % (
            s["sheet"], s["rows"], s["cols"], hr,
            "，数据在第 %d-%d 行" % (dr[0], dr[1]) if dr else ""))
        out.append("读取：%s" % s["pandas_hint"])
        out.append("")
        out.append("| 列 | 列名 | 类型 | 非空 | 空 | 不同值 | 范围 / 取值 |")
        out.append("|---|---|---|---|---|---|---|")
        for c in s["columns"]:
            if "values" in c:
                rng = "、".join("%s(%d)" % (short(k, 16), n) for k, n in c["values"].items())
            elif "min" in c:
                rng = "%s ~ %s" % (fmt_num(c["min"]), fmt_num(c["max"]))
                if "sum" in c:
                    rng += "，合计 %s" % fmt_num(c["sum"])
            else:
                rng = "、".join(c.get("examples", []))
            out.append("| %s | %s | %s | %d | %d | %s | %s |" % (
                c["col"], short(c["name"], 24), c["type"], c["non_null"], c["null"],
                c.get("unique", ""), rng))
        if s["cols_truncated"]:
            out.append("（还有 %d 列没列出，用 --max-cols 调大）" % s["cols_truncated"])
        if s["preview"]:
            out.append("")
            out.append("前 %d 行：" % len(s["preview"]))
            names = [short(c["name"], 16) for c in s["columns"]][:len(s["preview"][0])]
            out.append("| " + " | ".join(names) + " |")
            out.append("|" + "---|" * len(names))
            for r in s["preview"]:
                out.append("| " + " | ".join(r) + " |")
        if s["warnings"]:
            out.append("")
            out.append("注意：")
            for w in s["warnings"]:
                out.append("- " + w)
    return "\n".join(out)


def human_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return ("%d %s" % (n, unit)) if unit == "B" else ("%.1f %s" % (n, unit))
        n /= 1024


def main(argv=None):
    p = argparse.ArgumentParser(
        prog="data-profile",
        description="快速探查 Excel / CSV：工作表、表头位置、每列类型、空值、取值范围和常见问题")
    p.add_argument("file", help="xlsx / xlsm / xls / xlsb / ods / csv / tsv 文件")
    p.add_argument("--sheet", help="只看这张工作表（名称或从 1 开始的序号）")
    p.add_argument("--header", type=int,
                   help="表头所在的行号（从 1 开始，和 Excel 一致）；0 表示没有表头。默认自动识别")
    p.add_argument("--rows", type=int, default=5, help="预览前几行数据，默认 5，0 不预览")
    p.add_argument("--max-cols", type=int, default=40, help="最多列出几列，默认 40")
    p.add_argument("--encoding", help="CSV 的编码，默认自动识别（utf-8 / gb18030 …）")
    p.add_argument("--sep", help="CSV 的分隔符，默认自动识别")
    p.add_argument("--json", action="store_true", help="输出 JSON")
    a = p.parse_args(argv)

    path = a.file
    if not os.path.isfile(path):
        p.error("文件不存在：%s" % path)
    ext = os.path.splitext(path)[1].lower()
    is_excel = ext in EXCEL_EXTS
    if not is_excel and ext not in TEXT_EXTS:
        # 扩展名不认识时看文件头：xlsx/ods 是 zip，xls 是 OLE
        with open(path, "rb") as f:
            magic = f.read(8)
        is_excel = magic.startswith(b"PK") or magic.startswith(b"\xd0\xcf\x11\xe0")

    sheet = a.sheet
    sheet_names = None
    if is_excel:
        try:
            xf = pd.ExcelFile(path)
        except Exception as e:
            print("读取失败：%s: %s" % (type(e).__name__, e), file=sys.stderr)
            return 1
        sheet_names = [str(s) for s in xf.sheet_names]
        if sheet is not None:
            if sheet not in sheet_names and sheet.isdigit() and 1 <= int(sheet) <= len(sheet_names):
                sheet = sheet_names[int(sheet) - 1]
            if sheet not in sheet_names:
                p.error("没有工作表 %r，现有：%s" % (sheet, "、".join(sheet_names)))
        sheets = {}
        for sn in ([sheet] if sheet is not None else xf.sheet_names):
            sheets[str(sn)] = pd.read_excel(xf, sheet_name=sn, header=None)
        read_info = {}
        merged = merged_ranges(path)
    else:
        try:
            sheets, read_info = read_text_table(path, a.encoding, a.sep)
        except Exception as e:
            print("读取失败：%s: %s" % (type(e).__name__, e), file=sys.stderr)
            return 1
        merged = {}

    result = {"file": {"path": path, "size": human_size(os.path.getsize(path)), **read_info},
              "sheet_names": sheet_names, "sheets": []}
    for sn, raw in sheets.items():
        s = profile_sheet(sn, raw, a.header, max(0, a.rows), a.max_cols, is_excel)
        if not s.get("empty"):
            s["pandas_hint"] = pandas_hint(path, sn, s["header_row"], is_excel, read_info)
            if merged.get(sn):
                rs = merged[sn]
                s["merged_cells"] = rs
                s["warnings"].insert(0, "有 %d 处合并单元格（%s%s），读出来只有左上角有值，其余是空，需要 ffill" % (
                    len(rs), "、".join(rs[:5]), " …" if len(rs) > 5 else ""))
        result["sheets"].append(s)

    if a.json:
        print(json.dumps(result, ensure_ascii=False, indent=1, default=str))
    else:
        print(render_text(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
