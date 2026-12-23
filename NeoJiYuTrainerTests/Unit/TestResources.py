# SPDX-License-Identifier: MIT
"""打包资源持久化副本测试。"""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import NeoJiYuTrainer.Shared.Resources as resources

NATIVE_FILES = {
    "GuardX64.dll": b"guard-x64",
    "GuardX86.dll": b"guard-x86",
    "NeoJiYuTrainerInject32.exe": b"inject32",
}


class PersistentResourceTests(unittest.TestCase):
    """验证注入到其他进程的资源不会依赖 PyInstaller 临时目录。"""

    def setUp(self):
        self.test_root = Path("Build") / "TestData" / "Resources"
        self.test_root.mkdir(parents=True, exist_ok=True)

    def _write_native_dir(self, root):
        native = root / "Native"
        native.mkdir(parents=True, exist_ok=True)
        for name, content in NATIVE_FILES.items():
            (native / name).write_bytes(content)
        return native

    def _patched_resource_path(self, native):
        def resolve(*parts):
            self.assertEqual(parts[0], "Native")
            return native.joinpath(*parts[1:])

        return patch.object(resources, "resource_path", side_effect=resolve)

    def test_source_path_is_used_in_source_mode(self):
        with tempfile.TemporaryDirectory(dir=self.test_root) as directory:
            native = self._write_native_dir(Path(directory))
            source = native / "GuardX64.dll"
            with self._patched_resource_path(native):
                self.assertEqual(
                    resources.persistent_resource_path("Native", source.name), source
                )
                self.assertEqual(
                    resources.persistent_resource_directory("Native"), native
                )

    def test_frozen_resource_copies_whole_directory_to_stable_cache(self):
        with tempfile.TemporaryDirectory(dir=self.test_root) as directory:
            root = Path(directory)
            native = self._write_native_dir(root / "bundle")
            executable = root / "NeoJiYuTrainer.exe"
            with (
                self._patched_resource_path(native),
                patch.object(sys, "frozen", True, create=True),
                patch.object(sys, "executable", str(executable)),
            ):
                copied = resources.persistent_resource_path("Native", "GuardX64.dll")
                self.assertTrue(copied.is_file())
                self.assertEqual(copied.read_bytes(), NATIVE_FILES["GuardX64.dll"])
                self.assertNotIn("_MEI", str(copied))
                expected_root = root / "Data" / "NativeCache"
                self.assertEqual(copied.parent.parent, expected_root)
                self.assertFalse((root / "NativeCache").exists())
                # 宿主按 DLL 同目录查找 32 位注入器与另一架构 DLL，必须一起复制。
                for name, content in NATIVE_FILES.items():
                    sibling = copied.parent / name
                    self.assertTrue(sibling.is_file(), name)
                    self.assertEqual(sibling.read_bytes(), content)
                self.assertEqual(
                    resources.persistent_resource_path("Native", "GuardX86.dll"),
                    copied.parent / "GuardX86.dll",
                )

    def test_frozen_cache_directory_changes_with_sibling_content(self):
        with tempfile.TemporaryDirectory(dir=self.test_root) as directory:
            root = Path(directory)
            native = self._write_native_dir(root / "bundle")
            executable = root / "NeoJiYuTrainer.exe"
            with (
                self._patched_resource_path(native),
                patch.object(sys, "frozen", True, create=True),
                patch.object(sys, "executable", str(executable)),
            ):
                first = resources.persistent_resource_directory("Native")
                (native / "NeoJiYuTrainerInject32.exe").write_bytes(b"inject32-v2")
                second = resources.persistent_resource_directory("Native")
                self.assertNotEqual(first, second)
                self.assertEqual(
                    (second / "NeoJiYuTrainerInject32.exe").read_bytes(),
                    b"inject32-v2",
                )


if __name__ == "__main__":
    unittest.main()
