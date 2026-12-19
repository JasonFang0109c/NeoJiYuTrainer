# SPDX-License-Identifier: MIT
"""Windows 端口到进程的映射。

IP Helper 表读取由 Rust 宿主完成，这里按原有口径筛选 UDP、TCP 监听与
回环地址监听并整理成界面需要的字典。
"""

import sys

from NeoJiYuTrainer.Shared.Logs import Runtime as runtime
from NeoJiYuTrainer.System.Windows import Native

AF_INET = 2
UDP_TABLE_OWNER_PID = 1
TCP_TABLE_OWNER_PID_ALL = 5
NO_ERROR = 0
ERROR_INSUFFICIENT_BUFFER = 122
MAX_TABLE_READ_ATTEMPTS = 3
TCP_STATE_LISTEN = 2
LOOPBACK_ADDRESS = 0x0100007F
AF_INET6 = 23


def _read_rows(kind):
    """读取端口表，返回 ``(端口, 进程号, 本地地址, 状态)`` 元组。"""
    return Native.read_port_table(kind)


def udp_endpoints():
    """返回本机全部 UDP 端点。

    Returns:
        list[tuple[int, int]]: ``(本地端口, 进程号)``。
    """
    if sys.platform != "win32":
        raise OSError("此功能仅支持 Windows")
    return [(port, pid) for port, pid, _address, _state in _read_rows(0)]


def tcp_listen_endpoints():
    """返回本机处于监听状态的 TCP 端点，格式同 :func:`udp_endpoints`。"""
    if sys.platform != "win32":
        raise OSError("此功能仅支持 Windows")
    entries = [
        (port, pid)
        for port, pid, _address, state in _read_rows(1)
        if state == TCP_STATE_LISTEN
    ]
    try:
        entries.extend(
            (port, pid)
            for port, pid, _address, state in _read_rows(2)
            if state == TCP_STATE_LISTEN
        )
    except OSError as error:
        runtime.debug("网络", "读取 IPv6 监听端口表失败", str(error))
    return entries


def loopback_listen_ports(pids):
    """按进程号收集它们只监听 ``127.0.0.1`` 的 TCP 端口。"""
    wanted = {int(pid) for pid in pids}
    if not wanted or sys.platform != "win32":
        return {}
    try:
        rows = _read_rows(1)
    except OSError as error:
        runtime.debug("网络", "读取 TCP 表查询回环监听失败", str(error))
        return {}
    ports = {}
    for port, pid, address, state in rows:
        if state != TCP_STATE_LISTEN:
            continue
        if pid not in wanted:
            continue
        if address != LOOPBACK_ADDRESS:
            continue
        ports.setdefault(pid, set()).add(port)
    return {pid: sorted(values) for pid, values in ports.items()}


def listening_ports(pids):
    """按进程号收集它们监听的 UDP 与 TCP 端口。"""
    wanted = {int(pid) for pid in pids}
    ports = {}
    for reader in (udp_endpoints, tcp_listen_endpoints):
        try:
            entries = reader()
        except OSError as error:
            runtime.debug("网络", "读取端口表失败", "%s：%s" % (reader.__name__, error))
            continue
        for port, pid in entries:
            if pid in wanted:
                ports.setdefault(pid, set()).add(port)
    return ports
