# SPDX-License-Identifier: MIT
"""运行日志命令行：查看、导出、删除与清空日志。

对应图形界面“运行日志”页的查看、导出、删除选中与清空操作。删除和清空是
不可撤销的文件操作，命令行必须显式加 ``--yes`` 才会执行；日志仍按界面与
命令行各自的文件分开处理。
"""

from __future__ import annotations

import sys
from collections import deque
from pathlib import Path

from rich.text import Text

from NeoJiYuTrainer.Features.Logs.Data import LOG_HEADER_RE
from NeoJiYuTrainer.Shared import CliUi
from NeoJiYuTrainer.Shared.Logs import Cli as cli_log
from NeoJiYuTrainer.Shared.Logs.Rotation import backup_paths
from NeoJiYuTrainer.Shared.Paths import portable_cli_log_path, portable_log_path

CATEGORY = "运行日志"
LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")


def _log_path(source):
    """返回界面或命令行日志文件路径。"""
    return portable_log_path() if source == "runtime" else portable_cli_log_path()


def _matches(block, level, category, grep):
    """按等级、分类与关键词过滤一个日志块。

    等级与分类按头部字段精确比较，关键词在整块（含续行与异常堆栈）里
    查找；正文恰好出现“ERROR”之类文字时不会再被误判为对应等级。
    """
    head = block[0] if block else ""
    match = LOG_HEADER_RE.match(head)
    if level and (match is None or match.group("level") != level):
        return False
    if category and (match is None or match.group("category") != category):
        return False
    if grep:
        return grep.casefold() in "\n".join(block).casefold()
    return True


def _iter_blocks(handle):
    """把日志文件切成“头部 + 续行”的块，避免过滤时丢掉多行详情。"""
    block = []
    for raw in handle:
        line = raw.rstrip("\n")
        if LOG_HEADER_RE.match(line):
            if block:
                yield block
            block = [line]
        elif block:
            block.append(line)
        elif line.strip():
            # 旧日志或手工追加的内容没有标准头部，也当成独立块处理。
            block = [line]
    if block:
        yield block


def _matching_blocks(path, level, category, grep):
    """按条件产出匹配的日志块。"""
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        for block in _iter_blocks(handle):
            if _matches(block, level, category, grep):
                yield block


def _write_blocks(path, blocks):
    """把日志块写回文件；保持每条记录之间一个换行。"""
    text = "\n".join("\n".join(block) for block in blocks)
    path.write_text(text + ("\n" if blocks else ""), encoding="utf-8")


def _is_protected_target(target, protected):
    """判断导出目标是否指向源日志或其备份。"""
    target_resolved = target.resolve()
    if target_resolved in {path.resolve() for path in protected}:
        return True
    if not target.exists():
        return False
    for path in protected:
        if not path.exists():
            continue
        try:
            if target.samefile(path):
                return True
        except OSError:
            # 无法确认文件身份时拒绝写入，避免误覆盖受保护日志。
            return True
    return False


def _block_text(block):
    """把一条日志块转成着色文本，字符与顺序保持原样。"""
    text = Text()
    for index, line in enumerate(block):
        if index:
            text.append("\n")
        if index:
            # 续行与异常堆栈保持完整内容，只做弱化着色。
            text.append(line, style="cli.log.detail")
            continue
        match = LOG_HEADER_RE.match(line)
        if match is None:
            text.append(line)
            continue
        spans = [
            (*match.span("level"), CliUi.log_level_style(match.group("level"))),
            (*match.span("category"), "cli.log.category"),
        ]
        spans.sort()
        cursor = 0
        for start, end, style in spans:
            if start > cursor:
                text.append(line[cursor:start])
            if end > start:
                text.append(line[start:end], style=style)
            cursor = max(cursor, end)
        if cursor < len(line):
            text.append(line[cursor:])
    return text


def _print_blocks(blocks, console=None):
    """逐块输出日志；交互终端按等级与分类着色，重定向时原样写出。"""
    console = console or CliUi.make_console()
    if not console.is_terminal:
        stream = console.file
        for block in blocks:
            stream.write("\n".join(block) + "\n")
        stream.flush()
        return
    for block in blocks:
        console.print(_block_text(block), soft_wrap=True)


def register(commands, defaults):
    """注册 logs 分组的全部子命令。"""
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

    clear = commands.add_parser("clear", help="清空日志文件")
    clear.set_defaults(**dict(defaults))
    clear.add_argument("--source", choices=("runtime", "cli"), default="runtime")
    clear.add_argument("--yes", action="store_true", help="确认清空，不能撤销")

    delete = commands.add_parser("delete", help="按条件删除日志记录")
    delete.set_defaults(**dict(defaults))
    delete.add_argument("--source", choices=("runtime", "cli"), default="runtime")
    delete.add_argument("--level", choices=LEVELS, help="只删除指定等级")
    delete.add_argument("--category", help="只删除指定功能分类")
    delete.add_argument("--grep", help="只删除包含关键词的记录")
    delete.add_argument("--yes", action="store_true", help="确认删除，不能撤销")


