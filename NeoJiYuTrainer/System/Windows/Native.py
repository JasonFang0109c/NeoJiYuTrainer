# SPDX-License-Identifier: MIT
"""原生宿主新增系统接口的 ctypes 绑定。

Python 侧的权限、进程、端口、驱动与课堂防护模块只通过这里调用 Rust 宿主；
Win32 句柄、共享内存视图和远程进程内存的生命周期统一由宿主管理。
"""

from __future__ import annotations

import ctypes
import sys
import threading
from pathlib import Path

from NeoJiYuTrainer.Shared.Logs import Runtime as runtime
from NeoJiYuTrainer.Shared.NativeLoader import LibraryProxy
from NeoJiYuTrainer.Shared.Resources import resource_path

_LIBRARY = None
_LOAD_FAILED = ""
_LOCK = threading.Lock()
_WINFUNCTYPE = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)

_CANCEL_CB = _WINFUNCTYPE(ctypes.c_int)
_PROCESS_ENUM_CB = _WINFUNCTYPE(
    None, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p
)
_PORT_ENUM_CB = _WINFUNCTYPE(
    None,
    ctypes.c_uint16,
    ctypes.c_uint32,
    ctypes.c_uint32,
    ctypes.c_uint32,
    ctypes.c_void_p,
)
_MODULE_ENUM_CB = _WINFUNCTYPE(None, ctypes.c_void_p, ctypes.c_uint64, ctypes.c_void_p)
_THREAD_ENUM_CB = _WINFUNCTYPE(None, ctypes.c_uint32, ctypes.c_void_p)
_REMOTE_POLL_CB = _WINFUNCTYPE(
    None,
    ctypes.c_uint32,
    ctypes.c_uint32,
    ctypes.c_void_p,
    ctypes.c_uint32,
    ctypes.c_void_p,
)


class _TerminateOut(ctypes.Structure):
    """终止操作的结构化结果，对应宿主的 `TerminateOutcome`。"""

    _fields_ = [
        ("status", ctypes.c_int),
        ("error_code", ctypes.c_int),
        ("success", ctypes.c_int),
        ("forced", ctypes.c_int),
        ("gone", ctypes.c_int),
        ("elevatable", ctypes.c_int),
    ]


def _dll_name() -> str:
    """按解释器位数挑选宿主 DLL。"""
    return (
        "NeoJiYuTrainerHostX64.dll"
        if ctypes.sizeof(ctypes.c_void_p) == 8
        else "NeoJiYuTrainerHostX86.dll"
    )


def _callback_pointer(callback):
    """把 ctypes 回调对象或 None 转为可传给 C ABI 的指针。"""
    if callback is None:
        return ctypes.c_void_p(0)
    return ctypes.cast(callback, ctypes.c_void_p)


