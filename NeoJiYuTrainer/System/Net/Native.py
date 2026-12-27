# SPDX-License-Identifier: MIT
"""原生网络库：UDP 批量发送与 ARP 主动扫描。

对应上游 JiYuTrainer 的 ``JyUdpAttack.cpp`` 与 ``NetUtils.cpp`` 的 Rust 实现，由
``NeoJiYuTrainerNet/`` 的 crate 通过 ``windows`` 与 ``parking_lot`` 构建成
``NeoJiYuTrainerNetX64.dll`` / ``NeoJiYuTrainerNetX86.dll``，放进
``NeoJiYuTrainer/Resources/Native``。“地址 × 报文”的发送内层循环与 ARP
请求的并发都在原生库里完成，Python 只负责轮次、间隔、进度回调与界面展示。
"""

import ctypes
import threading
from contextlib import suppress

from NeoJiYuTrainer.Shared.Logs import Runtime as runtime
from NeoJiYuTrainer.Shared.Resources import resource_path

# 单次扫描最多返回的主机数量；调用方传入更多地址时在 Python 侧截断。
HOST_LIMIT = 4096
HOST_IP_LENGTH = 16
HOST_MAC_LENGTH = 18


class _Payload(ctypes.Structure):
    """一条待发送报文，对应原生侧的 ``JiyuNetPayload``。"""

    _fields_ = [("data", ctypes.c_void_p), ("length", ctypes.c_int)]


class _Host(ctypes.Structure):
    """扫描结果，对应原生侧的 ``JiyuNetHost``。"""

    _fields_ = [
        ("ip", ctypes.c_wchar * HOST_IP_LENGTH),
        ("mac", ctypes.c_wchar * HOST_MAC_LENGTH),
    ]


class _Delivery(ctypes.Structure):
    """单个目标的送达结果，对应原生侧的 ``JiyuNetDelivery``。"""

    _fields_ = [
        ("host", ctypes.c_char * HOST_IP_LENGTH),
        ("sent", ctypes.c_int),
        ("state", ctypes.c_int),
        ("detail", ctypes.c_char * 128),
    ]


class _FileStatus(ctypes.Structure):
    """原生文件服务的状态，对应 Rust 侧 ``JiyuFileServerStatus``。"""

    _fields_ = [
        ("requestedStage", ctypes.c_int),
        ("servedCount", ctypes.c_int),
        ("bytesSent", ctypes.c_longlong),
        ("errorCode", ctypes.c_int),
    ]


_PROGRESS = ctypes.WINFUNCTYPE(None, ctypes.c_int, ctypes.c_int, ctypes.c_void_p)
_ROUND_PROGRESS = ctypes.WINFUNCTYPE(None, ctypes.c_int, ctypes.c_int, ctypes.c_void_p)
_HOST_FOUND = ctypes.WINFUNCTYPE(
    None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p
)

# 旧版 x86 DLL 的 __stdcall 导出带 `_Name@字节数` 修饰；当前 DLL 使用无修饰名，
# Python 按无修饰名查找，缺失时按这里给出的参数栈大小回退到修饰名。
_EXPORT_STACK = {
    "JiyuNetVersion": 0,
    "JiyuNetLogFormatVersion": 0,
    "JiyuNetSetLogLevel": 4,
    "JiyuNetSendBatch": 32,
    "JiyuNetSendTracked": 48,
    "JiyuNetScanARP": 32,
    "JiyuNetScanARPEx": 36,
    "JiyuScriptServerStart": 20,
    "JiyuScriptServerStartEx": 24,
    "JiyuScriptServerServed": 4,
    "JiyuScriptServerServedCount": 4,
    "JiyuScriptServerSetBody": 12,
    "JiyuScriptServerStop": 4,
    "JiyuFileServerCreate": 28,
    "JiyuFileServerSetScript": 12,
    "JiyuFileServerStart": 4,
    "JiyuFileServerGetStatus": 8,
    "JiyuFileServerStop": 4,
    "JiyuShellServerStart": 12,
    "JiyuShellServerConnected": 4,
    "JiyuShellServerAddress": 12,
    "JiyuShellServerPoll": 12,
    "JiyuShellServerSend": 12,
    "JiyuShellServerStop": 4,
    "JiyuNetSetLogPath": 4,
    "JiyuNetNormalizeListenIpv4": 12,
    "JiyuNetTargetCount": 8,
    "JiyuNetTargetEnumerate": 12,
    "JiyuNetExpandRange": 16,
    "JiyuNetDetectLocalIp": 12,
    "JiyuNetPingHosts": 16,
}


