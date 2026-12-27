# SPDX-License-Identifier: MIT
"""``Features/Classroom/Native.py`` 的单元测试。

测试不去真的加载 DLL：``_load`` 在 ``_LIBRARY`` 被塞进假库后直接返回它，
所以这里只验证参数编组与返回值转换。
"""

import ctypes
import unittest
from unittest.mock import patch

from NeoJiYuTrainer.Features.Classroom import Native
from NeoJiYuTrainer.Shared.NativeLoader import LibraryProxy


class _DecoratedLibrary:
    """只暴露 x86 __stdcall 修饰名的假 DLL。"""

    def __getattr__(self, name):
        if name == "_JiyuClassroomStart@0":
            return "start"
        raise AttributeError(name)


_EXPORTED_FUNCTIONS = {
    "JiyuClassroomAttach",
    "JiyuClassroomClose",
    "JiyuClassroomDetach",
    "JiyuClassroomFakeFull",
    "JiyuClassroomHostBye",
    "JiyuClassroomHostSetLogLevel",
    "JiyuClassroomInit",
    "JiyuClassroomKill",
    "JiyuClassroomPassword",
    "JiyuClassroomReloadSettings",
    "JiyuClassroomRerun",
    "JiyuClassroomRunning",
    "JiyuClassroomInject",
    "JiyuClassroomSetInterval",
    "JiyuClassroomSetNotifyCallback",
    "JiyuClassroomStart",
    "JiyuClassroomStop",
    "JiyuClassroomStudentPath",
    "JiyuClassroomStudentPid",
    "JiyuClassroomUnloadNetFilter",
    "JiyuClassroomUnloadVirus",
    "JiyuClassroomWatch",
    "JiyuTrainerInit",
    "JiyuTrainerSetHookerPath",
    "JiyuTrainerVersion",
}


class _FakeLibrary:
    """记录调用顺序的假 DLL；属性按需生成可调用的桩函数。"""

    def __init__(self):
        self.calls = []
        self.version_text = "1.0"
        self.password_text = "hunter2"
        self.password_result = 1
        self.start_result = 1
        self.running_result = 1
        self.pid = 4242
        self.action_result = 1
        self.stop_result = 0

    def _stub(self, name):
        def call(*args):
            self.calls.append((name, *args))
            if name == "JiyuTrainerVersion":
                return self.version_text
            if name == "JiyuClassroomStudentPid":
                return self.pid
            if name == "JiyuClassroomRunning":
                return self.running_result
            if name == "JiyuClassroomStart":
                return self.start_result
            if name == "JiyuClassroomPassword":
                buffer = args[1]
                if self.password_result:
                    buffer.value = self.password_text
                return self.password_result
            if name == "JiyuClassroomStop":
                return self.stop_result
            return self.action_result

        return call

    def __getattr__(self, name):
        # 只接受 Native.py 真正调用的导出名；拼错或漏导出时直接失败，
        # 不能靠“任意 Jiyu 开头都能造桩”把错误吞掉。
        if name in _EXPORTED_FUNCTIONS:
            stub = self._stub(name)
            object.__setattr__(self, name, stub)
            return stub
        raise AttributeError(name)