def _declare(library) -> None:
    """声明全部新增导出的参数与返回值类型。"""
    library.JiyuSystemIsAdmin.argtypes = []
    library.JiyuSystemIsAdmin.restype = ctypes.c_int
    library.JiyuSystemEnablePrivilege.argtypes = [ctypes.c_wchar_p]
    library.JiyuSystemEnablePrivilege.restype = ctypes.c_int

    library.JiyuProcessPath.argtypes = [
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_wchar),
        ctypes.c_int,
    ]
    library.JiyuProcessPath.restype = ctypes.c_int
    library.JiyuProcessCurrentImagePath.argtypes = [
        ctypes.POINTER(ctypes.c_wchar),
        ctypes.c_int,
    ]
    library.JiyuProcessCurrentImagePath.restype = ctypes.c_int
    library.JiyuProcessCreationTime.argtypes = [
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_uint64),
    ]
    library.JiyuProcessCreationTime.restype = ctypes.c_int
    library.JiyuProcessIsAlive.argtypes = [
        ctypes.c_uint32,
        ctypes.c_int,
        ctypes.c_uint64,
    ]
    library.JiyuProcessIsAlive.restype = ctypes.c_int
    library.JiyuProcessCloseMainWindows.argtypes = [ctypes.c_uint32]
    library.JiyuProcessCloseMainWindows.restype = ctypes.c_int
    library.JiyuProcessTerminate.argtypes = [
        ctypes.c_uint32,
        ctypes.c_int,
        ctypes.c_uint64,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_int,
        ctypes.POINTER(_TerminateOut),
    ]
    library.JiyuProcessTerminate.restype = ctypes.c_int
    library.JiyuProcessEnumerate.argtypes = [
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    library.JiyuProcessEnumerate.restype = ctypes.c_uint32
    library.JiyuPortsEnumerate.argtypes = [
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    library.JiyuPortsEnumerate.restype = ctypes.c_uint32

    library.JiyuDriverServiceRun.argtypes = [
        ctypes.c_wchar_p,
        ctypes.c_wchar_p,
        ctypes.c_wchar_p,
        ctypes.POINTER(ctypes.c_wchar),
        ctypes.c_int,
    ]
    library.JiyuDriverServiceRun.restype = ctypes.c_uint32
    library.JiyuDriverReadImagePath.argtypes = [
        ctypes.c_wchar_p,
        ctypes.POINTER(ctypes.c_wchar),
        ctypes.c_int,
    ]
    library.JiyuDriverReadImagePath.restype = ctypes.c_uint32
    library.JiyuRegistryDeleteTree.argtypes = [ctypes.c_wchar_p]
    library.JiyuRegistryDeleteTree.restype = ctypes.c_uint32
    library.JiyuDriverDeviceOpen.argtypes = [ctypes.POINTER(ctypes.c_uint32)]
    library.JiyuDriverDeviceOpen.restype = ctypes.c_void_p
    library.JiyuDriverDeviceClose.argtypes = [ctypes.c_void_p]
    library.JiyuDriverDeviceClose.restype = None
    library.JiyuDriverDeviceIoctl.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_uint32),
    ]
    library.JiyuDriverDeviceIoctl.restype = ctypes.c_uint32

    library.JiyuGuardReadAuthToken.argtypes = [
        ctypes.c_uint32,
        ctypes.c_void_p,
        ctypes.c_int,
    ]
    library.JiyuGuardReadAuthToken.restype = ctypes.c_int
    library.JiyuGuardFindWindow.argtypes = [ctypes.c_uint32]
    library.JiyuGuardFindWindow.restype = ctypes.c_ssize_t
    library.JiyuGuardSenderWindow.argtypes = []
    library.JiyuGuardSenderWindow.restype = ctypes.c_ssize_t
    library.JiyuGuardSendMessage.argtypes = [ctypes.c_ssize_t, ctypes.c_wchar_p]
    library.JiyuGuardSendMessage.restype = ctypes.c_int

    library.JiyuGuardPolicyOpen.argtypes = [
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_uint32),
    ]
    library.JiyuGuardPolicyOpen.restype = ctypes.c_void_p
    library.JiyuGuardPolicyUpdate.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_uint32,
    ]
    library.JiyuGuardPolicyUpdate.restype = ctypes.c_int
    library.JiyuGuardPolicyClose.argtypes = [ctypes.c_void_p]
    library.JiyuGuardPolicyClose.restype = None

    library.JiyuGuardRemoteOpen.argtypes = [
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_uint32),
    ]
    library.JiyuGuardRemoteOpen.restype = ctypes.c_void_p
    library.JiyuGuardRemotePoll.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    library.JiyuGuardRemotePoll.restype = None
    library.JiyuGuardRemoteResolve.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_uint32,
    ]
    library.JiyuGuardRemoteResolve.restype = ctypes.c_int
    library.JiyuGuardRemoteDenyAll.argtypes = [ctypes.c_void_p]
    library.JiyuGuardRemoteDenyAll.restype = None
    library.JiyuGuardRemoteClose.argtypes = [ctypes.c_void_p]
    library.JiyuGuardRemoteClose.restype = None

    library.JiyuGuardHeartbeatOpen.argtypes = [
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_uint32),
    ]
    library.JiyuGuardHeartbeatOpen.restype = ctypes.c_void_p
    library.JiyuGuardHeartbeatRead.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_int),
        ctypes.POINTER(ctypes.c_uint32),
    ]
    library.JiyuGuardHeartbeatRead.restype = ctypes.c_int
    library.JiyuGuardHeartbeatClose.argtypes = [ctypes.c_void_p]
    library.JiyuGuardHeartbeatClose.restype = None

    library.JiyuGuardStatusOpen.argtypes = [
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_uint32),
    ]
    library.JiyuGuardStatusOpen.restype = ctypes.c_void_p
    library.JiyuGuardStatusRead.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.c_int,
    ]
    library.JiyuGuardStatusRead.restype = ctypes.c_int
    library.JiyuGuardStatusClose.argtypes = [ctypes.c_void_p]
    library.JiyuGuardStatusClose.restype = None

    library.JiyuGuardModuleBase.argtypes = [ctypes.c_uint32]
    library.JiyuGuardModuleBase.restype = ctypes.c_uint64
    library.JiyuGuardEnumerateModules.argtypes = [
        ctypes.c_uint32,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    library.JiyuGuardEnumerateModules.restype = ctypes.c_uint32
    library.JiyuGuardEnumerateThreads.argtypes = [
        ctypes.c_uint32,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    library.JiyuGuardEnumerateThreads.restype = ctypes.c_uint32
    library.JiyuGuardIsWow64.argtypes = [
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_int),
        ctypes.POINTER(ctypes.c_uint32),
    ]
    library.JiyuGuardIsWow64.restype = ctypes.c_int
    library.JiyuGuardExportRva.argtypes = [
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.c_wchar_p,
        ctypes.c_int,
        ctypes.POINTER(ctypes.c_uint32),
    ]
    library.JiyuGuardExportRva.restype = ctypes.c_int

    library.JiyuGuardRemoteProcessOpen.argtypes = [
        ctypes.c_uint32,
        ctypes.c_int,
        ctypes.POINTER(ctypes.c_uint32),
    ]
    library.JiyuGuardRemoteProcessOpen.restype = ctypes.c_void_p
    library.JiyuGuardRemoteProcessClose.argtypes = [ctypes.c_void_p]
    library.JiyuGuardRemoteProcessClose.restype = None
    library.JiyuGuardRemoteProcessReadMemory.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint64,
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_size_t),
        ctypes.POINTER(ctypes.c_uint32),
    ]
    library.JiyuGuardRemoteProcessReadMemory.restype = ctypes.c_int
    library.JiyuGuardRemoteProcessExportRva.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint64,
        ctypes.c_wchar_p,
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.POINTER(ctypes.c_uint32),
    ]
    library.JiyuGuardRemoteProcessExportRva.restype = ctypes.c_int
    library.JiyuGuardRemoteProcessLoadLibrary.argtypes = [
        ctypes.c_void_p,
        ctypes.c_wchar_p,
        ctypes.c_uint32,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_uint64),
        ctypes.POINTER(ctypes.c_uint32),
    ]
    library.JiyuGuardRemoteProcessLoadLibrary.restype = ctypes.c_int
    library.JiyuGuardRemoteProcessCallExport.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint64,
        ctypes.c_wchar_p,
        ctypes.c_wchar_p,
        ctypes.c_uint32,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.POINTER(ctypes.c_uint32),
    ]
    library.JiyuGuardRemoteProcessCallExport.restype = ctypes.c_int
    library.JiyuGuardRemoteProcessFreeLibrary.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint64,
        ctypes.c_uint32,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.POINTER(ctypes.c_uint32),
    ]
    library.JiyuGuardRemoteProcessFreeLibrary.restype = ctypes.c_int


