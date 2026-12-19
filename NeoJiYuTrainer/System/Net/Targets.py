# SPDX-License-Identifier: MIT
"""IPv4 目标地址解析与数量统计。"""

from NeoJiYuTrainer.System.Net import Native


def _target_value(ip):
    """校验地址文本并去掉首尾空白。

    Raises:
        ValueError: 地址为空或不是字符串。
    """
    if not isinstance(ip, str) or not ip.strip():
        raise ValueError("请填写目标地址")
    return ip.strip()


def is_range_address(ip):
    """判断目标文本是否表示末段范围或 /24 网段。

    只用于决定是否先做范围预扫描；真正的格式校验由 :func:`get_ip` 完成。
    """
    if not isinstance(ip, str):
        return False
    value = ip.strip()
    return "-" in value or "/" in value


def get_ip(ip):
    """把目标地址展开为 IP 列表。

    Args:
        ip: 单个地址、``末段-末段`` 范围或 ``/24`` 网段。

    Returns:
        list[str]: 展开后的 IPv4 地址列表。

    Raises:
        ValueError: 地址为空或格式不受支持。
    """
    value = _target_value(ip)
    code, addresses = Native.enumerate_targets(value)
    if code:
        raise ValueError("IP 格式错误，请使用单个地址、末段范围或 /24 网段")
    return addresses


def count_targets(ip):
    """只统计地址数量，不逐个构造地址对象。

    Args:
        ip: 单个地址、``末段-末段`` 范围或 ``/24`` 网段。

    Returns:
        int: 地址数量。

    Raises:
        ValueError: 地址为空或格式不受支持。
    """
    value = _target_value(ip)
    code, count = Native.target_count(value)
    if code:
        raise ValueError("IP 格式错误，请使用单个地址、末段范围或 /24 网段")
    return count
