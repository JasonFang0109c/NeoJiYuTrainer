# SPDX-License-Identifier: GPL-3.0-or-later
"""课堂助手三个标签页的界面回归测试：防护、窗口配置、密码与设置信号。"""

import os
import socket
import sys
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

os.environ.setdefault(
    "QT_QPA_PLATFORM", "windows" if sys.platform == "win32" else "offscreen"
)

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication
from qfluentwidgets import CheckBox

from NeoJiYuTrainer.Features.Classroom.Data import (
    SETTINGS_ALLOW_RUN,
    SETTINGS_AUTO_REPAIR,
    SETTINGS_GUARD_FLAGS,
    SETTINGS_HIDE_CONTROL_WINDOW,
)
from NeoJiYuTrainerUI.Features.Classroom import Service as classroom_ui_service
from NeoJiYuTrainerUI.Features.Classroom.Page import (
    ClassroomGuardPage,
    ClassroomPasswordPage,
    ClassroomViews,
    ClassroomWindowConfigPage,
)
from NeoJiYuTrainerUI.Gui.Widgets.Common import FluentDialog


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
            {"password": "secret", "source": "auto", "error": ""}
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
        self.guard_page.set_guard_state(True, 5, 17600, "钩子 35/42 · 策略 INI")
        self.assertIn("已启用 2 项", self.guard_page.guard_status.text())
        self.assertIn("17600", self.guard_page.guard_status.text())
        self.assertIn("钩子 35/42", self.guard_page.guard_status.text())
        self.assertFalse(self.guard_page.guard_start_button.isEnabled())
        self.assertTrue(self.guard_page.guard_stop_button.isEnabled())
        self.guard_page.set_guard_state(False)
        self.assertIn("未启用", self.guard_page.guard_status.text())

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
        self.assertTrue(self.guard_page.guard_cancel_button.isHidden())
        self.views.set_busy(True)
        for button in (
            self.password_page.read_password_button,
            self.guard_page.guard_start_button,
            self.guard_page.guard_stop_button,
        ):
            self.assertFalse(button.isEnabled())
        # 普通读取或启用操作无法取消，不显示取消按钮。
        self.assertTrue(self.guard_page.guard_cancel_button.isHidden())
        self.views.set_busy(True, cancellable=True)
        self.assertFalse(self.guard_page.guard_cancel_button.isHidden())
        self.assertTrue(self.guard_page.guard_cancel_button.isEnabled())
        self.views.set_busy(False)
        self.assertTrue(self.guard_page.guard_cancel_button.isHidden())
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
        self.views.set_password({"password": "123456", "source": "auto", "error": ""})
        self.assertEqual(self.password_page.password_label.text(), "123456")

    def test_views_guard_state_keeps_pid_and_detail_when_omitted(self):
        self.views.set_guard_state(True, 5, 17600, "钩子 2/42 · 策略 INI")
        self.views.set_guard_state(True, 3)
        text = self.guard_page.guard_status.text()
        self.assertIn("17600", text)
        self.assertIn("钩子 2/42", text)

    def test_remote_command_dialog_uses_fluent_checkbox(self):
        dialog = FluentDialog("远程命令请求", "内容")
        self.addCleanup(dialog.deleteLater)
        fake = SimpleNamespace(
            window=SimpleNamespace(_dialog=lambda *args: dialog, logs=MagicMock()),
            _remote_dialog_open=False,
            _remote_allow_all=False,
        )
        request = SimpleNamespace(process_id=1, command="whoami", index=2, generation=3)
        session = MagicMock()
        with patch.object(dialog, "exec", return_value=0):
            classroom_ui_service.ClassroomService._show_remote_dialog(
                fake, request, session
            )
        checkboxes = dialog.findChildren(CheckBox)
        self.assertEqual(len(checkboxes), 1)
        self.assertEqual(checkboxes[0].text(), "本次运行期间全部允许")
        session.resolve_remote.assert_called_once_with(2, False, 3)


