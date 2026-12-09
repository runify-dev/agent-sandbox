# coding=utf-8
"""ctx 的单元测试：python3 -m unittest test_ctx（在 ctx 目录下运行）"""

import io
import os
import shutil
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ctx  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.base = tempfile.mkdtemp()
        self.root = os.path.join(self.base, "workspace")
        self.user_root = os.path.join(self.base, "user")
        os.makedirs(self.root)
        os.makedirs(self.user_root)
        os.environ["CTX_ROOT"] = self.root
        os.environ["CTX_USER_ROOT"] = self.user_root
        for k in ("CTX_HOME", "CTX_USER_HOME", "CTX_USER", "CTX_JOURNAL"):
            os.environ.pop(k, None)

    def tearDown(self):
        shutil.rmtree(self.base, ignore_errors=True)

    def ids(self, res):
        return [d["id"] for d in res["results"]]


class TestRecall(Base):
    def test_relevant_only(self):
        a = ctx.add("销售数据在 PostgreSQL 的 sales 库，订单表是 orders", kind="fact")
        b = ctx.add("用户喜欢用蓝色系的图表", kind="preference")
        ctx.add("周报每周五下午发给张经理", kind="task")
        res = ctx.recall("查一下 orders 表的销售数据")
        self.assertEqual(self.ids(res), [a["id"]])
        res = ctx.recall("图表颜色")
        self.assertEqual(self.ids(res), [b["id"]])
        res = ctx.recall("今天天气怎么样")
        self.assertEqual(res["results"], [])

    def test_pinned_always(self):
        p = ctx.add("所有报告用中文，A4 横版", kind="preference", pin=True)
        ctx.add("数据库是 MySQL", kind="fact")
        res = ctx.recall("数据库连接")
        self.assertEqual([d["id"] for d in res["pinned"]], [p["id"]])
        self.assertEqual(len(res["results"]), 1)
        res = ctx.recall("数据库连接", include_pinned=False)
        self.assertEqual(res["pinned"], [])

    def test_user_filter(self):
        mine = ctx.add("alice 的项目代号是 phoenix", user="alice")
        ctx.add("bob 的项目代号是 phoenix-2", user="bob")
        shared = ctx.add("phoenix 项目的仓库在 gitlab", user="")
        res = ctx.recall("phoenix 项目", user="alice")
        got = set(self.ids(res))
        self.assertIn(mine["id"], got)
        self.assertIn(shared["id"], got)
        self.assertEqual(len(got), 2)
        os.environ["CTX_USER"] = "bob"
        res = ctx.recall("phoenix 项目")
        self.assertNotIn(mine["id"], self.ids(res))

    def test_supersede_forget_ttl(self):
        old = ctx.add("报表输出格式是 xlsx", kind="decision")
        new = ctx.add("报表输出格式改成 pdf", kind="decision", supersedes=old["id"])
        self.assertEqual(self.ids(ctx.recall("报表输出格式")), [new["id"]])
        ctx.forget(new["id"])
        self.assertEqual(ctx.recall("报表输出格式")["results"], [])
        ctx.restore(old["id"])
        self.assertEqual(self.ids(ctx.recall("报表输出格式")), [old["id"]])
        t = ctx.add("临时 token 缓存位置 /tmp/tok", ttl=1)
        self.assertEqual(self.ids(ctx.recall("token 缓存")), [t["id"]])
        time.sleep(1.1)
        self.assertEqual(ctx.recall("token 缓存")["results"], [])

    def test_dedup(self):
        a = ctx.add("用户的时区是 Asia/Shanghai", tags="env")
        b = ctx.add("用户的时区是  asia/shanghai ", tags="tz", importance=4)
        self.assertEqual(a["id"], b["id"])
        self.assertTrue(b["deduplicated"])
        self.assertEqual(b["tags"], ["env", "tz"])
        self.assertEqual(b["importance"], 4)

    def test_kinds_tags_filter(self):
        f = ctx.add("接口 /v1/orders 返回分页数据", kind="fact", tags="api")
        n = ctx.add("接口 /v1/orders 调用要带 token", kind="note")
        self.assertEqual(self.ids(ctx.recall("orders 接口", kinds="fact")), [f["id"]])
        self.assertEqual(self.ids(ctx.recall("orders 接口", tags="api")), [f["id"]])
        self.assertEqual(set(self.ids(ctx.recall("orders 接口"))), {f["id"], n["id"]})

    def test_budget(self):
        for i in range(20):
            ctx.add("日志分析第 %d 步：错误码 E%d，" % (i, i) + "".join(chr(0x4e00 + i * 300 + j) for j in range(300)))
        res = ctx.recall("日志分析 错误码", max_chars=1500)
        total = sum(len(d["content"]) for d in res["results"])
        self.assertLessEqual(total, 1500)
        self.assertGreater(res["omitted"], 0)

    def test_generic_words_do_not_hide_match(self):
        for i in range(50):
            ctx.add("订单 客户 退款 发票 第%d条" % i)
        s = ctx.add("sales 库表结构：orders(id, amount)；customers(id, name, region)", kind="fact")
        self.assertEqual(self.ids(ctx.recall("按 region 统计 orders 金额")), [s["id"]])
        self.assertEqual(ctx.recall("帮我写一首关于春天的诗")["results"], [])

    def test_english_and_identifiers(self):
        a = ctx.add("The build uses docker_compose.yml with service sandbox-server")
        ctx.add("Use pandas to read the excel file")
        self.assertEqual(self.ids(ctx.recall("sandbox server compose")), [a["id"]])


