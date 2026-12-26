# SPDX-License-Identifier: MIT
"""窗口化启动时恢复调用方的标准输入输出。"""

import locale
import os
import sys
from contextlib import suppress


def _console_encoding(read=False):
    """取控制台当前输入/输出代码页对应的编码名。"""
    import ctypes

    try:
        if read:
            codepage = ctypes.windll.kernel32.GetConsoleCP()
        else:
            codepage = ctypes.windll.kernel32.GetConsoleOutputCP()
    except Exception:
        codepage = 0
    if codepage == 65001:
        return "utf-8"
    return "cp%d" % codepage if codepage else locale.getpreferredencoding(False)


def _stream_from_handle(handle, mode="w"):
    """把标准句柄包装成文本流，句柄不可用时返回 None。"""
    import ctypes
    import msvcrt

    get_file_type = ctypes.windll.kernel32.GetFileType
    get_file_type.argtypes = [ctypes.c_void_p]
    file_type = get_file_type(handle)
    if not file_type:
        return None
    flags = os.O_RDONLY if mode == "r" else os.O_WRONLY
    try:
        descriptor = msvcrt.open_osfhandle(handle, flags)
        # 控制台句柄按当前代码页输出，重定向到文件或管道时与系统命令提示符一致。
        encoding = (
            _console_encoding(mode == "r")
            if file_type == 2
            else locale.getpreferredencoding(False)
        )
        stream = os.fdopen(
            descriptor,
            mode,
            encoding=encoding,
            errors="replace",
            buffering=1,
        )
        if mode != "r":
            stream.write("")
            stream.flush()
    except OSError:
        return None
    return stream


def _rebind_inherited_streams():
    """沿用调用方传入的标准句柄，返回是否接管了输出。

    窗口化子系统启动时标准流可能为空，但调用方（终端）通常仍会传入
    输出句柄：命令提示符传控制台句柄，Windows Terminal 传伪控制台管道。
    直接用它们输出既不会新建窗口，也能和终端保持同一套编码。
    """
    import ctypes

    kernel32 = ctypes.windll.kernel32
    kernel32.GetStdHandle.restype = ctypes.c_void_p
    invalid = ctypes.c_void_p(-1).value
    rebound = False
    for std_id, name, mode in (
        (-10, "stdin", "r"),
        (-11, "stdout", "w"),
        (-12, "stderr", "w"),
    ):
        if getattr(sys, name) is not None:
            continue
        handle = kernel32.GetStdHandle(std_id)
        # 0 与 INVALID_HANDLE_VALUE 都表示没有可用的标准句柄。
        if not handle or handle == invalid:
            continue
        stream = _stream_from_handle(handle, mode)
        if stream is None:
            continue
        setattr(sys, name, stream)
        rebound = True
    return rebound


def _rebind_console_streams():
    """挂上控制台后重新打开标准输入输出设备。"""
    for name, device, mode in (
        ("stdin", "CONIN$", "r"),
        ("stdout", "CONOUT$", "w"),
        ("stderr", "CONOUT$", "w"),
    ):
        if getattr(sys, name) is not None:
            continue
        # 控制台可能已断开，重新打开失败时保持空流即可，不影响后续逻辑。
        with suppress(OSError, ValueError):
            setattr(
                sys,
                name,
                # 标准流必须一直可用，不能交给 with 在退出时关闭。
                open(  # noqa: SIM115
                    device,
                    mode,
                    encoding=_console_encoding(mode == "r"),
                    errors="replace",
                    buffering=1,
                ),
            )


def _silence_streams():
    """没有可用的控制台时丢弃输出，保证命令行不会因为空流而崩溃。"""
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            # 空流要一直保留到进程结束，交给解释器关闭；devnull 不可用时
            # 退回内存流，保证 print 不会因为流为 None 再次失败。
            try:
                stream = open(  # noqa: SIM115
                    os.devnull, "w", encoding="utf-8"
                )
            except OSError, ValueError:
                import io

                stream = io.StringIO()
            setattr(sys, name, stream)


def _bootloader_parent_pid(kernel32):
    """找到 PyInstaller 一文件启动器的调用进程。"""
    import ctypes
    from ctypes import wintypes

    class ProcessEntry(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    snapshot = kernel32.CreateToolhelp32Snapshot
    snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    snapshot.restype = wintypes.HANDLE
    first = kernel32.Process32FirstW
    next_process = kernel32.Process32NextW
    first.argtypes = next_process.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(ProcessEntry),
    ]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    parent_pid = os.getppid()
    executable = os.path.basename(sys.executable).casefold()
    processes = snapshot(2, 0)  # TH32CS_SNAPPROCESS
    if not processes or processes == ctypes.c_void_p(-1).value:
        return None
    try:
        entry = ProcessEntry(dwSize=ctypes.sizeof(ProcessEntry))
        found = first(processes, ctypes.byref(entry))
        while found:
            if entry.th32ProcessID == parent_pid:
                if entry.szExeFile.casefold() == executable:
                    return entry.th32ParentProcessID or None
                break
            found = next_process(processes, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(processes)
    return None


def _attach_caller_console(kernel32):
    """连接已有控制台，兼顾一文件启动器与运行进程之间的父子关系。"""
    if kernel32.GetConsoleCP() or kernel32.AttachConsole(-1):
        return True
    if not getattr(sys, "frozen", False):
        return False
    caller_pid = _bootloader_parent_pid(kernel32)
    return bool(caller_pid and kernel32.AttachConsole(caller_pid))


def _show_cli_console():
    """把命令行模式的输出接回调用方的终端。

    打包产物是窗口化子系统，双击启动不会出现控制台窗口；带参数运行时
    标准流可能为空。这里只沿用调用方已有的句柄或挂到父进程的控制台，
    任何情况下都不新建控制台窗口。
    """
    if sys.platform != "win32":
        return
    if sys.stdout is not None and sys.stderr is not None and sys.stdin is not None:
        return
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        # 先绑定重定向句柄，再连接控制台恢复缺少的流。
        _rebind_inherited_streams()
        if (sys.stdout is None or sys.stderr is None or sys.stdin is None) and (
            _attach_caller_console(kernel32)
        ):
            _rebind_console_streams()
    except Exception:
        # 取不到终端时不能让命令本身失败：输出丢失比进程崩溃更容易排查。
        pass
    _silence_streams()