def _load(required=True):
    """懒加载宿主 DLL；失败时抛出带路径的 OSError。"""
    global _LIBRARY, _LOAD_FAILED
    with _LOCK:
        if _LIBRARY is not None:
            return _LIBRARY
        if _LOAD_FAILED:
            if required:
                raise OSError(_LOAD_FAILED)
            return None
        if sys.platform != "win32":
            _LOAD_FAILED = "此功能仅支持 Windows"
            if required:
                raise OSError(_LOAD_FAILED)
            return None
        path = resource_path("Native", _dll_name())
        try:
            library = LibraryProxy(ctypes.WinDLL(str(path)))
            _declare(library)
        except (OSError, AttributeError) as error:
            _LOAD_FAILED = "缺少原生宿主 %s：%s" % (_dll_name(), error)
            runtime.error(
                "系统",
                "加载原生宿主失败",
                "DLL：%s；路径：%s；原因：%s" % (_dll_name(), path, error),
            )
            if required:
                raise OSError(_LOAD_FAILED) from error
            return None
        _LIBRARY = library
        return _LIBRARY


def is_admin() -> bool:
    """当前进程是否具备管理员权限。"""
    _load().JiyuSystemIsAdmin.restype = ctypes.c_int
    return bool(_load().JiyuSystemIsAdmin())


