# SPDX-License-Identifier: MIT
"""课堂防护 DLL 的注入、卸载与策略下发。

DLL 源码在 ``NeoJiYuTrainerHooks``，做五类进程内拦截：屏幕监视、输入控制、
关闭窗口、结束进程与远程命令审批。Python 侧只负责创建策略共享内存、把对应
位数的 DLL 注入学生端并调用导出函数；不安装驱动，也不改动系统全局配置。
"""

import contextlib
import ctypes
import os
import struct
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path

from NeoJiYuTrainer.Shared.Logs import Runtime as runtime
from NeoJiYuTrainer.Shared.Resources import resource_path

PROCESS_CREATE_THREAD = 0x0002
PROCESS_VM_OPERATION = 0x0008
PROCESS_VM_WRITE = 0x0020
PROCESS_VM_READ = 0x0010
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
MEM_COMMIT = 0x1000
MEM_RESERVE = 0x2000
MEM_RELEASE = 0x8000
PAGE_READWRITE = 0x04
FILE_MAP_WRITE = 0x0002
FILE_MAP_READ = 0x0004
WAIT_TIMEOUT = 0x00000102
WAIT_FAILED = 0xFFFFFFFF
TH32CS_SNAPMODULE = 0x00000008
TH32CS_SNAPMODULE32 = 0x00000010
TH32CS_SNAPTHREAD = 0x00000004
THREAD_SET_CONTEXT = 0x0010
THREAD_ALL_ACCESS = 0x1F03FF
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

# 注入方式：Auto 与上游链路一致——位数相同的目标直接远程线程，32 位目标
# 交给 32 位注入器（宿主也是这么做的），避免从 64 位进程跨位数调用。
# 其余三种保留给调试与特殊环境，手动选择时仍走原来的 ctypes 路径。
INJECT_AUTO = "Auto"
INJECT_REMOTE_THREAD = "RemoteThread"
INJECT_NT_CREATE_THREAD = "NtCreateThread"
INJECT_QUEUE_APC = "QueueUserAPC"
# 设置层沿用的 INJECT_MODE_* 命名，与上面四个值共用同一份定义。
INJECT_MODE_AUTO = INJECT_AUTO
INJECT_MODE_REMOTE_THREAD = INJECT_REMOTE_THREAD
INJECT_MODE_NT_CREATE_THREAD = INJECT_NT_CREATE_THREAD
INJECT_MODE_QUEUE_APC = INJECT_QUEUE_APC
INJECT_MODES = (
    INJECT_AUTO,
    INJECT_REMOTE_THREAD,
    INJECT_NT_CREATE_THREAD,
    INJECT_QUEUE_APC,
)
INJECT_MODE_LABELS = {
    INJECT_AUTO: "自动（32 位用同位数注入器，64 位用远程线程，推荐）",
    INJECT_REMOTE_THREAD: "远程线程（CreateRemoteThread）",
    INJECT_NT_CREATE_THREAD: "原生线程（NtCreateThreadEx，绕开 kernel32 钩子）",
    INJECT_QUEUE_APC: "线程 APC（QueueUserAPC，不新建线程）",
}
DEFAULT_INJECT_MODE = INJECT_AUTO
INJECT32_HELPER_NAME = "NeoJiYuTrainerInject32.exe"
INJECT32_TIMEOUT_MS = 30000
CREATE_NO_WINDOW = 0x08000000
# 宿主协议：注入端状态窗口的类名与标题，Python 用它把主程序与 INI 路径
# 送进目标进程，DLL 才能读 INI 并把日志落到数据目录。
GUARD_WINDOW_CLASS = "JiyuGuardStatusWindow"
GUARD_WINDOW_TITLE = "NeoJiYuTrainer Guard Window"
PYTHON_SENDER_CLASS = "NeoJiYuTrainerPythonSender"
PYTHON_SENDER_TITLE = "NeoJiYuTrainer Python Sender"
REMOTE_TIMEOUT_MS = 15000
# 安装/卸载会串行等待对方线程、撤 39 个钩子，还可能同步通知宿主窗口；
# 15 秒在并发场景下不够，单独给生命周期调用更长的上限。
LIFECYCLE_TIMEOUT_MS = 30000
# APC 只能在目标线程进入可警告等待时执行，给它一段时间等目标自己进等待。
APC_POLL_MS = 150
APC_WAIT_MS = 5000


def _inject32_failure_reason(code):
    """把 32 位注入器退出码转成排查提示。"""
    if code == 2:
        return "命令行参数无效"
    if code == 10:
        return "打开目标进程失败（权限不足或被安全软件拦截）"
    if code == 12:
        return "写入目标进程内存失败"
    if code == 15:
        return "等待远程 LoadLibraryW 超时"
    if code == 17:
        return "LoadLibraryW 返回空（目标自检拒绝或依赖缺失）"
    if 200 <= code <= 299:
        return "VirtualAllocEx 失败"
    if 300 <= code <= 427:
        return "CreateRemoteThread 失败"
    return "未知错误"


def normalize_inject_mode(value):
    """把设置里的注入方式规范成 ``INJECT_MODES`` 之一（也接受显示名）。"""
    text = str(value or "").strip().casefold()
    for mode in INJECT_MODES:
        if text in (mode.casefold(), INJECT_MODE_LABELS[mode].casefold()):
            return mode
    return DEFAULT_INJECT_MODE


POLICY_MAGIC = 0x3150474A
POLICY_VERSION = 1
POLICY_SIZE = 16

GUARD_ANTI_MONITOR = 1 << 0
GUARD_ANTI_CONTROL = 1 << 1
GUARD_BLOCK_CLOSE = 1 << 2
GUARD_BLOCK_TERMINATE = 1 << 3
GUARD_ALL = (
    GUARD_ANTI_MONITOR | GUARD_ANTI_CONTROL | GUARD_BLOCK_CLOSE | GUARD_BLOCK_TERMINATE
)
# DLL 可能安装的钩子总数（0-36 原有，37/38 为 CreateProcessAsUserW/
# CreateProcessWithTokenW）；界面和命令行用它显示“已装 X/39”。
GUARD_HOOK_TOTAL = 39

# 策略扩展位：``Policy.h`` 里 ``reserved`` 字段按位约定，桌面端每次刷新都会写。
# 与 DLL 端一一对应，改动必须两边同步，否则开关静默失效。
GUARD_EXT_FORCE_KILL = 1 << 0
GUARD_EXT_DO_NOT_SHOW_WINDOW = 1 << 1
GUARD_EXT_DISABLE_WATCHDOG = 1 << 2
# 保留位：显式爆破由 JiyuGuardBoom 导出直接触发，DLL 不再读取该位。
GUARD_EXT_AUTO_FORCE_KILL = 1 << 3
# 对应上游 AllowAllRunOp：置位后教师发起的程序与命令不再逐条询问。
GUARD_EXT_ALLOW_RUN = 1 << 4
# 对应上游 BandAllRunOp：除白名单外静默拒绝教师启动的程序。
GUARD_EXT_BAND_ALL_RUN = 1 << 5

# 心跳共享内存：DLL 每 ``HEARTBEAT_INTERVAL_MS`` 毫秒把计数器加一，
# 桌面端只读打开，用来判断注入进去的钩子是否还在运行。
HEARTBEAT_MAGIC = 0x3148474A
HEARTBEAT_VERSION = 1
HEARTBEAT_SIZE = 16
HEARTBEAT_INTERVAL_MS = 6666

REMOTE_MAGIC = 0x3152474A
REMOTE_VERSION = 2
REMOTE_SLOTS = 32
REMOTE_COMMAND_CHARS = 1024
REMOTE_PENDING = 1
REMOTE_ALLOW = 2
REMOTE_DENY = 3
FILE_MAP_ALL_ACCESS = 0x000F001F

# 注入端状态共享内存：钩子安装位图与当前策略，供界面与命令行诊断。
STATUS_MAGIC = 0x3153474A
STATUS_VERSION = 1
STATUS_SIZE = 36
# 消息来源认证共享内存：每个目标进程一份随机令牌，桌面端与注入端约定
# WM_COPYDATA 文本前带 64 个十六进制字符的令牌，并校验发送方窗口与进程路径。
AUTH_MAGIC = 0x3141554A
AUTH_VERSION = 1
AUTH_SIZE = 40
# 模块身份标记：DLL 一加载就创建，卸载钩子后仍保留到进程退出。桌面端
# 用它确认 LibTDAjust.dll 确实是本项目副本而不是极域原组件。
MODULE_MAGIC = 0x314D474A
MODULE_VERSION = 1
MODULE_SIZE = 24
POLICY_SOURCE_NONE = 0
POLICY_SOURCE_SHARED = 1
POLICY_SOURCE_INI = 2
POLICY_SOURCE_LABELS = {
    POLICY_SOURCE_NONE: "默认",
    POLICY_SOURCE_SHARED: "共享内存",
    POLICY_SOURCE_INI: "INI",
}

_KERNEL32 = None