class TestFiles(Base):
    def write(self, rel, text):
        p = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        return p

    def test_index_and_refresh(self):
        self.write("uploads/readme.md", "# 说明\n" + "无关内容\n" * 100 + "退款流程：先审核再打款\n" + "其他\n" * 50)
        self.write("output/a.py", "def calc_tax(amount):\n    return amount * 0.06\n")
        self.write("node_modules/x.js", "退款流程 should be skipped")
        with open(os.path.join(self.root, "bin.dat"), "wb") as f:
            f.write(b"\x00\x01" + "退款流程".encode())
        res = ctx.index()
        self.assertEqual(res["files"], 2)
        r = ctx.recall("退款流程")
        self.assertEqual(len(r["results"]), 1)
        self.assertTrue(r["results"][0]["source"].startswith("uploads/readme.md:L"))
        self.assertIn("退款流程", r["results"][0]["content"])

        # 改文件后 recall 自动刷新
        time.sleep(0.01)
        self.write("output/a.py", "def calc_vat(amount):\n    return amount * 0.13\n")
        os.utime(os.path.join(self.root, "output/a.py"), (time.time() + 5, time.time() + 5))
        self.assertEqual(ctx.recall("calc_tax")["results"], [])
        self.assertEqual(len(ctx.recall("calc_vat")["results"]), 1)

        os.remove(os.path.join(self.root, "output/a.py"))
        self.assertEqual(ctx.recall("calc_vat")["results"], [])
        self.assertEqual(ctx.stats()["session"]["indexed_files"], 1)

        ctx.unindex()
        self.assertEqual(ctx.recall("退款流程")["results"], [])

    def test_no_files(self):
        self.write("notes.txt", "部署端口 8090")
        ctx.index()
        m = ctx.add("部署端口改成 9000", kind="decision")
        self.assertEqual(self.ids(ctx.recall("部署端口", include_files=False)), [m["id"]])


