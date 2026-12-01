"""管理员状态与按需 UAC 助手启动。"""

import ctypes
import json
import os
import subprocess
import sys
import tempfile
from contextlib import suppress
from pathlib import Path

from NeoJiYuTrainer.Shared.Logs import Runtime as runtime
from NeoJiYuTrainer.Shared.Paths import project_root

# 提权助手把结果写到 ProgramData 下的固定目录：Administrator Protection 的
# SMAA 账户与标准用户不再共享 %TEMP%，但同一份目录 ACL 可以同时授权两边。
ELEVATION_DIR = (
    Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData"))
    / "NeoJiYuTrainer"
    / "Elevation"
)
_ELEVATION_DIR_READY = False


class ElevationCancelled(RuntimeError):
    """用户在 UAC 授权对话框里点了“否”。

    与普通失败区分开：界面按用户取消记 INFO，而不是记成操作失败。
    """


def _is_admin():
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _current_user_sid():
    """返回当前进程令牌的用户 SID 文本，失败时返回空串。"""
    from ctypes import wintypes

    class SidAndAttributes(ctypes.Structure):
        _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wintypes.DWORD)]

    class TokenUser(ctypes.Structure):
        _fields_ = [("User", SidAndAttributes)]

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    advapi32.OpenProcessToken.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    advapi32.GetTokenInformation.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    advapi32.ConvertSidToStringSidW.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.LPWSTR),
    ]
    advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [wintypes.HLOCAL]

    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(
        kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(token)
    ):
        return ""
    try:
        size = wintypes.DWORD()
        advapi32.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))
        if not size.value:
            return ""
        buffer = ctypes.create_string_buffer(size.value)
        if not advapi32.GetTokenInformation(token, 1, buffer, size, ctypes.byref(size)):
            return ""
        sid = ctypes.cast(buffer, ctypes.POINTER(TokenUser)).contents.User.Sid
        text = wintypes.LPWSTR()
        if not advapi32.ConvertSidToStringSidW(sid, ctypes.byref(text)):
            return ""
        try:
            return str(text.value or "")
        finally:
            kernel32.LocalFree(text)
    finally:
        kernel32.CloseHandle(token)


def _apply_directory_acl(path):
    """给提权结果目录设置 DACL：SYSTEM、Administrators 与当前用户可读写。

    SMAA（Administrator Protection）用独立管理员账户执行提权，标准用户的
    ``%TEMP%`` 对它不可见；结果目录放在 ProgramData 并显式授权两边，助手
    写回与主程序读取都不依赖用户目录。DACL 对新建文件可继承。
    """
    from ctypes import wintypes

    sid = _current_user_sid()
    admins = "S-1-5-32-544"
    sddl = "D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)"
    if sid and sid.upper() != admins:
        sddl += "(A;OICI;FA;;;%s)" % sid
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.ULONG),
    ]
    advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = (
        wintypes.BOOL
    )
    advapi32.SetFileSecurityW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.c_void_p,
    ]
    advapi32.SetFileSecurityW.restype = wintypes.BOOL
    descriptor = ctypes.c_void_p()
    if not advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        sddl, 1, ctypes.byref(descriptor), None
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if not advapi32.SetFileSecurityW(str(path), 0x00000004, descriptor):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel32.LocalFree(descriptor)


def elevation_result_dir():
    """返回提权结果目录；无法创建时退回系统临时目录。

    Returns:
        Path | None: 可写目录；``None`` 表示调用方使用 ``tempfile`` 默认目录。
    """
    global _ELEVATION_DIR_READY
    if _ELEVATION_DIR_READY:
        return ELEVATION_DIR
    try:
        ELEVATION_DIR.mkdir(parents=True, exist_ok=True)
        _apply_directory_acl(ELEVATION_DIR)
    except OSError as error:
        runtime.warning(
            "提权",
            "无法准备 ProgramData 结果目录，退回临时目录",
            "路径：%s；原因：%s" % (ELEVATION_DIR, error),
        )
        return None
    _ELEVATION_DIR_READY = True
    return ELEVATION_DIR


