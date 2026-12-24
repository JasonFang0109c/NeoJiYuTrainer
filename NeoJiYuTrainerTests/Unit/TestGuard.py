# SPDX-License-Identifier: MIT
"""课堂防护 DLL 的 Python 侧协议与生命周期测试（核心编排用测试替身）。"""

import ctypes
import struct
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import NeoJiYuTrainer.System.Windows.Guard as guard


class FakeChannel:
    """替代策略共享内存，记录每次写入的防护位。"""

    def __init__(self, pid):
        self.pid = pid
        self.flags = []
        self.extends = []
        self.closed = False

    def update(self, flags, extend=0):
        self.flags.append(int(flags))
        self.extends.append(int(extend))

    def close(self):
        self.closed = True


class FakeProcess:
    """替代远程进程，记录导出调用顺序。"""

    def __init__(self, pid):
        self.pid = pid
        self.calls = []
        self.closed = False
        self.freed = []

    def load_library(self, dll_path):
        self.calls.append(("load", dll_path))
        return 0x1000

    def call_export(self, module, dll_path, name):
        self.calls.append(("call", name))
        return 1

    def free_library(self, module):
        self.freed.append(module)

    def close(self):
        self.closed = True


class GuardProtocolTests(unittest.TestCase):
    def test_policy_roundtrip(self):
        data = guard.pack_policy(31)
        self.assertEqual(len(data), 16)
        self.assertEqual(struct.unpack("<IIII", data)[:3], (0x3150474A, 1, 31))
        self.assertEqual(guard.unpack_policy(data), 31)

    def test_policy_rejects_bad_data(self):
        with self.assertRaises(ValueError):
            guard.unpack_policy(b"\x00" * 8)
        with self.assertRaises(ValueError):
            guard.unpack_policy(struct.pack("<IIII", 1, 1, 0, 0))

    def test_policy_name_and_supported(self):
        self.assertEqual(guard.policy_name(17600), "Local\\JiyuGuardPolicy_17600")
        self.assertEqual(guard.supported(), sys.platform == "win32")
        self.assertEqual(guard.GUARD_HOOK_TOTAL, 42)

    def test_status_channel_reads_installed_flag(self):
        words = (
            guard.STATUS_MAGIC,
            guard.STATUS_VERSION,
            0x3F,
            0x3F,
            0,
            0,
            5,
            0,
            guard.POLICY_SOURCE_INI,
        )
        with (
            patch.object(guard.Native, "guard_status_open", return_value=66),
            patch.object(guard.Native, "guard_status_read", return_value=words),
            patch.object(guard.Native, "guard_status_close") as close,
        ):
            channel = guard.StatusChannel(17600)
            status = channel.read()
            self.assertTrue(status["installed"])
            channel.close()
        close.assert_called_once_with(66)
        self.assertEqual(guard.STATUS_SIZE, 36)
        self.assertEqual(guard.STATUS_VERSION, 1)

    def test_status_channel_marks_residual_uninstall(self):
        words = (
            guard.STATUS_MAGIC,
            guard.STATUS_VERSION,
            0x3F,
            0x3F,
            0,
            0,
            5,
            guard.STATUS_RESIDUAL_FLAG | (1 << 2),
            guard.POLICY_SOURCE_INI,
        )
        with (
            patch.object(guard.Native, "guard_status_open", return_value=66),
            patch.object(guard.Native, "guard_status_read", return_value=words),
            patch.object(guard.Native, "guard_status_close"),
        ):
            channel = guard.StatusChannel(17600)
            status = channel.read()
            self.assertFalse(status["installed"])
            self.assertEqual(status["hooked"], 0x3F | (0x3F << 32))
            channel.close()

    def test_status_channel_rejects_old_layout(self):
        words = (guard.STATUS_MAGIC, 0, 0, 0, 0, 0, 0, 0, 0)
        with (
            patch.object(guard.Native, "guard_status_open", return_value=66),
            patch.object(guard.Native, "guard_status_read", return_value=words),
            patch.object(guard.Native, "guard_status_close"),
        ):
            channel = guard.StatusChannel(17600)
            self.assertIsNone(channel.read())
            channel.close()

    def test_auth_name_and_payload(self):
        self.assertEqual(guard.auth_name(17600), "Local\\JiyuGuardAuth_17600")
        token = bytes(range(32))
        payload = guard.build_auth_payload(token, "hk:reset")
        self.assertEqual(payload[:64], token.hex())
        self.assertEqual(payload[64], ":")
        self.assertEqual(payload[65:], "hk:reset")
        self.assertEqual(guard.AUTH_MAGIC, 0x3141554A)
        self.assertEqual(guard.AUTH_SIZE, 40)

    def test_send_paths_maps_venv_python_to_process_image(self):
        session = guard.GuardSession(17600, "GuardX64.dll")
        image = "E:\\Python\\Python314\\python.exe"
        with (
            patch.object(guard, "_find_guard_window", return_value=1234),
            patch.object(guard, "_process_image_path", return_value=image),
            patch.object(guard, "_send_guard_message", return_value=True) as send,
        ):
            self.assertTrue(
                session.send_paths(
                    "D:\\Project\\.venv\\Scripts\\python.exe",
                    "D:\\Project\\Data\\NeoJiYuTrainer.ini",
                )
            )
        self.assertEqual(
            send.call_args_list[0].args,
            (1234, "hk:path:%s" % image),
        )
        self.assertEqual(
            send.call_args_list[1].args,
            (1234, "hk:inipath:D:\\Project\\Data\\NeoJiYuTrainer.ini"),
        )

    def test_send_paths_keeps_non_python_executable_path(self):
        session = guard.GuardSession(17600, "GuardX64.dll")
        with (
            patch.object(guard, "_find_guard_window", return_value=1234),
            patch.object(
                guard,
                "_process_image_path",
                return_value="E:\\Python\\Python314\\python.exe",
            ),
            patch.object(guard, "_send_guard_message", return_value=True) as send,
        ):
            session.send_paths("D:\\App\\NeoJiYuTrainer.exe", None)
        send.assert_called_once_with(1234, "hk:path:D:\\App\\NeoJiYuTrainer.exe")

    @unittest.skipUnless(sys.platform == "win32", "仅 Windows 创建发送方窗口")
    def test_sender_window_stays_alive_on_dedicated_thread(self):
        first = guard._sender_window()
        self.assertTrue(first)
        self.assertEqual(guard._sender_window(), first)
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.IsWindow.argtypes = (ctypes.c_void_p,)
        user32.IsWindow.restype = ctypes.c_int
        self.assertTrue(user32.IsWindow(first))

    def test_unlock_keyboard_sends_ukt(self):
        session = guard.GuardSession(17600, "GuardX86.dll")
        with (
            patch.object(guard, "_find_guard_window", return_value=1234),
            patch.object(guard, "_send_guard_message", return_value=True) as send,
        ):
            self.assertTrue(session.unlock_keyboard())
        send.assert_called_once_with(1234, "ukt")

    def test_export_rva_mapped_matches_file_layout(self):
        """内存映像按 RVA 展开后查导出，应与按文件布局查到的结果一致。"""

        def u16(data, offset):
            return struct.unpack_from("<H", data, offset)[0]

        def u32(data, offset):
            return struct.unpack_from("<I", data, offset)[0]

        path = Path(__file__).resolve().parents[2] / (
            "NeoJiYuTrainer/Resources/Native/GuardX64.dll"
        )
        data = path.read_bytes()
        pe = u32(data, 0x3C)
        coff = pe + 4
        optional = coff + 20
        size = u32(data, optional + 56)
        image = bytearray(size)
        header_size = u32(data, optional + 60)
        image[:header_size] = data[:header_size]
        sections = u16(data, coff + 2)
        table = optional + u16(data, coff + 16)
        for index in range(sections):
            entry = table + index * 40
            virtual_size = u32(data, entry + 8)
            virtual_address = u32(data, entry + 12)
            raw_size = u32(data, entry + 16)
            raw_offset = u32(data, entry + 20)
            span = min(max(virtual_size, raw_size), raw_size)
            image[virtual_address : virtual_address + span] = data[
                raw_offset : raw_offset + span
            ]
        expected = guard.export_rva(data, "JiyuGuardInstall")
        self.assertEqual(
            guard.export_rva_mapped(bytes(image), "JiyuGuardInstall"), expected
        )


