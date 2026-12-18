# SPDX-License-Identifier: MIT
"""调试命令元数据：名称、参数、说明与危险标记。"""

from dataclasses import dataclass

RELEASES_URL = "https://github.com/JasonFang0109c/NeoJiYuTrainer/releases"
HELP_WARNING = "以下命令仅供调试使用，部分可能存在危险"


@dataclass(frozen=True)
class DebugCommand:
    """一条调试命令的展示信息。"""

    name: str
    usage: str
    help: str
    danger: bool = False


# 顺序与上游调试帮助一致；ssss/sssr 明确不提供，故不在此表。
COMMANDS = (
    DebugCommand("killst", "", "结束极域电子教室", True),
    DebugCommand("rerunst", "", "重新运行极域电子教室"),
    DebugCommand("kill", "<pid> [force|kernel]", "结束指定 pid 的进程", True),
    DebugCommand("findps", "<processName>", "查找指定名称的进程 pid"),
    DebugCommand("ss", "", "通知极域病毒端强制爆破", True),
    DebugCommand("sss", "", "立即关机", True),
    DebugCommand("ssr", "", "立即重启", True),
    DebugCommand("sst", "<second> | -c", "定时在指定秒后关机，-c 取消", True),
    DebugCommand("ckend", "", "分离本程序与极域（卸载注入端）", True),
    DebugCommand("ukt", "", "解锁被极域锁定的键盘与鼠标"),
    DebugCommand("whereisi", "", "显示当前程序目录"),
    DebugCommand("version", "", "显示当前程序版本"),
    DebugCommand("testupdate", "", "打开项目 Releases 页面"),
    DebugCommand("crash", "", "写入一份调试崩溃报告", True),
    DebugCommand("exit", "", "退出程序", True),
    DebugCommand("hide", "", "隐藏主界面"),
    DebugCommand("jypasswd", "", "破解极域电子教室密码"),
    DebugCommand("unloaddrv", "", "停止并卸载本软件驱动", True),
    DebugCommand("floaddrv", "", "安装并加载本软件驱动", True),
    DebugCommand("fuljydrv", "", "停止并删除极域保护驱动 TDFileFilter", True),
    DebugCommand("unload-netfilter", "", "停止并删除极域网络驱动 TDNetFilter", True),
    DebugCommand("uj", "", "爆破并强制卸载注入端", True),
    DebugCommand("attack", "", "打开重放攻击页"),
    DebugCommand("config", "", "打开设置页"),
    DebugCommand("help", "", "列出全部调试命令"),
)

COMMAND_BY_NAME = {command.name: command for command in COMMANDS}

DANGEROUS_COMMANDS = frozenset(command.name for command in COMMANDS if command.danger)
