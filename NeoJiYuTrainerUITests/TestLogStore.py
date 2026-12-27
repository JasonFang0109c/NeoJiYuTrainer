# SPDX-License-Identifier: GPL-3.0-or-later
"""GUI JSONL 日志写入、兼容读取与并发回归。"""

import json
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtWidgets import QApplication

from NeoJiYuTrainer.Shared.Logs import Events, Reader
from NeoJiYuTrainerUI.Features.Logs.Data import LogStore


class LogStoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = TemporaryDirectory(prefix="gui-jsonl-log-")
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)

    def make_store(self, **kwargs):
        kwargs.setdefault("minimum_level", "INFO")
        store = LogStore(log_directory=self.directory, **kwargs)
        self.addCleanup(store.close)
        return store

    def test_writes_one_utf8_json_object_per_line_with_common_fields(self):
        store = self.make_store()
        entry = store.add(
            "调试",
            "处理完成",
            "INFO",
            "第一行\n第二行",
            event="operation.completed",
            attrs={"duration_ms": 12},
            error={"type": "ExampleError", "message": "safe"},
        )
        self.assertIsNotNone(entry)
        self.assertRegex(store.log_path.name, r"^Runtime-\d+\.jsonl$")
        raw = store.log_path.read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
        lines = raw.splitlines()
        self.assertEqual(len(lines), 1)
        record = json.loads(lines[0].decode("utf-8"))
        self.assertEqual(record["source"], "gui")
        self.assertEqual(record["pid"], store.writer.pid)
        self.assertEqual(record["run_id"], store.writer.run_id)
        self.assertEqual(record["seq"], 1)
        self.assertEqual(record["event"], "operation.completed")
        self.assertEqual(record["details"], "第一行\n第二行")
        self.assertEqual(record["attrs"]["duration_ms"], 12)
        self.assertEqual(record["error"]["type"], "ExampleError")

    def test_default_threshold_drops_lower_records_and_debug_override_stays(self):
        store = self.make_store(minimum_level="WARNING")
        self.assertIsNone(store.info("测试", "不写入"))
        entry = store.warning("测试", "写入")
        self.assertIsNotNone(entry)
        records = Reader.recent_records(self.directory, source="gui")
        self.assertEqual([record["message"] for record in records], ["写入"])

    def test_reload_reads_pid_jsonl_and_preserves_details(self):
        store = self.make_store()
        first = store.error("测试", "异常", "Traceback\nValueError", event="exception")
        path = store.log_path
        expected = first.record["run_id"]
        store.close()
        reloaded = LogStore(log_directory=self.directory, minimum_level="INFO")
        self.addCleanup(reloaded.close)
        self.assertEqual(len(reloaded.entries), 1)
        self.assertEqual(reloaded.entries[0].message, "异常")
        self.assertEqual(reloaded.entries[0].details, "Traceback\nValueError")
        self.assertEqual(reloaded.entries[0].run_id, expected)
        self.assertEqual(path, reloaded.log_path)

    def test_reads_legacy_jsonl_and_text_without_rewriting_either_file(self):
        legacy_json = self.directory / "Runtime.log"
        records = [
            json.dumps(
                {
                    "time": "2026-01-02 03:04:%02d.000" % (index % 60),
                    "category": "迁移",
                    "level": "INFO",
                    "message": "旧 JSON %d" % index,
                },
                ensure_ascii=False,
            )
            for index in range(25)
        ]
        legacy_json.write_text("\n".join(records) + "\n", encoding="utf-8")
        legacy_text = self.directory / "Cli.log"
        legacy_text.write_text(
            "2026-01-02 03:04:05.000 [42] [MainThread] WARNING "
            "module.run:7 - [命令行] 旧文本\n    续行\n",
            encoding="utf-8",
        )
        json_before = legacy_json.read_bytes()
        text_before = legacy_text.read_bytes()
        store = self.make_store()
        rows = Reader.recent_records(self.directory, source="all")
        self.assertEqual(sum(row["source"] == "gui" for row in rows), 25)
        self.assertTrue(any(row["message"] == "旧文本" for row in rows))
        self.assertEqual(legacy_json.read_bytes(), json_before)
        self.assertEqual(legacy_text.read_bytes(), text_before)
        store.info("应用", "新格式")
        self.assertNotEqual(store.log_path, legacy_json)
        self.assertEqual(legacy_json.read_bytes(), json_before)

    def test_clear_keeps_previous_run_with_reused_pid(self):
        store = self.make_store()
        previous = Events.EventFactory("gui").create("INFO", "测试", "上次运行")
        store.log_path.write_text(json.dumps(previous) + "\n", encoding="utf-8")
        current = store.info("测试", "本次运行")
        self.assertNotEqual(current.run_id, previous["run_id"])
        store.clear()
        self.assertEqual(json.loads(store.log_path.read_bytes()), previous)
        self.assertEqual(len(store.entries), 0)

    def test_delete_only_removes_current_writer_entries(self):
        store = self.make_store()
        kept = store.info("测试", "保留")
        removed = store.error("测试", "删除")
        self.assertTrue(store.is_deletable(removed))
        self.assertEqual(store.remove_entries([removed.uid]), [removed])
        rows = Reader.recent_records(self.directory, source="gui")
        self.assertEqual([row["message"] for row in rows], ["保留"])
        self.assertEqual(list(store.entries), [kept])

    def test_store_lock_failure_keeps_memory_record_and_explains_file_owner(self):
        first = self.make_store()
        first.info("应用", "首个写入器")
        competing = LogStore(log_directory=self.directory, minimum_level="INFO")
        self.addCleanup(competing.close)
        memory_record = competing.info("应用", "只保留在内存")
        self.assertIsNotNone(memory_record)
        self.assertIn("另一写入者", competing.storage_error)
        rows = Reader.recent_records(self.directory, source="gui")
        self.assertEqual([row["message"] for row in rows], ["首个写入器"])
        self.assertEqual(competing.entries[-1].message, "只保留在内存")

    def test_parallel_gui_threads_produce_complete_parseable_lines(self):
        store = self.make_store(limit=2000)
        errors = []

        def write_group(group):
            try:
                for number in range(20):
                    store.info("并发", "%s-%d" % (group, number))
            except Exception as error:  # Test worker failures in the main thread.
                errors.append(error)

        workers = [
            threading.Thread(
                target=write_group, args=(index,), name="gui-log-%d" % index
            )
            for index in range(5)
        ]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(5)
        self.assertTrue(all(not worker.is_alive() for worker in workers))
        self.assertEqual(errors, [])
        rows = [
            json.loads(line)
            for line in store.log_path.read_text(encoding="utf-8").splitlines()
        ]
        self.assertEqual(len(rows), 100)
        self.assertEqual(len({Events.record_key(row) for row in rows}), 100)
        self.assertEqual(
            {row["thread_name"] for row in rows}, {worker.name for worker in workers}
        )

    def test_close_releases_sidecar_file_lock(self):
        store = self.make_store()
        path = store.log_path
        store.close()
        competing = LogStore(log_directory=self.directory, minimum_level="INFO")
        self.addCleanup(competing.close)
        self.assertTrue(competing.writer.locked)
        self.assertEqual(competing.log_path, path)


if __name__ == "__main__":
    unittest.main()