def _kernel32():
    """延迟加载 kernel32，避免在非 Windows 平台导入时失败。"""
    global _KERNEL32
    if _KERNEL32 is not None:
        return _KERNEL32
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    # 64 位句柄必须显式声明返回类型，否则 ctypes 默认按 int 截断。
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CreateRemoteThread.restype = wintypes.HANDLE
    kernel32.CreateRemoteThread.argtypes = (
        wintypes.HANDLE,
        wintypes.LPVOID,
        ctypes.c_size_t,
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.LPVOID,
    )
    kernel32.VirtualAllocEx.restype = ctypes.c_void_p
    kernel32.VirtualAllocEx.argtypes = (
        wintypes.HANDLE,
        ctypes.c_void_p,
        ctypes.c_size_t,
        wintypes.DWORD,
        wintypes.DWORD,
    )
    kernel32.VirtualFreeEx.argtypes = (
        wintypes.HANDLE,
        ctypes.c_void_p,
        ctypes.c_size_t,
        wintypes.DWORD,
    )
    kernel32.WriteProcessMemory.argtypes = (
        wintypes.HANDLE,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_size_t),
    )
    kernel32.GetExitCodeThread.argtypes = (
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.DWORD),
    )
    kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.UnmapViewOfFile.argtypes = (ctypes.c_void_p,)
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
    kernel32.Module32NextW.argtypes = (
        wintypes.HANDLE,
        ctypes.POINTER(_ModuleEntry32W),
    )
    kernel32.Module32NextW.restype = wintypes.BOOL
    kernel32.IsWow64Process.argtypes = (
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.BOOL),
    )
    kernel32.IsWow64Process.restype = wintypes.BOOL
    kernel32.OpenThread.restype = wintypes.HANDLE
    kernel32.OpenThread.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    # dwData 是 ULONG_PTR：64 位下必须按 c_size_t 传，否则参数被截断。
    kernel32.QueueUserAPC.restype = wintypes.ULONG
    kernel32.QueueUserAPC.argtypes = (
        ctypes.c_void_p,
        wintypes.HANDLE,
        ctypes.c_size_t,
    )
    kernel32.Sleep.argtypes = (wintypes.DWORD,)
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE
    kernel32.GetModuleHandleW.argtypes = (wintypes.LPCWSTR,)
    kernel32.OpenFileMappingW.restype = wintypes.HANDLE
    kernel32.OpenFileMappingW.argtypes = (
        wintypes.DWORD,
        wintypes.BOOL,
        wintypes.LPCWSTR,
    )
    kernel32.CreateFileMappingW.restype = wintypes.HANDLE
    kernel32.CreateFileMappingW.argtypes = (
        wintypes.HANDLE,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPCWSTR,
    )
    kernel32.MapViewOfFile.restype = wintypes.LPVOID
    kernel32.MapViewOfFile.argtypes = (
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_size_t,
    )
    kernel32.UnmapViewOfFile.argtypes = (ctypes.c_void_p,)
    _KERNEL32 = kernel32
    return _KERNEL32


_NTDLL = None


def _ntdll():
    """延迟加载 ntdll，用于 ``NtCreateThreadEx`` 这条原生路线。"""
    global _NTDLL
    if _NTDLL is not None:
        return _NTDLL
    ntdll = ctypes.WinDLL("ntdll", use_last_error=True)
    ntdll.NtCreateThreadEx.restype = ctypes.c_int32
    ntdll.NtCreateThreadEx.argtypes = (
        ctypes.POINTER(wintypes.HANDLE),
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.HANDLE,
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.ULONG,
        ctypes.c_size_t,
        ctypes.c_size_t,
        ctypes.c_size_t,
        ctypes.c_void_p,
    )
    _NTDLL = ntdll
    return _NTDLL


def supported():
    """当前平台是否支持课堂防护。"""
    return sys.platform == "win32"


def policy_name(pid):
    """按目标进程号生成策略共享内存名。"""
    return "Local\\JiyuGuardPolicy_%d" % int(pid)


def heartbeat_name(pid):
    """按目标进程号生成心跳共享内存名。"""
    return "Local\\JiyuGuardHeartbeat_%d" % int(pid)


def status_name(pid):
    """按目标进程号生成钩子/策略状态共享内存名。"""
    return "Local\\JiyuGuardStatus_%d" % int(pid)


def module_name(pid):
    """按目标进程号生成“本项目 DLL 已加载”身份标记名。"""
    return "Local\\JiyuGuardModule_%d" % int(pid)


def auth_name(pid):
    """按目标进程号生成消息来源令牌共享内存名。"""
    return "Local\\JiyuGuardAuth_%d" % int(pid)


def build_auth_payload(token, text):
    """按 DLL/宿主约定拼装带令牌前缀的文本载荷。"""
    return "%s:%s" % (bytes(token).hex(), str(text))


def _process_image_path():
    """返回当前进程映像的完整路径，读不到时返回空串。

    源码在 Windows venv 下由 ``venvlauncher`` 重定向到基础解释器时，
    ``sys.executable`` 指向启动器而进程映像路径是基础 ``python.exe``；
    消息认证按进程映像路径比对，因此需要取实际路径。
    """
    if not supported():
        return ""
    kernel32 = _kernel32()
    kernel32.GetModuleFileNameW.restype = wintypes.DWORD
    kernel32.GetModuleFileNameW.argtypes = (
        wintypes.HMODULE,
        wintypes.LPWSTR,
        wintypes.DWORD,
    )
    buffer = ctypes.create_unicode_buffer(32768)
    length = int(kernel32.GetModuleFileNameW(None, buffer, len(buffer)))
    if length <= 0 or length >= len(buffer):
        return ""
    return buffer.value


def _auth_executable_path(main_exe):
    """把发给注入端的主程序路径规范成实际进程映像路径。

    只有当传入路径与当前进程映像同名，或两者都是 Python 解释器（venv
    重定向）时才替换；打包 EXE 与其它自定义路径原样保留。
    """
    text = str(main_exe or "")
    if not text:
        return text
    image = _process_image_path()
    if not image:
        return text
    name = Path(text).name.casefold()
    image_name = Path(image).name.casefold()
    python_names = ("python.exe", "pythonw.exe")
    if name == image_name or (name in python_names and image_name in python_names):
        return image
    return text


class _AuthChannel:
    """保持目标进程的认证令牌共享内存存活，并按需读取最新 32 字节令牌。"""

    def __init__(self, pid, handle, view):
        self.pid = int(pid)
        self.name = auth_name(pid)
        self.handle = handle
        self.view = view

    def token(self):
        """读取当前令牌；映射标识不是本项目协议时返回 ``None``。"""
        magic, version = struct.unpack("<II", ctypes.string_at(self.view, 8))
        if magic != AUTH_MAGIC or version != AUTH_VERSION:
            return None
        return ctypes.string_at(self.view + 8, 32)


_AUTH_CHANNELS = {}
_AUTH_LOCK = threading.Lock()


def ensure_auth_channel(pid):
    """打开目标进程创建的认证共享内存并返回通道，尚未创建时返回 ``None``。"""
    if not supported():
        return None
    try:
        pid = int(pid)
    except TypeError, ValueError:
        runtime.debug("课堂防护", "认证通道 PID 无效", repr(pid))
        return None
    if pid <= 4:
        runtime.debug("课堂防护", "认证通道 PID 无效", str(pid))
        return None
    with _AUTH_LOCK:
        cached = _AUTH_CHANNELS.get(pid)
        if cached is not None:
            return cached
        kernel32 = _kernel32()
        # 令牌固定由目标进程里的 Guard 创建，桌面端只读打开；这样 Trainer
        # 以管理员高完整性运行时也不会在目标进程之前以高完整性建映射，
        # 导致中等完整性的学生端无法打开。
        handle = kernel32.OpenFileMappingW(FILE_MAP_READ, False, auth_name(pid))
        if not handle:
            runtime.debug(
                "课堂防护",
                "打开认证通道失败（可能尚未创建）",
                "PID：%d；错误码：%s" % (pid, ctypes.get_last_error()),
            )
            return None
        view = kernel32.MapViewOfFile(handle, FILE_MAP_READ, 0, 0, AUTH_SIZE)
        if not view:
            runtime.debug(
                "课堂防护",
                "映射认证通道失败",
                "PID：%d；错误码：%s" % (pid, ctypes.get_last_error()),
            )
            kernel32.CloseHandle(handle)
            return None
        try:
            magic, version = struct.unpack("<II", ctypes.string_at(view, 8))
        except Exception as error:
            runtime.debug(
                "课堂防护", "读取认证通道失败", "PID：%d；原因：%s" % (pid, error)
            )
            kernel32.UnmapViewOfFile(view)
            kernel32.CloseHandle(handle)
            return None
        if magic != AUTH_MAGIC or version != AUTH_VERSION:
            runtime.debug(
                "课堂防护",
                "认证通道结构不匹配",
                "PID：%d；魔数：0x%X；版本：%d" % (pid, magic, version),
            )
            kernel32.UnmapViewOfFile(view)
            kernel32.CloseHandle(handle)
            return None
        channel = _AuthChannel(pid, handle, view)
        _AUTH_CHANNELS[pid] = channel
        return channel


def guard_module_base(pid):
    """返回目标进程里本项目 DLL 的实际加载基址，没有时返回 0。

    标记由 DLL 在自己的 DllMain 里创建，先于目标自检；因此即使安装被
    拒绝，只要模块还在，也能安全地调用它的导出。极域原版 LibTDAjust.dll
    不会创建这个标记，桌面端只认标记里记录的基址，避免把原组件当成
    启动桩并按 Guard 导出地址调用它。
    """
    if not supported():
        return 0
    kernel32 = _kernel32()
    kernel32.OpenFileMappingW.restype = wintypes.HANDLE
    kernel32.OpenFileMappingW.argtypes = (
        wintypes.DWORD,
        wintypes.BOOL,
        wintypes.LPCWSTR,
    )
    kernel32.MapViewOfFile.restype = wintypes.LPVOID
    kernel32.MapViewOfFile.argtypes = (
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_size_t,
    )
    handle = kernel32.OpenFileMappingW(FILE_MAP_READ, False, module_name(pid))
    if not handle:
        runtime.debug("课堂防护", "打开模块身份映射失败", "PID：%s" % pid)
        return 0
    view = kernel32.MapViewOfFile(handle, FILE_MAP_READ, 0, 0, MODULE_SIZE)
    if not view:
        runtime.debug("课堂防护", "映射模块身份失败", "PID：%s" % pid)
        kernel32.CloseHandle(handle)
        return 0
    try:
        magic, version, owner, _, low, high = struct.unpack(
            "<IIIIII", ctypes.string_at(view, MODULE_SIZE)
        )
    finally:
        kernel32.UnmapViewOfFile(view)
        kernel32.CloseHandle(handle)
    if magic != MODULE_MAGIC or version != MODULE_VERSION or int(owner) != int(pid):
        runtime.debug(
            "课堂防护",
            "模块身份结构不匹配",
            "PID：%s；魔数：0x%X；版本：%s；所有者：%s" % (pid, magic, version, owner),
        )
        return 0
    return int(low) | (int(high) << 32)


