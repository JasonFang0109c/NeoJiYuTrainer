# SPDX-License-Identifier: MIT
"""Windows 进程枚举、路径读取与结束。

原生句柄与远程操作统一交给 Rust 宿主实现，这里保留既有返回结构与中文
提示；创建时间仍用于识别进程号复用，避免结束已接管旧 PID 的无关进程。
"""

import csv
import subprocess
import sys
import time
from pathlib import Path

from NeoJiYuTrainer.Shared.Logs import Runtime as runtime
from NeoJiYuTrainer.Shared.Resources import resource_path
from NeoJiYuTrainer.System.Windows import Native
from NeoJiYuTrainer.System.Windows.Process.Command import run_windows_command

PROCESS_TERMINATE = 0x0001
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SYNCHRONIZE = 0x00100000
WAIT_TIMEOUT = 0x00000102
ERROR_INVALID_PARAMETER = 87
ERROR_ACCESS_DENIED = 5
ERROR_NOT_FOUND = 1168
WM_CLOSE = 0x0010
CREATE_NO_WINDOW = 0x08000000
_INJECT_MODE_CODES = {
    "Auto": 0,
    "RemoteThread": 0,
    "NtCreateThread": 1,
    "QueueUserAPC": 2,
}

_DEBUG_PRIVILEGE = None


def process_rows(text):
    """把 ``tasklist /FO CSV`` 的输出解析成 ``(映像名, 进程号)``。

    字段不足或进程号不是数字的行会被跳过，两者都保持原始字符串。

    Args:
        text: 命令的标准输出。

    Returns:
        list[tuple[str, str]]: 映像名与进程号。
    """
    rows = []
    for row in csv.reader(text.splitlines()):
        if len(row) >= 2 and row[1].isdigit():
            rows.append((row[0], row[1]))
    return rows


def _require_windows():
    """非 Windows 平台直接拒绝，避免原生调用在导入时失败。"""
    if sys.platform != "win32":
        raise RuntimeError("此功能仅支持 Windows")


def enable_debug_privilege():
    """尽力打开当前进程的 ``SeDebugPrivilege``，失败时静默返回 False。

    Returns:
        bool: 特权已经生效时为 True。
    """
    global _DEBUG_PRIVILEGE
    if _DEBUG_PRIVILEGE is not None:
        return _DEBUG_PRIVILEGE
    _DEBUG_PRIVILEGE = False
    if sys.platform != "win32":
        return False
    from NeoJiYuTrainer.System.Windows.Process import Privileges

    result = Privileges.enable_startup_privileges(("SeDebugPrivilege",))
    _DEBUG_PRIVILEGE = bool(result.get("SeDebugPrivilege"))
    if not _DEBUG_PRIVILEGE:
        runtime.debug("课堂助手", "启用 SeDebugPrivilege 失败，将按当前权限访问进程")
    return _DEBUG_PRIVILEGE


def process_path(pid):
    """读取进程映像的完整路径，读不到时返回空字符串。"""
    _require_windows()
    try:
        return Native.process_path(int(pid))
    except OSError as error:
        runtime.debug(
            "课堂助手", "读取进程路径失败", "PID：%s；原因：%s" % (pid, error)
        )
        return ""


def process_creation_time(pid):
    """读取进程创建时间（FILETIME 整数），用于识别进程号复用。"""
    _require_windows()
    try:
        return Native.process_creation_time(int(pid))
    except OSError as error:
        runtime.debug(
            "课堂助手", "读取进程创建时间失败", "PID：%s；原因：%s" % (pid, error)
        )
        return None


def is_process_alive(pid, creation=None):
    """判断进程是否仍在运行，可按创建时间排除进程号复用。"""
    if sys.platform != "win32":
        return False
    return bool(Native.is_process_alive(int(pid), creation))


def close_main_windows(pid):
    """给进程的顶层窗口发送 WM_CLOSE，请它自己退出。"""
    _require_windows()
    return int(Native.close_main_windows(int(pid)))


def _taskkill(pid, fallback):
    """用 ``taskkill /F`` 再试一次，返回 (是否成功, 可读说明)。"""
    try:
        process = run_windows_command(["taskkill", "/PID", str(pid), "/F"])
        if process.returncode in (0, 128):
            return True, "已强制结束"
        text = (process.stderr or process.stdout).strip()
        if text:
            return False, text
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        runtime.debug(
            "课堂助手", "taskkill 回退执行失败", "PID：%s；原因：%s" % (pid, error)
        )
    return False, fallback


