#!/usr/bin/env python3
# coding=utf-8
"""
ctx —— 上下文工具集（只用 Python 标准库，单文件）

内置在沙箱运行时镜像里（runtime/Dockerfile），说明见 docs/ctx.md。

两级上下文，和沙箱的目录一一对应：
    用户级   /opt/user/.context/ctx.db        这个用户的所有对话共享：长期偏好、环境事实、经验
    对话级   /opt/workspace/.context/ctx.db   只属于当前对话：本次任务、进展、中间结论、文件索引
代码在只读的镜像里，数据在挂载目录里，升级镜像不影响数据。

两种用法，功能一致：
    命令行（给模型通过 run_command 调用）:
        ctx add "这次报告只要华东区" --kind task
        ctx add "orders.status：1 待付款 2 已付款" --kind fact --scope user
        ctx recall "生成 PDF 报告"
    Python:
        import ctx
        ctx.add("...", kind="fact"); ctx.recall("...")

召回原则：只返回和当前问题相关、属于当前用户、仍然有效的内容。
    - 范围：默认同时查对话级和用户级，统一打分；看不到别的对话的对话级内容
    - 相关：中英文混合检索（英文按词，中文按字和二元组），BM25 打分，
      必须覆盖足够比例的查询词，并且不低于最高分的一定比例，否则不返回
    - 当前用户：设置了 user（参数或环境变量 CTX_USER）时，只返回该用户的和不属于任何人的条目
    - 有效：被 forget、被新条目 supersede、过期（ttl）、被 compact 归档的条目都不返回
    - 置顶（pin）的条目每次召回都会带上
    - 总长度受 max_chars 限制，长内容只截取命中关键词附近的片段

环境变量:
    CTX_ROOT        对话目录，默认 /opt/workspace（不存在时用当前目录）
    CTX_HOME        对话级数据目录，默认 $CTX_ROOT/.context
    CTX_USER_ROOT   用户目录，默认 /opt/user（不存在时没有用户级）
    CTX_USER_HOME   用户级数据目录，默认 $CTX_USER_ROOT/.context
    CTX_USER        当前用户，默认空
    CTX_JOURNAL     命令日志文件，默认 $CTX_ROOT/.journal.jsonl；沙箱里由服务设置为只读挂载的
                    /opt/journal/journal.jsonl（沙箱服务自动写入，ctx 只读，见 journal）
"""

import argparse
import hashlib
import json
import math
import os
import re
import sqlite3
import sys
import time
from collections import Counter

__version__ = "0.2.0"

KINDS = {
    "preference": "用户偏好/规范，如格式、语言、风格",
    "constraint": "必须遵守的限制条件",
    "fact": "事实：环境、数据、业务信息",
    "decision": "已经做出的决定及理由",
    "task": "用户的目标或待办",
    "progress": "任务进展、已完成的步骤",
    "note": "其他笔记（默认）",
    "turn": "对话要点",
    "tool": "工具/命令输出的结论",
    "summary": "阶段性总结（通常 supersede 若干旧条目）",
    "file": "文件内容片段（由 index 自动生成，不要手动添加）",
}
ACTIVE = "active"

# 召回参数
MIN_COVERAGE = 0.3     # 命中查询词（按 idf 加权）的最低比例
REL_CUTOFF = 0.4       # 低于最高分这个比例的结果丢弃
SNIPPET_CHARS = 600    # 单条结果最多展示的字符数
HALF_LIFE_H = 24.0     # 时间衰减的半衰期（小时）

# 文件索引参数
CHUNK_LINES = 40
CHUNK_CHARS = 1500
MAX_TEXT_FILE = 2 * 1024 * 1024
MAX_DOC_FILE = 20 * 1024 * 1024
MAX_FILES = 2000
SKIP_DIRS = {".git", ".context", "node_modules", "__pycache__", ".venv", "venv",
             ".mypy_cache", ".pytest_cache", ".cache", "dist", "build"}
TEXT_EXTS = {".txt", ".md", ".markdown", ".rst", ".csv", ".tsv", ".json", ".jsonl", ".yaml",
             ".yml", ".toml", ".ini", ".cfg", ".conf", ".env.example", ".log", ".xml", ".html",
             ".htm", ".css", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".vue", ".py", ".sh",
             ".bash", ".sql", ".go", ".java", ".kt", ".c", ".h", ".cpp", ".hpp", ".cs", ".rs",
             ".rb", ".php", ".swift", ".r", ".m", ".tex", ".srt", ".vtt"}

# ---------------------------------------------------------------------------
# 分词
# ---------------------------------------------------------------------------

_CJK = r"㐀-䶿一-鿿豈-﫿぀-ヿ가-힯"
_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[._\-][a-z0-9]+)*|[" + _CJK + r"]+")
_CJK_RE = re.compile(r"[" + _CJK + r"]")

STOP_EN = set("""a an the of to in on at by for with from as is are was were be been being and or not
no but if then than so it its this that these those there here i you he she we they me my your our
their them do does did doing have has had can could should would will shall may might must just
also very what which who whom how when where why all any some into over about up down out""".split())
STOP_ZH = set("的 了 是 在 我 你 他 她 它 们 和 与 及 或 就 都 也 吗 呢 吧 啊 呀 把 被 这 那 有 个 一 不 没 "
              "要 会 能 让 给 对 从 到 很 还 又 再 而 但 并 等 之 其 以 及 于 着 过 得 地".split())
STOP_ZH2 = set("一个 我们 你们 他们 这个 那个 什么 怎么 怎样 可以 需要 一下 一些 这些 那些 就是 还是 "
               "但是 因为 所以 如果 然后 已经 现在 这样 那样 的话 进行 帮我 请问 是否 有没 没有".split())


def tokenize(text):
    """返回 [(token, weight)]：英文/数字按词（带 . _ - 的同时拆出子词），中文出二元组（权重 1）和单字（权重 0.3）。"""
    out = []
    for m in _TOKEN_RE.finditer((text or "").lower()):
        tok = m.group(0)
        if _CJK_RE.match(tok):
            chars = [c for c in tok]
            if len(chars) == 1:
                if tok not in STOP_ZH:
                    out.append((tok, 1.0))
                continue
            for i in range(len(chars) - 1):
                bg = chars[i] + chars[i + 1]
                if bg not in STOP_ZH2 and not (chars[i] in STOP_ZH and chars[i + 1] in STOP_ZH):
                    out.append((bg, 1.0))
            for c in chars:
                if c not in STOP_ZH:
                    out.append((c, 0.3))
        else:
            if tok not in STOP_EN and (len(tok) > 1 or tok.isdigit()):
                out.append((tok, 1.0))
            parts = re.split(r"[._\-]", tok)
            if len(parts) > 1:
                for p in parts:
                    if p and p not in STOP_EN and len(p) > 1:
                        out.append((p, 0.6))
    return out


def term_freq(text):
    tf = Counter()
    for tok, w in tokenize(text):
        tf[tok] += w
    return tf


def query_units(text):
    """
    把查询拆成"信息单元"，用来计算覆盖率（结果回答了查询的多大部分）。
    返回 [(key, full_terms, partial_terms, partial_credit)]：
      英文词：key=词本身；整词命中算 1，只命中子词（a_b 里的 a）按比例算 0.5
      中文字：key=这个字；包含它的二元组命中算 1，只命中单字算 0.3
    中文没有分词，跨词的二元组（"图表颜色"里的"表颜"）不会出现在任何条目里，
    按字计算覆盖率可以避免它们把覆盖率拉低。
    """
    units = []
    for m in _TOKEN_RE.finditer((text or "").lower()):
        tok = m.group(0)
        if _CJK_RE.match(tok):
            if len(tok) == 1:
                if tok not in STOP_ZH:
                    units.append((tok, {tok}, set(), 0.0))
                continue
            for i, c in enumerate(tok):
                if c in STOP_ZH:
                    continue
                full = set()
                if i > 0:
                    full.add(tok[i - 1] + c)
                if i + 1 < len(tok):
                    full.add(c + tok[i + 1])
                units.append((c, full - STOP_ZH2, {c}, 0.3))
        elif tok not in STOP_EN and (len(tok) > 1 or tok.isdigit()):
            parts = {p for p in re.split(r"[._\-]", tok) if p and p not in STOP_EN and len(p) > 1}
            parts.discard(tok)
            units.append((tok, {tok}, parts, 0.5))
    return units


