# SPDX-License-Identifier: MIT
"""命令行行为回归：课堂窗口、调试帮助、消息输入、备注解析、学生端参数与终端 EOF。"""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from rich.cells import cell_len

from NeoJiYuTrainer.Features.Classroom import Cli as classroom_cli
from NeoJiYuTrainer.Features.Debug import Cli as debug_cli
from NeoJiYuTrainer.Features.Message import Cli as message_cli
from NeoJiYuTrainer.Features.Message import Service as message_service
from NeoJiYuTrainer.Features.Names import Cli as names_cli
from NeoJiYuTrainer.Features.Settings import Service as settings_service
from NeoJiYuTrainer.Features.Shell import Cli as shell_cli
from NeoJiYuTrainer.Features.Student import Cli as student_cli
from NeoJiYuTrainer.Start import Cli as cli
from NeoJiYuTrainer.Start.Parser import build_group_parser
from NeoJiYuTrainer.Start.StartupNotice import split_startup_notice


class _TempDataCase(unittest.TestCase):
    def setUp(self):
        Path("Build").mkdir(exist_ok=True)
        self._temp = tempfile.TemporaryDirectory(dir="Build")
        self.addCleanup(self._temp.cleanup)
        self.data_dir = Path(self._temp.name) / "Data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        patcher = patch.object(
            settings_service, "portable_data_dir", return_value=self.data_dir
        )
        patcher.start()
        self.addCleanup(patcher.stop)


def _window_arguments(**overrides):
    values = {
        "json": False,
        "window_auto_repair": None,
        "window_interval": None,
        "window_allow_top": None,
        "window_include_fullscreen": None,
        "fake_full": False,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


class ClassroomWindowCliTests(_TempDataCase):
    def test_parser_accepts_window_configuration(self):
        arguments = build_group_parser().parse_args(
            [
                "classroom",
                "window",
                "--auto-repair",
                "off",
                "--interval",
                "5",
                "--allow-top",
                "on",
                "--include-fullscreen",
                "off",
                "--json",
            ]
        )
        self.assertEqual(arguments.command, "window")
        self.assertEqual(arguments.window_auto_repair, "off")
        self.assertEqual(arguments.window_interval, 5)
        self.assertEqual(arguments.window_allow_top, "on")
        self.assertEqual(arguments.window_include_fullscreen, "off")
        self.assertTrue(arguments.json)

    def test_window_command_saves_options_and_prints_json(self):
        output = io.StringIO()
        with redirect_stdout(output):
            code = classroom_cli._window_command(
                _window_arguments(
                    json=True,
                    window_auto_repair="off",
                    window_interval=7,
                    window_allow_top="on",
                    window_include_fullscreen="on",
                ),
                self.data_dir,
            )
        self.assertEqual(code, 0)
        payload = json.loads(output.getvalue())
        self.assertEqual(
            payload,
            {
                "auto_repair": False,
                "interval": 7,
                "allow_top": True,
                "include_fullscreen": True,
            },
        )

    def test_window_command_prints_text_summary_without_changes(self):
        output = io.StringIO()
        with redirect_stdout(output):
            code = classroom_cli._window_command(_window_arguments(), self.data_dir)
        self.assertEqual(code, 0)
        self.assertIn("自动修复", output.getvalue())
        self.assertIn("扫描间隔", output.getvalue())

    def test_window_command_rejects_interval_outside_range(self):
        for value in (0, 11):
            with self.subTest(value=value):
                output = io.StringIO()
                with redirect_stdout(output):
                    code = classroom_cli._window_command(
                        _window_arguments(window_interval=value), self.data_dir
                    )
                self.assertEqual(code, 2)
                self.assertIn("1-10", output.getvalue())

    def test_fake_full_conflicts_with_window_options(self):
        output = io.StringIO()
        with redirect_stdout(output):
            code = classroom_cli._window_command(
                _window_arguments(fake_full=True, window_auto_repair="on"),
                self.data_dir,
            )
        self.assertEqual(code, 2)
        self.assertIn("--fake-full", output.getvalue())

    def test_fake_full_flips_state_and_reports_result(self):
        output = io.StringIO()
        with (
            patch.object(
                classroom_cli.classroom,
                "toggle_fake_full",
                return_value={"enabled": True},
            ) as toggle,
            redirect_stdout(output),
        ):
            code = classroom_cli._window_command(
                _window_arguments(fake_full=True), self.data_dir
            )
        self.assertEqual(code, 0)
        toggle.assert_called_once_with(self.data_dir)
        self.assertIn("已开启", output.getvalue())

    def test_fake_full_closed_reports_success(self):
        output = io.StringIO()
        with (
            patch.object(
                classroom_cli.classroom,
                "toggle_fake_full",
                return_value={"enabled": False},
            ),
            redirect_stdout(output),
        ):
            code = classroom_cli._window_command(
                _window_arguments(fake_full=True), self.data_dir
            )
        self.assertEqual(code, 0)
        self.assertIn("已关闭", output.getvalue())

    def test_fake_full_refused_returns_one(self):
        output = io.StringIO()
        with (
            patch.object(
                classroom_cli.classroom,
                "toggle_fake_full",
                return_value={"enabled": False, "failed": True},
            ),
            redirect_stdout(output),
        ):
            code = classroom_cli._window_command(
                _window_arguments(fake_full=True), self.data_dir
            )
        self.assertEqual(code, 1)
        self.assertIn("尚未锁屏", output.getvalue())

    def test_fake_full_failure_returns_one(self):
        output = io.StringIO()
        with (
            patch.object(
                classroom_cli.classroom,
                "toggle_fake_full",
                side_effect=RuntimeError("宿主未运行"),
            ),
            redirect_stdout(output),
        ):
            code = classroom_cli._window_command(
                _window_arguments(fake_full=True), self.data_dir
            )
        self.assertEqual(code, 1)
        self.assertIn("宿主未运行", output.getvalue())

    def test_run_command_dispatches_window_json(self):
        arguments = build_group_parser().parse_args(
            ["classroom", "window", "--interval", "4", "--json"]
        )
        output = io.StringIO()
        with redirect_stdout(output):
            code = classroom_cli.run_command(arguments)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.getvalue())["interval"], 4)


