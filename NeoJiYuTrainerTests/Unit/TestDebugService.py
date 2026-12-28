# SPDX-License-Identifier: MIT
"""调试命令的离线测试：命令表、参数映射与危险操作的调用链。"""

import unittest
from contextlib import redirect_stdout
from io import StringIO
from types import SimpleNamespace
from unittest.mock import Mock, patch

from NeoJiYuTrainer.Features.Debug import Cli as debug_cli
from NeoJiYuTrainer.Features.Debug import Service as debug
from NeoJiYuTrainer.Features.Debug.Data import COMMANDS


class DebugHelpTests(unittest.TestCase):
    def test_help_lists_all_supported_commands(self):
        text = debug.help_text()
        for command in COMMANDS:
            self.assertIn(command.name, text)
        self.assertNotIn("ssss", text)
        self.assertNotIn("sssr", text)
        self.assertNotIn("unloaddrv", text)
        self.assertNotIn("floaddrv", text)

    def test_unknown_and_empty_commands_report_usage(self):
        self.assertFalse(debug.run_command("")["ok"])
        unknown = debug.run_command("no-such-command")
        self.assertFalse(unknown["ok"])
        self.assertIn("未知命令", unknown["message"])

    def test_removed_driver_commands_are_unknown(self):
        for name in ("unloaddrv", "floaddrv"):
            with self.subTest(name=name):
                result = debug.run_command(name)
                self.assertFalse(result["ok"])
                self.assertIn("未知命令", result["message"])


