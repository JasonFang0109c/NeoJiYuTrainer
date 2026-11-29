"""JiYuTrainer 原生内核驱动层（``NeoJiYuTrainerHostX64.dll``）的 Python 接口。

对应上游 ``NeoJiYuTrainerHost/DriverLoader.cpp`` 与 ``KernelUtils.cpp``：
这两份源码原样搬到了仓库的 ``NeoJiYuTrainerHost/`` 目录，编成 DLL 后由这里调用，
所以载入驱动、自保护、内核强杀、内核关机与重启的行为与上游一致。

DLL 缺失时 :func:`available` 返回 False，调用方退回纯 Python 的
:mod:`NeoJiYuTrainer.System.Windows.DriverLoader`。
"""

from __future__ import annotations

import ctypes
import sys
from pathlib import Path
from threading import Lock

from NeoJiYuTrainer.Shared.Resources import resource_path

DLL_NAMES = {8: "NeoJiYuTrainerHostX64.dll", 4: "NeoJiYuTrainerHostX86.dll"}
_LIBRARY = None
_LOAD_FAILED = False
_LOCK = Lock()


def _dll_name() -> str:
    return DLL_NAMES.get(ctypes.sizeof(ctypes.c_void_p), DLL_NAMES[8])


def _declare(library: ctypes.WinDLL) -> None:
    library.JiyuTrainerVersion.restype = ctypes.c_wchar_p
    library.JiyuTrainerVersion.argtypes = []
    library.JiyuTrainerInit.restype = ctypes.c_int
    library.JiyuTrainerInit.argtypes = [ctypes.c_wchar_p]
    for name in (
        "JiyuDriverLoad",
        "JiyuDriverUnload",
        "JiyuDriverReady",
        "JiyuDriverSelfProtect",
        "JiyuDriverUnloadSelfProtect",
        "JiyuKernelShutdown",
        "JiyuKernelReboot",
    ):
        function = getattr(library, name)
        function.restype = ctypes.c_int
        function.argtypes = []
    library.JiyuKernelKill.restype = ctypes.c_int
    library.JiyuKernelKill.argtypes = [ctypes.c_ulong, ctypes.POINTER(ctypes.c_long)]
    library.JiyuDriverClose.restype = None
    library.JiyuDriverClose.argtypes = []


def _load() -> ctypes.WinDLL | None:
    global _LIBRARY, _LOAD_FAILED
    if _LIBRARY is not None:
        return _LIBRARY
    if _LOAD_FAILED or sys.platform != "win32":
        return None
    with _LOCK:
        if _LIBRARY is not None:
            return _LIBRARY
        path = resource_path("Native", _dll_name())
        try:
            library = ctypes.WinDLL(str(path))
            _declare(library)
        except OSError:
            _LOAD_FAILED = True
            return None
        _LIBRARY = library
        return _LIBRARY


def available() -> bool:
    """原生内核驱动层是否可用。"""
    return _load() is not None


def missing_message() -> str:
    """DLL 缺失时给用户看的一句话。"""
    return (
        "缺少原生内核驱动层 %s，请用 NeoJiYuTrainerHost/Build.ps1 重新构建，"
        "或从仓库的 Resources/Native 目录补齐" % _dll_name()
    )


def _require() -> ctypes.WinDLL:
    library = _load()
    if library is None:
        raise OSError(missing_message())
    return library


def version() -> str:
    """DLL 版本字符串。"""
    return str(_require().JiyuTrainerVersion())


def init(data_dir: str | Path | None = None) -> None:
    """指定驱动、ini 与日志所在目录；不传则用 DLL 所在目录。"""
    library = _require()
    text = None if data_dir is None else str(Path(data_dir))
    library.JiyuTrainerInit(text)


def load() -> bool:
    """创建并启动驱动服务，打开设备句柄。"""
    return bool(_require().JiyuDriverLoad())


def unload() -> bool:
    """停止并删除驱动服务。"""
    return bool(_require().JiyuDriverUnload())


def ready() -> bool:
    """设备句柄是否已经打开。"""
    return bool(_require().JiyuDriverReady())


def self_protect() -> bool:
    """安装自保护。"""
    return bool(_require().JiyuDriverSelfProtect())


def unload_self_protect() -> bool:
    """撤销自保护。"""
    return bool(_require().JiyuDriverUnloadSelfProtect())


def kill(pid: int, exit_code: int = 1) -> bool:
    """从内核结束进程，返回是否成功。"""
    status = ctypes.c_long(0)
    result = _require().JiyuKernelKill(ctypes.c_ulong(int(pid)), ctypes.byref(status))
    return bool(result)


def kill_status(pid: int) -> int:
    """从内核结束进程并返回 NTSTATUS。"""
    status = ctypes.c_long(0)
    _require().JiyuKernelKill(ctypes.c_ulong(int(pid)), ctypes.byref(status))
    return int(status.value)


def shutdown() -> bool:
    """内核关机。"""
    return bool(_require().JiyuKernelShutdown())


def reboot() -> bool:
    """内核重启。"""
    return bool(_require().JiyuKernelReboot())


def close() -> None:
    """关闭设备句柄。"""
    library = _load()
    if library is not None:
        library.JiyuDriverClose()
