"""按模块组织的离线回归测试。"""

from pathlib import Path
from unittest.mock import patch

import NeoJiYuTrainer.System.Windows.Command as windows_command
import NeoJiYuTrainer.System.Windows.Elevation as elevation
from NeoJiYuTrainer.Features.Student.Data import (
    STUDENT_HELPER_ARGUMENT,
    STUDENT_RESULT_ARGUMENT,
)
from Tests.Fixtures.Offline import OfflineCase


class WindowsTests(OfflineCase):
    def test_elevated_helper_uses_module_entry_when_not_frozen(self):
        seen = {}

        def fake(executable, parameters, directory=None, action=""):
            seen["executable"] = executable
            seen["parameters"] = parameters
            seen["directory"] = directory
            seen["action"] = action
            return 1

        result_dir = self.test_root / "elevation"
        result_dir.mkdir(exist_ok=True)
        with (
            patch.object(elevation, "_run_elevated_process", side_effect=fake),
            patch.object(elevation, "sys") as fake_sys,
            patch.object(elevation, "elevation_result_dir", return_value=result_dir),
        ):
            fake_sys.platform = "win32"
            fake_sys.executable = "python.exe"
            fake_sys.frozen = False
            with self.assertRaises(RuntimeError):
                elevation.run_elevated_helper(
                    STUDENT_HELPER_ARGUMENT,
                    ["17600"],
                    STUDENT_RESULT_ARGUMENT,
                    "结束或启动学生端",
                    "jiyu-student-",
                    "管理员权限进程未返回结果（助手退出码 %d）",
                )
        self.assertTrue(seen["parameters"].startswith("-m NeoJiYuTrainer"))
        self.assertTrue(seen["parameters"].endswith(".json"))
        self.assertEqual(
            Path(seen["directory"]).name,
            Path(__file__).resolve().parents[2].name,
        )

    def test_windows_output_decoding_supports_utf8_and_gbk(self):
        self.assertEqual(
            windows_command._decode_windows_output("规则已更新".encode("utf-8")),
            "规则已更新",
        )
        self.assertEqual(
            windows_command._decode_windows_output("服务已在运行".encode("gbk")),
            "服务已在运行",
        )