class DebugProcessTests(unittest.TestCase):
    def test_kill_uses_native_terminate(self):
        outcome = {"success": True, "output": "已结束"}
        with patch.object(debug.process, "nt_terminate_process", return_value=outcome):
            result = debug.run_command("kill 1234")
        self.assertTrue(result["ok"])
        self.assertIn("1234", result["message"])

    def test_kill_reports_failure(self):
        outcome = {"success": False, "output": "拒绝访问"}
        with (
            patch.object(debug.process, "nt_terminate_process", return_value=outcome),
            patch.object(debug.process, "is_process_alive", return_value=False),
            patch.object(debug.process, "remote_exit_process") as remote,
        ):
            result = debug.run_command("kill 1234")
        self.assertFalse(result["ok"])
        self.assertIn("拒绝访问", result["message"])
        remote.assert_not_called()

    def test_kill_rejects_removed_extra_arguments(self):
        with patch.object(debug.process, "nt_terminate_process") as native:
            result = debug.run_command("kill 1234 kernel")
        self.assertFalse(result["ok"])
        self.assertIn("用法", result["message"])
        native.assert_not_called()

    def test_kill_falls_back_to_injected_exit(self):
        outcome = {"success": False, "output": "拒绝访问"}
        fallback = {
            "success": True,
            "gone": True,
            "output": "已通过注入退出兜底结束",
            "injected": True,
        }
        context = debug.DebugContext(data_dir="D:/Data")
        with (
            patch.object(debug.process, "nt_terminate_process", return_value=outcome),
            patch.object(debug.process, "is_process_alive", return_value=True),
            patch.object(debug.process, "process_creation_time", return_value=123),
            patch.object(
                debug.process, "remote_exit_process", return_value=fallback
            ) as remote,
            patch.object(
                debug, "advanced_options", return_value={"inject_mode": "Auto"}
            ),
        ):
            result = debug.run_command("kill 1234", context)
        self.assertTrue(result["ok"])
        self.assertIn("注入退出兜底", result["message"])
        remote.assert_called_once_with(1234, 123, 1, 2.5, inject_mode="Auto")

    def test_kill_does_not_inject_critical_process(self):
        outcome = {"success": False, "output": "拒绝结束关键系统进程", "critical": True}
        with (
            patch.object(debug.process, "nt_terminate_process", return_value=outcome),
            patch.object(debug.process, "remote_exit_process") as remote,
        ):
            result = debug.run_command("kill 4", debug.DebugContext())
        self.assertFalse(result["ok"])
        self.assertIn("关键", result["message"])
        remote.assert_not_called()

    def test_jypasswd_accepts_gui_style_force_flag(self):
        with (
            patch.object(debug, "portable_data_dir", return_value="D:/Data"),
            patch.object(
                debug.classroom,
                "read_password",
                return_value={"password": "secret", "error": ""},
            ) as read,
        ):
            result = debug.run_command("jypasswd --force-knock")
        self.assertTrue(result["ok"])
        self.assertIn("secret", result["message"])
        read.assert_called_once_with(force=True, data_dir="D:/Data")

    def test_jypasswd_uses_context_data_dir(self):
        with patch.object(
            debug.classroom,
            "read_password",
            return_value={"password": "secret", "error": ""},
        ) as read:
            result = debug.run_command(
                "jypasswd", debug.DebugContext(data_dir="D:/Custom")
            )
        self.assertTrue(result["ok"])
        read.assert_called_once_with(force=False, data_dir="D:/Custom")

    def test_jypasswd_does_not_write_password_to_log(self):
        with (
            patch.object(debug, "portable_data_dir", return_value="D:/Data"),
            patch.object(
                debug.classroom,
                "read_password",
                return_value={"password": "secret-pass", "error": ""},
            ),
            patch.object(debug, "runtime", Mock()) as runtime,
        ):
            result = debug.run_command("jypasswd")
        self.assertTrue(result["ok"])
        self.assertIn("secret-pass", result["message"])
        self.assertNotIn("secret-pass", repr(runtime.mock_calls))

    def test_unload_netfilter_passes_data_dir(self):
        result = {"ok": True, "message": "已卸载"}
        with patch.object(
            debug.classroom, "uninstall_net_filter", return_value=result
        ) as unload:
            output = debug.run_command(
                "unload-netfilter", debug.DebugContext(data_dir="D:/Custom")
            )
        self.assertTrue(output["ok"])
        unload.assert_called_once_with("D:/Custom")

    def test_unload_netfilter_defaults_to_portable_data_dir(self):
        result = {"ok": True, "message": "已卸载"}
        with (
            patch.object(debug, "portable_data_dir", return_value="D:/Data"),
            patch.object(
                debug.classroom, "uninstall_net_filter", return_value=result
            ) as unload,
        ):
            output = debug.run_command("unload-netfilter")
        self.assertTrue(output["ok"])
        unload.assert_called_once_with("D:/Data")

    def test_findps_matches_exact_name(self):
        rows = [
            {"pid": 1, "name": "explorer.exe"},
            {"pid": 2, "name": "StudentMain.exe"},
        ]
        with patch.object(debug.process, "list_processes", return_value=rows):
            result = debug.run_command("findps StudentMain.exe")
        self.assertTrue(result["ok"])
        self.assertIn("PID 2", result["message"])

    def test_sst_schedules_and_cancels(self):
        completed = SimpleNamespace(returncode=0, stdout="", stderr="")
        with patch.object(
            debug.windows_command, "run_windows_command", return_value=completed
        ) as run:
            self.assertTrue(debug.run_command("sst 60")["ok"])
            self.assertTrue(debug.run_command("sst -c")["ok"])
        self.assertEqual(
            run.call_args_list[0].args[0][:3], ["shutdown.exe", "/s", "/f"]
        )
        self.assertEqual(run.call_args_list[1].args[0], ["shutdown.exe", "/a"])

    def test_fuljydrv_calls_generic_service_removal(self):
        with patch.object(
            debug, "_stop_delete_service", return_value="已停止并删除 TDFileFilter 服务"
        ) as remove:
            result = debug.run_command("fuljydrv")
        self.assertTrue(result["ok"])
        remove.assert_called_once_with("TDFileFilter")

    def test_delete_service_registry_keys_removes_service_and_legacy_keys(self):
        with patch.object(
            debug.Native, "delete_registry_tree", return_value=0
        ) as delete:
            debug._delete_service_registry_keys("TDFileFilter")
        self.assertEqual(
            [call.args[0] for call in delete.call_args_list],
            [
                r"SYSTEM\CurrentControlSet\Services\TDFileFilter",
                r"SYSTEM\CurrentControlSet\Enum\Root\LEGACY_TDFILEFILTER",
            ],
        )

    def test_delete_service_registry_keys_raises_unexpected_error(self):
        with (
            patch.object(debug.Native, "delete_registry_tree", return_value=5),
            self.assertRaises(OSError),
        ):
            debug._delete_service_registry_keys("TDFileFilter")


class _FakeSession:
    def __init__(self):
        self.boomed = 0
        self.stopped = 0
        self.forced = 0
        self.detached = 0
        self.unlocked = 0

    def unlock_keyboard(self):
        self.unlocked += 1
        return True

    def boom(self, cancel_event=None):
        self.boomed += 1
        return True

    def stop(self, cancel_event=None):
        self.stopped += 1

    def force_stop(self, cancel_event=None):
        self.forced += 1
        return True

    def detach(self):
        self.detached += 1