class GuardTaskTests(unittest.TestCase):
    """课堂防护后台动作：宿主注入/卸载与监控会话断开。"""

    class _Session:
        def __init__(self):
            self.detached = 0
            self.stopped = 0

        def stop(self, cancel_event=None):
            self.stopped += 1

        def detach(self):
            self.detached += 1

    def test_stop_task_uses_host_unload_and_detaches_sessions(self):
        sessions = [self._Session(), self._Session()]
        messages = []
        with (
            patch.object(
                classroom_ui_service.classroom.Native, "available", return_value=True
            ),
            patch.object(
                classroom_ui_service.classroom.Native, "running", return_value=True
            ),
            patch.object(
                classroom_ui_service.classroom.Native,
                "unload_virus",
                return_value=True,
            ) as unload_virus,
        ):
            result = classroom_ui_service._guard_stop_task(
                sessions, report=messages.append
            )
        unload_virus.assert_called_once_with()
        self.assertTrue(result["guard_stopped"])
        self.assertFalse(result["cancelled"])
        self.assertEqual(result["done"], 2)
        self.assertEqual([item.detached for item in sessions], [1, 1])
        self.assertEqual([item.stopped for item in sessions], [0, 0])
        self.assertNotIn("host_unloaded", result)
        self.assertIn("宿主卸载", messages[0])

    def test_stop_task_fails_when_host_does_not_confirm_unload(self):
        sessions = [self._Session()]
        with (
            patch.object(
                classroom_ui_service.classroom.Native, "available", return_value=True
            ),
            patch.object(
                classroom_ui_service.classroom.Native, "running", return_value=True
            ),
            patch.object(
                classroom_ui_service.classroom.Native,
                "unload_virus",
                return_value=False,
            ),
            self.assertRaisesRegex(RuntimeError, "宿主未能确认卸载"),
        ):
            classroom_ui_service._guard_stop_task(sessions)
        self.assertEqual(sessions[0].detached, 0)

    def test_stop_task_cancel_before_host_unload(self):
        event = threading.Event()
        event.set()
        sessions = [self._Session(), self._Session()]
        with patch.object(
            classroom_ui_service.classroom.Native, "unload_virus"
        ) as unload_virus:
            result = classroom_ui_service._guard_stop_task(sessions, cancel_event=event)
        unload_virus.assert_not_called()
        self.assertTrue(result["cancelled"])
        self.assertEqual(result["done"], 0)
        self.assertEqual([item.detached for item in sessions], [0, 0])

    def test_start_task_delegates_to_host_backed_service(self):
        expected = {
            "pid": 4321,
            "flags": 7,
            "inject_path": "Host",
            "session": object(),
            "sessions": [],
        }
        messages = []
        with patch.object(
            classroom_ui_service.classroom,
            "start_guard",
            return_value=expected,
        ) as start_guard:
            result = classroom_ui_service._guard_start_task(
                7, "D:/Data", report=messages.append
            )
        start_guard.assert_called_once_with(7, "D:/Data")
        self.assertIs(result, expected)
        self.assertIn("宿主注入", messages[0])

    def test_pid_probe_finished_releases_job_and_ignores_stale_result(self):
        """常驻查询完成时释放句柄；已过期的结果不能覆盖当前查询。"""

        class _Runner:
            def __init__(self):
                self.jobs = []

            def submit(self, job):
                self.jobs.append(job)
                return True

            def isRunning(self):
                return True

        service = object.__new__(classroom_ui_service.ClassroomService)
        service._quit = False
        service._guard = type("_Guard", (), {"pid": 1})()
        service._action = None
        service._guard_pid_probe = None
        service.window = type("_Window", (), {"logs": None, "_quit_requested": False})()
        checked = []
        service._guard_pid_checked = checked.append
        runner = _Runner()
        service._ensure_guard_pid_runner = lambda: runner
        service._check_guard_pid()
        job = service._guard_pid_probe
        self.assertIsNotNone(job)
        stale = classroom_ui_service.ProbeJob("guard_pid", lambda: 0)
        service._guard_pid_job_completed(stale, 99)
        self.assertEqual(checked, [])
        self.assertIs(service._guard_pid_probe, job)
        service._guard_pid_job_completed(job, 1)
        self.assertIsNone(service._guard_pid_probe)
        self.assertEqual(checked, [1])

    def test_stop_task_cancel_between_sessions_detaches_only_stopped(self):
        event = threading.Event()
        stop_args = []

        class Session:
            def __init__(self, trigger=False):
                self.trigger = trigger
                self.detached = 0

            def stop(self, cancel_event=None):
                stop_args.append(cancel_event)
                if self.trigger:
                    event.set()

            def detach(self):
                self.detached += 1

        sessions = [Session(trigger=True), Session(), Session()]
        with (
            patch.object(
                classroom_ui_service.classroom.Native, "available", return_value=True
            ),
            patch.object(
                classroom_ui_service.classroom.Native, "running", return_value=False
            ),
        ):
            result = classroom_ui_service._guard_stop_task(sessions, cancel_event=event)
        self.assertFalse(result["guard_stopped"])
        self.assertTrue(result["cancelled"])
        self.assertEqual(result["done"], 1)
        self.assertEqual(result["remaining"], sessions[1:])
        self.assertEqual(stop_args, [None])
        self.assertEqual([item.detached for item in sessions], [1, 0, 0])


