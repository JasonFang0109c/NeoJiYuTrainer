"""原生内核驱动层（NeoJiYuTrainerHostX64.dll）的接口测试。"""

import ctypes
import unittest
from unittest.mock import patch

from NeoJiYuTrainer.Features.Kernel import Cli as kernel_cli
from NeoJiYuTrainer.Start.Parser import build_group_parser
from NeoJiYuTrainer.System.Windows import DriverLoader as driver
from NeoJiYuTrainer.System.Windows import Kernel as kernel


class _FakeLibrary:
    def __init__(self):
        self.calls = []
        self.status_value = 0
        self.result = 1

    def _record(self, name):
        def call(*args):
            self.calls.append((name, args))
            return self.result

        return call

    def __getattr__(self, name):
        return self._record(name)


class LoadTests(unittest.TestCase):
    def test_missing_library_reports_a_chinese_message(self):
        with (
            patch.object(kernel, "_LIBRARY", None),
            patch.object(kernel, "_LOAD_FAILED", True),
        ):
            self.assertFalse(kernel.available())
            self.assertIn("原生内核驱动层", kernel.missing_message())
            with self.assertRaisesRegex(OSError, "原生内核驱动层"):
                kernel.version()

    def test_non_windows_has_no_library(self):
        with (
            patch.object(kernel, "_LIBRARY", None),
            patch.object(kernel, "_LOAD_FAILED", False),
            patch.object(kernel.sys, "platform", "linux"),
        ):
            self.assertFalse(kernel.available())

    def test_dll_name_follows_pointer_size(self):
        with patch.object(ctypes, "sizeof", return_value=4):
            self.assertEqual(kernel._dll_name(), "NeoJiYuTrainerHostX86.dll")
        self.assertEqual(kernel._dll_name(), "NeoJiYuTrainerHostX64.dll")


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.library = _FakeLibrary()
        self.patch = patch.object(kernel, "_LIBRARY", self.library)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_init_passes_directory(self):
        kernel.init(r"D:\Data")
        name, args = self.library.calls[-1]
        self.assertEqual(name, "JiyuTrainerInit")
        self.assertEqual(args, (r"D:\Data",))

    def test_version_returns_string(self):
        self.library.result = "1.0"
        self.assertEqual(kernel.version(), "1.0")

    def test_load_and_unload_return_booleans(self):
        self.assertTrue(kernel.load())
        self.assertTrue(kernel.unload())
        self.assertEqual(
            [name for name, _ in self.library.calls],
            ["JiyuDriverLoad", "JiyuDriverUnload"],
        )

    def test_ready_and_self_protect(self):
        self.assertTrue(kernel.ready())
        self.assertTrue(kernel.self_protect())
        self.assertTrue(kernel.unload_self_protect())
        self.assertEqual(
            [name for name, _ in self.library.calls],
            [
                "JiyuDriverReady",
                "JiyuDriverSelfProtect",
                "JiyuDriverUnloadSelfProtect",
            ],
        )

    def test_kill_passes_pid_and_status_pointer(self):
        self.assertTrue(kernel.kill(4321))
        name, args = self.library.calls[-1]
        self.assertEqual(name, "JiyuKernelKill")
        self.assertEqual(args[0].value, 4321)
        self.assertIsInstance(args[1]._obj, ctypes.c_long)

    def test_failed_kill_returns_false(self):
        self.library.result = 0
        self.assertFalse(kernel.kill(1))

    def test_kill_status_reads_ntstatus(self):
        self.library.result = 0
        status = kernel.kill_status(7)
        self.assertEqual(status, 0)

    def test_shutdown_reboot_and_close(self):
        self.assertTrue(kernel.shutdown())
        self.assertTrue(kernel.reboot())
        kernel.close()
        self.assertEqual(
            [name for name, _ in self.library.calls],
            ["JiyuKernelShutdown", "JiyuKernelReboot", "JiyuDriverClose"],
        )


class DriverDelegationTests(unittest.TestCase):
    def test_kernel_kill_prefers_the_native_layer(self):
        with (
            patch.object(kernel, "available", return_value=True),
            patch.object(kernel, "kill", return_value=True) as native_kill,
            patch.object(driver, "DriverSession") as session,
        ):
            self.assertTrue(driver.kernel_kill(123, 9))
        native_kill.assert_called_once_with(123, 9)
        session.assert_not_called()

    def test_kernel_kill_falls_back_to_ctypes(self):
        fake = unittest.mock.MagicMock()
        with (
            patch.object(kernel, "available", return_value=False),
            patch.object(driver, "DriverSession", return_value=fake),
        ):
            self.assertTrue(driver.kernel_kill(123, 9))
        fake.open.assert_called_once_with()
        fake.kill.assert_called_once_with(123, 9)

    def test_kernel_shutdown_without_native_layer(self):
        with patch.object(kernel, "available", return_value=False):
            self.assertFalse(driver.kernel_shutdown())
            self.assertFalse(driver.kernel_reboot())

    def test_kernel_shutdown_uses_the_dll(self):
        with (
            patch.object(kernel, "available", return_value=True),
            patch.object(kernel, "shutdown", return_value=True) as shutdown,
            patch.object(kernel, "reboot", return_value=True) as reboot,
        ):
            self.assertTrue(driver.kernel_shutdown())
            self.assertTrue(driver.kernel_reboot())
        shutdown.assert_called_once_with()
        reboot.assert_called_once_with()


class CommandLineTests(unittest.TestCase):
    def test_parser_exposes_both_commands(self):
        parser = build_group_parser()
        shutdown = parser.parse_args(["app", "shutdown"])
        reboot = parser.parse_args(["app", "reboot"])
        self.assertEqual(shutdown.command, "shutdown")
        self.assertEqual(reboot.command, "reboot")

    def test_shutdown_reports_failure(self):
        with patch.object(driver, "kernel_shutdown", return_value=False):
            self.assertEqual(kernel_cli.run_shutdown_command(None), 1)

    def test_shutdown_reports_success(self):
        with patch.object(driver, "kernel_shutdown", return_value=True):
            self.assertEqual(kernel_cli.run_shutdown_command(None), 0)

    def test_reboot_reports_result(self):
        with patch.object(driver, "kernel_reboot", return_value=True):
            self.assertEqual(kernel_cli.run_reboot_command(None), 0)
        with patch.object(driver, "kernel_reboot", return_value=False):
            self.assertEqual(kernel_cli.run_reboot_command(None), 1)
