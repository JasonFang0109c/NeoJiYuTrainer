# SPDX-License-Identifier: MIT
"""课堂助手业务层的离线回归测试：设置、进程选择与动作编排。"""

import pathlib
import unittest
from unittest.mock import patch

import NeoJiYuTrainer.Features.Classroom.Service as classroom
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
from NeoJiYuTrainerTests.Fixtures.Offline import OfflineCase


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
                "include_fullscreen": False,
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
        self.assertTrue(classroom._as_bool("无法识别", True))

    def test_student_pid_prefers_genuine_process(self):
        self.assertEqual(
            classroom.student_pid([_record(1, False), _record(2, True), _record(3)]), 2
        )
        self.assertEqual(classroom.student_pid([_record(9, False)]), 9)
        self.assertEqual(classroom.student_pid([]), 0)

    def test_start_guard_requests_host_inject_and_attaches(self):
        class FakeSession:
            def __init__(self, pid, dll_path, inject_mode=None):
                self.pid = pid
                self.dll_path = dll_path
                self.inject_mode = inject_mode
                self.inject_path = ""
                self.attached = False
                self.status_calls = 0

            def attach(self):
                self.attached = True
                return self

            def status(self):
                self.status_calls += 1
                return {"hooked": 7, "failed": 0, "source_label": "INI"}

        created = []

        def factory(pid, dll_path, inject_mode=None, **_kwargs):
            session = FakeSession(pid, dll_path, inject_mode)
            created.append(session)
            return session

        with (
            patch.object(classroom, "student_pid", return_value=17600),
            patch.object(classroom.Native, "available", return_value=True),
            patch.object(classroom.Native, "running", return_value=True),
            patch.object(classroom.Native, "inject", return_value=True) as inject,
            patch.object(classroom.Native, "locate", return_value=17600),
            patch.object(classroom, "_guard_dll", return_value="GuardX64.dll"),
            patch.object(classroom, "guard_status", return_value={"status": None}),
            patch.object(classroom.guard, "GuardSession", side_effect=factory),
        ):
            result = classroom.start_guard(0xFF, self.data_dir)
        inject.assert_called_once_with()
        self.assertEqual(result["pid"], 17600)
        self.assertEqual(result["flags"], 15)
        self.assertEqual(result["inject_path"], "Host")
        self.assertEqual(result["inject_mode"], settings_data.DEFAULT_INJECT_MODE)
        self.assertEqual(len(created), 1)
        self.assertTrue(created[0].attached)
        self.assertEqual(result["session"], created[0])

    def test_start_guard_starts_host_when_none_running(self):
        class FakeSession:
            def __init__(self, pid, dll_path, inject_mode=None, **_kwargs):
                self.pid = pid
                self.inject_mode = inject_mode or "Auto"

            def attach(self):
                return self

            def status(self):
                return {"hooked": 1, "failed": 0, "source_label": "INI"}

        with (
            patch.object(classroom, "student_pid", return_value=17600),
            patch.object(classroom.Native, "available", return_value=True),
            patch.object(classroom.Native, "running", return_value=False),
            patch.object(classroom.Native, "watch", return_value=True) as watch,
            patch.object(classroom.Native, "inject", return_value=True),
            patch.object(classroom.Native, "locate", return_value=17600),
            patch.object(classroom, "write_host_ini", return_value=True),
            patch.object(classroom, "_guard_dll", return_value="GuardX64.dll"),
            patch.object(
                classroom.guard,
                "GuardSession",
                side_effect=lambda p, d, **kwargs: FakeSession(p, d, **kwargs),
            ),
            patch.object(classroom, "guard_extend", return_value=0),
        ):
            result = classroom.start_guard(1, self.data_dir)
        watch.assert_called_once()
        self.assertEqual(watch.call_args.args[0], self.data_dir)
        self.assertEqual(result["flags"], 1)

    def test_configured_inject_mode_reaches_guard_sessions(self):
        settings_service.save_advanced_option(
            settings_data.INJECT_MODE_SETTINGS_KEY,
            settings_data.INJECT_MODE_QUEUE_APC,
            self.data_dir,
        )
        seen = []

        class FakeSession:
            def __init__(self, pid, dll_path, inject_mode=None, role="student"):
                self.pid = pid
                self.inject_mode = inject_mode
                self.role = role
                seen.append(self)

            def attach(self, role="student"):
                return self

        with (
            patch.object(classroom, "student_pid", return_value=17600),
            patch.object(
                classroom,
                "_inject_targets",
                return_value=[(17600, "学生端")],
            ),
            patch.object(classroom, "_guard_dll", return_value="GuardX64.dll"),
            patch.object(classroom.guard, "GuardSession", side_effect=FakeSession),
        ):
            sessions = classroom.attach_guard_sessions(self.data_dir)
        self.assertEqual(len(sessions), 1)
        self.assertEqual(seen[0].inject_mode, settings_data.INJECT_MODE_QUEUE_APC)
        self.assertEqual(seen[0].role, "student")

    def test_start_guard_reports_host_injection_failure(self):
        with (
            patch.object(classroom, "student_pid", return_value=17600),
            patch.object(classroom.Native, "available", return_value=True),
            patch.object(classroom.Native, "running", return_value=True),
            patch.object(classroom.Native, "inject", return_value=False),
            self.assertRaisesRegex(RuntimeError, "宿主未能注入"),
        ):
            classroom.start_guard(1, self.data_dir)

    def test_start_guard_requires_student(self):
        with (
            patch.object(classroom.Native, "available", return_value=True),
            patch.object(classroom, "student_pid", return_value=0),
            self.assertRaisesRegex(RuntimeError, "学生端未运行"),
        ):
            classroom.start_guard(1, self.data_dir)

    def test_stop_guard_calls_session_stop(self):
        class FakeSession:
            stopped = False

            def stop(self):
                self.stopped = True

        session = FakeSession()
        classroom.stop_guard(session)
        self.assertTrue(session.stopped)

    def test_fake_full_returns_the_host_toggle_state(self):
        with (
            patch.object(classroom.Native, "available", return_value=True),
            patch.object(classroom.Native, "running", return_value=True),
            patch.object(classroom.Native, "toggle_fake_full", return_value=1),
        ):
            self.assertEqual(
                classroom.toggle_fake_full(self.data_dir), {"enabled": True}
            )
        with (
            patch.object(classroom.Native, "available", return_value=True),
            patch.object(classroom.Native, "running", return_value=True),
            patch.object(classroom.Native, "toggle_fake_full", return_value=2),
        ):
            self.assertEqual(
                classroom.toggle_fake_full(self.data_dir), {"enabled": False}
            )
        with (
            patch.object(classroom.Native, "available", return_value=True),
            patch.object(classroom.Native, "running", return_value=True),
            patch.object(classroom.Native, "toggle_fake_full", return_value=0),
        ):
            self.assertEqual(
                classroom.toggle_fake_full(self.data_dir),
                {"enabled": False, "failed": True},
            )

    def test_fake_full_initializes_host_for_one_shot_cli(self):
        with (
            patch.object(classroom.Native, "available", return_value=True),
            patch.object(classroom.Native, "running", return_value=False),
            patch.object(classroom.Native, "init", return_value=True) as init,
            patch.object(classroom.Native, "toggle_fake_full", return_value=1),
        ):
            self.assertEqual(
                classroom.toggle_fake_full(self.data_dir), {"enabled": True}
            )
        init.assert_called_once_with(self.data_dir)
        with (
            patch.object(classroom.Native, "available", return_value=True),
            patch.object(classroom.Native, "running", return_value=False),
            patch.object(classroom.Native, "init", return_value=False),
            self.assertRaisesRegex(RuntimeError, "初始化课堂助手宿主"),
        ):
            classroom.toggle_fake_full(self.data_dir)

    def test_guard_extend_includes_self_protect_when_enabled(self):
        settings_service.save_advanced_option(
            settings_data.USER_SELF_PROTECT_SETTINGS_KEY, True, self.data_dir
        )
        self.assertTrue(
            classroom.guard_extend(self.data_dir)
            & classroom.guard.GUARD_EXT_SELF_PROTECT
        )
        settings_service.save_advanced_option(
            settings_data.USER_SELF_PROTECT_SETTINGS_KEY, False, self.data_dir
        )
        self.assertFalse(
            classroom.guard_extend(self.data_dir)
            & classroom.guard.GUARD_EXT_SELF_PROTECT
        )

    def test_save_option_does_not_push_failed_write_to_host(self):
        with (
            patch.object(
                classroom, "_write_host_values", return_value=False
            ) as write_host,
            patch.object(classroom.Native, "reload_settings") as reload_settings,
            patch.object(classroom.Native, "set_interval") as set_interval,
        ):
            result = classroom.save_option(SETTINGS_INTERVAL, 6, self.data_dir)
        self.assertFalse(result["ok"])
        write_host.assert_called_once()
        reload_settings.assert_not_called()
        set_interval.assert_not_called()

    def test_read_password_uses_the_native_layer(self):
        with (
            patch.object(classroom.Native, "available", return_value=True),
            patch.object(classroom.Native, "running", return_value=True),
            patch.object(classroom.Native, "init") as init,
            patch.object(classroom.Native, "password", return_value="native-pass"),
        ):
            self.assertEqual(
                classroom.read_password(data_dir=self.data_dir),
                {"password": "native-pass", "source": "auto", "error": ""},
            )
        init.assert_not_called()

    def test_read_password_initializes_host_with_data_dir(self):
        with (
            patch.object(classroom.Native, "available", return_value=True),
            patch.object(classroom.Native, "running", return_value=False),
            patch.object(classroom.Native, "init", return_value=True) as init,
            patch.object(classroom.Native, "password", return_value="p"),
        ):
            result = classroom.read_password(data_dir=self.data_dir)
        self.assertEqual(result["password"], "p")
        init.assert_called_once_with(self.data_dir)

    def test_read_password_defaults_to_portable_data_dir(self):
        with (
            patch.object(classroom, "portable_data_dir", return_value=self.data_dir),
            patch.object(classroom.Native, "available", return_value=True),
            patch.object(classroom.Native, "running", return_value=False),
            patch.object(classroom.Native, "init", return_value=True) as init,
            patch.object(classroom.Native, "password", return_value="p"),
        ):
            result = classroom.read_password()
        self.assertEqual(result["password"], "p")
        init.assert_called_once_with(self.data_dir)

    def test_read_password_reports_host_init_failure(self):
        with (
            patch.object(classroom.Native, "available", return_value=True),
            patch.object(classroom.Native, "running", return_value=False),
            patch.object(classroom.Native, "init", return_value=False),
            patch.object(classroom.Native, "password") as password,
        ):
            result = classroom.read_password(data_dir=self.data_dir)
        self.assertEqual(result["password"], "")
        self.assertIn("初始化课堂助手宿主", result["error"])
        password.assert_not_called()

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

    def test_uninstall_net_filter_initializes_host_with_data_dir(self):
        with (
            patch.object(classroom.Native, "available", return_value=True),
            patch.object(classroom.Native, "running", return_value=False),
            patch.object(classroom.Native, "init", return_value=True) as init,
            patch.object(
                classroom.Native, "unload_net_filter", return_value=True
            ) as unload,
        ):
            result = classroom.uninstall_net_filter(data_dir=self.data_dir)
        self.assertTrue(result["ok"])
        init.assert_called_once_with(self.data_dir)
        unload.assert_called_once_with()

    def test_uninstall_net_filter_defaults_to_portable_data_dir(self):
        with (
            patch.object(classroom, "portable_data_dir", return_value=self.data_dir),
            patch.object(classroom.Native, "available", return_value=True),
            patch.object(classroom.Native, "running", return_value=False),
            patch.object(classroom.Native, "init", return_value=True) as init,
            patch.object(
                classroom.Native, "unload_net_filter", return_value=True
            ) as unload,
        ):
            result = classroom.uninstall_net_filter()
        self.assertTrue(result["ok"])
        init.assert_called_once_with(self.data_dir)
        unload.assert_called_once_with()

    def test_uninstall_net_filter_reports_host_init_failure(self):
        with (
            patch.object(classroom.Native, "available", return_value=True),
            patch.object(classroom.Native, "running", return_value=False),
            patch.object(classroom.Native, "init", return_value=False),
            patch.object(classroom.Native, "unload_net_filter") as unload,
        ):
            result = classroom.uninstall_net_filter(data_dir=self.data_dir)
        self.assertFalse(result["ok"])
        self.assertIn("初始化课堂助手宿主", result["message"])
        unload.assert_not_called()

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
        self.assertIn("AutoIncludeFullWindow=FALSE", text)

    def test_auto_repair_disabled_writes_zero_host_interval(self):
        result = classroom.save_option(SETTINGS_AUTO_REPAIR, False, self.data_dir)
        self.assertTrue(result["ok"], result["message"])
        store = settings_service.portable_settings(self.data_dir)
        self.assertEqual(store.value("core/classroom/host_interval"), 0)
        classroom.save_option(SETTINGS_INTERVAL, 5, self.data_dir)
        self.assertEqual(store.value("core/classroom/host_interval"), 0)
        classroom.save_option(SETTINGS_AUTO_REPAIR, True, self.data_dir)
        self.assertEqual(store.value("core/classroom/host_interval"), 5000)

    def test_sync_repair_interval_can_skip_duplicate_host_ini_write(self):
        with (
            patch.object(classroom, "write_host_ini", return_value=True) as write,
            patch.object(
                classroom,
                "load_options",
                return_value={"interval": 3, "auto_repair": True},
            ),
            patch.object(classroom.Native, "running", return_value=True),
            patch.object(
                classroom.Native, "reload_settings", return_value=True
            ) as reload_settings,
            patch.object(
                classroom.Native, "set_interval", return_value=True
            ) as set_interval,
        ):
            self.assertTrue(
                classroom.sync_repair_interval(self.data_dir, write_host=False)
            )
        write.assert_not_called()
        reload_settings.assert_called_once_with()
        set_interval.assert_not_called()

    def test_save_option_without_running_host_is_quiet(self):
        with (
            patch.object(classroom.Native, "running", return_value=False),
            patch.object(classroom.Native, "reload_settings") as reload_settings,
            patch.object(classroom.Native, "set_interval") as set_interval,
            patch.object(classroom.runtime, "warning") as warning,
        ):
            result = classroom.save_option(SETTINGS_INTERVAL, 6, self.data_dir)
        self.assertTrue(result["ok"])
        reload_settings.assert_not_called()
        set_interval.assert_not_called()
        warning.assert_not_called()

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
