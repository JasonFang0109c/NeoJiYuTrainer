# SPDX-License-Identifier: MIT
"""核对构建使用的许可快照与锁定版本。"""

import tempfile
import tomllib
import unittest
from pathlib import Path

from Pack.Packaging.PrepareLicenses import prepare_edition

ROOT = Path(__file__).resolve().parents[2]
NOTICES = ROOT / "Pack" / "Packaging" / "Licenses"


class DistributionLicenseTests(unittest.TestCase):
    def test_editions_receive_their_own_license_files(self):
        build = ROOT / "Build"
        build.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=build) as directory:
            cli = Path(directory, "cli")
            full = Path(directory, "full")
            prepare_edition(cli, "cli")
            prepare_edition(full, "full")

            shared = (
                "Project-MIT.txt",
                "Mhook.txt",
                "Rust.txt",
                "CPython.txt",
                "OpenSSL.txt",
            )
            for name in shared:
                with self.subTest(name=name):
                    self.assertTrue((cli / name).is_file())
                    self.assertEqual(
                        (cli / name).read_bytes(), (full / name).read_bytes()
                    )

            for name in ("GPLv3.txt", "Qt.txt", "Sources.md"):
                with self.subTest(name=name):
                    self.assertFalse((cli / name).exists())
                    self.assertTrue((full / name).is_file())

            cli_packages = cli / "PythonPackages"
            full_packages = full / "PythonPackages"
            self.assertFalse((cli_packages / "PySide6-Fluent-Widgets").exists())
            self.assertTrue(
                (full_packages / "PySide6-Fluent-Widgets" / "LICENSE").is_file()
            )
            # 未打包的 rich 可选依赖不再附带许可文件。
            for name in ("Pygments", "markdown-it-py", "mdurl"):
                with self.subTest(excluded=name):
                    self.assertFalse((cli_packages / name).exists())
                    self.assertFalse((full_packages / name).exists())

    def test_rust_notice_covers_both_lockfiles(self):
        notice = (NOTICES / "Rust.txt").read_text(encoding="utf-8")
        for project in ("NeoJiYuTrainerHost", "NeoJiYuTrainerNet"):
            lock = tomllib.loads((ROOT / project / "Cargo.lock").read_text())
            for package in lock["package"]:
                if "checksum" in package:
                    with self.subTest(project=project, package=package["name"]):
                        self.assertIn(
                            f"https://crates.io/crates/{package['name']}/{package['version']}\n",
                            notice,
                        )

    def test_source_links_use_locked_versions(self):
        sources = (NOTICES / "Sources.md").read_text(encoding="utf-8")
        lock = tomllib.loads((ROOT / "uv.lock").read_text())
        versions = {package["name"]: package["version"] for package in lock["package"]}
        for name in ("pyside6", "pyside6-fluent-widgets", "pysidesix-frameless-window"):
            with self.subTest(name=name):
                self.assertIn(versions[name], sources)
