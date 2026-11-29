"""内核关机与内核重启的命令行入口。

对应上游调试命令台里的 ``ssss``（内核关机）与 ``sssr``（内核重启）：
它们经 ``NeoJiYuTrainerHostX64.dll`` 调驱动，驱动再用 ``NtShutdownSystem`` 完成动作。
只有驱动已经安装并正在运行时才会成功。
"""

from __future__ import annotations

from NeoJiYuTrainer.System.Windows import DriverLoader as driver

CATEGORY = "内核驱动"


def register(commands, defaults):
    """注册 ``app shutdown`` 与 ``app reboot`` 两条子命令。"""
    commands.add_parser("shutdown", help="内核关机（需要驱动）").set_defaults(
        **dict(defaults)
    )
    commands.add_parser("reboot", help="内核重启（需要驱动）").set_defaults(
        **dict(defaults)
    )


def run_shutdown_command(arguments):
    """执行内核关机。"""
    if not driver.kernel_shutdown():
        print("[!] 内核关机失败：驱动没有加载，或当前系统不支持")
        return 1
    print("[+] 已请求内核关机")
    return 0


def run_reboot_command(arguments):
    """执行内核重启。"""
    if not driver.kernel_reboot():
        print("[!] 内核重启失败：驱动没有加载，或当前系统不支持")
        return 1
    print("[+] 已请求内核重启")
    return 0