def enable_privilege(name: str) -> bool:
    """尝试开启一个命名特权。"""
    library = _load()
    library.JiyuSystemEnablePrivilege.argtypes = [ctypes.c_wchar_p]
    library.JiyuSystemEnablePrivilege.restype = ctypes.c_int
    return bool(library.JiyuSystemEnablePrivilege(str(name)))


def _path_text(function, *args) -> str:
    buffer = ctypes.create_unicode_buffer(32768)
    ok = function(*args, buffer, len(buffer))
    return buffer.value if ok else ""


def process_path(pid: int) -> str:
    """读取进程完整映像路径。"""
    library = _load()
    return _path_text(library.JiyuProcessPath, int(pid))


def current_image_path() -> str:
    """读取当前进程映像路径。"""
    library = _load()
    buffer = ctypes.create_unicode_buffer(32768)
    ok = library.JiyuProcessCurrentImagePath(buffer, len(buffer))
    return buffer.value if ok else ""


def process_creation_time(pid: int):
    """读取进程创建时间（FILETIME 整数），失败返回 None。"""
    library = _load()
    out = ctypes.c_uint64(0)
    if not library.JiyuProcessCreationTime(int(pid), ctypes.byref(out)):
        return None
    return int(out.value)


def is_process_alive(pid: int, creation=None) -> bool:
    """判断进程是否仍存活，可按创建时间排除 PID 复用。"""
    library = _load()
    return bool(
        library.JiyuProcessIsAlive(
            int(pid),
            1 if creation is not None else 0,
            int(creation or 0),
        )
    )


def close_main_windows(pid: int) -> int:
    """向进程顶层窗口发送 WM_CLOSE，返回窗口数量。"""
    library = _load()
    return int(library.JiyuProcessCloseMainWindows(int(pid)))


def terminate_process(
    pid: int, creation, timeout_ms: int, exit_code: int, use_nt: bool
) -> dict:
    """执行原生结束流程并返回结构化结果。"""
    library = _load()
    out = _TerminateOut()
    library.JiyuProcessTerminate(
        int(pid),
        1 if creation is not None else 0,
        int(creation or 0),
        max(0, int(timeout_ms)),
        int(exit_code),
        1 if use_nt else 0,
        ctypes.byref(out),
    )
    return {
        "status": int(out.status),
        "error_code": int(out.error_code),
        "success": bool(out.success),
        "forced": bool(out.forced),
        "gone": bool(out.gone),
        "elevatable": bool(out.elevatable),
    }


def enumerate_processes(include_path=False) -> list[tuple[int, str, str]]:
    """枚举本机进程，返回 `(pid, 映像名, 完整路径)`。"""
    library = _load()
    rows = []

    def on_process(pid, name_ptr, path_ptr, _context):
        name = ctypes.wstring_at(name_ptr) if name_ptr else ""
        path = ctypes.wstring_at(path_ptr) if path_ptr else ""
        rows.append((int(pid), name, path))

    callback = _PROCESS_ENUM_CB(on_process)
    error = int(
        library.JiyuProcessEnumerate(
            1 if include_path else 0, _callback_pointer(callback), None
        )
    )
    if error:
        raise OSError(error, "枚举进程失败")
    return rows


def read_port_table(kind: int) -> list[tuple[int, int, int, int]]:
    """读取端口表，返回 `(端口, PID, 本地地址, 状态)` 行。"""
    library = _load()
    rows = []

    def on_row(port, pid, address, state, _context):
        rows.append((int(port), int(pid), int(address), int(state)))

    callback = _PORT_ENUM_CB(on_row)
    error = int(
        library.JiyuPortsEnumerate(int(kind), _callback_pointer(callback), None)
    )
    if error:
        raise OSError(error, "读取端口表失败")
    return rows


