"""按上游方式重新拉起主程序（对应 ``-r1`` / ``-r2`` / ``-r3`` 启动标志）。

上游在主进程意外退出或与学生端失联后，会用 ``ShellExecute`` 再启动一份自己，
并在命令行带上 ``-r1`` / ``-r2`` 让新进程知道“是怎么重新起来的”。这里用
``subprocess`` 做同一件事：冻结后直接再跑本 EXE，源码运行时用
``-m NeoJiYuTrainer`` 走统一入口。
"""

import subprocess
import sys
from pathlib import Path

# 新进程的启动方式，取值与 ``NeoJiYuTrainer/Start/Service.py`` 的键一致。
NOTICE_CRASH = "-r1"
NOTICE_LOST = "-r2"
NOTICE_RESTART = "-r3"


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
        notice: 启动提示标志，例如 :data:`NOTICE_LOST`。
        directory: 新进程的工作目录；None 表示源码运行时用仓库根目录。

    Returns:
        bool: 是否成功拉起。
    """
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
    except OSError:
        return False
    return True
