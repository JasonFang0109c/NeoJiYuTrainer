# SPDX-License-Identifier: MIT
"""校验版本号在包、命令行与打包配置之间保持一致。"""

import re
import shutil
import struct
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

    def test_version_info_license_matches_edition(self):
        import importlib.util

        path = (
            Path(__file__).resolve().parents[2]
            / "Pack"
            / "Packaging"
            / "GenVersionInfo.py"
        )
        spec = importlib.util.spec_from_file_location("GenVersionInfo", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        for edition, license_text, filename in (
            ("full", "GPL-3.0-or-later", "NeoJiYuTrainer.exe"),
            ("cli", "MIT", "NeoJiYuTrainer_Cli.exe"),
        ):
            with self.subTest(edition=edition):
                strings = {
                    item.name: item.val
                    for item in module.build_version_info("1.2.3", edition)
                    .kids[0]
                    .kids[0]
                    .kids
                }
                self.assertIn(license_text, strings["LegalCopyright"])
                self.assertEqual(strings["OriginalFilename"], filename)
                self.assertEqual(strings["FileVersion"], "1.2.3")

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
            ("GUI", build_variant.FULL),
            ("unknown", build_variant.FULL),
        ):
            target.write_text(value, encoding="utf-8")
            with patch.object(sys, "_MEIPASS", str(target.parent), create=True):
                self.assertEqual(build_variant.build_edition(), expected)

    def test_build_script_contains_four_edition_targets(self):
        project_root = Path(__file__).resolve().parents[2]
        script = (project_root / "Pack" / "Build.ps1").read_text(encoding="utf-8")
        for name in ("NeoJiYuTrainer", "NeoJiYuTrainer_Cli"):
            with self.subTest(name=name):
                self.assertIn(f'Name = "{name}"', script)
        self.assertEqual(script.count('Suffix = "_debug"'), 2)
        self.assertIn('$fileNameVersion = "v$displayVersion"', script)
        self.assertIn(
            '$exeName = $target.Name + "-" + $fileNameVersion + $target.Suffix',
            script,
        )
        self.assertNotIn("NeoJiYuTrainer_Debug", script)
        self.assertNotIn("NeoJiYuTrainer_Gui", script)
        self.assertIn("JY_BUILD_EDITION", script)
        self.assertIn("JY_BUILD_ASSET_DIR", script)
        self.assertIn("Start-Job", script)
        spec = (project_root / "Pack" / "Packaging" / "NeoJiYuTrainer.spec").read_text(
            encoding="utf-8"
        )
        self.assertIn('("_debug" if variant == "debug" else "")', spec)
        self.assertIn("CliEntry.py", spec)
        self.assertIn("NeoJiYuTrainerUI", spec)
        self.assertNotIn('"NeoJiYuTrainerUI" / "Gui" / "__main__.py"', spec)
        self.assertIn("console=is_cli", spec)
        self.assertIn("optimize=2", spec)

    def test_spec_disables_pefile_gc_and_excludes_unused_rich_features(self):
        project_root = Path(__file__).resolve().parents[2]
        spec = (project_root / "Pack" / "Packaging" / "NeoJiYuTrainer.spec").read_text(
            encoding="utf-8"
        )
        # 提前关闭 pefile 的全量 GC 必须在 Analysis 之前执行。
        self.assertIn("bindepend._no_op_pefile_gc()", spec)
        self.assertLess(
            spec.index("bindepend._no_op_pefile_gc()"),
            spec.index("Analysis("),
        )
        self.assertIn('target_assets_dir / "variant.txt"', spec)
        self.assertIn('target_assets_dir / "edition.txt"', spec)
        for token in (
            '"pygments"',
            '"rich.traceback"',
            '"rich.syntax"',
            '"rich.markdown"',
            '"rich.logging"',
        ):
            with self.subTest(token=token):
                self.assertIn(token, spec)

    def test_spec_filters_unused_openssl_tls_and_plugins(self):
        project_root = Path(__file__).resolve().parents[2]
        spec = (project_root / "Pack" / "Packaging" / "NeoJiYuTrainer.spec").read_text(
            encoding="utf-8"
        )
        for token in (
            '"qopensslbackend.dll"',
            '"qschannelbackend.dll"',
            '"qcertonlybackend.dll"',
            '"qjpeg.dll"',
            '"qwbmp.dll"',
            '"libcrypto-3-x64.dll"',
            '"libssl-3-x64.dll"',
            '"libssl-3.dll"',
            '"_ssl.pyd"',
            '"pyexpat.pyd"',
            '"ssl"',
            '"urllib.request"',
            '"http.cookiejar"',
            '"xmlrpc"',
            '"ftplib"',
        ):
            with self.subTest(token=token):
                self.assertIn(token, spec)
        # hashlib 仍需一份 libcrypto，Windows 11 默认样式插件也需保留。
        self.assertNotIn('"libcrypto-3.dll"', spec)
        self.assertIn("qmodernwindowsstyle.dll 提供 Windows 11", spec)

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
            "rich==15.0.0",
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
    ICON_SIZES = (
        16,
        20,
        24,
        30,
        32,
        36,
        40,
        48,
        60,
        64,
        72,
        80,
        96,
        128,
        256,
        512,
    )
    README_ICON_SIZE = 1024

    @property
    def icons(self):
        project_root = Path(__file__).resolve().parents[2]
        return project_root / "NeoJiYuTrainer" / "Resources" / "Icons"

    def test_source_and_bundle_use_the_same_icon_layout(self):
        from NeoJiYuTrainer.Shared.Resources import resource_path

        project_root = Path(__file__).resolve().parents[2]
        icons = self.icons
        expected = icons / "App-512.png"
        with patch.object(sys, "_MEIPASS", None, create=True):
            self.assertEqual(resource_path("Icons", "App-512.png"), expected)
            for size in (*self.ICON_SIZES, self.README_ICON_SIZE):
                self.assertTrue((icons / f"App-{size}.png").is_file(), size)
            self.assertTrue((icons / "App.ico").is_file())
            self.assertFalse((icons / "App.svg").exists())
        bundle_root = project_root / "Build" / "resource-fixture"
        with patch.object(sys, "_MEIPASS", str(bundle_root), create=True):
            self.assertEqual(
                resource_path("Icons", "App-512.png"),
                bundle_root / "NeoJiYuTrainer" / "Resources" / "Icons" / "App-512.png",
            )
        readme = (project_root / "README.md").read_text(encoding="utf-8")
        self.assertIn('src="NeoJiYuTrainer/Resources/Icons/App-1024.png"', readme)

    def test_icon_assets_have_expected_sizes_and_frames(self):
        icons = self.icons
        for size in (*self.ICON_SIZES, self.README_ICON_SIZE):
            data = (icons / f"App-{size}.png").read_bytes()
            self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"), size)
            self.assertEqual(data[12:16], b"IHDR", size)
            width, height = struct.unpack_from(">II", data, 16)
            self.assertEqual((width, height), (size, size), size)
            # 8 位 RGBA、非隔行，保持透明背景与原始清晰度。
            self.assertEqual(data[24:29], b"\x08\x06\x00\x00\x00", size)

        data = (icons / "App.ico").read_bytes()
        reserved, kind, count = struct.unpack_from("<HHH", data, 0)
        self.assertEqual((reserved, kind, count), (0, 1, 15))
        frame_sizes = (16, 20, 24, 30, 32, 36, 40, 48, 60, 64, 72, 80, 96, 128, 256)
        payload_start = 6 + 16 * count
        for index, size in enumerate(frame_sizes):
            (
                width,
                height,
                colors,
                reserved,
                planes,
                bpp,
                length,
                offset,
            ) = struct.unpack_from("<BBBBHHII", data, 6 + 16 * index)
            self.assertEqual(width or 256, size)
            self.assertEqual(height or 256, size)
            self.assertEqual((colors, reserved, planes, bpp), (0, 0, 1, 32))
            self.assertGreaterEqual(offset, payload_start)
            self.assertLessEqual(offset + length, len(data))
            payload = data[offset : offset + length]
            if size <= 64:
                # 小尺寸用 32 位 BMP/DIB 帧，避免部分 Windows 场景不识别 PNG 帧。
                self.assertEqual(payload[:4], b"\x28\x00\x00\x00")
                header_width, doubled_height = struct.unpack_from("<ii", payload, 4)
                self.assertEqual((header_width, doubled_height), (size, size * 2))
            else:
                self.assertTrue(payload.startswith(b"\x89PNG\r\n\x1a\n"), size)
                self.assertEqual(struct.unpack_from(">II", payload, 16), (size, size))

    def test_packaging_uses_the_resource_icon_and_preserves_script_encoding(self):
        project_root = Path(__file__).resolve().parents[2]
        spec = (project_root / "Pack" / "Packaging" / "NeoJiYuTrainer.spec").read_text(
            encoding="utf-8"
        )
        self.assertIn(
            'root / "NeoJiYuTrainer" / "Resources" / "Icons" / "App.ico"', spec
        )
        self.assertIn('"NeoJiYuTrainer/Resources/Icons"', spec)
        self.assertIn('f"App-{size}.png"', spec)
        expected_sizes = "\n".join(f"    {size}," for size in self.ICON_SIZES)
        self.assertIn(f"ICON_SIZES = (\n{expected_sizes}\n)", spec)
        self.assertIn("icon=str(icon)", spec)
        self.assertNotIn("App.svg", spec)
        script_bytes = (project_root / "Pack" / "Build.ps1").read_bytes()
        self.assertTrue(script_bytes.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"\n", script_bytes.replace(b"\r\n", b""))
        script = script_bytes.decode("utf-8-sig")
        self.assertNotIn("App.svg", script)
        self.assertNotIn("QIcon(", script)
        self.assertIn(
            "from NeoJiYuTrainer.Shared.BuildInfo import write_build_time", script
        )
        self.assertIn("from NeoJiYuTrainer.Shared.Version import write_version", script)


if __name__ == "__main__":
    unittest.main()
