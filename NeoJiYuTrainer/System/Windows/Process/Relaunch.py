# SPDX-License-Identifier: MIT
"""崩溃后按上游方式重新拉起主程序（``-r1`` 启动标志）。

上游在主进程意外退出后会用 ``ShellExecute`` 再启动一份自己并带 ``-r1``；
本模块用 ``subprocess`` 做同一件事，冻结后直接再跑本 EXE，源码运行时用
``-m NeoJiYuTrainer`` 走统一入口。``-r2``（失联）与 ``-r3``（重启）由注入端
通过 ``ShellExecute`` 启动，不经过这里；对应常量仅保留与启动参数表一致的名称。
"""

import subprocess
import sys
import tempfile
import time
from pathlib import Path

from NeoJiYuTrainer.Shared.Logs import Runtime as runtime

# 新进程的启动方式，取值与 ``NeoJiYuTrainer/Start/StartupNotice.py`` 的键一致。
NOTICE_CRASH = "-r1"
NOTICE_LOST = "-r2"
NOTICE_RESTART = "-r3"

# 崩溃重启的节流窗口：启动阶段再崩一次时不再无限拉起新实例。
CRASH_GUARD_SECONDS = 10.0


def _crash_guard_path():
    """崩溃重启节流文件；放在临时目录，不写用户数据目录。"""
    return Path(tempfile.gettempdir()) / "NeoJiYuTrainer-crash-relaunch.guard"


def _crash_guard_recent():
    """最近是否已经因为崩溃重启过一次。"""
    try:
        elapsed = time.time() - _crash_guard_path().stat().st_mtime
    except OSError:
        return False
    return elapsed < CRASH_GUARD_SECONDS


def _mark_crash_relaunch():
    """记录本次崩溃重启的时间；写不进去也继续启动。"""
    try:
        _crash_guard_path().write_text(str(time.time()), encoding="ascii")
    except OSError as error:
        runtime.debug("应用", "写入崩溃重启节流文件失败", str(error))


def command_line(notice=None):
    """拼出重新拉起主程序的命令行。

    Args:
        notice: 启动提示标志；None 表示不带。

    Returns:
        list[str]: 可直接交给 ``subprocess.Popen`` 的参数列表。
    """
    if getattr(sys, "frozen", False):
        executable = str(Path(sys.executable).resolve())
        arguments = [executable]
    else:
        arguments = [str(Path(sys.executable).resolve()), "-m", "NeoJiYuTrainer"]
    if notice:
        arguments.append(notice)
    return arguments


def schedule_relaunch(notice=None, directory=None):
    """启动一份新的主程序，调用方随后应当退出自己。

    Args:
        notice: 启动提示标志，通常是 :data:`NOTICE_CRASH`。
        directory: 新进程的工作目录；None 表示源码运行时用仓库根目录。

    Returns:
        bool: 是否成功拉起。
    """
    # 崩溃重启在 10 秒内只允许一次：启动阶段再次崩溃时，旧逻辑会不断
    # 拉起新实例，表现为任务栏里堆满窗口与重复通知。
    if notice == NOTICE_CRASH and _crash_guard_recent():
        runtime.warning(
            "应用",
            "崩溃重启被节流",
            "%.0f 秒内已重新拉起过一次，本次不再启动新进程" % CRASH_GUARD_SECONDS,
        )
        return False
    arguments = command_line(notice)
    working = directory
    if working is None and not getattr(sys, "frozen", False):
        from NeoJiYuTrainer.Shared.Paths import project_root

        working = str(project_root())
    try:
        subprocess.Popen(
            arguments,
            cwd=working,
            close_fds=True,
            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )
    except OSError as error:
        runtime.exception(
            "应用", "重新拉起主程序失败", error, "命令：%s" % " ".join(arguments)
        )
        return False
    if notice == NOTICE_CRASH:
        _mark_crash_relaunch()
    runtime.info("应用", "已重新拉起主程序", "参数：%s" % " ".join(arguments[1:]))
    return True