def pack_policy(flags, extend=0):
    """把策略位与扩展位打包成 DLL 读取的 16 字节结构。

    Args:
        flags: ``GUARD_*`` 四个防护位。
        extend: ``GUARD_EXT_*`` 扩展位，落在结构里的 ``reserved`` 字段。
    """
    return struct.pack(
        "<IIII", POLICY_MAGIC, POLICY_VERSION, int(flags), int(extend) & 0xFFFFFFFF
    )


def unpack_policy(data):
    """解析策略结构；长度或魔数不符时抛 ``ValueError``。"""
    if len(data) < POLICY_SIZE:
        raise ValueError("策略数据长度不足")
    magic, version, flags, _reserved = struct.unpack("<IIII", data[:POLICY_SIZE])
    if magic != POLICY_MAGIC or version != POLICY_VERSION:
        raise ValueError("策略数据标识无效")
    return flags


class _CopyDataStruct(ctypes.Structure):
    """WM_COPYDATA 的载荷描述。"""

    _fields_ = [
        ("dwData", ctypes.c_size_t),
        ("cbData", wintypes.DWORD),
        ("lpData", ctypes.c_void_p),
    ]


def _find_guard_window(timeout=0.0):
    """按类名与标题找注入端状态窗；最多等待 ``timeout`` 秒，没有时返回 0。"""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.FindWindowW.restype = wintypes.HWND
    user32.FindWindowW.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR)
    deadline = time.monotonic() + max(0.0, float(timeout))
    while True:
        hwnd = int(user32.FindWindowW(GUARD_WINDOW_CLASS, GUARD_WINDOW_TITLE) or 0)
        if hwnd or time.monotonic() >= deadline:
            return hwnd
        time.sleep(0.05)


class _WNDCLASSEXW(ctypes.Structure):
    """注册发送方窗口类所需的 WNDCLASSEXW。"""

    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", ctypes.c_void_p),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HANDLE),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HICON),
    ]


_WNDPROC = ctypes.WINFUNCTYPE(
    ctypes.c_ssize_t,
    wintypes.HWND,
    wintypes.UINT,
    wintypes.WPARAM,
    wintypes.LPARAM,
)


class _MSG(ctypes.Structure):
    """GetMessageW/DispatchMessageW 使用的 MSG 结构。"""

    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("message", wintypes.UINT),
        ("wParam", wintypes.WPARAM),
        ("lParam", wintypes.LPARAM),
        ("time", wintypes.DWORD),
        ("pt", wintypes.POINT),
    ]


_SENDER_WNDPROC = None
_SENDER_WINDOW = 0
_SENDER_LOCK = threading.Lock()
_SENDER_THREAD = None


def _create_sender_window(user32):
    """在当前线程创建发送方隐藏顶层窗口；失败返回 0。"""
    global _SENDER_WNDPROC
    user32.DefWindowProcW.restype = ctypes.c_ssize_t
    user32.DefWindowProcW.argtypes = (
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    )
    if _SENDER_WNDPROC is None:
        _SENDER_WNDPROC = _WNDPROC(
            lambda hwnd, msg, wparam, lparam: user32.DefWindowProcW(
                hwnd, msg, wparam, lparam
            )
        )
    hinstance = _kernel32().GetModuleHandleW(None) or 0
    wc = _WNDCLASSEXW()
    wc.cbSize = ctypes.sizeof(_WNDCLASSEXW)
    wc.lpfnWndProc = ctypes.cast(_SENDER_WNDPROC, ctypes.c_void_p).value
    wc.hInstance = hinstance
    wc.lpszClassName = PYTHON_SENDER_CLASS
    user32.RegisterClassExW.restype = wintypes.ATOM
    user32.RegisterClassExW.argtypes = (ctypes.POINTER(_WNDCLASSEXW),)
    atom = user32.RegisterClassExW(ctypes.byref(wc))
    if not atom and ctypes.get_last_error() != 1410:
        return 0
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.CreateWindowExW.argtypes = (
        wintypes.DWORD,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.HWND,
        wintypes.HMENU,
        wintypes.HINSTANCE,
        wintypes.LPVOID,
    )
    hwnd = user32.CreateWindowExW(
        0,
        PYTHON_SENDER_CLASS,
        PYTHON_SENDER_TITLE,
        0x80000000,
        0,
        0,
        0,
        0,
        None,
        None,
        hinstance,
        None,
    )
    return int(hwnd or 0)


def _sender_window():
    """在常驻后台线程创建发送方隐藏窗口，DLL 用它校验消息来源。

    窗口属于创建线程；如果建在临时任务线程里，线程结束后窗口会被系统
    销毁，后续消息就会因来源窗口失效被注入端拒绝。因此固定由守护线程
    持有并运行消息循环，整个进程生命周期内复用同一个窗口。
    """
    global _SENDER_THREAD, _SENDER_WINDOW
    if _SENDER_WINDOW:
        return _SENDER_WINDOW
    if not supported():
        return 0
    with _SENDER_LOCK:
        if _SENDER_WINDOW:
            return _SENDER_WINDOW
        ready = threading.Event()

        def run():
            global _SENDER_WINDOW
            hwnd = 0
            try:
                user32 = ctypes.WinDLL("user32", use_last_error=True)
                hwnd = _create_sender_window(user32)
                if not hwnd:
                    return
                user32.GetMessageW.restype = wintypes.BOOL
                user32.GetMessageW.argtypes = (
                    ctypes.POINTER(_MSG),
                    wintypes.HWND,
                    wintypes.UINT,
                    wintypes.UINT,
                )
                user32.TranslateMessage.restype = wintypes.BOOL
                user32.TranslateMessage.argtypes = (ctypes.POINTER(_MSG),)
                user32.DispatchMessageW.restype = ctypes.c_ssize_t
                user32.DispatchMessageW.argtypes = (ctypes.POINTER(_MSG),)
                _SENDER_WINDOW = hwnd
            finally:
                ready.set()
            if not hwnd:
                return
            msg = _MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))

        thread = threading.Thread(
            target=run, name="NeoJiYuTrainerGuardSender", daemon=True
        )
        _SENDER_THREAD = thread
        thread.start()
        ready.wait(5.0)
        return _SENDER_WINDOW


def _send_guard_message(hwnd, text):
    """向注入端状态窗发一条 ``hk:`` 文本，返回是否送达。"""
    if not hwnd:
        runtime.debug("课堂防护", "发送宿主消息失败", "状态窗口句柄为空")
        return False
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetWindowThreadProcessId.argtypes = (
        wintypes.HWND,
        ctypes.POINTER(wintypes.DWORD),
    )
    process_id = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(process_id))
    channel = ensure_auth_channel(process_id.value)
    if channel is None:
        runtime.debug(
            "课堂防护", "发送宿主消息失败", "PID：%s；认证通道不可用" % process_id.value
        )
        return False
    token = channel.token()
    if token is None:
        runtime.debug(
            "课堂防护", "发送宿主消息失败", "PID：%s；认证令牌不可用" % process_id.value
        )
        return False
    sender = _sender_window()
    if not sender:
        runtime.debug("课堂防护", "发送宿主消息失败", "发送方窗口不可用")
        return False
    payload = (build_auth_payload(token, text) + "\0").encode("utf-16-le")
    buffer = ctypes.create_string_buffer(payload)
    data = _CopyDataStruct(
        0x4A475544, len(payload), ctypes.cast(buffer, ctypes.c_void_p)
    )
    user32.SendMessageTimeoutW.restype = ctypes.c_size_t
    user32.SendMessageTimeoutW.argtypes = (
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        ctypes.POINTER(_CopyDataStruct),
        wintypes.UINT,
        wintypes.UINT,
        ctypes.POINTER(ctypes.c_size_t),
    )
    result = ctypes.c_size_t()
    # SMTO_ABORTIFHUNG：目标无响应时不要卡住界面线程，1 秒足够。
    sent = user32.SendMessageTimeoutW(
        hwnd,
        0x004A,
        sender,
        ctypes.byref(data),
        0x0002,
        1000,
        ctypes.byref(result),
    )
    if not sent or not result.value:
        runtime.warning(
            "课堂防护",
            "发送宿主消息失败",
            "窗口句柄：%s；返回：%s；结果：%s；错误码：%s"
            % (hwnd, sent, result.value, ctypes.get_last_error()),
        )
        return False
    return True


class _SecurityAttributes(ctypes.Structure):
    """给 CreateFileMappingW 传安全描述符的最小结构体。"""

    _fields_ = [
        ("nLength", wintypes.DWORD),
        ("lpSecurityDescriptor", ctypes.c_void_p),
        ("bInheritHandle", wintypes.BOOL),
    ]


_SHARED_MAPPING_SDDL = "S:(ML;;NW;;;ME)D:(A;;GA;;;WD)"


def _create_shared_mapping(kernel32, size, name):
    """按中等完整性创建共享内存，避免管理员进程抢先建高完整性映射。

    高完整性进程创建的命名节默认带高完整性标签，中等完整性的学生端
    无法以 FILE_MAP_ALL_ACCESS 打开远程命令区；这里显式给中等标签与
    允许同用户访问的 DACL，管理员与普通权限下都能双向读写。
    """
    attributes = None
    descriptor = ctypes.c_void_p()
    advapi32 = None
    converted = False
    if sys.platform == "win32":
        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        convert = advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW
        convert.restype = wintypes.BOOL
        convert.argtypes = (
            wintypes.LPCWSTR,
            wintypes.DWORD,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(wintypes.ULONG),
        )
        converted = bool(
            convert(_SHARED_MAPPING_SDDL, 1, ctypes.byref(descriptor), None)
        )
        if converted:
            attributes = _SecurityAttributes()
            attributes.nLength = ctypes.sizeof(_SecurityAttributes)
            attributes.lpSecurityDescriptor = descriptor
            attributes.bInheritHandle = False
    try:
        attributes_pointer = (
            ctypes.cast(ctypes.byref(attributes), wintypes.LPVOID)
            if attributes is not None
            else None
        )
        return kernel32.CreateFileMappingW(
            INVALID_HANDLE_VALUE,
            attributes_pointer,
            PAGE_READWRITE,
            0,
            size,
            name,
        )
    finally:
        if converted and descriptor:
            kernel32.LocalFree.restype = ctypes.c_void_p
            kernel32.LocalFree.argtypes = (ctypes.c_void_p,)
            kernel32.LocalFree(descriptor)


