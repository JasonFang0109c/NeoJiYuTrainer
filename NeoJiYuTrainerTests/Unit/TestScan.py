# SPDX-License-Identifier: MIT
"""局域网扫描测试：范围校验、原生调用转发与结果整理。"""

import io
import signal
import unittest
from contextlib import redirect_stdout
from unittest import mock

import NeoJiYuTrainer.System.Net.Scanner as scanner
from NeoJiYuTrainer.Features.Scan import Cli as scan_cli
from NeoJiYuTrainer.Features.Scan import Service as scan_service


class ExpandRangeTests(unittest.TestCase):
    def test_single_address(self):
        self.assertEqual(
            scanner.expand_range("192.168.1.9", "192.168.1.9"), ["192.168.1.9"]
        )

    def test_range_keeps_order(self):
        self.assertEqual(
            scanner.expand_range("10.0.0.2", "10.0.0.4"),
            ["10.0.0.2", "10.0.0.3", "10.0.0.4"],
        )

    def test_different_subnets_are_rejected(self):
        with self.assertRaises(ValueError):
            scanner.expand_range("192.168.1.1", "192.168.2.9")

    def test_network_and_broadcast_are_rejected(self):
        with self.assertRaises(ValueError):
            scanner.expand_range("192.168.1.0", "192.168.1.10")
        with self.assertRaises(ValueError):
            scanner.expand_range("192.168.1.1", "192.168.1.255")

    def test_invalid_text_is_rejected(self):
        with self.assertRaises(ValueError):
            scanner.expand_range("192.168.1", "192.168.1.9")


class DefaultRangeTests(unittest.TestCase):
    def test_uses_local_prefix(self):
        with mock.patch.object(
            scan_service.net_local, "detect_local_ip", return_value="192.168.5.77"
        ):
            self.assertEqual(
                scan_service.default_range(), ("192.168.5.1", "192.168.5.254")
            )


class ScanTests(unittest.TestCase):
    def test_forwards_hosts_and_callbacks_to_the_native_library(self):
        hosts = ["10.0.0.1", "10.0.0.2"]
        given = []
        progress = []

        def progress_cb(done, total):
            progress.append((done, total))

        def fake_scan(targets, local_ip=None, progress=None, cancel=None, on_host=None):
            given.append(list(targets))
            progress(1, len(targets))
            progress(len(targets), len(targets))
            return [{"ip": "10.0.0.1", "mac": "AA-BB-CC-DD-EE-FF"}]

        with mock.patch.object(scanner.Native, "scan", side_effect=fake_scan):
            found = scanner.scan_hosts(hosts, progress=progress_cb)
        self.assertEqual(given[0], hosts)
        self.assertEqual(progress[-1], (2, 2))
        self.assertEqual([item["ip"] for item in found], ["10.0.0.1"])

    def test_on_host_callback_is_forwarded_to_native_scan(self):
        events = []

        def fake_scan(targets, local_ip=None, progress=None, cancel=None, on_host=None):
            on_host({"ip": "10.0.0.1", "mac": "AA-BB-CC-DD-EE-FF"})
            return [{"ip": "10.0.0.1", "mac": "AA-BB-CC-DD-EE-FF"}]

        with mock.patch.object(scanner.Native, "scan", side_effect=fake_scan):
            scanner.scan_hosts(["10.0.0.1"], on_host=events.append)
        self.assertEqual(events, [{"ip": "10.0.0.1", "mac": "AA-BB-CC-DD-EE-FF"}])

    def test_service_forwards_on_host_stream_callback(self):
        events = []

        def fake_scan(start, end, progress=None, cancel=None, on_host=None):
            on_host({"ip": "10.0.0.2", "mac": "11-22-33-44-55-66"})
            return {
                "hosts": [{"ip": "10.0.0.2", "mac": "11-22-33-44-55-66"}],
                "total": 1,
            }

        with mock.patch.object(scan_service.scanner, "scan", side_effect=fake_scan):
            result = scan_service.scan("10.0.0.2", "10.0.0.2", on_host=events.append)
        self.assertEqual(events, [{"ip": "10.0.0.2", "mac": "11-22-33-44-55-66"}])
        self.assertEqual(len(result["hosts"]), 1)

    def test_cancel_stops_probing(self):
        cancel = scanner.cancel_event()
        cancel.set()
        with mock.patch.object(scanner.Native, "scan") as native_scan:
            self.assertEqual(scanner.scan_hosts(["10.0.0.1"], cancel=cancel), [])
        native_scan.assert_not_called()

    def test_missing_library_reports_a_chinese_message(self):
        with (
            mock.patch.object(
                scanner.Native,
                "scan",
                side_effect=OSError(scanner.Native.missing_message()),
            ),
            self.assertRaisesRegex(OSError, "原生网络库"),
        ):
            scanner.scan_hosts(["10.0.0.1"])


