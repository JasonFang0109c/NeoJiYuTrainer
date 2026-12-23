# SPDX-License-Identifier: MIT
"""核心模块行为回归：托管服务、设置兼容、原生封装与扫描进度。"""

import ctypes
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import NeoJiYuTrainer.Features.Scan.Service as scan_service
import NeoJiYuTrainer.Features.Settings.Data as settings_data
import NeoJiYuTrainer.Shared.HttpServer as http_server
import NeoJiYuTrainer.Shared.Settings as settings_module
import NeoJiYuTrainer.System.Net.Native as net_native
import NeoJiYuTrainer.System.Windows.Native as win_native


class HostedServerRegistryTests(unittest.TestCase):
    def setUp(self):
        self.lock = threading.Lock()

    def _server(self, name, command, closed=False):
        server = Mock()
        server.name = name
        server.command = command
        server.closed = closed
        server.host = "127.0.0.1"
        server.started = False
        server.touched = 0

        def start():
            server.started = True

        def touch():
            server.touched += 1

        server.start.side_effect = start
        server.touch.side_effect = touch
        server.wait.return_value = True
        return server

    def test_reused_server_moves_to_end_and_touches(self):
        first = self._server("first", "whoami")
        second = self._server("second", "ipconfig")
        registry = [first, second]
        factory = Mock()
        result = http_server.get_hosted_server(
            registry,
            self.lock,
            lambda item: item.command == "whoami",
            factory,
        )
        self.assertIs(result, first)
        self.assertEqual(registry, [second, first])
        self.assertEqual(first.touched, 1)
        factory.assert_not_called()

    def test_closed_server_is_removed_and_replaced(self):
        old = self._server("old", "cmd", closed=True)
        registry = [old]
        fresh = self._server("fresh", "cmd")
        result = http_server.get_hosted_server(
            registry, self.lock, lambda item: True, lambda: fresh
        )
        self.assertIs(result, fresh)
        self.assertEqual(registry, [fresh])
        self.assertTrue(fresh.started)

    def test_server_closed_during_touch_is_not_returned(self):
        old = self._server("old", "cmd")
        old.touch.side_effect = lambda: setattr(old, "closed", True)
        fresh = self._server("fresh", "cmd")
        registry = [old]
        result = http_server.get_hosted_server(
            registry, self.lock, lambda item: True, lambda: fresh
        )
        self.assertIs(result, fresh)
        self.assertEqual(registry, [fresh])

    def test_closed_server_during_touch_keeps_later_match(self):
        old = self._server("old", "cmd")
        old.touch.side_effect = lambda: setattr(old, "closed", True)
        kept = self._server("kept", "cmd")
        registry = [old, kept]
        factory = Mock()
        result = http_server.get_hosted_server(
            registry, self.lock, lambda item: True, factory
        )
        self.assertIs(result, kept)
        self.assertEqual(registry, [kept])
        factory.assert_not_called()

    def test_wait_targets_latest_open_server(self):
        older = self._server("older", "cmd")
        newer = self._server("newer", "cmd")
        newer.wait.return_value = False
        registry = [older, newer]
        self.assertFalse(
            http_server.wait_for_hosted_server(registry, self.lock, 0.01, 1)
        )
        newer.wait.assert_called_once_with(0.01, 1)
        older.wait.assert_not_called()
        newer.closed = True
        self.assertTrue(
            http_server.wait_for_hosted_server(registry, self.lock, 0.01, 1)
        )
        older.wait.assert_called_once_with(0.01, 1)

    def test_wait_returns_false_for_empty_or_closed_registry(self):
        closed = self._server("closed", "cmd", closed=True)
        self.assertFalse(
            http_server.wait_for_hosted_server([closed], self.lock, 0.01, 1)
        )
        self.assertFalse(http_server.wait_for_hosted_server([], self.lock, 0.01, 1))


