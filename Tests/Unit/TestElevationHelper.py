"""提权助手结果目录与 ACL 测试。"""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from NeoJiYuTrainer.System.Windows import Elevation as elevation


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