class HostGuardNoticeTests(unittest.TestCase):
    """宿主回调驱动界面状态：只有宿主注入，Python 只连接监控会话。"""

    class _Timer:
        def __init__(self):
            self.starts = 0
            self.stops = 0

        def start(self):
            self.starts += 1

        def stop(self):
            self.stops += 1

    class _Page:
        def __init__(self):
            self.guard_states = []
            self.statuses = []
            self.busy = False

        def set_busy(self, value, cancellable=False):
            self.busy = bool(value)

        def set_guard_state(self, *args):
            self.guard_states.append(args)

        def set_action_status(self, text):
            self.statuses.append(text)

    class _Logs:
        def __init__(self):
            self.entries = []

        def _add(self, level, message, details=""):
            self.entries.append((level, message, details))

        def info(self, category, message, details=""):
            self._add("info", message, details)

        def warning(self, category, message, details=""):
            self._add("warning", message, details)

        def error(self, category, message, details=""):
            self._add("error", message, details)

    class _Window:
        def __init__(self):
            self.advanced = {"auto_guard": True, "disable_watchdog": False}
            self.logs = HostGuardNoticeTests._Logs()
            self.notices = []

        def _notify(self, title, message, level="信息"):
            self.notices.append((title, message, level))

    class _Session:
        def __init__(self, pid, dll_path):
            self.pid = int(pid)
            self.dll_path = dll_path
            self.attach_calls = 0
            self.detached = 0

        def attach(self):
            self.attach_calls += 1
            return self

        def status(self):
            return {"hooked": 5, "failed": 0, "source_label": "INI"}

        def heartbeat_state(self):
            return None

        def detach(self):
            self.detached += 1

    def _service(self):
        service = object.__new__(classroom_ui_service.ClassroomService)
        service._quit = False
        service.page = self._Page()
        service.window = self._Window()
        service.options = {"guard_flags": 7, "allow_run_operations": False}
        service._guard = None
        service._guard_sessions = []
        service._guard_missing_logged = False
        service._host_failed_pid = 0
        service._remote_allow_all = False
        service._guard_pid_timer = self._Timer()
        service._remote_timer = self._Timer()
        service._heartbeat_timer = self._Timer()
        return service

    def test_inject_ok_attaches_monitor_and_updates_page(self):
        service = self._service()
        created = []

        def factory(pid, dll_path, inject_mode=None):
            session = self._Session(pid, dll_path)
            created.append(session)
            return session

        with (
            patch.object(
                classroom_ui_service.classroom,
                "_guard_dll",
                return_value="C:/Native/GuardX64.dll",
            ),
            patch.object(
                classroom_ui_service.guard, "GuardSession", side_effect=factory
            ),
        ):
            service._host_notice("inject_ok:4321")
            self.assertEqual(len(created), 1)
            self.assertEqual(created[0].attach_calls, 1)
            self.assertIs(service._guard, created[0])
            state = service.page.guard_states[-1]
            self.assertEqual(state[:3], (True, 7, 4321))
            self.assertIn("钩子 2/42", state[3])
            self.assertTrue(
                any(
                    entry[1] == "宿主已注入课堂防护"
                    for entry in service.window.logs.entries
                )
            )
            self.assertEqual(service.window.notices[-1][2], "成功")
            # 同一 PID 的重复通知不重复 attach。
            service._host_notice("inject_ok:4321")
            self.assertEqual(len(created), 1)

    def test_inject_ok_waits_for_active_guard_start_worker(self):
        service = self._service()

        class Action:
            def objectName(self):
                return "classroom-guard"

        service._action = Action()
        with patch.object(service, "_attach_guard_monitor") as attach:
            service._host_notice("inject_ok:4321")
        attach.assert_not_called()
        self.assertIsNone(service._guard)

    def test_inject_failed_clears_monitor_without_spamming(self):
        service = self._service()
        session = self._Session(4321, "GuardX64.dll")
        service._guard = session
        service._guard_sessions = [session]
        with patch.object(classroom_ui_service.classroom.Native, "detach") as detach:
            service._host_notice("inject_failed:4321")
            service._host_notice("inject_failed:4321")
        detach.assert_called_once_with()
        self.assertEqual(session.detached, 1)
        self.assertIsNone(service._guard)
        self.assertEqual(service.page.guard_states[-1], (False,))
        warnings = [
            entry for entry in service.window.logs.entries if entry[0] == "warning"
        ]
        self.assertEqual(len(warnings), 1)
        self.assertEqual(len(service.window.notices), 1)

    def test_inject_failed_ignored_while_guard_start_worker_active(self):
        service = self._service()

        class Action:
            def objectName(self):
                return "classroom-guard"

        service._action = Action()
        with patch.object(classroom_ui_service.classroom.Native, "detach") as detach:
            service._host_notice("inject_failed:4321")
        detach.assert_not_called()
        self.assertEqual(service.window.notices, [])
        self.assertEqual(service.window.logs.entries, [])

    def test_start_classroom_host_uses_persistent_guard_path(self):
        service = object.__new__(classroom_ui_service.ClassroomService)
        service.window = SimpleNamespace(data_dir="D:/Data", logs=self._Logs())
        service._notice_callback = None
        hooker = classroom_ui_service.persistent_resource_path(
            "Native", "GuardX64.dll" if sys.maxsize > 2**32 else "GuardX86.dll"
        )
        with (
            patch.object(
                classroom_ui_service.classroom.Native, "available", return_value=True
            ),
            patch.object(
                classroom_ui_service.classroom, "write_host_ini", return_value=True
            ),
            patch.object(
                classroom_ui_service,
                "persistent_resource_path",
                return_value=hooker,
            ) as persistent,
            patch.object(
                classroom_ui_service.classroom.Native, "watch", return_value=True
            ) as watch,
            patch.object(
                classroom_ui_service.classroom,
                "sync_repair_interval",
                return_value=True,
            ),
        ):
            self.assertTrue(service._start_classroom_host())
        persistent.assert_called_once()
        watch.assert_called_once_with("D:/Data", hooker=hooker)
        self.assertNotIn("_MEI", str(watch.call_args.kwargs["hooker"]))

    def test_pid_probe_failure_is_reported_once(self):
        class _Runner:
            def __init__(self):
                self.jobs = []

            def submit(self, job):
                self.jobs.append(job)
                return True

            def isRunning(self):
                return True

        service = self._service()
        service._guard = self._Session(4321, "GuardX64.dll")
        service._action = None
        service._guard_pid_probe = None
        runner = _Runner()
        service._ensure_guard_pid_runner = lambda: runner
        service._check_guard_pid()
        first = service._guard_pid_probe
        service._guard_pid_job_failed(first, "进程枚举失败", "拒绝访问")
        service._check_guard_pid()
        second = service._guard_pid_probe
        self.assertIsNot(second, first)
        service._guard_pid_job_failed(second, "进程枚举失败", "拒绝访问")
        warnings = [
            entry for entry in service.window.logs.entries if entry[0] == "warning"
        ]
        self.assertEqual(len(warnings), 1)
        self.assertIn("学生端进程检查失败", warnings[0][1])


if __name__ == "__main__":
    unittest.main()
