# SPDX-License-Identifier: MIT
"""装配各功能分组子命令。"""

import argparse

from NeoJiYuTrainer.Features.Classroom import Cli as classroom_cli
from NeoJiYuTrainer.Features.Command import Cli as command_cli
from NeoJiYuTrainer.Features.Debug import Cli as debug_cli
from NeoJiYuTrainer.Features.Device import Cli as device_cli
from NeoJiYuTrainer.Features.Files import Cli as files_cli
from NeoJiYuTrainer.Features.Logs import Cli as logs_cli
from NeoJiYuTrainer.Features.Message import Cli as message_cli
from NeoJiYuTrainer.Features.Names import Cli as names_cli
from NeoJiYuTrainer.Features.Scan import Cli as scan_cli
from NeoJiYuTrainer.Features.Settings import Cli as settings_cli
from NeoJiYuTrainer.Features.Shell import Cli as shell_cli
from NeoJiYuTrainer.Features.Student import Cli as student_cli
from NeoJiYuTrainer.Shared.Version import runtime_version

# 与图形界面侧边栏的分组一一对应。
GROUPS = {
    "classroom": "课堂助手",
    "remote": "重放攻击",
    "names": "设备备注",
    "logs": "运行日志",
    "settings": "设置",
    "debug": "调试",
}

# 每个分组下的子命令，同样对应图形界面的页面。
COMMANDS = {
    "classroom": {
        "student": "启停学生端",
        "guard": "课堂防护",
        "window": "课堂窗口",
        "password": "破解极域的密码",
    },
    "remote": {
        "message": "文本消息",
        "file": "文件传送",
        "device": "设备操作",
        "command": "远程命令",
        "shell": "反弹终端",
        "scan": "局域网扫描",
    },
    "names": {
        "list": "列出设备备注",
        "add": "新增设备备注",
        "update": "修改设备备注",
        "remove": "删除设备备注",
        "resolve": "解析备注名",
    },
    "logs": {
        "tail": "查看运行日志",
        "export": "导出运行日志",
        "clear": "清空运行日志",
        "delete": "按条件删除运行日志",
    },
    "settings": {
        "show": "查看设置",
        "set": "修改设置",
        "appearance": "修改外观与窗口行为",
        "hotkey": "修改全局快捷键",
        "log-level": "修改运行日志等级",
        "driver": "安装、停止驱动或内核强杀",
        "clear-data": "删除本地 Data 数据目录",
        "uninstall": "停止防护与驱动并删除 EXE",
    },
    "debug": {
        "help": "列出调试命令",
        "killst": "结束学生端",
        "rerunst": "重新运行学生端",
        "kill": "结束指定进程",
        "findps": "按名称查找进程",
        "ss": "通知注入端爆破",
        "sss": "立即关机",
        "ssr": "立即重启",
        "sst": "定时关机或取消",
        "ckend": "卸载注入端",
        "ukt": "解锁被锁定的键盘与鼠标",
        "unloaddrv": "卸载本软件驱动",
        "floaddrv": "加载本软件驱动",
        "fuljydrv": "卸载极域保护驱动",
        "unload-netfilter": "卸载极域网络驱动",
        "uj": "爆破并强制卸载注入端",
        "jypasswd": "读取极域密码",
        "attack": "打开重放攻击页",
        "config": "打开设置页",
        "version": "显示版本",
        "whereisi": "显示程序目录",
        "testupdate": "打开 Releases 页面",
        "crash": "写入调试崩溃报告",
        "hide": "隐藏主界面",
        "exit": "退出程序",
    },
}


def _base_defaults():
    """子命令共用的属性默认值。

    统一提供分发逻辑所需的字段，避免每个功能命令重复补默认值。

    Returns:
        dict: 属性名到默认值的映射。
    """
    return {
        "ip": None,
        "p": 4705,
        "msg": None,
        "msg_file": None,
        "file": None,
        "c": None,
        "l": 1,
        "t": 22,
        "e": None,
        "shell": False,
        "file_ip": None,
        "file_timeout": 120,
        "endstudent": False,
        "start_student": False,
        "student_exe": None,
        "student_path": False,
        "pid": None,
        "list": False,
        "no_guardian": False,
        "json": False,
        "flags": None,
        "force_knock": False,
        "name": None,
        "address": None,
        "original_name": None,
        "source": "runtime",
        "level": None,
        "category": None,
        "limit": 50,
        "key": None,
        "value": None,
        "yes": False,
    }


def build_group_parser():
    """创建分类子命令解析器。

    Returns:
        argparse.ArgumentParser: 形如 ``remote message -ip ...`` 的解析器。
    """
    parser = argparse.ArgumentParser(
        prog="NeoJiYuTrainer",
        description="NeoJiYuTrainer：对抗极域电子教室的课堂工具，命令按图形界面的分组组织",
        epilog="分组：classroom 课堂助手、remote 重放攻击、names 设备备注、"
        "logs 运行日志、settings 设置、debug 调试。每条子命令对应图形界面里的一个页面，"
        "例如 remote message 对应“文本消息”。",
    )
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version=runtime_version(),
        help="显示版本号并退出",
    )
    groups = parser.add_subparsers(
        title="分组", dest="group", metavar="分组", required=True
    )

    classroom = groups.add_parser("classroom", help="课堂助手")
    classroom_commands = classroom.add_subparsers(
        title="子命令", dest="command", metavar="子命令", required=True
    )
    student_cli.register(classroom_commands, _base_defaults())
    classroom_cli.register(classroom_commands, _base_defaults())

    remote = groups.add_parser("remote", help="重放攻击")
    remote_commands = remote.add_subparsers(
        title="子命令", dest="command", metavar="子命令", required=True
    )
    message_cli.register(remote_commands, _base_defaults())
    files_cli.register(remote_commands, _base_defaults())
    device_cli.register(remote_commands, _base_defaults())
    command_cli.register(remote_commands, _base_defaults())
    shell_cli.register(remote_commands, _base_defaults())
    scan_cli.register(remote_commands, _base_defaults())

    names = groups.add_parser("names", help="设备备注")
    names_commands = names.add_subparsers(
        title="子命令", dest="command", metavar="子命令", required=True
    )
    names_cli.register(names_commands, _base_defaults())

    logs = groups.add_parser("logs", help="运行日志")
    logs_commands = logs.add_subparsers(
        title="子命令", dest="command", metavar="子命令", required=True
    )
    logs_cli.register(logs_commands, _base_defaults())

    settings = groups.add_parser("settings", help="设置")
    settings_commands = settings.add_subparsers(
        title="子命令", dest="command", metavar="子命令", required=True
    )
    settings_cli.register(settings_commands, _base_defaults())

    debug = groups.add_parser("debug", help="调试")
    debug_commands = debug.add_subparsers(
        title="子命令", dest="command", metavar="子命令", required=True
    )
    debug_cli.register(debug_commands, _base_defaults())

    return parser
