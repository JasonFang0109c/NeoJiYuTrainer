# SPDX-License-Identifier: MIT
"""CLI 帮助、参数错误与日志句柄生命周期的离线测试。"""

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from NeoJiYuTrainer.Start import Cli as cli
from NeoJiYuTrainer.Start.Parser import COMMANDS, GROUPS


class CliLifecycleTests(unittest.TestCase):
    def setUp(self):
        build = Path("Build")
        build.mkdir(exist_ok=True)
        directory = tempfile.TemporaryDirectory(dir=build, prefix="audit_cli_log_")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.log_path = self.root / "Data" / "Log" / ("Cli-%d.jsonl" % os.getpid())
        self.log = cli.cli_log.CliLog()
        self.addCleanup(self.log.close)
        self.enterContext(patch.object(cli.cli_log, "LOG", self.log))
        self.path_lookup = self.enterContext(
            patch.object(cli, "portable_log_path", return_value=self.log_path)
        )
        self.enterContext(
            patch.object(cli, "configured_minimum_level", return_value="INFO")
        )
        self.dispatch = self.enterContext(
            patch.object(cli, "run_from_cmd", return_value=0)
        )
        # 日志初始化不能迁移或创建仓库里的真实 Data/Log，启动特权也不能
        # 真的去打开本进程令牌。
        self.enterContext(patch.object(cli, "migrate_legacy_logs", return_value=None))
        self.enterContext(
            patch.object(cli.Privileges, "enable_startup_privileges", return_value={})
        )
        self.output = self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(redirect_stderr(io.StringIO()))

    def test_help_at_every_depth_has_no_log_side_effect(self):
        prefixes = [[], *([group] for group in GROUPS)]
        prefixes.extend(
            [group, command]
            for group, commands in COMMANDS.items()
            for command in commands
        )
        prefixes.append(["classroom", "endstudent"])
        for prefix in prefixes:
            for flag in ("-h", "--help"):
                with self.subTest(arguments=[*prefix, flag]):
                    with self.assertRaises(SystemExit) as caught:
                        cli.main([*prefix, flag])
                    self.assertEqual(caught.exception.code, 0)
                    self.path_lookup.assert_not_called()
                    self.dispatch.assert_not_called()
                    self.assertFalse(self.log_path.parent.exists())

    def test_version_has_no_log_side_effect(self):
        for flag in ("-V", "--version"):
            with self.subTest(flag=flag), self.assertRaises(SystemExit) as caught:
                cli.main([flag])
            self.assertEqual(caught.exception.code, 0)
        self.path_lookup.assert_not_called()
        self.dispatch.assert_not_called()
        self.assertFalse(self.log_path.parent.exists())

    def test_licenses_prints_embedded_files_without_starting_cli_services(self):
        directory = self.root / "Licenses"
        qt_directory = directory / "PythonPackages" / "Qt"
        qt_directory.mkdir(parents=True)
        (directory / "Runtime.md").write_text("完整版组件说明", encoding="utf-8")
        (qt_directory / "LICENSE").write_text("Qt 全文 ©", encoding="utf-8")
        with (
            patch.object(cli.sys, "_MEIPASS", self.root, create=True),
            self.assertRaises(SystemExit) as caught,
        ):
            cli.main(["--licenses"])
        self.assertEqual(caught.exception.code, 0)
        output = self.output.getvalue()
        self.assertIn("--- PythonPackages/Qt/LICENSE ---\nQt 全文 ©", output)
        self.assertLess(
            output.index("--- Runtime.md ---"),
            output.index("--- PythonPackages/Qt/LICENSE ---"),
        )
        self.path_lookup.assert_not_called()
        self.dispatch.assert_not_called()

    def test_source_licenses_include_repository_license(self):
        with self.assertRaises(SystemExit) as caught:
            cli.main(["--licenses"])
        self.assertEqual(caught.exception.code, 0)
        output = self.output.getvalue()
        self.assertIn("--- LICENSE ---", output)
        self.assertIn("--- NeoJiYuTrainer/LICENSE ---", output)
        self.assertIn("GNU GENERAL PUBLIC LICENSE", output)

    def test_help_text_used_as_value_still_dispatches_and_logs(self):
        self.assertEqual(
            cli.main(["remote", "message", "-ip", "127.0.0.1", "-msg=--help"]), 0
        )
        self.assertEqual(self.dispatch.call_args.args[0].msg, "--help")
        self.path_lookup.assert_called_once_with()
        self.assertTrue(self.log_path.exists())
        self.assertIsNone(self.log._writer)

    def test_parameter_error_is_logged_and_closes_handle(self):
        for arguments in (["remote"], ["remote", "missing", "--help"]):
            with self.subTest(arguments=arguments):
                with self.assertRaises(SystemExit) as caught:
                    cli.main(arguments)
                self.assertEqual(caught.exception.code, 2)
                self.assertIsNone(self.log._writer)
        self.dispatch.assert_not_called()
        records = [
            json.loads(line)
            for line in self.log_path.read_text(encoding="utf-8").splitlines()
        ]
        self.assertIn("参数解析未通过", [record["message"] for record in records])
        self.assertIn("WARNING", [record["level"] for record in records])

    def test_success_returns_dispatch_status_and_closes_handle(self):
        self.dispatch.return_value = 7
        self.assertEqual(
            cli.main(["remote", "message", "-ip", "127.0.0.1", "-msg", "hi"]), 7
        )
        self.assertIsNone(self.log._writer)
        self.assertIsNone(self.log.path)
        self.log.error("命令结束后的模块日志", "测试")
        records = [
            json.loads(line)
            for line in self.log_path.read_text(encoding="utf-8").splitlines()
        ]
        entries = [
            "\n".join((record["message"], record.get("details", "")))
            for record in records
        ]
        self.assertTrue(any("退出码：7" in entry for entry in entries))
        self.assertFalse(any("命令结束后的模块日志" in entry for entry in entries))

    def test_dispatch_exception_closes_handle(self):
        self.dispatch.side_effect = RuntimeError("handler failed")
        with self.assertRaisesRegex(RuntimeError, "handler failed"):
            cli.main(["remote", "message", "-ip", "127.0.0.1", "-msg", "hi"])
        self.assertTrue(self.log_path.exists())
        self.assertIsNone(self.log._writer)
        records = [
            json.loads(line)
            for line in self.log_path.read_text(encoding="utf-8").splitlines()
        ]
        self.assertIn("exception", [record.get("event") for record in records])


class CliDispatchTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(cli.cli_log, "LOG"))
        self.handlers = {
            name: self.enterContext(
                patch.object(getattr(cli, module), name, return_value=17)
            )
            for module, name in (
                ("shell_cli", "run_shell"),
                ("student_cli", "run_student_command"),
                ("files_cli", "run_file_transfer"),
                ("send_cli", "run_send"),
            )
        }

    def test_each_command_dispatches_to_its_feature(self):
        cases = (
            (["remote", "message", "-msg", "hello"], "run_send"),
            (["remote", "command", "-c", "echo test"], "run_send"),
            (["remote", "device", "--reboot"], "run_send"),
            (["remote", "file", "--file", "fixture.txt"], "run_file_transfer"),
            (["remote", "shell"], "run_shell"),
            (["classroom", "student", "--list"], "run_student_command"),
        )
        for arguments, name in cases:
            if arguments[0] == "remote":
                arguments = [*arguments[:2], "-ip", "127.0.0.1", *arguments[2:]]
            with self.subTest(arguments=arguments):
                for handler in self.handlers.values():
                    handler.reset_mock()
                options = cli.build_group_parser().parse_args(arguments)
                self.assertEqual(cli.run_from_cmd(options), 17)
                self.handlers[name].assert_called_once_with(options)
                for other, handler in self.handlers.items():
                    if other != name:
                        handler.assert_not_called()

    def test_file_conflicts_stop_before_feature_dispatch(self):
        cases = (
            [
                "remote",
                "file",
                "-ip",
                "127.0.0.1",
                "--file",
                "fixture.txt",
                "-c",
                "echo test",
            ],
            [
                "remote",
                "message",
                "-ip",
                "127.0.0.1",
                "-msg",
                "hello",
                "--file-ip",
                "127.0.0.1",
            ],
            [
                "remote",
                "message",
                "-ip",
                "127.0.0.1",
                "-msg",
                "hello",
                "--file-timeout",
                "1",
            ],
        )
        for arguments in cases:
            with self.subTest(arguments=arguments), redirect_stdout(io.StringIO()):
                with self.assertRaises(SystemExit):
                    cli.build_group_parser().parse_args(arguments)
                for handler in self.handlers.values():
                    handler.assert_not_called()


if __name__ == "__main__":
    unittest.main()
