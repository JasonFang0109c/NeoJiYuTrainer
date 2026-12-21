# SPDX-License-Identifier: MIT
"""用户态自保护的独立看门狗进程。

主程序以 ``--watchdog <pid> <停止事件名>`` 启动一个无窗口子进程；子进程
等待主进程退出或停止事件。正常退出时主进程先置位停止事件，子进程直接
退出；主进程被强行结束时停止事件未置位，子进程按 ``-r1`` 重新拉起主程序。
"""

from __future__ import annotations

import contextlib
import ctypes
import os
import subprocess
import sys
from ctypes import wintypes

from NeoJiYuTrainer.Shared.Paths import project_root

WATCHDOG_ARGUMENT = "--watchdog"
STOP_EVENT_PREFIX = "Local\\NeoJiYuTrainerWatchdogStop_"
CREATE_NO_WINDOW = 0x08000000
EVENT_MODIFY_STATE = 0x0002
SYNCHRONIZE = 0x00100000
INFINITE = 0xFFFFFFFF
WAIT_OBJECT_0 = 0


def stop_event_name(parent_pid=None):
    """返回指定父进程的停止事件名。"""
    return "%s%d" % (STOP_EVENT_PREFIX, int(parent_pid or os.getpid()))


def _kernel32():
    """声明看门狗用到的 Win32 函数类型。"""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateEventW.argtypes = [
        ctypes.c_void_p,
        wintypes.BOOL,
        wintypes.BOOL,
        wintypes.LPCWSTR,
    ]
    kernel.CreateEventW.restype = wintypes.HANDLE
    kernel.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.OpenEventW.restype = wintypes.HANDLE
    kernel.SetEvent.argtypes = [wintypes.HANDLE]
    kernel.SetEvent.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForMultipleObjects.argtypes = [
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
        wintypes.BOOL,
        wintypes.DWORD,
    ]
    kernel.WaitForMultipleObjects.restype = wintypes.DWORD
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    return kernel


def _launch_command(notice_argument=None):
    """返回重新拉起主程序的命令与工作目录。"""
    if getattr(sys, "frozen", False):
        command = [sys.executable]
        if notice_argument:
            command.append(notice_argument)
        return command, None
    command = [sys.executable, "-m", "NeoJiYuTrainer"]
    if notice_argument:
        command.append(notice_argument)
    return command, str(project_root())


class WatchdogSupervisor:
    """主程序侧持有的看门狗控制器。"""

    def __init__(self, parent_pid=None, event_name=None):
        self.parent_pid = int(parent_pid or os.getpid())
        self.event_name = event_name or stop_event_name(self.parent_pid)
        self._kernel = None
        self._event = None
        self._process = None

    @property
    def active(self):
        """看门狗子进程是否仍在运行。"""
        return self._process is not None and self._process.poll() is None

    def start(self):
        """创建停止事件并启动独立看门狗进程。"""
        if sys.platform != "win32" or self._process is not None:
            return self._process is not None
        kernel = _kernel32()
        event = kernel.CreateEventW(None, True, False, self.event_name)
        if not event:
            return False
        if getattr(sys, "frozen", False):
            command = [
                sys.executable,
                WATCHDOG_ARGUMENT,
                str(self.parent_pid),
                self.event_name,
            ]
            cwd = None
        else:
            command = [
                sys.executable,
                "-m",
                "NeoJiYuTrainer",
                WATCHDOG_ARGUMENT,
                str(self.parent_pid),
                self.event_name,
            ]
            cwd = str(project_root())
        try:
            process = subprocess.Popen(
                command,
                cwd=cwd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                creationflags=CREATE_NO_WINDOW,
            )
        except OSError:
            kernel.CloseHandle(event)
            return False
        self._kernel = kernel
        self._event = event
        self._process = process
        return True

    def stop(self):
        """置位停止事件，让看门狗在正常退出时不再重启主程序。"""
        if self._event is not None and self._kernel is not None:
            self._kernel.SetEvent(self._event)
            self._kernel.CloseHandle(self._event)
            self._event = None
        process = self._process
        self._process = None
        if process is None or process.poll() is not None:
            return
        try:
            process.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            with contextlib.suppress(OSError):
                process.terminate()
            with contextlib.suppress(OSError, subprocess.TimeoutExpired):
                process.wait(timeout=1.0)


def _restart_parent():
    """按崩溃启动提示重新拉起主程序。"""
    command, cwd = _launch_command("-r1")
    try:
        subprocess.Popen(
            command,
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=CREATE_NO_WINDOW,
        )
    except OSError:
        return False
    return True


def run_watchdog(parent_pid, event_name):
    """看门狗子进程主循环：父进程被结束时重新拉起主程序。"""
    if sys.platform != "win32":
        return 1
    kernel = _kernel32()
    event = kernel.OpenEventW(EVENT_MODIFY_STATE | SYNCHRONIZE, False, event_name)
    if not event:
        return 0
    process = kernel.OpenProcess(SYNCHRONIZE, False, int(parent_pid))
    if not process:
        signaled = kernel.WaitForSingleObject(event, 0) == WAIT_OBJECT_0
        kernel.CloseHandle(event)
        if not signaled:
            _restart_parent()
        return 0
    handles = (wintypes.HANDLE * 2)(process, event)
    result = kernel.WaitForMultipleObjects(2, handles, False, INFINITE)
    if result == WAIT_OBJECT_0:
        signaled = kernel.WaitForSingleObject(event, 0) == WAIT_OBJECT_0
        kernel.CloseHandle(process)
        kernel.CloseHandle(event)
        if not signaled:
            _restart_parent()
        return 0
    kernel.CloseHandle(process)
    kernel.CloseHandle(event)
    return 0 if result == WAIT_OBJECT_0 + 1 else 1


def run_watchdog_cli(arguments):
    """处理入口层的 ``--watchdog <pid> <停止事件名>`` 参数。"""
    if len(arguments) != 2:
        return 2
    try:
        parent_pid = int(arguments[0])
    except TypeError, ValueError:
        return 2
    if parent_pid <= 4:
        return 2
    return run_watchdog(parent_pid, str(arguments[1]))
