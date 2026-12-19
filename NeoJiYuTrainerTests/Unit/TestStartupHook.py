# SPDX-License-Identifier: MIT
"""学生端启动时自动加载（LibTDAjust 替换桩）的离线测试。"""

import struct
from unittest.mock import patch

from NeoJiYuTrainer.Features.Classroom import StartupHook
from NeoJiYuTrainer.Features.Settings import Service as settings_service
from NeoJiYuTrainer.Features.Settings.Data import STARTUP_HOOK_SETTINGS_KEY
from NeoJiYuTrainer.Features.Student.Data import STUDENT_EXE_SETTINGS_KEY
from NeoJiYuTrainerTests.Fixtures.Offline import OfflineCase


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

    def test_install_replaces_original_while_student_is_running(self):
        """原组件运行时可以先改名备份，启用无需强制先结束学生端。"""
        running = [{"pid": 17600, "name": "StudentMain.exe", "path": str(self.exe)}]
        with patch.object(StartupHook, "_running_students", return_value=running):
            result = StartupHook.install(self.data_dir, student_exe=self.exe)
        self.assertTrue(result["ok"], result["message"])
        self.assertEqual(self.backup.read_bytes(), b"original-td-adjust")
        self.assertEqual(
            StartupHook._sha256(self.stub),
            StartupHook._sha256(StartupHook._guard_dll()),
        )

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

    def _new_source(self, name, content):
        path = self.data_dir / name
        path.write_bytes(content)
        return path

    def test_upgrade_replaces_owned_old_stub(self):
        """程序升级后，旧版本写的桩要自动换成新 DLL，而不是报“被修改”。"""
        self.assertTrue(self._install()["ok"])
        new_source = self._new_source("GuardX86-new.dll", b"new-guard-binary")
        with patch.object(StartupHook, "_guard_dll", return_value=new_source):
            state = StartupHook.status(self.data_dir, self.exe)
            self.assertTrue(state["installed"])
            self.assertTrue(state["upgrade_available"])
            result = self._install()
        self.assertTrue(result["ok"], result["message"])
        self.assertEqual(self.stub.read_bytes(), b"new-guard-binary")
        # 旧桩不能顶替真正的极域原组件。
        self.assertEqual(self.backup.read_bytes(), b"original-td-adjust")
        with patch.object(StartupHook, "_guard_dll", return_value=new_source):
            result = StartupHook.restore(self.data_dir, self.exe)
        self.assertTrue(result["ok"], result["message"])
        self.assertEqual(self.stub.read_bytes(), b"original-td-adjust")

    def test_restore_accepts_old_stub_after_upgrade(self):
        """升级后还没重新安装时，侧车记录的哈希仍能证明桩属于本项目。"""
        self.assertTrue(self._install()["ok"])
        new_source = self._new_source("GuardX86-new.dll", b"new-guard-binary")
        with patch.object(StartupHook, "_guard_dll", return_value=new_source):
            result = StartupHook.restore(self.data_dir, self.exe)
        self.assertTrue(result["ok"], result["message"])
        self.assertEqual(self.stub.read_bytes(), b"original-td-adjust")

    def test_ensure_restores_backup_when_stub_missing(self):
        """关闭自加载后如果桩被删但备份还在，启动时要把原组件装回去。"""
        self.assertTrue(self._install()["ok"])
        self.stub.unlink()
        with patch.object(StartupHook, "_student_executable", return_value=self.exe):
            result = StartupHook.ensure(self.data_dir)
        self.assertTrue(result["ok"], result["message"])
        self.assertEqual(self.stub.read_bytes(), b"original-td-adjust")
        self.assertFalse(self.backup.exists())

    def test_failed_upgrade_restores_original_stub_on_verify_failure(self):
        """升级时写入损坏的新 DLL 不能把原组件留在备份里让学生端缺文件。"""
        self.assertTrue(self._install()["ok"])
        new_source = self._new_source("GuardX86-broken.dll", b"new-guard-binary")

        def write_broken(reader, writer, _length=0):
            writer.write(b"broken")

        with (
            patch.object(StartupHook, "_guard_dll", return_value=new_source),
            patch.object(StartupHook.shutil, "copyfileobj", side_effect=write_broken),
        ):
            result = self._install()
        self.assertFalse(result["ok"])
        self.assertEqual(self.stub.read_bytes(), b"original-td-adjust")

    def test_failed_upgrade_restores_original_stub_on_sidecar_failure(self):
        """侧车写不进去时旧桩已被覆盖，同样要恢复原组件而不是留下空缺。"""
        self.assertTrue(self._install()["ok"])
        new_source = self._new_source("GuardX86-new.dll", b"new-guard-binary")
        with (
            patch.object(StartupHook, "_guard_dll", return_value=new_source),
            patch.object(
                StartupHook, "_write_sidecar", side_effect=OSError("磁盘已满")
            ),
        ):
            result = self._install()
        self.assertFalse(result["ok"])
        self.assertEqual(self.stub.read_bytes(), b"original-td-adjust")

    def test_set_enabled_rolls_back_install_when_setting_save_fails(self):
        """设置写入失败时撤销刚安装的桩并返回失败，界面开关与文件状态一致。"""
        with patch.object(
            StartupHook,
            "save_advanced_option",
            return_value={"ok": False, "message": "写入失败"},
        ):
            result = StartupHook.set_enabled(
                True, self.data_dir, student_exe=self.exe, check_running=False
            )
        self.assertFalse(result["ok"])
        self.assertIn("写入失败", result["message"])
        self.assertEqual(self.stub.read_bytes(), b"original-td-adjust")

    def test_set_enabled_rolls_back_disable_when_setting_save_fails(self):
        """关闭时设置写入失败要把防护桩重新装回，保持与旧设置一致。"""
        self.assertTrue(self._install()["ok"])
        with patch.object(
            StartupHook,
            "save_advanced_option",
            return_value={"ok": False, "message": "写入失败"},
        ):
            result = StartupHook.set_enabled(
                False, self.data_dir, student_exe=self.exe, check_running=False
            )
        self.assertFalse(result["ok"])
        self.assertEqual(
            StartupHook._sha256(self.stub),
            StartupHook._sha256(StartupHook._guard_dll()),
        )

    def test_student_executable_reads_custom_data_dir(self):
        """自定义数据目录里保存的学生端路径也要能用于定位安装目录。"""
        settings = settings_service.portable_settings(self.data_dir)
        settings.set_value(STUDENT_EXE_SETTINGS_KEY, str(self.exe))
        settings.sync()
        with patch(
            "NeoJiYuTrainer.Features.Student.Service.find_student_processes",
            return_value=[],
        ):
            exe = StartupHook._student_executable(self.data_dir)
        self.assertEqual(exe, self.exe)