def terminate_process(pid, creation=None, timeout=2.5, taskkill=True):
    """结束进程并等待它真正消失。

    Args:
        pid: 进程号。
        creation: 之前记录的创建时间，不一致时放弃结束，防止误杀。
        timeout: 等待进程退出的秒数。
        taskkill: 直接调用系统接口失败时，是否再用 ``taskkill /F`` 兜底。

    Returns:
        dict: 含 ``pid``、``code``、``output``、``success``、``forced``
        与 ``gone``；``code`` 为 0 表示已结束，``5`` 表示拒绝访问。
    """
    _require_windows()
    if not is_process_alive(pid, creation):
        return {
            "pid": pid,
            "code": 0,
            "output": "进程已经退出",
            "success": True,
            "forced": False,
            "gone": True,
        }
    enable_debug_privilege()
    outcome = Native.terminate_process(
        pid,
        creation,
        max(0, int(timeout * 1000)),
        1,
        False,
    )
    status = outcome["status"]
    error = outcome["error_code"]
    pid = int(pid)
    if status == 0:
        return {
            "pid": pid,
            "code": 0,
            "output": "进程已经退出",
            "success": True,
            "forced": False,
            "gone": True,
        }
    if status == 6:
        return {
            "pid": pid,
            "code": 0,
            "output": "拒绝结束关键系统进程，避免系统蓝屏",
            "success": False,
            "forced": False,
            "gone": False,
            "elevatable": False,
            "critical": True,
        }
    if status == 3:
        output = "拒绝访问，需要管理员权限"
        runtime.debug(
            "课堂助手",
            "打开进程准备结束失败",
            "PID：%s；错误码：%s；结果：%s" % (pid, error, output),
        )
        return {
            "pid": pid,
            "code": error,
            "output": output,
            "success": False,
            "forced": True,
            "gone": False,
            "elevatable": True,
        }
    if status == 4:
        output = "无法打开进程（错误码 %d）" % error
        if taskkill:
            killed, output = _taskkill(pid, output)
            if killed:
                gone = not is_process_alive(pid, creation)
                runtime.debug(
                    "课堂助手",
                    "taskkill 回退结束进程",
                    "PID：%s；已退出：%s；输出：%s" % (pid, gone, output),
                )
                return {
                    "pid": pid,
                    "code": 0,
                    "output": output if gone else "已请求结束，但进程仍在运行",
                    "success": gone,
                    "forced": True,
                    "gone": gone,
                    "elevatable": False,
                }
        runtime.debug(
            "课堂助手",
            "打开进程准备结束失败",
            "PID：%s；错误码：%s；结果：%s" % (pid, error, output),
        )
        return {
            "pid": pid,
            "code": error,
            "output": output,
            "success": False,
            "forced": True,
            "gone": False,
            "elevatable": False,
        }
    if status == 5:
        runtime.debug(
            "课堂助手",
            "TerminateProcess 失败",
            "PID：%s；错误码：%s" % (pid, error),
        )
        return {
            "pid": pid,
            "code": error,
            "output": "结束进程失败（错误码 %d）" % error,
            "success": False,
            "forced": True,
            "gone": False,
            "elevatable": outcome["elevatable"],
        }
    gone = bool(outcome["gone"])
    runtime.debug(
        "课堂助手", "TerminateProcess 已调用", "PID：%s；已退出：%s" % (pid, gone)
    )
    return {
        "pid": pid,
        "code": 0,
        "output": "已强制结束" if gone else "已请求结束，但进程仍在运行",
        "success": gone,
        "forced": True,
        "gone": gone,
        "elevatable": False,
    }


def nt_terminate_process(pid, creation=None, exit_code=1, timeout=2.5):
    """用 ``ntdll!NtTerminateProcess`` 结束进程，按访问权限阶梯重试。"""
    _require_windows()
    pid = int(pid)
    if not is_process_alive(pid, creation):
        return {
            "pid": pid,
            "code": 0,
            "output": "进程已经退出",
            "success": True,
            "forced": False,
            "gone": True,
            "nt": True,
        }
    enable_debug_privilege()
    outcome = Native.terminate_process(
        pid,
        creation,
        max(0, int(timeout * 1000)),
        int(exit_code),
        True,
    )
    status = outcome["status"]
    error = outcome["error_code"]
    gone = bool(outcome["gone"])
    runtime.debug(
        "课堂助手",
        "NtTerminateProcess 调用结束",
        "PID：%s；错误码：%s；已退出：%s" % (pid, error, gone),
    )
    if status == 0 or gone:
        return {
            "pid": pid,
            "code": 0,
            "output": "已通过 NT 原生调用结束",
            "success": True,
            "forced": True,
            "gone": True,
            "nt": True,
        }
    if status == 6:
        return {
            "pid": pid,
            "code": 0,
            "output": "拒绝结束关键系统进程，避免系统蓝屏",
            "success": False,
            "forced": False,
            "gone": False,
            "elevatable": False,
            "critical": True,
            "nt": True,
        }
    return {
        "pid": pid,
        "code": error,
        "output": "NT 原生结束失败（错误码 %d）" % error,
        "success": False,
        "forced": True,
        "gone": False,
        "elevatable": outcome["elevatable"],
        "nt": True,
    }