class NativeTests(unittest.TestCase):
    def setUp(self):
        self.library = _FakeLibrary()
        self.patcher = patch.object(Native, "_LIBRARY", self.library)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def test_library_proxy_falls_back_to_stdcall_decoration(self):
        proxy = LibraryProxy(_DecoratedLibrary())
        self.assertEqual(proxy.JiyuClassroomStart, "start")

    def test_version_reads_the_dll_string(self):
        self.assertEqual(Native.version(), "1.0")

    def test_start_passes_data_dir_and_hooker(self):
        with patch.object(Native, "_configured_log_level_code", return_value=1):
            self.assertTrue(Native.start("D:/data", "D:/data/GuardX64.dll"))
        names = [call[0] for call in self.library.calls]
        self.assertEqual(
            names,
            [
                "JiyuClassroomHostSetLogLevel",
                "JiyuTrainerInit",
                "JiyuTrainerSetHookerPath",
                "JiyuClassroomStart",
            ],
        )
        self.assertEqual(self.library.calls[1][1], "D:\\data")

    def test_start_without_options_still_applies_saved_log_level(self):
        with patch.object(Native, "_configured_log_level_code", return_value=1):
            self.assertTrue(Native.start())
        self.assertEqual(
            [call[0] for call in self.library.calls],
            ["JiyuClassroomHostSetLogLevel", "JiyuClassroomStart"],
        )

    def test_stop_and_running_flip_the_result(self):
        self.assertTrue(Native.stop())
        self.assertTrue(Native.running())
        self.library.stop_result = 1
        self.assertFalse(Native.stop())
        self.library.running_result = 0
        self.assertFalse(Native.running())

    def test_locate_returns_the_pid(self):
        self.assertEqual(Native.locate(), 4242)

    def test_fake_full_toggles_and_returns_the_new_state(self):
        self.assertEqual(Native.toggle_fake_full(), 1)
        self.library.action_result = 2
        self.assertEqual(Native.toggle_fake_full(), 2)
        self.library.action_result = 0
        self.assertEqual(Native.toggle_fake_full(), 0)
        self.assertEqual(
            self.library.calls,
            [
                ("JiyuClassroomFakeFull",),
                ("JiyuClassroomFakeFull",),
                ("JiyuClassroomFakeFull",),
            ],
        )

    def test_kill_and_rerun_return_booleans(self):
        self.assertTrue(Native.kill())
        self.assertTrue(Native.rerun())
        self.library.action_result = 0
        self.assertFalse(Native.kill())
        self.assertFalse(Native.rerun())

    def test_unload_helpers_forward(self):
        self.assertTrue(Native.unload_virus())
        self.assertTrue(Native.unload_net_filter())
        self.assertEqual(
            [call[0] for call in self.library.calls],
            ["JiyuClassroomUnloadVirus", "JiyuClassroomUnloadNetFilter"],
        )

    def test_watch_starts_the_upstream_host_scan(self):
        with patch.object(Native, "_configured_log_level_code", return_value=1):
            self.assertTrue(Native.watch("D:/data", "D:/data/GuardX64.dll"))
        self.assertEqual(
            [call[0] for call in self.library.calls],
            [
                "JiyuClassroomHostSetLogLevel",
                "JiyuTrainerInit",
                "JiyuTrainerSetHookerPath",
                "JiyuClassroomWatch",
            ],
        )

    def test_notify_callback_is_forwarded(self):
        callback = Native.NOTIFY_CALLBACK(lambda text: None)
        address = ctypes.cast(callback, ctypes.c_void_p).value
        self.assertTrue(Native.set_notify_callback(callback))
        self.assertEqual(
            self.library.calls, [("JiyuClassroomSetNotifyCallback", address)]
        )
        self.assertTrue(Native.set_notify_callback(None))
        self.assertEqual(
            self.library.calls[-1], ("JiyuClassroomSetNotifyCallback", None)
        )

    def test_init_and_host_bye_forward(self):
        with patch.object(Native, "_configured_log_level_code", return_value=1):
            self.assertTrue(Native.init("D:/data", "D:/data/GuardX64.dll"))
        self.assertEqual(
            self.library.calls[-1],
            (
                "JiyuClassroomInit",
                "D:\\data",
                "D:\\data\\GuardX64.dll",
            ),
        )
        self.assertEqual(self.library.calls[0][0], "JiyuClassroomHostSetLogLevel")
        self.assertTrue(Native.host_bye())
        self.assertEqual(self.library.calls[-1], ("JiyuClassroomHostBye",))

    def test_set_log_level_forwards_numeric_threshold(self):
        self.assertTrue(Native.set_log_level(2))
        self.assertEqual(self.library.calls, [("JiyuClassroomHostSetLogLevel", 2)])

    def test_inject_requests_host_injection(self):
        self.assertTrue(Native.inject())
        self.assertEqual(self.library.calls, [("JiyuClassroomInject",)])
        self.library.action_result = 0
        self.assertFalse(Native.inject())

    def test_set_interval_clamps_negative_values(self):
        self.assertTrue(Native.set_interval(4000))
        Native.set_interval(-5)
        self.assertEqual(
            self.library.calls,
            [("JiyuClassroomSetInterval", 4000), ("JiyuClassroomSetInterval", 0)],
        )

    def test_password_copies_the_buffer(self):
        self.assertEqual(Native.password(True), "hunter2")
        self.assertEqual(self.library.calls[0][0], "JiyuClassroomPassword")
        self.assertEqual(self.library.calls[0][1], 1)

    def test_password_returns_empty_when_the_dll_fails(self):
        self.library.password_result = 0
        self.assertEqual(Native.password(False), "")

    def test_set_student_path_and_hooker_path_pass_full_paths(self):
        Native.set_student_path("C:/Jiyu/StudentMain.exe")
        Native.set_hooker_path("C:/data/GuardX64.dll")
        names = [call[0] for call in self.library.calls]
        self.assertIn("JiyuClassroomStudentPath", names)
        self.assertIn("JiyuTrainerSetHookerPath", names)

    def test_unavailable_dll_reports_a_hint(self):
        with (
            patch.object(Native, "_LIBRARY", None),
            patch.object(Native, "_LOAD_FAILED", "缺少原生课堂助手"),
        ):
            self.assertFalse(Native.available())
            self.assertIn("原生课堂助手", Native.missing_message())
            self.assertEqual(Native.password(), "")
            self.assertFalse(Native.kill())


if __name__ == "__main__":
    unittest.main()
