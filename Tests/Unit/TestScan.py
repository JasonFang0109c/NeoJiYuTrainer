"""局域网扫描测试：范围校验、物理地址格式化与结果整理。"""

import unittest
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


class FormatMacTests(unittest.TestCase):
    def test_uppercase_with_hyphens(self):
        self.assertEqual(
            scanner.format_mac(bytes([0xAA, 0xBB, 0x0C, 0x00, 0x11, 0x2F]), 6),
            "AA-BB-0C-00-11-2F",
        )

    def test_empty_length(self):
        self.assertEqual(scanner.format_mac(b"\x00" * 8, 0), "")


class DefaultRangeTests(unittest.TestCase):
    def test_uses_local_prefix(self):
        with mock.patch.object(
            scan_service.net_local, "detect_local_ip", return_value="192.168.5.77"
        ):
            self.assertEqual(
                scan_service.default_range(), ("192.168.5.1", "192.168.5.254")
            )


class ScanTests(unittest.TestCase):
    def test_progress_reported_and_missing_hosts_skipped(self):
        hosts = ["10.0.0.1", "10.0.0.2", "10.0.0.3"]
        seen = []

        def fake_resolve(_api, host):
            # 中间一台没有响应，结果里只剩两台。
            return "" if host == "10.0.0.2" else "AA-BB-CC-DD-EE-FF"

        with (
            mock.patch.object(scanner, "_load_arp_api", return_value=object()),
            mock.patch.object(scanner, "resolve_mac", side_effect=fake_resolve),
        ):
            found = scanner.scan_hosts(
                hosts,
                workers=2,
                progress=lambda done, total: seen.append((done, total)),
            )
        self.assertEqual([item["ip"] for item in found], ["10.0.0.1", "10.0.0.3"])
        self.assertEqual(seen[-1], (3, 3))

    def test_cancel_stops_probing(self):
        cancel = scanner.cancel_event()
        cancel.set()
        with mock.patch.object(scanner, "_load_arp_api", return_value=object()):
            self.assertEqual(scanner.scan_hosts(["10.0.0.1"], cancel=cancel), [])

    def test_unsupported_platform_returns_empty(self):
        with mock.patch.object(scanner, "_load_arp_api", return_value=None):
            self.assertEqual(scanner.scan_hosts(["10.0.0.1"]), [])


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
        with (
            mock.patch.object(scan_cli, "scan", return_value=result) as patched,
            mock.patch("builtins.print") as printed,
        ):
            code = scan_cli.run_scan_command(Arguments())
        self.assertEqual(code, 0)
        patched.assert_called_once()
        self.assertEqual(patched.call_args.args, ("10.0.0.1", "10.0.0.2"))
        printed.assert_any_call("[+] %-15s %s" % ("10.0.0.1", "AA-BB-CC-DD-EE-FF"))
        printed.assert_any_call("共扫描 2 个地址，发现 1 台在线主机")

    def test_invalid_range_returns_one(self):
        class Arguments:
            scan_start = "10.0.0.1"
            scan_end = "10.0.1.2"

        with (
            mock.patch.object(
                scan_cli, "scan", side_effect=ValueError("起止地址的前三段必须相同")
            ),
            mock.patch("builtins.print"),
        ):
            self.assertEqual(scan_cli.run_scan_command(Arguments()), 1)


if __name__ == "__main__":
    unittest.main()
