"""启动时请求上游同样的三项特权。

上游 ``App.cpp`` 在进入主循环前调用 ``EnableDebugPrivilege``、
``EnableShutdownPrivilege`` 与 ``EnableLoadDriverPrivilege``；普通权限启动时
这些调用会失败，但不影响界面和纯用户态功能，所以这里只返回每项是否成功，
由启动层写日志，不弹窗、不阻止启动。
"""

import ctypes
import sys
from ctypes import wintypes
from functools import lru_cache

__all__ = ["enable_startup_privileges", "is_admin"]

TOKEN_ADJUST_PRIVILEGES = 0x0020
TOKEN_QUERY = 0x0008
SE_PRIVILEGE_ENABLED = 0x00000002
ERROR_NOT_ALL_ASSIGNED = 1300

STARTUP_PRIVILEGES = (
    "SeDebugPrivilege",
    "SeShutdownPrivilege",
    "SeLoadDriverPrivilege",
)


class _Luid(ctypes.Structure):
    _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]


class _LuidAndAttributes(ctypes.Structure):
    _fields_ = [("Luid", _Luid), ("Attributes", wintypes.DWORD)]


class _TokenPrivileges(ctypes.Structure):
    _fields_ = [
        ("PrivilegeCount", wintypes.DWORD),
        ("Privileges", _LuidAndAttributes * 1),
    ]


@lru_cache(maxsize=1)
def is_admin():
    """判断当前进程是否具备管理员权限，结果在同一次启动内缓存。"""
    if sys.platform != "win32":
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except AttributeError, OSError:
        return False


def _enable_one(advapi32, token, name):
    """启用一个命名特权，返回是否成功。"""
    luid = _Luid()
    if not advapi32.LookupPrivilegeValueW(None, name, ctypes.byref(luid)):
        return False
    privileges = _TokenPrivileges()
    privileges.PrivilegeCount = 1
    privileges.Privileges[0].Luid = luid
    privileges.Privileges[0].Attributes = SE_PRIVILEGE_ENABLED
    ctypes.set_last_error(0)
    if not advapi32.AdjustTokenPrivileges(
        token, False, ctypes.byref(privileges), 0, None, None
    ):
        return False
    # AdjustTokenPrivileges 返回成功但可能什么都没改，必须看 LastError。
    return ctypes.get_last_error() != ERROR_NOT_ALL_ASSIGNED


def enable_startup_privileges(names=STARTUP_PRIVILEGES):
    """尝试启用启动特权。

    Args:
        names: 要启用的特权名，默认与上游一致。

    Returns:
        dict[str, bool]: 每个特权是否启用成功；非 Windows 返回空字典。
    """
    if sys.platform != "win32":
        return {}
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32.LookupPrivilegeValueW.argtypes = (
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        ctypes.POINTER(_Luid),
    )
    advapi32.LookupPrivilegeValueW.restype = wintypes.BOOL
    advapi32.AdjustTokenPrivileges.argtypes = (
        wintypes.HANDLE,
        wintypes.BOOL,
        ctypes.POINTER(_TokenPrivileges),
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.LPVOID,
    )
    advapi32.AdjustTokenPrivileges.restype = wintypes.BOOL
    advapi32.OpenProcessToken.argtypes = (
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    )
    advapi32.OpenProcessToken.restype = wintypes.BOOL
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE

    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(
        kernel32.GetCurrentProcess(),
        TOKEN_ADJUST_PRIVILEGES | TOKEN_QUERY,
        ctypes.byref(token),
    ):
        return dict.fromkeys(names, False)
    try:
        return {name: bool(_enable_one(advapi32, token, name)) for name in names}
    finally:
        kernel32.CloseHandle(token)