class DebugCliHelpTests(unittest.TestCase):
    def _run(self, arguments):
        output = io.StringIO()
        with redirect_stdout(output):
            code = debug_cli.run_command(arguments)
        return code, output.getvalue()

    def test_help_topic_prints_only_that_command(self):
        code, output = self._run(SimpleNamespace(command="help", topic="kill"))
        self.assertEqual(code, 0)
        self.assertIn("kill <pid>", output)
        self.assertNotIn("killst", output)

    def test_unknown_help_topic_returns_one(self):
        code, output = self._run(SimpleNamespace(command="help", topic="nope"))
        self.assertEqual(code, 1)
        self.assertIn("未知调试命令", output)


class MessageInputTests(unittest.TestCase):
    def test_blank_message_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "不能为空"):
            message_cli.create_message_packets(
                SimpleNamespace(msg=" \n\t ", msg_file=None)
            )

    def test_stdin_message_decodes_utf8_bom(self):
        fake = SimpleNamespace(buffer=io.BytesIO("\ufeff通知正文".encode("utf-8")))
        with patch.object(message_service.sys, "stdin", fake):
            text = message_service.read_message(SimpleNamespace(msg=None, msg_file="-"))
        self.assertEqual(text, "通知正文")

    def test_stdin_message_rejects_invalid_utf8(self):
        fake = SimpleNamespace(buffer=io.BytesIO(b"\xff\xfe\xfa"))
        with (
            patch.object(message_service.sys, "stdin", fake),
            self.assertRaisesRegex(ValueError, "UTF-8"),
        ):
            message_service.read_message(SimpleNamespace(msg=None, msg_file="-"))

    def test_stdin_message_without_buffer_uses_text_stream(self):
        fake = SimpleNamespace(read=lambda: "纯文本")
        with patch.object(message_service.sys, "stdin", fake):
            text = message_service.read_message(SimpleNamespace(msg=None, msg_file="-"))
        self.assertEqual(text, "纯文本")

    def test_explicit_message_takes_precedence_over_file(self):
        arguments = SimpleNamespace(msg="直接消息", msg_file="不存在的文件")
        self.assertEqual(message_service.read_message(arguments), "直接消息")

    def test_missing_message_source_is_treated_as_empty(self):
        arguments = SimpleNamespace(msg=None, msg_file=None)
        self.assertEqual(message_service.read_message(arguments), "")
        with self.assertRaisesRegex(ValueError, "不能为空"):
            message_cli.create_message_packets(arguments)