class SettingsCompatibilityTests(unittest.TestCase):
    def setUp(self):
        Path("Build").mkdir(exist_ok=True)
        self._temp = tempfile.TemporaryDirectory(dir="Build")
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        self.path = self.root / settings_data.SETTINGS_FILE_NAME

    def test_legacy_do_not_show_tray_key_is_read_and_inverted(self):
        self.path.write_bytes(
            "[JTSettings]\r\nDoNotShowTrayIcon=TRUE\r\n".encode("utf-16")
        )
        store = settings_module.SettingsStore(self.path)
        self.assertFalse(
            store.value(
                settings_data.SHOW_TRAY_ICON_SETTINGS_KEY,
                settings_data.DEFAULT_SHOW_TRAY_ICON,
            )
        )

    def test_old_project_show_tray_key_still_reads(self):
        self.path.write_bytes("[JTSettings]\r\nShowTrayIcon=FALSE\r\n".encode("utf-16"))
        store = settings_module.SettingsStore(self.path)
        self.assertFalse(
            store.value(
                settings_data.SHOW_TRAY_ICON_SETTINGS_KEY,
                settings_data.DEFAULT_SHOW_TRAY_ICON,
            )
        )

    def test_writing_tray_setting_uses_upstream_key_and_removes_old(self):
        self.path.write_bytes("[JTSettings]\r\nShowTrayIcon=TRUE\r\n".encode("utf-16"))
        store = settings_module.SettingsStore(self.path)
        store.set_value(settings_data.SHOW_TRAY_ICON_SETTINGS_KEY, True)
        store.sync()
        self.assertEqual(store.status(), 0)
        text = self.path.read_text(encoding="utf-16")
        lines = [line.strip() for line in text.splitlines()]
        self.assertIn("DoNotShowTrayIcon=FALSE", lines)
        self.assertFalse(any(line.startswith("ShowTrayIcon=") for line in lines))
        self.assertIn(
            "; 高级配置：上游 ShowTrayIcon 的反义键，TRUE 时不创建系统托盘图标",
            lines,
        )


class NativeWrapperRegressionTests(unittest.TestCase):
    def test_port_callback_uses_uint16_port(self):
        self.assertIs(win_native._PORT_ENUM_CB._argtypes_[0], ctypes.c_uint16)

    def test_remote_read_rejects_non_positive_length_without_loading(self):
        for length in (0, -1, -100):
            with self.subTest(length=length):
                with (
                    patch.object(win_native, "_load") as load,
                    self.assertRaisesRegex(ValueError, "长度必须大于 0"),
                ):
                    win_native.remote_process_read_memory(123, 4096, length)
                load.assert_not_called()

    def test_guard_remote_resolve_passes_generation_presence(self):
        class FakeLibrary:
            def __init__(self):
                self.calls = []

            def JiyuGuardRemoteResolve(self, handle, index, allow, has_gen, gen):
                self.calls.append((handle, index, allow, has_gen, gen))
                return 1

        library = FakeLibrary()
        with (
            patch.object(win_native, "_LIBRARY", library),
            patch.object(win_native, "_LOAD_FAILED", ""),
        ):
            self.assertTrue(win_native.guard_remote_resolve(123, 2, True, 7))
            self.assertTrue(win_native.guard_remote_resolve(123, 3, False, None))
        self.assertEqual(library.calls[0][1:], (2, True, 1, 7))
        self.assertEqual(library.calls[1][1:], (3, False, 0, 0))

    def test_network_bind_host_empty_means_all_interfaces(self):
        self.assertIsNone(net_native._bind_host_bytes(""))
        self.assertIsNone(net_native._bind_host_bytes(None))
        self.assertIsNone(net_native._bind_host_bytes("   "))
        self.assertEqual(net_native._bind_host_bytes(" 127.0.0.1 "), b"127.0.0.1")

    def test_auxiliary_export_stack_sizes_are_declared(self):
        expected = {
            "JiyuNetSetLogPath": 4,
            "JiyuNetNormalizeListenIpv4": 12,
            "JiyuNetTargetCount": 8,
            "JiyuNetTargetEnumerate": 12,
            "JiyuNetExpandRange": 16,
            "JiyuNetDetectLocalIp": 12,
            "JiyuNetPingHosts": 16,
            "JiyuNetScanARPEx": 36,
        }
        for name, stack in expected.items():
            with self.subTest(name=name):
                self.assertEqual(net_native._EXPORT_STACK.get(name), stack)


class ScanProgressRegressionTests(unittest.TestCase):
    def test_cancelled_scan_completed_uses_highest_progress(self):
        # 对外进度回调原样转发每次上报，结果里的 completed 取看到的最大进度。
        seen = []
        cancel = threading.Event()

        def fake_scan(start, end, progress=None, cancel=None, on_host=None):
            progress(3, 5)
            progress(2, 5)
            cancel.set()
            return {
                "hosts": [{"ip": "10.0.0.1", "mac": "AA-BB-CC-DD-EE-FF"}],
                "total": 5,
            }

        with patch.object(scan_service.scanner, "scan", side_effect=fake_scan):
            result = scan_service.scan(
                "10.0.0.1",
                "10.0.0.5",
                progress=lambda done, total: seen.append((done, total)),
                cancel=cancel,
            )
        self.assertEqual(seen, [(3, 5), (2, 5)])
        self.assertEqual(result["completed"], 3)

    def test_completed_equals_total_without_cancel(self):
        def fake_scan(start, end, progress=None, cancel=None, on_host=None):
            progress(1, 2)
            progress(2, 2)
            return {"hosts": [], "total": 2}

        with patch.object(scan_service.scanner, "scan", side_effect=fake_scan):
            result = scan_service.scan("10.0.0.1", "10.0.0.2")
        self.assertEqual(result["completed"], 2)


if __name__ == "__main__":
    unittest.main()
