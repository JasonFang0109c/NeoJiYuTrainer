# SPDX-License-Identifier: MIT
"""调试命令行：与图形界面“调试”页共用同一套命令实现。

对齐上游 JiYuTrainer 调试控制台的命令集，只有内核关机/重启
（``ssss`` / ``sssr``）明确不提供。图形界面相关的命令在命令行里会给出
“请在图形界面使用”的提示。
"""

from NeoJiYuTrainer.Features.Debug import Service as debug
from NeoJiYuTrainer.Features.Debug.Data import COMMAND_BY_NAME
from NeoJiYuTrainer.Shared.Logs import Cli as cli_log

CATEGORY = "调试"

SIMPLE_COMMANDS = (
    ("killst", "结束极域电子教室"),
    ("rerunst", "重新运行极域电子教室"),
    ("ss", "通知注入端强制爆破"),
    ("ckend", "分离本程序与极域（撤掉钩子，DLL 映射保留）"),
    ("uj", "爆破并强制卸载注入端"),
    ("ukt", "解锁被极域锁定的键盘与鼠标"),
    ("sss", "立即关机"),
    ("ssr", "立即重启"),
    ("unloaddrv", "停止并卸载本软件驱动"),
    ("floaddrv", "安装并加载本软件驱动"),
    ("fuljydrv", "停止并删除极域保护驱动 TDFileFilter"),
    ("unload-netfilter", "停止并删除极域网络驱动 TDNetFilter"),
    ("attack", "打开重放攻击页（仅图形界面）"),
    ("config", "打开设置页（仅图形界面）"),
    ("version", "显示当前程序版本"),
    ("whereisi", "显示当前程序目录"),
    ("testupdate", "显示项目 Releases 页面地址"),
    ("crash", "写入一份调试崩溃报告"),
    ("hide", "隐藏主界面（仅图形界面）"),
    ("exit", "退出程序"),
)


def register(commands, defaults):
    """注册 debug 分组的全部子命令。"""
    help_parser = commands.add_parser("help", help="列出全部调试命令")
    help_parser.set_defaults(**dict(defaults))
    help_parser.add_argument("topic", nargs="?", help="可选：只查看某条命令")

    kill = commands.add_parser("kill", help="结束指定 pid 的进程")
    kill.set_defaults(**dict(defaults))
    kill.add_argument("pid", type=int, help="目标进程号")
    kill.add_argument("--force", action="store_true", help="失败后改用内核强杀")
    kill.add_argument("--kernel", action="store_true", help="直接走内核驱动强杀")

    findps = commands.add_parser("findps", help="按进程名查找 pid")
    findps.set_defaults(**dict(defaults))
    findps.add_argument("process_name", help="进程名，例如 StudentMain.exe")

    sst = commands.add_parser("sst", help="定时关机或取消")
    sst.set_defaults(**dict(defaults))
    sst.add_argument("seconds", nargs="?", type=int, help="多少秒后关机")
    sst.add_argument("--cancel", action="store_true", help="取消已安排的关机")

    password = commands.add_parser("jypasswd", help="破解极域解锁密码")
    password.set_defaults(**dict(defaults))
    password.add_argument(
        "--force-knock", action="store_true", help="跳过明文，强制按 Knock1 解密"
    )

    for name, description in SIMPLE_COMMANDS:
        parser = commands.add_parser(name, help=description)
        parser.set_defaults(**dict(defaults))


def _command_line(arguments):
    """把 argparse 结果还原成调试服务使用的命令文本。"""
    name = arguments.command
    if name == "kill":
        parts = [name, str(arguments.pid)]
        if arguments.kernel:
            parts.append("kernel")
        elif arguments.force:
            parts.append("force")
        return " ".join(parts)
    if name == "findps":
        return "findps %s" % arguments.process_name
    if name == "sst":
        if arguments.cancel:
            return "sst -c"
        if arguments.seconds is None:
            return "sst"
        return "sst %d" % arguments.seconds
    if name == "jypasswd" and arguments.force_knock:
        return "jypasswd force"
    return name


def run_command(arguments):
    """执行一条调试命令并打印结果。"""
    if arguments.command == "help":
        topic = str(getattr(arguments, "topic", None) or "").strip().casefold()
        cli_log.LOG.debug("查看调试命令帮助", CATEGORY, topic or "全部")
        if topic:
            command = COMMAND_BY_NAME.get(topic)
            if command is None:
                print("未知调试命令：%s" % topic)
                return 1
            usage = ("%s %s" % (command.name, command.usage)).strip()
            print("%-24s %s" % (usage, command.help))
            return 0
        print(debug.help_text())
        return 0
    line = _command_line(arguments)
    result = debug.run_command(line)
    print(result["message"])
    if result.get("ok"):
        cli_log.LOG.info(
            "执行调试命令", CATEGORY, "%s；%s" % (line, result.get("message") or "")
        )
    else:
        cli_log.LOG.warning(
            "执行调试命令失败", CATEGORY, "%s；%s" % (line, result.get("message") or "")
        )
    return 0 if result.get("ok") else 1
