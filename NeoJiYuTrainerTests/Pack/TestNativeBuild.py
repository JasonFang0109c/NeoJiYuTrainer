# SPDX-License-Identifier: MIT
"""校验原生构建脚本复用容器内 Cargo 缓存且仍拷贝源码。"""

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class NativeBuildScriptTests(unittest.TestCase):
    def test_common_script_accepts_target_dir_and_copies_source(self):
        common = (ROOT / "Pack" / "Native" / "BuildCommon.ps1").read_text(
            encoding="utf-8"
        )
        self.assertIn('[string]$TargetDir = ""', common)
        self.assertIn("${OutDir}${targetArgument}", common)
        self.assertIn("if exist $WorkDir rmdir /s /q $WorkDir", common)
        self.assertIn("/XD target", common)

    def test_rust_projects_use_persistent_container_cache(self):
        for project in ("NeoJiYuTrainerHost", "NeoJiYuTrainerNet"):
            with self.subTest(project=project):
                script = (ROOT / project / "Build.ps1").read_text(encoding="utf-8")
                self.assertIn(
                    f'-TargetDir "C:\\work\\cache\\{project}\\target"', script
                )
                bat = (ROOT / project / "Build.bat").read_text(encoding="utf-8")
                self.assertIn('set "TARGET_DIR=%~4"', bat)
                self.assertIn(
                    'if "%TARGET_DIR%"=="" set "TARGET_DIR=%SRC%\\target"', bat
                )

    def test_hooks_build_does_not_pass_cargo_cache(self):
        script = (ROOT / "NeoJiYuTrainerHooks" / "Build.ps1").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("-TargetDir", script)

    def test_native_bat_scripts_skip_vsdevcmd_telemetry(self):
        for project in (
            "NeoJiYuTrainerHooks",
            "NeoJiYuTrainerHost",
            "NeoJiYuTrainerNet",
        ):
            with self.subTest(project=project):
                bat = (ROOT / project / "Build.bat").read_text(encoding="utf-8")
                self.assertIn('set "VSCMD_SKIP_SENDTELEMETRY=1"', bat)


if __name__ == "__main__":
    unittest.main()
