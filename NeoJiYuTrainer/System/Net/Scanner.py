"""用 ARP 请求扫描局域网内存活的主机，并取回物理地址。

同一个网段里主机就算关掉了 ICMP 回显、也没有开 UDP 端口，只要网卡在工作
就会响应 ARP。SendARP 直接问系统要一个地址的物理地址，比 ping 更贴近
“这台机器在不在”这个判断，也能顺手拿到用来做设备标识的 MAC。
"""

import ctypes
import ipaddress
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes

# SendARP 填进来的物理地址最长 8 字节，以太网地址占前 6 字节。
_MAC_BUFFER = 8
# 同时发出的 ARP 请求数量。SendARP 没有超时参数，只能靠并发换速度，
# 一个 /24 网段按 32 并发大约 8 批就能问完。
SCAN_WORKERS = 32
# 扫描范围限制在一个 /24 的可用主机内，避开网络地址与广播地址。
FIRST_OCTET = 1
LAST_OCTET = 254


def _load_arp_api():
    """加载 iphlpapi 并声明 ``SendARP`` 签名；非 Windows 或加载失败时返回 None。"""
    if sys.platform != "win32":
        return None
    try:
        api = ctypes.WinDLL("iphlpapi.dll")
    except OSError:
        return None
    api.SendARP.restype = wintypes.DWORD
    api.SendARP.argtypes = [
        wintypes.ULONG,
        wintypes.ULONG,
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.ULONG),
    ]
    return api


def _address_value(host):
    """把点分地址转成 ``SendARP`` 要的 IPAddr 整数。

    ``IPAddr`` 是网络字节序的 32 位整数，而 Python 的整数值按主机字节序
    解释，所以打包后要按小端还原，和 ``Reachability`` 里 IcmpSendEcho 的
    处理保持一致。
    """
    return int.from_bytes(ipaddress.IPv4Address(host).packed, "little")


def format_mac(raw, length):
    """把 ARP 返回的物理地址格式化成 ``AA-BB-CC-DD-EE-FF``。

    Args:
        raw: ``SendARP`` 写入的字节缓冲区。
        length: 实际写入的字节数。

    Returns:
        str: 大写、以连字符分隔的物理地址；没有字节时返回空串。
    """
    if not length:
        return ""
    return "-".join("%02X" % byte for byte in raw[:length])


def resolve_mac(api, host):
    """对单个地址发一次 ARP 请求。

    Args:
        api: ``_load_arp_api`` 返回的库句柄。
        host: 点分地址。

    Returns:
        str: 物理地址；主机没有响应或地址非法时返回空串。
    """
    try:
        address = _address_value(host)
    except ValueError:
        return ""
    buffer = ctypes.create_string_buffer(_MAC_BUFFER)
    length = wintypes.ULONG(_MAC_BUFFER)
    if api.SendARP(address, 0, ctypes.byref(buffer), ctypes.byref(length)) != 0:
        return ""
    return format_mac(buffer.raw, length.value)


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
    if not FIRST_OCTET <= first_octet <= last_octet <= LAST_OCTET:
        raise ValueError(
            "末段请填 %d-%d，网络地址与广播地址不参与扫描" % (FIRST_OCTET, LAST_OCTET)
        )
    return [
        str(ipaddress.IPv4Address(int(first) + offset))
        for offset in range(last_octet - first_octet + 1)
    ]


def scan_hosts(hosts, workers=SCAN_WORKERS, progress=None, cancel=None):
    """并发发 ARP 请求，返回有响应的主机。

    Args:
        hosts: 待扫描的地址序列。
        workers: 并发数，默认 32。
        progress: 可选回调，每扫完一个地址调用一次，参数为
            ``(已完成数量, 总数)``；由调用方决定是否跨线程更新界面。
        cancel: 可选的 ``threading.Event``，置位后不再发起新的请求。

    Returns:
        list[dict]: 每项含 ``ip`` 与 ``mac``，按地址由小到大排序；
        当前平台不支持时返回空列表。
    """
    api = _load_arp_api()
    if api is None:
        return []
    total = len(hosts)
    found = []

    def probe(host):
        if cancel is not None and cancel.is_set():
            return None
        return host, resolve_mac(api, host)

    with ThreadPoolExecutor(max_workers=max(1, min(workers, total or 1))) as pool:
        for done, result in enumerate(pool.map(probe, hosts), start=1):
            if progress is not None:
                progress(done, total)
            if result is None:
                continue
            host, mac = result
            if mac:
                found.append({"ip": host, "mac": mac})
    found.sort(key=lambda item: ipaddress.IPv4Address(item["ip"]))
    return found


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
    if start is None or end is None:
        from NeoJiYuTrainer.System.Net.Local import detect_local_ip

        prefix = detect_local_ip().rsplit(".", 1)[0]
        start = start or "%s.%d" % (prefix, FIRST_OCTET)
        end = end or "%s.%d" % (prefix, LAST_OCTET)
    hosts = expand_range(start, end)
    return {
        "hosts": scan_hosts(hosts, progress=progress, cancel=cancel),
        "total": len(hosts),
    }


def cancel_event():
    """创建一个扫描取消标志，供界面上的“停止”按钮使用。"""
    return threading.Event()
