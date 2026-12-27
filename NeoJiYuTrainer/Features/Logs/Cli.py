# SPDX-License-Identifier: MIT
"""跨来源运行日志命令行：查看、导出、删除与清空。"""

from __future__ import annotations

import json
from collections import deque
from pathlib import Path

from rich.text import Text

from NeoJiYuTrainer.Features.Logs.Data import LOG_HEADER_RE
from NeoJiYuTrainer.Shared import CliUi
from NeoJiYuTrainer.Shared.Logs import Cli as cli_log
from NeoJiYuTrainer.Shared.Logs.Events import record_key, render_text
from NeoJiYuTrainer.Shared.Logs.Files import mutate_group
from NeoJiYuTrainer.Shared.Logs.Levels import LEVELS
from NeoJiYuTrainer.Shared.Logs.Reader import iter_records
from NeoJiYuTrainer.Shared.Paths import portable_log_path

CATEGORY = "运行日志"
SOURCES = ("runtime", "cli", "host", "net", "guard", "fatal", "all")
MUTABLE_SOURCES = ("runtime", "cli", "host", "net", "guard")


def _log_dir():
    """返回当前数据目录下的 Log 文件夹。"""
    return portable_log_path().parent


def _reader_source(source):
    """将面向用户的来源别名转为共享读取器来源名。"""
    return "gui" if source == "runtime" else source


def _records(source, include_backups=False):
    """读取并合并来源日志，读取器负责兼容文本和 JSONL 历史。"""
    records = list(
        iter_records(
            _log_dir(),
            _reader_source(source),
            include_backups=include_backups,
        )
    )
    records.sort(
        key=lambda record: (
            str(record.get("ts", "")),
            str(record.get("source", "")),
            int(record.get("pid") or 0),
            int(record.get("seq") or 0),
        )
    )
    return records


def _matches(record, level=None, category=None, grep=None):
    """按记录字段和完整渲染详情筛选。"""
    if level and record.get("level") != level:
        return False
    if category and record.get("category") != category:
        return False
    if grep:
        text = render_text(record)
        if grep.casefold() not in text.casefold():
            return False
    return True


def _matching_records(
    source, level=None, category=None, grep=None, include_backups=False
):
    """返回满足来源、等级、分类和关键词的日志记录。"""
    return [
        record
        for record in _records(source, include_backups)
        if _matches(record, level, category, grep)
    ]


def _public_record(record):
    """移除读取器附加的内部文件位置字段。"""
    return {key: value for key, value in record.items() if not key.startswith("_")}


def _is_protected_target(target, protected):
    """判断导出目标是否指向任何活动日志或备份，包括硬链接。"""
    target = Path(target)
    target_resolved = target.resolve()
    resolved = set()
    for path in protected:
        try:
            resolved.add(Path(path).resolve())
        except OSError:
            return True
    if target_resolved in resolved:
        return True
    if not target.exists():
        return False
    for path in protected:
        path = Path(path)
        if not path.exists():
            continue
        try:
            if target.samefile(path):
                return True
        except OSError:
            # 无法确认文件身份时拒绝写入，避免误覆盖受保护日志。
            return True
    return False


def _protected_log_paths():
    """返回目录中所有日志及备份，导出不得覆盖其中任何文件。"""
    directory = _log_dir()
    if not directory.is_dir():
        return ()
    return tuple(
        path
        for path in directory.iterdir()
        if path.is_file() and path.suffix.casefold() in {".jsonl", ".log"}
    )


def _legacy_paths(source):
    """返回旧文本格式文件；CLI 不重写没有跨进程锁的旧文件。"""
    directory = _log_dir()
    stems = {
        "runtime": ("Runtime",),
        "cli": ("Cli",),
        "host": ("Host",),
        "net": ("Net",),
        "guard": ("Guard",),
    }.get(source, ())
    if not directory.is_dir():
        return ()
    matches = []
    for path in directory.iterdir():
        if not path.is_file() or path.suffix.casefold() != ".log":
            continue
        if any(
            path.name == "%s.log" % stem or path.name.startswith("%s-" % stem)
            for stem in stems
        ):
            matches.append(path)
    return tuple(matches)


def _format_record(record, output_format="text"):
    """格式化一条记录为可读文本或 JSONL。"""
    if output_format == "jsonl":
        return json.dumps(
            _public_record(record), ensure_ascii=False, separators=(",", ":")
        )
    return render_text(record)