class DebugGuardTests(unittest.TestCase):
    def setUp(self):
        self.session = _FakeSession()
        self.cleared = 0

        def clear():
            self.cleared += 1

        self.context = debug.DebugContext(
            guard_sessions=(self.session,), on_guard_stopped=clear
        )

    def test_ss_booms_and_clears(self):
        result = debug.run_command("ss", self.context)
        self.assertTrue(result["ok"])
        self.assertEqual(self.session.boomed, 1)
        self.assertEqual(self.cleared, 1)

    def test_ckend_stops_and_clears(self):
        result = debug.run_command("ckend", self.context)
        self.assertTrue(result["ok"])
        self.assertEqual(self.session.stopped, 1)
        self.assertEqual(self.cleared, 1)

    def test_ckend_detaches_temporarily_attached_session(self):
        with patch.object(debug.classroom, "attach_guard", return_value=self.session):
            result = debug.run_command(
                "ckend", debug.DebugContext(on_guard_stopped=lambda: None)
            )
        self.assertTrue(result["ok"])
        self.assertEqual(self.session.stopped, 1)
        self.assertEqual(self.session.detached, 1)

    def test_uj_detaches_temporarily_attached_session(self):
        with (
            patch.object(debug.classroom, "attach_guard", return_value=self.session),
            patch.object(
                debug.classroom,
                "force_stop_guard",
                return_value={"boomed": 0, "stopped": 1},
            ),
        ):
            result = debug.run_command(
                "uj", debug.DebugContext(on_guard_stopped=lambda: None)
            )
        self.assertTrue(result["ok"])
        self.assertEqual(self.session.detached, 1)

    def test_ukt_requests_keyboard_unlock(self):
        result = debug.run_command("ukt", self.context)
        self.assertTrue(result["ok"])
        self.assertEqual(self.session.unlocked, 1)

    def test_uj_force_stops_and_clears(self):
        with patch.object(
            debug.classroom,
            "force_stop_guard",
            return_value={"boomed": 1, "stopped": 1},
        ):
            result = debug.run_command("uj", self.context)
        self.assertTrue(result["ok"])
        self.assertEqual(self.cleared, 1)

    def test_attack_and_config_navigate_pages(self):
        opened = []
        context = debug.DebugContext(open_page=opened.append)
        self.assertTrue(debug.run_command("attack", context)["ok"])
        self.assertTrue(debug.run_command("config", context)["ok"])
        self.assertEqual(opened, ["remote", "settings"])

    def test_gui_only_commands_report_without_context(self):
        for name in ("attack", "config", "hide"):
            with self.subTest(name=name):
                result = debug.run_command(name, debug.DebugContext())
                self.assertFalse(result["ok"])
                self.assertIn("图形界面", result["message"])


class DebugCliTests(unittest.TestCase):
    def _run(self, arguments):
        output = StringIO()
        with redirect_stdout(output):
            code = debug_cli.run_command(arguments)
        return code, output.getvalue()

    def test_help_prints_command_table(self):
        code, output = self._run(SimpleNamespace(command="help"))
        self.assertEqual(code, 0)
        self.assertIn("killst", output)
        self.assertIn("fuljydrv", output)

    def test_jypasswd_cli_does_not_log_password(self):
        arguments = SimpleNamespace(command="jypasswd", force_knock=False)
        with (
            patch.object(
                debug,
                "run_command",
                return_value={"ok": True, "message": "解锁密码：secret-pass"},
            ),
            patch.object(debug_cli.cli_log, "LOG", Mock()) as log,
        ):
            code, output = self._run(arguments)
        self.assertEqual(code, 0)
        self.assertIn("secret-pass", output)
        self.assertNotIn("secret-pass", repr(log.mock_calls))

    def test_kill_maps_arguments_to_command_line(self):
        arguments = SimpleNamespace(command="kill", pid=42)
        with patch.object(
            debug, "run_command", return_value={"ok": True, "message": "ok"}
        ) as run:
            code, output = self._run(arguments)
        self.assertEqual(code, 0)
        self.assertEqual(run.call_args.args[0], "kill 42")
        self.assertIn("ok", output)

    def test_cli_does_not_duplicate_service_logging(self):
        arguments = SimpleNamespace(command="killst")
        with (
            patch.object(
                debug, "run_command", return_value={"ok": True, "message": "ok"}
            ),
            patch.object(debug_cli.cli_log, "LOG", Mock()) as log,
        ):
            code, _output = self._run(arguments)
        self.assertEqual(code, 0)
        log.info.assert_not_called()
        log.warning.assert_not_called()

    def test_guard_command_failure_still_logs_debug_and_continues(self):
        class _Session:
            def unlock_keyboard(self):
                raise OSError("句柄失效")

        context = debug.DebugContext(guard_sessions=(_Session(),))
        with patch.object(debug.runtime, "debug") as debug_log:
            result = debug.run_command("ukt", context)
        self.assertFalse(result["ok"])
        self.assertTrue(
            any(call.args[1].endswith("失败") for call in debug_log.call_args_list)
        )


if __name__ == "__main__":
    unittest.main()