def _bind_host_bytes(bind_host):
    """把监听地址编码为 C 字符串；空串/None 传 NULL 表示绑定全部网卡。"""
    text = str(bind_host or "").strip()
    return text.encode("ascii") if text else None


def _resolve_export(library, name):
    """按无修饰名取导出；x86 旧 DLL 回退到 __stdcall 修饰名。"""
    try:
        return getattr(library, name)
    except AttributeError:
        stack = _EXPORT_STACK.get(name)
        if stack is None:
            raise
        return getattr(library, f"_{name}@{stack}")


def _configure_native_logging(library, data_dir=None):
    """Configure versioned native JSONL logging without changing legacy DLL behavior."""
    if not hasattr(library, "JiyuNetSetLogPath"):
        return
    library.JiyuNetSetLogPath.restype = ctypes.c_int
    library.JiyuNetSetLogPath.argtypes = [ctypes.c_wchar_p]
    try:
        from NeoJiYuTrainer.Shared.Paths import portable_log_path

        log_directory = portable_log_path(data_dir).parent
        jsonl_supported = False
        if hasattr(library, "JiyuNetLogFormatVersion"):
            library.JiyuNetLogFormatVersion.restype = ctypes.c_int
            library.JiyuNetLogFormatVersion.argtypes = []
            jsonl_supported = library.JiyuNetLogFormatVersion() == 1
        if jsonl_supported:
            from NeoJiYuTrainer.Shared.Logs.Files import active_path

            log_path = str(active_path(log_directory, "net"))
        else:
            # Older DLLs still use their legacy text format and must not receive JSONL paths.
            log_path = str(log_directory / "Net.log")
        if not library.JiyuNetSetLogPath(log_path):
            runtime.warning("网络", "原生网络库日志文件设置失败", log_path)
        if jsonl_supported and hasattr(library, "JiyuNetSetLogLevel"):
            from NeoJiYuTrainer.Shared.Logs.Levels import configured_minimum_level

            library.JiyuNetSetLogLevel.restype = ctypes.c_int
            library.JiyuNetSetLogLevel.argtypes = [ctypes.c_int]
            level = configured_minimum_level(data_dir)
            level_code = {"DEBUG": 0, "INFO": 1, "WARNING": 2, "ERROR": 3}[level]
            if not library.JiyuNetSetLogLevel(level_code):
                runtime.debug("网络", "原生网络库日志等级设置失败", level)
    except (OSError, TypeError, ValueError, ImportError) as error:
        runtime.debug("网络", "设置原生网络库日志路径失败", str(error))


_library = None
_load_failed = False
_load_error = ""
_lock = threading.Lock()


def _dll_name():
    """按解释器位数挑 DLL，与 Hook DLL 的命名方式一致。"""
    return (
        "NeoJiYuTrainerNetX64.dll"
        if ctypes.sizeof(ctypes.c_void_p) == 8
        else "NeoJiYuTrainerNetX86.dll"
    )


_NET_STRING_CB = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)(
    None, ctypes.c_void_p, ctypes.c_void_p
)