class ScanAdapterTests(unittest.TestCase):
    def test_scan_uses_adapter_for_the_requested_subnet(self):
        calls = []

        def fake_scan(targets, local_ip=None, progress=None, cancel=None, on_host=None):
            calls.append(local_ip)
            return []

        with (
            mock.patch(
                "NeoJiYuTrainer.System.Net.Local.detect_local_ip",
                return_value="10.20.30.40",
            ) as detect,
            mock.patch.object(scanner.Native, "scan", side_effect=fake_scan),
        ):
            scanner.scan("10.20.30.1", "10.20.30.20")
        detect.assert_called_once_with("10.20.30.1")
        self.assertEqual(calls, ["10.20.30.40"])

    def test_scanner_fills_missing_end_from_given_prefix(self):
        calls = []
        with (
            mock.patch.object(
                scanner.net_local, "detect_local_ip", return_value="172.16.8.9"
            ) as detect,
            mock.patch.object(
                scanner.Native,
                "scan",
                side_effect=lambda *args, **kwargs: calls.append((args, kwargs)) or [],
            ),
            mock.patch.object(
                scanner,
                "expand_range",
                side_effect=lambda start, end: calls.append((start, end)) or [start],
            ),
        ):
            scanner.scan(start="10.20.30.5", end=None)
        detect.assert_called_with("10.20.30.5")
        self.assertIn(("10.20.30.5", "10.20.30.254"), calls)

    def test_one_end_is_completed_in_the_same_slash_24(self):
        self.assertEqual(
            scan_service.complete_range("10.20.30.5", None),
            ("10.20.30.5", "10.20.30.254"),
        )
        self.assertEqual(
            scan_service.complete_range(None, "10.20.30.9"),
            ("10.20.30.1", "10.20.30.9"),
        )


class ResolveOnlineTargetsTests(unittest.TestCase):
    def test_single_target_does_not_scan(self):
        with mock.patch.object(scan_service, "scan") as scan:
            alive, scanned = scan_service.resolve_online_targets(
                "10.0.0.5", ["10.0.0.5"]
            )
        self.assertEqual(alive, ["10.0.0.5"])
        self.assertFalse(scanned)
        scan.assert_not_called()

    def test_range_scans_and_filters_online_hosts(self):
        messages = []

        def fake_scan(start, end, progress=None, cancel=None, on_host=None):
            progress(3, 3)
            return {
                "hosts": [
                    {"ip": "10.0.0.2", "mac": "AA"},
                    {"ip": "10.0.0.4", "mac": "BB"},
                ],
                "total": 4,
            }

        with mock.patch.object(scan_service, "scan", side_effect=fake_scan) as scan:
            alive, scanned = scan_service.resolve_online_targets(
                "10.0.0.1-4",
                ["10.0.0.1", "10.0.0.2", "10.0.0.3", "10.0.0.4"],
                emit=messages.append,
                category="重放攻击",
            )
        self.assertTrue(scanned)
        self.assertEqual(alive, ["10.0.0.2", "10.0.0.4"])
        scan.assert_called_once()
        self.assertEqual(scan.call_args.args, ("10.0.0.1", "10.0.0.4"))
        self.assertTrue(any("先扫描范围内在线主机" in m for m in messages))
        self.assertTrue(any("范围内发现 2 台在线主机" in m for m in messages))

    def test_range_without_online_hosts_raises(self):
        def fake_scan(start, end, progress=None, cancel=None, on_host=None):
            return {"hosts": [], "total": 3}

        with (
            mock.patch.object(scan_service, "scan", side_effect=fake_scan),
            self.assertRaisesRegex(RuntimeError, "没有发现.*在线主机"),
        ):
            scan_service.resolve_online_targets(
                "10.0.0.1-3", ["10.0.0.1", "10.0.0.2", "10.0.0.3"]
            )


