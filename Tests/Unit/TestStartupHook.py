"""学生端启动时自动加载（LibTDAjust 替换桩）的离线测试。"""

import struct

from NeoJiYuTrainer.Features.Classroom import StartupHook
from NeoJiYuTrainer.Features.Settings import Service as settings_service
from NeoJiYuTrainer.Features.Settings.Data import STARTUP_HOOK_SETTINGS_KEY
from Tests.Fixtures.Offline import OfflineCase


def _fake_pe32(path):
    """写一个只够 _pe_machine 识别的最小 32 位 PE 文件。"""
    data = bytearray(0x100)
    data[0:2] = b"MZ"
    struct.pack_into("<I", data, 0x3C, 0x40)
    data[0x40:0x44] = b"PE\0\0"
    struct.pack_into("<H", data, 0x44, 0x14C)
    path.write_bytes(data)


class StartupHookTests(OfflineCase):
    def setUp(self):
        self.data_dir = self.test_root / ("hook-" + self._testMethodName)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.student_dir = self.data_dir / "Mythware"
        self.student_dir.mkdir()
        self.exe = self.student_dir / "StudentMain.exe"
        _fake_pe32(self.exe)
        self.stub = self.student_dir / StartupHook.STUB_NAME
        self.backup = self.student_dir / StartupHook.BACKUP_NAME
        self.sidecar = self.student_dir / StartupHook.SIDECAR_NAME
        self.stub.write_bytes(b"original-td-adjust")

    def _install(self, **kwargs):
        return StartupHook.install(
            self.data_dir,
            student_exe=self.exe,
            check_running=False,
            **kwargs,
        )

    def test_install_backs_up_original_and_writes_sidecar(self):
        result = self._install()
        self.assertTrue(result["ok"], result["message"])
        self.assertEqual(self.backup.read_bytes(), b"original-td-adjust")
        source_hash = StartupHook._sha256(StartupHook._guard_dll())
        self.assertEqual(StartupHook._sha256(self.stub), source_hash)
        self.assertTrue(self.sidecar.is_file())
        sidecar = StartupHook._read_sidecar(self.sidecar)
        self.assertTrue(sidecar["IniPath"].endswith("NeoJiYuTrainer.ini"))
        self.assertTrue(StartupHook.status(self.data_dir, self.exe)["installed"])

    def test_install_is_idempotent(self):
        self.assertTrue(self._install()["ok"])
        self.assertTrue(self._install()["ok"])
        self.assertEqual(self.backup.read_bytes(), b"original-td-adjust")

    def test_restore_puts_original_back(self):
        self.assertTrue(self._install()["ok"])
        result = StartupHook.restore(self.data_dir, self.exe)
        self.assertTrue(result["ok"], result["message"])
        self.assertEqual(self.stub.read_bytes(), b"original-td-adjust")
        self.assertFalse(self.backup.exists())
        self.assertFalse(self.sidecar.exists())

    def test_install_refuses_foreign_stub(self):
        self.assertTrue(self._install()["ok"])
        self.stub.write_bytes(b"updated-by-jiyu")
        result = self._install()
        self.assertFalse(result["ok"])
        self.assertIn("其他程序", result["message"])

    def test_restore_refuses_foreign_stub(self):
        self.stub.write_bytes(b"not-ours")
        result = StartupHook.restore(self.data_dir, self.exe)
        self.assertFalse(result["ok"])
        self.assertEqual(self.stub.read_bytes(), b"not-ours")

    def test_set_enabled_persists_setting(self):
        result = StartupHook.set_enabled(
            True, self.data_dir, student_exe=self.exe, check_running=False
        )
        self.assertTrue(result["ok"], result["message"])
        options = settings_service.advanced_options(self.data_dir)
        self.assertTrue(options["startup_hook"])
        result = StartupHook.set_enabled(
            False, self.data_dir, student_exe=self.exe, check_running=False
        )
        self.assertTrue(result["ok"], result["message"])
        options = settings_service.advanced_options(self.data_dir)
        self.assertFalse(options["startup_hook"])
        self.assertFalse(
            settings_service.portable_settings(self.data_dir).value(
                STARTUP_HOOK_SETTINGS_KEY, True
            )
        )