class TestScopes(Base):
    def use_session(self, name):
        os.environ["CTX_ROOT"] = os.path.join(self.base, name)
        os.makedirs(os.environ["CTX_ROOT"], exist_ok=True)

    def test_storage_location_and_ids(self):
        s = ctx.add("本次只分析华东区", kind="task")
        u = ctx.add("用户所在公司是 ACME", kind="fact", scope="user")
        self.assertTrue(s["id"].startswith("s") and s["scope"] == "session")
        self.assertTrue(u["id"].startswith("u") and u["scope"] == "user")
        self.assertTrue(os.path.exists(os.path.join(self.root, ".context", "ctx.db")))
        self.assertTrue(os.path.exists(os.path.join(self.user_root, ".context", "ctx.db")))
        self.assertEqual(ctx.get(s["id"])[0]["content"], "本次只分析华东区")
        self.assertEqual(ctx.get(s["id"][1:])[0]["id"], s["id"])  # 不带前缀按对话级

    def test_user_level_shared_session_level_isolated(self):
        self.use_session("chatA")
        a = ctx.add("chatA 的报表口径按下单日期统计", kind="decision")
        u = ctx.add("用户的报表金额单位是万元", kind="preference", scope="user", pin=True)
        p = ctx.add("用户的报表都要附数据来源说明", kind="preference", scope="user")
        self.use_session("chatB")
        res = ctx.recall("报表 口径 下单日期")
        self.assertNotIn(a["id"], self.ids(res))  # 别的对话的对话级内容看不到
        self.assertEqual([d["id"] for d in res["pinned"]], [u["id"]])  # 用户级置顶每个对话都带上
        self.assertIn(p["id"], self.ids(ctx.recall("报表 数据来源")))
        self.assertEqual(ctx.recall("报表 数据来源", scope="session")["results"], [])

    def test_joint_ranking(self):
        u = ctx.add("orders 表字段：id, customer_id, amount", kind="fact", scope="user")
        s = ctx.add("这次 orders 只统计 2024 年", kind="task")
        got = self.ids(ctx.recall("统计 orders 的 amount"))
        self.assertEqual(set(got), {u["id"], s["id"]})
        self.assertEqual(self.ids(ctx.recall("orders 的 customer_id 字段")), [u["id"]])

    def test_promote_and_cross_scope_supersede(self):
        s = ctx.add("图表用蓝色系", kind="preference", pin=True)
        [u] = ctx.promote(s["id"])
        self.assertEqual(u["scope"], "user")
        self.assertTrue(u["pinned"])
        self.assertEqual(ctx.get(s["id"])[0]["status"], "superseded")
        self.assertEqual(ctx.get(s["id"])[0]["superseded_by"], u["id"])
        res = ctx.recall("图表颜色")
        self.assertEqual([d["id"] for d in res["pinned"]], [u["id"]])
        u2 = ctx.add("图表改用绿色系", kind="preference", scope="user", supersedes=u["id"])
        self.assertEqual([d["id"] for d in ctx.recall("图表颜色")["pinned"]], [])
        self.assertIn(u2["id"], self.ids(ctx.recall("图表颜色")))
        with self.assertRaises(ValueError):
            ctx.promote(u2["id"])

    def test_same_directory_means_single_store(self):
        os.environ["CTX_ROOT"] = self.user_root  # 不传 session 时 /opt/workspace 就是 /opt/user
        self.assertEqual(list(ctx.stores()), ["user"])
        e = ctx.add("一条笔记")
        self.assertTrue(e["id"].startswith("u"))
        self.assertEqual(len(ctx.recall("笔记")["results"]), 1)

    def test_no_user_root(self):
        os.environ["CTX_USER_ROOT"] = os.path.join(self.base, "missing")
        os.environ.pop("CTX_USER_ROOT")
        old = ctx._user_root
        ctx._user_root = lambda: None
        try:
            self.assertEqual(list(ctx.stores()), ["session"])
            with self.assertRaises(ValueError):
                ctx.add("x", scope="user")
            self.assertEqual(len(ctx.recall("x")["results"]), 0)
        finally:
            ctx._user_root = old

    def test_user_index(self):
        os.makedirs(os.path.join(self.user_root, "notes"))
        with open(os.path.join(self.user_root, "notes", "db.md"), "w", encoding="utf-8") as f:
            f.write("仓库库存表 stock(sku, qty, warehouse)\n")
        r = ctx.index(["notes"], scope="user")
        self.assertEqual(r["files"], 1)
        res = ctx.recall("库存表 warehouse")
        self.assertEqual(res["results"][0]["scope"], "user")
        self.assertTrue(res["results"][0]["source"].startswith("notes/db.md:"))

    def test_reset_scope(self):
        ctx.add("a")
        ctx.add("b", scope="user")
        with self.assertRaises(ValueError):
            ctx.reset(scope="all", confirm=True)
        ctx.reset(scope="session", confirm=True)
        self.assertEqual([d["scope"] for d in ctx.list_entries()], ["user"])