class RemoteChannelTests(unittest.TestCase):
    """远程命令通道的 Python 包装契约；共享内存槽位协议由 Rust 宿主实现。"""

    def _channel(self):
        with patch.object(guard.Native, "guard_remote_open", return_value=77):
            return guard.RemoteCommandChannel(4321)

    def test_poll_returns_requests(self):
        channel = self._channel()
        raw = [
            (0, 4321, "whoami /all", 7),
            (2, 8765, "cmd /c dir", 3),
        ]
        with patch.object(guard.Native, "guard_remote_poll", return_value=raw):
            requests = channel.poll()
        self.assertEqual(len(requests), 2)
        self.assertEqual(
            requests[0], guard.RemoteCommandRequest(0, 4321, "whoami /all", 7)
        )
        self.assertEqual(
            requests[1], guard.RemoteCommandRequest(2, 8765, "cmd /c dir", 3)
        )

    def test_resolve_passes_generation_and_validates_index(self):
        channel = self._channel()
        with patch.object(
            guard.Native, "guard_remote_resolve", return_value=True
        ) as resolve:
            self.assertTrue(channel.resolve(1, True, 7))
        resolve.assert_called_once_with(77, 1, True, 7)
        with patch.object(
            guard.Native, "guard_remote_resolve", return_value=False
        ) as resolve:
            self.assertFalse(channel.resolve(0, False, None))
        resolve.assert_called_once_with(77, 0, False, None)
        with self.assertRaises(ValueError):
            channel.resolve(guard.REMOTE_SLOTS, True)

    def test_deny_all_and_close(self):
        channel = self._channel()
        with patch.object(guard.Native, "guard_remote_deny_all") as deny_all:
            channel.deny_all()
        deny_all.assert_called_once_with(77)
        with patch.object(guard.Native, "guard_remote_close") as close:
            channel.close()
            channel.close()
        close.assert_called_once_with(77)