def driver_service_command(*args) -> tuple[int, str]:
    """执行 sc 风格的驱动服务动作并返回 `(退出码, 输出)`。"""
    library = _load()
    if len(args) < 2:
        raise ValueError("缺少服务动作或服务名")
    action = str(args[0])
    service = str(args[1])
    image_path = ""
    if action.lower() == "create":
        for index, value in enumerate(args):
            if str(value) == "binPath=" and index + 1 < len(args):
                image_path = str(args[index + 1])
                break
    message = ctypes.create_unicode_buffer(4096)
    code = int(
        library.JiyuDriverServiceRun(action, service, image_path, message, len(message))
    )
    return code, message.value


def driver_image_path(service_name: str):
    """读取服务 ImagePath，失败返回 None。"""
    library = _load()
    buffer = ctypes.create_unicode_buffer(32768)
    error = int(library.JiyuDriverReadImagePath(str(service_name), buffer, len(buffer)))
    if error:
        return None
    return buffer.value


def delete_registry_tree(subkey: str) -> int:
    """递归删除 HKLM 下的注册表键，返回 Win32 错误码。"""
    library = _load()
    return int(library.JiyuRegistryDeleteTree(str(subkey)))


def driver_open() -> int:
    """打开驱动设备并返回不透明句柄；失败抛 OSError。"""
    library = _load()
    error = ctypes.c_uint32(0)
    handle = library.JiyuDriverDeviceOpen(ctypes.byref(error))
    if not handle:
        raise OSError(int(error.value), "打开驱动设备失败")
    return int(handle)


def driver_close(handle: int) -> None:
    """关闭驱动设备句柄。"""
    if handle:
        _load().JiyuDriverDeviceClose(ctypes.c_void_p(int(handle)))


def driver_ioctl(handle: int, code: int, payload: bytes, out_size: int = 0) -> bytes:
    """执行驱动 DeviceIoControl，返回输出字节。"""
    library = _load()
    in_buffer = ctypes.create_string_buffer(payload, max(len(payload), 1))
    out_buffer = ctypes.create_string_buffer(max(int(out_size), 1))
    returned = ctypes.c_uint32(0)
    error = int(
        library.JiyuDriverDeviceIoctl(
            ctypes.c_void_p(int(handle)),
            int(code),
            ctypes.cast(in_buffer, ctypes.c_void_p),
            len(payload),
            ctypes.cast(out_buffer, ctypes.c_void_p),
            int(out_size),
            ctypes.byref(returned),
        )
    )
    if error:
        raise OSError(error, "驱动 IOCTL 失败")
    return out_buffer.raw[: returned.value]


def guard_read_auth_token(pid: int):
    """读取目标进程认证令牌，不可用时返回 None。"""
    library = _load()
    buffer = (ctypes.c_ubyte * 32)()
    ok = library.JiyuGuardReadAuthToken(
        int(pid), ctypes.cast(buffer, ctypes.c_void_p), 32
    )
    return bytes(buffer) if ok else None


def guard_find_window(timeout: float = 0.0) -> int:
    """查找注入端状态窗口，返回 HWND 数值或 0。"""
    library = _load()
    timeout_ms = max(0, int(float(timeout) * 1000))
    return int(library.JiyuGuardFindWindow(timeout_ms) or 0)


def guard_sender_window() -> int:
    """确保发送方隐藏窗口存在并返回其 HWND 数值。"""
    library = _load()
    return int(library.JiyuGuardSenderWindow() or 0)


def guard_send_message(hwnd: int, text: str) -> bool:
    """向状态窗口发送带令牌的 `WM_COPYDATA` 文本。"""
    library = _load()
    return bool(library.JiyuGuardSendMessage(int(hwnd), str(text)))


def _open_mapping(function, pid: int, message: str) -> int:
    error = ctypes.c_uint32(0)
    handle = function(int(pid), ctypes.byref(error))
    if not handle:
        raise OSError(int(error.value), message)
    return int(handle)