class PolicyChannel:
    """保持命名共享内存存活，DLL 每次 Refresh 时重新读取。"""

    def __init__(self, pid):
        if not supported():
            raise RuntimeError("课堂防护只支持 Windows")
        self.name = policy_name(pid)
        kernel32 = _kernel32()
        kernel32.CreateFileMappingW.restype = wintypes.HANDLE
        kernel32.CreateFileMappingW.argtypes = (
            wintypes.HANDLE,
            wintypes.LPVOID,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.LPCWSTR,
        )
        self.handle = _create_shared_mapping(kernel32, POLICY_SIZE, self.name)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        kernel32.MapViewOfFile.restype = wintypes.LPVOID
        kernel32.MapViewOfFile.argtypes = (
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.c_size_t,
        )
        self.view = kernel32.MapViewOfFile(
            self.handle, FILE_MAP_WRITE, 0, 0, POLICY_SIZE
        )
        if not self.view:
            error = ctypes.get_last_error()
            kernel32.CloseHandle(self.handle)
            raise ctypes.WinError(error)

    def update(self, flags, extend=0):
        """写入新的策略位与扩展位。"""
        ctypes.memmove(self.view, pack_policy(flags, extend), POLICY_SIZE)

    def close(self):
        """释放视图与句柄；重复调用无副作用。"""
        kernel32 = _kernel32()
        if getattr(self, "view", None):
            kernel32.UnmapViewOfFile(self.view)
            self.view = None
        if getattr(self, "handle", None):
            kernel32.CloseHandle(self.handle)
            self.handle = None


class _RemoteHeader(ctypes.Structure):
    """DLL 与桌面端共享的远程命令区头。"""

    _fields_ = [
        ("magic", wintypes.DWORD),
        ("version", wintypes.DWORD),
        ("slots", wintypes.DWORD),
        ("reserved", wintypes.DWORD),
    ]


class _RemoteEntry(ctypes.Structure):
    """单个远程命令槽位；``state`` 为 0/1/2/3/4 五态。"""

    _fields_ = [
        ("state", wintypes.LONG),
        ("process_id", wintypes.DWORD),
        ("command_length", wintypes.DWORD),
        ("command", wintypes.WCHAR * REMOTE_COMMAND_CHARS),
        ("generation", wintypes.DWORD),
        ("resolve_generation", wintypes.DWORD),
    ]


REMOTE_HEADER_SIZE = ctypes.sizeof(_RemoteHeader)
REMOTE_ENTRY_SIZE = ctypes.sizeof(_RemoteEntry)
REMOTE_SIZE = REMOTE_HEADER_SIZE + REMOTE_ENTRY_SIZE * REMOTE_SLOTS


@dataclass(frozen=True)
class RemoteCommandRequest:
    """一次待确认的远程命令。"""

    index: int
    process_id: int
    command: str
    generation: int = 0


class RemoteCommandChannel:
    """远程命令共享内存：轮询待确认命令并写回允许/拒绝。"""

    def __init__(self, pid):
        if not supported():
            raise RuntimeError("远程命令监控只支持 Windows")
        self.name = "Local\\JiyuGuardRemote_%d" % int(pid)
        kernel32 = _kernel32()
        kernel32.CreateFileMappingW.restype = wintypes.HANDLE
        kernel32.CreateFileMappingW.argtypes = (
            wintypes.HANDLE,
            wintypes.LPVOID,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.LPCWSTR,
        )
        self.handle = _create_shared_mapping(kernel32, REMOTE_SIZE, self.name)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        kernel32.MapViewOfFile.restype = wintypes.LPVOID
        kernel32.MapViewOfFile.argtypes = (
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.c_size_t,
        )
        self.view = kernel32.MapViewOfFile(
            self.handle, FILE_MAP_ALL_ACCESS, 0, 0, REMOTE_SIZE
        )
        if not self.view:
            error = ctypes.get_last_error()
            kernel32.CloseHandle(self.handle)
            raise ctypes.WinError(error)
        header = ctypes.cast(self.view, ctypes.POINTER(_RemoteHeader)).contents
        header.magic = REMOTE_MAGIC
        header.version = REMOTE_VERSION
        header.slots = REMOTE_SLOTS
        header.reserved = 0
        self._entries = ctypes.cast(
            self.view + REMOTE_HEADER_SIZE, ctypes.POINTER(_RemoteEntry)
        )

    def poll(self):
        """返回当前所有待确认命令，不修改槽位状态。"""
        requests = []
        for index in range(REMOTE_SLOTS):
            entry = self._entries[index]
            if entry.state != REMOTE_PENDING:
                continue
            length = min(int(entry.command_length), REMOTE_COMMAND_CHARS)
            if length <= 0:
                continue
            command = "".join(entry.command[:length]).rstrip("\0")
            if command:
                requests.append(
                    RemoteCommandRequest(
                        index,
                        int(entry.process_id),
                        command,
                        int(entry.generation),
                    )
                )
        return requests

    def resolve(self, index, allow, generation=None):
        """写回单个槽位的决定；只处理仍处于待确认状态的槽位。

        ``generation`` 用于防止旧对话框的决定写给复用后的新命令；未传时
        按当前 generation 处理（供旧调用方/测试使用）。
        """
        if not 0 <= int(index) < REMOTE_SLOTS:
            raise ValueError("远程命令槽位越界")
        entry = self._entries[int(index)]
        current = int(entry.generation)
        if generation is not None and int(generation) != current:
            return False
        if entry.state == REMOTE_PENDING:
            entry.resolve_generation = current
            entry.state = REMOTE_ALLOW if allow else REMOTE_DENY
            return True
        return False

    def deny_all(self):
        """拒绝所有仍在等待的命令，用于停止防护或退出。"""
        for index in range(REMOTE_SLOTS):
            entry = self._entries[index]
            if entry.state == REMOTE_PENDING:
                entry.resolve_generation = int(entry.generation)
                entry.state = REMOTE_DENY

    def close(self):
        """释放视图与句柄；重复调用无副作用。"""
        kernel32 = _kernel32()
        if getattr(self, "view", None):
            kernel32.UnmapViewOfFile(self.view)
            self.view = None
        if getattr(self, "handle", None):
            kernel32.CloseHandle(self.handle)
            self.handle = None


class _ModuleEntry32W(ctypes.Structure):
    """``MODULEENTRY32W``：只需模块名与基址。"""

    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("th32ModuleID", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("GlblcntUsage", wintypes.DWORD),
        ("ProccntUsage", wintypes.DWORD),
        ("modBaseAddr", ctypes.c_void_p),
        ("modBaseSize", wintypes.DWORD),
        ("hModule", wintypes.HMODULE),
        ("szModule", wintypes.WCHAR * 256),
        ("szExePath", wintypes.WCHAR * 260),
    ]


def _module_base(pid, name):
    """从目标进程模块快照里取指定 DLL 的加载基址。"""
    kernel32 = _kernel32()
    kernel32.UnmapViewOfFile.argtypes = (ctypes.c_void_p,)
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    snapshot = kernel32.CreateToolhelp32Snapshot(
        TH32CS_SNAPMODULE | TH32CS_SNAPMODULE32, int(pid)
    )
    if snapshot == INVALID_HANDLE_VALUE:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        entry = _ModuleEntry32W()
        entry.dwSize = ctypes.sizeof(entry)
        kernel32.Module32FirstW.argtypes = (
            wintypes.HANDLE,
            ctypes.POINTER(_ModuleEntry32W),
        )
        if not kernel32.Module32FirstW(snapshot, ctypes.byref(entry)):
            raise ctypes.WinError(ctypes.get_last_error())
        wanted = name.lower()
        while True:
            if entry.szModule.lower() == wanted:
                return int(entry.modBaseAddr or 0)
            if not kernel32.Module32NextW(snapshot, ctypes.byref(entry)):
                break
        raise RuntimeError("目标进程未加载 %s" % name)
    finally:
        kernel32.CloseHandle(snapshot)


def _module_at(pid, base):
    """返回目标进程里基址等于 ``base`` 的模块名，找不到时返回空串。"""
    if not base:
        return ""
    kernel32 = _kernel32()
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    snapshot = kernel32.CreateToolhelp32Snapshot(
        TH32CS_SNAPMODULE | TH32CS_SNAPMODULE32, int(pid)
    )
    if snapshot == INVALID_HANDLE_VALUE:
        return ""
    try:
        entry = _ModuleEntry32W()
        entry.dwSize = ctypes.sizeof(entry)
        kernel32.Module32FirstW.argtypes = (
            wintypes.HANDLE,
            ctypes.POINTER(_ModuleEntry32W),
        )
        if not kernel32.Module32FirstW(snapshot, ctypes.byref(entry)):
            return ""
        while True:
            if int(entry.modBaseAddr or 0) == int(base):
                return str(entry.szModule)
            if not kernel32.Module32NextW(snapshot, ctypes.byref(entry)):
                break
        return ""
    finally:
        kernel32.CloseHandle(snapshot)


def is_32bit(pid):
    """返回目标进程是否为 32 位（WOW64）进程。"""
    return _is_wow64(pid)


class _ThreadEntry32(ctypes.Structure):
    """``THREADENTRY32``：只取线程号与所属进程号。"""

    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ThreadID", wintypes.DWORD),
        ("th32OwnerProcessID", wintypes.DWORD),
        ("tpBasePri", wintypes.LONG),
        ("tpDeltaPri", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
    ]