class GuardSessionTests(unittest.TestCase):
    def _session(self):
        channel = FakeChannel(17600)
        process = FakeProcess(17600)
        session = guard.GuardSession(
            17600, "C:/NeoJiYuTrainer/Resources/Native/GuardX64.dll"
        )
        return session, channel, process

    def test_start_update_and_stop(self):
        session, channel, process = self._session()
        with (
            patch.object(guard, "PolicyChannel", return_value=channel),
            patch.object(guard, "RemoteProcess", return_value=process),
            patch.object(guard, "StatusChannel", side_effect=OSError("missing")),
        ):
            session.start(7)
            self.assertEqual(channel.flags, [7])
            self.assertIn(("call", "JiyuGuardInstall"), process.calls)
            session.update(3)
            self.assertEqual(channel.flags, [7, 3])
            self.assertIn(("call", "JiyuGuardRefresh"), process.calls)
            session.stop()
        self.assertTrue(channel.closed)
        self.assertTrue(process.closed)
        self.assertEqual(process.freed, [])

    def test_remote_poll_waits_for_inflight_poll_before_close(self):
        session = guard.GuardSession(17600, "C:/x/GuardX64.dll")
        started = threading.Event()
        release = threading.Event()
        order = []

        class _Remote:
            def poll(self):
                order.append("poll-start")
                started.set()
                release.wait(2)
                order.append("poll-end")
                return ["req"]

            def close(self):
                order.append("close")

        session.remote = _Remote()
        results = []
        poller = threading.Thread(target=lambda: results.append(session.poll_remote()))
        poller.start()
        self.assertTrue(started.wait(2))
        closer = threading.Thread(target=session.detach)
        closer.start()
        release.wait(0.05)
        self.assertEqual(order, ["poll-start"])
        release.set()
        poller.join(2)
        closer.join(2)
        self.assertEqual(results, [["req"]])
        self.assertEqual(order, ["poll-start", "poll-end", "close"])
        self.assertIsNone(session.remote)
        self.assertEqual(session.poll_remote(), [])
        self.assertFalse(session.resolve_remote(0, True))

    def test_helper_force_stop_never_booms(self):
        session = guard.GuardSession(
            19000,
            "C:/NeoJiYuTrainer/Resources/Native/GuardX64.dll",
            role="helper",
        )
        channel = FakeChannel(19000)
        process = FakeProcess(19000)
        with (
            patch.object(guard, "PolicyChannel", return_value=channel),
            patch.object(guard, "RemoteProcess", return_value=process),
            patch.object(guard, "StatusChannel", side_effect=OSError("missing")),
        ):
            session.start(1)
            self.assertFalse(session.boom())
            self.assertFalse(session.force_stop())
        names = [name for kind, name in process.calls if kind == "call"]
        self.assertNotIn("JiyuGuardBoom", names)
        self.assertIn("JiyuGuardUninstall", names)
        self.assertTrue(process.closed)

    def test_attach_defaults_to_constructor_role(self):
        session = guard.GuardSession(
            19000, "C:/NeoJiYuTrainer/Resources/Native/GuardX64.dll", role="helper"
        )
        process = FakeProcess(19000)
        with (
            patch.object(guard, "RemoteProcess", return_value=process),
            patch.object(
                session, "_loaded_module", return_value=("GuardX64.dll", 0x1000)
            ),
            patch.object(guard, "HeartbeatChannel", side_effect=OSError("missing")),
            patch.object(guard, "RemoteCommandChannel", side_effect=OSError("missing")),
            patch.object(guard, "StatusChannel", side_effect=OSError("missing")),
            patch.object(guard, "PolicyChannel", side_effect=OSError("missing")),
        ):
            session.attach()
            self.assertEqual(session.role, "helper")
            session.attach("student")
            self.assertEqual(session.role, "student")
        self.assertEqual(session.module, 0x1000)
        self.assertFalse(process.closed)

    def test_release_loaded_module_reports_x86_helper_failure(self):
        if sys.platform != "win32":
            self.skipTest("仅 Windows 提供 32 位注入器")
        session = guard.GuardSession(17600, "C:/x/GuardX86.dll")
        completed = subprocess.CompletedProcess([], 25)
        with (
            patch.object(guard, "resource_path", return_value=Path(__file__)),
            patch.object(guard.subprocess, "run", return_value=completed) as run,
            patch.object(guard.runtime, "warning") as warning,
        ):
            session._release_loaded_module(0x1000, "GuardX86.dll")
        run.assert_called_once()
        warning.assert_called_once()
        self.assertIn("退出码：25", warning.call_args.args[2])

    def test_failed_install_rolls_back(self):
        session, channel, process = self._session()

        def call(module, dll_path, name):
            process.calls.append(("call", name))
            return 0 if name == "JiyuGuardInstall" else 1

        process.call_export = call
        with (
            patch.object(guard, "PolicyChannel", return_value=channel),
            patch.object(guard, "RemoteProcess", return_value=process),
            self.assertRaises(RuntimeError),
        ):
            session.start(1)
        self.assertTrue(channel.closed)
        self.assertTrue(process.closed)
        self.assertEqual(process.freed, [0x1000])

    def test_failed_install_keeps_module_when_uninstall_unconfirmed(self):
        session, channel, process = self._session()
        process.call_export = lambda module, dll_path, name: 0
        with (
            patch.object(guard, "PolicyChannel", return_value=channel),
            patch.object(guard, "RemoteProcess", return_value=process),
            self.assertRaises(RuntimeError),
        ):
            session.start(1)
        self.assertFalse(session.uninstall_confirmed)
        self.assertEqual(process.freed, [])

    def test_start_retries_install_after_student_loads_master_dll(self):
        channel = FakeChannel(17600)
        process = FakeProcess(17600)
        results = [0xFFFFFFFE, 1]

        def call(module, dll_path, name):
            process.calls.append(("call", name))
            if name == "JiyuGuardInstall":
                return results.pop(0)
            return 1

        process.call_export = call
        session = guard.GuardSession(
            17600,
            "C:/NeoJiYuTrainer/Resources/Native/GuardX64.dll",
            role="student",
        )
        with (
            patch.object(guard, "PolicyChannel", return_value=channel),
            patch.object(guard, "RemoteProcess", return_value=process),
            patch.object(session, "_wait_for_student_ready", return_value=True) as wait,
            patch.object(guard, "StatusChannel", side_effect=OSError("missing")),
        ):
            session.start(1)
        self.assertEqual(wait.call_count, 1)
        installs = [
            name
            for kind, name in process.calls
            if kind == "call" and name == "JiyuGuardInstall"
        ]
        self.assertEqual(len(installs), 2)
        self.assertEqual(session.module, 0x1000)

    def test_load_with_inject32_reports_helper_exit_code(self):
        session = guard.GuardSession(
            17600, "C:/NeoJiYuTrainer/Resources/Native/GuardX86.dll"
        )
        completed = subprocess.CompletedProcess([], 10)
        with (
            patch.object(guard, "resource_path", return_value=Path(__file__)),
            patch.object(guard.subprocess, "run", return_value=completed),
            self.assertRaisesRegex(RuntimeError, "权限不足.*退出码 10"),
        ):
            session._load_with_inject32()

    def test_inject32_failure_reason_uses_non_overlapping_ranges(self):
        self.assertEqual(guard._inject32_failure_reason(303), "CreateRemoteThread 失败")
        self.assertEqual(guard._inject32_failure_reason(427), "CreateRemoteThread 失败")
        self.assertEqual(guard._inject32_failure_reason(500), "VirtualAllocEx 失败")
        self.assertEqual(guard._inject32_failure_reason(603), "VirtualAllocEx 失败")
        self.assertEqual(guard._inject32_failure_reason(627), "VirtualAllocEx 失败")
        self.assertEqual(guard._inject32_failure_reason(703), "CreateRemoteThread 失败")
        self.assertEqual(guard._inject32_failure_reason(499), "未知错误")

    def test_update_before_start_is_rejected(self):
        session = guard.GuardSession(1, "x.dll")
        with self.assertRaises(RuntimeError):
            session.update(1)

    def test_loaded_module_prefers_recorded_base(self):
        """有身份标记时只认标记里的基址，不按文件名猜测。"""
        session = object.__new__(guard.GuardSession)
        session.pid = 123
        session.dll_path = "C:/x/GuardX86.dll"
        with (
            patch.object(guard, "guard_module_base", return_value=0x1000),
            patch.object(guard, "_module_at", return_value="GuardX86.dll"),
            patch.object(guard, "_module_base") as by_name,
        ):
            self.assertEqual(
                session._loaded_module(),
                ("GuardX86.dll", 0x1000),
            )
        by_name.assert_not_called()

    def test_loaded_module_without_marker_falls_back_to_own_name(self):
        session = object.__new__(guard.GuardSession)
        session.pid = 123
        session.dll_path = "C:/x/GuardX86.dll"
        with (
            patch.object(guard, "guard_module_base", return_value=0),
            patch.object(guard, "_module_base", return_value=0x2000) as by_name,
        ):
            self.assertEqual(session._loaded_module(), ("GuardX86.dll", 0x2000))
        by_name.assert_called_once_with(123, "GuardX86.dll")

    def test_loaded_module_does_not_fall_back_to_other_module(self):
        """没有本项目标记时，找不到自身同名模块就返回空，不能调用其它模块。"""
        session = object.__new__(guard.GuardSession)
        session.pid = 123
        session.dll_path = "C:/x/GuardX86.dll"
        with (
            patch.object(guard, "guard_module_base", return_value=0),
            patch.object(guard, "_module_base", side_effect=RuntimeError("missing")),
        ):
            self.assertIsNone(session._loaded_module())

    def test_force_stop_booms_then_releases(self):
        session, channel, process = self._session()
        with (
            patch.object(guard, "PolicyChannel", return_value=channel),
            patch.object(guard, "RemoteProcess", return_value=process),
            patch.object(guard, "StatusChannel", side_effect=OSError("missing")),
        ):
            session.start(1)
            self.assertTrue(session.force_stop())
        names = [name for kind, name in process.calls if kind == "call"]
        self.assertLess(names.index("JiyuGuardBoom"), names.index("JiyuGuardUninstall"))
        self.assertTrue(channel.closed)
        self.assertTrue(process.closed)
        self.assertEqual(process.freed, [])

    def test_force_stop_reports_unconfirmed_boom(self):
        session, channel, process = self._session()

        def call(module, dll_path, name):
            process.calls.append(("call", name))
            return 0 if name == "JiyuGuardBoom" else 1

        process.call_export = call
        with (
            patch.object(guard, "PolicyChannel", return_value=channel),
            patch.object(guard, "RemoteProcess", return_value=process),
            patch.object(guard, "StatusChannel", side_effect=OSError("missing")),
        ):
            session.start(1)
            self.assertFalse(session.force_stop())
        names = [name for kind, name in process.calls if kind == "call"]
        self.assertIn("JiyuGuardUninstall", names)
        self.assertTrue(process.closed)

    def test_force_stop_survives_failures(self):
        session, channel, process = self._session()

        def fail(module, dll_path, name):
            raise OSError("进程已退出")

        with (
            patch.object(guard, "PolicyChannel", return_value=channel),
            patch.object(guard, "RemoteProcess", return_value=process),
            patch.object(guard, "StatusChannel", side_effect=OSError("missing")),
        ):
            session.start(1)
            process.call_export = fail
            self.assertFalse(session.force_stop())
        self.assertTrue(channel.closed)
        self.assertTrue(process.closed)

    def test_inject_mode_is_passed_to_remote_process(self):
        session, channel, _process = self._session()
        session.inject_mode = guard.INJECT_NT_CREATE_THREAD
        seen = []

        def make(pid, mode=None):
            seen.append(mode)
            return FakeProcess(pid)

        with (
            patch.object(guard, "PolicyChannel", return_value=channel),
            patch.object(guard, "RemoteProcess", side_effect=make),
            patch.object(guard, "StatusChannel", side_effect=OSError("missing")),
        ):
            session.start(1)
        self.assertEqual(seen, [guard.INJECT_NT_CREATE_THREAD])

    def test_auto_mode_uses_inject32_for_guardx86(self):
        session = guard.GuardSession(
            17600, "C:/NeoJiYuTrainer/Resources/Native/GuardX86.dll"
        )
        channel = FakeChannel(17600)
        process = FakeProcess(17600)
        with (
            patch.object(guard, "PolicyChannel", return_value=channel),
            patch.object(guard, "RemoteProcess", return_value=process),
            patch.object(session, "_load_with_inject32", return_value=0x3000),
            patch.object(session, "status", return_value=None),
        ):
            session.start(7)
        self.assertEqual(session.inject_path, "Inject32")
        self.assertEqual(session.module, 0x3000)
        self.assertNotIn(("load", session.dll_path), process.calls)
        self.assertIn(("call", "JiyuGuardInstall"), process.calls)