def guard_policy_open(pid: int) -> int:
    """创建策略共享内存通道。"""
    return _open_mapping(_load().JiyuGuardPolicyOpen, pid, "创建策略共享内存失败")


def guard_policy_update(handle: int, flags: int, extend: int = 0) -> bool:
    """写入策略位与扩展位；返回宿主是否确认写入。"""
    return bool(
        _load().JiyuGuardPolicyUpdate(
            ctypes.c_void_p(int(handle)),
            int(flags) & 0xFFFFFFFF,
            int(extend) & 0xFFFFFFFF,
        )
    )


def guard_policy_close(handle: int) -> None:
    """关闭策略共享内存通道。"""
    _load().JiyuGuardPolicyClose(ctypes.c_void_p(int(handle)))


def guard_remote_open(pid: int) -> int:
    """创建远程命令共享内存通道。"""
    return _open_mapping(_load().JiyuGuardRemoteOpen, pid, "创建远程命令共享内存失败")


def guard_remote_poll(handle: int) -> list[tuple[int, int, str, int]]:
    """轮询待确认远程命令。"""
    library = _load()
    requests = []

    def on_command(index, pid, text_ptr, generation, _context):
        text = ctypes.wstring_at(text_ptr) if text_ptr else ""
        requests.append((int(index), int(pid), text, int(generation)))

    callback = _REMOTE_POLL_CB(on_command)
    library.JiyuGuardRemotePoll(
        ctypes.c_void_p(int(handle)), _callback_pointer(callback), None
    )
    return requests


def guard_remote_resolve(handle: int, index: int, allow: bool, generation=None) -> bool:
    """写回单个远程命令槽位的决定。"""
    library = _load()
    return bool(
        library.JiyuGuardRemoteResolve(
            ctypes.c_void_p(int(handle)),
            int(index),
            1 if allow else 0,
            1 if generation is not None else 0,
            int(generation or 0),
        )
    )


def guard_remote_deny_all(handle: int) -> None:
    """拒绝所有待确认远程命令。"""
    _load().JiyuGuardRemoteDenyAll(ctypes.c_void_p(int(handle)))


def guard_remote_close(handle: int) -> None:
    """关闭远程命令通道。"""
    _load().JiyuGuardRemoteClose(ctypes.c_void_p(int(handle)))


def guard_heartbeat_open(pid: int) -> int:
    """打开只读心跳共享内存。"""
    return _open_mapping(_load().JiyuGuardHeartbeatOpen, pid, "打开心跳映射失败")


def guard_heartbeat_read(handle: int):
    """读取心跳计数，结构无效时返回 None。"""
    counter = ctypes.c_int(0)
    reserved = ctypes.c_uint32(0)
    ok = _load().JiyuGuardHeartbeatRead(
        ctypes.c_void_p(int(handle)), ctypes.byref(counter), ctypes.byref(reserved)
    )
    if not ok:
        return None
    return int(counter.value), int(reserved.value)


def guard_heartbeat_close(handle: int) -> None:
    """关闭心跳通道。"""
    _load().JiyuGuardHeartbeatClose(ctypes.c_void_p(int(handle)))


def guard_status_open(pid: int) -> int:
    """打开只读状态共享内存。"""
    return _open_mapping(_load().JiyuGuardStatusOpen, pid, "打开状态映射失败")


def guard_status_read(handle: int):
    """读取状态结构，结构无效时返回 None。"""
    words = (ctypes.c_uint32 * 9)()
    ok = _load().JiyuGuardStatusRead(ctypes.c_void_p(int(handle)), words, len(words))
    if not ok:
        return None
    return tuple(int(word) for word in words)


def guard_status_close(handle: int) -> None:
    """关闭状态通道。"""
    _load().JiyuGuardStatusClose(ctypes.c_void_p(int(handle)))


def guard_module_base(pid: int) -> int:
    """读取模块身份标记中记录的加载基址。"""
    return int(_load().JiyuGuardModuleBase(int(pid)))


