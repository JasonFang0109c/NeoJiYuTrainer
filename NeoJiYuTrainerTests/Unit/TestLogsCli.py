# SPDX-License-Identifier: MIT
"""CLI 运行日志测试：旧格式兼容、多来源读取、导出及安全清理。"""

import io
import json
import os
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
from NeoJiYuTrainer.Shared.Logs.Events import EventFactory
from NeoJiYuTrainer.Shared.Logs.Files import EventWriter, active_path
from NeoJiYuTrainer.Start.Parser import build_group_parser


def _entry(level, category, message, details=""):
    """按历史 Python 文本格式拼一条记录，续行使用四空格缩进。"""
    text = (
        "2026-01-01 00:00:00.000 [1] [MainThread] %-7s "
        "NeoJiYuTrainer.Test:1 - [%s] %s" % (level, category, message)
    )
    if details:
        text += "\n    " + details.replace("\n", "\n    ")
    return text


def _append(directory, source, level, category, message, details="", **kwargs):
    """创建并关闭一条 PID 作用域 JSONL 记录。"""
    factory = EventFactory(source)
    writer = EventWriter(directory, source, factory=factory)
    record = factory.create(
        level,
        category,
        message,
        details,
        event=kwargs.get("event", ""),
        attrs=kwargs.get("attrs"),
    )
    writer.append(record)
    writer.close()
    return writer.path


class LogsCliTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.log_dir = Path(self.directory.name)
        self.path = active_path(self.log_dir, "gui", os.getpid())
        self.path1 = _append(
            self.log_dir,
            "gui",
            "INFO",
            "文本消息",
            "开始发送",
            "目标：10.0.0.1",
        )
        self.path2 = _append(
            self.log_dir,
            "gui",
            "ERROR",
            "文件传送",
            "下载失败",
            "原因：连接断开",
            event="file.transfer.failed",
        )
        _append(self.log_dir, "gui", "INFO", "文本消息", "发送完成")
        self.patch = patch.object(logs_cli, "portable_log_path", return_value=self.path)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.addCleanup(self.directory.cleanup)
        self.addCleanup(logs_cli.cli_log.close)

    def _run(self, **values):
        defaults = {
            "source": "runtime",
            "level": None,
            "category": None,
            "grep": None,
            "include_backups": False,
        }
        defaults.update(values)
        output = io.StringIO()
        with redirect_stdout(output):
            code = logs_cli.run_command(SimpleNamespace(**defaults))
        return code, output.getvalue()

    def test_parser_accepts_all_sources_backups_and_jsonl_export(self):
        parser = build_group_parser()
        tail = parser.parse_args(
            ["logs", "tail", "--source", "all", "--include-backups"]
        )
        self.assertEqual(tail.source, "all")
        self.assertTrue(tail.include_backups)
        export = parser.parse_args(
            [
                "logs",
                "export",
                "--source",
                "guard",
                "--include-backups",
                "--format",
                "jsonl",
                "--file",
                "out.jsonl",
            ]
        )
        self.assertEqual(export.format, "jsonl")
        self.assertEqual(export.source, "guard")

    def test_tail_filters_jsonl_and_keeps_details(self):
        code, output = self._run(command="tail", limit=10, level="INFO")
        self.assertEqual(code, 0)
        self.assertIn("开始发送", output)
        self.assertIn("目标：10.0.0.1", output)
        self.assertIn("发送完成", output)
        self.assertNotIn("下载失败", output)
        self.assertNotIn("\x1b[", output)

    def test_tail_can_read_legacy_text_without_rewriting_it(self):
        legacy = self.log_dir / "Runtime.log"
        legacy_text = _entry("WARNING", "设置", "旧记录", "历史详情") + "\n"
        legacy.write_text(legacy_text, encoding="utf-8")
        code, output = self._run(command="tail", limit=20, grep="历史详情")
        self.assertEqual(code, 0)
        self.assertIn("旧记录", output)
        self.assertEqual(legacy.read_text(encoding="utf-8"), legacy_text)

    def test_tail_merges_all_sources(self):
        _append(self.log_dir, "cli", "WARNING", "命令行", "CLI 记录")
        code, output = self._run(command="tail", source="all", limit=20)
        self.assertEqual(code, 0)
        self.assertIn("开始发送", output)
        self.assertIn("CLI 记录", output)

    def test_include_backups_is_opt_in(self):
        backup = self.path.with_name("Runtime-%d-old1.jsonl" % os.getpid())
        factory = EventFactory("gui")
        writer = EventWriter(self.log_dir, "gui", factory=factory)
        writer.close()
        backup.write_text(
            json.dumps(
                factory.create("INFO", "文本消息", "轮转记录"),
                ensure_ascii=False,
                separators=(",", ":"),
            )
            + "\n",
            encoding="utf-8",
        )
        code, output = self._run(command="tail", limit=20)
        self.assertEqual(code, 0)
        self.assertNotIn("轮转记录", output)
        code, output = self._run(command="tail", limit=20, include_backups=True)
        self.assertEqual(code, 0)
        self.assertIn("轮转记录", output)

    def test_export_text_preserves_details(self):
        target = self.log_dir / "out.txt"
        code, _ = self._run(
            command="export", file=str(target), level="ERROR", format="text"
        )
        self.assertEqual(code, 0)
        text = target.read_text(encoding="utf-8")
        self.assertIn("下载失败", text)
        self.assertIn("原因：连接断开", text)
        self.assertNotIn("开始发送", text)

    def test_export_jsonl_is_valid_and_excludes_reader_metadata(self):
        target = self.log_dir / "out.jsonl"
        code, _ = self._run(
            command="export", file=str(target), format="jsonl", level="ERROR"
        )
        self.assertEqual(code, 0)
        record = json.loads(target.read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(record["event"], "file.transfer.failed")
        self.assertEqual(record["source"], "gui")
        self.assertNotIn("_path", record)
        self.assertNotIn("_line", record)

    def test_export_rejects_hard_link_to_source_log(self):
        target = self.log_dir / "source-alias.jsonl"
        original = self.path.read_bytes()
        try:
            target.hardlink_to(self.path)
        except OSError as error:
            self.skipTest("当前文件系统不支持硬链接：%s" % error)
        code, output = self._run(command="export", file=str(target), format="jsonl")
        self.assertEqual(code, 1)
        self.assertIn("不能是源日志或它的备份", output)
        self.assertEqual(self.path.read_bytes(), original)

    def test_export_rejects_hard_link_to_log_backup(self):
        backup = self.path.with_name("Runtime-%d-old1.jsonl" % os.getpid())
        backup.write_text("{}\n", encoding="utf-8")
        target = self.log_dir / "backup-alias.jsonl"
        original = backup.read_bytes()
        try:
            target.hardlink_to(backup)
        except OSError as error:
            self.skipTest("当前文件系统不支持硬链接：%s" % error)
        code, output = self._run(command="export", file=str(target), format="jsonl")
        self.assertEqual(code, 1)
        self.assertIn("不能是源日志或它的备份", output)
        self.assertEqual(backup.read_bytes(), original)

    def test_clear_requires_yes_and_skips_active_writer(self):
        # 目标来源有进程持有锁时必须跳过；释放后再清理成功。
        active_writer = EventWriter(self.log_dir, "gui")
        self.addCleanup(active_writer.close)
        code, output = self._run(command="clear", source="runtime", yes=False)
        self.assertEqual(code, 1)
        self.assertIn("--yes", output)
        self.assertTrue(self.path.exists())
        code, output = self._run(command="clear", source="runtime", yes=True)
        self.assertEqual(code, 0)
        self.assertIn("跳过 1 个活动进程", output)
        self.assertTrue(self.path.exists())
        active_writer.close()
        code, _ = self._run(command="clear", source="runtime", yes=True)
        self.assertEqual(code, 0)
        self.assertFalse(self.path.exists())

    def test_delete_requires_filter_and_removes_matching_record(self):
        code, output = self._run(command="delete", source="runtime", yes=True)
        self.assertEqual(code, 1)
        self.assertIn("至少需要", output)
        code, output = self._run(
            command="delete", source="runtime", level="ERROR", yes=False
        )
        self.assertEqual(code, 1)
        self.assertIn("--yes", output)
        code, _ = self._run(command="delete", source="runtime", level="ERROR", yes=True)
        self.assertEqual(code, 0)
        records = [
            json.loads(line)
            for line in self.path.read_text(encoding="utf-8").splitlines()
        ]
        messages = [record["message"] for record in records]
        self.assertNotIn("下载失败", messages)
        self.assertIn("开始发送", messages)
        self.assertIn("发送完成", messages)

    def test_export_does_not_create_future_log_or_damage_existing_target(self):
        reserved = self.log_dir / "Net-5779-old1.jsonl"
        status, _ = self._run(command="export", file=str(reserved), format="jsonl")
        self.assertEqual(status, 1)
        self.assertFalse(reserved.exists())
        target = self.log_dir / "report.txt"
        target.write_bytes(b"previous export")
        with patch("os.replace", side_effect=PermissionError("文件正在使用")):
            status, _ = self._run(command="export", file=str(target), format="text")
        self.assertEqual(status, 1)
        self.assertEqual(target.read_bytes(), b"previous export")
        self.assertFalse(list(self.log_dir.glob("*.tmp")))

    def test_redirected_records_keep_tabs_and_carriage_returns(self):
        record = {"level": "INFO", "message": "带\t制表符\r回车"}
        buffer = io.StringIO()
        console = CliUi.make_console(file=buffer)
        logs_cli._print_records([record], console=console)
        self.assertIn(record["message"], buffer.getvalue())

    def test_legacy_records_keep_details_and_color_by_level_and_category(self):
        legacy = self.log_dir / "Runtime.log"
        text = _entry("ERROR", "文本消息", "带详情", "连接失败")
        legacy.write_text(text + "\n", encoding="utf-8")
        records = logs_cli._matching_records("runtime", grep="带详情")
        self.assertEqual(len(records), 1)
        expected = logs_cli.render_text(records[0]) + "\n"
        self.assertIn("连接失败", expected)
        plain = io.StringIO()
        with redirect_stdout(plain):
            logs_cli._print_records(records)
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
        logs_cli._print_records(records, console=console)
        colored = buffer.getvalue()
        self.assertIn("\x1b[", colored)
        stripped = re.sub(r"\x1b\[[0-9;]*m", "", colored)
        self.assertEqual(stripped, expected)
        self.assertRegex(colored, r"\x1b\[[0-9;]*mERROR")
        self.assertRegex(colored, r"\x1b\[[0-9;]*m文本消息")


if __name__ == "__main__":
    unittest.main()
