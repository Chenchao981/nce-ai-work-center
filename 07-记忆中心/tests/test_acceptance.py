"""记忆中心公开接口验收。所有业务数据均为合成样本。"""
import copy
import gc
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import memory


class MemoryAcceptance(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name)
        self.db = self.root / "acceptance.sqlite3"
        self.store = memory.Store(self.db)
        self.addCleanup(self.release_store)

    def release_store(self):
        self.store = None
        gc.collect()

    @staticmethod
    def sample(**changes):
        return dict({
            "op": "add", "layer": "L3", "scope": "DataStudio",
            "topic": "合成样本规则", "title": "验收样本编号",
            "body": "保留合成片号 001.A0", "status": "待核实",
            "source": "合成样例第 1 行", "actor": "验收员甲",
            "event_date": "2026-12-01",
        }, **changes)

    def change(self, command):
        result = self.store.change(command)
        self.assertIsInstance(result, dict)
        self.assertIs(type(result["id"]), int)
        return result["id"]

    def records(self, store=None):
        rows = (store or self.store).data()["records"]
        by_id = {}
        for row in rows:
            self.assertIs(type(row["id"]), int)
            self.assertIs(type(row["current"]), bool)
            self.assertNotIn(row["id"], by_id)
            by_id[row["id"]] = copy.deepcopy(row)
        return by_id

    def reject(self, command):
        before = self.records()
        with self.assertRaises(ValueError):
            self.store.change(command)
        self.assertEqual(self.records(), before, "被拒操作改变了记录或当前版本")

    def check_search(self, query, expected, scope="DataStudio", history=False):
        rows = self.store.search(query, scope, history=history)
        self.assertCountEqual([row["id"] for row in rows], expected)

    @staticmethod
    def action(op, record_id):
        command = dict(op=op, id=record_id, actor="验收员乙", reason="合成样本复核")
        if op == "confirm":
            command["source"] = "合成复核单第 3 行"
        return command

    def test_layers_and_confirmation(self):
        expected = {}
        for i in range(1, 7):
            layer = f"L{i}"
            with self.subTest(layer=layer):
                old = self.change(self.sample(layer=layer, topic=f"合成主题{i}"))
                new = self.change(self.action("confirm", old))
                self.assertNotEqual(old, new)
                expected[old] = (layer, "待核实", False)
                expected[new] = (layer, "已验证" if layer == "L5" else "已确认", True)
        actual = {k: (r["layer"], r["status"], r["current"])
                  for k, r in self.records().items()}
        self.assertEqual(actual, expected)

    def test_allowed_statuses(self):
        for status in ("待核实", "已确认", "已验证", "文档记载", "合理推断"):
            with self.subTest(status=status):
                key = self.change(self.sample(topic="合成依据" + status, status=status))
                self.assertEqual(self.records()[key]["status"], status)
        key = self.change(self.sample(layer="L5", topic="合成验证", status="已验证"))
        self.assertEqual(self.records()[key]["status"], "已验证")

    def test_invalid_add_is_atomic(self):
        for invalid in ({"op": "delete"}, {"layer": "L7"}, {"status": "已失效"},
                        {"status": "任意状态"}, {"event_date": "2026-02-29"}):
            with self.subTest(invalid=invalid):
                self.reject(self.sample(**invalid))
        for field in self.sample():
            with self.subTest(blank=field):
                self.reject(self.sample(**{field: "  "}))
        for status in ("已确认", "文档记载", "合理推断"):
            with self.subTest(layer="L5", status=status):
                self.reject(self.sample(layer="L5", status=status))

    def test_missing_action_fields(self):
        key = self.change(self.sample())
        for op in ("confirm", "retire", "revise"):
            command = (self.sample(op=op, id=key, body="修订正文", reason="更正")
                       if op == "revise" else self.action(op, key))
            required = ["id", "actor", "reason"]
            if op != "retire":
                required.append("source")
            for field in required:
                with self.subTest(op=op, missing=field):
                    self.reject({k: v for k, v in command.items() if k != field})
            with self.subTest(op=op, unknown_id=True):
                self.reject(dict(command, id=key + 999))

    def test_conflicting_add_and_invalid_revision(self):
        key = self.change(self.sample(status="已确认"))
        self.reject(self.sample(status="已确认"))
        self.reject(self.sample(status="已确认", title="同一主题的新标题", body="不同正文"))
        revision = self.sample(op="revise", id=key, reason="合成更正",
                               status="已确认", body="修订后保留合成片号 002.A0")
        for invalid in ({"layer": "L2"}, {"scope": "新洁能"},
                        {"topic": "不同主题"}, {"status": "待核实"}):
            with self.subTest(invalid=invalid):
                self.reject(dict(revision, **invalid))
        verified = self.change(self.sample(layer="L5", status="已验证", topic="合成验证"))
        self.reject(self.sample(layer="L5", topic="合成验证", op="revise", id=verified,
                                body="待核实的变更", reason="尝试覆盖"))

    def test_chinese_search_scope_boundaries(self):
        ids = {}
        for scope in ("DataStudio", "DataStudio测试", "仓库标签自动化", "新洁能", "全局"):
            ids[scope] = self.change(self.sample(scope=scope))
        common = [ids["全局"], ids["新洁能"]]
        for scope in ("DataStudio", "DataStudio测试", "仓库标签自动化"):
            for query in ("合成片号", "样本编号", "样本规则"):
                with self.subTest(scope=scope, query=query):
                    self.check_search(query, common + [ids[scope]], scope)
        self.check_search("合成片号", common, "其他项目")
        self.check_search("无匹配内容", [])

    def test_history_and_stale_writes(self):
        first = self.change(self.sample())
        second = self.change(self.action("confirm", first))
        revision = self.sample(op="revise", id=second, status="已确认",
                               reason="更正合成片号", body="保留合成片号 002.A0")
        third = self.change(revision)
        self.check_search("合成片号", [third])
        self.check_search("001.A0", [])
        self.check_search("001.A0", [first, second], history=True)
        self.reject(self.action("confirm", first))
        self.reject(self.action("retire", second))
        self.reject(dict(revision, id=first, body="对历史记录的覆盖"))
        fourth = self.change(self.action("retire", third))
        chain = [first, second, third, fourth]
        self.assertEqual(len(set(chain)), 4)
        rows = self.records()
        self.assertCountEqual(rows, chain)
        self.assertEqual([rows[k]["status"] for k in chain],
                         ["待核实", "已确认", "已确认", "已失效"])
        self.assertEqual([rows[k]["current"] for k in chain], [False, False, False, True])
        self.assertEqual([rows[k]["body"] for k in chain],
                         [self.sample()["body"]] * 2 + [revision["body"]] * 2)
        self.check_search("合成片号", [])
        self.check_search("合成片号", chain, history=True)

    def test_exact_number_and_scope(self):
        first = self.change(self.sample())
        for i in range(9):
            self.change(self.sample(topic=f"引用{i}", body=f"正文引用 #{first}"))
        self.check_search("#1", [first])
        self.check_search("＃１ 合成片号", [first])
        self.check_search("#1 引用", [])
        self.check_search("#1 #10", [])
        self.check_search("#1", [], scope="其他项目", history=True)
        new = self.change(self.action("confirm", first))
        self.check_search("#1", [])
        self.check_search("#1", [first], history=True)
        self.check_search(f"#{new}", [new])

    def test_trace_scope_and_replacement(self):
        old = self.change(self.sample(status="已确认"))
        new = self.change(self.sample(op="revise", id=old, scope="datastudio",
                                      reason="修正样本", status="已确认", body="更正后"))
        self.change(self.sample(topic="仅关联", related_id=old))
        self.change(self.sample(layer="L4"))
        other = self.change(self.sample(scope="其他项目"))
        for scope in ["新洁能", "全局"]:
            shared = self.change(self.sample(scope=scope))
            self.assertEqual(self.store.trace(shared, "DataStudio")["latest_id"], shared)
        for key in [old, new]:
            trace = self.store.trace(key, "DataStudio")
            self.assertEqual(trace["requested_id"], key)
            self.assertEqual(trace["latest_id"], new)
            self.assertEqual(trace["active_id"], new)
            self.assertEqual([v["id"] for v in trace["versions"]], [new, old])
            self.assertEqual(trace["versions"][1]["use"], "仅历史")
            self.assertEqual(trace["versions"][0]["reason"], "修正样本")
        for key in [other, 999]:
            with self.assertRaisesRegex(ValueError, "^记录不存在或超出范围$"):
                self.store.trace(key, "DataStudio")
        retired = self.change(self.action("retire", new))
        trace = self.store.trace(old, "DataStudio")
        self.assertEqual(trace["latest_id"], retired)
        self.assertIsNone(trace["active_id"])
        self.assertTrue(all(r["use"] == "仅历史" for r in trace["versions"]))

    def test_trace_source_drift(self):
        source = self.root / "sample.txt"
        source.write_text("原文", encoding="utf-8")
        old = self.change(self.sample(status="已确认"))
        new = self.change(self.sample(op="revise", id=old, reason="增加证据",
                                      status="已确认", source_path=str(source)))
        source.write_text("已改", encoding="utf-8")
        for state in ["已变化", "未找到"]:
            trace = self.store.trace(old, "DataStudio")
            self.assertEqual(trace["active_id"], new)
            latest, previous = trace["versions"]
            self.assertEqual(latest["source_state"], state)
            self.assertEqual(latest["use"], "待复核，不作定论")
            self.assertEqual(previous["use"], "仅历史")
            source.unlink(missing_ok=True)

    def test_event_revision_preserves_date(self):
        item = self.sample(layer="L5", event_date="2020-01-02", status="已验证")
        old = self.change(item)
        del item["event_date"]
        new = self.change(dict(item, op="revise", id=old, reason="更正正文", body="正文二"))
        self.assertEqual(self.records()[new]["event_date"], "2020-01-02")
        corrected = self.change(dict(item, op="revise", id=new, reason="更正日期",
                                     event_date="2020-01-03"))
        self.assertEqual(self.records()[corrected]["event_date"], "2020-01-03")

    def test_backup_is_independent_and_complete(self):
        initial = self.change(self.sample())
        confirmed = self.change(self.action("confirm", initial))
        self.change(self.action("retire", confirmed))
        self.change(self.sample(topic="合成记录乙", body="带前导零的 0007.00"))
        expected = self.records()
        backup = self.store.backup()
        self.assertIsInstance(backup, Path)
        self.assertTrue(backup.is_file())
        self.assertFalse(backup.samefile(self.db))
        self.assertEqual(self.records(), expected)
        self.change(self.sample(topic="备份后新增"))
        with closing(sqlite3.connect(backup.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
        # 仅对临时副本调用 Store，以免初始化过程写入备份。
        restored = self.root / "restored.sqlite3"
        shutil.copyfile(backup, restored)
        self.assertEqual(self.records(memory.Store(restored)), expected)


if __name__ == "__main__":
    unittest.main()
