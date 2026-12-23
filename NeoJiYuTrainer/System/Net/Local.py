# SPDX-License-Identifier: MIT
"""本机 IPv4 地址校验与出口地址选择。"""

import ipaddress

from NeoJiYuTrainer.System.Net import Native


def validate_listen_ip(value):
    """校验用户填写的发送端 IP，空值表示自动检测。

    Args:
        value: 用户输入，可以为 None。

    Returns:
        str | None: 规范化后的 IPv4 地址，空输入返回 None。

    Raises:
        ValueError: 地址格式无效。
    """
    if value is None or not str(value).strip():
        return None
    normalized = Native.normalize_listen_ip(str(value).strip())
    if normalized is None:
        raise ValueError("发送端 IP 格式无效")
    address = ipaddress.IPv4Address(normalized)
    if (
        address.is_unspecified
        or address.is_multicast
        or address.is_reserved
        or normalized == "255.255.255.255"
    ):
        raise ValueError("发送端 IP 必须是目标可回连的单播地址")
    return normalized


def detect_local_ip(target=None):
    """检测目标电脑可以回连的本机 IPv4 地址。

    Args:
        target: 目标地址，可以为 None 表示只做通用探测。

    Returns:
        str: 本机 IPv4 地址，全部探测失败时返回 ``127.0.0.1``。
    """
    return Native.detect_local_ip(target)
