# SPDX-License-Identifier: MIT
"""用户态自保护看门狗的参数与重启判定测试。"""

import unittest
from unittest.mock import Mock, patch

import NeoJiYuTrainer.Start.Watchdog as watchdog


class _FakeKernel:
    def __init__(self):
        self.events = []
        self.wait_results = []
        self.closed = []
        self.process_handle = 100
        self.event_handle = 200

    def CreateEventW(self, *_args):
        return self.event_handle

    def OpenEventW(self, *_args):
        return self.event_handle

    def OpenProcess(self, *_args):
        return self.process_handle

    def WaitForMultipleObjects(self, *_args):
        return self.wait_results.pop(0)

    def WaitForSingleObject(self, *_args):
        return watchdog.WAIT_OBJECT_0 + 1

    def SetEvent(self, handle):
        self.events.append(handle)
        return 1

    def CloseHandle(self, handle):
        self.closed.append(handle)
        return 1


class WatchdogTests(unittest.TestCase):
    def test_stop_event_name_includes_pid(self):
        self.assertEqual(
            watchdog.stop_event_name(1234),
            "Local\\NeoJiYuTrainerWatchdogStop_1234",
        )

    def test_launch_command_source_and_frozen(self):
        with patch.object(watchdog.sys, "frozen", False, create=True):
            command, cwd = watchdog._launch_command("-r1")
        self.assertEqual(command[1:], ["-m", "NeoJiYuTrainer", "-r1"])
        self.assertTrue(cwd)
        with patch.object(watchdog.sys, "frozen", True, create=True):
            command, cwd = watchdog._launch_command("-r1")
        self.assertEqual(command[-1], "-r1")
        self.assertIsNone(cwd)

    def test_supervisor_starts_and_stops_watchdog(self):
        kernel = _FakeKernel()
        process = Mock()
        process.poll.return_value = None
        with (
            patch.object(watchdog.sys, "platform", "win32"),
            patch.object(watchdog, "_kernel32", return_value=kernel),
            patch.object(watchdog.subprocess, "Popen", return_value=process) as popen,
        ):
            supervisor = watchdog.WatchdogSupervisor(parent_pid=1234)
            self.assertTrue(supervisor.start())
            self.assertTrue(supervisor.active)
            self.assertEqual(
                popen.call_args.args[0][-3:],
                ["--watchdog", "1234", supervisor.event_name],
            )
            supervisor.stop()
        self.assertEqual(kernel.events, [kernel.event_handle])
        self.assertIn(kernel.event_handle, kernel.closed)
        self.assertFalse(supervisor.active)

    def test_run_watchdog_restarts_when_parent_dies_without_stop_event(self):
        kernel = _FakeKernel()
        kernel.wait_results = [watchdog.WAIT_OBJECT_0]
        with (
            patch.object(watchdog.sys, "platform", "win32"),
            patch.object(watchdog, "_kernel32", return_value=kernel),
            patch.object(watchdog, "WAIT_OBJECT_0", 0),
            patch.object(kernel, "WaitForSingleObject", return_value=0x102),
            patch.object(watchdog, "_restart_parent", return_value=True) as restart,
        ):
            result = watchdog.run_watchdog(1234, "event")
        self.assertEqual(result, 0)
        restart.assert_called_once_with()

    def test_run_watchdog_exits_when_stop_event_signaled(self):
        kernel = _FakeKernel()
        kernel.wait_results = [watchdog.WAIT_OBJECT_0 + 1]
        with (
            patch.object(watchdog.sys, "platform", "win32"),
            patch.object(watchdog, "_kernel32", return_value=kernel),
            patch.object(watchdog, "_restart_parent") as restart,
        ):
            result = watchdog.run_watchdog(1234, "event")
        self.assertEqual(result, 0)
        restart.assert_not_called()

    def test_run_watchdog_cli_rejects_invalid_arguments(self):
        self.assertEqual(watchdog.run_watchdog_cli([]), 2)
        self.assertEqual(watchdog.run_watchdog_cli(["bad", "event"]), 2)
        self.assertEqual(watchdog.run_watchdog_cli(["4", "event"]), 2)


if __name__ == "__main__":
    unittest.main()
