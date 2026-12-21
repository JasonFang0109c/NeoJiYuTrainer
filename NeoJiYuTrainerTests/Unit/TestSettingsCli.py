# SPDX-License-Identifier: MIT
"""设置命令行新增子命令的离线测试。"""

import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import NeoJiYuTrainer.Features.Settings.Cli as settings_cli
from NeoJiYuTrainer.Features.Settings.Data import (
    CLOSE_BEHAVIOR_SETTINGS_KEY,
    HOTKEY_SHOW_HIDE_SETTINGS_KEY,
    LOG_LEVEL_SETTINGS_KEY,
    THEME_ACCENT_SETTINGS_KEY,
    TOP_MOST_SETTINGS_KEY,
    WINDOW_MATERIAL_SETTINGS_KEY,
)


class _Saved:
    def __init__(self):
        self.calls = []

    def __call__(self, key, value):
        self.calls.append((key, value))
        return {"ok": True, "message": ""}


class SettingsCliTests(unittest.TestCase):
    def _run(self, **values):
        output = io.StringIO()
        with redirect_stdout(output):
            code = settings_cli.run_command(SimpleNamespace(**values))
        return code, output.getvalue()

    def test_appearance_saves_selected_values(self):
        saved = _Saved()
        with patch.object(settings_cli, "save_advanced_option", saved):
            code, _ = self._run(
                command="appearance",
                accent="orange",
                material="solid",
                close_behavior="quit",
                top_most="on",
            )
        self.assertEqual(code, 0)
        self.assertEqual(
            saved.calls,
            [
                (THEME_ACCENT_SETTINGS_KEY, "orange"),
                (WINDOW_MATERIAL_SETTINGS_KEY, "solid"),
                (CLOSE_BEHAVIOR_SETTINGS_KEY, "quit"),
                (TOP_MOST_SETTINGS_KEY, True),
            ],
        )

    def test_appearance_rejects_empty_request(self):
        code, output = self._run(
            command="appearance",
            accent=None,
            material=None,
            close_behavior=None,
            top_most=None,
        )
        self.assertEqual(code, 1)
        self.assertIn("至少需要", output)

    def test_hotkey_validates_and_saves(self):
        saved = _Saved()
        with patch.object(settings_cli, "save_advanced_option", saved):
            code, _ = self._run(command="hotkey", show_hide="Ctrl+Alt+D", fake_full="")
        self.assertEqual(code, 0)
        self.assertEqual(
            saved.calls,
            [
                (HOTKEY_SHOW_HIDE_SETTINGS_KEY, "Ctrl+Alt+D"),
                (settings_cli.HOTKEY_FAKE_FULL_SETTINGS_KEY, ""),
            ],
        )

    def test_hotkey_rejects_invalid_text(self):
        code, output = self._run(command="hotkey", show_hide="Ctrl+", fake_full=None)
        self.assertEqual(code, 1)
        self.assertIn("格式无效", output)

    def test_log_level_saves_normalized_value(self):
        saved = _Saved()
        with patch.object(settings_cli, "save_advanced_option", saved):
            code, _ = self._run(command="log-level", level="WARNING")
        self.assertEqual(code, 0)
        self.assertEqual(saved.calls, [(LOG_LEVEL_SETTINGS_KEY, "WARNING")])

    def test_set_rejects_unknown_key(self):
        with self.assertRaises(RuntimeError):
            settings_cli.run_command(
                SimpleNamespace(
                    command="set", key="core/app/auto_gaurd", value="on", kill_mode=None
                )
            )

    def test_set_normalizes_kill_mode_alias(self):
        saved = _Saved()
        with patch.object(settings_cli, "save_advanced_option", saved):
            code, _ = self._run(
                command="set",
                key="core/app/kill_mode",
                value="terminate",
                kill_mode=None,
            )
        self.assertEqual(code, 0)
        self.assertEqual(
            saved.calls,
            [(settings_cli.KILL_MODE_SETTINGS_KEY, settings_cli.KILL_MODE_TERMINATE)],
        )

    def test_set_rejects_debug_log_level_in_normal_build(self):
        with (
            patch.object(settings_cli, "save_advanced_option", _Saved()),
            self.assertRaises(ValueError),
        ):
            self._run(
                command="set",
                key="core/app/log_level",
                value="DEBUG",
                kill_mode=None,
            )

    def test_set_rejects_removed_kernel_kill_mode(self):
        with (
            patch.object(settings_cli, "save_advanced_option", _Saved()),
            self.assertRaises(ValueError),
        ):
            self._run(
                command="set",
                key="core/app/kill_mode",
                value="kernel",
                kill_mode=None,
            )

    def test_user_self_protect_flag_saves_setting(self):
        saved = _Saved()
        with patch.object(settings_cli, "save_advanced_option", saved):
            code, _ = self._run(
                command="set",
                key=None,
                value=None,
                kill_mode=None,
                inject_mode=None,
                auto_guard=None,
                disable_watchdog=None,
                auto_force_kill=None,
                user_self_protect="on",
            )
        self.assertEqual(code, 0)
        self.assertEqual(
            saved.calls,
            [(settings_cli.USER_SELF_PROTECT_SETTINGS_KEY, True)],
        )

    def test_uninstall_requires_yes(self):
        code, output = self._run(command="uninstall", yes=False)
        self.assertEqual(code, 1)
        self.assertIn("--yes", output)

    def test_uninstall_source_run_stops_guard_without_deleting_python(self):
        with (
            patch.object(
                settings_cli.classroom, "guard_status", return_value={"loaded": False}
            ),
            patch.object(settings_cli.classroom.Native, "close"),
            patch.object(settings_cli.sys, "frozen", False, create=True),
        ):
            code, output = self._run(command="uninstall", yes=True)
        self.assertEqual(code, 0)
        self.assertIn("源码运行", output)

    def test_uninstall_script_uses_utf8_for_unicode_exe_path(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            exe = root / "NeoJiYuTrainer-中文.exe"
            exe.write_bytes(b"MZ")
            temp = root / "tmp"
            temp.mkdir()
            with (
                patch.object(
                    settings_cli.classroom,
                    "guard_status",
                    return_value={"loaded": False},
                ),
                patch.object(settings_cli.classroom.Native, "close"),
                patch.object(settings_cli.sys, "frozen", True, create=True),
                patch.object(settings_cli.sys, "executable", str(exe)),
                patch.object(
                    settings_cli.tempfile, "gettempdir", return_value=str(temp)
                ),
                patch.object(settings_cli.subprocess, "Popen") as popen,
            ):
                code, _output = self._run(command="uninstall", yes=True)
            self.assertEqual(code, 0)
            script = temp / "NeoJiYuTrainer-uninstall.bat"
            text = script.read_text(encoding="utf-8")
            self.assertIn("chcp 65001", text)
            self.assertIn("NeoJiYuTrainer-中文.exe", text)
            popen.assert_called_once()

    def test_clear_data_requires_yes_and_removes_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "Data"
            target.mkdir()
            (target / "NeoJiYuTrainer.ini").write_text("{}", encoding="utf-8")
            with (
                patch.object(settings_cli, "portable_data_dir", return_value=target),
                patch.object(settings_cli.cli_log.LOG, "close"),
            ):
                code, output = self._run(command="clear-data", yes=False)
                self.assertEqual(code, 1)
                self.assertIn("--yes", output)
                self.assertTrue(target.exists())
                code, _ = self._run(command="clear-data", yes=True)
                self.assertEqual(code, 0)
                self.assertFalse(target.exists())