class TestMaintenance(Base):
    def test_compact_digest_export(self):
        ids = [ctx.add("第 %d 条笔记 主题%d" % (i, i), importance=1 + i % 5)["id"] for i in range(10)]
        p = ctx.add("永远用中文回复", kind="preference", pin=True)
        res = ctx.compact(keep=5)
        self.assertEqual(res["archived"], 5)
        self.assertEqual(len(ctx.list_entries()), 6)  # 5 + 置顶
        dg = ctx.digest()
        self.assertEqual(dg["entries"][0]["id"], p["id"])
        md = ctx.export()
        self.assertIn("永远用中文回复", md)
        ctx.restore(ids)
        self.assertEqual(len(ctx.list_entries()), 11)

    def test_update(self):
        e = ctx.add("输出目录 output", kind="fact")
        u = ctx.update(e["id"], content="输出目录 output/reports", add_tags="path", pin=True)
        self.assertTrue(u["pinned"])
        self.assertEqual(u["tags"], ["path"])
        self.assertEqual(ctx.recall("reports 目录")["pinned"][0]["id"], e["id"])

    def test_reset(self):
        ctx.add("x")
        with self.assertRaises(ValueError):
            ctx.reset()
        ctx.reset(scope="session", confirm=True)
        self.assertEqual(ctx.list_entries(), [])

    def test_cli(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(ctx.main(["add", "用户的公司是 ACME", "-k", "fact", "-t", "company"]), 0)
            self.assertEqual(ctx.main(["add", "用户偏好简洁回复", "-k", "preference", "--scope", "user"]), 0)
            self.assertEqual(ctx.main(["promote", "s1"]), 0)
            self.assertEqual(ctx.main(["digest"]), 0)
            self.assertEqual(ctx.main(["export"]), 0)
            self.assertEqual(ctx.main(["recall", "ACME 公司"]), 0)
            self.assertEqual(ctx.main(["--json", "recall", "ACME"]), 0)
            self.assertEqual(ctx.main(["list"]), 0)
            self.assertEqual(ctx.main(["stats"]), 0)
        out = buf.getvalue()
        self.assertIn("已记录", out)
        self.assertIn("ACME", out)
        with redirect_stdout(io.StringIO()):
            import contextlib
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(ctx.main(["add", "x", "-k", "fact", "--supersedes", "999"]), 1)
                self.assertEqual(ctx.main(["reset", "--scope", "user"]), 1)


class TestJournal(Base):
    def write(self, *events):
        import json
        with open(os.path.join(self.root, ".journal.jsonl"), "a") as fh:
            for e in events:
                fh.write((e if isinstance(e, str) else json.dumps(e, ensure_ascii=False)) + "\n")

    def test_empty(self):
        res = ctx.journal()
        self.assertEqual(res["total"], 0)
        self.assertTrue(res["path"].endswith(os.path.join("workspace", ".journal.jsonl")))

    def test_merge_number_and_filters(self):
        self.write(
            {"id": "a", "ts": "2026-12-09T10:00:01.000Z", "event": "exec_start", "language": "bash", "code": "ls"},
            {"id": "a", "ts": "2026-12-09T10:00:02.000Z", "event": "exec_end", "exit_code": 0, "duration_ms": 5},
            {"id": "f", "ts": "2026-12-09T10:00:03.000Z", "event": "file_write", "path": "gen.py", "size": 10},
            {"id": "b", "ts": "2026-12-09T10:00:04.000Z", "event": "exec_start", "language": "bash", "code": "python3 gen.py"},
            {"id": "b", "ts": "2026-12-09T10:00:05.000Z", "event": "exec_end", "exit_code": 1, "stderr": "KeyError"},
            "{broken",
            {"id": "c", "ts": "2026-12-09T10:00:06.000Z", "event": "exec_start", "language": "bash", "code": "sleep 999"},
            {"id": "z", "ts": "2026-12-09T10:00:06.500Z", "event": "exec_end", "exit_code": 0},  # 开始记录已被轮转
            {"id": "d", "ts": "2026-12-09T10:00:07.000Z", "event": "exec_start", "language": "bash", "code": "ctx journal"},
        )
        res = ctx.journal()
        self.assertEqual(res["total"], 5)
        self.assertEqual([it["n"] for it in res["items"]], [1, 2, 3, 4, 5])
        a, f, b, c, d = res["items"]
        self.assertTrue(a["finished"])
        self.assertEqual(b["stderr"], "KeyError")
        self.assertFalse(c["finished"])
        self.assertNotIn("running", c)
        self.assertTrue(d["running"])  # 最后一条没结束的命令视为正在执行
        # --failed：失败的和没有结束记录的，不含正在执行的
        self.assertEqual([it["id"] for it in ctx.journal(failed=True)["items"]], ["b", "c"])
        self.assertEqual([it["id"] for it in ctx.journal(execs_only=True, n=2)["items"]], ["c", "d"])
        self.assertEqual(ctx.journal(ref="#3")["items"][0]["id"], "b")
        self.assertEqual(ctx.journal(ref="f")["items"][0]["n"], 2)
        with self.assertRaises(ValueError):
            ctx.journal(ref="99")

    def test_cli(self):
        self.write(
            {"id": "a", "ts": "2026-12-09T10:00:01.000Z", "event": "exec_start", "language": "bash",
             "code": "python3 gen.py\necho ok"},
            {"id": "a", "ts": "2026-12-09T10:00:02.000Z", "event": "exec_end", "exit_code": 0, "duration_ms": 1500,
             "stdout": "ok\n"},
            {"id": "e", "ts": "2026-12-09T10:00:03.000Z", "event": "file_edit", "path": "gen.py", "replacements": 2},
        )
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(ctx.main(["journal"]), 0)
            self.assertEqual(ctx.main(["journal", "1"]), 0)
        out = buf.getvalue()
        self.assertIn("#1 12-09 10:00:01 bash [exit=0 1.5s] python3 gen.py  …(+1 行)", out)
        self.assertIn("#2 12-09 10:00:03 编辑 gen.py (2 处)", out)
        self.assertIn("--- stdout ---\nok", out)

    def test_custom_path(self):
        p = os.path.join(self.base, "j.jsonl")
        with open(p, "w") as fh:
            fh.write('{"id":"x","ts":"t","event":"file_delete","path":"a.txt"}\n')
        os.environ["CTX_JOURNAL"] = p
        self.assertEqual(ctx.journal()["items"][0]["path"], "a.txt")


if __name__ == "__main__":
    unittest.main()