def _declare(library):
    """声明导出签名，只做一次。"""
    # 先把 x86 修饰名解析成无修饰属性，后续 hasattr/调用都按同一个名字走。
    for name in _EXPORT_STACK:
        try:
            function = _resolve_export(library, name)
        except AttributeError:
            runtime.debug("网络", "原生网络库缺少导出，按回退能力处理", name)
            continue
        with suppress(AttributeError, TypeError):
            setattr(library, name, function)
    _configure_native_logging(library)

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
    # 新版本 DLL 才有带送达判定的发送；旧 DLL 保持 Python 回退路径。
    if hasattr(library, "JiyuNetSendTracked"):
        library.JiyuNetSendTracked.restype = ctypes.c_int
        library.JiyuNetSendTracked.argtypes = [
            ctypes.POINTER(_Payload),
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_char_p),
            ctypes.c_int,
            ctypes.c_ushort,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_long),
            ctypes.POINTER(_Delivery),
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.c_void_p,
        ]
    library.JiyuNetScanARP.restype = ctypes.c_int
    library.JiyuNetScanARP.argtypes = [
        ctypes.c_wchar_p,
        ctypes.POINTER(ctypes.c_wchar_p),
        ctypes.c_int,
        ctypes.POINTER(_Host),
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_long),
    ]
    if hasattr(library, "JiyuNetScanARPEx"):
        library.JiyuNetScanARPEx.restype = ctypes.c_int
        library.JiyuNetScanARPEx.argtypes = [
            ctypes.c_wchar_p,
            ctypes.POINTER(ctypes.c_wchar_p),
            ctypes.c_int,
            ctypes.POINTER(_Host),
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_long),
        ]
    if hasattr(library, "JiyuScriptServerStart"):
        library.JiyuScriptServerStart.restype = ctypes.c_void_p
        library.JiyuScriptServerStart.argtypes = [
            ctypes.c_char_p,
            ctypes.c_ushort,
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_int),
        ]
        if hasattr(library, "JiyuScriptServerStartEx"):
            library.JiyuScriptServerStartEx.restype = ctypes.c_void_p
            library.JiyuScriptServerStartEx.argtypes = [
                ctypes.c_char_p,
                ctypes.c_ushort,
                ctypes.c_void_p,
                ctypes.c_int,
                ctypes.c_char_p,
                ctypes.POINTER(ctypes.c_int),
            ]
        library.JiyuScriptServerServed.restype = ctypes.c_int
        library.JiyuScriptServerServed.argtypes = [ctypes.c_void_p]
        if hasattr(library, "JiyuScriptServerServedCount"):
            library.JiyuScriptServerServedCount.restype = ctypes.c_int
            library.JiyuScriptServerServedCount.argtypes = [ctypes.c_void_p]
        if hasattr(library, "JiyuScriptServerSetBody"):
            library.JiyuScriptServerSetBody.restype = ctypes.c_int
            library.JiyuScriptServerSetBody.argtypes = [
                ctypes.c_void_p,
                ctypes.c_void_p,
                ctypes.c_int,
            ]
        library.JiyuScriptServerStop.restype = None
        library.JiyuScriptServerStop.argtypes = [ctypes.c_void_p]
    if hasattr(library, "JiyuFileServerCreate"):
        library.JiyuFileServerCreate.restype = ctypes.c_void_p
        library.JiyuFileServerCreate.argtypes = [
            ctypes.c_char_p,
            ctypes.c_ushort,
            ctypes.c_char_p,
            ctypes.POINTER(ctypes.c_wchar_p),
            ctypes.POINTER(ctypes.c_longlong),
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_int),
        ]
        library.JiyuFileServerSetScript.restype = ctypes.c_int
        library.JiyuFileServerSetScript.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_int,
        ]
        library.JiyuFileServerStart.restype = ctypes.c_int
        library.JiyuFileServerStart.argtypes = [ctypes.c_void_p]
        library.JiyuFileServerGetStatus.restype = ctypes.c_int
        library.JiyuFileServerGetStatus.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(_FileStatus),
        ]
        library.JiyuFileServerStop.restype = None
        library.JiyuFileServerStop.argtypes = [ctypes.c_void_p]
    if hasattr(library, "JiyuShellServerStart"):
        library.JiyuShellServerStart.restype = ctypes.c_void_p
        library.JiyuShellServerStart.argtypes = [
            ctypes.c_char_p,
            ctypes.c_ushort,
            ctypes.POINTER(ctypes.c_int),
        ]
        library.JiyuShellServerConnected.restype = ctypes.c_int
        library.JiyuShellServerConnected.argtypes = [ctypes.c_void_p]
        library.JiyuShellServerAddress.restype = ctypes.c_int
        library.JiyuShellServerAddress.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_int,
        ]
        library.JiyuShellServerPoll.restype = ctypes.c_int
        library.JiyuShellServerPoll.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_int,
        ]
        library.JiyuShellServerSend.restype = ctypes.c_int
        library.JiyuShellServerSend.argtypes = [
            ctypes.c_void_p,
            ctypes.c_char_p,
            ctypes.c_int,
        ]
        library.JiyuShellServerStop.restype = None
        library.JiyuShellServerStop.argtypes = [ctypes.c_void_p]
    auxiliary = (
        (
            "JiyuNetNormalizeListenIpv4",
            ctypes.c_int,
            [ctypes.c_char_p, ctypes.c_void_p, ctypes.c_int],
        ),
        (
            "JiyuNetTargetCount",
            ctypes.c_int,
            [ctypes.c_char_p, ctypes.POINTER(ctypes.c_int)],
        ),
        (
            "JiyuNetTargetEnumerate",
            ctypes.c_int,
            [ctypes.c_char_p, ctypes.c_void_p, ctypes.c_void_p],
        ),
        (
            "JiyuNetExpandRange",
            ctypes.c_int,
            [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_void_p],
        ),
        (
            "JiyuNetDetectLocalIp",
            ctypes.c_int,
            [ctypes.c_char_p, ctypes.c_void_p, ctypes.c_int],
        ),
        (
            "JiyuNetPingHosts",
            ctypes.c_int,
            [
                ctypes.POINTER(ctypes.c_char_p),
                ctypes.c_int,
                ctypes.c_uint32,
                ctypes.POINTER(ctypes.c_byte),
            ],
        ),
    )
    for name, restype, argtypes in auxiliary:
        if not hasattr(library, name):
            continue
        function = getattr(library, name)
        function.restype = restype
        function.argtypes = argtypes


