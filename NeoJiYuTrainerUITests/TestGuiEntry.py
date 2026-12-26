# SPDX-License-Identifier: GPL-3.0-or-later
"""图形界面入口的启动提示解析与参数忽略测试。"""

import sys
import unittest
from types import ModuleType
from unittest.mock import Mock, patch


class GuiEntryTests(unittest.TestCase):
    def test_gui_entry_parses_startup_notice_and_ignores_cli_args(self):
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