class NamesCliTests(_TempDataCase):
    def _run(self, command, **values):
        output = io.StringIO()
        with redirect_stdout(output):
            code = names_cli.run_command(
                SimpleNamespace(command=command, json=False, **values)
            )
        return code, output.getvalue()

    def test_unknown_non_ip_name_returns_one(self):
        code, output = self._run("resolve", target="不存在的名字")
        self.assertEqual(code, 1)
        self.assertIn("未找到设备备注", output)

    def test_raw_ip_and_alias_resolve(self):
        code, output = self._run("resolve", target="10.0.0.7")
        self.assertEqual(code, 0)
        self.assertEqual(output.strip(), "10.0.0.7")
        self.assertEqual(self._run("add", name="讲台机", address="10.0.0.5")[0], 0)
        code, output = self._run("resolve", target="讲台机")
        self.assertEqual(code, 0)
        self.assertEqual(output.strip(), "10.0.0.5")

    def test_list_renders_table_with_chinese_alignment(self):
        code, output = self._run("list")
        self.assertEqual(code, 0)
        self.assertIn("没有设备备注", output)
        self.assertEqual(self._run("add", name="讲台机", address="10.0.0.5")[0], 0)
        self.assertEqual(self._run("add", name="机房", address="10.0.0.1-10")[0], 0)
        code, output = self._run("list")
        self.assertEqual(code, 0)
        self.assertIn("设备备注", output)
        self.assertIn("备注名", output)
        self.assertIn("地址", output)
        self.assertIn("讲台机", output)
        self.assertIn("10.0.0.5", output)
        self.assertIn("机房", output)
        self.assertIn("10.0.0.1-10", output)
        self.assertNotIn("\x1b[", output)
        panel_lines = [
            line for line in output.splitlines() if line.startswith(("+", "|"))
        ]
        self.assertTrue(panel_lines)
        widths = {cell_len(line) for line in panel_lines}
        self.assertEqual(len(widths), 1)

    def test_list_json_output_is_unchanged(self):
        self._run("add", name="讲台机", address="10.0.0.5")
        output = io.StringIO()
        with redirect_stdout(output):
            code = names_cli.run_command(SimpleNamespace(command="list", json=True))
        self.assertEqual(code, 0)
        self.assertEqual(
            json.loads(output.getvalue()),
            [{"name": "讲台机", "address": "10.0.0.5"}],
        )