def thread_ids(pid):
    """列出目标进程的全部线程号，供 ``QueueUserAPC`` 逐个投递。

    线程快照是全系统的，这里按 ``th32OwnerProcessID`` 过滤；拿不到快照
    时返回空列表，由调用方决定是否换一种注入方式。
    """
    kernel32 = _kernel32()
    kernel32.Thread32First.argtypes = (
        wintypes.HANDLE,
        ctypes.POINTER(_ThreadEntry32),
    )
    kernel32.Thread32Next.argtypes = (
        wintypes.HANDLE,
        ctypes.POINTER(_ThreadEntry32),
    )
    snapshot = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPTHREAD, 0)
    if snapshot == INVALID_HANDLE_VALUE:
        return []
    try:
        entry = _ThreadEntry32()
        entry.dwSize = ctypes.sizeof(entry)
        if not kernel32.Thread32First(snapshot, ctypes.byref(entry)):
            return []
        found = []
        while True:
            if entry.th32OwnerProcessID == int(pid):
                found.append(int(entry.th32ThreadID))
            if not kernel32.Thread32Next(snapshot, ctypes.byref(entry)):
                break
        return found
    finally:
        kernel32.CloseHandle(snapshot)


def _is_wow64(pid):
    """目标进程是否运行在 WOW64（32 位）下。"""
    kernel32 = _kernel32()
    process = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not process:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        flag = wintypes.BOOL()
        if not kernel32.IsWow64Process(process, ctypes.byref(flag)):
            raise ctypes.WinError(ctypes.get_last_error())
        return bool(flag.value)
    finally:
        kernel32.CloseHandle(process)


def _u16(data, offset):
    return struct.unpack_from("<H", data, offset)[0]


def _u32(data, offset):
    return struct.unpack_from("<I", data, offset)[0]


def export_rva(data, name):
    """从 PE 文件字节里查导出函数 RVA，供跨进程调用使用。"""
    if len(data) < 0x40 or data[:2] != b"MZ":
        raise ValueError("不是有效的 PE 文件")
    pe_offset = _u32(data, 0x3C)
    if data[pe_offset : pe_offset + 4] != b"PE\0\0":
        raise ValueError("PE 签名无效")
    coff = pe_offset + 4
    sections = _u16(data, coff + 2)
    optional_size = _u16(data, coff + 16)
    optional = coff + 20
    magic = _u16(data, optional)
    directory = optional + (96 if magic == 0x10B else 112)
    export_address = _u32(data, directory)
    if not export_address:
        raise ValueError("PE 没有导出表")
    section_table = optional + optional_size

    def to_offset(rva):
        for index in range(sections):
            base = section_table + index * 40
            virtual_address = _u32(data, base + 12)
            virtual_size = _u32(data, base + 8)
            raw_pointer = _u32(data, base + 20)
            if virtual_address <= rva < virtual_address + max(virtual_size, 1):
                return raw_pointer + (rva - virtual_address)
        raise ValueError("RVA 不在任何节内")

    export = to_offset(export_address)
    name_count = _u32(data, export + 24)
    names = to_offset(_u32(data, export + 32))
    ordinals = to_offset(_u32(data, export + 36))
    functions = to_offset(_u32(data, export + 28))
    for index in range(name_count):
        name_offset = to_offset(_u32(data, names + index * 4))
        end = data.index(b"\0", name_offset)
        if data[name_offset:end].decode("ascii") == name:
            ordinal = _u16(data, ordinals + index * 2)
            return _u32(data, functions + ordinal * 4)
    raise ValueError("PE 中找不到导出函数 %s" % name)


def export_rva_mapped(data, name):
    """从“已映射到内存”的 PE 映像里查导出 RVA。

    与 :func:`export_rva` 的区别是节内偏移直接用 RVA；目标进程里已经
    加载的模块按内存布局展开，不能再用文件里的 ``PointerToRawData``。
    这样即使磁盘上的 DLL 已被升级/删除，也能按目标里真实模块的导出表
    调用，避免用新文件的 RVA 跳到旧模块的错误地址。
    """
    if len(data) < 0x40 or data[:2] != b"MZ":
        raise ValueError("不是有效的 PE 映像")
    pe_offset = _u32(data, 0x3C)
    if data[pe_offset : pe_offset + 4] != b"PE\0\0":
        raise ValueError("PE 签名无效")
    coff = pe_offset + 4
    optional = coff + 20
    magic = _u16(data, optional)
    directory = optional + (96 if magic == 0x10B else 112)
    export_address = _u32(data, directory)
    if not export_address:
        raise ValueError("PE 没有导出表")
    if export_address + 40 > len(data):
        raise ValueError("导出表超出映像范围")
    name_count = _u32(data, export_address + 24)
    names = _u32(data, export_address + 32)
    ordinals = _u32(data, export_address + 36)
    functions = _u32(data, export_address + 28)
    for index in range(name_count):
        name_rva = _u32(data, names + index * 4)
        end = data.find(b"\0", name_rva)
        if end < 0 or end > len(data):
            continue
        if data[name_rva:end].decode("ascii", "replace") == name:
            ordinal = _u16(data, ordinals + index * 2)
            return _u32(data, functions + ordinal * 4)
    raise ValueError("PE 中找不到导出函数 %s" % name)


def _kernel32_export_address(pid, name):
    """取目标进程中 kernel32 指定导出的绝对地址，兼容 32/64 位。"""
    base = _module_base(pid, "kernel32.dll")
    folder = "SysWOW64" if _is_wow64(pid) else "System32"
    # Windows 不一定装在 C: 盘；用系统自己的目录而不是写死路径。
    windir = os.environ.get("SYSTEMROOT") or os.environ.get("WINDIR") or r"C:\Windows"
    path = Path(windir) / folder / "kernel32.dll"
    return base + export_rva(path.read_bytes(), name)


