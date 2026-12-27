# SPDX-License-Identifier: MIT
"""原生网络库封装的离线测试：参数编组、结果映射与失败文案。"""

import ctypes
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from NeoJiYuTrainer.System.Net import Native as native


class _FakeLibrary:
    """替身：记录 Python 侧传进来的参数，并按用例需要写回结果。"""

    def __init__(self, sent=0, hosts=None, version="1.0"):
        self.sent = sent
        self.hosts = list(hosts or [])
        self.version = version
        self.send_calls = []
        self.scan_calls = []
        self.log_paths = []
        self.log_levels = []

    def JiyuNetVersion(self):
        return self.version

    def JiyuNetSetLogPath(self, path):
        self.log_paths.append(path)
        return 1

    def JiyuNetLogFormatVersion(self):
        return 1

    def JiyuNetSetLogLevel(self, level):
        self.log_levels.append(level)
        return 1

    def JiyuNetSendBatch(
        self, entries, count, hosts, host_count, port, loops, interval, cancel
    ):
        self.send_calls.append(
            {
                "lengths": [entries[index].length for index in range(count)],
                "hosts": [hosts[index] for index in range(host_count)],
                "port": port,
                "loops": loops,
                "interval": interval,
                "cancel": cancel,
            }
        )
        return self.sent

    def JiyuNetScanARP(
        self, local_ip, hosts, count, out, capacity, progress, user, cancel
    ):
        self.scan_calls.append(
            {
                "local_ip": local_ip,
                "hosts": [hosts[index] for index in range(count)],
                "capacity": capacity,
            }
        )
        for index, (ip, mac) in enumerate(self.hosts):
            out[index].ip = ip
            out[index].mac = mac
            if progress is not None:
                progress(index + 1, len(self.hosts), user)
        return len(self.hosts)