def _student_arguments(**overrides):
    values = {
        "list": False,
        "student_path": False,
        "ports": False,
        "start_student": False,
        "pid": None,
        "student_exe": None,
        "no_guardian": False,
        "set_student_exe": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


class StudentCliTests(unittest.TestCase):
    def test_conflicting_view_options_return_two(self):
        cases = (
            {"list": True, "ports": True},
            {"list": True, "student_path": True},
            {"list": True, "start_student": True},
            {"start_student": True, "pid": [123]},
            {"set_student_exe": "C:/x.exe", "list": True},
            {"student_exe": "C:/x.exe"},
            {"no_guardian": True, "start_student": True},
        )
        for overrides in cases:
            with self.subTest(overrides=overrides):
                output = io.StringIO()
                with redirect_stdout(output):
                    code = student_cli.run_student_command(
                        _student_arguments(**overrides)
                    )
                self.assertEqual(code, 2)

    def test_unconfirmed_start_returns_one(self):
        output = io.StringIO()
        with (
            patch.object(
                student_cli,
                "start_student_process",
                return_value=[
                    {
                        "success": True,
                        "confirmed": False,
                        "path": "C:/StudentMain.exe",
                        "output": "",
                    }
                ],
            ),
            redirect_stdout(output),
        ):
            code = student_cli._start_student(
                SimpleNamespace(student_exe="C:/StudentMain.exe")
            )
        self.assertEqual(code, 1)
        self.assertIn("没有检测到学生端进程", output.getvalue())

    def test_confirmed_start_returns_zero(self):
        output = io.StringIO()
        with (
            patch.object(
                student_cli,
                "start_student_process",
                return_value=[
                    {
                        "success": True,
                        "confirmed": True,
                        "path": "C:/StudentMain.exe",
                        "output": "started",
                    }
                ],
            ),
            redirect_stdout(output),
        ):
            code = student_cli._start_student(
                SimpleNamespace(student_exe="C:/StudentMain.exe")
            )
        self.assertEqual(code, 0)


class _FakeShellServer:
    """先假装目标连回、输出一段文字，再断开连接。"""

    def __init__(self):
        self.connected = False
        self.polls = 0
        self.sent = []

    def poll(self):
        self.polls += 1
        if self.polls == 2:
            self.connected = True
        if self.polls == 4:
            return "目标输出\n"
        if self.polls >= 5:
            self.connected = False
        return ""

    def send(self, text):
        self.sent.append(text)


class ShellRelayTests(unittest.TestCase):
    def test_stdin_eof_keeps_receiving_until_target_disconnects(self):
        server = _FakeShellServer()
        output = io.StringIO()
        with (
            patch.object(shell_cli.sys, "stdin", io.StringIO("")),
            patch.object(shell_cli, "sleep", lambda _seconds: None),
            redirect_stdout(output),
        ):
            shell_cli.relay_shell(server, "10.0.0.1")
        self.assertGreaterEqual(server.polls, 5)
        self.assertIn("目标输出", output.getvalue())
        self.assertIn("目标已断开", output.getvalue())

    def test_waiting_prompt_is_not_reported_as_connected(self):
        class WaitingServer:
            def __init__(self):
                self.connected = False
                self.polls = 0

            def poll(self):
                self.polls += 1
                if self.polls == 1:
                    return "正在 0.0.0.0:1 等待目标连回…"
                if self.polls == 2:
                    self.connected = True
                    return ""
                if self.polls == 3:
                    self.connected = False
                    return "\n连接已断开\n"
                return ""

            def send(self, text):
                pass

        server = WaitingServer()
        output = io.StringIO()
        with (
            patch.object(shell_cli.sys, "stdin", io.StringIO("")),
            redirect_stdout(output),
        ):
            shell_cli.relay_shell(server, "10.0.0.1")
        text = output.getvalue()
        self.assertIn("等待目标连回", text)
        self.assertEqual(server.polls, 3)
        self.assertEqual(text.count("目标已连回"), 1)
        self.assertIn("目标已断开", text)


class StartupNoticeTests(unittest.TestCase):
    def test_log_arguments_counts_string_file_as_one(self):
        arguments = SimpleNamespace(group="logs", command="export", file="out.log")
        with patch.object(cli.cli_log.LOG, "debug") as debug:
            cli.log_arguments(arguments)
        self.assertIn("file_count=1", debug.call_args.args[2])

    def test_only_first_argument_is_treated_as_startup_notice(self):
        self.assertEqual(
            split_startup_notice(["-r2", "remote", "scan"]),
            ("lost", ["remote", "scan"]),
        )
        self.assertEqual(
            split_startup_notice(["remote", "scan", "-r1"]),
            (None, ["remote", "scan", "-r1"]),
        )
        self.assertEqual(split_startup_notice([]), (None, []))


class CliErrorReportingTests(unittest.TestCase):
    def test_user_facing_oserror_logs_warning_without_traceback(self):
        arguments = SimpleNamespace(group="names", command="list", ip=None)
        output = io.StringIO()
        with (
            patch.object(
                cli.names_cli,
                "run_command",
                side_effect=OSError("备注文件不可读"),
            ),
            patch.object(cli.runtime, "exception") as exception,
            patch.object(cli.cli_log.LOG, "warning") as warning,
            redirect_stdout(output),
        ):
            code = cli.run_from_cmd(arguments)
        self.assertEqual(code, 1)
        self.assertIn("备注文件不可读", output.getvalue())
        warning.assert_called_once()
        exception.assert_not_called()

    def test_unexpected_error_still_records_exception(self):
        arguments = SimpleNamespace(group="names", command="list", ip=None)
        with (
            patch.object(
                cli.names_cli, "run_command", side_effect=RuntimeError("内部错误")
            ),
            patch.object(cli.runtime, "exception") as exception,
            redirect_stdout(io.StringIO()),
        ):
            code = cli.run_from_cmd(arguments)
        self.assertEqual(code, 1)
        exception.assert_called_once()


if __name__ == "__main__":
    unittest.main()
