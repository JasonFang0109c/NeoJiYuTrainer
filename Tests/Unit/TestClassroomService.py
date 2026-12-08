"""课堂助手业务层的离线回归测试：设置、进程选择与动作编排。"""

import pathlib
import unittest
from unittest import mock
from unittest.mock import patch

import NeoJiYuTrainer.Features.Classroom.Service as classroom
import NeoJiYuTrainer.Features.Classroom.Windows as windows
import NeoJiYuTrainer.Features.Settings.Data as settings_data
import NeoJiYuTrainer.Features.Settings.Service as settings_service
from NeoJiYuTrainer.Features.Classroom.Data import (
    DEFAULT_INTERVAL,
    SETTINGS_ALLOW_RUN,
    SETTINGS_ALLOW_TOP,
    SETTINGS_AUTO_REPAIR,
    SETTINGS_GUARD_FLAGS,
    SETTINGS_HIDE_CONTROL_WINDOW,
    SETTINGS_INTERVAL,
)
from Tests.Fixtures.Offline import OfflineCase


def _record(pid=17600, genuine=True):
    """构造一条学生端进程记录。"""
    return {
        "pid": pid,
        "name": "StudentMain.exe",
        "ports": [4705],
        "path": "C:/Program Files/mythware/StudentMain.exe",
        "genuine": genuine,
        "creation": 1,
    }


def _window(hwnd=11, kind=windows.KIND_BROADCAST):
    """构造一条课堂窗口记录。"""
    return {
        "hwnd": hwnd,
        "title": "屏幕广播",
        "kind": kind,
        "pid": 17600,
        "visible": True,
        "fullscreen": True,
        "topmost": True,
        "sizable": False,
    }


