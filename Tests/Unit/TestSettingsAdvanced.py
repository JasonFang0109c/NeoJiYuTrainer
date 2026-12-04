"""高级配置读写的回归测试。"""

import pathlib
import tempfile
import unittest
from pathlib import Path

from NeoJiYuTrainer.Features.Settings import Data as settings_data
from NeoJiYuTrainer.Features.Settings import Service as settings_service


class AdvancedOptionsTests(unittest.TestCase):
    """验证十二项高级配置的默认值、规范化与落盘。"""

    def setUp(self):
        Path("Build").mkdir(exist_ok=True)
        self._dir = tempfile.TemporaryDirectory(dir="Build")
        self.data_dir = Path(self._dir.name)

    def tearDown(self):
        self._dir.cleanup()

    def test_defaults_match_the_upstream_config_window(self):
        options = settings_service.advanced_options(self.data_dir)

        self.assertEqual(
            options,
            {
                "disable_driver": False,
                "self_protect": True,
                "auto_force_kill": False,
                "show_tray_icon": True,
                "disable_watchdog": False,
                "inject_master_helper": False,
                "inject_proc_helper": False,
                "kill_mode": settings_data.KILL_MODE_NT,
                "inject_mode": settings_data.DEFAULT_INJECT_MODE,
                "top_most": False,
                "antivirus_disable_driver": True,
                "auto_guard": True,
            },
        )

    def test_saved_values_round_trip(self):
        for key, value in (
            (settings_data.SELF_PROTECT_SETTINGS_KEY, False),
            (settings_data.DISABLE_DRIVER_SETTINGS_KEY, True),
            (settings_data.SHOW_TRAY_ICON_SETTINGS_KEY, False),
            (settings_data.DISABLE_WATCHDOG_SETTINGS_KEY, True),
            (settings_data.INJECT_MASTER_HELPER_SETTINGS_KEY, True),
            (settings_data.INJECT_PROC_HELPER_SETTINGS_KEY, True),
            (settings_data.AUTO_FORCE_KILL_SETTINGS_KEY, True),
            (settings_data.TOP_MOST_SETTINGS_KEY, True),
            (settings_data.ANTIVIRUS_DRIVER_SETTINGS_KEY, False),
            (settings_data.AUTO_GUARD_SETTINGS_KEY, False),
            (settings_data.KILL_MODE_SETTINGS_KEY, settings_data.KILL_MODE_KERNEL),
            (
                settings_data.INJECT_MODE_SETTINGS_KEY,
                settings_data.INJECT_MODE_QUEUE_APC,
            ),
        ):
            result = settings_service.save_advanced_option(key, value, self.data_dir)
            self.assertTrue(result["ok"], result["message"])
        options = settings_service.advanced_options(self.data_dir)
        self.assertFalse(options["self_protect"])
        self.assertTrue(options["disable_driver"])
        self.assertFalse(options["show_tray_icon"])
        self.assertTrue(options["disable_watchdog"])
        self.assertTrue(options["inject_master_helper"])
        self.assertTrue(options["inject_proc_helper"])
        self.assertTrue(options["auto_force_kill"])
        self.assertTrue(options["top_most"])
        self.assertEqual(options["kill_mode"], settings_data.KILL_MODE_KERNEL)
        self.assertEqual(options["inject_mode"], settings_data.INJECT_MODE_QUEUE_APC)
        self.assertFalse(options["antivirus_disable_driver"])

    def test_unknown_kill_mode_falls_back_to_default(self):
        settings_service.portable_settings(self.data_dir).set_value(
            settings_data.KILL_MODE_SETTINGS_KEY, "NoSuchMode"
        )
        options = settings_service.advanced_options(self.data_dir)
        self.assertEqual(options["kill_mode"], settings_data.DEFAULT_KILL_MODE)

    def test_unknown_inject_mode_falls_back_to_default(self):
        settings_service.portable_settings(self.data_dir).set_value(
            settings_data.INJECT_MODE_SETTINGS_KEY, "NoSuchMode"
        )
        options = settings_service.advanced_options(self.data_dir)
        self.assertEqual(options["inject_mode"], settings_data.DEFAULT_INJECT_MODE)

    def test_broken_file_is_backed_up_before_rewrite(self):
        path = self.data_dir / settings_data.SETTINGS_FILE_NAME
        path.write_text('{"core": ', encoding="utf-8")
        store = settings_service.portable_settings(self.data_dir)
        self.assertNotEqual(store.status(), 0)
        backup = path.with_name(path.name + ".bad")
        self.assertTrue(backup.is_file())
        self.assertEqual(backup.read_text(encoding="utf-8"), '{"core": ')
        store.set_value(settings_data.AUTO_GUARD_SETTINGS_KEY, False)
        store.sync()
        self.assertEqual(store.status(), 0)
        self.assertTrue(path.is_file())

    def test_inject_mode_labels_cover_every_mode(self):
        self.assertEqual(
            sorted(settings_data.INJECT_MODES),
            sorted(settings_data.INJECT_MODE_LABELS),
        )
        self.assertEqual(len(set(settings_data.INJECT_MODE_LABELS.values())), 3)

    def test_inject_mode_names_match_the_injection_layer(self):
        # 设置层与注入层的字符串必须一致，否则选了界面上也传不下去。
        from NeoJiYuTrainer.System.Windows import Guard as guard

        self.assertEqual(settings_data.INJECT_MODES, guard.INJECT_MODES)
        self.assertEqual(settings_data.INJECT_MODE_LABELS, guard.INJECT_MODE_LABELS)
        self.assertEqual(settings_data.DEFAULT_INJECT_MODE, guard.DEFAULT_INJECT_MODE)

    def test_kill_mode_labels_cover_every_mode(self):
        self.assertEqual(
            sorted(settings_data.KILL_MODES),
            sorted(settings_data.KILL_MODE_LABELS),
        )
        self.assertEqual(len(set(settings_data.KILL_MODE_LABELS.values())), 3)

    def test_saved_option_only_writes_json(self):
        result = settings_service.save_advanced_option(
            settings_data.DISABLE_DRIVER_SETTINGS_KEY, True, self.data_dir
        )
        self.assertTrue(result["ok"], result["message"])
        store = settings_service.portable_settings(self.data_dir)
        self.assertTrue(store.value(settings_data.DISABLE_DRIVER_SETTINGS_KEY))
        self.assertFalse((pathlib.Path(self.data_dir) / "NeoJiYuTrainer.ini").exists())


if __name__ == "__main__":
    unittest.main()
