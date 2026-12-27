# SPDX-License-Identifier: MIT
"""命令行 Rich 输出：Typer 风格帮助面板、错误面板与常用终端辅助。

本模块只依赖标准库与 ``rich``，不导入 Qt 或界面模块，供命令行启动与各
功能子命令共用。输出到重定向或管道时自动去掉颜色与动画，并改用 ASCII
边框，避免旧代码页下出现乱码；UTF-8 交互终端保留颜色、圆角边框与进度条，
非 UTF 终端退回 ASCII 边框并关闭进度动画。
"""

from __future__ import annotations

import argparse
import io
import json
import os
import sys
from contextlib import contextmanager, suppress
from dataclasses import dataclass

from rich import box
from rich.console import Console, Group, RenderableType
from rich.panel import Panel
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TextColumn,
)
from rich.table import Table
from rich.text import Text
from rich.theme import Theme

# 与界面默认橙色主题色一致；重定向时由 Rich 自动剥离样式，不影响纯文本内容。
CLI_ACCENT = "#f98524"

CLI_THEME = Theme(
    {
        "cli.title": "bold " + CLI_ACCENT,
        "cli.usage": "bold " + CLI_ACCENT,
        "cli.command": "bold " + CLI_ACCENT,
        "cli.option": "bold " + CLI_ACCENT,
        "cli.info": CLI_ACCENT,
        "cli.success": "bold green",
        "cli.warning": "bold yellow",
        "cli.error": "bold red",
        "cli.muted": "dim",
        "cli.panel.border": CLI_ACCENT,
        "cli.panel.title": "bold " + CLI_ACCENT,
        "cli.table.header": "bold " + CLI_ACCENT,
        "cli.table.border": CLI_ACCENT,
        "cli.log.debug": "dim",
        "cli.log.info": CLI_ACCENT,
        "cli.log.warning": "yellow",
        "cli.log.error": "bold red",
        "cli.log.category": CLI_ACCENT,
        "cli.log.detail": "dim",
        "progress.description": "bold",
        "progress.spinner": CLI_ACCENT,
        "bar.back": "grey35",
        "bar.complete": CLI_ACCENT,
        "bar.finished": "green",
        "bar.pulse": CLI_ACCENT,
    }
)

_LEVEL_STYLES = {
    "DEBUG": "cli.log.debug",
    "INFO": "cli.log.info",
    "WARNING": "cli.log.warning",
    "ERROR": "cli.log.error",
}

_PANEL_STYLES = {
    "info": "cli.panel.border",
    "success": "cli.success",
    "warning": "cli.warning",
    "error": "cli.error",
}


def _stream_isatty(stream):
    """判断输出流是否连着交互终端；异常一律按非终端处理。"""
    isatty = getattr(stream, "isatty", None)
    if isatty is None:
        return False
    try:
        return bool(isatty())
    except OSError, ValueError:
        return False


def is_terminal(file=None, *, stderr=False):
    """判断输出目标是否为交互终端。

    Args:
        file: 输出流；None 表示按 ``stderr`` 选择标准输出或标准错误。
        stderr: ``file`` 为 None 时是否检查标准错误。

    Returns:
        bool: 连着终端返回 True。
    """
    if file is None:
        file = sys.stderr if stderr else sys.stdout
    return _stream_isatty(file)


def _encoding_name(console):
    """取控制台输出流的编码名（小写、去掉分隔符）。"""
    encoding = getattr(console.file, "encoding", None) or getattr(
        console, "encoding", ""
    )
    return str(encoding).strip().lower().replace("-", "").replace("_", "")


def _is_utf8_console(console):
    """判断控制台输出流是否使用 UTF-8 编码。"""
    return _encoding_name(console).startswith("utf")


def supports_rich_progress(console):
    """判断是否适合显示 Rich 进度条。

    进度条使用方块与半块字符，盲文 Spinner 在 GBK 等代码页下无法编码；
    非 UTF 终端或旧式 Windows 控制台退回逐行进度文本。
    """
    return bool(
        console.is_terminal and not console.legacy_windows and _is_utf8_console(console)
    )


class CliConsole(Console):
    """命令行专用控制台：管道提前关闭时静默停止输出，不抛 SystemExit。"""

    def on_broken_pipe(self):
        """下游关闭管道时丢弃后续输出，让 argparse 保持正常退出码。"""
        self.quiet = True