class ScanCliTests(unittest.TestCase):
    def test_arguments_default_to_none(self):
        from NeoJiYuTrainer.Start import Parser as cli_parser

        arguments = cli_parser.build_group_parser().parse_args(["remote", "scan"])
        self.assertEqual(arguments.command, "scan")
        self.assertIsNone(arguments.scan_start)
        self.assertIsNone(arguments.scan_end)

    def test_arguments_accept_range(self):
        from NeoJiYuTrainer.Start import Parser as cli_parser

        arguments = cli_parser.build_group_parser().parse_args(
            ["remote", "scan", "--start", "10.0.0.2", "--end", "10.0.0.9"]
        )
        self.assertEqual(arguments.scan_start, "10.0.0.2")
        self.assertEqual(arguments.scan_end, "10.0.0.9")

    def test_run_prints_hosts(self):
        class Arguments:
            scan_start = "10.0.0.1"
            scan_end = "10.0.0.2"

        result = {
            "hosts": [{"ip": "10.0.0.1", "mac": "AA-BB-CC-DD-EE-FF"}],
            "total": 2,
        }
        output = io.StringIO()
        with (
            mock.patch.object(scan_cli, "scan", return_value=result) as patched,
            redirect_stdout(output),
        ):
            code = scan_cli.run_scan_command(Arguments())
        self.assertEqual(code, 0)
        patched.assert_called_once()
        self.assertEqual(patched.call_args.args, ("10.0.0.1", "10.0.0.2"))
        text = output.getvalue()
        self.assertIn("扫描 10.0.0.1 - 10.0.0.2", text)
        self.assertIn("地址", text)
        self.assertIn("物理地址", text)
        self.assertIn("10.0.0.1", text)
        self.assertIn("AA-BB-CC-DD-EE-FF", text)
        self.assertIn("共扫描 2 个地址，发现 1 台在线主机", text)
        self.assertNotIn("\x1b[", text)

    def test_invalid_range_returns_one(self):
        class Arguments:
            scan_start = "10.0.0.1"
            scan_end = "10.0.1.2"

        output = io.StringIO()
        with (
            mock.patch.object(
                scan_cli, "scan", side_effect=ValueError("起止地址的前三段必须相同")
            ),
            redirect_stdout(output),
        ):
            self.assertEqual(scan_cli.run_scan_command(Arguments()), 1)
        self.assertIn("起止地址的前三段必须相同", output.getvalue())

    def test_scan_progress_and_summary_panel(self):
        class Arguments:
            scan_start = "10.0.0.1"
            scan_end = "10.0.0.32"

        def fake_scan(start, end, progress=None, cancel=None):
            progress(16, 32)
            progress(32, 32)
            return {"hosts": [], "total": 32}

        output = io.StringIO()
        with (
            mock.patch.object(scan_cli, "scan", side_effect=fake_scan),
            redirect_stdout(output),
        ):
            code = scan_cli.run_scan_command(Arguments())
        self.assertEqual(code, 0)
        text = output.getvalue()
        self.assertIn("[*] 已扫描 16/32", text)
        self.assertIn("[*] 已扫描 32/32", text)
        self.assertIn("共扫描 32 个地址，发现 0 台在线主机", text)
        self.assertIn("扫描结果", text)
        self.assertNotIn("\x1b[", text)

    def test_sigint_handler_cancels_and_returns_130(self):
        class Arguments:
            scan_start = "10.0.0.1"
            scan_end = "10.0.0.4"

        output = io.StringIO()
        previous = signal.getsignal(signal.SIGINT)
        with (
            mock.patch.object(scan_cli.signal, "signal") as sentinel,
            redirect_stdout(output),
        ):

            def fake_scan(start, end, progress=None, cancel=None):
                handler = sentinel.call_args_list[0].args[1]
                handler(signal.SIGINT, None)
                return {
                    "hosts": [{"ip": "10.0.0.1", "mac": "AA-BB-CC-DD-EE-FF"}],
                    "total": 4,
                    "completed": 2,
                }

            with mock.patch.object(scan_cli, "scan", side_effect=fake_scan):
                code = scan_cli.run_scan_command(Arguments())
        self.assertEqual(code, 130)
        self.assertIs(signal.getsignal(signal.SIGINT), previous)
        text = output.getvalue()
        self.assertIn("正在停止扫描", text)
        self.assertIn("已扫描 2/4 个地址，发现 1 台在线主机", text)
        self.assertIn("AA-BB-CC-DD-EE-FF", text)
        self.assertNotIn("\x1b[", text)


if __name__ == "__main__":
    unittest.main()
