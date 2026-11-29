"""原生网络库：UDP 批量发送与ARP 主动扫描。

对应上游 JiYuTrainer 的 ``JyUdpAttack.cpp`` 与 ``NetUtils.cpp``，编译成
``NeoJiYuTrainerNetX64.dll`` / ``NeoJiYuTrainerNetX86.dll`` 放进 ``NeoJiYuTrainer/Resources/Native``。
“地址 × 报文”的发送内层循环与 ARP 请求的并发都在 C++ 里完成，Python 只负责
轮次、间隔、进度回调与界面展示。
"""

import ctypes
import threading

from NeoJiYuTrainer.Shared.Resources import resource_path

# 与 NeoJiYuTrainerNet/JyUdpAttack.h 的 JIYU_NET_HOST_MAX 一致。
HOST_LIMIT = 4096
HOST_IP_LENGTH = 16
HOST_MAC_LENGTH = 18


class _Payload(ctypes.Structure):
    """一条待发送报文，对应 C++ 侧的 ``JiyuNetPayload``。"""

    _fields_ = [("data", ctypes.c_void_p), ("length", ctypes.c_int)]


class _Host(ctypes.Structure):
    """扫描结果，对应 C++ 侧的 ``JiyuNetHost``。"""

    _fields_ = [
        ("ip", ctypes.c_wchar * HOST_IP_LENGTH),
        ("mac", ctypes.c_wchar * HOST_MAC_LENGTH),
    ]


_PROGRESS = ctypes.WINFUNCTYPE(None, ctypes.c_int, ctypes.c_int, ctypes.c_void_p)

_library = None
_load_failed = False
_lock = threading.Lock()


def _dll_name():
    """按解释器位数挑 DLL，与 Hook DLL 的命名方式一致。"""
    return (
        "NeoJiYuTrainerNetX64.dll"
        if ctypes.sizeof(ctypes.c_void_p) == 8
        else "NeoJiYuTrainerNetX86.dll"
    )


def _declare(library):
    """声明四个导出的签名，只做一次。"""
    library.JiyuNetVersion.restype = ctypes.c_wchar_p
    library.JiyuNetVersion.argtypes = []
    library.JiyuNetSendBatch.restype = ctypes.c_int
    library.JiyuNetSendBatch.argtypes = [
        ctypes.POINTER(_Payload),
        ctypes.c_int,
        ctypes.POINTER(ctypes.c_char_p),
        ctypes.c_int,
        ctypes.c_ushort,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.POINTER(ctypes.c_long),
    ]
    library.JiyuNetSend.restype = ctypes.c_int
    library.JiyuNetSend.argtypes = [
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.POINTER(ctypes.c_char_p),
        ctypes.c_int,
        ctypes.c_ushort,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.POINTER(ctypes.c_long),
    ]
    library.JiyuNetScanARP.restype = ctypes.c_int
    library.JiyuNetScanARP.argtypes = [
        ctypes.c_wchar_p,
        ctypes.POINTER(ctypes.c_wchar_p),
        ctypes.c_int,
        ctypes.POINTER(_Host),
        ctypes.c_int,
        _PROGRESS,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_long),
    ]


def _load():
    """加载原生库；缺失或加载失败时返回 None，由调用方给中文提示。"""
    global _library, _load_failed
    if _library is not None:
        return _library
    if _load_failed:
        return None
    with _lock:
        if _library is not None:
            return _library
        try:
            library = ctypes.WinDLL(str(resource_path("Native", _dll_name())))
        except (OSError, AttributeError):
            _load_failed = True
            return None
        _declare(library)
        _library = library
        return _library


def available():
    """原生库是否可用，界面用它决定提示文案。"""
    return _load() is not None


def version():
    """返回原生库版本号；不可用时返回空串。"""
    library = _load()
    return library.JiyuNetVersion() if library else ""


def missing_message():
    """原生库缺失时的统一说明。"""
    return (
        "缺少原生网络库 %s，请用 NeoJiYuTrainerNet/Build.ps1 重新构建，"
        "或从仓库的 Resources/Native 目录补齐" % _dll_name()
    )


def send(payloads, hosts, port):
    """把一批报文发往多个地址，只发一轮。

    轮次、间隔与取消由调用方控制，这里只做“地址 × 报文”的内层循环，
    与上游 ``SendThread`` 的发送段一一对应。

    Args:
        payloads: 报文字节序列。
        hosts: 目标地址序列。
        port: 目标 UDP 端口。

    Returns:
        int: 成功发出的报文条数。

    Raises:
        OSError: 原生库缺失或发送失败。
    """
    library = _load()
    if library is None:
        raise OSError(missing_message())
    if not payloads or not hosts:
        return 0
    buffers = [
        (ctypes.c_char * len(data)).from_buffer_copy(bytes(data)) for data in payloads
    ]
    entries = (_Payload * len(buffers))(
        *[
            _Payload(ctypes.cast(buffer, ctypes.c_void_p), len(data))
            for buffer, data in zip(buffers, payloads, strict=False)
        ]
    )
    encoded = [str(host).encode("ascii") for host in hosts]
    host_array = (ctypes.c_char_p * len(encoded))(*encoded)
    sent = library.JiyuNetSendBatch(
        entries, len(buffers), host_array, len(encoded), port, 1, 0, None
    )
    if sent < 0:
        raise OSError("原生 UDP 发送失败")
    return sent


def scan(hosts, local_ip=None, progress=None, cancel=None):
    """并发发 ARP 请求，返回有响应的主机。

    Args:
        hosts: 待扫描的地址序列。
        local_ip: 本机在该网段的地址，决定从哪块网卡发 ARP；省略时自动探测。
        progress: 可选回调，参数为 ``(已完成数量, 总数)``，由 C++ 侧在每扫完
            一个地址时调用，调用线程不是界面线程。
        cancel: 可选的 ``threading.Event``，置位后 C++ 侧不再发起新请求。

    Returns:
        list[dict]: 每项含 ``ip`` 与 ``mac``，按地址由小到大排序。

    Raises:
        OSError: 原生库缺失。
    """
    library = _load()
    if library is None:
        raise OSError(missing_message())
    if not hosts:
        return []
    if cancel is not None and cancel.is_set():
        return []
    if local_ip is None:
        from NeoJiYuTrainer.System.Net.Local import detect_local_ip

        local_ip = detect_local_ip()
    capacity = min(len(hosts), HOST_LIMIT)
    out = (_Host * capacity)()
    encoded = (ctypes.c_wchar_p * len(hosts))(*[str(host) for host in hosts])

    callback = None
    if progress is not None:

        def on_progress(done, total, _user):
            progress(done, total)

        callback = _PROGRESS(on_progress)

    flag = ctypes.c_long(0)
    stop = threading.Event()
    watcher = None
    if cancel is not None:

        def watch():
            while not stop.is_set():
                if cancel.wait(0.05):
                    flag.value = 1
                    return

        watcher = threading.Thread(target=watch, daemon=True)
        watcher.start()
    try:
        found = library.JiyuNetScanARP(
            str(local_ip),
            encoded,
            len(hosts),
            out,
            capacity,
            callback,
            None,
            ctypes.byref(flag),
        )
    finally:
        stop.set()
        if watcher is not None:
            watcher.join(timeout=1.0)
    result = [
        {"ip": out[index].ip, "mac": out[index].mac} for index in range(max(0, found))
    ]
    result.sort(key=lambda item: tuple(int(part) for part in item["ip"].split(".")))
    return result
