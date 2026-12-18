# SPDX-License-Identifier: MIT
"""Windows 端口表读取的边界条件测试。"""

import ctypes
import unittest
from ctypes import wintypes
from types import SimpleNamespace
from unittest.mock import patch

from NeoJiYuTrainer.System.Windows import Ports as ports


class PortTableTests(unittest.TestCase):
    """验证 IP Helper 表大小变化时的重试与错误传播。"""

    def test_read_rows_retries_when_table_grows_between_calls(self):
        calls = 0

        def read_table(buffer, size, ordered, family, table_class, reserved):
            nonlocal calls
            calls += 1
            if buffer is None:
                ctypes.cast(size, ctypes.POINTER(wintypes.DWORD)).contents.value = 4
                return ports._ERROR_INSUFFICIENT_BUFFER
            if calls == 2:
                ctypes.cast(size, ctypes.POINTER(wintypes.DWORD)).contents.value = 8
                return ports._ERROR_INSUFFICIENT_BUFFER
            ctypes.cast(buffer, ctypes.POINTER(wintypes.DWORD)).contents.value = 0
            return ports._NO_ERROR

        with patch.object(
            ports,
            "_iphlpapi",
            return_value=SimpleNamespace(GetExtendedUdpTable=read_table),
        ):
            self.assertEqual(
                ports._read_rows(
                    "GetExtendedUdpTable",
                    ports.UDP_TABLE_OWNER_PID,
                    ports._MibUdpRowOwnerPid,
                ),
                [],
            )
        self.assertEqual(calls, 3)

    def test_read_rows_propagates_non_buffer_errors(self):
        def read_table(buffer, size, ordered, family, table_class, reserved):
            ctypes.cast(size, ctypes.POINTER(wintypes.DWORD)).contents.value = 4
            return 5

        with (
            patch.object(
                ports,
                "_iphlpapi",
                return_value=SimpleNamespace(GetExtendedUdpTable=read_table),
            ),
            self.assertRaisesRegex(OSError, "读取端口表失败"),
        ):
            ports._read_rows(
                "GetExtendedUdpTable",
                ports.UDP_TABLE_OWNER_PID,
                ports._MibUdpRowOwnerPid,
            )


class LoopbackListenTests(unittest.TestCase):
    """验证“只监听回环地址的端口”筛选口径。"""

    # ESTABLISHED：用来验证非监听状态的行会被跳过。
    _ESTABLISHED = 5

    def _row(self, pid, port, address=ports.LOOPBACK_ADDRESS, state=None):
        """构造一行 TCP 表记录；``dwLocalPort`` 按网络字节序存放。"""
        return SimpleNamespace(
            dwState=ports.TCP_STATE_LISTEN if state is None else state,
            dwOwningPid=pid,
            dwLocalAddr=address,
            dwLocalPort=((port & 0xFF) << 8) | ((port >> 8) & 0xFF),
        )

    def test_only_loopback_listeners_of_wanted_pids_are_reported(self):
        rows = [
            self._row(10, 1234),
            self._row(10, 1234),
            self._row(10, 4321),
            self._row(10, 5555, address=0x0200007F),
            self._row(10, 6666, state=self._ESTABLISHED),
            self._row(11, 7777),
        ]
        with patch.object(ports, "_read_rows", return_value=rows):
            result = ports.loopback_listen_ports({10})
        self.assertEqual(list(result), [10])
        self.assertEqual(sorted(result[10]), sorted([1234, 4321]))

    def test_unknown_pid_and_empty_input_return_empty(self):
        rows = [self._row(11, 7777)]
        with patch.object(ports, "_read_rows", return_value=rows):
            self.assertEqual(ports.loopback_listen_ports({10}), {})
            self.assertEqual(ports.loopback_listen_ports(set()), {})

    def test_read_failure_degrades_to_empty(self):
        with patch.object(
            ports, "_read_rows", side_effect=OSError(5, "读取端口表失败")
        ):
            self.assertEqual(ports.loopback_listen_ports({10}), {})


if __name__ == "__main__":
    unittest.main()