class ClassroomServiceTests(OfflineCase):
    def setUp(self):
        self.data_dir = self.test_root / ("service-" + self._testMethodName)
        self.data_dir.mkdir(parents=True, exist_ok=True)

    def test_inject_targets_include_enabled_helper_processes(self):
        with (
            patch.object(classroom, "student_pid", return_value=17600),
            patch.object(
                classroom,
                "advanced_options",
                return_value={
                    "inject_master_helper": True,
                    "inject_proc_helper": False,
                },
            ),
            patch.object(
                classroom,
                "_helper_pids",
                return_value=[(19000, "MasterHelper.exe")],
            ) as helper,
        ):
            targets = classroom._inject_targets(self.data_dir)
        self.assertEqual(targets, [(17600, "学生端"), (19000, "MasterHelper.exe")])
        helper.assert_called_once_with([classroom.MASTER_HELPER_NAME])

    def test_defaults(self):
        self.assertEqual(
            classroom.load_options(self.data_dir),
            {
                "auto_repair": True,
                "interval": DEFAULT_INTERVAL,
                "allow_top": False,
                "include_fullscreen": True,
                "hide_black_screen": True,
                "guard_flags": classroom.DEFAULT_GUARD_FLAGS,
                "hide_control_window": True,
                "allow_run_operations": False,
                "band_all_run_operations": True,
            },
        )

    def test_hide_control_window_extends_the_policy(self):
        self.assertTrue(
            classroom.guard_extend(self.data_dir)
            & classroom.guard.GUARD_EXT_DO_NOT_SHOW_WINDOW
        )
        classroom.save_option(SETTINGS_HIDE_CONTROL_WINDOW, False, self.data_dir)
        self.assertFalse(
            classroom.guard_extend(self.data_dir)
            & classroom.guard.GUARD_EXT_DO_NOT_SHOW_WINDOW
        )

    def test_allow_run_extends_the_policy(self):
        self.assertFalse(
            classroom.guard_extend(self.data_dir) & classroom.guard.GUARD_EXT_ALLOW_RUN
        )
        classroom.save_option(SETTINGS_ALLOW_RUN, True, self.data_dir)
        self.assertTrue(
            classroom.guard_extend(self.data_dir) & classroom.guard.GUARD_EXT_ALLOW_RUN
        )

    def test_lost_auto_restart_follows_auto_force_kill(self):
        # 上游 AutoForceKill 默认关闭：失联时应弹三选一，而不是自动重启。
        self.assertFalse(
            classroom.guard_extend(self.data_dir) & classroom.guard.GUARD_EXT_FORCE_KILL
        )
        settings_service.save_advanced_option(
            settings_data.AUTO_FORCE_KILL_SETTINGS_KEY, True, self.data_dir
        )
        self.assertTrue(
            classroom.guard_extend(self.data_dir) & classroom.guard.GUARD_EXT_FORCE_KILL
        )
        settings_service.save_advanced_option(
            settings_data.DISABLE_WATCHDOG_SETTINGS_KEY, True, self.data_dir
        )
        self.assertTrue(
            classroom.guard_extend(self.data_dir)
            & classroom.guard.GUARD_EXT_DISABLE_WATCHDOG
        )

    def test_save_and_reload_options(self):
        self.assertTrue(
            classroom.save_option(SETTINGS_AUTO_REPAIR, False, self.data_dir)["ok"]
        )
        classroom.save_option(SETTINGS_INTERVAL, 7, self.data_dir)
        classroom.save_option(SETTINGS_ALLOW_TOP, True, self.data_dir)
        options = classroom.load_options(self.data_dir)
        self.assertFalse(options["auto_repair"])
        self.assertEqual(options["interval"], 7)
        self.assertTrue(options["allow_top"])

    def test_guard_flags_are_masked(self):
        classroom.save_option(SETTINGS_GUARD_FLAGS, 0xFF, self.data_dir)
        self.assertEqual(classroom.load_options(self.data_dir)["guard_flags"], 15)
        classroom.save_option(SETTINGS_GUARD_FLAGS, "bad", self.data_dir)
        self.assertEqual(
            classroom.load_options(self.data_dir)["guard_flags"],
            classroom.DEFAULT_GUARD_FLAGS,
        )

    def test_interval_is_clamped(self):
        classroom.save_option(SETTINGS_INTERVAL, 99, self.data_dir)
        self.assertEqual(classroom.load_options(self.data_dir)["interval"], 10)
        classroom.save_option(SETTINGS_INTERVAL, 0, self.data_dir)
        self.assertEqual(classroom.load_options(self.data_dir)["interval"], 1)
        classroom.save_option(SETTINGS_INTERVAL, "abc", self.data_dir)
        self.assertEqual(
            classroom.load_options(self.data_dir)["interval"], DEFAULT_INTERVAL
        )

    def test_boolean_values_accept_strings(self):
        self.assertTrue(classroom._as_bool("true", False))
        self.assertTrue(classroom._as_bool("1", False))
        self.assertFalse(classroom._as_bool("off", True))
        self.assertTrue(classroom._as_bool(None, True))

    def test_student_pid_prefers_genuine_process(self):
        self.assertEqual(
            classroom.student_pid([_record(1, False), _record(2, True), _record(3)]), 2
        )
        self.assertEqual(classroom.student_pid([_record(9, False)]), 9)
        self.assertEqual(classroom.student_pid([]), 0)

    def test_snapshot_reports_state_without_injection(self):
        with (
            patch.object(classroom, "find_student_processes", return_value=[_record()]),
            patch.object(windows, "available", return_value=True),
        ):
            snapshot = classroom.snapshot(self.data_dir)
        self.assertTrue(snapshot["supported"])
        self.assertFalse(snapshot["injected"])
        self.assertTrue(snapshot["student_running"])
        self.assertEqual(snapshot["student_pid"], 17600)
        self.assertEqual(snapshot["windows"], [])
        self.assertTrue(snapshot["options"]["auto_repair"])

    def test_snapshot_reads_windows_from_the_dll(self):
        session = mock.Mock()
        session.pid = 17600
        classroom.set_window_session(session)
        self.addCleanup(classroom.set_window_session, None)
        with (
            patch.object(classroom, "find_student_processes", return_value=[_record()]),
            patch.object(
                windows, "dll_snapshot", return_value=[_window()]
            ) as snapshot_windows,
        ):
            snapshot = classroom.snapshot(self.data_dir)
        self.assertTrue(snapshot["injected"])
        self.assertEqual(snapshot["windows"], [_window()])
        args = snapshot_windows.call_args.args
        self.assertEqual(args[0], session)
        self.assertEqual(args[1], 17600)
        self.assertEqual(args[2:], (False, True, True))

    def test_repair_requires_injection(self):
        with (
            patch.object(classroom, "student_pid", return_value=17600),
            self.assertRaisesRegex(RuntimeError, "启用防护"),
        ):
            classroom.repair(self.data_dir)

    def test_repair_without_student_reports(self):
        with (
            patch.object(classroom, "student_pid", return_value=0),
            self.assertRaisesRegex(RuntimeError, "学生端"),
        ):
            classroom.repair(self.data_dir)

    def test_auto_tick_respects_switch(self):
        classroom.save_option(SETTINGS_AUTO_REPAIR, False, self.data_dir)
        with patch.object(classroom, "repair") as repair:
            self.assertEqual(
                classroom.auto_tick(self.data_dir), {"repaired": 0, "enabled": False}
            )
        repair.assert_not_called()

    def test_auto_tick_skips_without_injection(self):
        classroom.save_option(SETTINGS_AUTO_REPAIR, True, self.data_dir)
        with (
            patch.object(classroom, "_session_for", return_value=None),
            patch.object(classroom.Native, "take_window_count") as take,
        ):
            self.assertEqual(
                classroom.auto_tick(self.data_dir), {"repaired": 0, "enabled": True}
            )
        take.assert_not_called()

    def test_auto_tick_reports_the_native_counter(self):
        classroom.save_option(SETTINGS_AUTO_REPAIR, True, self.data_dir)
        with (
            patch.object(classroom, "_session_for", return_value=object()),
            patch.object(classroom.Native, "take_window_count", return_value=2),
            patch.object(classroom, "collect", return_value=[_window()]) as collect,
        ):
            result = classroom.auto_tick(self.data_dir)
        self.assertEqual(result, {"repaired": 2, "enabled": True})
        # 自动看护默认不采集窗口，避免每次轮询都在目标进程创建远程线程。
        collect.assert_not_called()

    def test_auto_tick_passes_student_pid_to_collect(self):
        classroom.save_option(SETTINGS_AUTO_REPAIR, True, self.data_dir)
        options = classroom.load_options(self.data_dir)
        with (
            patch.object(classroom, "student_pid", return_value=17600),
            patch.object(classroom, "_session_for", return_value=object()),
            patch.object(classroom.Native, "take_window_count", return_value=0),
            patch.object(classroom, "collect", return_value=[_window()]) as collect,
        ):
            result = classroom.auto_tick(self.data_dir, include_windows=True)
        collect.assert_called_once_with(17600, options, mock.ANY)
        self.assertEqual(result["student_pid"], 17600)
        self.assertEqual(len(result["windows"]), 1)

    def test_repair_uses_the_native_loop(self):
        session = mock.Mock()
        session.pid = 17600
        classroom.set_window_session(session)
        self.addCleanup(classroom.set_window_session, None)
        with (
            patch.object(classroom, "student_pid", return_value=17600),
            patch.object(classroom.Native, "repair_windows", return_value=3) as repair,
            patch.object(windows, "dll_repair") as fallback,
            patch.object(windows, "dll_snapshot", return_value=[_window()]) as snapshot,
        ):
            result = classroom.repair(self.data_dir)
        repair.assert_called_once()
        fallback.assert_not_called()
        snapshot.assert_called_once()
        self.assertEqual(result["repaired"], 3)

    def test_repair_falls_back_to_the_dll(self):
        session = mock.Mock()
        session.pid = 17600
        classroom.set_window_session(session)
        self.addCleanup(classroom.set_window_session, None)
        with (
            patch.object(classroom, "student_pid", return_value=17600),
            patch.object(classroom.Native, "repair_windows", return_value=-1),
            patch.object(windows, "dll_repair", return_value=2) as fallback,
            patch.object(windows, "dll_snapshot", return_value=[_window()]),
        ):
            result = classroom.repair(self.data_dir)
        fallback.assert_called_once()
        self.assertEqual(result["repaired"], 2)

    def test_collect_is_empty_without_session(self):
        session = mock.Mock()
        session.pid = 999
        classroom.set_window_session(session)
        self.addCleanup(classroom.set_window_session, None)
        options = {
            "allow_top": False,
            "hide_black_screen": True,
            "include_fullscreen": True,
        }
        with patch.object(windows, "dll_snapshot") as snapshot:
            result = classroom.collect(17600, options)
        snapshot.assert_not_called()
        self.assertEqual(result, [])

    def test_set_topmost_and_fake_full_use_the_dll(self):
        session = mock.Mock()
        session.pid = 17600
        classroom.set_window_session(session)
        self.addCleanup(classroom.set_window_session, None)
        with (
            patch.object(classroom, "student_pid", return_value=17600),
            patch.object(windows, "dll_set_topmost", return_value=1) as topmost,
            patch.object(windows, "dll_set_fake_full", return_value=1) as fake,
            patch.object(windows, "dll_snapshot", return_value=[]),
        ):
            classroom.set_topmost(True, self.data_dir)
            classroom.toggle_fake_full(True, self.data_dir)
        topmost.assert_called_once()
        fake.assert_called_once()
        self.assertEqual(topmost.call_args.args[2], True)
        self.assertEqual(topmost.call_args.args[3:], (False, True, True))

    def test_window_actions_require_injection(self):
        with (
            patch.object(classroom, "student_pid", return_value=17600),
            self.assertRaises(RuntimeError),
        ):
            classroom.toggle_fake_full(True, self.data_dir)
        with (
            patch.object(classroom, "student_pid", return_value=17600),
            self.assertRaises(RuntimeError),
        ):
            classroom.set_topmost(True, self.data_dir)

    def test_read_password_uses_the_native_layer(self):
        with (
            patch.object(classroom.Native, "available", return_value=True),
            patch.object(classroom.Native, "password", return_value="native-pass"),
        ):
            self.assertEqual(
                classroom.read_password(),
                {"password": "native-pass", "source": "auto", "error": ""},
            )

    def test_read_password_reports_missing_dll(self):
        with (
            patch.object(classroom.Native, "available", return_value=False),
            patch.object(classroom.Native, "missing_message", return_value="缺少组件"),
        ):
            self.assertEqual(
                classroom.read_password(),
                {"password": "", "source": "auto", "error": "缺少组件"},
            )

    def test_uninstall_net_filter_reports_without_host(self):
        with patch.object(classroom.Native, "available", return_value=False):
            result = classroom.uninstall_net_filter()
        self.assertFalse(result["ok"])
        self.assertTrue(result["message"])

    def test_start_guard_requires_student(self):
        with (
            patch.object(classroom, "student_pid", return_value=0),
            self.assertRaisesRegex(RuntimeError, "学生端未运行"),
        ):
            classroom.start_guard(1, self.data_dir)

    def test_start_and_stop_guard_use_session(self):
        class FakeSession:
            def __init__(self, pid, dll_path, inject_mode=None):
                self.pid = pid
                self.dll_path = dll_path
                self.inject_mode = inject_mode
                self.flags = None
                self.stopped = False

            def start(self, flags, extend=0):
                self.flags = flags
                self.extend = extend

            def stop(self):
                self.stopped = True

        created = []

        def factory(pid, dll_path, inject_mode=None):
            session = FakeSession(pid, dll_path, inject_mode)
            created.append(session)
            return session

        with (
            patch.object(classroom, "student_pid", return_value=17600),
            patch.object(classroom, "_guard_dll", return_value="GuardX64.dll"),
            patch.object(classroom.guard, "GuardSession", side_effect=factory),
            patch.object(classroom.guard, "supported", return_value=True),
        ):
            result = classroom.start_guard(0xFF, self.data_dir)
            self.assertEqual(result["flags"], 15)
            self.assertEqual(created[0].flags, 15)
            self.assertEqual(created[0].inject_mode, settings_data.DEFAULT_INJECT_MODE)
            classroom.stop_guard(result["session"])
            self.assertTrue(created[0].stopped)

    def test_boom_guard_counts_notified_sessions(self):
        class FakeSession:
            def __init__(self, result):
                self.result = result

            def boom(self):
                return self.result

        self.assertEqual(
            classroom.boom_guard([FakeSession(True), FakeSession(False)]), 1
        )
        self.assertEqual(classroom.boom_guard(FakeSession(True)), 1)

    def test_force_stop_guard_reports_counts(self):
        class FakeSession:
            def __init__(self, boomed):
                self.boomed = boomed
                self.forced = False

            def force_stop(self):
                self.forced = True
                return self.boomed

        first = FakeSession(True)
        second = FakeSession(False)
        result = classroom.force_stop_guard([first, second])
        self.assertEqual(result, {"boomed": 1, "stopped": 2})
        self.assertTrue(first.forced)
        self.assertTrue(second.forced)
        self.assertEqual(classroom.force_stop_guard(None), {"boomed": 0, "stopped": 0})

    def test_saved_option_writes_ini_for_host(self):
        result = classroom.save_option(SETTINGS_INTERVAL, 5, self.data_dir)
        self.assertTrue(result["ok"], result["message"])
        store = settings_service.portable_settings(self.data_dir)
        self.assertEqual(store.value(SETTINGS_INTERVAL), 5)
        ini = pathlib.Path(self.data_dir) / "NeoJiYuTrainer.ini"
        self.assertTrue(ini.exists())
        text = ini.read_text(encoding="utf-16")
        self.assertIn("[JTSettings]", text)
        self.assertIn("CKInterval=5000", text)
        self.assertIn("Interval=5", text)
        self.assertIn("AutoIncludeFullWindow=TRUE", text)

    def test_guard_status_reports_not_loaded_when_module_missing(self):
        with (
            patch.object(classroom, "student_pid", return_value=1234),
            patch.object(classroom.guard, "is_32bit", return_value=False),
            patch.object(
                classroom.guard,
                "_module_base",
                side_effect=RuntimeError("目标进程未加载 GuardX64.dll"),
            ),
        ):
            status = classroom.guard_status()
        self.assertEqual(status["pid"], 1234)
        self.assertFalse(status["loaded"])
        self.assertIsNone(status["heartbeat"])


if __name__ == "__main__":
    unittest.main()
