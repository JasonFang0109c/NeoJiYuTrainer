"""运行日志命令行：查看末尾与导出，不修改日志。

只读命令对应图形界面“运行日志”页的查看与导出；删除/清空仍留在 GUI，
避免命令行误删用户数据。日志格式与 ``Shared/Logs`` 一致。
"""

from __future__ import annotations

from collections import deque
from pathlib import Path

from NeoJiYuTrainer.Shared.Logs import Cli as cli_log
from NeoJiYuTrainer.Shared.Paths import portable_cli_log_path, portable_log_path

CATEGORY = "运行日志"
LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")


def _log_path(source):
    """返回界面或命令行日志文件路径。"""
    return portable_log_path() if source == "runtime" else portable_cli_log_path()


def _matches(line, level, category, grep):
    """按等级、分类与关键词过滤一行日志。"""
    if level and (" %-7s " % level) not in line:
        return False
    if category and ("[%s]" % category) not in line:
        return False
    return not (grep and grep.casefold() not in line.casefold())


def register(commands, defaults):
    """注册 logs tail/export。"""
    tail = commands.add_parser("tail", help="查看日志末尾")
    tail.set_defaults(**dict(defaults))
    tail.add_argument("-n", "--lines", dest="limit", type=int, default=50, help="行数")
    tail.add_argument("--source", choices=("runtime", "cli"), default="runtime")
    tail.add_argument("--level", choices=LEVELS, help="只显示指定等级")
    tail.add_argument("--category", help="只显示指定功能分类")
    tail.add_argument("--grep", help="关键词过滤")

    export = commands.add_parser("export", help="导出日志到文件")
    export.set_defaults(**dict(defaults))
    export.add_argument("--file", required=True, help="导出目标路径")
    export.add_argument("--source", choices=("runtime", "cli"), default="runtime")
    export.add_argument("--level", choices=LEVELS, help="只导出指定等级")
    export.add_argument("--category", help="只导出指定功能分类")
    export.add_argument("--grep", help="关键词过滤")


def run_command(arguments):
    """执行日志查看或导出。"""
    path = _log_path(arguments.source)
    if not path.is_file():
        print("[-] 日志文件不存在：%s" % path)
        return 1
    limit = max(1, int(arguments.limit)) if arguments.command == "tail" else None
    lines = deque(maxlen=limit)
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if _matches(line, arguments.level, arguments.category, arguments.grep):
                lines.append(line.rstrip("\n"))
    if arguments.command == "tail":
        for line in lines:
            print(line)
        cli_log.LOG.debug(
            "查看日志",
            CATEGORY,
            "文件：%s；行数：%d；等级：%s；分类：%s"
            % (
                path,
                len(lines),
                arguments.level or "全部",
                arguments.category or "全部",
            ),
        )
        return 0
    target = Path(arguments.file).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    print("已导出 %d 行到 %s" % (len(lines), target))
    cli_log.LOG.info("导出日志", CATEGORY, "目标：%s；行数：%d" % (target, len(lines)))
    return 0