class RemoteProcess:
    """最小化的远程进程句柄包装，便于测试替换。"""

    def __init__(self, pid, inject_mode=None):
        self.pid = int(pid)
        self.inject_mode = normalize_inject_mode(inject_mode)
        self.cancel_event = None
        # 生命周期调用（Install/Uninstall）临时调大，其余导出调用保持 15 秒。
        self.timeout_ms = REMOTE_TIMEOUT_MS
        self.handle = _kernel32().OpenProcess(
            PROCESS_CREATE_THREAD
            | PROCESS_VM_OPERATION
            | PROCESS_VM_WRITE
            | PROCESS_VM_READ
            | PROCESS_QUERY_INFORMATION,
            False,
            self.pid,
        )
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())

    def close(self):
        """关闭进程句柄。"""
        if getattr(self, "handle", None):
            _kernel32().CloseHandle(self.handle)
            self.handle = None

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.close()

    def read_memory(self, address, size):
        """读取目标进程内存，失败时抛 ``OSError``。"""
        kernel32 = _kernel32()
        kernel32.ReadProcessMemory.argtypes = (
            wintypes.HANDLE,
            wintypes.LPCVOID,
            wintypes.LPVOID,
            ctypes.c_size_t,
            ctypes.POINTER(ctypes.c_size_t),
        )
        kernel32.ReadProcessMemory.restype = wintypes.BOOL
        buffer = ctypes.create_string_buffer(max(1, int(size)))
        read = ctypes.c_size_t()
        if not kernel32.ReadProcessMemory(
            self.handle,
            ctypes.c_void_p(int(address)),
            buffer,
            len(buffer),
            ctypes.byref(read),
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        return buffer.raw[: read.value]

    def export_rva(self, module, name):
        """按目标进程里的真实模块取导出 RVA（不依赖磁盘文件版本）。"""
        header = self.read_memory(module, 0x1000)
        pe_offset = _u32(header, 0x3C)
        optional = pe_offset + 24
        size_of_image = _u32(header, optional + 56)
        if size_of_image < 0x1000 or size_of_image > 256 * 1024 * 1024:
            raise ValueError("模块映像大小异常：0x%X" % size_of_image)
        return export_rva_mapped(self.read_memory(module, size_of_image), name)

    def _wait_thread(self, thread):
        """等远程线程结束并取退出码。

        退出码只有 32 位，不能承载 x64 模块基址，只能在判断成败时用。
        """
        kernel32 = _kernel32()
        timeout_ms = getattr(self, "timeout_ms", REMOTE_TIMEOUT_MS)
        deadline = time.monotonic() + timeout_ms / 1000.0
        while True:
            result = kernel32.WaitForSingleObject(thread, 100)
            if result != WAIT_TIMEOUT:
                break
            if self.cancel_event is not None and self.cancel_event.is_set():
                raise RuntimeError("操作已取消")
            if time.monotonic() >= deadline:
                raise RuntimeError("远程线程执行超时")
        if result == WAIT_FAILED:
            raise ctypes.WinError(ctypes.get_last_error())
        code = wintypes.DWORD()
        if not kernel32.GetExitCodeThread(thread, ctypes.byref(code)):
            raise ctypes.WinError(ctypes.get_last_error())
        return code.value

    def _remote_thread(self, address, parameter):
        """``CreateRemoteThread``：最通用的一条路，也最容易被安全软件拦下。"""
        kernel32 = _kernel32()
        kernel32.CreateRemoteThread.restype = wintypes.HANDLE
        thread = kernel32.CreateRemoteThread(
            self.handle, None, 0, ctypes.c_void_p(address), parameter, 0, None
        )
        if not thread:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return self._wait_thread(thread)
        finally:
            kernel32.CloseHandle(thread)

    def _native_thread(self, address, parameter):
        """``NtCreateThreadEx``：直接调 ntdll，绕开 kernel32 上的用户态钩子。"""
        ntdll = _ntdll()
        thread = wintypes.HANDLE()
        status = ntdll.NtCreateThreadEx(
            ctypes.byref(thread),
            THREAD_ALL_ACCESS,
            None,
            self.handle,
            ctypes.c_void_p(address),
            parameter,
            0,
            0,
            0,
            0,
            None,
        )
        if status < 0:
            raise OSError("NtCreateThreadEx 失败：0x%08X" % (status & 0xFFFFFFFF))
        try:
            return self._wait_thread(thread)
        finally:
            _kernel32().CloseHandle(thread)

    def _apc_thread(self, address, parameter, module_name):
        """``QueueUserAPC``：不新建线程，把 APC 塞给目标现存的线程。

        线程只有处在可警告等待（``WaitForSingleObjectEx`` 之类）时才会执行
        排队的 APC，而这条路拿不到线程句柄也就拿不到返回值，所以投递之后
        改为轮询目标模块表，看到 DLL 进来就算成功。
        """
        kernel32 = _kernel32()
        targets = thread_ids(self.pid)
        if not targets:
            raise RuntimeError("目标进程没有可用线程，无法投递 APC")
        queued = 0
        for thread_id in targets:
            thread = kernel32.OpenThread(THREAD_SET_CONTEXT, False, thread_id)
            if not thread:
                continue
            try:
                if kernel32.QueueUserAPC(ctypes.c_void_p(address), thread, parameter):
                    queued += 1
            finally:
                kernel32.CloseHandle(thread)
        if not queued:
            raise RuntimeError("没有线程接受 APC 请求")
        waited = 0
        while waited < APC_WAIT_MS:
            kernel32.Sleep(APC_POLL_MS)
            waited += APC_POLL_MS
            with contextlib.suppress(Exception):
                if _module_base(self.pid, module_name):
                    return 1
        raise RuntimeError("目标线程没有进入可警告等待，APC 未能执行")

    def _thread(self, address, parameter):
        """调用远程函数并返回退出码，按注入方式选择投递路径。

        线程 APC 拿不到返回值，只能在加载 DLL 时用，这里退化为原生线程；
        Auto 在不需要 32 位注入器的场景等价于远程线程。
        """
        if self.inject_mode in (INJECT_REMOTE_THREAD, INJECT_AUTO):
            return self._remote_thread(address, parameter)
        return self._native_thread(address, parameter)

    def load_library(self, dll_path):
        """在目标进程加载 DLL，返回模块基址。"""
        path = str(Path(dll_path).resolve()).encode("utf-16-le") + b"\0"
        kernel32 = _kernel32()
        kernel32.VirtualAllocEx.restype = ctypes.c_void_p
        address = kernel32.VirtualAllocEx(
            self.handle, None, len(path), MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE
        )
        if not address:
            raise ctypes.WinError(ctypes.get_last_error())
        completed = False
        try:
            written = ctypes.c_size_t()
            if not kernel32.WriteProcessMemory(
                self.handle, address, path, len(path), ctypes.byref(written)
            ):
                raise ctypes.WinError(ctypes.get_last_error())
            load_address = _kernel32_export_address(self.pid, "LoadLibraryW")
            module_name = Path(dll_path).name
            if self.inject_mode == INJECT_QUEUE_APC:
                self._apc_thread(load_address, address, module_name)
            elif not self._thread(load_address, address):
                raise RuntimeError("目标进程 LoadLibraryW 返回空")
            completed = True
            # 线程退出码只有 32 位，不能承载 x64 模块基址，改查模块快照。
            return _module_base(self.pid, module_name)
        finally:
            # APC 投递给了目标的所有线程，模块已加载不代表其余 APC 已执行；
            # 远程线程超时则 LoadLibraryW 可能仍在读路径。两种情况下释放
            # 缓冲区都会变成 use-after-free，留给目标进程退出时回收。
            if self.inject_mode != INJECT_QUEUE_APC and completed:
                kernel32.VirtualFreeEx(self.handle, address, 0, MEM_RELEASE)

    def call_export(self, module, dll_path, name):
        """按模块基址 + 导出 RVA 调用 DLL 导出函数。

        优先读目标进程里已加载模块自己的导出表：停止防护后模块会保留到
        学生端退出，程序升级或临时解包目录被删时，磁盘文件可能与内存中
        的旧模块不是同一版本，沿用文件 RVA 会跳到错误地址。
        """
        try:
            rva = self.export_rva(module, name)
        except OSError, ValueError, struct.error:
            rva = export_rva(Path(dll_path).read_bytes(), name)
        return self._thread(module + rva, None)

    def free_library(self, module):
        """让目标进程调用 ``FreeLibrary`` 释放指定模块。"""
        address = _kernel32_export_address(self.pid, "FreeLibrary")
        return bool(self._thread(address, module))


class InvalidGuardTarget(RuntimeError):
    """目标进程不是极域主程序/助手进程，或同目录缺少 LibTDMaster.dll。"""


class HeartbeatChannel:
    """只读打开 DLL 创建的心跳共享内存，用来判断钩子是否还活着。"""

    def __init__(self, pid):
        if not supported():
            raise RuntimeError("课堂防护只支持 Windows")
        self.name = heartbeat_name(pid)
        self.handle = None
        self.view = None
        kernel32 = _kernel32()
        kernel32.OpenFileMappingW.restype = wintypes.HANDLE
        kernel32.OpenFileMappingW.argtypes = (
            wintypes.DWORD,
            wintypes.BOOL,
            wintypes.LPCWSTR,
        )
        kernel32.UnmapViewOfFile.argtypes = (wintypes.LPVOID,)
        kernel32.UnmapViewOfFile.restype = wintypes.BOOL
        kernel32.MapViewOfFile.restype = wintypes.LPVOID
        kernel32.MapViewOfFile.argtypes = (
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.c_size_t,
        )
        # 心跳只需要读：DLL 写计数，桌面端不写 reserved。
        handle = kernel32.OpenFileMappingW(FILE_MAP_READ, False, self.name)
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        view = kernel32.MapViewOfFile(handle, FILE_MAP_READ, 0, 0, HEARTBEAT_SIZE)
        if not view:
            error = ctypes.get_last_error()
            kernel32.CloseHandle(handle)
            raise ctypes.WinError(error)
        self.handle = handle
        self.view = view

    def read(self):
        """返回 ``(counter, reserved)``；结构无效时返回 ``None``。

        魔数或版本不符说明共享内存不是本程序创建的，按不可用处理，避免把
        别的进程留在同一名字上的内存当成心跳。
        """
        if not self.view:
            return None
        magic, version, counter, reserved = struct.unpack(
            "<IIiI", ctypes.string_at(self.view, HEARTBEAT_SIZE)
        )
        if magic != HEARTBEAT_MAGIC or version != HEARTBEAT_VERSION:
            runtime.debug(
                "课堂防护",
                "心跳映射结构不匹配",
                "魔数：0x%X；版本：%d" % (magic, version),
            )
            return None
        return int(counter), int(reserved)

    def close(self):
        """释放视图与句柄；重复调用无副作用。"""
        kernel32 = _kernel32()
        if self.view:
            kernel32.UnmapViewOfFile(self.view)
            self.view = None
        if self.handle:
            kernel32.CloseHandle(self.handle)
            self.handle = None


class StatusChannel:
    """只读打开 DLL 写的钩子安装位图与生效策略。"""

    def __init__(self, pid):
        if not supported():
            raise RuntimeError("课堂防护状态只支持 Windows")
        self.name = status_name(pid)
        kernel32 = _kernel32()
        kernel32.OpenFileMappingW.restype = wintypes.HANDLE
        kernel32.OpenFileMappingW.argtypes = (
            wintypes.DWORD,
            wintypes.BOOL,
            wintypes.LPCWSTR,
        )
        kernel32.MapViewOfFile.restype = wintypes.LPVOID
        kernel32.MapViewOfFile.argtypes = (
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.c_size_t,
        )
        handle = kernel32.OpenFileMappingW(FILE_MAP_READ, False, self.name)
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        view = kernel32.MapViewOfFile(handle, FILE_MAP_READ, 0, 0, STATUS_SIZE)
        if not view:
            error = ctypes.get_last_error()
            kernel32.CloseHandle(handle)
            raise ctypes.WinError(error)
        self.handle = handle
        self.view = view

    def read(self):
        """返回钩子位图与策略；结构无效时返回 ``None``。"""
        if not self.view:
            return None
        (
            magic,
            version,
            hooked_low,
            hooked_high,
            failed_low,
            failed_high,
            flags,
            reserved,
            source,
        ) = struct.unpack("<IIIIIIIII", ctypes.string_at(self.view, STATUS_SIZE))
        if magic != STATUS_MAGIC or version != STATUS_VERSION:
            runtime.debug(
                "课堂防护",
                "状态映射结构不匹配",
                "魔数：0x%X；版本：%d" % (magic, version),
            )
            return None
        source = int(source)
        return {
            "hooked": int(hooked_low) | (int(hooked_high) << 32),
            "failed": int(failed_low) | (int(failed_high) << 32),
            "flags": int(flags),
            "reserved": int(reserved),
            "source": source,
            "source_label": POLICY_SOURCE_LABELS.get(source, "未知"),
        }

    def close(self):
        """释放视图与句柄；重复调用无副作用。"""
        kernel32 = _kernel32()
        if self.view:
            kernel32.UnmapViewOfFile(self.view)
            self.view = None
        if self.handle:
            kernel32.CloseHandle(self.handle)
            self.handle = None


class GuardSession:
    """一次课堂防护注入的生命周期：策略共享内存 + DLL 加载/卸载。"""

    def __init__(self, pid, dll_path, inject_mode=None, role="student"):
        self.pid = int(pid)
        self.dll_path = str(dll_path)
        self.inject_mode = normalize_inject_mode(inject_mode)
        self.role = str(role or "student")
        self.channel = None
        self.remote = None
        self.process = None
        self.module = 0
        self.heartbeat = None
        self.status_channel = None
        # 实际使用的注入路径：Auto 在 32 位目标上会落到 Inject32。
        self.inject_path = ""
        # 最近一次 stop() 是否确认全部钩子/线程都已撤掉；确认前不能释放模块。
        self.uninstall_confirmed = False

    def _loaded_module(self):
        """找进程里已有的本项目防护模块，避免重复加载第二个副本。

        只认 DLL 身份标记里记录的基址：极域自己的 ``LibTDAjust.dll`` 也
        常驻学生端，按文件名优先会把它误当成启动桩并按我们的导出地址
        调用，直接让学生端访问违例退出。没有标记的旧版本才退回按
        GuardX86/GuardX64 文件名查找。
        """
        owned_base = guard_module_base(self.pid)
        if owned_base:
            name = _module_at(self.pid, owned_base)
            if name:
                return name, owned_base
        own = Path(self.dll_path).name
        with contextlib.suppress(OSError, RuntimeError):
            base = _module_base(self.pid, own)
            if base:
                return own, base
        return None

    def _call_lifecycle(self, name):
        """调用安装/卸载导出，并临时放宽远程线程超时。

        两个导出会串行等待另一方的安装/卸载，还要撤 39 个钩子并同步通知
        宿主；普通策略调用的 15 秒上限不够，超时后 Python 会误判失败并
        在 DLL 仍工作时再次调用，进一步放大竞争。
        """
        process = self.process
        previous = getattr(process, "timeout_ms", REMOTE_TIMEOUT_MS)
        if process is not None:
            process.timeout_ms = LIFECYCLE_TIMEOUT_MS
        try:
            return process.call_export(self.module, self.dll_path, name)
        finally:
            if process is not None:
                process.timeout_ms = previous

    def attach(self, role="student"):
        """连接到已经注入的 Guard DLL，不重新加载模块。

        供命令行 `guard --stop/--status/--boom` 使用：另一个进程注入后
        退出，Python 侧没有会话对象，只能按 PID 找模块基址再调用导出。
        """
        self.role = str(role or self.role or "student")
        self.process = RemoteProcess(self.pid, self.inject_mode)
        existing = self._loaded_module()
        if existing is None:
            self.process.close()
            self.process = None
            raise RuntimeError("目标进程中未加载课堂防护模块")
        self.module = existing[1]
        self.inject_path = "Attach:" + existing[0]
        with contextlib.suppress(OSError, RuntimeError):
            self.heartbeat = HeartbeatChannel(self.pid)
        with contextlib.suppress(OSError, RuntimeError):
            self.remote = RemoteCommandChannel(self.pid)
        with contextlib.suppress(OSError, RuntimeError):
            self.status_channel = StatusChannel(self.pid)
        # 策略区在注入方退出后可能已不存在；这里尽力重建，供 update() 使用。
        if self.channel is None:
            with contextlib.suppress(OSError, RuntimeError):
                self.channel = PolicyChannel(self.pid)
        return self

    def _load_with_inject32(self):
        """32 位目标交给同位数注入器加载防护 DLL，失败时抛出带原因的错误。"""
        helper = resource_path("Native", INJECT32_HELPER_NAME)
        if not helper.is_file():
            raise RuntimeError("缺少 32 位注入器：%s" % helper)
        runtime.info("课堂防护", "使用 32 位注入器加载防护 DLL", "PID：%d" % self.pid)
        try:
            completed = subprocess.run(
                [str(helper), str(self.pid), str(self.dll_path)],
                creationflags=CREATE_NO_WINDOW,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=INJECT32_TIMEOUT_MS / 1000.0,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            raise RuntimeError("32 位注入器等待超时") from error
        except OSError as error:
            raise RuntimeError("无法启动 32 位注入器：%s" % error) from error
        if completed.returncode != 0:
            raise RuntimeError(
                "32 位注入器加载防护 DLL 失败：%s（退出码 %d）"
                % (_inject32_failure_reason(completed.returncode), completed.returncode)
            )
        try:
            return _module_base(self.pid, Path(self.dll_path).name)
        except (OSError, RuntimeError) as error:
            raise RuntimeError("32 位注入器已执行但目标中找不到防护模块") from error

    def _wait_for_student_ready(self, timeout=8.0):
        """等待真实学生端加载 ``LibTDMaster.dll`` 后再重试安装。

        学生端刚启动时进程已经存在，但自身的 ``LibTDMaster.dll`` 可能还没
        加载，此时 DLL 自检会拒绝安装；直接拉黑会让本次重启后的注入永远
        失败。这里在超时内轮询模块表，加载完成即可重新安装。
        """
        if self.role != "student":
            return False
        deadline = time.monotonic() + timeout
        while True:
            try:
                if _module_base(self.pid, "LibTDMaster.dll"):
                    return True
            except (OSError, RuntimeError) as error:
                runtime.debug(
                    "课堂防护",
                    "等待 LibTDMaster.dll 加载时查询失败",
                    "PID：%d；原因：%s" % (self.pid, error),
                )
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.15)

    def _release_loaded_module(self, module, module_name):
        """注入后安装失败时释放刚加载的模块，避免在目标进程中留下残留。"""
        if not module or sys.platform != "win32":
            return
        name = str(module_name)
        if name.casefold().endswith("x86.dll"):
            helper = resource_path("Native", INJECT32_HELPER_NAME)
            if not helper.is_file():
                runtime.warning(
                    "课堂防护", "释放残留模块失败", "缺少 32 位注入器：%s" % helper
                )
                return
            try:
                subprocess.run(
                    [str(helper), "--unload", str(self.pid), name],
                    creationflags=CREATE_NO_WINDOW,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=20.0,
                    check=False,
                )
            except (OSError, subprocess.TimeoutExpired) as error:
                runtime.warning(
                    "课堂防护",
                    "释放 32 位残留模块失败",
                    "PID：%d；模块：%s；原因：%s" % (self.pid, name, error),
                )
            return
        try:
            process = RemoteProcess(self.pid, self.inject_mode)
            try:
                if not process.free_library(module):
                    runtime.warning(
                        "课堂防护",
                        "释放残留模块失败",
                        "PID：%d；模块：%s；基址：0x%X" % (self.pid, name, module),
                    )
            finally:
                process.close()
        except Exception as error:
            runtime.warning(
                "课堂防护",
                "释放残留模块异常",
                "PID：%d；模块：%s；原因：%s" % (self.pid, name, error),
            )

    def send_paths(self, main_exe=None, ini_path=None):
        """把主程序与 INI 路径送给注入端，DLL 据此读 INI 并写日志。"""
        if sys.platform != "win32":
            return False
        # 安装返回时状态窗线程可能还没把窗口建好，给它 1.5 秒；拿不到时
        # 宿主稍后的 announce 还会再送一次，命令行场景则靠这次等待。
        hwnd = _find_guard_window(1.5)
        if not hwnd:
            runtime.debug(
                "课堂防护", "发送路径信息失败", "PID：%d；未找到状态窗口" % self.pid
            )
            return False
        sent = False
        if main_exe:
            auth_main = _auth_executable_path(main_exe)
            sent = _send_guard_message(hwnd, "hk:path:%s" % auth_main) or sent
        if ini_path:
            sent = _send_guard_message(hwnd, "hk:inipath:%s" % ini_path) or sent
        return sent

    def status(self):
        """读一次钩子/策略状态；DLL 没建状态区时返回 ``None``。"""
        if self.status_channel is None:
            try:
                self.status_channel = StatusChannel(self.pid)
            except (OSError, RuntimeError) as error:
                runtime.debug(
                    "课堂防护",
                    "打开状态映射失败",
                    "PID：%d；原因：%s" % (self.pid, error),
                )
                return None
        return self.status_channel.read()

    def unlock_keyboard(self):
        """请注入端调用 LibTDMaster 解锁键盘；请求发出返回 ``True``。"""
        if sys.platform != "win32":
            return False
        hwnd = _find_guard_window(1.0)
        if not hwnd:
            runtime.debug(
                "课堂防护", "请求解锁键鼠失败", "PID：%d；未找到状态窗口" % self.pid
            )
            return False
        return _send_guard_message(hwnd, "ukt")

    def start(self, flags, extend=0, main_exe=None, ini_path=None):
        """创建策略、注入 DLL 并安装钩子；任一步失败都回滚。

        Args:
            flags: ``GUARD_*`` 四个防护位。
            extend: ``GUARD_EXT_*`` 扩展位，写入策略结构的 ``reserved``。
            main_exe: 主程序路径；送给 DLL 用于白名单目录与失联重启。
            ini_path: ``NeoJiYuTrainer.ini`` 路径；DLL 优先按它读取策略。
        """
        self.channel = PolicyChannel(self.pid)
        runtime.info(
            "课堂防护",
            "开始注入防护 DLL",
            "PID：%d；方式：%s；DLL：%s；策略位：%d；扩展位：%d"
            % (self.pid, self.inject_mode, Path(self.dll_path).name, flags, extend),
        )
        loaded_here = False
        loaded_name = Path(self.dll_path).name
        try:
            self.channel.update(flags, extend)
            # 上游没有“监控总开关”，CreateProcess 钩子始终生效；确认框
            # 起不来时走共享内存兜底，所以这里总是准备一份备用通道。
            try:
                self.remote = RemoteCommandChannel(self.pid)
            except (OSError, RuntimeError) as error:
                runtime.debug(
                    "课堂防护",
                    "打开远程命令通道失败",
                    "PID：%d；原因：%s" % (self.pid, error),
                )
            self.process = RemoteProcess(self.pid, self.inject_mode)
            self.inject_path = self.inject_mode
            existing = self._loaded_module()
            if existing is not None:
                # 启动桩或上一次停止后保留映射的模块：直接复用，重新
                # Install 会重建钩子；再 LoadLibrary 只会多一个副本。
                self.module = existing[1]
                self.inject_path = "Attach:" + existing[0]
            else:
                # Auto：32 位目标用同位数注入器，与宿主 RunInject32 一致；
                # 64 位目标仍由同位数 Python 直接开远程线程。32 位辅助进程
                # 失败时不能退回 64 位远程线程，否则只会得到更模糊的错误。
                if (
                    self.inject_mode == INJECT_AUTO
                    and loaded_name.casefold() == "guardx86.dll"
                ):
                    self.module = self._load_with_inject32()
                    self.inject_path = "Inject32"
                else:
                    self.module = self.process.load_library(self.dll_path)
                    if self.inject_mode == INJECT_AUTO:
                        self.inject_path = "RemoteThread"
                loaded_here = True
            result = self._call_lifecycle("JiyuGuardInstall")
            # 线程出口码是 32 位无符号数：-2（0xFFFFFFFE）表示目标不是
            # 学生端或同目录缺少 LibTDMaster.dll。刚启动的学生端可能先有
            # 进程、后加载 LibTDMaster.dll，等待就绪后再重试一次，避免把有效
            # 目标误拉黑。
            if (
                result == 0xFFFFFFFE
                and self.role == "student"
                and self._wait_for_student_ready()
            ):
                result = self._call_lifecycle("JiyuGuardInstall")
            if result != 1:
                if result == 0xFFFFFFFE:
                    raise InvalidGuardTarget(
                        "目标进程不是极域学生端（缺少 LibTDMaster.dll）"
                    )
                raise RuntimeError("课堂防护 DLL 安装钩子失败")
            # 心跳由 DLL 在安装时创建；拿不到只说明这个版本没有心跳，
            # 不影响防护本身，界面上的“心跳”一栏显示为未知。
            try:
                self.heartbeat = HeartbeatChannel(self.pid)
            except (OSError, RuntimeError) as error:
                runtime.debug(
                    "课堂防护",
                    "打开心跳映射失败",
                    "PID：%d；原因：%s" % (self.pid, error),
                )
            try:
                self.status_channel = StatusChannel(self.pid)
            except (OSError, RuntimeError) as error:
                runtime.debug(
                    "课堂防护",
                    "打开状态映射失败",
                    "PID：%d；原因：%s" % (self.pid, error),
                )
            if main_exe or ini_path:
                self.send_paths(main_exe, ini_path)
                # DLL 安装时还没有 INI 路径，先按共享内存或缺省值装好；
                # 路径送到后立即刷新一次，首次安装就按 INI 生效。
                self.process.call_export(self.module, self.dll_path, "JiyuGuardRefresh")
        except Exception:
            module = self.module
            try:
                self.stop()
            finally:
                if loaded_here and module and self.uninstall_confirmed:
                    self._release_loaded_module(module, loaded_name)
                elif loaded_here and module:
                    # 卸钩未确认时绝不能 FreeLibrary：仍可能有跳转指向 DLL。
                    runtime.warning(
                        "课堂防护",
                        "安装失败后未能确认撤除钩子，保留模块映射",
                        "PID：%d；模块基址：0x%X" % (self.pid, module),
                    )
            raise
        status = self.status()
        runtime.info(
            "课堂防护",
            "防护 DLL 已安装",
            "PID：%d；模块基址：0x%X；注入路径：%s；心跳：%s；钩子失败位：0x%X；策略来源：%s"
            % (
                self.pid,
                self.module,
                self.inject_path,
                "可用" if self.heartbeat else "不可用",
                status.get("failed", 0) if status else 0,
                status.get("source_label", "未知") if status else "未知",
            ),
        )
        return self

    def update(self, flags, extend=0):
        """更新策略位与扩展位，并让 DLL 立即重读。"""
        if not self.module:
            raise RuntimeError("课堂防护尚未启用")
        if self.process is None:
            self.process = RemoteProcess(self.pid, self.inject_mode)
        if self.channel is None:
            # CLI 通过 attach() 复用另一个进程注入的 DLL 时，策略区可能
            # 还没打开；在同一名字上建映射会打开已有对象，不会覆盖内容。
            try:
                self.channel = PolicyChannel(self.pid)
            except OSError as error:
                raise RuntimeError("无法打开课堂防护策略区：%s" % error) from error
        if self.remote is None:
            try:
                self.remote = RemoteCommandChannel(self.pid)
            except (OSError, RuntimeError) as error:
                runtime.debug(
                    "课堂防护",
                    "打开远程命令通道失败",
                    "PID：%d；原因：%s" % (self.pid, error),
                )
        self.channel.update(flags, extend)
        self.process.call_export(self.module, self.dll_path, "JiyuGuardRefresh")
        runtime.debug(
            "课堂防护",
            "防护策略已更新",
            "PID：%d；策略位：%d；扩展位：%d" % (self.pid, flags, extend),
        )

    def heartbeat_state(self):
        """读一次心跳；DLL 没建心跳或结构不符时返回 ``None``。"""
        if self.heartbeat is None:
            return None
        return self.heartbeat.read()

    def _set_cancel_event(self, cancel_event):
        """把取消事件交给远程调用；None 表示不取消。"""
        if self.process is not None:
            self.process.cancel_event = cancel_event

    def boom(self, cancel_event=None):
        """让注入的 DLL 走失联自杀路径（模拟与桌面端失去联系）。

        DLL 以退出码 1 结束进程表示“已爆破”，0 保留给普通失联退出，
        因此远程线程返回 1 才算成功。
        """
        self._set_cancel_event(cancel_event)
        if self.role == "helper":
            # 助手进程只卸载 DLL，不能把教师的 MasterHelper/ProcHelper64
            # 直接爆破退出。
            return False
        if cancel_event is not None and cancel_event.is_set():
            return False
        if self.process is None or not self.module:
            return False
        return bool(
            self.process.call_export(self.module, self.dll_path, "JiyuGuardBoom")
        )

    def force_stop(self, cancel_event=None):
        """强制停止：先让 DLL 自杀退出，再撤钩子并关闭本地句柄与共享内存。

        与 :meth:`stop` 一致，模块映射保留到目标进程退出，不在桌面端释放。
        与 :meth:`stop` 的差别是每一步都单独吞掉异常。目标进程卡死、DLL
        已经自行退出、或钩子拒绝卸载时，仍然把本地视图、句柄与共享内存
        清干净，避免界面这边一直以为防护还挂着。

        Returns:
            bool: 爆破是否成功通知到 DLL；卸载本身不返回结果。
        """
        self._set_cancel_event(cancel_event)
        cancelled = cancel_event is not None and cancel_event.is_set()
        boomed = False
        if not cancelled and self.role != "helper":
            try:
                boomed = self.boom(cancel_event)
            except Exception as error:
                runtime.warning(
                    "课堂防护",
                    "爆破注入端异常",
                    "PID：%d；原因：%s" % (self.pid, error),
                )
        try:
            self.stop(cancel_event)
        except Exception as error:
            runtime.warning(
                "课堂防护", "强制停止防护异常", "PID：%d；原因：%s" % (self.pid, error)
            )
        return boomed

    def poll_remote(self):
        """返回待确认的远程命令列表。"""
        if self.remote is None:
            return []
        return self.remote.poll()

    def resolve_remote(self, index, allow, generation=None):
        """写回一条远程命令的允许/拒绝决定。"""
        if self.remote is None:
            return False
        return self.remote.resolve(index, allow, generation)

    def detach(self):
        """关闭本会话打开的句柄，但不卸载目标进程里的 DLL。"""
        if self.channel is not None:
            self.channel.close()
            self.channel = None
        if self.heartbeat is not None:
            self.heartbeat.close()
            self.heartbeat = None
        if self.status_channel is not None:
            self.status_channel.close()
            self.status_channel = None
        if self.remote is not None:
            self.remote.close()
            self.remote = None
        if self.process is not None:
            self.process.close()
            self.process = None
        self.module = 0
        runtime.info("课堂防护", "已释放防护会话（未卸载 DLL）", "PID：%d" % self.pid)

    def stop(self, cancel_event=None):
        """卸载钩子与共享内存；模块映射保留到目标进程退出，可重复调用。"""
        self._set_cancel_event(cancel_event)
        cancelled = cancel_event is not None and cancel_event.is_set()
        if self.heartbeat is not None:
            self.heartbeat.close()
            self.heartbeat = None
        if self.status_channel is not None:
            self.status_channel.close()
            self.status_channel = None
        if self.remote is not None:
            try:
                self.remote.deny_all()
            except Exception as error:
                runtime.debug(
                    "课堂防护",
                    "拒绝待确认远程命令失败",
                    "PID：%d；原因：%s" % (self.pid, error),
                )
        self.uninstall_confirmed = False
        uninstalled = False
        had_module = False
        if not cancelled and self.process is not None and self.module:
            had_module = True
            try:
                uninstalled = bool(self._call_lifecycle("JiyuGuardUninstall"))
            except Exception as error:
                runtime.warning(
                    "课堂防护",
                    "卸载防护钩子异常",
                    "PID：%d；原因：%s" % (self.pid, error),
                )
            self.uninstall_confirmed = uninstalled
            if not uninstalled:
                runtime.warning(
                    "课堂防护",
                    "注入端线程未能全部退出，保留 DLL",
                    "PID：%d" % self.pid,
                )
            else:
                # 卸载时可能有钩子回调仍在别的线程栈上，FreeLibrary 会把
                # 返回地址变成已解除的代码；模块留到学生端退出时随进程回收。
                runtime.debug(
                    "课堂防护",
                    "钩子已卸载，模块映射保留",
                    "PID：%d" % self.pid,
                )
            self.module = 0
        if self.process is not None:
            self.process.close()
            self.process = None
        if self.remote is not None:
            self.remote.close()
            self.remote = None
        if self.channel is not None:
            self.channel.close()
            self.channel = None
        if uninstalled:
            runtime.info("课堂防护", "防护已停止", "PID：%d" % self.pid)
        elif cancelled:
            runtime.info("课堂防护", "防护卸载请求已取消", "PID：%d" % self.pid)
        elif had_module:
            runtime.warning(
                "课堂防护", "防护未完全停止", "PID：%d；模块映射保留" % self.pid
            )
        else:
            runtime.debug("课堂防护", "防护会话已释放", "PID：%d" % self.pid)

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.stop()