class NativeTests(unittest.TestCase):
    def install(self, library):
        patcher = patch.object(native, "_library", library)
        patcher.start()
        self.addCleanup(patcher.stop)
        return library

    def test_native_log_configuration_uses_pid_jsonl_and_shared_level(self):
        library = SimpleNamespace(
            JiyuNetLogFormatVersion=Mock(return_value=1),
            JiyuNetSetLogPath=Mock(return_value=1),
            JiyuNetSetLogLevel=Mock(return_value=1),
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            data_dir = Path(temp_dir) / "Data"
            data_dir.mkdir()
            with patch(
                "NeoJiYuTrainer.Shared.Logs.Levels.configured_minimum_level",
                return_value="WARNING",
            ):
                native._configure_native_logging(library, data_dir)
        self.assertRegex(
            library.JiyuNetSetLogPath.call_args.args[0], r"Net-\d+\.jsonl$"
        )
        self.assertEqual(library.JiyuNetSetLogLevel.call_args.args, (2,))

    def test_legacy_dll_keeps_legacy_text_log_path(self):
        library = SimpleNamespace(JiyuNetSetLogPath=Mock(return_value=1))
        with tempfile.TemporaryDirectory() as temp_dir:
            data_dir = Path(temp_dir) / "Data"
            data_dir.mkdir()
            native._configure_native_logging(library, data_dir)
        self.assertEqual(
            Path(library.JiyuNetSetLogPath.call_args.args[0]).name, "Net.log"
        )

    def test_runtime_level_changes_update_loaded_jsonl_dll(self):
        library = self.install(_FakeLibrary())
        self.assertTrue(native.set_log_level(0))
        self.assertEqual(library.log_levels, [0])

    def test_runtime_level_changes_skip_unloaded_dll(self):
        with patch.object(native, "_library", None):
            self.assertTrue(native.set_log_level(2))

    def test_send_passes_payloads_and_hosts(self):
        library = self.install(_FakeLibrary(sent=4))
        sent = native.send([b"abc", b"de"], ["192.168.1.1", "192.168.1.2"], 4705)
        self.assertEqual(sent, 4)
        call = library.send_calls[0]
        self.assertEqual(call["lengths"], [3, 2])
        self.assertEqual(call["hosts"], [b"192.168.1.1", b"192.168.1.2"])
        self.assertEqual(call["port"], 4705)
        # 只发一轮，轮次由 Python 侧负责。
        self.assertEqual((call["loops"], call["interval"]), (1, 0))
        self.assertIsNone(call["cancel"])

    def test_send_reports_failure(self):
        self.install(_FakeLibrary(sent=-1))
        with self.assertRaisesRegex(OSError, "原生 UDP 发送失败"):
            native.send([b"abc"], ["192.168.1.1"], 4705)

    def test_send_without_input_sends_nothing(self):
        library = self.install(_FakeLibrary(sent=1))
        self.assertEqual(native.send([], ["192.168.1.1"], 4705), 0)
        self.assertEqual(native.send([b"abc"], [], 4705), 0)
        self.assertEqual(library.send_calls, [])

    def test_missing_library_reports_a_chinese_message(self):
        with patch.object(native, "_load", return_value=None):
            self.assertFalse(native.available())
            self.assertEqual(native.version(), "")
            with self.assertRaisesRegex(OSError, "原生网络库"):
                native.send([b"abc"], ["192.168.1.1"], 4705)
            with self.assertRaisesRegex(OSError, "原生网络库"):
                native.scan(["192.168.1.1"])

    def test_version_reads_the_library(self):
        self.install(_FakeLibrary(version="2.5"))
        self.assertEqual(native.version(), "2.5")

    def test_scan_maps_records_and_sorts_addresses(self):
        library = self.install(
            _FakeLibrary(
                hosts=[
                    ("192.168.1.20", "AA-BB-CC-DD-EE-20"),
                    ("192.168.1.9", "AA-BB-CC-DD-EE-09"),
                ]
            )
        )
        found = native.scan(["192.168.1.20", "192.168.1.9"], local_ip="192.168.1.5")
        self.assertEqual(
            found,
            [
                {"ip": "192.168.1.9", "mac": "AA-BB-CC-DD-EE-09"},
                {"ip": "192.168.1.20", "mac": "AA-BB-CC-DD-EE-20"},
            ],
        )
        call = library.scan_calls[0]
        self.assertEqual(call["local_ip"], "192.168.1.5")
        self.assertEqual(call["hosts"], ["192.168.1.20", "192.168.1.9"])
        self.assertEqual(call["capacity"], 2)

    def test_scan_reports_progress(self):
        self.install(_FakeLibrary(hosts=[("192.168.1.9", "AA-BB-CC-DD-EE-09")]))
        seen = []
        native.scan(
            ["192.168.1.9"],
            local_ip="192.168.1.5",
            progress=lambda done, total: seen.append((done, total)),
        )
        self.assertEqual(seen, [(1, 1)])

    def test_scan_stops_when_cancelled(self):
        library = self.install(
            _FakeLibrary(hosts=[("192.168.1.9", "AA-BB-CC-DD-EE-09")])
        )
        cancel = threading.Event()
        cancel.set()
        self.assertEqual(
            native.scan(["192.168.1.9"], local_ip="192.168.1.5", cancel=cancel), []
        )
        self.assertEqual(library.scan_calls, [])

    def test_scan_without_hosts_returns_empty(self):
        self.install(_FakeLibrary())
        self.assertEqual(native.scan([], local_ip="192.168.1.5"), [])

    def test_host_limit_caps_the_capacity(self):
        library = self.install(_FakeLibrary())
        native.scan(["192.168.1.1"] * (native.HOST_LIMIT + 5), local_ip="192.168.1.5")
        self.assertEqual(library.scan_calls[0]["capacity"], native.HOST_LIMIT)

    def test_scan_streams_hosts_through_ex_export(self):
        class _StreamingLibrary(_FakeLibrary):
            def JiyuNetScanARPEx(
                self,
                local_ip,
                hosts,
                count,
                out,
                capacity,
                progress,
                host_found,
                user,
                cancel,
            ):
                self.scan_calls.append(
                    {
                        "local_ip": local_ip,
                        "hosts": [hosts[index] for index in range(count)],
                        "capacity": capacity,
                        "stream": True,
                    }
                )
                for index, (ip, mac) in enumerate(self.hosts):
                    out[index].ip = ip
                    out[index].mac = mac
                    ip_buffer = ctypes.create_unicode_buffer(ip)
                    mac_buffer = ctypes.create_unicode_buffer(mac)
                    host_found(
                        ctypes.addressof(ip_buffer),
                        ctypes.addressof(mac_buffer),
                        user,
                    )
                    if progress is not None:
                        progress(index + 1, len(self.hosts), user)
                return len(self.hosts)

        library = self.install(
            _StreamingLibrary(
                hosts=[
                    ("192.168.1.20", "AA-BB-CC-DD-EE-20"),
                    ("192.168.1.9", "AA-BB-CC-DD-EE-09"),
                ]
            )
        )
        streamed = []
        found = native.scan(
            ["192.168.1.20", "192.168.1.9"],
            local_ip="192.168.1.5",
            on_host=streamed.append,
        )
        self.assertTrue(library.scan_calls[0]["stream"])
        self.assertEqual(
            streamed,
            [
                {"ip": "192.168.1.20", "mac": "AA-BB-CC-DD-EE-20"},
                {"ip": "192.168.1.9", "mac": "AA-BB-CC-DD-EE-09"},
            ],
        )
        self.assertEqual(
            [item["ip"] for item in found], ["192.168.1.9", "192.168.1.20"]
        )

    def test_scan_without_ex_export_reports_hosts_after_finish(self):
        library = self.install(
            _FakeLibrary(
                hosts=[
                    ("192.168.1.20", "AA-BB-CC-DD-EE-20"),
                    ("192.168.1.9", "AA-BB-CC-DD-EE-09"),
                ]
            )
        )
        streamed = []
        found = native.scan(
            ["192.168.1.20", "192.168.1.9"],
            local_ip="192.168.1.5",
            on_host=streamed.append,
        )
        self.assertEqual(streamed, found)
        self.assertEqual(library.scan_calls[0]["capacity"], 2)

    def test_record_layout_matches_the_dll(self):
        self.assertEqual(
            ctypes.sizeof(native._Host), 34 * ctypes.sizeof(ctypes.c_wchar)
        )
        self.assertEqual(native.HOST_IP_LENGTH, 16)
        self.assertEqual(native.HOST_MAC_LENGTH, 18)