def _norm_hash(text):
    return hashlib.sha1(re.sub(r"\s+", " ", (text or "").strip().lower()).encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# 存储：两个库
#   session  当前对话   $CTX_ROOT/.context/ctx.db       （默认 /opt/workspace）
#   user     用户长期   $CTX_USER_ROOT/.context/ctx.db  （默认 /opt/user，所有对话共享）
# 条目 id 带前缀区分：s12 是对话级的第 12 条，u5 是用户级的第 5 条。
# 不传 session 时沙箱里 /opt/workspace 和 /opt/user 是同一个目录，这时只有一个库，按 user 处理。
# ---------------------------------------------------------------------------

SCOPES = ("session", "user")
_PREFIX = {"session": "s", "user": "u"}


def _session_root():
    r = os.environ.get("CTX_ROOT")
    if r:
        return os.path.abspath(r)
    return "/opt/workspace" if os.path.isdir("/opt/workspace") else os.getcwd()


def _user_root():
    r = os.environ.get("CTX_USER_ROOT")
    if r:
        return os.path.abspath(r)
    return "/opt/user" if os.path.isdir("/opt/user") else None


class Store(object):
    def __init__(self, scope, root, home):
        self.scope = scope
        self.root = root
        self.home = home
        self.prefix = _PREFIX[scope]

    def connect(self):
        os.makedirs(self.home, exist_ok=True)
        conn = sqlite3.connect(os.path.join(self.home, "ctx.db"), timeout=30)
        conn.row_factory = sqlite3.Row
        conn.executescript(_SCHEMA)
        return conn


def _same_dir(a, b):
    """同一个目录（包括同一个宿主机目录分别 bind mount 到两个路径的情况）。"""
    if os.path.realpath(a) == os.path.realpath(b):
        return True
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def stores():
    """当前可用的库：{"session": Store, "user": Store}，两者是同一个目录时只返回 user。"""
    out = {}
    sr = _session_root()
    s_home = os.path.abspath(os.environ.get("CTX_HOME") or os.path.join(sr, ".context"))
    ur = _user_root()
    u_home = None
    if ur:
        u_home = os.path.abspath(os.environ.get("CTX_USER_HOME") or os.path.join(ur, ".context"))
    overridden = os.environ.get("CTX_HOME") or os.environ.get("CTX_USER_HOME")
    if u_home and (_same_dir(u_home, s_home) if overridden else _same_dir(ur, sr)):
        out["user"] = Store("user", ur, u_home)
        return out
    out["session"] = Store("session", sr, s_home)
    if u_home:
        out["user"] = Store("user", ur, u_home)
    return out


def _store(scope):
    st = stores()
    if scope in st:
        return st[scope]
    if scope == "session" and "user" in st:
        return st["user"]  # 没有对话目录时，对话级就是用户级
    if scope not in SCOPES:
        raise ValueError("scope 只能是 session 或 user")
    raise ValueError("用户长期空间不存在（%s），不能使用 user 级上下文" % (_user_root() or "/opt/user"))


def _scopes(scope):
    """scope 参数（session | user | all）→ 要访问的 Store 列表。"""
    st = stores()
    if scope in (None, "", "all"):
        return list(st.values())
    return [_store(scope)]


def _parse_id(ref):
    """"s12" / "u5" / "12" → (Store, 12)。不带前缀时按对话级处理。"""
    m = re.fullmatch(r"\s*#?([suSU]?)(\d+)\s*", str(ref))
    if not m:
        raise ValueError("id 格式不对：%s（应为 s12、u5 这样）" % ref)
    scope = {"s": "session", "u": "user", "": "session"}[m.group(1).lower()]
    return _store(scope), int(m.group(2))


def _split_ids(ids):
    if isinstance(ids, (list, tuple)):
        return [str(x) for x in ids]
    return [x for x in re.split(r"[,，\s]+", str(ids)) if x]


def _user(user=None):
    return (user if user is not None else os.environ.get("CTX_USER", "")).strip()


_SCHEMA = """
CREATE TABLE IF NOT EXISTS entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    content TEXT NOT NULL,
    tags TEXT NOT NULL DEFAULT '',
    importance INTEGER NOT NULL DEFAULT 3,
    pinned INTEGER NOT NULL DEFAULT 0,
    user TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    path TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active',
    superseded_by TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    expires_at REAL,
    hits INTEGER NOT NULL DEFAULT 0,
    last_hit REAL,
    hash TEXT NOT NULL,
    tf TEXT NOT NULL,
    dl REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_entries_status ON entries(status, kind);
CREATE INDEX IF NOT EXISTS idx_entries_path ON entries(path);
CREATE INDEX IF NOT EXISTS idx_entries_hash ON entries(hash);
CREATE TABLE IF NOT EXISTS files (
    path TEXT PRIMARY KEY,
    mtime REAL NOT NULL,
    size INTEGER NOT NULL,
    chunks INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def _meta_get(conn, key, default=None):
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return json.loads(row["value"]) if row else default


def _meta_set(conn, key, value):
    conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)", (key, json.dumps(value)))


def _tags(tags):
    if not tags:
        return []
    if isinstance(tags, str):
        tags = re.split(r"[,，\s]+", tags)
    return sorted({t.strip().lower() for t in tags if t and t.strip()})


def _ttl_seconds(ttl):
    if ttl in (None, "", 0):
        return None
    if isinstance(ttl, (int, float)):
        return float(ttl)
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([smhd]?)\s*", str(ttl).lower())
    if not m:
        raise ValueError("ttl 格式不对，用 30m / 2h / 1d 或秒数")
    return float(m.group(1)) * {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}[m.group(2)]


def _fmt_time(ts):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts)) if ts else ""


def _row_dict(store, row, with_content=True):
    d = {
        "id": store.prefix + str(row["id"]),
        "scope": store.scope,
        "kind": row["kind"],
        "tags": [t for t in row["tags"].split(",") if t],
        "importance": row["importance"],
        "pinned": bool(row["pinned"]),
        "user": row["user"],
        "source": row["source"],
        "status": row["status"],
        "created_at": _fmt_time(row["created_at"]),
        "updated_at": _fmt_time(row["updated_at"]),
    }
    if row["expires_at"]:
        d["expires_at"] = _fmt_time(row["expires_at"])
    if row["superseded_by"]:
        d["superseded_by"] = row["superseded_by"]
    if with_content:
        d["content"] = row["content"]
    return d


def _tf_fields(content, tags, source):
    tf = term_freq(content + " " + " ".join(tags) + " " + source)
    return json.dumps(tf, ensure_ascii=False), (sum(tf.values()) or 1.0)


def _insert(conn, kind, content, tags=(), importance=3, pinned=False, user="", source="", path="",
            expires_at=None, now=None):
    now = now or time.time()
    tf, dl = _tf_fields(content, tags, source)
    cur = conn.execute(
        "INSERT INTO entries(kind, content, tags, importance, pinned, user, source, path, status,"
        " created_at, updated_at, expires_at, hash, tf, dl) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (kind, content, ",".join(tags), importance, 1 if pinned else 0, user, source, path, ACTIVE,
         now, now, expires_at, _norm_hash(content), tf, dl))
    return cur.lastrowid


def _active_clause(now):
    return "status='active' AND (expires_at IS NULL OR expires_at > %f)" % now


def _get_row(store, conn, i):
    return conn.execute("SELECT * FROM entries WHERE id=?", (i,)).fetchone()


# ---------------------------------------------------------------------------
# 写入
# ---------------------------------------------------------------------------

def add(content, kind="note", tags=None, importance=3, pin=False, scope="session", user=None, source="",
        ttl=None, supersedes=None):
    """
    记录一条上下文。

    content     内容，写成脱离对话也能看懂的完整句子（"用户要求金额保留两位小数"，而不是"保留两位"）
    kind        preference | constraint | fact | decision | task | progress | note | turn | tool | summary
    scope       session（默认）：只在当前对话有效，存在 /opt/workspace/.context
                user：这个用户以后所有对话都会召回，存在 /opt/user/.context
    tags        标签，逗号分隔的字符串或列表，召回时也参与匹配
    importance  1-5，默认 3，越高召回越靠前
    pin         置顶：每次召回都会带上。user 级置顶会出现在这个用户的每一个对话里，慎用
    user        归属用户，默认取 CTX_USER
    source      来源说明，如 "用户第 3 轮"、"output/report.py"
    ttl         有效期，如 "30m" "2h" "1d"，过期后不再召回
    supersedes  取代的旧条目 id（如 "s3" "u5"，可以多个，可以跨 scope），旧条目不再召回

    内容和同一 scope 里已有的有效条目完全相同时不重复写入，合并标签、刷新时间后返回旧条目（deduplicated=true）。
    """
    content = (content or "").strip()
    if not content:
        raise ValueError("content 不能为空")
    if kind not in KINDS or kind == "file":
        raise ValueError("kind 只能是: " + ", ".join(k for k in KINDS if k != "file"))
    store = _store(scope or "session")
    importance = max(1, min(5, int(importance)))
    tags = _tags(tags)
    user = _user(user)
    now = time.time()
    ttl_s = _ttl_seconds(ttl)
    expires_at = now + ttl_s if ttl_s else None
    olds = [_parse_id(x) for x in _split_ids(supersedes or [])]
    for ost, oid in olds:
        conn = ost.connect()
        try:
            r = _get_row(ost, conn, oid)
            if not r or r["kind"] == "file":
                raise ValueError("supersedes 里的条目 %s%d 不存在" % (ost.prefix, oid))
        finally:
            conn.close()

    conn = store.connect()
    try:
        with conn:
            dup = conn.execute(
                "SELECT * FROM entries WHERE hash=? AND user=? AND kind!='file' AND " + _active_clause(now),
                (_norm_hash(content), user)).fetchone()
            if dup and not olds:
                merged = sorted(set(_tags(dup["tags"])) | set(tags))
                tf, dl = _tf_fields(dup["content"], merged, dup["source"])
                keep_exp = None if dup["expires_at"] is None or expires_at is None \
                    else max(dup["expires_at"], expires_at)
                conn.execute(
                    "UPDATE entries SET tags=?, importance=?, pinned=?, updated_at=?, expires_at=?, tf=?, dl=?"
                    " WHERE id=?",
                    (",".join(merged), max(dup["importance"], importance), 1 if (pin or dup["pinned"]) else 0,
                     now, keep_exp, tf, dl, dup["id"]))
                d = _row_dict(store, _get_row(store, conn, dup["id"]))
                d["deduplicated"] = True
                return d
            new_id = _insert(conn, kind, content, tags, importance, pin, user, source,
                             expires_at=expires_at, now=now)
            row = _get_row(store, conn, new_id)
    finally:
        conn.close()
    new_ref = store.prefix + str(new_id)
    for ost, oid in olds:
        c = ost.connect()
        try:
            with c:
                c.execute("UPDATE entries SET status='superseded', superseded_by=?, updated_at=? WHERE id=?",
                          (new_ref, now, oid))
        finally:
            c.close()
    return _row_dict(store, row)


def promote(ids, pin=None):
    """
    把对话级条目提升为用户级（以后所有对话都能召回）：在 user 库新建一条，原条目标记为被取代。
    用于用户说"以后都这样"、"记住这个"时。pin 不传时沿用原条目的置顶状态。
    """
    out = []
    for ref in _split_ids(ids):
        st, i = _parse_id(ref)
        if st.scope == "user":
            raise ValueError("%s 已经是用户级的" % ref)
        conn = st.connect()
        try:
            r = _get_row(st, conn, i)
        finally:
            conn.close()
        if not r or r["kind"] == "file":
            raise ValueError("条目 %s 不存在或是文件片段" % ref)
        out.append(add(r["content"], kind=r["kind"], tags=r["tags"], importance=r["importance"],
                       pin=bool(r["pinned"]) if pin is None else pin, scope="user", user=r["user"],
                       source=r["source"], supersedes=[st.prefix + str(i)]))
    return out


def update(id, content=None, kind=None, tags=None, add_tags=None, importance=None, pin=None, ttl=None,
           source=None):
    """修改条目。只改传了的字段；tags 整体替换，add_tags 追加；ttl 传 "0" 或 0 取消有效期。"""
    store, i = _parse_id(id)
    now = time.time()
    conn = store.connect()
    try:
        with conn:
            row = _get_row(store, conn, i)
            if not row:
                raise ValueError("条目 %s 不存在" % id)
            if row["kind"] == "file":
                raise ValueError("文件片段由 index 维护，不能修改")
            new_content = row["content"] if content is None else content.strip()
            if not new_content:
                raise ValueError("content 不能为空")
            new_kind = row["kind"] if kind is None else kind
            if new_kind not in KINDS or new_kind == "file":
                raise ValueError("kind 不合法")
            new_tags = _tags(row["tags"]) if tags is None else _tags(tags)
            if add_tags:
                new_tags = sorted(set(new_tags) | set(_tags(add_tags)))
            new_source = row["source"] if source is None else source
            new_imp = row["importance"] if importance is None else max(1, min(5, int(importance)))
            new_pin = row["pinned"] if pin is None else (1 if pin else 0)
            expires_at = row["expires_at"]
            if ttl is not None:
                s = _ttl_seconds(ttl)
                expires_at = now + s if s else None
            tf, dl = _tf_fields(new_content, new_tags, new_source)
            conn.execute(
                "UPDATE entries SET content=?, kind=?, tags=?, importance=?, pinned=?, source=?, expires_at=?,"
                " updated_at=?, hash=?, tf=?, dl=? WHERE id=?",
                (new_content, new_kind, ",".join(new_tags), new_imp, new_pin, new_source, expires_at, now,
                 _norm_hash(new_content), tf, dl, i))
            return _row_dict(store, _get_row(store, conn, i))
    finally:
        conn.close()


def _set_status(ids, status, hard=False):
    n = 0
    for ref in _split_ids(ids):
        st, i = _parse_id(ref)
        conn = st.connect()
        try:
            with conn:
                if hard:
                    n += conn.execute("DELETE FROM entries WHERE id=? AND kind!='file'", (i,)).rowcount
                elif status == ACTIVE:
                    n += conn.execute("UPDATE entries SET status='active', superseded_by=NULL, updated_at=?"
                                      " WHERE id=? AND kind!='file'", (time.time(), i)).rowcount
                else:
                    n += conn.execute("UPDATE entries SET status=?, updated_at=? WHERE id=? AND kind!='file'",
                                      (status, time.time(), i)).rowcount
        finally:
            conn.close()
    return n


def forget(ids, hard=False):
    """让条目不再被召回。默认软删除（status=forgotten，可用 restore 恢复）；hard=True 直接删除。"""
    return {"forgotten": _set_status(ids, "forgotten", hard), "hard": bool(hard)}


def restore(ids):
    """恢复被 forget / supersede / compact 的条目。"""
    return {"restored": _set_status(ids, ACTIVE)}


# ---------------------------------------------------------------------------
# 文件索引（每个库索引自己根目录下的文件）
# ---------------------------------------------------------------------------

def _toolkit_dir():
    return os.path.dirname(os.path.abspath(__file__))


def _skip_abs():
    s = {os.path.realpath(_toolkit_dir())}
    for st in stores().values():
        s.add(os.path.realpath(st.home))
    return s


def _iter_files(root_dir, paths):
    skip_abs = _skip_abs()
    count = 0
    for p in paths:
        ap = os.path.abspath(p if os.path.isabs(p) else os.path.join(root_dir, p))
        if os.path.isfile(ap):
            yield ap
            count += 1
            continue
        if not os.path.isdir(ap):
            continue
        for dirpath, dirnames, filenames in os.walk(ap):
            dirnames[:] = sorted(d for d in dirnames
                                 if d not in SKIP_DIRS and not d.startswith(".")
                                 and os.path.realpath(os.path.join(dirpath, d)) not in skip_abs)
            for fn in sorted(filenames):
                if fn.startswith("."):
                    continue
                yield os.path.join(dirpath, fn)
                count += 1
                if count >= MAX_FILES:
                    return


def _is_text_file(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in TEXT_EXTS:
        return True
    try:
        with open(path, "rb") as f:
            head = f.read(8192)
    except OSError:
        return False
    if b"\x00" in head:
        return False
    try:
        head.decode("utf-8")
        return True
    except UnicodeDecodeError:
        return False


def _extract(path, size):
    """返回 [(页号标签, 文本)] 或 None（不支持的文件）。"""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        if size > MAX_DOC_FILE:
            return None
        try:
            import pdfplumber
            with pdfplumber.open(path) as pdf:
                return [("p%d" % (i + 1), page.extract_text() or "") for i, page in enumerate(pdf.pages[:300])]
        except Exception:
            return None
    if ext == ".docx":
        if size > MAX_DOC_FILE:
            return None
        try:
            import docx
            d = docx.Document(path)
            return [("", "\n".join(p.text for p in d.paragraphs))]
        except Exception:
            return None
    if size > MAX_TEXT_FILE or not _is_text_file(path):
        return None
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return [("", f.read())]
    except OSError:
        return None


def _chunks(parts):
    """切成带位置的片段：文本按行（CHUNK_LINES 行 / CHUNK_CHARS 字符），PDF 按页再切。"""
    for label, text in parts:
        lines = text.splitlines()
        i = 0
        while i < len(lines):
            j, size = i, 0
            while j < len(lines) and j - i < CHUNK_LINES and (size < CHUNK_CHARS or j == i):
                size += len(lines[j]) + 1
                j += 1
            body = "\n".join(lines[i:j]).strip()
            if body:
                loc = "L%d-%d" % (i + 1, j)
                yield (label + ":" + loc if label else loc), body[:CHUNK_CHARS * 2]
            if j >= len(lines):
                break
            i = max(j - 3, i + 1)  # 3 行重叠，避免关键句被切断


def _index(store, conn, roots, now):
    root_dir = store.root
    seen = set()
    added = updated = removed = skipped = 0
    for ap in _iter_files(root_dir, roots):
        try:
            st = os.stat(ap)
        except OSError:
            continue
        rel = os.path.relpath(ap, root_dir)
        seen.add(rel)
        row = conn.execute("SELECT * FROM files WHERE path=?", (rel,)).fetchone()
        if row and row["mtime"] == st.st_mtime and row["size"] == st.st_size:
            continue
        parts = _extract(ap, st.st_size)
        conn.execute("DELETE FROM entries WHERE kind='file' AND path=?", (rel,))
        if parts is None:
            skipped += 1
            conn.execute("INSERT OR REPLACE INTO files(path, mtime, size, chunks) VALUES(?,?,?,0)",
                         (rel, st.st_mtime, st.st_size))
            continue
        n = 0
        for loc, body in _chunks(parts):
            _insert(conn, "file", body, (), 3, False, "", "%s:%s" % (rel, loc), rel, now=now)
            n += 1
        conn.execute("INSERT OR REPLACE INTO files(path, mtime, size, chunks) VALUES(?,?,?,?)",
                     (rel, st.st_mtime, st.st_size, n))
        if row:
            updated += 1
        else:
            added += 1
    root_rels = [os.path.relpath(os.path.abspath(p if os.path.isabs(p) else os.path.join(root_dir, p)), root_dir)
                 for p in roots]
    for row in conn.execute("SELECT path FROM files").fetchall():
        rel = row["path"]
        in_scope = any(r == "." or rel == r or rel.startswith(r.rstrip("/") + "/") for r in root_rels)
        if in_scope and rel not in seen and not os.path.exists(os.path.join(root_dir, rel)):
            conn.execute("DELETE FROM entries WHERE kind='file' AND path=?", (rel,))
            conn.execute("DELETE FROM files WHERE path=?", (rel,))
            removed += 1
    return {"added": added, "updated": updated, "removed": removed, "skipped": skipped}


def index(paths=None, scope="session"):
    """
    把文件切片建索引，之后 recall 能召回文件里的相关片段（带 路径:行号）。
    scope=session（默认）：paths 相对 /opt/workspace，默认 ["."]（整个对话目录）
    scope=user：paths 相对 /opt/user，比如 ["notes"]，适合长期的参考资料
    跳过隐藏目录、.context、工具自身、node_modules 等；支持 UTF-8 文本/代码、PDF、DOCX。
    增量：只处理新增或改动的文件，删除的文件自动移出索引。
    建过索引的目录会被记住，之后每次 recall 自动增量刷新。
    """
    if not paths:
        paths = ["."]
    if isinstance(paths, str):
        paths = [paths]
    store = _store(scope or "session")
    conn = store.connect()
    try:
        with conn:
            roots = _meta_get(conn, "index_roots", [])
            for p in paths:
                if p not in roots:
                    roots.append(p)
            _meta_set(conn, "index_roots", roots)
            res = _index(store, conn, paths, time.time())
            res["scope"] = store.scope
            res["files"] = conn.execute("SELECT COUNT(*) FROM files WHERE chunks>0").fetchone()[0]
            res["chunks"] = conn.execute("SELECT COUNT(*) FROM entries WHERE kind='file'").fetchone()[0]
            return res
    finally:
        conn.close()


def unindex(paths=None, scope="session"):
    """移除文件索引。paths 为空时移除该 scope 的全部，并停止 recall 时的自动刷新。"""
    store = _store(scope or "session")
    conn = store.connect()
    try:
        with conn:
            if not paths:
                conn.execute("DELETE FROM entries WHERE kind='file'")
                n = conn.execute("DELETE FROM files").rowcount
                _meta_set(conn, "index_roots", [])
                return {"removed_files": n}
            if isinstance(paths, str):
                paths = [paths]
            n = 0
            roots = _meta_get(conn, "index_roots", [])
            for p in paths:
                ap = os.path.abspath(p if os.path.isabs(p) else os.path.join(store.root, p))
                rel = os.path.relpath(ap, store.root)
                like = rel.rstrip("/") + "/%"
                conn.execute("DELETE FROM entries WHERE kind='file' AND (path=? OR path LIKE ?)", (rel, like))
                n += conn.execute("DELETE FROM files WHERE path=? OR path LIKE ?", (rel, like)).rowcount
                roots = [r for r in roots if r != p]
            _meta_set(conn, "index_roots", roots)
            return {"removed_files": n}
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 召回（两个库合在一起打分）
# ---------------------------------------------------------------------------

def _snippet(content, qterms, limit):
    if len(content) <= limit:
        return content
    limit = max(1, limit - 2)  # 给省略号留位置
    low = content.lower()
    pos = -1
    for t in sorted(qterms, key=len, reverse=True):
        pos = low.find(t)
        if pos >= 0:
            break
    start = 0 if pos < 0 else max(0, pos - limit // 3)
    end = min(len(content), start + limit)
    start = max(0, end - limit)
    s = content[start:end]
    return ("…" if start > 0 else "") + s + ("…" if end < len(content) else "")


def _filter(user, kinds, include_files):
    where, args = [], []
    if user:
        where.append("user IN ('', ?)")
        args.append(user)
    if kinds:
        where.append("kind IN (%s)" % ",".join("?" * len(kinds)))
        args.extend(kinds)
    if not include_files:
        where.append("kind!='file'")
    return where, args


def _load(scope, user, kinds, include_files, now, refresh=False):
    """从各个库读出有效条目：[(Store, row)]。"""
    where, args = _filter(user, kinds, include_files)
    sql = "SELECT * FROM entries WHERE " + " AND ".join([_active_clause(now)] + where)
    out = []
    for st in _scopes(scope):
        conn = st.connect()
        try:
            if refresh and include_files:
                roots = _meta_get(conn, "index_roots", [])
                if roots:
                    with conn:
                        _index(st, conn, roots, now)
            out.extend((st, r) for r in conn.execute(sql, args).fetchall())
        finally:
            conn.close()
    return out


def recall(query, k=8, kinds=None, tags=None, scope="all", user=None, max_chars=4000, include_pinned=True,
           include_files=True, refresh=True, min_coverage=MIN_COVERAGE):
    """
    按当前问题召回有用的上下文，默认同时查对话级和用户级，统一打分排序。

    query          当前问题/任务的关键词或原句
    k              最多返回几条（不含置顶）
    kinds          只召回这些类型，逗号分隔或列表
    tags           只召回带这些标签之一的条目（文件片段不受影响）
    scope          all（默认）| session | user
    user           当前用户，默认 CTX_USER；设置后只召回该用户和无归属的条目
    max_chars      返回内容的总字符预算
    include_pinned 是否带上置顶条目，默认是
    include_files  是否召回文件片段，默认是
    refresh        召回前是否增量刷新文件索引，默认是
    min_coverage   结果至少要覆盖多少比例的查询词（0-1）

    返回 {"pinned": [...], "results": [...], "omitted": n}，每条带 scope（session/user）；
    results 按相关度排序，带 score（0-1）和命中的关键词；不相关的不返回，宁缺毋滥。
    """
    now = time.time()
    user = _user(user)
    if isinstance(kinds, str):
        kinds = [x for x in re.split(r"[,，\s]+", kinds) if x]
    tag_filter = set(_tags(tags))
    qtf = term_freq(query or "")
    rows = _load(scope, user, kinds, include_files, now, refresh=refresh)

    pinned, cand = [], []
    for st, r in rows:
        if r["pinned"] and include_pinned:
            pinned.append((st, r))
        elif tag_filter and r["kind"] != "file" and not (tag_filter & set(r["tags"].split(","))):
            continue
        else:
            cand.append((st, r))

    results = []
    if qtf and cand:
        n = len(rows)
        avgdl = sum(r["dl"] for _, r in rows) / max(1, n)
        tfs = {(st.scope, r["id"]): json.loads(r["tf"]) for st, r in rows}
        units = query_units(query)
        terms = set(qtf)
        for key, full, part, _ in units:
            terms |= full | part | {key}
        df = Counter()
        for tf in tfs.values():
            for t in terms:
                if t in tf:
                    df[t] += 1
        idf = {t: math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5)) for t in terms}
        qweight = {t: idf[t] * min(qtf[t], 2.0) for t in qtf}
        # 整个上下文里都没出现过的词（如"统计""金额"这类泛化表述）无法区分条目，
        # 只按最大 idf 的 15% 计入分母，避免它们让真正相关的条目覆盖率不够
        unseen_w = 0.15 * math.log(1 + (n + 0.5) / 0.5)
        unit_w = [idf[key] if any(df[t] for t in (full | part | {key})) else unseen_w
                  for key, full, part, _ in units]
        total_w = sum(unit_w) or 1.0
        k1, b = 1.2, 0.75
        scored = []
        for st, r in cand:
            tf = tfs[(st.scope, r["id"])]
            bm, matched = 0.0, []
            for t, qw in qweight.items():
                f = tf.get(t)
                if not f:
                    continue
                bm += qw * f * (k1 + 1) / (f + k1 * (1 - b + b * r["dl"] / avgdl))
                matched.append(t)
            if not matched:
                continue
            cov_w = 0.0
            for (key, full, part, credit), w in zip(units, unit_w):
                if any(t in tf for t in full):
                    cov_w += w
                elif part:
                    cov_w += w * credit * sum(1 for t in part if t in tf) / len(part)
            cov = cov_w / total_w
            if cov < min_coverage:
                continue
            scored.append((st, r, bm, cov, matched))
        if scored:
            top_bm = max(s[2] for s in scored) or 1.0
            ranked = []
            for st, r, bm, cov, matched in scored:
                base = 0.6 * cov + 0.4 * (bm / top_bm)
                age_h = (now - r["updated_at"]) / 3600.0
                rec = 0.85 + 0.15 * math.exp(-age_h * math.log(2) / HALF_LIFE_H)
                imp = 0.8 + 0.1 * (r["importance"] - 1)
                kind_f = 0.95 if r["kind"] == "file" else 1.0
                ranked.append((base * rec * imp * kind_f, st, r, matched))
            ranked.sort(key=lambda x: -x[0])
            best = ranked[0][0]
            ranked = [x for x in ranked if x[0] >= best * REL_CUTOFF]
            # 去掉内容高度重复的结果（同一文件相邻的重叠片段、两个库里记了同一件事）
            kept_sets = []
            for item in ranked:
                s = set(tfs[(item[1].scope, item[2]["id"])].keys())
                if any(len(s & o) / max(1, len(s | o)) > 0.8 for o in kept_sets):
                    continue
                results.append(item)
                kept_sets.append(s)

    budget = max_chars
    out_pinned, out_results, omitted = [], [], 0
    qterms = [t for t in qtf if qtf[t] >= 1.0] or list(qtf)
    # 置顶：对话级在前（更具体），同级按重要度
    for st, r in sorted(pinned, key=lambda x: (x[0].scope != "session", -x[1]["importance"], x[1]["id"])):
        d = _row_dict(st, r, with_content=False)
        d["content"] = _snippet(r["content"], qterms, min(SNIPPET_CHARS, max(80, budget)))
        budget -= len(d["content"])
        out_pinned.append(d)
    hit = {}
    for score, st, r, matched in results:
        if len(out_results) >= k or budget < 80:
            omitted += 1
            continue
        d = _row_dict(st, r, with_content=False)
        d["score"] = round(min(1.0, score), 3)
        d["matched"] = sorted({t for t in matched if not (len(t) == 1 and _CJK_RE.match(t))} or set(matched))[:8]
        d["content"] = _snippet(r["content"], qterms, min(SNIPPET_CHARS, budget))
        budget -= len(d["content"])
        out_results.append(d)
        hit.setdefault(st.scope, (st, []))[1].append(r["id"])

    for st, ids in hit.values():
        conn = st.connect()
        try:
            with conn:
                conn.executemany("UPDATE entries SET hits=hits+1, last_hit=? WHERE id=?", [(now, i) for i in ids])
        finally:
            conn.close()
    return {"query": query, "user": user, "scopes": [s.scope for s in _scopes(scope)],
            "pinned": out_pinned, "results": out_results, "omitted": omitted}


# ---------------------------------------------------------------------------
# 浏览与维护
# ---------------------------------------------------------------------------

def get(ids):
    """按 id 取完整内容（不截断），逗号分隔可取多条，如 "s3,u5"。"""
    out = []
    for ref in _split_ids(ids):
        st, i = _parse_id(ref)
        conn = st.connect()
        try:
            r = _get_row(st, conn, i)
            if r:
                out.append(_row_dict(st, r))
        finally:
            conn.close()
    return out


def list_entries(kind=None, tag=None, scope="all", user=None, limit=30, status="active", include_files=False):
    """按时间倒序列出条目。scope: all | session | user；status: active | forgotten | superseded | archived | all。"""
    now = time.time()
    user = _user(user)
    where, args = [], []
    if status == "active":
        where.append(_active_clause(now))
    elif status != "all":
        where.append("status=?")
        args.append(status)
    if kind:
        kinds = [x for x in re.split(r"[,，\s]+", kind) if x] if isinstance(kind, str) else list(kind)
        where.append("kind IN (%s)" % ",".join("?" * len(kinds)))
        args.extend(kinds)
    elif not include_files:
        where.append("kind!='file'")
    if user:
        where.append("user IN ('', ?)")
        args.append(user)
    if tag:
        where.append("(',' || tags || ',') LIKE ?")
        args.append("%," + tag.strip().lower() + ",%")
    sql = "SELECT * FROM entries" + (" WHERE " + " AND ".join(where) if where else "")
    sql += " ORDER BY pinned DESC, updated_at DESC LIMIT ?"
    rows = []
    for st in _scopes(scope):
        conn = st.connect()
        try:
            rows.extend((st, r) for r in conn.execute(sql, args + [int(limit)]).fetchall())
        finally:
            conn.close()
    rows.sort(key=lambda x: (not x[1]["pinned"], -x[1]["updated_at"]))
    return [_row_dict(st, r) for st, r in rows[:int(limit)]]


def digest(scope="all", user=None, max_chars=3000, limit=30):
    """
    上下文概览（不需要 query）：置顶 → 约束/偏好 → 任务 → 最近的重要条目，两个库合在一起。
    用于对话开始时快速恢复状态，或者在 compact 前让模型写总结。
    """
    now = time.time()
    user = _user(user)
    rows = _load(scope, user, None, False, now)
    order = {"constraint": 0, "preference": 1, "task": 2, "decision": 3, "summary": 4, "progress": 5,
             "fact": 6, "tool": 7, "note": 8, "turn": 9}

    def key(x):
        r = x[1]
        age_h = (now - r["updated_at"]) / 3600.0
        return (0 if r["pinned"] else 1, -(r["importance"] + 2 * math.exp(-age_h / HALF_LIFE_H)),
                order.get(r["kind"], 9))

    out, budget = [], max_chars
    for st, r in sorted(rows, key=key):
        if budget < 60 or len(out) >= limit:
            break
        d = _row_dict(st, r, with_content=False)
        d["content"] = r["content"] if len(r["content"]) <= 300 else r["content"][:300] + "…"
        budget -= len(d["content"])
        out.append(d)
    by_scope = Counter(st.scope for st, _ in rows)
    return {"user": user, "total_active": len(rows), "by_scope": dict(by_scope), "entries": out}


def compact(keep=200, scope="session", user=None):
    """
    控制某个库的条目数量：有效条目（不含置顶和文件片段）超过 keep 条时，把价值最低的归档（status=archived），
    归档的不再召回，可用 restore 恢复。价值 = 重要度 + 被召回次数 + 新近程度。
    建议先 digest，把旧内容写成 kind=summary 的总结（用 supersedes 取代旧条目），再 compact。
    """
    now = time.time()
    user = _user(user)
    store = _store(scope or "session")
    where, args = _filter(user, None, False)
    where.append("pinned=0")
    sql = "SELECT * FROM entries WHERE " + " AND ".join([_active_clause(now)] + where)
    conn = store.connect()
    try:
        with conn:
            conn.execute("UPDATE entries SET status='archived' WHERE status='active' AND expires_at IS NOT NULL"
                         " AND expires_at <= ?", (now,))
            rows = conn.execute(sql, args).fetchall()
            if len(rows) <= keep:
                return {"scope": store.scope, "archived": 0, "active": len(rows)}

            def value(r):
                age_h = (now - r["updated_at"]) / 3600.0
                return r["importance"] + min(r["hits"], 5) * 0.4 + 2 * math.exp(-age_h / HALF_LIFE_H)

            victims = sorted(rows, key=value)[:len(rows) - keep]
            conn.executemany("UPDATE entries SET status='archived', updated_at=? WHERE id=?",
                             [(now, r["id"]) for r in victims])
            return {"scope": store.scope, "archived": len(victims), "active": keep,
                    "archived_ids": [store.prefix + str(r["id"]) for r in victims]}
    finally:
        conn.close()


def stats():
    """统计：每个库的位置、各类型/各状态的条目数、索引的文件数。"""
    now = time.time()
    out = {"version": __version__}
    for st in stores().values():
        conn = st.connect()
        try:
            out[st.scope] = {
                "root": st.root,
                "home": st.home,
                "active_by_kind": {r[0]: r[1] for r in conn.execute(
                    "SELECT kind, COUNT(*) FROM entries WHERE " + _active_clause(now) + " GROUP BY kind")},
                "by_status": {r[0]: r[1] for r in conn.execute(
                    "SELECT status, COUNT(*) FROM entries GROUP BY status")},
                "indexed_files": conn.execute("SELECT COUNT(*) FROM files WHERE chunks>0").fetchone()[0],
                "index_roots": _meta_get(conn, "index_roots", []),
            }
        finally:
            conn.close()
    if "session" not in out:
        out["note"] = "对话目录和用户目录是同一个（没有传 session），所有上下文都是用户级的"
    return out


def export(fmt="md", scope="all", include_files=False):
    """导出有效条目：fmt=md 给人看，fmt=json 给程序用。"""
    rows = list_entries(scope=scope, limit=100000, include_files=include_files)
    if fmt == "json":
        return rows
    titles = {"user": "用户级（所有对话共享）", "session": "对话级（只在当前对话）"}
    lines = ["# 上下文", ""]
    for sc in ("user", "session"):
        part = [d for d in rows if d["scope"] == sc]
        if not part:
            continue
        lines += ["## " + titles[sc], ""]
        for kind in KINDS:
            items = [d for d in part if d["kind"] == kind]
            if not items:
                continue
            lines.append("### %s（%s）" % (kind, KINDS[kind]))
            for d in items:
                flag = " 📌" if d["pinned"] else ""
                tags = " `%s`" % ",".join(d["tags"]) if d["tags"] else ""
                lines.append("- [%s]%s %s%s" % (d["id"], flag, d["content"].replace("\n", " "), tags))
            lines.append("")
    return "\n".join(lines)


def reset(scope="session", confirm=False):
    """清空一个库的全部上下文（含文件索引），不可恢复。必须 confirm=True；scope 必须明确是 session 或 user。"""
    if scope not in SCOPES:
        raise ValueError("reset 必须指定 scope=session 或 scope=user")
    if not confirm:
        raise ValueError("reset 会清空 %s 级的全部上下文且不可恢复，确认后传 confirm=True（命令行 --yes）" % scope)
    store = _store(scope)
    path = os.path.join(store.home, "ctx.db")
    for suffix in ("", "-journal", "-wal", "-shm"):
        if os.path.exists(path + suffix):
            os.remove(path + suffix)
    return {"reset": store.scope}


# ---------------------------------------------------------------------------
# 技能
# ---------------------------------------------------------------------------
# 技能是一个目录，里面的 SKILL.md 开头有 frontmatter（name、description），正文写怎么用。两个来源：
#   内置  $CTX_SKILLS_DIR（默认 /opt/skills）    镜像自带，只读
#   用户  $CTX_USER_ROOT/skills（/opt/user/skills）  模型给这个用户沉淀的，同名时覆盖内置
# 每次现读 SKILL.md，不建索引：技能只有几十个，读一遍很快，而且永远和文件一致。
# frontmatter 可以有 related：做这类任务时常要配合的其他技能（逗号分隔的技能名）。模型搜技能用的是用户原话里的词，
# 搜不到"做 PPT 还要用的图表、配色技能"，所以由写技能的人在这里声明，搜索结果里列出来；
# 怎么配合写在正文里（--check 要求 related 里的每个名字正文都提到、而且技能确实存在）。

SKILL_FILE = "SKILL.md"
SKILL_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
SKILL_DESC_MAX = 400
SKILL_REL_CUTOFF = 0.25   # 低于最高分这个比例的搜索结果丢弃
SKILL_RELATED_SPLIT = re.compile(r"[\s,，、;；]+")


def _builtin_skills_dir():
    return os.path.abspath(os.environ.get("CTX_SKILLS_DIR") or "/opt/skills")


def _user_skills_dir():
    r = _user_root()
    return os.path.join(r, "skills") if r else None


def parse_skill_md(text):
    """解析 SKILL.md：返回 (frontmatter 字典, 正文)。没有 frontmatter 时字典为空。

    只支持简单的 key: value，值可以加引号；缩进的续行拼接到上一个 key 的值后面（YAML 的折叠写法）。
    """
    lines = (text or "").lstrip("﻿").splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text or ""
    meta, key = {}, None
    for i in range(1, len(lines)):
        line = lines[i]
        if line.strip() == "---":
            return meta, "\n".join(lines[i + 1:])
        m = re.match(r"^([A-Za-z_][\w-]*)\s*:\s*(.*)$", line)
        if m and not line[:1].isspace():
            key, val = m.group(1).lower(), m.group(2).strip()
            if val in (">", "|", ">-", "|-"):
                val = ""
            meta[key] = val
        elif key and line.strip():
            meta[key] = (meta[key] + " " + line.strip()).strip()
    return {}, text  # 没有结束的 ---，当作没有 frontmatter


def _unquote(v):
    v = (v or "").strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        v = v[1:-1]
    return v.strip()


def _read_skill(d, source):
    name = os.path.basename(d.rstrip("/"))
    info = {"name": name, "description": "", "source": source, "dir": d,
            "skill_md": os.path.join(d, SKILL_FILE), "problems": [], "body": "", "related": []}
    try:
        with open(info["skill_md"], "r", encoding="utf-8", errors="replace") as f:
            text = f.read(256 * 1024)
    except OSError:
        info["problems"].append("缺少 %s" % SKILL_FILE)
        return info
    meta, body = parse_skill_md(text)
    info["body"] = body
    declared = _unquote(meta.get("name"))
    desc = _unquote(meta.get("description"))
    if not meta:
        info["problems"].append("%s 开头没有 frontmatter（--- name / description ---）" % SKILL_FILE)
    else:
        if not declared:
            info["problems"].append("frontmatter 缺少 name")
        elif declared != name:
            info["problems"].append("frontmatter 的 name（%s）和目录名不一致" % declared)
        if not desc:
            info["problems"].append("frontmatter 缺少 description")
    if not SKILL_NAME_RE.match(name):
        info["problems"].append("目录名要用小写字母、数字和短横线")
    related = [r for r in SKILL_RELATED_SPLIT.split(_unquote(meta.get("related")).strip("[]")) if r]
    for r in related:
        if r == name:
            info["problems"].append("related 里写了自己")
        elif not SKILL_NAME_RE.match(r):
            info["problems"].append("related 里的「%s」不是技能名（用逗号分隔技能目录名）" % r)
    info["related"] = list(dict.fromkeys(r for r in related if r != name and SKILL_NAME_RE.match(r)))
    # 显示时截断，搜索打分用完整描述（官方技能的英文描述很长，截掉的部分也要能搜到）
    info["description_full"] = desc
    info["description"] = desc if len(desc) <= SKILL_DESC_MAX else desc[:SKILL_DESC_MAX - 1] + "…"
    return info


def _scan_skills(root, source):
    if not root or not os.path.isdir(root):
        return []
    out = []
    for n in sorted(os.listdir(root)):
        d = os.path.join(root, n)
        if n.startswith(".") or n in SKIP_DIRS or not os.path.isdir(d):
            continue
        out.append(_read_skill(d, source))
    return out


def _all_skills(source="all"):
    """内置和用户技能合在一起；同名时用户的覆盖内置的（标 overrides）。
    source=builtin / user 时只返回这一个来源的全部技能（builtin 包括被用户覆盖的）。"""
    builtin = _scan_skills(_builtin_skills_dir(), "builtin")
    user = _scan_skills(_user_skills_dir(), "user")
    builtin_names = {s["name"] for s in builtin}
    for s in user:
        s["overrides"] = s["name"] in builtin_names
    if source == "builtin":
        return builtin
    if source == "user":
        return user
    user_names = {s["name"] for s in user}
    return [s for s in builtin if s["name"] not in user_names] + user


def _skill_tf(s):
    """名字和描述比正文重要：名字 ×3、描述 ×2、正文 ×1。"""
    tf = Counter()
    for text, w in ((s["name"] + " " + s["name"].replace("-", " "), 3.0), (s["description_full"], 2.0),
                    (s["body"], 1.0)):
        for tok, v in term_freq(text).items():
            tf[tok] += v * w
    return tf


def skills(search=None, k=5, source="all"):
    """
    列出或搜索技能（内置 /opt/skills + 用户 /opt/user/skills）。

    search  关键词，空格分隔，越多越好（同义词、中英文都写上，如"表格 Excel xlsx 分析 结构"）。
            任意一个词命中就算，按 BM25 打分（名字、描述权重高于正文），返回最相关的 k 个。
            不传时列出全部技能。
    source  all（默认）| builtin | user

    返回 {"skills": [{name, description, source, dir, skill_md, overrides, problems, score?, matched?}],
          "builtin_dir", "user_dir", "total"}
    """
    items = _all_skills(source)
    total = len(items)
    if search and search.strip():
        qtf = term_freq(search)
        tfs = [_skill_tf(s) for s in items]
        n = len(items)
        avgdl = sum(sum(tf.values()) for tf in tfs) / max(1, n)
        k1, b = 1.2, 0.75
        ranked = []
        for s, tf in zip(items, tfs):
            dl = sum(tf.values())
            bm, matched = 0.0, []
            for t, qw in qtf.items():
                f = tf.get(t)
                if not f:
                    continue
                df = sum(1 for o in tfs if t in o)
                idf = math.log(1 + (n - df + 0.5) / (df + 0.5))
                bm += idf * min(qw, 2.0) * f * (k1 + 1) / (f + k1 * (1 - b + b * dl / max(avgdl, 1e-9)))
                matched.append(t)
            # 只命中单个汉字（"表""数"）不算相关，至少要命中一个词或中文二元组
            if not any(not (len(t) == 1 and _CJK_RE.match(t)) for t in matched):
                continue
            ranked.append((bm, s, matched))
        ranked.sort(key=lambda x: -x[0])
        if ranked:
            best = ranked[0][0] or 1.0
            ranked = [x for x in ranked if x[0] >= best * SKILL_REL_CUTOFF][:max(1, k)]
        out = []
        for bm, s, matched in ranked:
            s = dict(s, score=round(bm / (ranked[0][0] or 1.0), 3),
                     matched=sorted({t for t in matched if not (len(t) == 1 and _CJK_RE.match(t))})[:8])
            out.append(s)
        items = out
    # related 只留实际存在的技能（用户技能可以引用内置技能），找不到的不列
    known = {s["name"] for s in _all_skills("all")} if any(s["related"] for s in items) else set()
    for s in items:
        s.pop("body", None)
        s.pop("description_full", None)
        s.setdefault("overrides", False)
        s["related"] = [r for r in s["related"] if r in known]
    return {"query": search or None, "skills": items, "total": total,
            "builtin_dir": _builtin_skills_dir(), "user_dir": _user_skills_dir()}


def check_skills(root=None):
    """严格检查一个技能目录（默认内置目录），返回 [(技能名, 问题)]。构建镜像时用。
    除了 frontmatter，还查 related：每个名字都要是这个目录里的技能，并且正文里提到它（写了怎么配合）。"""
    items = _scan_skills(root or _builtin_skills_dir(), "builtin")
    names = {s["name"] for s in items}
    out = []
    for s in items:
        out += [(s["name"], p) for p in s["problems"]]
        for r in s["related"]:
            if r not in names:
                out.append((s["name"], "related 里的「%s」不是这个目录里的技能" % r))
            elif not re.search(r"(?<![A-Za-z0-9_-])%s(?![A-Za-z0-9_-])" % re.escape(r), s["body"]):
                out.append((s["name"], "related 里有「%s」，但正文没提到它：要写清楚什么时候用、产出怎么接进来" % r))
    return out


_SKILL_SOURCE = {"builtin": "内置", "user": "用户"}


def _fmt_skill(s, show_score=False):
    head = "- %s" % s["name"]
    tags = []
    if show_score:
        tags.append(_SKILL_SOURCE[s["source"]])
    if s.get("overrides"):
        tags.append("覆盖了同名内置技能")
    if tags:
        head += "（%s）" % "，".join(tags)
    head += "：" + (s["description"] or "（没有描述）")
    lines = [head, "  " + s["skill_md"]]
    if s.get("related"):
        lines.append("  常配合：%s（哪一步用、产出怎么接，见上面这个 SKILL.md 里的说明；用到哪个再读哪个）" % "、".join(s["related"]))
    if s.get("problems"):
        lines.append("  ⚠ " + "；".join(s["problems"]))
    return "\n".join(lines)


def _skills_text(res):
    if res["query"]:
        if not res["skills"]:
            return ("（没有找到和「%s」相关的技能，共 %d 个技能。可以换几个同义词再搜，或 ctx skills 看全部）"
                    % (res["query"], res["total"]))
        return "\n".join(["和「%s」相关的技能（先读 SKILL.md 再按步骤做）：" % res["query"]] +
                         [_fmt_skill(s, show_score=True) for s in res["skills"]])
    if not res["skills"]:
        return "（还没有技能）"
    out = []
    builtin = [s for s in res["skills"] if s["source"] == "builtin"]
    user = [s for s in res["skills"] if s["source"] == "user"]
    if builtin:
        out.append("内置技能 %s（只读，要定制先复制到用户技能目录）：" % res["builtin_dir"])
        out += [_fmt_skill(s) for s in builtin]
    if user:
        out.append("用户技能 %s：" % res["user_dir"])
        out += [_fmt_skill(s) for s in user]
    return "\n".join(out)


# ---------------------------------------------------------------------------
# 命令行
# ---------------------------------------------------------------------------

# ---------- 命令日志（只读） ----------
# 沙箱服务在每次 run_command / 文件操作前后自动追加 $CTX_JOURNAL（服务端 journal.go，只读挂载在 /opt/journal），
# 模型和 ctx 都不写这个文件。agent 异常退出、没来得及记 ctx 时，用它恢复"上次实际做到了哪一步"。

_FILE_EVENTS = {"file_write": "写文件", "file_edit": "编辑", "file_delete": "删除", "file_read": "读取"}


def _journal_path():
    p = os.environ.get("CTX_JOURNAL")
    return os.path.abspath(p) if p else os.path.join(_session_root(), ".journal.jsonl")


def _journal_items():
    """读日志，exec_start / exec_end 按 id 合并成一条；按开始顺序编号（#1 起）。"""
    path = _journal_path()
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            lines = fh.readlines()
    except (IOError, OSError):
        return path, []
    items, execs = [], {}
    for line in lines:
        try:
            e = json.loads(line)
        except ValueError:
            continue  # 轮转或写到一半的行
        if not isinstance(e, dict):
            continue
        ev = e.get("event")
        if ev == "exec_start":
            it = {"type": "exec", "id": e.get("id", ""), "ts": e.get("ts", ""), "language": e.get("language", ""),
                  "code": e.get("code", ""), "code_truncated": bool(e.get("code_truncated")),
                  "timeout": e.get("timeout"), "finished": False}
            execs[it["id"]] = it
            items.append(it)
        elif ev == "exec_end":
            it = execs.get(e.get("id", ""))
            if it is None:  # 开始记录被轮转掉了
                continue
            it["finished"] = True
            for k in ("exit_code", "timed_out", "duration_ms", "stdout", "stderr", "output_truncated",
                      "blocked", "error"):
                if k in e:
                    it[k] = e[k]
        elif ev in _FILE_EVENTS:
            it = {"type": ev, "id": e.get("id", ""), "ts": e.get("ts", ""), "path": e.get("path", "")}
            for k in ("size", "replacements", "lines"):
                if k in e:
                    it[k] = e[k]
            items.append(it)
    for i, it in enumerate(items):
        it["n"] = i + 1
    # 最后一条没有结束记录的命令可能正在执行（通常就是调用 ctx journal 的这条）
    for it in reversed(items):
        if it["type"] == "exec":
            if not it["finished"]:
                it["running"] = True
            break
    return path, items


def _exec_failed(it):
    return it["type"] == "exec" and not it.get("running") and (
        not it["finished"] or it.get("error") or it.get("timed_out") or it.get("exit_code", 0) != 0)


def journal(n=20, failed=False, execs_only=False, ref=None):
    """查看命令日志。ref 为编号（#12 / 12）或日志里的 id 时返回那一条的完整记录。"""
    path, items = _journal_items()
    if ref is not None:
        r = str(ref).lstrip("#")
        hit = [it for it in items if str(it["n"]) == r or it["id"] == r]
        if not hit:
            raise ValueError("命令日志里没有 %s" % ref)
        return {"path": path, "total": len(items), "items": hit}
    sel = items
    if execs_only or failed:
        sel = [it for it in sel if it["type"] == "exec"]
    if failed:
        sel = [it for it in sel if _exec_failed(it)]
    if n and n > 0:
        sel = sel[-n:]
    return {"path": path, "total": len(items), "items": sel}


def _fmt_journal_time(ts):
    # 2026-12-09T10:21:33.123Z → 12-09 10:21:33（UTC）
    return ts[5:19].replace("T", " ") if len(ts) >= 19 else ts


def _fmt_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return ("%d%s" if unit == "B" else "%.1f%s") % (n, unit)
        n /= 1024.0


def _exec_status(it):
    if it.get("running"):
        return "执行中"
    if not it["finished"]:
        return "未完成"
    if it.get("error"):
        return "出错"
    if it.get("timed_out"):
        return "超时"
    s = "exit=%s" % it.get("exit_code", "?")
    if it.get("duration_ms") is not None:
        s += " %.1fs" % (it["duration_ms"] / 1000.0)
    return s


def _fmt_journal_line(it):
    head = "#%d %s " % (it["n"], _fmt_journal_time(it["ts"]))
    if it["type"] != "exec":
        s = head + "%s %s" % (_FILE_EVENTS[it["type"]], it["path"])
        if "size" in it:
            s += " (%s)" % _fmt_size(it["size"])
        if "replacements" in it:
            s += " (%d 处)" % it["replacements"]
        if "lines" in it:
            s += " 行 %s" % it["lines"]
        return s
    code = it["code"].strip("\n")
    first = code.split("\n", 1)[0]
    if len(first) > 120:
        first = first[:120] + "…"
    more = code.count("\n")
    if more:
        first += "  …(+%d 行)" % more
    s = head + "%s [%s] %s" % (it["language"], _exec_status(it), first)
    if it.get("blocked"):
        s += "  被拦截: " + ",".join(it["blocked"])
    return s


def _fmt_journal_detail(it):
    out = [_fmt_journal_line(it), "id: %s" % it["id"]]
    if it["type"] != "exec":
        return "\n".join(out)
    out.append("--- 命令%s ---" % ("（只记录了开头）" if it.get("code_truncated") else ""))
    out.append(it["code"].rstrip("\n"))
    for k, label in (("stdout", "stdout"), ("stderr", "stderr")):
        if it.get(k):
            out.append("--- %s%s ---" % (label, "（只保留结尾）" if it.get("output_truncated") else ""))
            out.append(it[k].rstrip("\n"))
    if it.get("error"):
        out.append("--- 错误 ---")
        out.append(it["error"])
    if not it["finished"] and not it.get("running"):
        out.append("（没有结束记录：执行中服务重启、容器被重置或 agent 中断，结果未知，需要时重新检查或重跑）")
    return "\n".join(out)


def _fmt_entry(d, show_score=False):
    head = "#%s %s" % (d["id"], d["kind"])
    if d.get("scope") == "user":
        head += " 用户级"
    if d.get("pinned"):
        head += " 📌"
    if d.get("importance", 3) != 3 and d.get("kind") != "file":
        head += " imp=%d" % d["importance"]
    if show_score and "score" in d:
        head += " score=%.2f" % d["score"]
    if d.get("source"):
        head += " @" + d["source"]
    if d.get("tags"):
        head += " [" + ",".join(d["tags"]) + "]"
    if d.get("status") and d["status"] != ACTIVE:
        head += " (" + d["status"] + (" by #%s" % d["superseded_by"] if d.get("superseded_by") else "") + ")"
    body = d.get("content", "")
    if "\n" in body:
        body = "\n    " + body.replace("\n", "\n    ")
    else:
        body = " " + body
    return head + " |" + body


def _print_recall(res):
    if not res["pinned"] and not res["results"]:
        print("（没有相关的上下文）")
        return
    if res["pinned"]:
        print("== 置顶（必须遵守）==")
        for d in res["pinned"]:
            print(_fmt_entry(d))
    print("== 相关上下文 ==")
    if res["results"]:
        for d in res["results"]:
            print(_fmt_entry(d, show_score=True))
    else:
        print("（没有与问题相关的条目）")
    if res["omitted"]:
        print("（还有 %d 条相关度较低或超出字数预算，未显示；需要时加大 -k 或 --max-chars）" % res["omitted"])


def _content_arg(v):
    if v == "-" or v is None:
        return sys.stdin.read()
    return v


def main(argv=None):
    p = argparse.ArgumentParser(prog="ctx", description="上下文工具：对话级（/opt/workspace）+ 用户级（/opt/user）")
    p.add_argument("--json", action="store_true", help="输出 JSON")
    p.add_argument("--user", default=None, help="当前用户，默认取 CTX_USER")
    sub = p.add_subparsers(dest="cmd", required=True)
    scope_all = dict(default="all", choices=["all", "session", "user"])
    scope_one = dict(default="session", choices=["session", "user"])

    a = sub.add_parser("add", help="记录一条上下文")
    a.add_argument("content", nargs="?", default="-", help="内容；省略或 - 时从标准输入读")
    a.add_argument("-k", "--kind", default="note", choices=[x for x in KINDS if x != "file"])
    a.add_argument("--scope", help="session：只在当前对话（默认）；user：这个用户的所有对话", **scope_one)
    a.add_argument("-t", "--tags", default="")
    a.add_argument("-i", "--importance", type=int, default=3)
    a.add_argument("--pin", action="store_true")
    a.add_argument("-s", "--source", default="")
    a.add_argument("--ttl", default=None)
    a.add_argument("--supersedes", default=None, help="取代的旧条目 id，如 s3,u5")

    pr = sub.add_parser("promote", help="把对话级条目提升为用户级")
    pr.add_argument("ids")
    pr.add_argument("--pin", dest="pin", action="store_true", default=None)
    pr.add_argument("--unpin", dest="pin", action="store_false")

    r = sub.add_parser("recall", help="按问题召回相关上下文")
    r.add_argument("query")
    r.add_argument("-k", type=int, default=8)
    r.add_argument("--scope", **scope_all)
    r.add_argument("--kinds", default=None)
    r.add_argument("--tags", default=None)
    r.add_argument("--max-chars", type=int, default=4000)
    r.add_argument("--no-pinned", action="store_true")
    r.add_argument("--no-files", action="store_true")
    r.add_argument("--no-refresh", action="store_true")
    r.add_argument("--min-coverage", type=float, default=MIN_COVERAGE)

    g = sub.add_parser("get", help="按 id 查看完整内容")
    g.add_argument("ids")

    ls = sub.add_parser("list", help="列出条目")
    ls.add_argument("--scope", **scope_all)
    ls.add_argument("--kind", default=None)
    ls.add_argument("--tag", default=None)
    ls.add_argument("--status", default="active", choices=["active", "forgotten", "superseded", "archived", "all"])
    ls.add_argument("-n", "--limit", type=int, default=30)
    ls.add_argument("--files", action="store_true", help="包含文件片段")

    u = sub.add_parser("update", help="修改条目")
    u.add_argument("id")
    u.add_argument("--content", default=None, help="新内容；- 从标准输入读")
    u.add_argument("--kind", default=None)
    u.add_argument("--tags", default=None)
    u.add_argument("--add-tags", default=None)
    u.add_argument("-i", "--importance", type=int, default=None)
    u.add_argument("--pin", dest="pin", action="store_true", default=None)
    u.add_argument("--unpin", dest="pin", action="store_false")
    u.add_argument("--ttl", default=None)
    u.add_argument("-s", "--source", default=None)

    f = sub.add_parser("forget", help="让条目不再被召回")
    f.add_argument("ids")
    f.add_argument("--hard", action="store_true", help="直接删除，不可恢复")

    rs = sub.add_parser("restore", help="恢复被 forget/supersede/compact 的条目")
    rs.add_argument("ids")

    ix = sub.add_parser("index", help="为文件建立索引")
    ix.add_argument("paths", nargs="*")
    ix.add_argument("--scope", **scope_one)

    ux = sub.add_parser("unindex", help="移除文件索引")
    ux.add_argument("paths", nargs="*")
    ux.add_argument("--scope", **scope_one)

    dg = sub.add_parser("digest", help="上下文概览")
    dg.add_argument("--scope", **scope_all)
    dg.add_argument("--max-chars", type=int, default=3000)
    dg.add_argument("-n", "--limit", type=int, default=30)

    cp = sub.add_parser("compact", help="归档低价值条目")
    cp.add_argument("--scope", **scope_one)
    cp.add_argument("--keep", type=int, default=200)

    sub.add_parser("stats", help="统计")

    ex = sub.add_parser("export", help="导出")
    ex.add_argument("--scope", **scope_all)
    ex.add_argument("--format", default="md", choices=["md", "json"])
    ex.add_argument("--files", action="store_true")

    rt = sub.add_parser("reset", help="清空一个级别的全部上下文")
    rt.add_argument("--scope", required=True, choices=["session", "user"])
    rt.add_argument("--yes", action="store_true")

    sub.add_parser("kinds", help="列出可用的类型")

    sk = sub.add_parser("skills", help="列出或搜索技能（内置 /opt/skills + 用户 /opt/user/skills）")
    sk.add_argument("query", nargs="?", default=None, help="同 --search")
    sk.add_argument("-s", "--search", default=None,
                    help="关键词，空格分隔，同义词和中英文都写上（如 \"表格 Excel xlsx 分析\"）；不传时列出全部")
    sk.add_argument("-k", type=int, default=5, help="搜索时最多返回几个，默认 5")
    sk.add_argument("--source", default="all", choices=["all", "builtin", "user"])
    sk.add_argument("--check", nargs="?", const="", default=None, metavar="DIR",
                    help="严格检查技能目录（默认内置目录）的 SKILL.md，有问题时退出码为 1；构建镜像时用")

    jn = sub.add_parser("journal", help="查看命令日志（沙箱自动记录的每条命令和文件操作，只读）")
    jn.add_argument("ref", nargs="?", default=None, help="编号（如 12）或 id：看这一条的完整命令和输出")
    jn.add_argument("-n", "--tail", type=int, default=20, help="显示最近几条，默认 20；0 表示全部")
    jn.add_argument("--failed", action="store_true", help="只看失败、超时、出错和没有结束记录的命令")
    jn.add_argument("--execs", action="store_true", help="只看命令，不看文件操作")

    args = p.parse_args(argv)
    try:
        if args.cmd == "add":
            res = add(_content_arg(args.content), kind=args.kind, tags=args.tags, importance=args.importance,
                      pin=args.pin, scope=args.scope, user=args.user, source=args.source, ttl=args.ttl,
                      supersedes=args.supersedes)
            text = ("已存在相同条目，已合并: " if res.get("deduplicated") else "已记录: ") + _fmt_entry(res)
        elif args.cmd == "promote":
            res = promote(args.ids, pin=args.pin)
            text = "\n".join("已提升为用户级: " + _fmt_entry(d) for d in res)
        elif args.cmd == "recall":
            res = recall(args.query, k=args.k, kinds=args.kinds, tags=args.tags, scope=args.scope, user=args.user,
                         max_chars=args.max_chars, include_pinned=not args.no_pinned,
                         include_files=not args.no_files, refresh=not args.no_refresh,
                         min_coverage=args.min_coverage)
            if not args.json:
                _print_recall(res)
                return 0
            text = None
        elif args.cmd == "get":
            res = get(args.ids)
            text = "\n".join(_fmt_entry(d) for d in res) or "（没有找到）"
        elif args.cmd == "list":
            res = list_entries(kind=args.kind, tag=args.tag, scope=args.scope, user=args.user, limit=args.limit,
                               status=args.status, include_files=args.files)
            text = "\n".join(_fmt_entry(dict(d, content=d["content"] if len(d["content"]) <= 200
                                              else d["content"][:200] + "…")) for d in res) or "（空）"
        elif args.cmd == "update":
            content = _content_arg(args.content) if args.content == "-" else args.content
            res = update(args.id, content=content, kind=args.kind, tags=args.tags, add_tags=args.add_tags,
                         importance=args.importance, pin=args.pin, ttl=args.ttl, source=args.source)
            text = "已修改: " + _fmt_entry(res)
        elif args.cmd == "forget":
            res = forget(args.ids, hard=args.hard)
            text = "已%s %d 条" % ("删除" if args.hard else "遗忘", res["forgotten"])
        elif args.cmd == "restore":
            res = restore(args.ids)
            text = "已恢复 %d 条" % res["restored"]
        elif args.cmd == "index":
            res = index(args.paths or None, scope=args.scope)
            text = "索引完成（%(scope)s）：新增 %(added)d，更新 %(updated)d，移除 %(removed)d，跳过 %(skipped)d；" \
                   "共 %(files)d 个文件 %(chunks)d 个片段" % res
        elif args.cmd == "unindex":
            res = unindex(args.paths or None, scope=args.scope)
            text = "已移除 %d 个文件的索引" % res["removed_files"]
        elif args.cmd == "digest":
            res = digest(scope=args.scope, user=args.user, max_chars=args.max_chars, limit=args.limit)
            counts = "，".join("%s %d 条" % ({"user": "用户级", "session": "对话级"}[k], v)
                              for k, v in sorted(res["by_scope"].items()))
            text = ("共 %d 条有效上下文（%s），显示 %d 条\n" % (res["total_active"], counts or "无",
                                                       len(res["entries"]))) + \
                   ("\n".join(_fmt_entry(d) for d in res["entries"]) or "（空）")
        elif args.cmd == "compact":
            res = compact(keep=args.keep, scope=args.scope, user=args.user)
            text = "%s：归档 %d 条，保留 %d 条" % (res["scope"], res["archived"], res["active"])
        elif args.cmd == "stats":
            res = stats()
            text = json.dumps(res, ensure_ascii=False, indent=2)
        elif args.cmd == "export":
            res = export(fmt=args.format, scope=args.scope, include_files=args.files)
            text = res if args.format == "md" else json.dumps(res, ensure_ascii=False, indent=2)
        elif args.cmd == "reset":
            res = reset(scope=args.scope, confirm=args.yes)
            text = "已清空 %s 级上下文" % res["reset"]
        elif args.cmd == "journal":
            res = journal(n=args.tail, failed=args.failed, execs_only=args.execs, ref=args.ref)
            if args.ref is not None:
                text = "\n\n".join(_fmt_journal_detail(it) for it in res["items"])
            elif not res["total"]:
                text = "（还没有命令日志：%s）" % res["path"]
            else:
                shown = res["items"]
                text = "命令日志 %s：共 %d 条，显示 %d 条\n" % (res["path"], res["total"], len(shown)) + \
                       ("\n".join(_fmt_journal_line(it) for it in shown) or "（没有符合条件的记录）")
        elif args.cmd == "skills":
            if args.check is not None:
                probs = check_skills(args.check or None)
                res = {"problems": [{"skill": a, "problem": b} for a, b in probs]}
                if not args.json:
                    print("\n".join("技能 %s：%s" % x for x in probs) or "技能检查通过",
                          file=sys.stderr if probs else sys.stdout)
                    return 1 if probs else 0
                print(json.dumps(res, ensure_ascii=False, indent=2))
                return 1 if probs else 0
            res = skills(search=args.search or args.query, k=args.k, source=args.source)
            text = _skills_text(res)
        elif args.cmd == "kinds":
            res = KINDS
            text = "\n".join("%-11s %s" % kv for kv in KINDS.items())
        else:
            p.error("unknown command")
            return 2
    except (ValueError, sqlite3.Error) as e:
        if args.json:
            print(json.dumps({"error": str(e)}, ensure_ascii=False))
        else:
            print("错误: %s" % e, file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