def _print_records(records, console=None):
    """输出合并记录；终端按等级和功能着色，重定向保持纯文本。"""
    console = console or CliUi.make_console()
    for record in records:
        rendered = render_text(record)
        if not console.is_terminal:
            console.file.write(rendered + "\n")
            continue
        text = Text(rendered)
        level = str(record.get("level") or "")
        category = str(record.get("category") or "")
        if level:
            index = rendered.find(level)
            if index >= 0:
                text.stylize(CliUi.log_level_style(level), index, index + len(level))
        if category:
            index = rendered.find(category)
            if index >= 0:
                text.stylize("cli.log.category", index, index + len(category))
        console.print(text, soft_wrap=True)
    if not console.is_terminal:
        console.file.flush()


def _iter_blocks(handle):
    """兼容旧文本日志的多行块解析（主要供迁移和回归测试使用）。"""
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
            block = [line]
    if block:
        yield block


def _print_blocks(blocks, console=None):
    """兼容旧文本块输出，并保留原有测试和文本转储行为。"""
    console = console or CliUi.make_console()
    if not console.is_terminal:
        for block in blocks:
            console.file.write("\n".join(block) + "\n")
        console.file.flush()
        return
    for block in blocks:
        text = Text("\n".join(block))
        if block:
            match = LOG_HEADER_RE.match(block[0])
            if match is not None:
                text.stylize(
                    CliUi.log_level_style(match.group("level")),
                    *match.span("level"),
                )
                text.stylize("cli.log.category", *match.span("category"))
        console.print(text, soft_wrap=True)


def register(commands, defaults):
    """注册跨来源 logs 分组命令。"""
    tail = commands.add_parser("tail", help="查看日志末尾")
    tail.set_defaults(**dict(defaults))
    tail.add_argument("-n", "--lines", dest="limit", type=int, default=50, help="条数")
    tail.add_argument("--source", choices=SOURCES, default="runtime")
    tail.add_argument("--level", choices=LEVELS, help="只显示指定等级")
    tail.add_argument("--category", help="只显示指定功能分类")
    tail.add_argument("--grep", help="关键词过滤（包含详情与异常）")
    tail.add_argument("--include-backups", action="store_true", help="包括轮转备份")

    export = commands.add_parser("export", help="导出日志到文件")
    export.set_defaults(**dict(defaults))
    export.add_argument("--file", required=True, help="导出目标路径")
    export.add_argument("--source", choices=SOURCES, default="runtime")
    export.add_argument("--level", choices=LEVELS, help="只导出指定等级")
    export.add_argument("--category", help="只导出指定功能分类")
    export.add_argument("--grep", help="关键词过滤（包含详情与异常）")
    export.add_argument("--include-backups", action="store_true", help="包括轮转备份")
    export.add_argument("--format", choices=("text", "jsonl"), default="text")

    clear = commands.add_parser("clear", help="清空指定来源的非活动日志")
    clear.set_defaults(**dict(defaults))
    clear.add_argument("--source", choices=MUTABLE_SOURCES, default="runtime")
    clear.add_argument("--yes", action="store_true", help="确认清空，不能撤销")

    delete = commands.add_parser("delete", help="按条件删除指定来源的非活动日志记录")
    delete.set_defaults(**dict(defaults))
    delete.add_argument("--source", choices=MUTABLE_SOURCES, default="runtime")
    delete.add_argument("--level", choices=LEVELS, help="只删除指定等级")
    delete.add_argument("--category", help="只删除指定功能分类")
    delete.add_argument("--grep", help="只删除包含关键词的记录")
    delete.add_argument("--include-backups", action="store_true", help="匹配轮转备份")
    delete.add_argument("--yes", action="store_true", help="确认删除，不能撤销")


def _run_tail(arguments):
    records = _matching_records(
        arguments.source,
        arguments.level,
        arguments.category,
        arguments.grep,
        getattr(arguments, "include_backups", False),
    )
    limit = max(1, int(arguments.limit))
    records = list(deque(records, maxlen=limit))
    if not records:
        print("没有匹配的日志记录")
        return 0
    _print_records(records)
    cli_log.LOG.debug(
        "查看日志",
        CATEGORY,
        "来源：%s；条数：%d；等级：%s；分类：%s；包含备份：%s"
        % (
            arguments.source,
            len(records),
            arguments.level or "全部",
            arguments.category or "全部",
            bool(getattr(arguments, "include_backups", False)),
        ),
        event="logs.tail",
    )
    return 0