def _color_disabled():
    """按 NO_COLOR 与 dumb 终端约定判断是否关闭所有终端样式。"""
    if os.environ.get("NO_COLOR", "") != "":
        return True
    return os.environ.get("TERM", "").strip().lower() in ("dumb", "unknown")


def make_console(file=None, *, stderr=False, force_terminal=None, width=None):
    """创建适合命令行输出的 Rich Console。

    非终端目标强制关闭控制码，即使环境设置 ``FORCE_COLOR`` 也不会把 ANSI
    序列写进管道或文件；``NO_COLOR`` 或 dumb 终端会关闭全部样式与动画。

    Args:
        file: 输出流；None 表示按 ``stderr`` 选择标准输出或标准错误。
        stderr: ``file`` 为 None 时是否输出到标准错误。
        force_terminal: 强制指定终端能力，测试或特殊输出流使用。
        width: 固定渲染宽度，None 表示自动检测。

    Returns:
        Console: 已套用命令行主题的 Rich 控制台。
    """
    if file is None:
        file = sys.stderr if stderr else sys.stdout
    if force_terminal is None:
        force_terminal = _stream_isatty(file)
    if _color_disabled():
        force_terminal = False
    if width is None and not force_terminal:
        # 重定向到文件或管道时固定宽度，避免跟随宿主终端或 COLUMNS 抖动。
        width = 80
    return CliConsole(
        file=file,
        force_terminal=force_terminal,
        color_system="auto" if force_terminal else None,
        width=width,
        theme=CLI_THEME,
        highlight=False,
        markup=False,
        emoji=False,
        soft_wrap=False,
    )


def panel_box(console):
    """按目标能力选择边框样式：交互终端用圆角，其余退回 ASCII。"""
    if console.is_terminal and not console.legacy_windows:
        return box.ROUNDED
    return box.ASCII


def log_level_style(level):
    """返回日志等级对应的主题样式名，未知等级使用普通文本。"""
    return _LEVEL_STYLES.get(str(level).upper(), "")


def print_line(text, *, style=None, console=None, file=None, stderr=False):
    """输出一行文本，不自动换行；重定向时去掉颜色等终端样式。

    Args:
        text: 字符串或已组好样式的 ``Text``。
        style: 字符串文本使用的主题样式。
        console: 可选的 Console；None 时按 ``file``/``stderr`` 创建。
        file: 输出流。
        stderr: 输出到标准错误。
    """
    console = console or make_console(file=file, stderr=stderr)
    renderable = text if isinstance(text, Text) else Text(str(text), style=style)
    console.print(renderable, soft_wrap=True)


def print_title(title, *, console=None, file=None, stderr=False):
    """输出标题文本。"""
    print_line(title, style="cli.title", console=console, file=file, stderr=stderr)


def print_json(data, *, file=None, stderr=False):
    """按统一格式输出 JSON 数据。"""
    target = file if file is not None else (sys.stderr if stderr else sys.stdout)
    print(json.dumps(data, ensure_ascii=False, indent=2, default=str), file=target)


def _print_marked(prefix, message, style, *, console=None, file=None, stderr=False):
    """输出带彩色标签的一行提示；非终端下与 ``标签 内容`` 完全一致。"""
    line = Text()
    line.append(str(prefix), style=style)
    if message is not None and str(message) != "":
        line.append(" ")
        line.append(str(message))
    print_line(line, console=console, file=file, stderr=stderr)


def print_success(message, *, prefix="[成功]", console=None, file=None, stderr=False):
    """输出成功提示行。"""
    _print_marked(
        prefix, message, "cli.success", console=console, file=file, stderr=stderr
    )


def print_warning(message, *, prefix="[警告]", console=None, file=None, stderr=False):
    """输出警告提示行。"""
    _print_marked(
        prefix, message, "cli.warning", console=console, file=file, stderr=stderr
    )


def print_error(message, *, prefix="[错误]", console=None, file=None, stderr=False):
    """输出错误提示行；默认仍写标准输出，由调用方决定是否写标准错误。"""
    _print_marked(
        prefix, message, "cli.error", console=console, file=file, stderr=stderr
    )