def _run_tail(path, arguments):
    limit = max(1, int(arguments.limit))
    blocks = deque(
        _matching_blocks(path, arguments.level, arguments.category, arguments.grep),
        maxlen=limit,
    )
    _print_blocks(blocks)
    cli_log.LOG.debug(
        "查看日志",
        CATEGORY,
        "文件：%s；条数：%d；等级：%s；分类：%s"
        % (
            path,
            len(blocks),
            arguments.level or "全部",
            arguments.category or "全部",
        ),
    )
    return 0


def _run_export(path, arguments):
    blocks = list(
        _matching_blocks(path, arguments.level, arguments.category, arguments.grep)
    )
    target = Path(arguments.file).expanduser()
    protected = (path, *backup_paths(path))
    if _is_protected_target(target, protected):
        cli_log.LOG.warning("导出日志目标受保护", CATEGORY, str(target))
        print("[-] 导出目标不能是源日志或它的备份文件：%s" % target)
        return 1
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        _write_blocks(target, blocks)
    except OSError as error:
        cli_log.LOG.error(
            "导出日志失败", CATEGORY, "目标：%s；原因：%s" % (target, error)
        )
        print("[-] 导出日志失败：%s" % error)
        return 1
    print("已导出 %d 条到 %s" % (len(blocks), target))
    cli_log.LOG.info("导出日志", CATEGORY, "目标：%s；条数：%d" % (target, len(blocks)))
    return 0


def _run_clear(path, arguments):
    if not arguments.yes:
        cli_log.LOG.warning("清空日志未确认", CATEGORY, str(path))
        print("将清空日志文件：%s" % path)
        print("此操作不能撤销；确认请加 --yes")
        return 1
    _write_blocks(path, [])
    for backup in backup_paths(path):
        try:
            backup.unlink(missing_ok=True)
        except OSError as error:
            cli_log.LOG.warning(
                "删除日志备份失败", CATEGORY, "%s：%s" % (backup, error)
            )
    cli_log.LOG.info("清空日志", CATEGORY, str(path))
    print("已清空日志文件：%s" % path)
    return 0


def _delete_in_file(path, arguments):
    """按条件删除一个日志文件里的匹配块，返回删除数量。"""
    kept = []
    removed = 0
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        for block in _iter_blocks(handle):
            if _matches(block, arguments.level, arguments.category, arguments.grep):
                removed += 1
            else:
                kept.append(block)
    if not removed:
        return 0
    _write_blocks(path, kept)
    return removed


def _run_delete(path, arguments):
    if not any((arguments.level, arguments.category, arguments.grep)):
        cli_log.LOG.warning(
            "删除日志缺少过滤条件", CATEGORY, "需要 --level/--category/--grep 之一"
        )
        print("logs delete 至少需要 --level、--category 或 --grep 之一")
        print("要清空全部日志请使用 logs clear --yes")
        return 1
    files = [
        candidate for candidate in [path, *backup_paths(path)] if candidate.is_file()
    ]
    if not arguments.yes:
        total = sum(
            sum(
                1
                for _ in _matching_blocks(
                    candidate,
                    arguments.level,
                    arguments.category,
                    arguments.grep,
                )
            )
            for candidate in files
        )
        if not total:
            print("没有匹配的日志记录")
            return 0
        print("将删除 %d 条日志记录，此操作不能撤销" % total)
        print("确认请加 --yes")
        return 1
    removed = sum(_delete_in_file(candidate, arguments) for candidate in files)
    if not removed:
        cli_log.LOG.debug("删除日志未命中记录", CATEGORY, "文件：%s" % path)
        print("没有匹配的日志记录")
        return 0
    cli_log.LOG.info("删除日志", CATEGORY, "文件：%s；条数：%d" % (path, removed))
    print("已删除 %d 条日志记录：%s" % (removed, path))
    return 0


def run_command(arguments):
    """执行日志查看、导出、删除或清空。"""
    path = _log_path(arguments.source)
    if not path.is_file():
        cli_log.LOG.warning("日志文件不存在", CATEGORY, str(path))
        print("[-] 日志文件不存在：%s" % path)
        return 1
    if arguments.command == "tail":
        return _run_tail(path, arguments)
    if arguments.command == "export":
        return _run_export(path, arguments)
    if arguments.command == "clear":
        return _run_clear(path, arguments)
    if arguments.command == "delete":
        return _run_delete(path, arguments)
    cli_log.LOG.warning("未知日志命令", CATEGORY, str(arguments.command))
    print("[-] 未知日志命令：%s" % arguments.command, file=sys.stderr)
    return 1
