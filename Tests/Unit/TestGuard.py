# SPDX-License-Identifier: MIT
"""课堂防护 DLL 的 Python 侧协议与生命周期测试（不加载真实 DLL）。"""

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
        if name == "JiyuGuardInstall":
            return 1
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
        self.assertEqual(guard.GUARD_HOOK_TOTAL, 39)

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
        self.assertIsNotNone(guard._SENDER_THREAD)
        self.assertTrue(guard._SENDER_THREAD.is_alive())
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
    """共享内存槽位协议的纯内存测试，不创建真实映射。"""

    def _channel(self):
        channel = object.__new__(guard.RemoteCommandChannel)
        entries = (guard._RemoteEntry * guard.REMOTE_SLOTS)()
        entries[0].state = guard.REMOTE_PENDING
        entries[0].process_id = 4321
        command = "whoami /all"
        entries[0].command_length = len(command)
        entries[0].command = command
        entries[2].state = guard.REMOTE_PENDING
        entries[2].process_id = 8765
        entries[2].command_length = 0
        channel._entries = entries
        return channel

    def test_poll_returns_only_valid_pending_commands(self):
        requests = self._channel().poll()
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0].index, 0)
        self.assertEqual(requests[0].process_id, 4321)
        self.assertEqual(requests[0].command, "whoami /all")

    def test_resolve_rejects_stale_generation(self):
        channel = self._channel()
        channel._entries[0].generation = 7
        self.assertFalse(channel.resolve(0, True, 6))
        self.assertEqual(channel._entries[0].state, guard.REMOTE_PENDING)
        self.assertTrue(channel.resolve(0, True, 7))
        self.assertEqual(channel._entries[0].resolve_generation, 7)
        self.assertEqual(channel._entries[0].state, guard.REMOTE_ALLOW)

    def test_resolve_and_deny_all(self):
        channel = self._channel()
        self.assertTrue(channel.resolve(0, True))
        self.assertEqual(channel._entries[0].state, guard.REMOTE_ALLOW)
        self.assertFalse(channel.resolve(0, False))
        self.assertTrue(channel.resolve(2, False))
        self.assertEqual(channel._entries[2].state, guard.REMOTE_DENY)
        channel._entries[1].state = guard.REMOTE_PENDING
        channel.deny_all()
        self.assertEqual(channel._entries[1].state, guard.REMOTE_DENY)
        with self.assertRaises(ValueError):
            channel.resolve(guard.REMOTE_SLOTS, True)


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
        # 卸载只撤钩子，不调用 FreeLibrary：回调可能仍在别的线程栈上，
        # 模块映射留到目标进程退出。
        self.assertEqual(process.freed, [])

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
        ):
            session.start(1)
            self.assertFalse(session.boom())
            self.assertFalse(session.force_stop())
        names = [name for kind, name in process.calls if kind == "call"]
        self.assertNotIn("JiyuGuardBoom", names)
        self.assertIn("JiyuGuardUninstall", names)
        self.assertTrue(process.closed)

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

    def test_update_before_start_is_rejected(self):
        session = guard.GuardSession(1, "x.dll")
        with self.assertRaises(RuntimeError):
            session.update(1)

    def test_loaded_module_prefers_recorded_base(self):
        """有身份标记时只认标记里的基址，不能按文件名找 LibTDAjust。"""
        session = object.__new__(guard.GuardSession)
        session.pid = 123
        session.dll_path = "C:/x/GuardX86.dll"
        with (
            patch.object(guard, "guard_module_base", return_value=0x1000),
            patch.object(guard, "_module_at", return_value="LibTDAjust.dll"),
            patch.object(guard, "_module_base") as by_name,
        ):
            self.assertEqual(
                session._loaded_module(),
                ("LibTDAjust.dll", 0x1000),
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

    def test_loaded_module_ignores_foreign_stub_when_unmarked(self):
        """没有本项目标记时，绝不能调用进程里极域原版 LibTDAjust.dll。"""
        session = object.__new__(guard.GuardSession)
        session.pid = 123
        session.dll_path = "C:/x/GuardX86.dll"
        with (
            patch.object(guard, "guard_module_base", return_value=0),
            patch.object(guard, "_module_base", side_effect=RuntimeError("missing")),
        ):
            self.assertIsNone(session._loaded_module())

    def test_force_stop_booms_then_releases(self):
        # 强制卸载：先发爆破，再卸钩子并关闭本地句柄；模块映射保留。
        session, channel, process = self._session()
        with (
            patch.object(guard, "PolicyChannel", return_value=channel),
            patch.object(guard, "RemoteProcess", return_value=process),
        ):
            session.start(1)
            self.assertTrue(session.force_stop())
        names = [name for kind, name in process.calls if kind == "call"]
        self.assertLess(names.index("JiyuGuardBoom"), names.index("JiyuGuardUninstall"))
        self.assertTrue(channel.closed)
        self.assertTrue(process.closed)
        # 卸载只撤钩子，不调用 FreeLibrary：回调可能仍在别的线程栈上，
        # 模块映射留到目标进程退出。
        self.assertEqual(process.freed, [])

    def test_force_stop_reports_unconfirmed_boom(self):
        # 真实 DLL 的爆破通过 ExitProcess(0) 结束，远程线程退出码是 0；
        # 此时 boom() 为 False，但卸载与本地清理仍必须继续。
        session, channel, process = self._session()

        def call(module, dll_path, name):
            process.calls.append(("call", name))
            return 0 if name == "JiyuGuardBoom" else 1

        process.call_export = call
        with (
            patch.object(guard, "PolicyChannel", return_value=channel),
            patch.object(guard, "RemoteProcess", return_value=process),
        ):
            session.start(1)
            self.assertFalse(session.force_stop())
        names = [name for kind, name in process.calls if kind == "call"]
        self.assertIn("JiyuGuardUninstall", names)
        self.assertTrue(process.closed)

    def test_force_stop_survives_failures(self):
        # 目标进程已退出时爆破与卸载都会抛异常，本地状态仍然要清干净。
        session, channel, process = self._session()

        def fail(module, dll_path, name):
            raise OSError("进程已退出")

        with (
            patch.object(guard, "PolicyChannel", return_value=channel),
            patch.object(guard, "RemoteProcess", return_value=process),
        ):
            session.start(1)
            process.call_export = fail
            self.assertFalse(session.force_stop())
        self.assertTrue(channel.closed)
        self.assertTrue(process.closed)

    def test_inject_mode_is_passed_to_remote_process(self):
        # 设置里选的注入方式要一路传到 RemoteProcess，否则选项等于没接。
        session, channel, _process = self._session()
        session.inject_mode = guard.INJECT_NT_CREATE_THREAD
        seen = []

        def make(pid, mode=None):
            seen.append(mode)
            return FakeProcess(pid)

        with (
            patch.object(guard, "PolicyChannel", return_value=channel),
            patch.object(guard, "RemoteProcess", side_effect=make),
        ):
            session.start(1)
        self.assertEqual(seen, [guard.INJECT_NT_CREATE_THREAD])

    def test_auto_mode_uses_inject32_for_guardx86(self):
        # 32 位目标默认交给同位数注入器，不再从 64 位进程跨位数开远程线程。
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


def _alloc(*args):
    return 0x5000


def _succeed(*args):
    return 1


class _FakeKernel32:
    """只提供 load_library 用到的三个内存函数，不碰真实进程。"""

    def __init__(self):
        self.VirtualAllocEx = _alloc
        self.WriteProcessMemory = _succeed
        self.VirtualFreeEx = _succeed


class InjectModeTests(unittest.TestCase):
    """注入方式的选择与分派：纯内存测试，不真正注入。"""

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

    def _process(self, mode):
        process = object.__new__(guard.RemoteProcess)
        process.pid = 17600
        process.inject_mode = mode
        process.handle = 0x400
        return process

    def test_thread_dispatch_follows_mode(self):
        calls = []
        process = self._process(guard.INJECT_NT_CREATE_THREAD)
        with (
            patch.object(
                guard.RemoteProcess,
                "_remote_thread",
                lambda self, address, parameter: calls.append("remote") or 1,
            ),
            patch.object(
                guard.RemoteProcess,
                "_native_thread",
                lambda self, address, parameter: calls.append("native") or 2,
            ),
        ):
            self.assertEqual(process._thread(0x1000, None), 2)
            process.inject_mode = guard.INJECT_REMOTE_THREAD
            self.assertEqual(process._thread(0x1000, None), 1)
        self.assertEqual(calls, ["native", "remote"])

    def test_wait_thread_stops_polling_after_cancel(self):
        process = self._process(guard.INJECT_REMOTE_THREAD)
        process.cancel_event = threading.Event()
        process.cancel_event.set()

        class _Kernel:
            @staticmethod
            def WaitForSingleObject(thread, timeout):
                return guard.WAIT_TIMEOUT

        with (
            patch.object(guard, "_kernel32", return_value=_Kernel()),
            self.assertRaisesRegex(RuntimeError, "已取消"),
        ):
            process._wait_thread(0x700)

    def test_load_library_uses_apc_path_in_apc_mode(self):
        process = self._process(guard.INJECT_QUEUE_APC)
        seen = []
        with (
            patch.object(guard, "_kernel32", _FakeKernel32),
            patch.object(guard, "_kernel32_export_address", return_value=0x1000),
            patch.object(guard, "_module_base", return_value=0x2000),
            patch.object(
                guard.RemoteProcess,
                "_apc_thread",
                lambda self, address, parameter, name: seen.append(name) or 1,
            ),
            patch.object(
                guard.RemoteProcess,
                "_remote_thread",
                lambda self, address, parameter: self.fail("APC 模式不该新建线程"),
            ),
        ):
            self.assertEqual(process.load_library("C:/x/GuardX64.dll"), 0x2000)
        self.assertEqual(seen, ["GuardX64.dll"])

    def test_apc_thread_queues_all_threads(self):
        # 投递阶段：每个线程都发一次 APC，成功一次即可返回。
        process = self._process(guard.INJECT_QUEUE_APC)
        queued = []

        class _Kernel:
            def OpenThread(self, access, inherit, thread_id):
                return 0x900 + thread_id

            def QueueUserAPC(self, address, thread, parameter):
                queued.append(thread)
                return 1

            def CloseHandle(self, handle):
                return 1

            def Sleep(self, milliseconds):
                return 0

        with (
            patch.object(guard, "_kernel32", _Kernel),
            patch.object(guard, "thread_ids", return_value=[11, 22]),
            patch.object(guard, "_module_base", return_value=0x2000),
        ):
            self.assertEqual(process._apc_thread(0x1000, None, "GuardX64.dll"), 1)
        self.assertEqual(queued, [0x900 + 11, 0x900 + 22])

    def test_apc_thread_without_threads_raises(self):
        process = self._process(guard.INJECT_QUEUE_APC)
        with (
            patch.object(guard, "_kernel32", _FakeKernel32),
            patch.object(guard, "thread_ids", return_value=[]),
            self.assertRaises(RuntimeError),
        ):
            process._apc_thread(0x1000, None, "GuardX64.dll")


class GuardArtifactTests(unittest.TestCase):
    """打包进 Resources 的 Guard DLL 必须包含新增协议与自加载通道。"""

    def test_bundled_dlls_recognize_helper_processes(self):
        root = Path(__file__).resolve().parents[2] / "NeoJiYuTrainer" / "Resources"
        for name in ("GuardX64.dll", "GuardX86.dll"):
            data = (root / "Native" / name).read_bytes()
            for text in ("MasterHelper.exe", "ProcHelper64.exe", "LibTDMaster.dll"):
                with self.subTest(dll=name, text=text):
                    self.assertIn(text.encode("utf-16-le"), data)

    def test_bundled_dlls_include_status_and_stub_channel(self):
        root = Path(__file__).resolve().parents[2] / "NeoJiYuTrainer" / "Resources"
        for name in ("GuardX64.dll", "GuardX86.dll"):
            data = (root / "Native" / name).read_bytes()
            for text in (
                b"TDAjustCreateInstance",
                b"CreateProcessAsUserW",
                b"CreateProcessWithTokenW",
            ):
                with self.subTest(dll=name, text=text):
                    self.assertIn(text, data)
            for text in (
                "JiyuGuardStatus_",
                "LibTDAjust.dll.bak.dll",
                "NeoJiYuTrainerGuard.ini",
                "策略已更新",
                "远程命令（",
                "最小化",
            ):
                with self.subTest(dll=name, text=text):
                    self.assertIn(text.encode("utf-16-le"), data)


if __name__ == "__main__":
    unittest.main()