def set_log_level(level_code: int) -> bool:
    """更新已加载网络库的 JSONL 阈值；未加载时由下次初始化读取设置。

    代码映射：0 DEBUG、1 INFO、2 WARNING、3 ERROR。
    """
    library = _library
    if library is None:
        return True
    if not hasattr(library, "JiyuNetSetLogLevel"):
        # Legacy DLLs still run, but cannot update their output level at runtime.
        return False
    try:
        return bool(library.JiyuNetSetLogLevel(int(level_code)))
    except (OSError, TypeError, ValueError) as error:
        runtime.debug("网络", "原生网络库日志等级设置失败", str(error))
        return False


def _load():
    """加载原生库；缺失或加载失败时返回 None，由调用方给中文提示。"""
    global _library, _load_failed, _load_error
    if _library is not None:
        return _library
    if _load_failed:
        return None
    with _lock:
        if _library is not None:
            return _library
        if _load_failed:
            return None
        name = _dll_name()
        path = resource_path("Native", name)
        try:
            library = ctypes.WinDLL(str(path))
            _declare(library)
        except (OSError, AttributeError) as error:
            _load_failed = True
            _load_error = "%s：%s" % (type(error).__name__, error)
            runtime.error(
                "网络",
                "加载原生网络库失败",
                "DLL：%s；路径：%s；原因：%s" % (name, path, _load_error),
            )
            return None
        _library = library
        runtime.debug("网络", "原生网络库已加载", "DLL：%s；路径：%s" % (name, path))
        return _library


def available():
    """原生库是否可用，界面用它决定提示文案。"""
    return _load() is not None


def version():
    """返回原生库版本号；不可用时返回空串。"""
    library = _load()
    return library.JiyuNetVersion() if library else ""


def missing_message():
    """原生库缺失时的统一说明，包含实际加载失败原因。"""
    reason = "；原因：%s" % _load_error if _load_error else ""
    return (
        "缺少原生网络库 %s%s，请用 NeoJiYuTrainerNet/Build.ps1 重新构建，"
        "或从仓库的 Resources/Native 目录补齐" % (_dll_name(), reason)
    )


def _start_cancel_watcher(cancel_event):
    """后台监听取消信号并写入传给原生库的标志。"""
    flag = ctypes.c_long(0)
    stop = threading.Event()
    watcher = None
    if cancel_event is not None:

        def watch():
            while not stop.is_set():
                if cancel_event.wait(0.05):
                    flag.value = 1
                    return

        watcher = threading.Thread(target=watch, daemon=True)
        watcher.start()
    return flag, stop, watcher


def _stop_cancel_watcher(stop, watcher):
    """停止取消监控线程并等待其退出。"""
    stop.set()
    if watcher is not None:
        watcher.join(timeout=1.0)