def print_panel(
    message,
    *,
    title=None,
    kind="info",
    console=None,
    file=None,
    stderr=False,
):
    """把文本或 Rich 可渲染对象放进带边框的面板输出。

    Args:
        message: 字符串或 Rich 可渲染对象。
        title: 可选面板标题。
        kind: ``info``、``success``、``warning`` 或 ``error``。
        console: 可选的 Console。
        file: 输出流。
        stderr: 输出到标准错误。
    """
    console = console or make_console(file=file, stderr=stderr)
    border_style = _PANEL_STYLES.get(kind, _PANEL_STYLES["info"])
    body = message if isinstance(message, RenderableType) else Text(str(message))
    panel = Panel(
        body,
        title=Text(title, style="cli.panel.title") if title else None,
        title_align="left",
        box=panel_box(console),
        border_style=border_style,
        padding=(0, 1),
        expand=True,
    )
    console.print(panel)


def print_table(
    columns,
    rows,
    *,
    title=None,
    show_header=True,
    console=None,
    file=None,
    stderr=False,
):
    """以表格（可选面板标题）输出数据，自动按中文显示宽度对齐。

    Args:
        columns: 列标题序列。
        rows: 每行的单元格序列，单元格可为字符串或 ``Text``。
        title: 可选面板标题；给出时把表格包在标题面板中。
        show_header: 是否显示表头。
        console: 可选的 Console。
        file: 输出流。
        stderr: 输出到标准错误。

    Returns:
        Table: 已填充的 Rich 表格对象。
    """
    console = console or make_console(file=file, stderr=stderr)
    table = Table(
        box=None if title else panel_box(console),
        show_header=show_header,
        header_style="cli.table.header",
        border_style="cli.table.border",
        expand=True,
        pad_edge=False,
        padding=(0, 1),
    )
    columns = list(columns)
    # 窄终端给非末列设上限，避免长键名把值列挤没；正常宽度保持单行对齐。
    first_max = None
    if len(columns) > 1 and console.width < 72:
        first_max = max(8, console.width - 4 - 16)
    for index, column in enumerate(columns):
        is_last = index == len(columns) - 1
        table.add_column(
            column if isinstance(column, Text) else Text(str(column)),
            ratio=1 if is_last else None,
            overflow="fold",
            max_width=None if is_last else first_max,
        )
    for row in rows:
        table.add_row(
            *(
                cell if isinstance(cell, RenderableType) else Text(str(cell))
                for cell in row
            )
        )
    if title:
        renderable = Panel(
            table,
            title=Text(str(title), style="cli.panel.title"),
            title_align="left",
            box=panel_box(console),
            border_style="cli.table.border",
            padding=(0, 1),
            expand=True,
        )
    else:
        renderable = table
    console.print(renderable)
    return table


@contextmanager
def status_progress(description="处理中", *, console=None, file=None, stderr=False):
    """提供交互终端下的状态进度条；非终端自动禁用动画。

    Yields:
        Callable[[int, int | None], None]: 更新回调，参数为已完成数量与总数。
    """
    console = console or make_console(file=file, stderr=stderr)
    spinner = "dots" if _is_utf8_console(console) else "line"
    progress = Progress(
        SpinnerColumn(spinner),
        TextColumn("{task.description}", style="progress.description", markup=False),
        BarColumn(bar_width=None),
        MofNCompleteColumn(),
        console=console,
        # 真终端可以清理临时进度；强制终端的文件流应保留渲染结果，便于
        # 测试和特殊输出目标检查实际内容。
        transient=_stream_isatty(console.file),
        disable=not supports_rich_progress(console),
        refresh_per_second=10,
    )

    def update(done, total=None):
        progress.update(task, completed=done, total=total)

    with progress:
        task = progress.add_task(description, total=None)
        yield update


@dataclass(frozen=True)
class CliMeta:
    """Typer 风格的帮助元数据：标题、描述、示例与面板标题覆盖。"""

    title: str | None = None
    description: str | None = None
    examples: tuple[str, ...] = ()
    notes: str | None = None
    argument_panel: str | None = None
    option_panel: str | None = None
    command_panel: str | None = None
    examples_panel: str = "示例"
    notes_panel: str = "说明"


def _normalize_examples(examples):
    """把示例参数统一成字符串元组。"""
    if examples is None:
        return ()
    if isinstance(examples, str):
        return (examples,)
    return tuple(str(item) for item in examples)


