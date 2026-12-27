# SPDX-License-Identifier: MIT
"""普通异常事件与硬崩溃原始堆栈的行为测试。"""

import faulthandler
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from NeoJiYuTrainer.Shared import Crash
from NeoJiYuTrainer.Shared.Logs import Files as event_files
from NeoJiYuTrainer.Shared.Logs import Reader


class _Store:
    """捕获 GUI 日志存储调用，验证异常只产生一个结构化事件。"""

    def __init__(self):
        self.records = []

    def add(self, category, message, level, details="", **kwargs):
        record = {
            "category": category,
            "message": message,
            "level": str(level),
            "details": details,
            **kwargs,
        }
        self.records.append(record)
        return record


class CrashTests(unittest.TestCase):
    """验证普通异常 JSONL 事件与硬崩溃兜底。"""

    def setUp(self):
        Path("Build").mkdir(exist_ok=True)
        self._root = tempfile.TemporaryDirectory(dir="Build")
        self.addCleanup(self._root.cleanup)
        self.data = Path(self._root.name) / "Data"
        self.data.mkdir(parents=True, exist_ok=True)
        Crash.close()
        self._hooks = (sys.excepthook, threading.excepthook, sys.unraisablehook)
        self.addCleanup(self._restore_hooks)
        self.captured = []

        def previous(exception_type, exception, tb):
            self.captured.append(exception_type)

        sys.excepthook = previous

    def _restore_hooks(self):
        Crash.close()
        sys.excepthook, threading.excepthook, sys.unraisablehook = self._hooks
        faulthandler.disable()

    def test_install_writes_pid_fatal_header_without_marking_a_crash(self):
        target = Crash.install(self.data)
        self.assertEqual(target, self.data / "Log")
        fatal_path = target / ("Fatal-%d.log" % os.getpid())
        self.assertTrue(fatal_path.is_file())
        text = fatal_path.read_text(encoding="utf-8")
        self.assertIn("===== 进程启动 ", text)
        self.assertIn("pid=%d" % os.getpid(), text)
        self.assertIn("run_id=", text)
        self.assertNotIn("Fatal Python error:", text)
        self.assertNotIn("Windows fatal exception:", text)
        self.assertEqual(list(Reader.iter_records(target, "fatal")), [])

        Crash._fatal_stream.write(
            "Fatal Python error: Segmentation fault\nstack frame\n"
        )
        Crash._fatal_stream.flush()
        records = list(Reader.iter_records(target, "fatal"))
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["pid"], os.getpid())
        self.assertIn("Segmentation fault", records[0]["message"])
        self.assertIn("stack frame", records[0]["details"])

    def test_unhandled_exception_is_one_structured_event_and_chains_hook(self):
        Crash.install(self.data)
        store = _Store()
        Crash.install_exception_hooks(store)
        try:
            raise RuntimeError("synthetic failure")
        except RuntimeError:
            sys.excepthook(*sys.exc_info())

        self.assertEqual(self.captured, [RuntimeError])
        self.assertEqual(len(store.records), 1)
        event = store.records[0]
        self.assertEqual(event["level"], "ERROR")
        self.assertEqual(event["event"], "exception")
        self.assertEqual(event["attrs"]["exception.type"], "builtins.RuntimeError")
        self.assertEqual(event["error"]["message"], "synthetic failure")
        self.assertIn("RuntimeError: synthetic failure", event["details"])
        self.assertFalse(list((self.data / "Log").glob("CrashInfo-*.txt")))
        self.assertFalse((self.data / "Log" / "Pending.txt").exists())

    def test_exception_before_gui_store_uses_shared_jsonl_writer(self):
        Crash.install(self.data)
        try:
            raise ValueError("early startup failure")
        except ValueError:
            sys.excepthook(*sys.exc_info())

        log_dir = self.data / "Log"
        path = event_files.active_path(log_dir, "gui", os.getpid())
        records = [
            json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
        ]
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["source"], "gui")
        self.assertEqual(records[0]["event"], "exception")
        self.assertEqual(records[0]["error"]["type"], "builtins.ValueError")

    def test_install_does_not_modify_existing_legacy_report_or_marker(self):
        target = self.data / "Log"
        target.mkdir(parents=True, exist_ok=True)
        report = target / "CrashInfo-old.txt"
        marker = target / "Pending.txt"
        report.write_text("old report", encoding="utf-8")
        marker.write_text(str(report), encoding="utf-8")

        Crash.install(self.data)

        self.assertEqual(report.read_text(encoding="utf-8"), "old report")
        self.assertEqual(marker.read_text(encoding="utf-8"), str(report))

    def test_close_releases_fatal_log_for_data_deletion(self):
        Crash.install(self.data)
        Crash.close()
        shutil.rmtree(self.data)
        self.assertFalse(self.data.exists())


if __name__ == "__main__":
    unittest.main()