class InjectModeTests(unittest.TestCase):
    """注入方式规范化与 RemoteProcess 包装的参数转发。"""

    def test_normalize_inject_mode(self):
        self.assertEqual(
            guard.normalize_inject_mode("ntcreatethread"), guard.INJECT_NT_CREATE_THREAD
        )
        self.assertEqual(
            guard.normalize_inject_mode("QueueUserAPC"), guard.INJECT_QUEUE_APC
        )
        self.assertEqual(guard.normalize_inject_mode(None), guard.DEFAULT_INJECT_MODE)
        self.assertEqual(
            guard.normalize_inject_mode("不存在的方式"), guard.DEFAULT_INJECT_MODE
        )

    def test_labels_cover_every_mode(self):
        self.assertEqual(set(guard.INJECT_MODE_LABELS), set(guard.INJECT_MODES))

    def _process(self, mode=guard.INJECT_REMOTE_THREAD):
        process = object.__new__(guard.RemoteProcess)
        process.pid = 17600
        process.inject_mode = mode
        process.handle = 0x400
        process.cancel_event = None
        process.timeout_ms = guard.REMOTE_TIMEOUT_MS
        return process

    def test_remote_process_open_maps_inject_modes(self):
        with patch.object(
            guard.Native, "remote_process_open", return_value=99
        ) as opened:
            for mode, expected in (
                (guard.INJECT_AUTO, 0),
                (guard.INJECT_REMOTE_THREAD, 0),
                (guard.INJECT_NT_CREATE_THREAD, 1),
                (guard.INJECT_QUEUE_APC, 2),
            ):
                process = guard.RemoteProcess(321, mode)
                self.assertEqual(process.handle, 99)
                opened.assert_called_with(321, expected)

    def test_load_library_resolves_path_and_forwards_cancel(self):
        process = self._process(guard.INJECT_QUEUE_APC)
        process.cancel_event = threading.Event()
        with patch.object(
            guard.Native, "remote_process_load_library", return_value=0x2000
        ) as load:
            self.assertEqual(process.load_library("C:/x/GuardX64.dll"), 0x2000)
        args = load.call_args.args
        self.assertEqual(args[0], 0x400)
        self.assertTrue(str(args[1]).endswith("GuardX64.dll"))
        self.assertEqual(args[2], guard.REMOTE_TIMEOUT_MS)
        self.assertFalse(args[3]())

    def test_call_export_and_free_library_delegate(self):
        process = self._process(guard.INJECT_NT_CREATE_THREAD)
        with patch.object(
            guard.Native, "remote_process_call_export", return_value=0xFFFFFFFE
        ) as call:
            result = process.call_export(
                0x1000, "C:/x/GuardX64.dll", "JiyuGuardInstall"
            )
        self.assertEqual(result, 0xFFFFFFFE)
        self.assertEqual(
            call.call_args.args[:4],
            (0x400, 0x1000, "C:/x/GuardX64.dll", "JiyuGuardInstall"),
        )
        with patch.object(
            guard.Native, "remote_process_free_library", return_value=0
        ) as free:
            self.assertFalse(process.free_library(0x1000))
        free.assert_called_once()

    def test_close_is_idempotent_and_frees_native_handle(self):
        process = self._process()
        with patch.object(guard.Native, "remote_process_close") as close:
            process.close()
            process.close()
        close.assert_called_once_with(0x400)
        self.assertIsNone(process.handle)

    def test_native_remote_error_messages(self):
        for status, message in (
            (2, "操作已取消"),
            (3, "远程线程执行超时"),
            (4, "目标进程 LoadLibraryW 返回空"),
            (5, "目标进程没有可用线程，无法投递 APC"),
            (6, "没有线程接受 APC 请求"),
            (7, "目标线程没有进入可警告等待，APC 未能执行"),
        ):
            with (
                self.subTest(status=status),
                self.assertRaisesRegex(RuntimeError, message),
            ):
                guard.Native._remote_failure(status, 0)
        with self.assertRaisesRegex(ValueError, "PE 中找不到导出函数"):
            guard.Native._remote_failure(14, 7, name="Missing")
        with self.assertRaises(OSError):
            guard.Native._remote_failure(1, 5)