def _build_meta(
    *,
    title=None,
    description=None,
    examples=None,
    notes=None,
    argument_panel=None,
    option_panel=None,
    command_panel=None,
    examples_panel="示例",
    notes_panel="说明",
):
    return CliMeta(
        title=title,
        description=description,
        examples=_normalize_examples(examples),
        notes=notes,
        argument_panel=argument_panel,
        option_panel=option_panel,
        command_panel=command_panel,
        examples_panel=examples_panel,
        notes_panel=notes_panel,
    )


def _apply_meta(parser, meta):
    """把元数据合并到解析器并同步描述，返回解析器。"""
    existing = getattr(parser, "_cli_meta", None)
    if existing is not None:
        meta = CliMeta(
            title=meta.title if meta.title is not None else existing.title,
            description=(
                meta.description
                if meta.description is not None
                else existing.description
            ),
            examples=(existing.examples + meta.examples)
            if meta.examples
            else existing.examples,
            notes=meta.notes if meta.notes is not None else existing.notes,
            argument_panel=(
                meta.argument_panel
                if meta.argument_panel is not None
                else existing.argument_panel
            ),
            option_panel=(
                meta.option_panel
                if meta.option_panel is not None
                else existing.option_panel
            ),
            command_panel=(
                meta.command_panel
                if meta.command_panel is not None
                else existing.command_panel
            ),
            examples_panel=meta.examples_panel or existing.examples_panel,
            notes_panel=meta.notes_panel or existing.notes_panel,
        )
    parser._cli_meta = meta
    if meta.description is not None:
        parser.description = meta.description
    return parser


def cli_meta(
    parser,
    *,
    title=None,
    description=None,
    examples=None,
    notes=None,
    argument_panel=None,
    option_panel=None,
    command_panel=None,
    examples_panel="示例",
    notes_panel="说明",
):
    """给解析器声明 Typer 风格的标题、描述、示例与面板标题。

    Args:
        parser: 目标解析器。
        title: 帮助顶部可选标题。
        description: 帮助描述；会同步到 ``parser.description``。
        examples: 一个示例或示例序列，显示在示例面板。
        notes: 补充说明，显示在说明面板。
        argument_panel: 位置参数面板标题，默认“参数”。
        option_panel: 选项面板标题，默认“选项”。
        command_panel: 子命令面板标题，默认沿用分组标题或“命令”。
        examples_panel: 示例面板标题，默认“示例”。
        notes_panel: 说明面板标题，默认“说明”。

    Returns:
        argparse.ArgumentParser: 同一个解析器，便于链式调用。
    """
    meta = _build_meta(
        title=title,
        description=description,
        examples=examples,
        notes=notes,
        argument_panel=argument_panel,
        option_panel=option_panel,
        command_panel=command_panel,
        examples_panel=examples_panel,
        notes_panel=notes_panel,
    )
    return _apply_meta(parser, meta)


def cli_command(
    *,
    title=None,
    description=None,
    examples=None,
    notes=None,
    argument_panel=None,
    option_panel=None,
    command_panel=None,
    examples_panel="示例",
    notes_panel="说明",
):
    """装饰命令处理函数，把帮助元数据挂在函数上供注册时应用。

    Returns:
        Callable: 装饰器，原函数不变，仅附带 ``__cli_meta__`` 元数据。
    """
    meta = _build_meta(
        title=title,
        description=description,
        examples=examples,
        notes=notes,
        argument_panel=argument_panel,
        option_panel=option_panel,
        command_panel=command_panel,
        examples_panel=examples_panel,
        notes_panel=notes_panel,
    )

    def decorator(function):
        function.__cli_meta__ = meta
        return function

    return decorator


def apply_cli_meta(parser, function):
    """把 ``@cli_command`` 声明的元数据应用到命令解析器。"""
    meta = getattr(function, "__cli_meta__", None)
    if meta is not None:
        _apply_meta(parser, meta)
    return parser


def _metavar_value(action, default_metavar):
    """按 argparse 的规则取选项或位置参数的占位文本。"""
    if action.metavar is not None:
        if isinstance(action.metavar, tuple):
            return " ".join(str(item) for item in action.metavar)
        return str(action.metavar)
    if action.choices is not None:
        return "{%s}" % ",".join(str(choice) for choice in action.choices)
    return str(default_metavar)