def remote_exit_process(
    pid,
    creation=None,
    exit_code=1,
    timeout=2.5,
    inject_mode=None,
):
    """让目标进程通过远程线程或 APC 调用 RtlExitUserProcess 自行退出。

    这是常规结束方式被拒绝后的用户态兜底：需要目标仍允许打开进程并创建
    线程/写入内存；PPL 或内核级保护进程仍会失败。32 位目标交给同位数
    注入器处理。

    Returns:
        dict: 与 :func:`terminate_process` 同结构，额外带 ``injected``；
        关键进程会带 ``critical`` 且不会尝试注入。
    """
    _require_windows()
    pid = int(pid)
    if not is_process_alive(pid, creation):
        return {
            "pid": pid,
            "code": 0,
            "output": "进程已经退出",
            "success": True,
            "forced": False,
            "gone": True,
            "injected": True,
        }
    if Native.process_is_critical(pid):
        return {
            "pid": pid,
            "code": 0,
            "output": "拒绝结束关键系统进程，避免系统蓝屏",
            "success": False,
            "forced": False,
            "gone": False,
            "elevatable": False,
            "critical": True,
            "injected": True,
        }
    enable_debug_privilege()
    mode_code = _INJECT_MODE_CODES.get(str(inject_mode or "Auto"), 0)
    error_text = ""
    is_32bit = False
    try:
        is_32bit = bool(Native.guard_wow64(pid))
        if is_32bit:
            helper = resource_path("Native", "NeoJiYuTrainerInject32.exe")
            if not helper.is_file():
                raise OSError("缺少 32 位注入器：%s" % helper)
            completed = subprocess.run(
                [str(helper), "--exit", str(pid), str(int(exit_code))],
                creationflags=CREATE_NO_WINDOW,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=20.0,
                check=False,
            )
            if completed.returncode != 0:
                raise OSError("32 位注入退出失败（退出码 %d）" % completed.returncode)
        else:
            Native.process_terminate_injected(pid, int(exit_code), mode_code)
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        error_text = str(error)
        runtime.debug(
            "课堂助手",
            "注入退出兜底请求失败",
            "PID：%s；原因：%s" % (pid, error_text),
        )
    deadline = time.monotonic() + max(0.1, float(timeout))
    while is_process_alive(pid, creation):
        if time.monotonic() >= deadline:
            break
        time.sleep(0.05)
    gone = not is_process_alive(pid, creation)
    if gone:
        return {
            "pid": pid,
            "code": 0,
            "output": "已通过注入退出兜底结束",
            "success": True,
            "forced": True,
            "gone": True,
            "injected": True,
        }
    # 线程 APC 需要目标线程进入可警告等待；未生效时再尝试远程线程一次。
    if mode_code == 2 and not is_32bit and not error_text:
        try:
            Native.process_terminate_injected(pid, int(exit_code), 0)
        except (OSError, RuntimeError) as error:
            error_text = str(error)
        deadline = time.monotonic() + max(0.1, float(timeout))
        while is_process_alive(pid, creation):
            if time.monotonic() >= deadline:
                break
            time.sleep(0.05)
        if not is_process_alive(pid, creation):
            return {
                "pid": pid,
                "code": 0,
                "output": "已通过注入退出兜底结束",
                "success": True,
                "forced": True,
                "gone": True,
                "injected": True,
            }
    detail = "目标进程仍在运行"
    if error_text:
        detail = error_text
    return {
        "pid": pid,
        "code": 1,
        "output": "注入退出兜底失败：%s" % detail,
        "success": False,
        "forced": True,
        "gone": False,
        "elevatable": False,
        "injected": True,
    }


def list_processes(include_path=False):
    """枚举本机全部进程，可按需读取每个进程的映像路径。"""
    _require_windows()
    rows = []
    for pid, exe_name, path in Native.enumerate_processes(include_path):
        if include_path:
            name = Path(path).name if path else exe_name
            rows.append({"pid": pid, "name": name, "path": path})
        else:
            rows.append({"pid": pid, "name": exe_name})
    rows.sort(key=lambda item: item["pid"])
    return rows