def guard_enumerate_modules(pid: int) -> list[tuple[str, int]]:
    """枚举目标进程模块，返回 `(模块名, 基址)`。"""
    library = _load()
    rows = []

    def on_module(name_ptr, base, _context):
        name = ctypes.wstring_at(name_ptr) if name_ptr else ""
        rows.append((name, int(base)))

    callback = _MODULE_ENUM_CB(on_module)
    error = int(
        library.JiyuGuardEnumerateModules(int(pid), _callback_pointer(callback), None)
    )
    if error:
        raise OSError(error, "枚举进程模块失败")
    return rows


def guard_enumerate_threads(pid: int) -> list[int]:
    """枚举目标进程线程号，失败时返回空列表。"""
    library = _load()
    rows = []

    def on_thread(tid, _context):
        rows.append(int(tid))

    callback = _THREAD_ENUM_CB(on_thread)
    error = int(
        library.JiyuGuardEnumerateThreads(int(pid), _callback_pointer(callback), None)
    )
    if error:
        return []
    return rows


def guard_wow64(pid: int) -> bool:
    """判断目标进程是否 WOW64，失败时抛 OSError。"""
    library = _load()
    flag = ctypes.c_int(0)
    error = ctypes.c_uint32(0)
    ok = library.JiyuGuardIsWow64(int(pid), ctypes.byref(flag), ctypes.byref(error))
    if not ok:
        raise OSError(int(error.value), "判断目标进程位数失败")
    return bool(flag.value)


def _pe_error_message(code: int, name: str) -> str:
    if code == 1:
        return "不是有效的 PE 文件"
    if code == 2:
        return "不是有效的 PE 映像"
    if code == 3:
        return "PE 签名无效"
    if code == 4:
        return "PE 没有导出表"
    if code == 5:
        return "RVA 不在任何节内"
    if code == 6:
        return "导出表超出映像范围"
    if code == 7:
        return "PE 中找不到导出函数 %s" % name
    return "PE 结构不完整"


def guard_export_rva(data: bytes, name: str, mapped: bool = False) -> int:
    """解析 PE 文件或已映射映像中的导出 RVA。"""
    library = _load()
    payload = bytes(data)
    buffer = ctypes.create_string_buffer(payload, max(len(payload), 1))
    out_rva = ctypes.c_uint32(0)
    code = int(
        library.JiyuGuardExportRva(
            ctypes.cast(buffer, ctypes.c_void_p),
            len(payload),
            str(name),
            1 if mapped else 0,
            ctypes.byref(out_rva),
        )
    )
    if code:
        raise ValueError(_pe_error_message(code, str(name)))
    return int(out_rva.value)


def _remote_failure(status: int, error_code: int, dll_path="", name="") -> None:
    if status == 1:
        raise OSError(error_code, "远程进程操作失败")
    if status == 2:
        raise RuntimeError("操作已取消")
    if status == 3:
        raise RuntimeError("远程线程执行超时")
    if status == 4:
        raise RuntimeError("目标进程 LoadLibraryW 返回空")
    if status == 5:
        raise RuntimeError("目标进程没有可用线程，无法投递 APC")
    if status == 6:
        raise RuntimeError("没有线程接受 APC 请求")
    if status == 7:
        raise RuntimeError("目标线程没有进入可警告等待，APC 未能执行")
    if status == 8:
        raise OSError(error_code, "枚举目标进程模块失败")
    if status == 9:
        raise RuntimeError("目标进程未加载 %s" % Path(str(dll_path)).name)
    if status == 11:
        raise RuntimeError("远程调用参数无效")
    if status == 12:
        raise OSError(error_code, "读取目标模块文件失败")
    if status == 14:
        raise ValueError(_pe_error_message(int(error_code), str(name)))
    if status == 15:
        raise OSError("NtCreateThreadEx 失败：0x%08X" % (error_code & 0xFFFFFFFF))
    raise RuntimeError("远程进程操作失败（状态 %d，错误码 %d）" % (status, error_code))


def remote_process_open(pid: int, mode: int) -> int:
    """打开远程进程句柄并返回不透明地址；失败抛 OSError。"""
    library = _load()
    error = ctypes.c_uint32(0)
    handle = library.JiyuGuardRemoteProcessOpen(
        int(pid), int(mode), ctypes.byref(error)
    )
    if not handle:
        raise OSError(int(error.value), "打开目标进程失败")
    return int(handle)


