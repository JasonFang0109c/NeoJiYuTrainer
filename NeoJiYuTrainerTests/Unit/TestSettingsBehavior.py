# SPDX-License-Identifier: MIT
"""设置命令的路由与失败处理回归测试。"""

import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import NeoJiYuTrainer.Features.Classroom.Service as classroom
import NeoJiYuTrainer.Features.Settings.Cli as settings_cli
from NeoJiYuTrainer.Features.Classroom.Data import (
    SETTINGS_HOST_INTERVAL,
    SETTINGS_INTERVAL,
)
from NeoJiYuTrainer.Features.Settings import Service as settings_service
from NeoJiYuTrainer.Features.Settings.Data import (
    AUTO_GUARD_SETTINGS_KEY,
    STARTUP_HOOK_SETTINGS_KEY,
)


def _set_arguments(key, value):
    return SimpleNamespace(
        command="set",
        key=key,
        value=value,
        kill_mode=None,
        inject_mode=None,
        auto_guard=None,
        disable_watchdog=None,
        auto_force_kill=None,
        disable_driver=None,
        self_protect=None,
    )


class SettingsRoutingTests(unittest.TestCase):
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

    def _run(self, arguments):
        output = io.StringIO()
        with redirect_stdout(output):
            code = settings_cli.run_command(arguments)
        return code, output.getvalue()

    def test_classroom_key_routes_to_classroom_service(self):
        saved = MagicMock(return_value={"ok": True, "message": ""})
        with (
            patch.object(settings_cli.classroom, "save_option", saved),
            patch.object(settings_cli, "save_advanced_option") as advanced,
        ):
            code, _output = self._run(
                _set_arguments("core/classroom/hide_control_window", "off")
            )
        self.assertEqual(code, 0)
        saved.assert_called_once_with("core/classroom/hide_control_window", False)
        advanced.assert_not_called()

    def test_startup_hook_routes_to_startup_hook_service(self):
        saved = MagicMock(return_value={"ok": True, "message": "ok"})
        with (
            patch.object(settings_cli.classroom, "set_startup_hook", saved),
            patch.object(settings_cli, "save_advanced_option") as advanced,
        ):
            code, _output = self._run(_set_arguments(STARTUP_HOOK_SETTINGS_KEY, "on"))
        self.assertEqual(code, 0)
        saved.assert_called_once_with(True)
        advanced.assert_not_called()

    def test_general_key_routes_to_advanced_service(self):
        saved = MagicMock(return_value={"ok": True, "message": ""})
        with (
            patch.object(settings_cli, "save_advanced_option", saved),
            patch.object(settings_cli.classroom, "save_option") as classroom_save,
        ):
            code, _output = self._run(_set_arguments(AUTO_GUARD_SETTINGS_KEY, "off"))
        self.assertEqual(code, 0)
        saved.assert_called_once_with(AUTO_GUARD_SETTINGS_KEY, False)
        classroom_save.assert_not_called()

    def test_classroom_interval_writes_host_milliseconds(self):
        with (
            patch.object(classroom.Native, "reload_settings", return_value=True),
            patch.object(classroom.Native, "set_interval", return_value=True),
        ):
            code, _output = self._run(_set_arguments(SETTINGS_INTERVAL, "6"))
        self.assertEqual(code, 0)
        options = classroom.load_options(self.data_dir)
        self.assertEqual(options["interval"], 6)
        store = settings_service.portable_settings(self.data_dir)
        self.assertEqual(int(store.value(SETTINGS_HOST_INTERVAL, 0)), 6000)

    def test_driver_start_closes_session_when_open_fails(self):
        class FailingDriver:
            def __init__(self):
                self.closed = False

            def install(self):
                pass

            def open(self):
                raise OSError("open failed")

            def close(self):
                self.closed = True

        created = []

        def factory(*_args, **_kwargs):
            item = FailingDriver()
            created.append(item)
            return item

        with tempfile.TemporaryDirectory(dir="Build") as directory:
            path = Path(directory) / "fake.sys"
            path.write_bytes(b"MZ")
            with (
                patch.object(settings_cli, "DriverSession", side_effect=factory),
                patch.object(settings_cli, "default_driver_path", return_value=path),
                patch.object(settings_cli, "driver_policy_note", return_value=""),
            ):
                code, output = self._run(
                    SimpleNamespace(command="driver", start=True, stop=False, kill=None)
                )
        self.assertEqual(code, 1)
        self.assertTrue(created[0].closed)
        self.assertIn("open failed", output)


if __name__ == "__main__":
    unittest.main()
