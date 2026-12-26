# SPDX-License-Identifier: MIT
"""命令行入口、控制台恢复与打包入口的离线回归。"""

import contextlib
import io
import subprocess
import sys
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, call, patch

from NeoJiYuTrainer import __version__
from NeoJiYuTrainer.__main__ import main
from NeoJiYuTrainer.Features.Send.Cli import print_delivery
from NeoJiYuTrainer.Start import Console as console
from NeoJiYuTrainer.Start.Console import _show_cli_console
from NeoJiYuTrainer.System.Net.Data import Delivery, DeliveryState, SendOutcome

PROJECT_ROOT = Path(__file__).resolve().parents[2]

QT_FREE_PROBE = """def check_qt_free():
    assert not any(
        name == 'NeoJiYuTrainerUI' or name.startswith('NeoJiYuTrainerUI.')
        for name in sys.modules
    )
    assert not any(
        name.startswith(('PySide6', 'qfluentwidgets', 'qframelesswindow'))
        for name in sys.modules
    )
"""


def run_python(program):
    """在仓库根目录运行一段脱离 Qt 的入口探针程序。"""
    return subprocess.run(
        [sys.executable, "-X", "utf8", "-B", "-c", program],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=10,
    )


class EntryTests(unittest.TestCase):
    def test_package_cli_help_works(self):
        project_root = Path(__file__).resolve().parents[2]
        result = subprocess.run(
            [sys.executable, "-X", "utf8", "-B", "-m", "NeoJiYuTrainer", "-h"],
            cwd=project_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        for name in ("classroom", "remote"):
            self.assertIn(name, result.stdout)

    def test_group_help_lists_message_options(self):
        project_root = Path(__file__).resolve().parents[2]
        result = subprocess.run(
            [
                sys.executable,
                "-X",
                "utf8",
                "-B",
                "-m",
                "NeoJiYuTrainer",
                "remote",
                "message",
                "-h",
            ],
            cwd=project_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("-msg", result.stdout)
        self.assertIn("--msg-file", result.stdout)

    def test_cli_entry_does_not_import_qt(self):
        program = (
            "import sys\n"
            "import NeoJiYuTrainer\n"
            "from NeoJiYuTrainer.Start import Cli as cli, Parser\n"
            + QT_FREE_PROBE
            + "check_qt_free()\n"
            "for arguments in (['-h'], ['--version'], ['remote', 'message', '-h']):\n"
            "    try:\n"
            "        cli.main(arguments)\n"
            "    except SystemExit as error:\n"
            "        assert error.code == 0, error.code\n"
            "    else:\n"
            "        raise AssertionError('Expected help/version exit')\n"
            "    check_qt_free()\n"
        )
        result = run_python(program)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_gui_package_entry_dispatches_to_gui(self):
        # 启动分流只需要入口契约，避免为测试这个分支初始化 Qt。
        application = SimpleNamespace(main=lambda: 7)
        gui_package = ModuleType("NeoJiYuTrainerUI.Gui")
        gui_package.__path__ = []
        gui_package.Application = application
        ui_package = ModuleType("NeoJiYuTrainerUI")
        ui_package.__path__ = []
        ui_package.Gui = gui_package
        with (
            patch("NeoJiYuTrainer.Start.Service._show_cli_console") as show,
            patch.dict(
                sys.modules,
                {
                    "NeoJiYuTrainerUI": ui_package,
                    "NeoJiYuTrainerUI.Gui": gui_package,
                    "NeoJiYuTrainerUI.Gui.Application": application,
                },
            ),
        ):
            self.assertEqual(main([]), 7)
        show.assert_not_called()

    def test_cli_arguments_dispatch_to_cli(self):
        arguments = ["remote", "message", "-ip", "10.49.151.29", "-msg", "Hello"]
        with (
            patch("NeoJiYuTrainer.Start.Service._show_cli_console") as show,
            patch("NeoJiYuTrainer.Start.Cli.main", return_value=3) as run_cli,
        ):
            self.assertEqual(main(arguments), 3)
        show.assert_called_once_with()
        run_cli.assert_called_once_with(arguments)

    def test_cli_console_keeps_streams_that_already_exist(self):
        with (
            patch("NeoJiYuTrainer.Start.Console.sys.stdout", new=io.StringIO()),
            patch("NeoJiYuTrainer.Start.Console.sys.stderr", new=io.StringIO()),
            patch("NeoJiYuTrainer.Start.Console._rebind_inherited_streams") as rebind,
        ):
            _show_cli_console()
        rebind.assert_not_called()

    def test_console_stream_rebind_tolerates_value_error(self):
        with (
            patch("builtins.open", side_effect=ValueError("closefd")),
            patch.object(console.sys, "stdin", None),
            patch.object(console.sys, "stdout", None),
            patch.object(console.sys, "stderr", None),
        ):
            console._rebind_console_streams()

    def test_windowed_child_connects_to_bootloaders_caller(self):
        kernel = Mock()
        kernel.GetConsoleCP.return_value = 0
        kernel.AttachConsole.side_effect = [False, True]
        with (
            patch.object(console.sys, "frozen", True, create=True),
            patch.object(console, "_bootloader_parent_pid", return_value=123) as caller,
        ):
            self.assertTrue(console._attach_caller_console(kernel))
        caller.assert_called_once_with(kernel)
        self.assertEqual(kernel.AttachConsole.call_args_list, [call(-1), call(123)])

    def test_console_already_attached_skips_attach(self):
        kernel = Mock()
        kernel.GetConsoleCP.return_value = 65001
        self.assertTrue(console._attach_caller_console(kernel))
        kernel.AttachConsole.assert_not_called()

    def test_silence_streams_falls_back_when_devnull_is_unavailable(self):
        with (
            patch("builtins.open", side_effect=ValueError("closefd")),
            patch.object(console.sys, "stdout", None),
            patch.object(console.sys, "stderr", None),
        ):
            console._silence_streams()
        self.assertIsNotNone(console.sys.stdout)
        self.assertIsNotNone(console.sys.stderr)

    def test_console_helper_never_allocates_a_window(self):
        source = (
            Path(__file__).resolve().parents[2]
            / "NeoJiYuTrainer"
            / "Start"
            / "Console.py"
        )
        self.assertNotIn("AllocConsole", source.read_text(encoding="utf-8"))

    def test_frozen_entry_runs_as_main_without_package_context(self):
        project_root = Path(__file__).resolve().parents[2]
        program = """import runpy, sys
sys.argv = ['NeoJiYuTrainer.exe', '--version']
runpy.run_path('NeoJiYuTrainer/__main__.py', run_name='__main__')
"""
        result = subprocess.run(
            [sys.executable, "-X", "utf8", "-B", "-c", program],
            cwd=project_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(__version__, result.stdout)

    def test_cli_entry_shows_help_without_arguments_and_stays_qt_free(self):
        program = (
            "import sys\n"
            "from NeoJiYuTrainer.Start.CliEntry import main\n"
            + QT_FREE_PROBE
            + "check_qt_free()\n"
            "assert main([]) == 0\n"
            "check_qt_free()\n"
        )
        result = run_python(program)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("classroom", result.stdout)
        self.assertIn("remote", result.stdout)

    def test_cli_entry_ignores_gui_relaunch_flags(self):
        from NeoJiYuTrainer.Start import CliEntry

        with patch.object(CliEntry, "run_cli") as run_cli:
            self.assertEqual(CliEntry.main(["-r2"]), 0)
            run_cli.assert_not_called()
        with patch.object(CliEntry, "run_cli", return_value=4) as run_cli:
            self.assertEqual(CliEntry.main(["-r3", "remote", "scan"]), 4)
            run_cli.assert_called_once_with(["remote", "scan"])

    def test_gui_entry_parses_startup_notice_and_ignores_cli_args(self):
        from unittest.mock import Mock

        from NeoJiYuTrainerUI.Gui import __main__ as gui_entry

        run_gui = Mock(return_value=7)
        application = ModuleType("NeoJiYuTrainerUI.Gui.Application")
        application.main = run_gui
        with patch.dict(
            sys.modules,
            {"NeoJiYuTrainerUI.Gui.Application": application},
        ):
            self.assertEqual(gui_entry.main(["-r1", "remote", "message"]), 7)
            run_gui.assert_called_with(notice="crash", skip_single_instance=True)
            self.assertEqual(gui_entry.main(["--version"]), 7)
            run_gui.assert_called_with(notice=None, skip_single_instance=False)

    def test_unified_entry_runs_cli_without_importing_qt(self):
        program = (
            "import sys\n"
            "from NeoJiYuTrainer.__main__ import main\n"
            "assert 'NeoJiYuTrainerUI.Gui.Application' not in sys.modules\n"
            + QT_FREE_PROBE
            + "for arguments in (['-h'], ['--version']):\n"
            "    try:\n"
            "        main(arguments)\n"
            "    except SystemExit as error:\n"
            "        assert error.code == 0, error.code\n"
            "    else:\n"
            "        raise AssertionError('Expected help/version exit')\n"
            "    assert 'NeoJiYuTrainerUI.Gui.Application' not in sys.modules\n"
            "    check_qt_free()\n"
        )
        result = run_python(program)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("remote", result.stdout)


class DeliveryReportTests(unittest.TestCase):
    def test_delivery_report_marks_status_per_target(self):
        outcome = SendOutcome(
            sent=3,
            deliveries=(
                Delivery("10.0.0.1", 2, DeliveryState.DELIVERED),
                Delivery("10.0.0.2", 1, DeliveryState.REJECTED, "端口未响应"),
            ),
        )
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            print_delivery(outcome)
        output = buffer.getvalue()
        self.assertIn("[成功] 10.0.0.1：已送达（2 个报文）", output)
        self.assertIn("[-] [失败] 10.0.0.2：失败：目标端口未响应", output)
        self.assertIn("共 2 个目标：成功 1，失败 1", output)


if __name__ == "__main__":
    unittest.main()
