# SPDX-License-Identifier: MIT
"""Windows 端口表读取的边界条件测试。"""

import unittest
from unittest.mock import patch

from NeoJiYuTrainer.System.Windows import Ports as ports

_ESTABLISHED = 5


class PortTableTests(unittest.TestCase):
    """验证 UDP/TCP 读取及错误传播。"""

    def test_udp_endpoints_maps_native_rows(self):
        rows = [(4705, 10, 0, 0), (5353, 11, 0, 0)]
        with patch.object(ports.Native, "read_port_table", return_value=rows):
            self.assertEqual(ports.udp_endpoints(), [(4705, 10), (5353, 11)])

    def test_read_failure_propagates_from_native_host(self):
        with (
            patch.object(
                ports.Native,
                "read_port_table",
                side_effect=OSError(5, "读取端口表失败"),
            ),
            self.assertRaisesRegex(OSError, "读取端口表失败"),
        ):
            ports.udp_endpoints()

    def test_tcp_listen_endpoints_combines_ipv4_and_ipv6(self):
        ipv4 = [(4705, 10, 0, ports.TCP_STATE_LISTEN), (5000, 10, 0, _ESTABLISHED)]
        ipv6 = [(8080, 11, 0, ports.TCP_STATE_LISTEN)]

        def read(kind):
            if kind == 1:
                return ipv4
            if kind == 2:
                return ipv6
            raise AssertionError(kind)

        with patch.object(ports.Native, "read_port_table", side_effect=read):
            self.assertEqual(ports.tcp_listen_endpoints(), [(4705, 10), (8080, 11)])

    def test_tcp_ipv6_failure_does_not_drop_ipv4_results(self):
        def read(kind):
            if kind == 1:
                return [(4705, 10, 0, ports.TCP_STATE_LISTEN)]
            raise OSError(5, "IPv6 不可用")

        with patch.object(ports.Native, "read_port_table", side_effect=read):
            self.assertEqual(ports.tcp_listen_endpoints(), [(4705, 10)])

    def test_listening_ports_collects_wanted_pids(self):
        def read(kind):
            if kind == 0:
                return [(1234, 10, 0, 0), (9999, 99, 0, 0)]
            return [(4321, 10, 0, ports.TCP_STATE_LISTEN), (7777, 11, 0, 2)]

        with patch.object(ports.Native, "read_port_table", side_effect=read):
            result = ports.listening_ports({10})
        self.assertEqual(result, {10: {1234, 4321}})


class LoopbackListenTests(unittest.TestCase):
    """验证“只监听回环地址的端口”筛选口径。"""

    def _row(self, pid, port, address=ports.LOOPBACK_ADDRESS, state=None):
        """构造一行端口表结果；状态默认 LISTEN。"""
        return (
            port,
            pid,
            address,
            ports.TCP_STATE_LISTEN if state is None else state,
        )

    def test_only_loopback_listeners_of_wanted_pids_are_reported(self):
        rows = [
            self._row(10, 1234),
            self._row(10, 1234),
            self._row(10, 4321),
            self._row(10, 5555, address=0x0200007F),
            self._row(10, 6666, state=_ESTABLISHED),
            self._row(11, 7777),
        ]
        with patch.object(ports.Native, "read_port_table", return_value=rows):
            result = ports.loopback_listen_ports({10})
        self.assertEqual(list(result), [10])
        self.assertEqual(sorted(result[10]), sorted([1234, 4321]))

    def test_unknown_pid_and_empty_input_return_empty(self):
        rows = [self._row(11, 7777)]
        with patch.object(ports.Native, "read_port_table", return_value=rows):
            self.assertEqual(ports.loopback_listen_ports({10}), {})
            self.assertEqual(ports.loopback_listen_ports(set()), {})

    def test_read_failure_degrades_to_empty(self):
        with patch.object(
            ports.Native,
            "read_port_table",
            side_effect=OSError(5, "读取端口表失败"),
        ):
            self.assertEqual(ports.loopback_listen_ports({10}), {})


if __name__ == "__main__":
    unittest.main()
