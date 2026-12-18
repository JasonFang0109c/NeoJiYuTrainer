# SPDX-License-Identifier: MIT
"""局域网主机扫描：地址展开与范围校验，实际探测交给原生库。

同一个网段里主机就算关掉了 ICMP 回显、也没有开 UDP 端口，只要网卡在工作
就会响应 ARP。ARP 请求由 ``NeoJiYuTrainerNetX64.dll``（Rust 实现，对应上游
``JyUdpAttack.cpp`` 的 ``ScanNetworkIPThread`` 与 ``NetUtils.cpp`` 的
``GetMacByIP``）多线程发出，这里只负责把起止地址展开、校验范围，再把结果交回界面。
"""

import ipaddress
import threading

from NeoJiYuTrainer.System.Net import Native

# 扫描范围限制在一个 /24 的可用主机内，避开网络地址与广播地址。
FIRST_OCTET = 1
LAST_OCTET = 254


def expand_range(start, end):
    """把起止地址展开成待扫描的地址列表。

    Args:
        start: 起始地址，例如 ``192.168.1.1``。
        end: 结束地址，必须与起始地址在同一 ``/24`` 内。

    Returns:
        list[str]: 由小到大的地址列表。

    Raises:
        ValueError: 地址格式不对、前三段不同或末段超出可用主机范围。
    """
    try:
        first = ipaddress.IPv4Address(str(start).strip())
        last = ipaddress.IPv4Address(str(end).strip())
    except ValueError as error:
        raise ValueError("地址格式错误，请填写完整的 IPv4 地址") from error
    if first.packed[:3] != last.packed[:3]:
        raise ValueError("起止地址的前三段必须相同，一次只扫一个网段")
    first_octet = int(first) & 0xFF
    last_octet = int(last) & 0xFF
    if first_octet > last_octet:
        raise ValueError("起始地址不能大于结束地址")
    if not FIRST_OCTET <= first_octet <= LAST_OCTET or not (
        FIRST_OCTET <= last_octet <= LAST_OCTET
    ):
        raise ValueError(
            "末段请填 %d-%d，网络地址与广播地址不参与扫描" % (FIRST_OCTET, LAST_OCTET)
        )
    return [
        str(ipaddress.IPv4Address(int(first) + offset))
        for offset in range(last_octet - first_octet + 1)
    ]


def scan_hosts(hosts, progress=None, cancel=None, local_ip=None):
    """并发发 ARP 请求，返回有响应的主机。

    Args:
        hosts: 待扫描的地址序列。
        progress: 可选回调，每扫完一个地址调用一次，参数为
            ``(已完成数量, 总数)``；由调用方决定是否跨线程更新界面。
        cancel: 可选的 ``threading.Event``，置位后不再发起新的请求。
        local_ip: 本机在该网段的地址，省略时自动探测。

    Returns:
        list[dict]: 每项含 ``ip`` 与 ``mac``，按地址由小到大排序。

    Raises:
        OSError: 原生网络库缺失。
    """
    if cancel is not None and cancel.is_set():
        return []
    return Native.scan(hosts, local_ip=local_ip, progress=progress, cancel=cancel)


def scan(start=None, end=None, progress=None, cancel=None):
    """扫描起止地址之间响应 ARP 的主机。

    Args:
        start: 起始地址；为空时退回 ``FIRST_OCTET`` 所在的本机网段。
        end: 结束地址；为空时与本机网段一起推导。
        progress: 见 ``scan_hosts``。
        cancel: 见 ``scan_hosts``。

    Returns:
        dict: ``hosts`` 为扫描结果，``total`` 为展开后的地址数量。
    """
    from NeoJiYuTrainer.System.Net.Local import detect_local_ip

    # 有明确范围时按范围内的地址挑出口网卡：多网卡机器上默认路由可能是
    # 以太网/虚拟网卡，而用户想扫的是 Wi-Fi 网段，选错网卡会让 254 次
    # SendARP 全部无响应。
    target = start or end
    local_ip = detect_local_ip(target)
    if start is None or end is None:
        prefix = local_ip.rsplit(".", 1)[0]
        start = start or "%s.%d" % (prefix, FIRST_OCTET)
        end = end or "%s.%d" % (prefix, LAST_OCTET)
    hosts = expand_range(start, end)
    return {
        "hosts": scan_hosts(hosts, progress=progress, cancel=cancel, local_ip=local_ip),
        "total": len(hosts),
    }


def cancel_event():
    """创建一个扫描取消标志，供界面上的“停止”按钮使用。"""
    return threading.Event()
