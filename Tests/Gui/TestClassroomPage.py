"""课堂助手三个标签页的界面回归测试：防护、窗口配置、密码与设置信号。"""

import os
import socket
import sys
import threading
import unittest
from unittest.mock import patch

os.environ.setdefault(
    "QT_QPA_PLATFORM", "windows" if sys.platform == "win32" else "offscreen"
)

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication

from NeoJiYuTrainer.Features.Classroom.Data import (
    SETTINGS_ALLOW_RUN,
    SETTINGS_AUTO_REPAIR,
    SETTINGS_GUARD_FLAGS,
    SETTINGS_HIDE_CONTROL_WINDOW,
)
from NeoJiYuTrainer.Features.Settings.Data import STARTUP_HOOK_SETTINGS_KEY
from NeoJiYuTrainerUI.Features.Classroom.Gui import Service as classroom_ui_service
from NeoJiYuTrainerUI.Features.Classroom.Gui.Page import (
    ClassroomGuardPage,
    ClassroomPasswordPage,
    ClassroomViews,
    ClassroomWindowConfigPage,
)


class ClassroomPageTests(unittest.TestCase):
    """验证三个标签页只做展示与发信号，不直接碰系统窗口。"""

    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self):
        network_guard = patch.object(
            socket, "socket", side_effect=AssertionError("禁止真实网络通信")
        )
        network_guard.start()
        self.addCleanup(network_guard.stop)
        self.guard_page = ClassroomGuardPage()
        self.window_page = ClassroomWindowConfigPage()
        self.password_page = ClassroomPasswordPage()
        self.views = ClassroomViews(
            self.guard_page, self.window_page, self.password_page
        )
        self.page = self.guard_page
        self.addCleanup(self.dispose_pages)
        self.emitted = []
        for page in self.views.pages:
            page.optionChanged.connect(
                lambda key, value: self.emitted.append((key, value))
            )

    def dispose_pages(self):
        """释放页面，避免影响其他界面用例。"""
        for page in self.views.pages:
            page.deleteLater()
            QCoreApplication.sendPostedEvents(page, QEvent.Type.DeferredDelete)

    def test_tabs_have_their_own_route_names(self):
        self.assertEqual(
            [page.objectName() for page in self.views.pages],
            ["classroomguard", "classroomwindow", "classroompassword"],
        )
        self.assertEqual(
            [page.TITLE for page in self.views.pages],
            ["课堂防护", "课堂窗口", "破解密码"],
        )

    def test_window_config_page_round_trips_options(self):
        options = {
            "include_fullscreen": True,
            "interval": 7,
            "allow_top": True,
            "auto_repair": False,
        }
        self.views.set_options(options)
        self.assertEqual(self.emitted, [])
        self.assertTrue(self.window_page.auto_include_switch.isChecked())
        self.assertEqual(self.window_page.interval_box.value(), 7)
        self.assertTrue(self.window_page.allow_top_switch.isChecked())
        self.assertFalse(self.window_page.auto_repair_switch.isChecked())
        self.window_page.allow_top_switch.setChecked(False)
        self.assertIn(("core/classroom/allow_top", False), self.emitted)
        self.emitted.clear()
        self.window_page.auto_repair_switch.setChecked(True)
        self.assertIn((SETTINGS_AUTO_REPAIR, True), self.emitted)

    def test_set_options_fills_guard_controls_without_saving(self):
        self.views.set_options({"guard_flags": 5})
        self.assertEqual(self.emitted, [])
        self.assertEqual(self.guard_page._guard_flags(), 5)

    def test_password_success_and_failure(self):
        self.password_page.set_password(
            {"password": "secret", "source": "knock", "error": ""}
        )
        self.assertEqual(self.password_page.password_label.text(), "secret")
        self.assertTrue(self.password_page.copy_password_button.isEnabled())
        self.assertIn("Knock1", self.password_page.password_detail.text())

        self.password_page.set_password(
            {"password": "", "source": "", "error": "读取失败"}
        )
        self.assertEqual(self.password_page.password_label.text(), "未读取")
        self.assertFalse(self.password_page.copy_password_button.isEnabled())
        self.assertIn("读取失败", self.password_page.password_detail.text())

    def test_copy_request_only_with_password(self):
        copies = []
        self.password_page.copyPasswordRequested.connect(copies.append)
        self.password_page._request_password_copy()
        self.assertEqual(copies, [])
        self.password_page.set_password(
            {"password": "secret", "source": "plain", "error": ""}
        )
        self.password_page._request_password_copy()
        self.assertEqual(copies, ["secret"])

    def test_guard_card_emits_flags_and_shows_state(self):
        requests = []
        self.guard_page.guardRequested.connect(requests.append)
        self.guard_page.set_options({"guard_flags": 5})
        self.assertEqual(self.guard_page._guard_flags(), 5)
        self.guard_page.guard_start_button.click()
        self.assertEqual(requests, [5])
        self.emitted.clear()
        self.guard_page._guard_switches[1][1].setChecked(False)
        self.assertIn((SETTINGS_GUARD_FLAGS, 7), self.emitted)
        self.guard_page.set_guard_state(True, 5, 17600, "钩子 35/39 · 策略 INI")
        self.assertIn("已启用 2 项", self.guard_page.guard_status.text())
        self.assertIn("17600", self.guard_page.guard_status.text())
        self.assertIn("钩子 35/39", self.guard_page.guard_status.text())
        self.assertFalse(self.guard_page.guard_start_button.isEnabled())
        self.assertTrue(self.guard_page.guard_stop_button.isEnabled())
        self.guard_page.set_guard_state(False)
        self.assertIn("未启用", self.guard_page.guard_status.text())

    def test_startup_hook_switch_round_trips(self):
        self.guard_page.set_options({"startup_hook": True})
        self.assertTrue(self.guard_page.startup_hook_switch.isChecked())
        self.emitted.clear()
        self.guard_page.startup_hook_switch.setChecked(False)
        self.assertIn((STARTUP_HOOK_SETTINGS_KEY, False), self.emitted)
        self.guard_page.set_options({"startup_hook": False})
        self.assertFalse(self.guard_page.startup_hook_switch.isChecked())

    def test_hide_control_window_switch_round_trips(self):
        self.guard_page.set_options({"hide_control_window": True})
        self.assertTrue(self.guard_page.hide_control_switch.isChecked())
        self.emitted.clear()
        self.guard_page.hide_control_switch.setChecked(False)
        self.assertIn((SETTINGS_HIDE_CONTROL_WINDOW, False), self.emitted)
        self.guard_page.set_options({"hide_control_window": False})
        self.assertFalse(self.guard_page.hide_control_switch.isChecked())
        self.assertTrue(self.guard_page.guard_start_button.isEnabled())
        self.assertFalse(self.guard_page.guard_stop_button.isEnabled())

    def test_monitor_run_switch_round_trips(self):
        self.guard_page.set_options({"allow_run_operations": True})
        self.assertFalse(self.guard_page.monitor_run_switch.isChecked())
        self.emitted.clear()
        self.guard_page.monitor_run_switch.setChecked(True)
        self.assertIn((SETTINGS_ALLOW_RUN, False), self.emitted)
        self.guard_page.set_options({"allow_run_operations": False})
        self.assertTrue(self.guard_page.monitor_run_switch.isChecked())

    def test_busy_disables_action_buttons(self):
        self.views.set_busy(True)
        for button in (
            self.password_page.read_password_button,
            self.guard_page.guard_start_button,
            self.guard_page.guard_stop_button,
        ):
            self.assertFalse(button.isEnabled())
        self.views.set_busy(False)
        self.assertTrue(self.password_page.read_password_button.isEnabled())
        # 防护没启用时只有“启用防护”可点。
        self.assertTrue(self.guard_page.guard_start_button.isEnabled())
        self.assertFalse(self.guard_page.guard_stop_button.isEnabled())

    def test_views_expose_force_knock_switch(self):
        self.assertFalse(self.views.force_knock)
        self.password_page.force_knock_switch.setChecked(True)
        self.assertTrue(self.views.force_knock)

    def test_emergency_actions_moved_to_debug_page(self):
        # 爆破、强制卸载与解除网络控制统一放到侧边栏“调试”页。
        for name in (
            "guard_boom_button",
            "guard_force_stop_button",
            "netfilter_button",
        ):
            self.assertFalse(hasattr(self.guard_page, name))

    def test_views_forward_guard_and_password(self):
        self.views.set_guard_state(True, 3, 17600)
        self.assertTrue(self.guard_page.guard_enabled)
        self.assertIn("17600", self.guard_page.guard_status.text())
        self.views.set_password({"password": "123456", "source": "plain", "error": ""})
        self.assertEqual(self.password_page.password_label.text(), "123456")


