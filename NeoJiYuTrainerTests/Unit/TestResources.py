# SPDX-License-Identifier: MIT
"""打包资源持久化副本测试。"""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import NeoJiYuTrainer.Shared.Resources as resources


class PersistentResourceTests(unittest.TestCase):
    """验证注入到其他进程的资源不会依赖 PyInstaller 临时目录。"""

    def test_source_path_is_used_in_source_mode(self):
        source = Path("Build") / "TestData" / "Resources" / "GuardX64.dll"
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_bytes(b"test resource")
        self.addCleanup(lambda: source.unlink(missing_ok=True))

        with patch.object(resources, "resource_path", return_value=source):
            self.assertEqual(
                resources.persistent_resource_path("Native", source.name), source
            )

    def test_frozen_resource_is_copied_to_stable_cache(self):
        source = Path("Build") / "TestData" / "Resources" / "GuardX86.dll"
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_bytes(b"test resource")
        self.addCleanup(lambda: source.unlink(missing_ok=True))
        with tempfile.TemporaryDirectory(dir=Path("Build") / "TestData") as directory:
            executable = Path(directory) / "NeoJiYuTrainer.exe"
            with (
                patch.object(resources, "resource_path", return_value=source),
                patch.object(sys, "frozen", True, create=True),
                patch.object(sys, "executable", str(executable)),
            ):
                copied = resources.persistent_resource_path("Native", source.name)
                self.assertTrue(copied.is_file())
                self.assertEqual(copied.read_bytes(), source.read_bytes())
                self.assertNotIn("_MEI", str(copied))


if __name__ == "__main__":
    unittest.main()