def send(payloads, hosts, port, cancel_event=None):
    """把一批报文发往多个地址，只发一轮。

    轮次、间隔与取消由调用方控制；取消标志会传给原生库，让它在“地址 × 报文”
    内层循环里尽快停下。

    Args:
        payloads: 报文字节序列。
        hosts: 目标地址序列。
        port: 目标 UDP 端口。
        cancel_event: 可选的取消信号。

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
    flag, stop, watcher = _start_cancel_watcher(cancel_event)
    cancel_ptr = ctypes.byref(flag) if cancel_event is not None else None
    try:
        sent = library.JiyuNetSendBatch(
            entries,
            len(buffers),
            host_array,
            len(encoded),
            port,
            1,
            0,
            cancel_ptr,
        )
    finally:
        _stop_cancel_watcher(stop, watcher)
    if sent < 0:
        runtime.warning(
            "重放攻击",
            "原生 UDP 发送失败",
            "目标数：%d；报文数：%d；端口：%s" % (len(hosts), len(payloads), port),
        )
        raise OSError("原生 UDP 发送失败")
    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError("操作已取消")
    return sent


def send_tracked(
    payloads, hosts, port, loops, interval, report=None, cancel_event=None
):
    """用原生库发送并判定每个目标的送达状态。

    与 Python 版 ``Udp.send_tracked`` 语义一致：为每个目标建立已连接 UDP
    套接字，先收集 ICMP 端口不可达，再对没有反馈的目标做 ICMP 回显与 ARP
    缓存检查。旧版 DLL 没有该导出时返回 ``None``，由调用方走 Python 回退。

    Args:
        payloads: 报文字节序列。
        hosts: 目标地址序列。
        port: 目标 UDP 端口。
        loops: 发送轮数。
        interval: 轮次间隔秒数。
        report: 每轮结束后的进度回调。
        cancel_event: 取消信号。

    Returns:
        tuple[int, list[dict]] | None: 总发送条数与逐目标结果。
    """
    library = _load()
    if library is None or not hasattr(library, "JiyuNetSendTracked"):
        if library is not None:
            runtime.debug(
                "重放攻击", "旧版原生网络库缺少 JiyuNetSendTracked，回落 Python 判定"
            )
        return None
    if not payloads or not hosts:
        return 0, []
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
    out = (_Delivery * len(encoded))()

    callback = None
    if report is not None:

        def on_round(round_number, total, _user):
            report("第 %d/%d 轮已发送" % (round_number, total))

        callback = _ROUND_PROGRESS(on_round)

    flag, stop, watcher = _start_cancel_watcher(cancel_event)
    try:
        sent = library.JiyuNetSendTracked(
            entries,
            len(buffers),
            host_array,
            len(encoded),
            port,
            max(1, int(loops)),
            max(0, int(interval * 1000)),
            ctypes.byref(flag),
            out,
            len(encoded),
            callback,
            None,
        )
    finally:
        _stop_cancel_watcher(stop, watcher)
    if sent < 0:
        runtime.warning(
            "重放攻击",
            "原生送达判定失败，回退 Python 实现",
            "目标数：%d；报文数：%d；端口：%s" % (len(hosts), len(payloads), port),
        )
        return None
    rows = [
        {
            "host": bytes(item.host).split(b"\0", 1)[0].decode("ascii", "replace"),
            "sent": int(item.sent),
            "state": int(item.state),
            "detail": bytes(item.detail).split(b"\0", 1)[0].decode("mbcs", "replace"),
        }
        for item in out[: len(encoded)]
    ]
    return int(sent), rows


class _NativeServerHandle:
    """原生临时服务句柄的公共生命周期。"""

    _stop_export = ""

    def __init__(self, handle, port):
        self._handle = handle
        self._port = int(port)
        self._closed = False
        self._lock = threading.RLock()

    @property
    def port(self):
        """实际监听端口。"""
        return self._port

    def close(self):
        """停止监听并释放句柄，可重复调用。"""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            handle, self._handle = self._handle, None
            library = _load()
            if library is not None and handle is not None:
                getattr(library, self._stop_export)(handle)


class NativeScriptServer(_NativeServerHandle):
    """原生临时脚本 HTTP 服务的句柄。"""

    _stop_export = "JiyuScriptServerStop"

    def served(self):
        """目标是否已经取走过脚本。"""
        with self._lock:
            library = _load()
            handle = self._handle
            if library is None or handle is None:
                return False
            return bool(library.JiyuScriptServerServed(handle))

    def served_count(self):
        """返回已经取走脚本的不同客户端数量。"""
        with self._lock:
            library = _load()
            handle = self._handle
            if library is None or handle is None:
                return 0
            if hasattr(library, "JiyuScriptServerServedCount"):
                return int(library.JiyuScriptServerServedCount(handle))
            return 1 if library.JiyuScriptServerServed(handle) else 0

    def set_body(self, body):
        """更新脚本正文；目标后续下载到新内容。"""
        with self._lock:
            library = _load()
            handle = self._handle
            if library is None or handle is None:
                return False
            if not hasattr(library, "JiyuScriptServerSetBody"):
                return False
            payload = body.encode("utf-8") if isinstance(body, str) else bytes(body)
            buffer = ctypes.create_string_buffer(payload, len(payload))
            return bool(
                library.JiyuScriptServerSetBody(
                    handle, ctypes.cast(buffer, ctypes.c_void_p), len(payload)
                )
            )


def script_server_start(bind_host, body, path=""):
    """启动原生脚本 HTTP 服务。

    Args:
        bind_host: 监听地址，空串表示全部网卡。
        body: 脚本正文，bytes。
        path: 只允许下载的 URL 路径；空串表示任意路径。

    Returns:
        NativeScriptServer | None: 旧版 DLL 没有该导出时返回 None。
    """
    library = _load()
    if library is None:
        return None
    payload = body.encode("utf-8") if isinstance(body, str) else bytes(body)
    buffer = ctypes.create_string_buffer(payload, len(payload))
    port = ctypes.c_int(0)
    encoded_path = str(path or "").encode("ascii")
    if hasattr(library, "JiyuScriptServerStartEx"):
        handle = library.JiyuScriptServerStartEx(
            _bind_host_bytes(bind_host),
            0,
            ctypes.cast(buffer, ctypes.c_void_p),
            len(payload),
            encoded_path,
            ctypes.byref(port),
        )
    elif not encoded_path:
        handle = library.JiyuScriptServerStart(
            _bind_host_bytes(bind_host),
            0,
            ctypes.cast(buffer, ctypes.c_void_p),
            len(payload),
            ctypes.byref(port),
        )
    else:
        # 旧 DLL 不支持路径校验，退回 Python 实现而不是放宽到任意路径。
        return None
    if not handle:
        return None
    return NativeScriptServer(handle, port.value)


class NativeFileServer(_NativeServerHandle):
    """原生临时文件 HTTP 服务的句柄。"""

    _stop_export = "JiyuFileServerStop"

    def set_script(self, body):
        """设置 /b/<token> 返回的引导脚本。"""
        with self._lock:
            library = _load()
            handle = self._handle
            if library is None or handle is None:
                return False
            payload = body.encode("utf-8") if isinstance(body, str) else bytes(body)
            buffer = ctypes.create_string_buffer(payload, len(payload))
            return bool(
                library.JiyuFileServerSetScript(
                    handle, ctypes.cast(buffer, ctypes.c_void_p), len(payload)
                )
            )

    def start(self):
        """启动服务线程。"""
        with self._lock:
            library = _load()
            handle = self._handle
            if library is None or handle is None:
                return False
            return bool(library.JiyuFileServerStart(handle))

    def status(self):
        """返回状态字典；服务已关闭时返回 None。"""
        with self._lock:
            library = _load()
            handle = self._handle
            if library is None or handle is None:
                return None
            status = _FileStatus()
            if not library.JiyuFileServerGetStatus(handle, ctypes.byref(status)):
                return None
            return {
                "requested_stage": int(status.requestedStage),
                "served_count": int(status.servedCount),
                "bytes": int(status.bytesSent),
                "error": int(status.errorCode),
            }


def file_server_create(bind_host, port, token, paths, sizes):
    """创建原生文件服务。

    Args:
        bind_host: 监听地址。
        port: 端口，0 表示系统分配。
        token: URL 路径里的随机令牌。
        paths: 文件绝对路径序列。
        sizes: 与 ``paths`` 等长的字节数序列。

    Returns:
        NativeFileServer | None: 旧版 DLL 没有该导出或创建失败时返回 None。
    """
    library = _load()
    if library is None or not hasattr(library, "JiyuFileServerCreate"):
        return None
    if not paths or len(paths) != len(sizes):
        return None
    path_array = (ctypes.c_wchar_p * len(paths))(*[str(path) for path in paths])
    size_array = (ctypes.c_longlong * len(sizes))(*[int(size) for size in sizes])
    actual_port = ctypes.c_int(0)
    handle = library.JiyuFileServerCreate(
        _bind_host_bytes(bind_host),
        int(port),
        str(token).encode("ascii"),
        path_array,
        size_array,
        len(paths),
        ctypes.byref(actual_port),
    )
    if not handle:
        return None
    return NativeFileServer(handle, actual_port.value)


class NativeShellServer(_NativeServerHandle):
    """原生反弹终端 TCP 会话句柄。"""

    _stop_export = "JiyuShellServerStop"

    def connected(self):
        """目标是否已连上。"""
        with self._lock:
            library = _load()
            handle = self._handle
            if library is None or handle is None:
                return False
            return bool(library.JiyuShellServerConnected(handle))

    def address(self):
        """已连接目标的地址。"""
        with self._lock:
            library = _load()
            handle = self._handle
            if library is None or handle is None:
                return ""
            buffer = ctypes.create_string_buffer(64)
            copied = library.JiyuShellServerAddress(handle, buffer, len(buffer))
            return buffer.raw[:copied].decode("ascii", "replace")

    def poll(self, limit=65536):
        """取出并清空积压输出，返回原始字节。

        编码由调用方决定：目标输出可能是 UTF-8，也可能是控制台默认的
        GBK，解码时需要跨数据块保留被切断的多字节字符。
        """
        with self._lock:
            library = _load()
            handle = self._handle
            if library is None or handle is None:
                return b""
            buffer = ctypes.create_string_buffer(limit)
            copied = library.JiyuShellServerPoll(handle, buffer, limit)
            return buffer.raw[:copied]

    def send(self, text):
        """向目标写一段 UTF-8 文本。"""
        with self._lock:
            library = _load()
            handle = self._handle
            if library is None or handle is None:
                return False
            payload = text.encode("utf-8")
            return bool(library.JiyuShellServerSend(handle, payload, len(payload)))


def shell_server_start(bind_host, port=0):
    """启动原生反弹终端 TCP 服务。"""
    library = _load()
    if library is None or not hasattr(library, "JiyuShellServerStart"):
        return None
    actual_port = ctypes.c_int(0)
    handle = library.JiyuShellServerStart(
        _bind_host_bytes(bind_host), int(port), ctypes.byref(actual_port)
    )
    if not handle:
        return None
    return NativeShellServer(handle, actual_port.value)


def scan(hosts, local_ip=None, progress=None, cancel=None, on_host=None):
    """并发发 ARP 请求，返回有响应的主机。

    Args:
        hosts: 待扫描的地址序列。
        local_ip: 本机在该网段的地址，决定从哪块网卡发 ARP；省略时自动探测。
        progress: 可选回调，参数为 ``(已完成数量, 总数)``，由原生库在扫描
            过程中调用，调用线程不是界面线程。
        cancel: 可选的 ``threading.Event``，置位后原生库尽快停止扫描。
        on_host: 可选回调，每发现一台在线主机立即以 ``{"ip", "mac"}`` 调用；
            新版本原生库在扫描过程中实时回调，旧版库在扫描结束后补发。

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

    host_callback = None
    if on_host is not None:

        def on_found(ip_addr, mac_addr, _user):
            if not ip_addr:
                return
            ip = ctypes.wstring_at(ip_addr)
            if not ip:
                return
            mac = ctypes.wstring_at(mac_addr) if mac_addr else ""
            on_host({"ip": ip, "mac": mac})

        host_callback = _HOST_FOUND(on_found)

    flag, stop, watcher = _start_cancel_watcher(cancel)
    use_stream = hasattr(library, "JiyuNetScanARPEx")
    try:
        if use_stream:
            found = library.JiyuNetScanARPEx(
                str(local_ip),
                encoded,
                len(hosts),
                out,
                capacity,
                callback,
                host_callback,
                None,
                ctypes.byref(flag),
            )
        else:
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
        _stop_cancel_watcher(stop, watcher)
    result = [
        {"ip": out[index].ip, "mac": out[index].mac} for index in range(max(0, found))
    ]
    result.sort(key=lambda item: tuple(int(part) for part in item["ip"].split(".")))
    if on_host is not None and not use_stream:
        for item in result:
            on_host(item)
    return result