def _format_args(action, default_metavar):
    """把参数的 nargs 格式化成用法展示文本。"""
    metavar = _metavar_value(action, default_metavar)
    if isinstance(action.metavar, tuple):
        return metavar
    nargs = action.nargs
    if nargs is None:
        return metavar
    if nargs == argparse.OPTIONAL:
        return "[%s]" % metavar
    if nargs == argparse.ZERO_OR_MORE:
        return "[%s ...]" % metavar
    if nargs == argparse.ONE_OR_MORE:
        return "%s [%s ...]" % (metavar, metavar)
    if nargs == argparse.REMAINDER:
        return "..."
    if nargs == argparse.PARSER:
        return "%s ..." % metavar
    if nargs == argparse.SUPPRESS:
        return ""
    return " ".join([metavar] * int(nargs))


def _option_spec(action):
    """生成选项在帮助面板中的声明文本，例如 ``-p, --port PORT``。"""
    arguments = _format_args(action, action.dest.upper())
    spec = ", ".join(action.option_strings)
    return "%s %s" % (spec, arguments) if arguments else spec


def _positional_spec(action):
    """生成位置参数在帮助面板中的声明文本。"""
    return _format_args(action, action.dest)


class CliSubParsersAction(argparse._SubParsersAction):
    """记录子命令的简短帮助与别名，供父级和子级帮助面板复用。"""

    def add_parser(self, name, **kwargs):
        """创建子解析器并保存 listing 帮助与别名。"""
        help_text = kwargs.get("help")
        aliases = tuple(kwargs.pop("aliases", ()) or ())
        kwargs["aliases"] = aliases
        parser = super().add_parser(name, **kwargs)
        parser._cli_listing_help = help_text
        parser._cli_aliases = aliases
        return parser


def _command_entries(action):
    """按注册顺序整理子命令名称、别名与说明，跳过 SUPPRESS 项。"""
    entries = []
    seen_parsers = set()
    seen_names = set()
    for pseudo in getattr(action, "_choices_actions", ()):
        parser = action.choices.get(pseudo.dest)
        seen_names.add(pseudo.dest)
        if parser is not None:
            seen_parsers.add(id(parser))
        if pseudo.help is argparse.SUPPRESS:
            continue
        entries.append((pseudo.metavar or pseudo.dest, pseudo.help or ""))
    for name, parser in action.choices.items():
        if name in seen_names or id(parser) in seen_parsers:
            continue
        seen_names.add(name)
        seen_parsers.add(id(parser))
        if getattr(parser, "_cli_listing_help", None) is argparse.SUPPRESS:
            continue
        help_text = getattr(parser, "_cli_listing_help", None)
        if not help_text:
            meta = getattr(parser, "_cli_meta", None)
            if meta and meta.description:
                help_text = meta.description
            else:
                help_text = parser.description or ""
        aliases = getattr(parser, "_cli_aliases", ())
        display = "%s (%s)" % (name, ", ".join(aliases)) if aliases else name
        entries.append((display, str(help_text or "")))
    return entries


def _help_panel(console, title, rows, *, spec_style):
    """把两列帮助行渲染成 Typer 风格的标题面板。"""
    if console.width < 56:
        # 窄终端改用单列流式排版，避免选项名被折成碎片或挤掉说明列。
        body = Text()
        for index, (spec, help_text) in enumerate(rows):
            if index:
                body.append("\n")
            spec_text = (
                spec.copy()
                if isinstance(spec, Text)
                else Text(str(spec), style=spec_style)
            )
            help_renderable = (
                help_text if isinstance(help_text, Text) else Text(str(help_text))
            )
            body.append_text(spec_text)
            if help_renderable.plain:
                body.append("  ")
                body.append_text(help_renderable)
        content: RenderableType = body
    else:
        table = Table(
            box=None,
            show_header=False,
            expand=True,
            pad_edge=False,
            padding=(0, 1),
        )
        spec_width = max(12, min(38, console.width - 24))
        table.add_column(overflow="fold", max_width=spec_width)
        table.add_column(ratio=1, overflow="fold")
        for spec, help_text in rows:
            spec_renderable = (
                spec
                if isinstance(spec, RenderableType)
                else Text(spec, style=spec_style)
            )
            help_renderable = (
                help_text
                if isinstance(help_text, RenderableType)
                else Text(str(help_text))
            )
            table.add_row(spec_renderable, help_renderable)
        content = table
    return Panel(
        content,
        title=Text(title, style="cli.panel.title"),
        title_align="left",
        box=panel_box(console),
        border_style="cli.panel.border",
        padding=(0, 1),
        expand=True,
    )


