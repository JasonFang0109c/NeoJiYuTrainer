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
LICENSE_FILE = "LICENSE-JiYuTrainer.txt"


class PersistentResourceTests(unittest.TestCase):
    """验证注入到其他进程的资源不会依赖 PyInstaller 临时目录。"""

    def setUp(self):
        self.test_root = Path("Build") / "TestData" / "Resources"
        self.test_root.mkdir(parents=True, exist_ok=True)
        resources._TRACKED_CACHES.clear()

    def _write_native_dir(self, root):
        native = root / "Native"
        native.mkdir(parents=True, exist_ok=True)
        for name, content in NATIVE_FILES.items():
            (native / name).write_bytes(content)
        (native / LICENSE_FILE).write_bytes(b"upstream license")
        return native

    def _patched_resource_path(self, native):
        def resolve(*parts):
            self.assertEqual(parts[0], "Native")
            return native.joinpath(*parts[1:])

        return patch.object(resources, "resource_path", side_effect=resolve)

    def _patch_runtime_version(self, version="0.1.0-f8419ba"):
        return patch.object(resources, "runtime_version", return_value=version)

    def _make_old_cache(self, data, name):
        path = data / name
        path.mkdir(parents=True)
        (path / "marker.txt").write_text("old", encoding="utf-8")
        return path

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

    def test_frozen_resource_copies_whole_directory_to_readable_cache(self):
        with tempfile.TemporaryDirectory(dir=self.test_root) as directory:
            root = Path(directory)
            native = self._write_native_dir(root / "bundle")
            executable = root / "NeoJiYuTrainer.exe"
            with (
                self._patched_resource_path(native),
                patch.object(sys, "frozen", True, create=True),
                patch.object(sys, "executable", str(executable)),
                self._patch_runtime_version(),
            ):
                copied = resources.persistent_resource_path("Native", "GuardX64.dll")
                self.assertTrue(copied.is_file())
                self.assertEqual(copied.read_bytes(), NATIVE_FILES["GuardX64.dll"])
                self.assertNotIn("_MEI", str(copied))
                expected = root / "Data" / "NativeCache-v0.1.0-f8419ba"
                self.assertEqual(copied.parent, expected)
                self.assertFalse((root / "NativeCache").exists())
                self.assertFalse((copied.parent / LICENSE_FILE).exists())
                # 宿主按 DLL 同目录查找 32 位注入器与另一架构 DLL，必须一起复制。
                for name, content in NATIVE_FILES.items():
                    sibling = copied.parent / name
                    self.assertTrue(sibling.is_file(), name)
                    self.assertEqual(sibling.read_bytes(), content)
                self.assertEqual(
                    resources.persistent_resource_path("Native", "GuardX86.dll"),
                    copied.parent / "GuardX86.dll",
                )

    def test_frozen_cache_excludes_license_from_new_and_existing_cache(self):
        with tempfile.TemporaryDirectory(dir=self.test_root) as directory:
            root = Path(directory)
            native = self._write_native_dir(root / "bundle")
            executable = root / "NeoJiYuTrainer.exe"
            with (
                self._patched_resource_path(native),
                patch.object(sys, "frozen", True, create=True),
                patch.object(sys, "executable", str(executable)),
                self._patch_runtime_version(),
            ):
                first = resources.persistent_resource_path("Native", "GuardX64.dll")
                self.assertFalse((first.parent / LICENSE_FILE).exists())
                (native / LICENSE_FILE).write_bytes(b"updated license")
                second = resources.persistent_resource_path("Native", "GuardX64.dll")
                self.assertEqual(first.parent, second.parent)
                (second.parent / LICENSE_FILE).write_bytes(b"old cache copy")
                third = resources.persistent_resource_path("Native", "GuardX64.dll")
            self.assertEqual(first.parent, third.parent)
            self.assertFalse((third.parent / LICENSE_FILE).exists())

    def test_startup_cleanup_drops_license_from_current_cache(self):
        with tempfile.TemporaryDirectory(dir=self.test_root) as directory:
            root = Path(directory)
            native = self._write_native_dir(root / "bundle")
            executable = root / "NeoJiYuTrainer.exe"
            current = root / "Data" / "NativeCache-v0.1.0-f8419ba"
            current.mkdir(parents=True)
            for name, content in NATIVE_FILES.items():
                (current / name).write_bytes(content)
            (current / LICENSE_FILE).write_bytes(b"old cache copy")
            with (
                self._patched_resource_path(native),
                patch.object(sys, "frozen", True, create=True),
                patch.object(sys, "executable", str(executable)),
                self._patch_runtime_version(),
            ):
                resources.cleanup_native_cache()
            self.assertTrue(current.is_dir())
            self.assertFalse((current / LICENSE_FILE).exists())

    def test_frozen_cache_directory_changes_with_sibling_content(self):
        with tempfile.TemporaryDirectory(dir=self.test_root) as directory:
            root = Path(directory)
            native = self._write_native_dir(root / "bundle")
            executable = root / "NeoJiYuTrainer.exe"
            with (
                self._patched_resource_path(native),
                patch.object(sys, "frozen", True, create=True),
                patch.object(sys, "executable", str(executable)),
                self._patch_runtime_version(),
            ):
                first = resources.persistent_resource_directory("Native")
                self.assertEqual(first.name, "NativeCache-v0.1.0-f8419ba")
                (native / "NeoJiYuTrainerInject32.exe").write_bytes(b"inject32-v2")
                second = resources.persistent_resource_directory("Native")
                digest = resources._resource_directory_digest(native)
                self.assertEqual(
                    second.name, f"NativeCache-v0.1.0-f8419ba-{digest[:7]}"
                )
                self.assertNotEqual(first, second)
                self.assertEqual(
                    (second / "NeoJiYuTrainerInject32.exe").read_bytes(),
                    b"inject32-v2",
                )

    def test_frozen_cache_name_adds_content_hash_without_commit_suffix(self):
        with tempfile.TemporaryDirectory(dir=self.test_root) as directory:
            root = Path(directory)
            native = self._write_native_dir(root / "bundle")
            executable = root / "NeoJiYuTrainer.exe"
            with (
                self._patched_resource_path(native),
                patch.object(sys, "frozen", True, create=True),
                patch.object(sys, "executable", str(executable)),
                self._patch_runtime_version("0.1.0"),
            ):
                copied = resources.persistent_resource_path("Native", "GuardX64.dll")
            digest = resources._resource_directory_digest(native)
            self.assertEqual(copied.parent.name, f"NativeCache-v0.1.0-{digest[:7]}")

    def test_startup_removes_old_caches_and_keeps_unrelated_directories(self):
        with tempfile.TemporaryDirectory(dir=self.test_root) as directory:
            root = Path(directory)
            native = self._write_native_dir(root / "bundle")
            executable = root / "NeoJiYuTrainer.exe"
            data = root / "Data"
            old_version = self._make_old_cache(data, "NativeCache-v0.0.9-old1234")
            old_digest = self._make_old_cache(data, f"NativeCache-{'a' * 64}")
            unrelated = data / "notes"
            unrelated.mkdir()
            with (
                self._patched_resource_path(native),
                patch.object(sys, "frozen", True, create=True),
                patch.object(sys, "executable", str(executable)),
                self._patch_runtime_version(),
            ):
                copied = resources.persistent_resource_path("Native", "GuardX64.dll")
            self.assertFalse(old_version.exists())
            self.assertFalse(old_digest.exists())
            self.assertTrue(unrelated.exists())
            self.assertEqual(copied.parent.name, "NativeCache-v0.1.0-f8419ba")

    def test_startup_cleanup_skips_locked_old_cache(self):
        with tempfile.TemporaryDirectory(dir=self.test_root) as directory:
            root = Path(directory)
            native = self._write_native_dir(root / "bundle")
            executable = root / "NeoJiYuTrainer.exe"
            old_version = self._make_old_cache(
                root / "Data", "NativeCache-v0.0.9-old1234"
            )
            original_rmtree = resources.shutil.rmtree

            def rmtree(path, *args, **kwargs):
                if Path(path) == old_version:
                    raise PermissionError("file in use")
                return original_rmtree(path, *args, **kwargs)

            with (
                self._patched_resource_path(native),
                patch.object(sys, "frozen", True, create=True),
                patch.object(sys, "executable", str(executable)),
                self._patch_runtime_version(),
                patch.object(resources.shutil, "rmtree", side_effect=rmtree),
            ):
                copied = resources.persistent_resource_path("Native", "GuardX64.dll")
            self.assertTrue(old_version.exists())
            self.assertTrue(copied.parent.is_dir())

    def test_exit_cleanup_removes_old_versions_and_keeps_current(self):
        with tempfile.TemporaryDirectory(dir=self.test_root) as directory:
            root = Path(directory)
            native = self._write_native_dir(root / "bundle")
            executable = root / "NeoJiYuTrainer.exe"
            data = root / "Data"
            unrelated = data / "notes"
            unrelated.mkdir(parents=True)
            with (
                self._patched_resource_path(native),
                patch.object(sys, "frozen", True, create=True),
                patch.object(sys, "executable", str(executable)),
                self._patch_runtime_version(),
            ):
                copied = resources.persistent_resource_path("Native", "GuardX64.dll")
            late_version = self._make_old_cache(data, "NativeCache-v0.0.8-older")
            late_digest = self._make_old_cache(data, f"NativeCache-{'b' * 64}")
            resources._cleanup_tracked_caches()
            self.assertTrue(copied.parent.is_dir())
            self.assertFalse(late_version.exists())
            self.assertFalse(late_digest.exists())
            self.assertTrue(unrelated.exists())

    def test_startup_cleanup_entrypoint_cleans_old_and_registers_exit(self):
        with tempfile.TemporaryDirectory(dir=self.test_root) as directory:
            root = Path(directory)
            native = self._write_native_dir(root / "bundle")
            executable = root / "NeoJiYuTrainer.exe"
            data = root / "Data"
            old_version = self._make_old_cache(data, "NativeCache-v0.0.9-old1234")
            unrelated = data / "notes"
            unrelated.mkdir()
            with (
                self._patched_resource_path(native),
                patch.object(sys, "frozen", True, create=True),
                patch.object(sys, "executable", str(executable)),
                self._patch_runtime_version(),
            ):
                resources.cleanup_native_cache()
            self.assertFalse(old_version.exists())
            self.assertTrue(unrelated.exists())
            expected = data / "NativeCache-v0.1.0-f8419ba"
            self.assertFalse(expected.exists())
            late_version = self._make_old_cache(data, "NativeCache-v0.0.8-older")
            resources._cleanup_tracked_caches()
            self.assertFalse(late_version.exists())
            self.assertTrue(unrelated.exists())


if __name__ == "__main__":
    unittest.main()
