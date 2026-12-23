# SPDX-License-Identifier: MIT
"""用系统 ICMP 接口探测目标主机是否在线。

具体 ICMP 并发、ARP 缓存补偿与地址校验由 Rust 网络库完成。
"""

from NeoJiYuTrainer.System.Net import Native

# 局域网内的回显通常几十毫秒返回，超过这个时间视为没有响应。
_ECHO_TIMEOUT_MS = 400


def ping_hosts(hosts, timeout_ms=_ECHO_TIMEOUT_MS):
    """并发探测主机是否响应 ICMP 回显。

    Args:
        hosts: 要探测的地址序列。
        timeout_ms: 单次回显的等待毫秒数。

    Returns:
        dict: 地址到是否响应的映射；无法探测时返回空字典。
    """
    return Native.ping_hosts(hosts, timeout_ms)
