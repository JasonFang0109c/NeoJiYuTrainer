"""原生设置层的单元测试：INI 键映射、取反、毫秒换算与缺库回退。"""

import ctypes
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

import NeoJiYuTrainer.Features.Settings.Native as native
from NeoJiYuTrainer.Features.Classroom import Data as classroom_data
from NeoJiYuTrainer.Features.Settings import Data as settings_data


class _LibraryCase(unittest.TestCase):
    """把假的 DLL 塞进模块全局，避免真的去建文件。"""

    def setUp(self):
        self.data_dir = TemporaryDirectory()
        self.addCleanup(self.data_dir.cleanup)
        self.fake = MagicMock()
        self.fake.JiyuTrainerInit.return_value = 1
        self.fake.JiyuSettingSetBool.return_value = 1
        self.fake.JiyuSettingSetInt.return_value = 1
        self.fake.JiyuSettingSetStr.return_value = 1
        self.fake.JiyuSettingGetInt.return_value = 7
        self.fake.JiyuSettingGetBool.return_value = 1
        self.fake.JiyuSettingHas.return_value = 1
        patches = [
            patch.object(native, "_LIBRARY", self.fake),
            patch.object(native, "_LOAD_FAILED", False),
            patch.object(native, "_INITIALIZED", None),
        ]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)

    @property
    def root(self):
        return Path(self.data_dir.name)


class MirrorTests(_LibraryCase):
    def test_bool_key_is_written_directly(self):
        self.assertTrue(
            native.mirror(settings_data.DISABLE_DRIVER_SETTINGS_KEY, True, self.root)
        )
        self.fake.JiyuSettingSetBool.assert_called_once_with("DisableDriver", 1)

    def test_tray_icon_is_inverted(self):
        self.assertTrue(
            native.mirror(settings_data.SHOW_TRAY_ICON_SETTINGS_KEY, True, self.root)
        )
        self.fake.JiyuSettingSetBool.assert_called_once_with("DoNotShowTrayIcon", 0)

    def test_interval_is_written_in_milliseconds(self):
        self.assertTrue(native.mirror(classroom_data.SETTINGS_INTERVAL, 3, self.root))
        self.fake.JiyuSettingSetInt.assert_called_once_with("CKInterval", 3000)

    def test_mode_keys_are_written_as_text(self):
        self.assertTrue(
            native.mirror(
                settings_data.KILL_MODE_SETTINGS_KEY,
                settings_data.KILL_MODE_NT,
                self.root,
            )
        )
        self.fake.JiyuSettingSetStr.assert_called_once_with(
            "KillProcess", settings_data.KILL_MODE_NT
        )

    def test_unknown_key_is_ignored(self):
        self.assertFalse(native.mirror("core/app/unknown", 1, self.root))
        self.fake.JiyuSettingSetBool.assert_not_called()

    def test_missing_library_reports_false(self):
        with (
            patch.object(native, "_LIBRARY", None),
            patch.object(native, "_LOAD_FAILED", True),
        ):
            self.assertFalse(
                native.mirror(
                    settings_data.DISABLE_DRIVER_SETTINGS_KEY, True, self.root
                )
            )


class ReaderTests(_LibraryCase):
    def test_get_int_returns_default_without_library(self):
        with (
            patch.object(native, "_LIBRARY", None),
            patch.object(native, "_LOAD_FAILED", True),
        ):
            self.assertEqual(native.get_int("CKInterval", 3100, self.root), 3100)

    def test_get_int_forwards_to_the_library(self):
        self.assertEqual(native.get_int("CKInterval", 3100, self.root), 7)
        self.fake.JiyuSettingGetInt.assert_called_once_with("CKInterval", 3100)

    def test_get_str_reads_the_buffer(self):
        def fill(name, buffer, capacity):
            buffer.value = "NtTerminateProcess"
            return 1

        self.fake.JiyuSettingGetStr.side_effect = fill
        self.assertEqual(native.get_str("KillProcess", self.root), "NtTerminateProcess")

    def test_has_and_set_bool_forward(self):
        self.assertTrue(native.has("DisableDriver", self.root))
        self.assertTrue(native.set_bool("DisableDriver", True, self.root))
        self.fake.JiyuSettingHas.assert_called_once_with("DisableDriver")
        self.fake.JiyuSettingSetBool.assert_called_once_with("DisableDriver", 1)

    def test_init_only_runs_once_per_directory(self):
        native.init(self.root)
        native.init(self.root)
        self.fake.JiyuTrainerInit.assert_called_once()


class HotkeyTests(unittest.TestCase):
    def test_converts_code_to_modifiers_and_key(self):
        fake = MagicMock()

        def convert(code, modifiers, key):
            modifiers._obj.value = 3
            key._obj.value = 68
            return 1

        fake.JiyuHotkeyToKeyCode.side_effect = convert
        with (
            patch.object(native, "_LIBRARY", fake),
            patch.object(native, "_LOAD_FAILED", False),
        ):
            self.assertEqual(native.hotkey_to_key_code(1604), (3, 68))

    def test_unknown_code_returns_none(self):
        fake = MagicMock()
        fake.JiyuHotkeyToKeyCode.return_value = 0
        with (
            patch.object(native, "_LIBRARY", fake),
            patch.object(native, "_LOAD_FAILED", False),
        ):
            self.assertIsNone(native.hotkey_to_key_code(1))

    def test_missing_library_returns_none(self):
        with (
            patch.object(native, "_LIBRARY", None),
            patch.object(native, "_LOAD_FAILED", True),
        ):
            self.assertIsNone(native.hotkey_to_key_code(1604))


class LayoutTests(unittest.TestCase):
    def test_text_length_is_a_sane_buffer(self):
        self.assertGreaterEqual(native.TEXT_LENGTH, 64)
        self.assertEqual(ctypes.sizeof(ctypes.c_void_p) in native.DLL_NAMES, True)


if __name__ == "__main__":
    unittest.main()