def _text_panel(console, title, content):
    """把一段文本渲染成标题面板。"""
    return Panel(
        Text(str(content)),
        title=Text(title, style="cli.panel.title"),
        title_align="left",
        box=panel_box(console),
        border_style="cli.panel.border",
        padding=(0, 1),
        expand=True,
    )


def _epilog_panel(console, epilog, meta):
    """把 epilog 渲染成示例或说明面板。"""
    text = str(epilog).strip()
    if text.startswith("示例：") or text.startswith("示例:"):
        text = text[3:].lstrip()
    title = (
        meta.examples_panel
        if str(epilog).strip().startswith("示例")
        else meta.notes_panel
    )
    return _text_panel(console, title, text)


class CliParser(argparse.ArgumentParser):
    """Typer 风格的 argparse 解析器：帮助与错误改用 Rich 面板输出。

    解析行为、Namespace 字段、退出码与 ``_subparsers`` 等内部结构保持与
    ``argparse.ArgumentParser`` 一致，只替换帮助和参数错误的展示。
    """

    def __init__(self, *args, **kwargs):
        add_help = kwargs.pop("add_help", True)
        # 3.14 的 argparse 自带彩色输出，这里由 Rich 统一负责，避免控制码泄漏。
        kwargs.setdefault("color", False)
        super().__init__(*args, add_help=False, **kwargs)
        self.add_help = add_help
        if add_help:
            prefix_chars = kwargs.get("prefix_chars", "-")
            prefix = "-" if "-" in prefix_chars else prefix_chars[0]
            self.add_argument(
                prefix + "h",
                prefix * 2 + "help",
                action="help",
                default=argparse.SUPPRESS,
                help="显示帮助信息并退出",
            )

    def add_subparsers(self, **kwargs):
        """创建子命令解析器，默认沿用 Typer 风格的子解析器类。"""
        kwargs.setdefault("action", CliSubParsersAction)
        kwargs.setdefault("parser_class", type(self))
        title = kwargs.get("title")
        action = super().add_subparsers(**kwargs)
        action._cli_title = title
        return action

    def _cli_usage(self):
        """按 Typer 风格拼出当前解析器的用法文本。"""
        parts = [self.prog]
        options = [
            action
            for action in self._actions
            if action.option_strings and action.help is not argparse.SUPPRESS
        ]
        if options:
            parts.append("[选项]")
        subparsers = next(
            (
                action
                for action in self._actions
                if isinstance(action, argparse._SubParsersAction)
            ),
            None,
        )
        if subparsers is not None:
            command_name = (
                subparsers.metavar
                if isinstance(subparsers.metavar, str) and subparsers.metavar
                else "命令"
            )
            parts.extend((command_name, "[参数]..."))
            return " ".join(parts)
        for action in self._actions:
            if action.option_strings:
                continue
            if action.help is argparse.SUPPRESS or action.dest is argparse.SUPPRESS:
                continue
            if isinstance(action, argparse._SubParsersAction):
                continue
            parts.append(_positional_spec(action))
        return " ".join(parts)

    def _required_actions(self):
        """返回需要标记为必填的 action id 集合。"""
        required = set()
        for action in self._actions:
            if getattr(action, "required", False) or (
                not action.option_strings
                and not isinstance(action, argparse._SubParsersAction)
                and action.help is not argparse.SUPPRESS
                and action.dest is not argparse.SUPPRESS
                and action.nargs
                not in (
                    argparse.OPTIONAL,
                    argparse.ZERO_OR_MORE,
                    argparse.SUPPRESS,
                )
            ):
                required.add(id(action))
        return required

    def _exclusive_group_notes(self):
        """生成互斥组与必选其一的说明文本。"""
        notes = []
        for group in getattr(self, "_mutually_exclusive_groups", ()):
            actions = [
                action
                for action in getattr(group, "_group_actions", ())
                if action.help is not argparse.SUPPRESS
            ]
            if len(actions) < 2:
                continue
            names = []
            for action in actions:
                if action.option_strings:
                    names.append(_option_spec(action))
                else:
                    names.append(_positional_spec(action))
            label = "必选其一" if getattr(group, "required", False) else "互斥"
            notes.append("%s：%s" % (label, " | ".join(names)))
        return notes

    def _help_cell(self, action, required):
        """生成帮助说明单元格，并为必填项附加标记。"""
        help_text = str(action.help or "")
        if id(action) not in required:
            return Text(help_text)
        cell = Text(help_text)
        if help_text:
            cell.append(" ")
        cell.append("（必填）", style="cli.warning")
        return cell

    def _render_help(self, console):
        """把帮助内容渲染到给定 Console。"""
        meta = getattr(self, "_cli_meta", None) or CliMeta()
        if meta.title:
            console.print(Text(meta.title, style="cli.title"))
        usage = Text()
        usage.append("用法：", style="cli.usage")
        usage.append(self._cli_usage(), style="cli.usage")
        console.print(usage)

        description = meta.description if meta.description is not None else None
        if description is None:
            description = self.description
        if description is None:
            listing_help = getattr(self, "_cli_listing_help", None)
            if listing_help is not argparse.SUPPRESS:
                description = listing_help
        if description:
            text = str(description)
            if meta.title:
                for separator in ("：", ":"):
                    prefix = meta.title + separator
                    if text.startswith(prefix):
                        text = text[len(prefix) :].lstrip()
                        break
            description = text
        if description:
            console.print()
            console.print(Text(str(description)))

        arguments = [
            action
            for action in self._actions
            if not action.option_strings
            and not isinstance(action, argparse._SubParsersAction)
            and action.help is not argparse.SUPPRESS
            and action.dest is not argparse.SUPPRESS
        ]
        required = self._required_actions()
        if arguments:
            console.print()
            rows = [
                (_positional_spec(action), self._help_cell(action, required))
                for action in arguments
            ]
            console.print(
                _help_panel(
                    console,
                    meta.argument_panel or "参数",
                    rows,
                    spec_style="cli.option",
                )
            )

        options = [
            action
            for action in self._actions
            if action.option_strings and action.help is not argparse.SUPPRESS
        ]
        if options:
            console.print()
            rows = [
                (_option_spec(action), self._help_cell(action, required))
                for action in options
            ]
            console.print(
                _help_panel(
                    console,
                    meta.option_panel or "选项",
                    rows,
                    spec_style="cli.option",
                )
            )
        for note in self._exclusive_group_notes():
            console.print(Text(note, style="cli.muted"))

        subparsers = next(
            (
                action
                for action in self._actions
                if isinstance(action, argparse._SubParsersAction)
            ),
            None,
        )
        if subparsers is not None:
            entries = _command_entries(subparsers)
            if entries:
                console.print()
                title = (
                    meta.command_panel
                    or getattr(subparsers, "_cli_title", None)
                    or "命令"
                )
                rows = [
                    (Text(name, style="cli.command"), Text(help_text))
                    for name, help_text in entries
                ]
                console.print(
                    _help_panel(console, title, rows, spec_style="cli.command")
                )

        if meta.examples:
            console.print()
            console.print(
                _text_panel(console, meta.examples_panel, "\n".join(meta.examples))
            )
        if self.epilog:
            console.print()
            console.print(_epilog_panel(console, self.epilog, meta))
        if meta.notes:
            console.print()
            console.print(_text_panel(console, meta.notes_panel, meta.notes))

    def format_help(self):
        """返回适合重定向/测试的纯文本帮助（无 ANSI、ASCII 边框、固定宽度）。"""
        buffer = io.StringIO()
        self._render_help(make_console(file=buffer, force_terminal=False, width=80))
        return buffer.getvalue()

    def print_help(self, file=None):
        """向指定流输出 Rich 帮助面板；输出流关闭时静默跳过。"""
        if file is None:
            file = sys.stdout
        with suppress(OSError):
            self._render_help(make_console(file=file))

    def error(self, message):
        """输出 Rich 参数错误面板到标准错误，并以退出码 2 退出。"""
        console = make_console(stderr=True)
        body = Group(
            Text("用法：" + self._cli_usage(), style="cli.usage"),
            Text("错误：" + str(message), style="cli.error"),
            Text("提示：在命令后加 -h 或 --help 查看用法。", style="cli.muted"),
        )
        with suppress(OSError):
            console.print(
                Panel(
                    body,
                    title=Text("参数错误", style="cli.error"),
                    title_align="left",
                    box=panel_box(console),
                    border_style="cli.error",
                    padding=(0, 1),
                    expand=True,
                )
            )
        self.exit(2)
