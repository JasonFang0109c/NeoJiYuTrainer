# SPDX-License-Identifier: MIT
"""课堂防护命令行启停走宿主注入/卸载的回归测试。"""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from NeoJiYuTrainer.Features.Classroom import Cli as classroom_cli
from NeoJiYuTrainer.Features.Classroom.Data import DEFAULT_GUARD_FLAGS


def _arguments(**overrides):
    values = {
        "json": True,
        "flags": None,
        "allow_monitor": None,
        "allow_control": None,
        "block_close": None,
        "block_terminate": None,
        "hide_window": None,
        "auto_repair": None,
        "band_all": None,
        "monitor_run": None,
        "start": False,
        "stop": False,
        "boom": False,
        "force_stop": False,
        "unload_netfilter": False,
        "status": False,
        "unlock_keyboard": False,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


class ClassroomCliHostTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data_dir = Path(self.temp.name) / "Data"
        self.data_dir.mkdir()

    def test_start_requests_host_and_releases_management(self):
        session = Mock()
        result = {
            "pid": 4321,
            "flags": DEFAULT_GUARD_FLAGS,
            "inject_mode": "Auto",
            "inject_path": "Host",
            "status": {"failed": 0, "source_label": "INI"},
            "sessions": [session],
            "skipped": [],
        }
        with (
            patch.object(
                classroom_cli.classroom, "start_guard", return_value=result
            ) as start_guard,
            patch.object(
                classroom_cli.classroom.Native, "host_bye", return_value=True
            ) as host_bye,
            patch.object(
                classroom_cli.classroom.Native, "stop", return_value=True
            ) as stop,
            redirect_stdout(io.StringIO()) as buffer,
        ):
            code = classroom_cli._guard_command(_arguments(start=True), self.data_dir)
        self.assertEqual(code, 0)
        start_guard.assert_called_once_with(DEFAULT_GUARD_FLAGS, self.data_dir)
        session.detach.assert_called_once_with()
        host_bye.assert_called_once_with()
        stop.assert_called_once_with()
        payload = json.loads(buffer.getvalue())
        self.assertEqual(payload["pid"], 4321)
        self.assertEqual(payload["inject_path"], "Host")
        self.assertEqual(payload["sessions"], 1)
        self.assertTrue(payload["running"])

    def test_stop_unloads_through_host_without_injection(self):
        output = io.StringIO()
        with (
            patch.object(classroom_cli.classroom, "student_pid", return_value=17600),
            patch.object(
                classroom_cli.classroom,
                "guard_status",
                return_value={"loaded": True},
            ),
            patch.object(
                classroom_cli.classroom.Native, "available", return_value=True
            ),
            patch.object(
                classroom_cli.classroom.Native, "init", return_value=True
            ) as init,
            patch.object(
                classroom_cli.classroom.Native, "attach", return_value=True
            ) as attach,
            patch.object(
                classroom_cli.classroom.Native, "unload_virus", return_value=True
            ) as unload_virus,
            patch.object(classroom_cli.classroom.Native, "close") as close,
            patch.object(
                classroom_cli.classroom, "write_host_ini", return_value=True
            ) as write_host_ini,
            redirect_stdout(output),
        ):
            code = classroom_cli._guard_command(_arguments(stop=True), self.data_dir)
        self.assertEqual(code, 0)
        write_host_ini.assert_called_once_with(self.data_dir)
        init.assert_called_once()
        self.assertEqual(init.call_args.args[0], self.data_dir)
        attach.assert_called_once_with(17600)
        unload_virus.assert_called_once_with()
        close.assert_called_once_with()
        payload = json.loads(output.getvalue())
        self.assertEqual(payload, {"stopped": True, "pid": 17600, "sessions": 1})

    def test_run_command_forwards_portable_data_dir(self):
        arguments = SimpleNamespace(command="window")
        with (
            patch.object(
                classroom_cli.settings_service,
                "portable_data_dir",
                return_value=self.data_dir,
            ),
            patch.object(classroom_cli, "_window_command", return_value=0) as window,
        ):
            self.assertEqual(classroom_cli.run_command(arguments), 0)
        window.assert_called_once_with(arguments, self.data_dir)

    def test_password_command_passes_data_dir(self):
        arguments = SimpleNamespace(force_knock=True)
        result = {"password": "secret", "source": "knock", "error": ""}
        with (
            patch.object(
                classroom_cli.classroom, "read_password", return_value=result
            ) as read_password,
            redirect_stdout(io.StringIO()),
        ):
            code = classroom_cli._password_command(arguments, self.data_dir)
        self.assertEqual(code, 0)
        read_password.assert_called_once_with(force=True, data_dir=self.data_dir)

    def test_unload_netfilter_passes_data_dir(self):
        output = io.StringIO()
        with (
            patch.object(
                classroom_cli.classroom,
                "uninstall_net_filter",
                return_value={"ok": True, "message": "已解除网络控制"},
            ) as uninstall,
            redirect_stdout(output),
        ):
            code = classroom_cli._guard_command(
                _arguments(unload_netfilter=True), self.data_dir
            )
        self.assertEqual(code, 0)
        uninstall.assert_called_once_with(self.data_dir)
        self.assertEqual(json.loads(output.getvalue())["message"], "已解除网络控制")

    def test_stop_reports_host_unload_failure_and_closes_host(self):
        output = io.StringIO()
        with (
            patch.object(classroom_cli.classroom, "student_pid", return_value=17600),
            patch.object(
                classroom_cli.classroom,
                "guard_status",
                return_value={"loaded": True},
            ),
            patch.object(
                classroom_cli.classroom.Native, "available", return_value=True
            ),
            patch.object(classroom_cli.classroom.Native, "init", return_value=True),
            patch.object(classroom_cli.classroom.Native, "attach", return_value=True),
            patch.object(
                classroom_cli.classroom.Native, "unload_virus", return_value=False
            ),
            patch.object(classroom_cli.classroom.Native, "close") as close,
            patch.object(classroom_cli.classroom, "write_host_ini", return_value=True),
            redirect_stdout(output),
        ):
            code = classroom_cli._guard_command(_arguments(stop=True), self.data_dir)
        self.assertEqual(code, 1)
        close.assert_called_once_with()
        self.assertIn("宿主未能确认卸载", output.getvalue())

    def test_stop_without_loaded_guard_reports_not_found(self):
        output = io.StringIO()
        with (
            patch.object(classroom_cli.classroom, "student_pid", return_value=17600),
            patch.object(
                classroom_cli.classroom,
                "guard_status",
                return_value={"loaded": False},
            ),
            patch.object(classroom_cli.classroom.Native, "init") as init,
            redirect_stdout(output),
        ):
            code = classroom_cli._guard_command(_arguments(stop=True), self.data_dir)
        self.assertEqual(code, 1)
        init.assert_not_called()
        self.assertIn("没有找到已注入的课堂防护", output.getvalue())


if __name__ == "__main__":
    unittest.main()