class GuardArtifactTests(unittest.TestCase):
    """打包进 Resources 的 Guard DLL 必须包含新增协议与核心功能。"""

    def test_bundled_dlls_recognize_helper_processes(self):
        root = Path(__file__).resolve().parents[2] / "NeoJiYuTrainer" / "Resources"
        for name in ("GuardX64.dll", "GuardX86.dll"):
            data = (root / "Native" / name).read_bytes()
            for text in ("MasterHelper.exe", "ProcHelper64.exe", "LibTDMaster.dll"):
                with self.subTest(dll=name, text=text):
                    self.assertIn(text.encode("utf-16-le"), data)

    def test_bundled_dlls_include_status_and_core_features(self):
        root = Path(__file__).resolve().parents[2] / "NeoJiYuTrainer" / "Resources"
        for name in ("GuardX64.dll", "GuardX86.dll"):
            data = (root / "Native" / name).read_bytes()
            for text in (
                b"CreateProcessAsUserW",
                b"CreateProcessWithTokenW",
            ):
                with self.subTest(dll=name, text=text):
                    self.assertIn(text, data)
            for text in (
                "JiyuGuardStatus_",
                "策略已更新",
                "远程命令（",
                "最小化",
            ):
                with self.subTest(dll=name, text=text):
                    self.assertIn(text.encode("utf-16-le"), data)


if __name__ == "__main__":
    unittest.main()