def _run_elevated_process(executable, parameters, directory=None, action="操作"):
    """通过 UAC 启动隐藏的管理员进程并等待其退出。

    Args:
        executable: 要启动的程序。
        parameters: 命令行参数文本。
        directory: 工作目录，None 表示沿用当前目录。
        action: 出现在提示文案里的动作名，用于说明被取消的是什么操作。

    Returns:
        int: 提权进程的退出码。
    """
    import ctypes
    from ctypes import wintypes

    class ShellExecuteInfo(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("fMask", wintypes.ULONG),
            ("hwnd", wintypes.HWND),
            ("lpVerb", wintypes.LPCWSTR),
            ("lpFile", wintypes.LPCWSTR),
            ("lpParameters", wintypes.LPCWSTR),
            ("lpDirectory", wintypes.LPCWSTR),
            ("nShow", ctypes.c_int),
            ("hInstApp", wintypes.HINSTANCE),
            ("lpIDList", ctypes.c_void_p),
            ("lpClass", wintypes.LPCWSTR),
            ("hkeyClass", wintypes.HKEY),
            ("dwHotKey", wintypes.DWORD),
            ("hIcon", wintypes.HANDLE),
            ("hProcess", wintypes.HANDLE),
        ]

    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(ShellExecuteInfo)]
    shell32.ShellExecuteExW.restype = wintypes.BOOL
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.GetExitCodeProcess.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    info = ShellExecuteInfo()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = 0x00000040 | 0x00000100  # NOCLOSEPROCESS | NOASYNC
    info.lpVerb = "runas"
    info.lpFile = executable
    info.lpParameters = parameters
    info.lpDirectory = directory
    info.nShow = 0  # SW_HIDE
    if not shell32.ShellExecuteExW(ctypes.byref(info)):
        error = ctypes.WinError(ctypes.get_last_error())
        if getattr(error, "winerror", None) == 1223:
            raise ElevationCancelled("管理员授权已取消，未执行%s" % action) from error
        raise error
    if not info.hProcess:
        raise RuntimeError("无法启动管理员权限进程")
    try:
        kernel32.WaitForSingleObject(info.hProcess, 0xFFFFFFFF)
        exit_code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(info.hProcess, ctypes.byref(exit_code)):
            raise ctypes.WinError(ctypes.get_last_error())
        return exit_code.value
    finally:
        kernel32.CloseHandle(info.hProcess)


def run_elevated_helper(
    helper_argument, parameters, result_argument, action, temp_prefix, missing_result
):
    """启动提权助手进程，读回它写在临时文件里的结果。

    防火墙与学生端两个助手只差入口参数与结果语义，这段“起进程、等退出、
    读 JSON、清理临时文件”的骨架完全一样。

    Args:
        helper_argument: 助手入口参数，例如 ``"--firewall-helper"``。
        parameters: 传给助手的业务参数。
        result_argument: 结果文件路径参数的开关。
        action: 报错与进度里显示的动作名称。
        temp_prefix: 结果文件前缀，便于分辨是哪个助手留下的。
        missing_result: 读不到结果时的报错模板，``%d`` 处填助手退出码。

    Returns:
        tuple[int, dict]: 助手退出码与它写回的结果内容。

    Raises:
        RuntimeError: 助手没有留下可读的结果文件。
    """
    handle, result_path = tempfile.mkstemp(
        prefix=temp_prefix, suffix=".json", dir=elevation_result_dir()
    )
    os.close(handle)
    try:
        arguments = [helper_argument, *parameters, result_argument, result_path]
        directory = None
        if not getattr(sys, "frozen", False):
            # 直接运行源码时要先把仓库根目录设为工作目录，用 -m NeoJiYuTrainer 走统一入口，
            # 否则助手进程无法解析相对导入，等于什么都没做。
            arguments = ["-m", "NeoJiYuTrainer", *arguments]
            directory = str(project_root())
        exit_code = _run_elevated_process(
            sys.executable,
            subprocess.list2cmdline(arguments),
            directory=directory,
            action=action,
        )
        try:
            payload = json.loads(Path(result_path).read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise RuntimeError(missing_result % exit_code) from error
        return exit_code, payload
    finally:
        with suppress(OSError):
            os.unlink(result_path)
