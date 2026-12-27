# SPDX-License-Identifier: MIT
"""命令行端到端工作流测试：通过 main 入口完成设置、课堂窗口、备注与消息发送。"""

import io
import json
import os
import shutil
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest.mock import patch

from rich.cells import cell_len

import NeoJiYuTrainer.Features.Classroom.Service as classroom_service
import NeoJiYuTrainer.Features.Send.Cli as send_cli
import NeoJiYuTrainer.Features.Settings.Service as settings_service
import NeoJiYuTrainer.Shared.Logs.Cli as cli_log
from NeoJiYuTrainer.Start import Cli as cli
from NeoJiYuTrainerTests.Fixtures.Offline import OfflineCase


class CliWorkflowTests(OfflineCase):
    def setUp(self):
        self.data_dir = self.test_root / "Data"
        shutil.rmtree(self.data_dir, ignore_errors=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.log_path = self.data_dir / "Log" / ("Cli-%d.jsonl" % os.getpid())
        self.enterContext(patch.object(cli, "migrate_legacy_logs", return_value=None))
        self.enterContext(
            patch.object(cli, "portable_log_path", return_value=self.log_path)
        )
        self.enterContext(
            patch.object(cli, "configured_minimum_level", return_value="INFO")
        )
        self.enterContext(
            patch.object(
                settings_service, "portable_data_dir", return_value=self.data_dir
            )
        )
        self.enterContext(
            patch.object(cli.Privileges, "enable_startup_privileges", return_value={})
        )
        self.addCleanup(cli_log.close)

    def _run(self, arguments):
        output = io.StringIO()
        with redirect_stdout(output):
            code = cli.main(arguments)
        return code, output.getvalue()

    def test_settings_show_sections_and_json_stay_consistent(self):
        code, output = self._run(["settings", "show"])
        self.assertEqual(code, 0)
        for title in ("核心设置", "课堂助手", "运行日志", "界面与快捷键"):
            self.assertIn(title, output)
        for key in (
            "core/app/auto_guard",
            "core/classroom/interval",
            "core/app/log_level",
            "gui/theme/accent",
        ):
            self.assertIn(key, output)
        self.assertIn("设置项", output)
        self.assertIn("当前值", output)
        self.assertNotIn("\x1b[", output)
        panel_lines = [
            line for line in output.splitlines() if line.startswith(("+", "|"))
        ]
        self.assertTrue(panel_lines)
        self.assertEqual(len({cell_len(line) for line in panel_lines}), 1)

    def test_cli_runtime_logs_use_pid_scoped_jsonl(self):
        code, _ = self._run(["settings", "show"])
        self.assertEqual(code, 0)
        records = [
            json.loads(line)
            for line in self.log_path.read_text(encoding="utf-8").splitlines()
        ]
        self.assertTrue(records)
        self.assertTrue(all(record["source"] == "cli" for record in records))
        self.assertTrue(all(record["pid"] == os.getpid() for record in records))
        self.assertIn("命令行启动", [record["message"] for record in records])

    def test_settings_set_and_show_round_trip(self):
        code, output = self._run(["settings", "set", "core/app/auto_guard", "off"])
        self.assertEqual(code, 0)
        self.assertIn("core/app/auto_guard = False", output)
        code, output = self._run(["settings", "show", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(output)
        self.assertFalse(payload["advanced"]["auto_guard"])
        self.assertFalse(settings_service.advanced_options(self.data_dir)["auto_guard"])

    def test_classroom_window_interval_persists(self):
        with (
            patch.object(
                classroom_service.Native, "reload_settings", return_value=True
            ),
            patch.object(classroom_service.Native, "set_interval", return_value=True),
        ):
            code, output = self._run(
                ["classroom", "window", "--interval", "6", "--json"]
            )
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output)["interval"], 6)
        self.assertEqual(classroom_service.load_options(self.data_dir)["interval"], 6)

    def test_names_crud_and_resolve(self):
        code, output = self._run(["names", "add", "讲台机", "10.0.0.8"])
        self.assertEqual(code, 0)
        self.assertIn("已添加", output)
        code, output = self._run(["names", "list", "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(
            json.loads(output), [{"name": "讲台机", "address": "10.0.0.8"}]
        )
        code, output = self._run(["names", "resolve", "讲台机"])
        self.assertEqual(code, 0)
        self.assertEqual(output.strip(), "10.0.0.8")
        code, output = self._run(["names", "remove", "讲台机"])
        self.assertEqual(code, 0)
        self.assertIn("已删除", output)
        code, output = self._run(["names", "list", "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output), [])

    def test_message_from_utf8_stdin_is_sent(self):
        sent = {}

        def fake_send(packets, target, port, loops, interval, report=None):
            sent["packets"] = packets
            sent["target"] = target
            sent["port"] = port
            item = SimpleNamespace(
                host=target,
                ok=True,
                state=SimpleNamespace(text="已发送"),
                sent=len(packets),
            )
            return SimpleNamespace(deliveries=[item], failed=[])

        fake_stdin = SimpleNamespace(
            buffer=io.BytesIO("\ufeff通知正文".encode("utf-8"))
        )
        with (
            patch.object(send_cli, "send_tracked", side_effect=fake_send),
            patch.object(cli.sys, "stdin", fake_stdin),
        ):
            code, output = self._run(
                ["remote", "message", "-ip", "10.0.0.5", "--msg-file", "-"]
            )
        self.assertEqual(code, 0)
        self.assertEqual(sent["target"], "10.0.0.5")
        self.assertEqual(len(sent["packets"]), 1)
        self.assertEqual(self.message_text(sent["packets"][0]), "通知正文")
        self.assertIn("全部未发现异常", output)

    def test_blank_message_fails_without_sending(self):
        with patch.object(send_cli, "send_tracked") as send:
            code, output = self._run(
                ["remote", "message", "-ip", "10.0.0.5", "-msg", "   "]
            )
        self.assertEqual(code, 1)
        self.assertIn("消息内容不能为空", output)
        send.assert_not_called()

    def test_debug_help_topic_via_main(self):
        code, output = self._run(["debug", "help", "kill"])
        self.assertEqual(code, 0)
        self.assertIn("kill <pid>", output)
        code, output = self._run(["debug", "help", "no-such-topic"])
        self.assertEqual(code, 1)
        self.assertIn("未知调试命令", output)


if __name__ == "__main__":
    __import__("unittest").main()
