# SPDX-License-Identifier: MIT
"""自动上报物理网卡 MAC 的回归测试。"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from NeoJiYuTrainer.Features.Student import MacOverride as mac_override

TDUNINST_TEXT = (
    "[Common]\r\n"
    "UninstId=20021\r\n"
    "Title=极域课堂管理系统软件V6.0 2016 豪华版\r\n"
    "\r\n"
    "[StudentBar]\r\n"
    "1=BUTTON_CONNECT\r\n"
)


class MacOverrideTests(unittest.TestCase):
    """验证 TDUninst.dat 修改、任务注册与开关状态。"""

    def setUp(self):
        Path("Build").mkdir(exist_ok=True)
        self._directory = tempfile.TemporaryDirectory(dir="Build")
        self.addCleanup(self._directory.cleanup)
        self.root = Path(self._directory.name)
        self.install_dir = self.root / "Mythware"
        self.install_dir.mkdir()
        self.tduninst = self.install_dir / mac_override.TDUNINST_NAME
        self.tduninst.write_bytes(TDUNINST_TEXT.encode("utf-16"))
        self.student_main = self.install_dir / "StudentMain.exe"
        self.student_main.write_bytes(b"")
        self.program_root = self.root / "ProgramData" / "MacOverride"
        self.registry_mac = ""

        patchers = [
            patch.object(mac_override, "is_admin", return_value=True),
            patch.object(mac_override, "PROGRAM_DATA_ROOT", self.program_root),
            patch.object(
                mac_override,
                "find_student_executable",
                return_value=str(self.student_main),
            ),
            patch.object(mac_override, "_read_registry_mac", side_effect=self._read),
            patch.object(mac_override, "_delete_registry_mac", side_effect=self._clear),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)
        self.run_script = patch.object(
            mac_override, "_run_script", side_effect=self._run_script
        ).start()
        self.addCleanup(patch.stopall)
        self.register_task = patch.object(
            mac_override, "_register_task", return_value=(True, "")
        ).start()
        self.delete_task = patch.object(mac_override, "_delete_task").start()

    def _read(self):
        return self.registry_mac

    def _clear(self):
        self.registry_mac = ""

    def _run_script(self, script_path, wait_seconds=8):
        self.registry_mac = "CC28AA3A0AFD"
        status_path = Path(script_path).parent / mac_override.STATUS_NAME
        status_path.write_text(
            json.dumps(
                {
                    "mac": self.registry_mac,
                    "adapter": "以太网 / Realtek Gaming 2.5GbE Family Controller",
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        return True, ""

    def _text(self):
        return self.tduninst.read_bytes().decode("utf-16")

    def test_enable_installs_override_and_disable_restores_file(self):
        result = mac_override.enable_override()

        self.assertTrue(result["ok"], result["message"])
        self.assertEqual(result["mac"], "CC-28-AA-3A-0A-FD")
        self.assertIn("Realtek", result["adapter"])
        text = self._text()
        self.assertIn(
            mac_override.TD_OVERRIDE_KEY + "=" + mac_override.TD_REG_KEY_VALUE,
            text,
        )
        self.assertIn(
            mac_override.TD_OVERRIDE_VALUE + "=" + mac_override.TD_REG_VALUE_NAME,
            text,
        )
        self.assertIn("UninstId=20021", text)
        self.assertIn("[StudentBar]", text)
        script = self.program_root / mac_override.SCRIPT_NAME
        self.assertTrue(script.is_file())
        self.run_script.assert_called_once()
        self.register_task.assert_called_once_with(script)

        state = mac_override.status()
        self.assertTrue(state["enabled"])
        self.assertEqual(state["mac"], "CC-28-AA-3A-0A-FD")
        self.assertIn("Realtek", state["adapter"])

        result = mac_override.disable_override()
        self.assertTrue(result["ok"], result["message"])
        self.assertEqual(self._text(), TDUNINST_TEXT)
        self.assertFalse(mac_override.status()["enabled"])
        self.delete_task.assert_called_once_with()
        self.assertFalse(self.program_root.exists())

    def test_enable_requires_admin(self):
        with patch.object(mac_override, "is_admin", return_value=False):
            result = mac_override.enable_override()
        self.assertFalse(result["ok"])
        self.assertIn("管理员", result["message"])
        self.assertEqual(self._text(), TDUNINST_TEXT)
        self.register_task.assert_not_called()

    def test_disable_requires_admin(self):
        with patch.object(mac_override, "is_admin", return_value=False):
            result = mac_override.disable_override()
        self.assertFalse(result["ok"])
        self.assertIn("管理员", result["message"])
        self.delete_task.assert_not_called()

    def test_existing_foreign_override_is_not_overwritten(self):
        original = TDUNINST_TEXT.replace(
            "[Common]\r\n",
            "[Common]\r\nRegKeyVMTDMAC=hkey_local_machine\\Software\\Other\r\n"
            "RegValueVMTDMAC=OtherMac\r\n",
        )
        self.tduninst.write_bytes(original.encode("utf-16"))

        result = mac_override.enable_override()

        self.assertFalse(result["ok"])
        self.assertIn("VMTDMAC", result["message"])
        self.assertEqual(self._text(), original)
        self.register_task.assert_not_called()

    def test_script_contains_physical_adapter_selection(self):
        script = mac_override.UPDATE_MAC_SCRIPT
        self.assertIn("Get-NetAdapter -Physical", script)
        self.assertIn("Get-NetRoute -DestinationPrefix '0.0.0.0/0'", script)
        self.assertIn(r"HKLM:\SOFTWARE\WOW6432Node\NeoJiYuMac", script)
        self.assertIn("MacAddress", script)
        self.assertTrue(all(ord(ch) < 128 for ch in script))

    def test_status_without_state_is_disabled(self):
        state = mac_override.status()
        self.assertFalse(state["enabled"])
        self.assertEqual(state["mac"], "")
        self.assertEqual(state["install_dir"], "")

    def test_failed_script_run_does_not_register_task(self):
        with patch.object(
            mac_override, "_run_script", return_value=(False, "未检测到可用的物理网卡")
        ):
            result = mac_override.enable_override()
        self.assertFalse(result["ok"])
        self.assertIn("物理网卡", result["message"])
        self.register_task.assert_not_called()
        self.assertEqual(self._text(), TDUNINST_TEXT)


if __name__ == "__main__":
    unittest.main()
