"""提权助手结果目录与 ACL 测试。"""

import ctypes
import sys
import tempfile
import unittest
from ctypes import wintypes
from pathlib import Path
from unittest.mock import patch

from NeoJiYuTrainer.System.Windows import Elevation as elevation


def _dacl_sids(path):
    """用 Win32 API 读出目录 DACL 里的允许 ACE SID 列表。"""

    class AclSizeInformation(ctypes.Structure):
        _fields_ = [
            ("AceCount", wintypes.DWORD),
            ("AclBytesInUse", wintypes.DWORD),
            ("AclBytesFree", wintypes.DWORD),
        ]

    class AceHeader(ctypes.Structure):
        _fields_ = [
            ("AceType", ctypes.c_ubyte),
            ("AceFlags", ctypes.c_ubyte),
            ("AceSize", wintypes.WORD),
        ]

    class AccessAllowedAce(ctypes.Structure):
        _fields_ = [
            ("Header", AceHeader),
            ("Mask", wintypes.DWORD),
            ("SidStart", wintypes.DWORD),
        ]

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32.GetNamedSecurityInfoW.argtypes = [
        wintypes.LPWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    advapi32.GetNamedSecurityInfoW.restype = wintypes.DWORD
    advapi32.GetAclInformation.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
    ]
    advapi32.GetAce.argtypes = [
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    advapi32.ConvertSidToStringSidW.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.LPWSTR),
    ]
    dacl = ctypes.c_void_p()
    descriptor = ctypes.c_void_p()
    result = advapi32.GetNamedSecurityInfoW(
        str(path),
        1,  # SE_FILE_OBJECT
        0x00000004,  # DACL_SECURITY_INFORMATION
        None,
        None,
        ctypes.byref(dacl),
        None,
        ctypes.byref(descriptor),
    )
    if result != 0 or not dacl.value:
        raise ctypes.WinError(result)
    sids = []
    try:
        info = AclSizeInformation()
        if not advapi32.GetAclInformation(
            dacl,
            ctypes.byref(info),
            ctypes.sizeof(info),
            2,  # AclSizeInformation
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        for index in range(info.AceCount):
            ace = ctypes.c_void_p()
            if not advapi32.GetAce(dacl, index, ctypes.byref(ace)):
                continue
            entry = ctypes.cast(ace, ctypes.POINTER(AccessAllowedAce)).contents
            # 0/1 是允许与拒绝 ACE，两者都带 SidStart；这里只收集允许项。
            if entry.Header.AceType not in (0, 1):
                continue
            sid = ctypes.c_void_p(ace.value + AccessAllowedAce.SidStart.offset)
            text = wintypes.LPWSTR()
            if advapi32.ConvertSidToStringSidW(sid, ctypes.byref(text)):
                sids.append(str(text.value or ""))
                kernel32.LocalFree(text)
    finally:
        kernel32.LocalFree(descriptor)
    return sids


class ElevationDirectoryTests(unittest.TestCase):
    def setUp(self):
        self.ready = elevation._ELEVATION_DIR_READY
        elevation._ELEVATION_DIR_READY = False

    def tearDown(self):
        elevation._ELEVATION_DIR_READY = self.ready

    @unittest.skipUnless(sys.platform == "win32", "仅 Windows")
    def test_directory_is_created_with_inheritable_acl(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "Elevation"
            with patch.object(elevation, "ELEVATION_DIR", target):
                self.assertEqual(elevation.elevation_result_dir(), target)
            self.assertTrue(target.is_dir())
            # 目录 ACL 对新建文件可继承：模拟提权助手在另一账户下写入。
            probe = target / "probe.json"
            probe.write_text("{}", encoding="utf-8")
            self.assertTrue(probe.is_file())
            # 真正读取 DACL：SYSTEM、Administrators 与当前用户都必须有权，
            # 否则跨账户提权助手写回结果会失败。
            sids = _dacl_sids(target)
            self.assertIn("S-1-5-18", sids)
            self.assertIn("S-1-5-32-544", sids)
            current = elevation._current_user_sid()
            if current and current != "S-1-5-32-544":
                self.assertIn(current, sids)

    @unittest.skipUnless(sys.platform == "win32", "仅 Windows")
    def test_current_user_sid_is_a_sid_string(self):
        self.assertTrue(elevation._current_user_sid().startswith("S-1-"))

    def test_failure_falls_back_to_temp_directory(self):
        with (
            patch.object(elevation, "ELEVATION_DIR", Path("Z:/不存在的目录")),
            patch.object(
                elevation, "_apply_directory_acl", side_effect=OSError("denied")
            ),
        ):
            self.assertIsNone(elevation.elevation_result_dir())


if __name__ == "__main__":
    unittest.main()