def _run_export(arguments):
    records = _matching_records(
        arguments.source,
        arguments.level,
        arguments.category,
        arguments.grep,
        getattr(arguments, "include_backups", False),
    )
    target = Path(arguments.file).expanduser()
    if _is_protected_target(target, _protected_log_paths()):
        cli_log.LOG.warning("导出日志目标受保护", CATEGORY, str(target))
        print("[-] 导出目标不能是源日志或它的备份文件：%s" % target)
        return 1
    target.parent.mkdir(parents=True, exist_ok=True)
    output_format = getattr(arguments, "format", "text")
    payload = "\n".join(_format_record(record, output_format) for record in records)
    try:
        target.write_text(payload + ("\n" if records else ""), encoding="utf-8")
    except OSError as error:
        cli_log.LOG.error(
            "导出日志失败",
            CATEGORY,
            "目标：%s；原因：%s" % (target, error),
            event="logs.export.failed",
            error=error,
        )
        print("[-] 导出日志失败：%s" % error)
        return 1
    print("已导出 %d 条到 %s" % (len(records), target))
    cli_log.LOG.info(
        "导出日志",
        CATEGORY,
        "来源：%s；目标：%s；条数：%d；格式：%s"
        % (arguments.source, target, len(records), output_format),
        event="logs.export.completed",
        attrs={"count": len(records), "format": output_format},
    )
    return 0


def _mutate(source, operation, keys=None):
    """关掉当前 CLI writer 后调用共享锁保护的非活动文件变更。"""
    cli_log.close()
    try:
        return mutate_group(_log_dir(), _reader_source(source), operation, keys=keys)
    finally:
        cli_log.configure(_log_dir(), minimum_level=cli_log.LOG.minimum_level or "INFO")


def _run_clear(arguments):
    if not arguments.yes:
        print("将清空来源日志及其备份：%s" % arguments.source)
        print("正在写入的日志不会被修改；确认请加 --yes")
        return 1
    if arguments.source == "all":
        print("[-] 不能清空全部来源；请指定单一来源")
        return 1
    legacy_paths = _legacy_paths(arguments.source)
    changed, skipped = _mutate(arguments.source, "clear")
    if skipped:
        cli_log.LOG.warning(
            "清空日志跳过活动文件",
            CATEGORY,
            "活动 PID：%s" % ", ".join(map(str, skipped)),
            event="logs.clear.skipped",
        )
    cli_log.LOG.info(
        "清空日志",
        CATEGORY,
        "来源：%s；清理记录：%d；跳过活动进程：%d"
        % (arguments.source, changed, len(skipped)),
        event="logs.clear.completed",
        attrs={"changed": changed, "skipped_groups": len(skipped)},
    )
    print("已清理 %d 条非活动日志记录；跳过 %d 个活动进程" % (changed, len(skipped)))
    if legacy_paths:
        print("旧版文本日志只读保留：%d 个文件" % len(legacy_paths))
    return 0


def _run_delete(arguments):
    if not any((arguments.level, arguments.category, arguments.grep)):
        print("logs delete 至少需要 --level、--category 或 --grep 之一")
        print("要清空来源请使用 logs clear --source SOURCE --yes")
        return 1
    records = _matching_records(
        arguments.source,
        arguments.level,
        arguments.category,
        arguments.grep,
        getattr(arguments, "include_backups", False),
    )
    if not records:
        print("没有匹配的日志记录")
        return 0
    if not arguments.yes:
        print("将删除 %d 条非活动日志记录，此操作不能撤销" % len(records))
        print("确认请加 --yes")
        return 1

    keys = {record_key(record) for record in records}
    legacy_paths = _legacy_paths(arguments.source)
    changed, skipped = _mutate(arguments.source, "remove", keys=keys)
    cli_log.LOG.info(
        "删除日志",
        CATEGORY,
        "来源：%s；删除记录：%d；跳过活动进程：%d"
        % (arguments.source, changed, len(skipped)),
        event="logs.delete.completed",
        attrs={"changed": changed, "skipped_groups": len(skipped)},
    )
    print("已删除 %d 条日志；跳过 %d 个活动进程" % (changed, len(skipped)))
    if legacy_paths:
        print("旧版文本日志只读保留：%d 个文件" % len(legacy_paths))
    return 0


def run_command(arguments):
    """执行日志查看、导出、删除或清空。"""
    if arguments.command == "tail":
        return _run_tail(arguments)
    if arguments.command == "export":
        return _run_export(arguments)
    if arguments.command == "clear":
        return _run_clear(arguments)
    if arguments.command == "delete":
        return _run_delete(arguments)
    print("[-] 未知日志命令：%s" % arguments.command)
    return 2