def _require_aux(name):
    """加载新增辅助导出；缺失时抛出带说明的 OSError。"""
    library = _load()
    if library is None:
        raise OSError(missing_message())
    if not hasattr(library, name):
        raise OSError(
            "原生网络库缺少 %s 导出，请用 NeoJiYuTrainerNet/Build.ps1 重新构建" % name
        )
    return library


def normalize_listen_ip(value):
    """校验并规范化 IPv4 输入；无效时返回 None。"""
    library = _require_aux("JiyuNetNormalizeListenIpv4")
    buffer = ctypes.create_string_buffer(64)
    ok = library.JiyuNetNormalizeListenIpv4(
        str(value).strip().encode("utf-8"),
        ctypes.cast(buffer, ctypes.c_void_p),
        len(buffer),
    )
    if not ok:
        return None
    return buffer.value.decode("ascii")


def target_count(ip):
    """统计目标地址数量，返回 `(状态码, 数量)`。"""
    library = _require_aux("JiyuNetTargetCount")
    count = ctypes.c_int(0)
    code = library.JiyuNetTargetCount(
        str(ip).strip().encode("utf-8"), ctypes.byref(count)
    )
    return int(code), int(count.value)


def enumerate_targets(ip):
    """展开目标地址，返回 `(状态码, 地址列表)`。"""
    library = _require_aux("JiyuNetTargetEnumerate")
    addresses = []

    def on_target(text_ptr, _context):
        if text_ptr:
            addresses.append(ctypes.string_at(text_ptr).decode("ascii"))

    callback = _NET_STRING_CB(on_target)
    code = library.JiyuNetTargetEnumerate(
        str(ip).strip().encode("utf-8"),
        ctypes.cast(callback, ctypes.c_void_p),
        None,
    )
    return int(code), addresses


