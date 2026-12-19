# SPDX-License-Identifier: MIT
"""校验版本号在包、命令行与打包配置之间保持一致。"""

import re
import shutil
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from NeoJiYuTrainer import __version__ as package_version
from NeoJiYuTrainer.Shared import BuildInfo as build_info
from NeoJiYuTrainer.Shared import Version as version
from NeoJiYuTrainer.Start.Parser import build_group_parser

SEMVER_PATTERN = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-(?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*)"
    r"(?:\.(?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*))*)?"
    r"(?:\+[0-9a-zA-Z-]+(?:\.[0-9a-zA-Z-]+)*)?$"
)


class VersionTests(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(Path("Build") / "TestData" / "Versioning", ignore_errors=True)

    def test_package_version_is_semver(self):
        self.assertRegex(package_version, SEMVER_PATTERN)

    def test_cli_version_matches_package_version(self):
        # 版本号由 Shared/Version.py 单独维护，包入口重新导出。
        self.assertEqual(version.__version__, package_version)

    def test_cli_reports_version(self):
        with self.assertRaises(SystemExit) as raised:
            build_group_parser().parse_args(["--version"])
        self.assertEqual(raised.exception.code, 0)

    def test_version_text_falls_back_to_package_version(self):
        with patch.object(sys, "_MEIPASS", str(Path("Build") / "missing"), create=True):
            self.assertEqual(build_info.version_text(), package_version)

    def test_version_text_prefers_bundled_version(self):
        target = (
            Path("Build")
            / "TestData"
            / "Versioning"
            / "bundle"
            / build_info.VERSION_FILE_NAME
        )
        build_info.write_version(target, "9.9.9")
        self.addCleanup(lambda: target.unlink(missing_ok=True))
        with patch.object(sys, "_MEIPASS", str(target.parent), create=True):
            self.assertEqual(build_info.version_text(), "9.9.9")

    def test_display_version_appends_commit_once(self):
        # 测试版在版本号后拼 7 位提交哈希，重复调用不会叠加。
        self.assertEqual(
            version.display_version("0.1.0", "1a8ede3"),
            "0.1.0-1a8ede3",
        )
        self.assertEqual(
            version.display_version("0.1.0-1a8ede3", "1a8ede3"),
            "0.1.0-1a8ede3",
        )
        self.assertEqual(version.display_version("0.1.0", ""), "0.1.0")

    def test_runtime_version_uses_bundled_display_version(self):
        # 打包后界面与命令行都读同一份 version.txt，因此都会带上提交哈希。
        target = (
            Path("Build")
            / "TestData"
            / "Versioning"
            / "display"
            / build_info.VERSION_FILE_NAME
        )
        version.write_version(target, "0.1.0-1a8ede3")
        self.addCleanup(lambda: target.unlink(missing_ok=True))
        with patch.object(sys, "_MEIPASS", str(target.parent), create=True):
            self.assertEqual(version.runtime_version(), "0.1.0-1a8ede3")
            self.assertEqual(build_info.version_text(), "0.1.0-1a8ede3")

    def test_build_edition_defaults_to_full_for_source_runs(self):
        from NeoJiYuTrainer.Shared import BuildVariant as build_variant

        with patch.object(sys, "_MEIPASS", None, create=True):
            self.assertEqual(build_variant.build_edition(), build_variant.FULL)

    def test_build_edition_reads_bundled_marker(self):
        from NeoJiYuTrainer.Shared import BuildVariant as build_variant

        target = (
            Path("Build")
            / "TestData"
            / "Versioning"
            / "edition"
            / build_variant.EDITION_FILE_NAME
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        self.addCleanup(lambda: target.unlink(missing_ok=True))
        for value, expected in (
            ("full\n", build_variant.FULL),
            ("cli", build_variant.CLI),
            ("GUI", build_variant.GUI),
            ("unknown", build_variant.FULL),
        ):
            target.write_text(value, encoding="utf-8")
            with patch.object(sys, "_MEIPASS", str(target.parent), create=True):
                self.assertEqual(build_variant.build_edition(), expected)

    def test_build_script_contains_six_edition_targets(self):
        project_root = Path(__file__).resolve().parents[2]
        script = (project_root / "Pack" / "Build.ps1").read_text(encoding="utf-8")
        for name in (
            "NeoJiYuTrainer",
            "NeoJiYuTrainer_Cli",
            "NeoJiYuTrainer_Gui",
        ):
            with self.subTest(name=name):
                self.assertIn(f'Name = "{name}"', script)
        self.assertEqual(script.count('Suffix = "_debug"'), 3)
        self.assertIn('$fileNameVersion = "v$displayVersion"', script)
        self.assertIn(
            '$exeName = $target.Name + "-" + $fileNameVersion + $target.Suffix',
            script,
        )
        self.assertNotIn("NeoJiYuTrainer_Debug", script)
        self.assertIn("JY_BUILD_EDITION", script)
        spec = (project_root / "Pack" / "Packaging" / "NeoJiYuTrainer.spec").read_text(
            encoding="utf-8"
        )
        self.assertIn('("_debug" if variant == "debug" else "")', spec)
        self.assertIn("CliEntry.py", spec)
        self.assertIn("NeoJiYuTrainerUI", spec)
        self.assertIn('root / "NeoJiYuTrainerUI" / "Gui" / "__main__.py"', spec)
        self.assertIn("console=is_cli", spec)

    def test_build_does_not_force_admin_on_startup(self):
        project_root = Path(__file__).resolve().parents[2]
        spec = (project_root / "Pack" / "Packaging" / "NeoJiYuTrainer.spec").read_text(
            encoding="utf-8"
        )
        self.assertIn("uac_admin=False", spec)
        self.assertNotIn("uac_admin=True", spec)


class UvProjectTests(unittest.TestCase):
    """校验 uv 管理的项目元数据、锁文件与旧依赖清单已清理。"""

    def setUp(self):
        self.root = Path(__file__).resolve().parents[2]

    def test_python_and_dependencies_are_locked_by_uv(self):
        import tomllib

        pyproject = tomllib.loads(
            (self.root / "pyproject.toml").read_text(encoding="utf-8")
        )
        self.assertEqual(pyproject["project"]["requires-python"], "==3.14.10")
        self.assertEqual(
            (self.root / ".python-version").read_text(encoding="utf-8").strip(),
            "3.14.10",
        )
        self.assertFalse(pyproject["tool"]["uv"]["package"])
        self.assertEqual(
            pyproject["tool"]["uv"]["environments"], ["sys_platform == 'win32'"]
        )
        dependencies = set(pyproject["project"]["dependencies"])
        expected = {
            "altgraph==0.17.5",
            "darkdetect==0.8.0",
            "packaging==26.4",
            "pefile==2024.8.26",
            "pyinstaller==6.22.3",
            "pyinstaller-hooks-contrib==2026.11",
            "PySide6==6.12.1",
            "PySide6-Addons==6.12.1",
            "PySide6-Essentials==6.12.1",
            "PySide6-Fluent-Widgets==1.11.3",
            "PySide6-Pdf==6.12.1.140",
            "PySide6-WebEngine==6.12.1.140",
            "PySideSix-Frameless-Window==0.8.2",
            "pywin32==312",
            "pywin32-ctypes==0.2.3",
            "setuptools==84.2.1",
            "shiboken6==6.12.1",
        }
        self.assertEqual(dependencies, expected)
        self.assertEqual(pyproject["dependency-groups"]["dev"], ["ruff==0.17.8"])
        lock = tomllib.loads((self.root / "uv.lock").read_text(encoding="utf-8"))
        locked = {item["name"]: item["version"] for item in lock["package"]}
        for item in expected:
            name, version = item.split("==", 1)
            self.assertEqual(locked.get(name.lower()), version, name)
        self.assertEqual(locked.get("ruff"), "0.17.8")
        self.assertFalse((self.root / "requirements.txt").exists())
        self.assertFalse((self.root / "requirements-dev.txt").exists())


class BuildResourceTests(unittest.TestCase):
    def test_source_and_bundle_use_the_same_icon_layout(self):
        from NeoJiYuTrainer.Shared.Resources import resource_path

        project_root = Path(__file__).resolve().parents[2]
        expected = project_root / "NeoJiYuTrainer" / "Resources" / "Icons" / "App.svg"
        with patch.object(sys, "_MEIPASS", None, create=True):
            self.assertEqual(resource_path("Icons", "App.svg"), expected)
            self.assertTrue(expected.is_file())
        bundle_root = project_root / "Build" / "resource-fixture"
        with patch.object(sys, "_MEIPASS", str(bundle_root), create=True):
            self.assertEqual(
                resource_path("Icons", "App.svg"),
                bundle_root / "NeoJiYuTrainer" / "Resources" / "Icons" / "App.svg",
            )

    def test_packaging_uses_the_resource_icon_and_preserves_script_encoding(self):
        project_root = Path(__file__).resolve().parents[2]
        spec = (project_root / "Pack" / "Packaging" / "NeoJiYuTrainer.spec").read_text(
            encoding="utf-8"
        )
        self.assertIn(
            'root / "NeoJiYuTrainer" / "Resources" / "Icons" / "App.svg"', spec
        )
        self.assertIn('"NeoJiYuTrainer/Resources/Icons"', spec)
        script_bytes = (project_root / "Pack" / "Build.ps1").read_bytes()
        self.assertTrue(script_bytes.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"\n", script_bytes.replace(b"\r\n", b""))
        script = script_bytes.decode("utf-8-sig")
        self.assertIn("QIcon('NeoJiYuTrainer/Resources/Icons/App.svg')", script)
        self.assertIn(
            "from NeoJiYuTrainer.Shared.BuildInfo import write_build_time", script
        )
        self.assertIn("from NeoJiYuTrainer.Shared.Version import write_version", script)


if __name__ == "__main__":
    unittest.main()