class GuardTaskTests(unittest.TestCase):
    """课堂防护后台动作的进度与取消路径。"""

    class _Session:
        def __init__(self):
            self.denied = 0
            self.stopped = 0

        def deny_remote_all(self):
            self.denied += 1

        def stop(self, cancel_event=None):
            self.stopped += 1

    def test_stop_task_reports_progress_for_each_session(self):
        sessions = [self._Session(), self._Session()]
        messages = []
        result = classroom_ui_service._guard_stop_task(sessions, report=messages.append)
        self.assertTrue(result["guard_stopped"])
        self.assertFalse(result["cancelled"])
        self.assertEqual(result["done"], 2)
        self.assertEqual([item.stopped for item in sessions], [1, 1])
        self.assertIn("1/2", messages[0])
        self.assertIn("2/2", messages[1])

    def test_stop_task_stops_before_next_session_after_cancel(self):
        event = threading.Event()
        event.set()
        sessions = [self._Session(), self._Session()]
        result = classroom_ui_service._guard_stop_task(sessions, cancel_event=event)
        self.assertTrue(result["cancelled"])
        self.assertEqual(result["done"], 0)
        self.assertEqual([item.stopped for item in sessions], [0, 0])

    def test_pid_probe_finished_accepts_zero_argument_signal(self):
        """QThread.finished 不带参数；槽必须通过默认参数捕获 worker。

        旧实现直接 connect 了一个需要 worker 参数的绑定方法，Qt 发射
        finished 时以 0 个参数调用，抛 TypeError 并让整个界面进程退出。
        """

        class _Signal:
            def __init__(self):
                self.slots = []

            def connect(self, slot):
                self.slots.append(slot)

        class _Probe:
            def __init__(self, *args, **kwargs):
                self.completed = _Signal()
                self.finished = _Signal()

            def setObjectName(self, _name):
                pass

            def start(self):
                pass

        service = object.__new__(classroom_ui_service.ClassroomService)
        service._quit = False
        service._guard = type("_Guard", (), {"pid": 1})()
        service._action = None
        service._guard_pid_probe = None
        service.window = type("_Window", (), {"logs": None})()
        with patch.object(classroom_ui_service, "ProbeWorker", _Probe):
            service._check_guard_pid()
        worker = service._guard_pid_probe
        self.assertIsNotNone(worker)
        worker.finished.slots[0]()
        self.assertIsNone(service._guard_pid_probe)


if __name__ == "__main__":
    unittest.main()
