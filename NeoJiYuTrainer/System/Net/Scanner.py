# SPDX-License-Identifier: MIT
"""局域网主机扫描：地址展开、范围校验与原生 ARP 扫描。

范围展开与本机地址探测由 Rust 网络库完成，实际 ARP 探测也由同一个原生
库执行。
"""

import threading

from NeoJiYuTrainer.System.Net import Local as net_local
from NeoJiYuTrainer.System.Net import Native

# 扫描范围限制在一个 /24 的可用主机内，避开网络地址与广播地址。
FIRST_OCTET = 1
LAST_OCTET = 254

_RANGE_ERRORS = {
    1: "地址格式错误，请填写完整的 IPv4 地址",
    2: "起止地址的前三段必须相同，一次只扫一个网段",
    3: "起始地址不能大于结束地址",
    4: "末段请填 1-254，网络地址与广播地址不参与扫描",
}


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
    code, addresses = Native.expand_range(start, end)
    if code:
        raise ValueError(_RANGE_ERRORS.get(code, "IPv4 地址范围无效"))
    return addresses


def scan_hosts(hosts, progress=None, cancel=None, local_ip=None, on_host=None):
    """并发发 ARP 请求，返回有响应的主机；可逐台回调发现的主机。"""
    if cancel is not None and cancel.is_set():
        return []
    if on_host is None:
        return Native.scan(hosts, local_ip=local_ip, progress=progress, cancel=cancel)
    return Native.scan(
        hosts,
        local_ip=local_ip,
        progress=progress,
        cancel=cancel,
        on_host=on_host,
    )


def scan(start=None, end=None, progress=None, cancel=None, on_host=None):
    """扫描起止地址之间响应 ARP 的主机；可逐台回调发现的主机。"""
    if start is None and end is None:
        local_ip = net_local.detect_local_ip(None)
        prefix = local_ip.rsplit(".", 1)[0]
        start = "%s.%d" % (prefix, FIRST_OCTET)
        end = "%s.%d" % (prefix, LAST_OCTET)
    elif start is None:
        # 缺失端必须和已给端处于同一 /24，不能拿本机所在网段去补。
        start = "%s.%d" % (str(end).rsplit(".", 1)[0], FIRST_OCTET)
        local_ip = net_local.detect_local_ip(end)
    elif end is None:
        end = "%s.%d" % (str(start).rsplit(".", 1)[0], LAST_OCTET)
        local_ip = net_local.detect_local_ip(start)
    else:
        local_ip = net_local.detect_local_ip(start)
    hosts = expand_range(start, end)
    return {
        "hosts": scan_hosts(
            hosts,
            progress=progress,
            cancel=cancel,
            local_ip=local_ip,
            on_host=on_host,
        ),
        "total": len(hosts),
    }


def cancel_event():
    """创建一个扫描取消标志，供界面上的“停止”按钮使用。"""
    return threading.Event()
