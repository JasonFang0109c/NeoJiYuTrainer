# SPDX-License-Identifier: MIT
"""命令行日志子命令的离线测试：多行记录、删除与清空。"""

import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import NeoJiYuTrainer.Features.Logs.Cli as logs_cli


def _entry(level, category, message, details=""):
    """按日志文件格式拼一条记录，续行使用四空格缩进。"""
    text = (
        "2026-01-01 00:00:00.000 [1] [MainThread] %-7s "
        "NeoJiYuTrainer.Test:1 - [%s] %s" % (level, category, message)
    )
    if details:
        text += "\n    " + details.replace("\n", "\n    ")
    return text


class LogsCliTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "Runtime.log"
        self.path.write_text(
            "\n".join(
                (
                    _entry("INFO", "文本消息", "开始发送", "目标：10.0.0.1"),
                    _entry("ERROR", "文件传送", "下载失败", "原因：连接断开"),
                    _entry("INFO", "文本消息", "发送完成"),
                )
            )
            + "\n",
            encoding="utf-8",
        )
        self.patch = patch.object(logs_cli, "portable_log_path", return_value=self.path)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.addCleanup(self.directory.cleanup)

    def _run(self, **values):
        output = io.StringIO()
        with redirect_stdout(output):
            code = logs_cli.run_command(SimpleNamespace(**values))
        return code, output.getvalue()

    def test_tail_keeps_multiline_details(self):
        code, output = self._run(
            command="tail",
            source="runtime",
            limit=10,
            level="INFO",
            category=None,
            grep=None,
        )
        self.assertEqual(code, 0)
        self.assertIn("开始发送", output)
        self.assertIn("目标：10.0.0.1", output)
        self.assertIn("发送完成", output)
        self.assertNotIn("下载失败", output)

    def test_export_preserves_details(self):
        target = Path(self.directory.name) / "out.txt"
        code, _ = self._run(
            command="export",
            source="runtime",
            file=str(target),
            level="ERROR",
            category=None,
            grep=None,
        )
        self.assertEqual(code, 0)
        text = target.read_text(encoding="utf-8")
        self.assertIn("下载失败", text)
        self.assertIn("原因：连接断开", text)
        self.assertNotIn("开始发送", text)

    def test_clear_requires_yes_and_empties_file(self):
        backups = [
            Path(self.directory.name) / ("Runtime-old%d.log" % index)
            for index in range(1, 6)
        ]
        for backup in backups:
            backup.write_text(
                _entry("INFO", "文本消息", "旧记录") + "\n", encoding="utf-8"
            )
        code, output = self._run(command="clear", source="runtime", yes=False)
        self.assertEqual(code, 1)
        self.assertIn("--yes", output)
        self.assertTrue(self.path.read_text(encoding="utf-8"))
        self.assertTrue(all(backup.exists() for backup in backups))
        code, _ = self._run(command="clear", source="runtime", yes=True)
        self.assertEqual(code, 0)
        self.assertEqual(self.path.read_text(encoding="utf-8"), "")
        self.assertFalse(any(backup.exists() for backup in backups))

    def test_delete_requires_filter_and_keeps_other_entries(self):
        code, output = self._run(
            command="delete",
            source="runtime",
            level=None,
            category=None,
            grep=None,
            yes=True,
        )
        self.assertEqual(code, 1)
        self.assertIn("至少需要", output)
        code, _ = self._run(
            command="delete",
            source="runtime",
            level="ERROR",
            category=None,
            grep=None,
            yes=False,
        )
        self.assertEqual(code, 1)
        code, _ = self._run(
            command="delete",
            source="runtime",
            level="ERROR",
            category=None,
            grep=None,
            yes=True,
        )
        self.assertEqual(code, 0)
        text = self.path.read_text(encoding="utf-8")
        self.assertNotIn("下载失败", text)
        self.assertNotIn("原因：连接断开", text)
        self.assertIn("开始发送", text)
        self.assertIn("发送完成", text)
