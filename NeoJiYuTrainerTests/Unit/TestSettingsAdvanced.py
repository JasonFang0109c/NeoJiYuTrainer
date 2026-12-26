# SPDX-License-Identifier: MIT
"""高级配置读写的回归测试。"""

import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from NeoJiYuTrainer.Features.Classroom.Data import SETTINGS_GUARD_FLAGS
from NeoJiYuTrainer.Features.Names import Service as names
from NeoJiYuTrainer.Features.Settings import Data as settings_data
from NeoJiYuTrainer.Features.Settings import Service as settings_service
from NeoJiYuTrainer.Shared import Settings as settings_module


class AdvancedOptionsTests(unittest.TestCase):
    """验证高级配置的默认值、规范化与 INI 落盘。"""

    def setUp(self):
        Path("Build").mkdir(exist_ok=True)
        self._dir = tempfile.TemporaryDirectory(dir="Build")
        self.data_dir = Path(self._dir.name)

    def tearDown(self):
        self._dir.cleanup()

    def _ini_text(self):
        path = self.data_dir / settings_data.SETTINGS_FILE_NAME
        return path.read_text(encoding="utf-16")

    def test_defaults_match_the_upstream_config_window(self):
        options = settings_service.advanced_options(self.data_dir)

        self.assertEqual(
            options,
            {
                "auto_force_kill": False,
                "show_tray_icon": True,
                "disable_watchdog": False,
                "inject_master_helper": False,
                "inject_proc_helper": False,
                "user_self_protect": False,
                "kill_mode": settings_data.KILL_MODE_NT,
                "inject_mode": settings_data.DEFAULT_INJECT_MODE,
                "top_most": False,
                "auto_guard": True,
            },
        )

    def test_saved_values_round_trip(self):
        for key, value in (
            (settings_data.SHOW_TRAY_ICON_SETTINGS_KEY, False),
            (settings_data.DISABLE_WATCHDOG_SETTINGS_KEY, True),
            (settings_data.INJECT_MASTER_HELPER_SETTINGS_KEY, True),
            (settings_data.INJECT_PROC_HELPER_SETTINGS_KEY, True),
            (settings_data.AUTO_FORCE_KILL_SETTINGS_KEY, True),
            (settings_data.TOP_MOST_SETTINGS_KEY, True),
            (settings_data.AUTO_GUARD_SETTINGS_KEY, False),
            (settings_data.USER_SELF_PROTECT_SETTINGS_KEY, True),
            (settings_data.KILL_MODE_SETTINGS_KEY, settings_data.KILL_MODE_TERMINATE),
            (
                settings_data.INJECT_MODE_SETTINGS_KEY,
                settings_data.INJECT_MODE_QUEUE_APC,
            ),
        ):
            result = settings_service.save_advanced_option(key, value, self.data_dir)
            self.assertTrue(result["ok"], result["message"])
        options = settings_service.advanced_options(self.data_dir)
        self.assertFalse(options["show_tray_icon"])
        self.assertTrue(options["disable_watchdog"])
        self.assertTrue(options["inject_master_helper"])
        self.assertTrue(options["inject_proc_helper"])
        self.assertTrue(options["auto_force_kill"])
        self.assertTrue(options["top_most"])
        self.assertEqual(options["kill_mode"], settings_data.KILL_MODE_TERMINATE)
        self.assertEqual(options["inject_mode"], settings_data.INJECT_MODE_QUEUE_APC)
        self.assertFalse(options["auto_guard"])
        self.assertTrue(options["user_self_protect"])

    def test_legacy_kernel_kill_mode_falls_back_to_default(self):
        # 旧版配置可能保存 KernelMode；内核驱动移除后按未知模式回退默认值。
        store = settings_service.portable_settings(self.data_dir)
        store.set_value(settings_data.KILL_MODE_SETTINGS_KEY, "KernelMode")
        store.sync()
        options = settings_service.advanced_options(self.data_dir)
        self.assertEqual(options["kill_mode"], settings_data.DEFAULT_KILL_MODE)

    def test_removed_driver_keys_are_dropped_on_save(self):
        path = self.data_dir / settings_data.SETTINGS_FILE_NAME
        path.write_bytes(
            (
                "[JTSettings]\r\n"
                "AutoGuard=FALSE\r\n"
                "DisableDriver=TRUE\r\n"
                "SelfProtect=TRUE\r\n"
                "KillProcess=KernelMode\r\n"
            ).encode("utf-16")
        )
        store = settings_service.portable_settings(self.data_dir)
        self.assertFalse(store.value(settings_data.AUTO_GUARD_SETTINGS_KEY, True))
        self.assertEqual(
            settings_service.advanced_options(self.data_dir)["kill_mode"],
            settings_data.DEFAULT_KILL_MODE,
        )
        store.set_value(settings_data.TOP_MOST_SETTINGS_KEY, True)
        store.sync()
        self.assertEqual(store.status(), 0)
        text = self._ini_text()
        self.assertNotIn("DisableDriver", text)
        self.assertNotIn("SelfProtect", text)
        self.assertNotIn("KillProcess", text)
        self.assertIn("AutoGuard=FALSE", text)
        self.assertIn("TopMost=TRUE", text)

    def test_unknown_kill_mode_falls_back_to_default(self):
        store = settings_service.portable_settings(self.data_dir)
        store.set_value(settings_data.KILL_MODE_SETTINGS_KEY, "NoSuchMode")
        store.sync()
        options = settings_service.advanced_options(self.data_dir)
        self.assertEqual(options["kill_mode"], settings_data.DEFAULT_KILL_MODE)

    def test_unknown_inject_mode_falls_back_to_default(self):
        store = settings_service.portable_settings(self.data_dir)
        store.set_value(settings_data.INJECT_MODE_SETTINGS_KEY, "NoSuchMode")
        store.sync()
        options = settings_service.advanced_options(self.data_dir)
        self.assertEqual(options["inject_mode"], settings_data.DEFAULT_INJECT_MODE)

    def test_failed_sync_rolls_back_pending_value(self):
        store = settings_service.portable_settings(self.data_dir)
        store.set_value(settings_data.TOP_MOST_SETTINGS_KEY, False)
        store.sync()
        self.assertEqual(store.status(), 0)
        with patch.object(store, "_sync_locked", side_effect=OSError("拒绝写入")):
            store.set_value(settings_data.TOP_MOST_SETTINGS_KEY, True)
            store.sync()
        self.assertNotEqual(store.status(), 0)
        self.assertFalse(store.value(settings_data.TOP_MOST_SETTINGS_KEY, True))
        # 下一次任意成功保存不能把被拒绝的值顺带写进磁盘。
        store.set_value(settings_data.AUTO_GUARD_SETTINGS_KEY, False)
        store.sync()
        self.assertEqual(store.status(), 0)
        text = self._ini_text()
        self.assertIn("TopMost=FALSE", text)
        self.assertNotIn("TopMost=TRUE", text)
        self.assertIn("AutoGuard=FALSE", text)

    def test_lock_file_is_hidden_after_sync(self):
        lock_path = self.data_dir / (settings_data.SETTINGS_FILE_NAME + ".lock")
        lock_path.write_bytes(b"\0")
        self.assertFalse(
            os.stat(lock_path).st_file_attributes & stat.FILE_ATTRIBUTE_HIDDEN
        )
        store = settings_service.portable_settings(self.data_dir)
        store.set_value(settings_data.TOP_MOST_SETTINGS_KEY, True)
        store.sync()
        self.assertEqual(store.status(), 0)
        self.assertTrue(lock_path.is_file())
        self.assertTrue(
            os.stat(lock_path).st_file_attributes & stat.FILE_ATTRIBUTE_HIDDEN
        )

    def test_lowercase_section_and_keys_are_normalized(self):
        path = self.data_dir / settings_data.SETTINGS_FILE_NAME
        path.write_bytes(
            "[jtsettings]\r\nautoguard=false\r\nshowtrayicon=false\r\n"
            "prohibitclosewindow=true\r\n".encode("utf-16")
        )
        store = settings_service.portable_settings(self.data_dir)
        self.assertFalse(store.value(settings_data.AUTO_GUARD_SETTINGS_KEY, True))
        self.assertFalse(store.value(settings_data.SHOW_TRAY_ICON_SETTINGS_KEY, True))
        self.assertTrue(store.value("core/classroom/guard_flags") & 4)
        store.set_value(settings_data.TOP_MOST_SETTINGS_KEY, True)
        store.sync()
        self.assertEqual(store.status(), 0)
        text = self._ini_text()
        lines = [line.strip() for line in text.splitlines()]
        self.assertEqual(lines.count("[JTSettings]"), 1)
        self.assertNotIn("[jtsettings]", text)
        self.assertIn("AutoGuard=false", text)
        self.assertIn("ShowTrayIcon=false", text)
        self.assertIn("TopMost=TRUE", text)

    def test_unknown_setting_key_is_rejected(self):
        store = settings_service.portable_settings(self.data_dir)
        with self.assertRaisesRegex(ValueError, "未知的设置键"):
            store.set_value("core/app/unknown", True)
        store.sync()
        self.assertEqual(store.status(), 0)
        self.assertFalse((self.data_dir / "NeoJiYuTrainer.ini").exists())

    def test_sync_preserves_keys_written_by_another_process(self):
        # 模拟 CLI 在本进程加载之后写入 ShowTrayIcon：GUI 只改 AutoGuard 时
        # 不能把对方刚写进去的键整段覆盖掉。
        store = settings_service.portable_settings(self.data_dir)
        store.set_value(settings_data.AUTO_GUARD_SETTINGS_KEY, False)
        path = self.data_dir / settings_data.SETTINGS_FILE_NAME
        path.write_bytes(
            "[JTSettings]\r\nAutoGuard=TRUE\r\nShowTrayIcon=TRUE\r\n".encode("utf-16")
        )
        store.sync()
        text = self._ini_text()
        self.assertIn("AutoGuard=FALSE", text)
        self.assertIn("ShowTrayIcon=TRUE", text)

    def test_alias_merge_keeps_names_added_by_another_process(self):
        service = names.DeviceAliasService(
            settings=settings_service.portable_settings(self.data_dir)
        )
        service.add("甲", "10.0.0.1")
        path = self.data_dir / settings_data.SETTINGS_FILE_NAME
        path.write_bytes(
            (
                "[JTSettings]\r\n\r\n[DeviceAliases]\r\n甲=10.0.0.1\r\n乙=10.0.0.2\r\n"
            ).encode("utf-16")
        )
        service.remove("甲")
        reloaded = names.DeviceAliasService(
            settings=settings_service.portable_settings(self.data_dir)
        )
        self.assertIsNone(reloaded.match("甲"))
        self.assertEqual(reloaded.match("乙"), ("乙", "10.0.0.2"))

    def test_broken_file_is_backed_up_before_rewrite(self):
        path = self.data_dir / settings_data.SETTINGS_FILE_NAME
        path.write_bytes("没有段的坏配置".encode("utf-8"))
        store = settings_service.portable_settings(self.data_dir)
        self.assertNotEqual(store.status(), 0)
        backup = path.with_name(path.name + ".bad")
        self.assertTrue(backup.is_file())
        self.assertEqual(backup.read_bytes(), "没有段的坏配置".encode("utf-8"))
        store.set_value(settings_data.AUTO_GUARD_SETTINGS_KEY, False)
        store.sync()
        self.assertEqual(store.status(), 0)
        self.assertTrue(path.is_file())

    def test_corrupt_file_is_backed_up_and_warned_once(self):
        path = self.data_dir / settings_data.SETTINGS_FILE_NAME
        raw = "没有段的坏配置".encode("utf-8")
        path.write_bytes(raw)
        with patch("NeoJiYuTrainer.Shared.Settings.runtime.warning") as warning:
            first = settings_service.portable_settings(self.data_dir)
            second = settings_service.portable_settings(self.data_dir)
        warning.assert_called_once()
        self.assertNotEqual(first.status(), 0)
        self.assertEqual(second.status(), first.status())
        self.assertEqual(second.message, first.message)
        backup = path.with_name(path.name + ".bad")
        self.assertEqual(backup.read_bytes(), raw)

    def test_empty_sync_refreshes_values_changed_on_disk(self):
        path = self.data_dir / settings_data.SETTINGS_FILE_NAME
        path.write_bytes("[JTSettings]\r\nAutoGuard=TRUE\r\n".encode("utf-16"))
        store = settings_service.portable_settings(self.data_dir)
        self.assertTrue(store.value(settings_data.AUTO_GUARD_SETTINGS_KEY, True))
        path.write_bytes("[JTSettings]\r\nAutoGuard=FALSE\r\n".encode("utf-16"))
        stat = path.stat()
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
        store.sync()
        self.assertFalse(store.value(settings_data.AUTO_GUARD_SETTINGS_KEY, True))
        reloaded = settings_service.portable_settings(self.data_dir)
        self.assertFalse(reloaded.value(settings_data.AUTO_GUARD_SETTINGS_KEY, True))

    def test_boolean_text_accepts_upstream_and_common_aliases(self):
        for text in ("true", "TRUE", "1", "yes", "on", "是"):
            with self.subTest(text=text):
                self.assertTrue(settings_module.parse_bool(text, False))
        for text in ("false", "FALSE", "0", "no", "off", "否"):
            with self.subTest(text=text):
                self.assertFalse(settings_module.parse_bool(text, True))

    def test_ini_decoder_prefers_gbk_over_mbcs(self):
        class FakeBytes(bytes):
            def decode(self, encoding="utf-8", *args, **kwargs):
                if encoding == "gbk":
                    return "gbk"
                if encoding == "mbcs":
                    return "mbcs"
                raise UnicodeDecodeError("utf-8", b"x", 0, 1, "bad")

        class FakePath:
            def read_bytes(self):
                return FakeBytes(b"x")

        self.assertEqual(settings_module._read_text(FakePath()), "gbk")

    def test_ini_uses_upstream_key_names(self):
        for key, value in (
            (settings_data.KILL_MODE_SETTINGS_KEY, settings_data.KILL_MODE_NT),
            (settings_data.AUTO_FORCE_KILL_SETTINGS_KEY, True),
        ):
            result = settings_service.save_advanced_option(key, value, self.data_dir)
            self.assertTrue(result["ok"], result["message"])
        text = self._ini_text()
        self.assertIn("[JTSettings]", text)
        self.assertIn("KillProcess=NtTerminateProcess", text)
        self.assertIn("AutoForceKill=TRUE", text)

    def test_guard_flags_stay_in_four_upstream_switches(self):
        result = settings_service.save_advanced_option(
            SETTINGS_GUARD_FLAGS, 2 | 4 | 8, self.data_dir
        )
        self.assertTrue(result["ok"], result["message"])
        text = self._ini_text()
        self.assertIn("AllowMonitor=TRUE", text)
        self.assertIn("AllowControl=FALSE", text)
        self.assertIn("ProhibitCloseWindow=TRUE", text)
        self.assertIn("ProhibitKillProcess=TRUE", text)

    def test_aliases_live_in_their_own_section(self):
        store = settings_service.portable_settings(self.data_dir)
        store.set_value("core/device_aliases", {"教室机": "10.0.0.5"})
        store.sync()
        self.assertEqual(store.status(), 0)
        text = self._ini_text()
        self.assertIn("[DeviceAliases]", text)
        self.assertIn("教室机=10.0.0.5", text)
        reloaded = settings_service.portable_settings(self.data_dir)
        self.assertEqual(reloaded.value("core/device_aliases"), {"教室机": "10.0.0.5"})

    def test_saved_option_only_writes_ini(self):
        result = settings_service.save_advanced_option(
            settings_data.AUTO_FORCE_KILL_SETTINGS_KEY, True, self.data_dir
        )
        self.assertTrue(result["ok"], result["message"])
        store = settings_service.portable_settings(self.data_dir)
        self.assertTrue(store.value(settings_data.AUTO_FORCE_KILL_SETTINGS_KEY))
        self.assertTrue((self.data_dir / "NeoJiYuTrainer.ini").is_file())
        self.assertFalse((self.data_dir / "settings.json").exists())

    def test_inject_mode_labels_cover_every_mode(self):
        self.assertEqual(
            sorted(settings_data.INJECT_MODES),
            sorted(settings_data.INJECT_MODE_LABELS),
        )
        self.assertEqual(len(set(settings_data.INJECT_MODE_LABELS.values())), 4)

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
        self.assertEqual(len(set(settings_data.KILL_MODE_LABELS.values())), 2)


if __name__ == "__main__":
    unittest.main()