def remote_process_close(handle: int) -> None:
    """关闭远程进程句柄。"""
    _load().JiyuGuardRemoteProcessClose(ctypes.c_void_p(int(handle)))


def remote_process_read_memory(handle: int, address: int, size: int) -> bytes:
    """读取远程进程内存；长度必须大于 0。"""
    length = int(size)
    if length <= 0:
        raise ValueError("读取远程进程内存的长度必须大于 0")
    library = _load()
    buffer = ctypes.create_string_buffer(length)
    read = ctypes.c_size_t(0)
    error = ctypes.c_uint32(0)
    ok = library.JiyuGuardRemoteProcessReadMemory(
        ctypes.c_void_p(int(handle)),
        int(address),
        ctypes.cast(buffer, ctypes.c_void_p),
        length,
        ctypes.byref(read),
        ctypes.byref(error),
    )
    if not ok:
        raise OSError(int(error.value), "读取远程进程内存失败")
    return buffer.raw[: read.value]


def remote_process_export_rva(handle: int, module: int, name: str) -> int:
    """从目标进程已加载模块的映像解析导出 RVA。"""
    library = _load()
    out_rva = ctypes.c_uint32(0)
    out_error = ctypes.c_uint32(0)
    status = int(
        library.JiyuGuardRemoteProcessExportRva(
            ctypes.c_void_p(int(handle)),
            int(module),
            str(name),
            ctypes.byref(out_rva),
            ctypes.byref(out_error),
        )
    )
    if status:
        _remote_failure(status, int(out_error.value), name=str(name))
    return int(out_rva.value)


def _cancel_callback(cancel_callable):
    if cancel_callable is None:
        return None
    return _CANCEL_CB(lambda: 1 if cancel_callable() else 0)


def remote_process_load_library(
    handle: int, dll_path: str, timeout_ms: int, cancel_callable=None
) -> int:
    """在目标进程加载 DLL 并返回模块基址。"""
    library = _load()
    base = ctypes.c_uint64(0)
    error = ctypes.c_uint32(0)
    callback = _cancel_callback(cancel_callable)
    status = int(
        library.JiyuGuardRemoteProcessLoadLibrary(
            ctypes.c_void_p(int(handle)),
            str(dll_path),
            int(timeout_ms),
            _callback_pointer(callback),
            ctypes.byref(base),
            ctypes.byref(error),
        )
    )
    if status:
        _remote_failure(status, int(error.value), dll_path=dll_path)
    return int(base.value)


def remote_process_call_export(
    handle: int,
    module: int,
    dll_path: str,
    name: str,
    timeout_ms: int,
    cancel_callable=None,
) -> int:
    """调用目标模块导出函数并返回线程退出码。"""
    library = _load()
    result = ctypes.c_uint32(0)
    error = ctypes.c_uint32(0)
    callback = _cancel_callback(cancel_callable)
    status = int(
        library.JiyuGuardRemoteProcessCallExport(
            ctypes.c_void_p(int(handle)),
            int(module),
            str(dll_path),
            str(name),
            int(timeout_ms),
            _callback_pointer(callback),
            ctypes.byref(result),
            ctypes.byref(error),
        )
    )
    if status:
        _remote_failure(
            status,
            int(error.value),
            dll_path=dll_path,
            name=name,
        )
    return int(result.value)


def remote_process_free_library(
    handle: int, module: int, timeout_ms: int, cancel_callable=None
) -> int:
    """让目标进程调用 FreeLibrary 并返回线程退出码。"""
    library = _load()
    result = ctypes.c_uint32(0)
    error = ctypes.c_uint32(0)
    callback = _cancel_callback(cancel_callable)
    status = int(
        library.JiyuGuardRemoteProcessFreeLibrary(
            ctypes.c_void_p(int(handle)),
            int(module),
            int(timeout_ms),
            _callback_pointer(callback),
            ctypes.byref(result),
            ctypes.byref(error),
        )
    )
    if status:
        _remote_failure(status, int(error.value))
    return int(result.value)
