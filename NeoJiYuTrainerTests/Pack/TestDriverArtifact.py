# SPDX-License-Identifier: MIT
"""随包内核驱动的打包前校验。

CI 不重新编译驱动，``Pack/Build.ps1`` 在打包前调用 ``Pack/Driver/VerifyDriver.ps1``；
这里锁定随包 SYS 是 x64、哈希清单与文件一致，并确认打包与构建脚本都保留了
这两道检查。
"""

import hashlib
import struct
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DRIVER = (
    ROOT / "NeoJiYuTrainer" / "Resources" / "Native" / "Driver" / "JiYuGuardDriver.sys"
)
MANIFEST = DRIVER.with_name(DRIVER.name + ".sha256")
VERIFY_SCRIPT = ROOT / "Pack" / "Driver" / "VerifyDriver.ps1"
BUILD_SCRIPT = ROOT / "Pack" / "Build.ps1"
DRIVER_BUILD_SCRIPT = ROOT / "NeoJiYuTrainerDriver" / "Build.ps1"


class DriverArtifactTests(unittest.TestCase):
    def test_driver_is_x64_pe(self):
        data = DRIVER.read_bytes()
        offset = struct.unpack_from("<I", data, 0x3C)[0]
        self.assertEqual(data[offset : offset + 4], b"PE\0\0")
        machine = struct.unpack_from("<H", data, offset + 4)[0]
        self.assertEqual(machine, 0x8664)

    def test_manifest_matches_driver(self):
        expected = MANIFEST.read_text(encoding="ascii").split()[0].lower()
        actual = hashlib.sha256(DRIVER.read_bytes()).hexdigest()
        self.assertEqual(actual, expected)

    def test_pack_build_verifies_driver_before_building(self):
        build_text = BUILD_SCRIPT.read_text(encoding="utf-8")
        self.assertIn("VerifyDriver.ps1", build_text)
        verify_text = VERIFY_SCRIPT.read_text(encoding="utf-8")
        self.assertIn("0x8664", verify_text)
        self.assertIn("Get-AuthenticodeSignature", verify_text)
        self.assertIn("Get-FileHash", verify_text)
        # CI 没有导入测试证书时签名状态是 UnknownError，校验脚本要按测试证书放行。
        self.assertIn("UnknownError", verify_text)

    def test_driver_build_updates_manifest(self):
        build_text = DRIVER_BUILD_SCRIPT.read_text(encoding="utf-8")
        self.assertIn(".sha256", build_text)
        self.assertIn("Get-FileHash", build_text)


if __name__ == "__main__":
    unittest.main()
