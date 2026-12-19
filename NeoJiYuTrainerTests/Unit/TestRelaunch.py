# SPDX-License-Identifier: MIT
"""重新拉起主程序的命令行与失败处理测试。"""

import unittest
from pathlib import Path
from unittest.mock import patch

from NeoJiYuTrainer.System.Windows.Process import Relaunch as relaunch


class CommandLineTests(unittest.TestCase):
    """验证源码运行与打包运行下拼出的参数。"""

    def test_source_run_uses_module_entry(self):
        with patch.object(relaunch.sys, "frozen", False, create=True):
            arguments = relaunch.command_line()
        self.assertEqual(arguments[1:], ["-m", "NeoJiYuTrainer"])
        self.assertTrue(Path(arguments[0]).name.lower().startswith("python"))

    def test_frozen_run_uses_executable_only(self):
        with patch.object(relaunch.sys, "frozen", True, create=True):
            arguments = relaunch.command_line(relaunch.NOTICE_LOST)
        self.assertEqual(arguments[0], str(Path(relaunch.sys.executable).resolve()))
        self.assertEqual(arguments[1:], [relaunch.NOTICE_LOST])

    def test_notice_flag_is_appended_last(self):
        with patch.object(relaunch.sys, "frozen", False, create=True):
            self.assertEqual(relaunch.command_line(relaunch.NOTICE_CRASH)[-1], "-r1")
            self.assertEqual(relaunch.command_line(relaunch.NOTICE_RESTART)[-1], "-r3")


class ScheduleRelaunchTests(unittest.TestCase):
    """验证拉起成功与失败时的返回值。"""

    def test_success_reports_true_and_passes_directory(self):
        with (
            patch.object(relaunch.sys, "frozen", False, create=True),
            patch.object(relaunch.subprocess, "Popen") as popen,
        ):
            self.assertTrue(relaunch.schedule_relaunch(directory="C:/tmp"))
        _, kwargs = popen.call_args
        self.assertEqual(kwargs["cwd"], "C:/tmp")

    def test_missing_executable_reports_false(self):
        with (
            patch.object(relaunch.sys, "frozen", False, create=True),
            patch.object(relaunch.subprocess, "Popen", side_effect=OSError("denied")),
        ):
            self.assertFalse(relaunch.schedule_relaunch(directory="C:/tmp"))

    def test_crash_relaunch_is_throttled(self):
        with (
            patch.object(relaunch, "_crash_guard_recent", return_value=True),
            patch.object(relaunch.subprocess, "Popen") as popen,
        ):
            self.assertFalse(
                relaunch.schedule_relaunch(relaunch.NOTICE_CRASH, directory="C:/tmp")
            )
        popen.assert_not_called()

    def test_lost_relaunch_ignores_crash_guard(self):
        with (
            patch.object(relaunch, "_crash_guard_recent", return_value=True),
            patch.object(relaunch.subprocess, "Popen") as popen,
            patch.object(relaunch, "_mark_crash_relaunch") as mark,
        ):
            self.assertTrue(
                relaunch.schedule_relaunch(relaunch.NOTICE_LOST, directory="C:/tmp")
            )
        popen.assert_called_once()
        mark.assert_not_called()


if __name__ == "__main__":
    unittest.main()
