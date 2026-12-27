# SPDX-License-Identifier: MIT
"""命令行日志子命令的离线测试：多行记录、删除与清空。"""

import io
import re
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from rich.console import Console

import NeoJiYuTrainer.Features.Logs.Cli as logs_cli
from NeoJiYuTrainer.Shared import CliUi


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
        self.assertNotIn("\x1b[", output)

    def test_redirected_blocks_preserve_tabs_and_carriage_returns(self):
        raw = "2026-01-01 00:00:00.000 [1] [MainThread] INFO    x - [文本消息] 带\t制表符\r回车"
        buffer = io.StringIO()
        console = CliUi.make_console(file=buffer)
        logs_cli._print_blocks([[raw]], console=console)
        self.assertEqual(buffer.getvalue(), raw + "\n")

    def test_blocks_keep_text_and_color_by_level_and_category(self):
        with self.path.open(encoding="utf-8") as handle:
            blocks = list(logs_cli._iter_blocks(handle))
        expected = "".join("\n".join(block) + "\n" for block in blocks)
        plain = io.StringIO()
        with redirect_stdout(plain):
            logs_cli._print_blocks(blocks)
        self.assertEqual(plain.getvalue(), expected)
        self.assertNotIn("\x1b[", plain.getvalue())

        buffer = io.StringIO()
        console = Console(
            file=buffer,
            force_terminal=True,
            color_system="standard",
            width=400,
            theme=CliUi.CLI_THEME,
            highlight=False,
            markup=False,
            legacy_windows=False,
            no_color=False,
        )
        logs_cli._print_blocks(blocks, console=console)
        colored = buffer.getvalue()
        self.assertIn("\x1b[", colored)
        stripped = re.sub(r"\x1b\[[0-9;]*m", "", colored)
        self.assertEqual(stripped, expected)
        # 等级与分类对应的片段带样式，而不是给整块随意套色。
        self.assertRegex(colored, r"\x1b\[[0-9;]*mERROR")
        self.assertRegex(colored, r"\x1b\[[0-9;]*m文本消息")
        self.assertIn("[文本消息]", stripped)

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

    def test_export_rejects_hard_link_to_source_log(self):
        target = Path(self.directory.name) / "source-alias.log"
        original = self.path.read_bytes()
        try:
            target.hardlink_to(self.path)
        except OSError as error:
            self.skipTest("当前文件系统不支持硬链接：%s" % error)

        code, output = self._run(
            command="export",
            source="runtime",
            file=str(target),
            level=None,
            category=None,
            grep=None,
        )

        self.assertEqual(code, 1)
        self.assertIn("不能是源日志或它的备份", output)
        self.assertEqual(self.path.read_bytes(), original)

    def test_export_rejects_hard_link_to_log_backup(self):
        backup = logs_cli.backup_paths(self.path)[0]
        backup.write_text("备份日志内容\n", encoding="utf-8")
        target = Path(self.directory.name) / "backup-alias.log"
        original = backup.read_bytes()
        try:
            target.hardlink_to(backup)
        except OSError as error:
            self.skipTest("当前文件系统不支持硬链接：%s" % error)

        code, output = self._run(
            command="export",
            source="runtime",
            file=str(target),
            level=None,
            category=None,
            grep=None,
        )

        self.assertEqual(code, 1)
        self.assertIn("不能是源日志或它的备份", output)
        self.assertEqual(backup.read_bytes(), original)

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