def expand_range(start, end):
    """展开扫描范围，返回 `(状态码, 地址列表)`。"""
    library = _require_aux("JiyuNetExpandRange")
    addresses = []

    def on_target(text_ptr, _context):
        if text_ptr:
            addresses.append(ctypes.string_at(text_ptr).decode("ascii"))

    callback = _NET_STRING_CB(on_target)
    code = library.JiyuNetExpandRange(
        str(start).strip().encode("utf-8"),
        str(end).strip().encode("utf-8"),
        ctypes.cast(callback, ctypes.c_void_p),
        None,
    )
    return int(code), addresses


def detect_local_ip(target=None):
    """探测目标电脑可回连的本机 IPv4。"""
    library = _require_aux("JiyuNetDetectLocalIp")
    buffer = ctypes.create_string_buffer(64)
    encoded = None if target is None else str(target).strip().encode("utf-8")
    ok = library.JiyuNetDetectLocalIp(
        encoded,
        ctypes.cast(buffer, ctypes.c_void_p),
        len(buffer),
    )
    if not ok:
        return "127.0.0.1"
    return buffer.value.decode("ascii")


def ping_hosts(hosts, timeout_ms=400):
    """批量探测主机 ICMP 可达性，返回地址到是否响应的映射。"""
    host_list = list(hosts)
    if not host_list:
        return {}
    library = _load()
    if library is None or not hasattr(library, "JiyuNetPingHosts"):
        runtime.debug("网络", "原生网络库缺少 ICMP 导出，跳过主机可达性探测")
        return {}
    unique = list(dict.fromkeys(str(host) for host in host_list))
    encoded = [host.encode("utf-8") for host in unique]
    host_array = (ctypes.c_char_p * len(encoded))(*encoded)
    results = (ctypes.c_byte * len(unique))()
    rc = library.JiyuNetPingHosts(host_array, len(unique), int(timeout_ms), results)
    if rc < 0:
        runtime.debug("网络", "ICMP 探测接口不可用，跳过主机可达性探测")
        return {}
    alive = {}
    for host, value in zip(unique, results, strict=True):
        code = int(value)
        if code >= 0:
            alive[host] = bool(code)
    return alive
