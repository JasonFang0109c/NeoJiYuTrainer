# SPDX-License-Identifier: MIT
"""命令行 Rich 帮助面板、错误面板与输出辅助测试。"""

import argparse
import io
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from rich.cells import cell_len
from rich.console import Console

from NeoJiYuTrainer.Shared import CliUi
from NeoJiYuTrainer.Start import Cli as cli
from NeoJiYuTrainer.Start.Parser import build_group_parser


def _group_parser(parser, group):
    """从根解析器取出指定分组解析器。"""
    return parser._subparsers._group_actions[0].choices[group]


def _command_parser(parser, group, command):
    """从根解析器取出指定子命令解析器。"""
    group_parser = _group_parser(parser, group)
    return group_parser._subparsers._group_actions[0].choices[command]


_BOX_CHARS = set("+-|╭╮╰╯│┌┐└┘├┤┬┴┼")


def _panel_lines(text):
    """取出面板边框与内容行，用于检查中文宽度对齐。"""
    return [
        line
        for line in text.splitlines()
        if line and line[0] in _BOX_CHARS and line[-1] in _BOX_CHARS
    ]


class ParserHelpTests(unittest.TestCase):
    def test_root_help_is_typer_panel_without_ansi(self):
        text = build_group_parser().format_help()
        self.assertTrue(text.startswith("用法：NeoJiYuTrainer [选项] 分组 [参数]..."))
        for expected in (
            "NeoJiYuTrainer：对抗极域电子教室的课堂工具",
            "选项",
            "分组",
            "classroom",
            "课堂助手",
            "remote",
            "重放攻击",
            "示例",
            "说明",
            "NeoJiYuTrainer remote scan",
            "显示帮助信息并退出",
        ):
            self.assertIn(expected, text)
        self.assertNotIn("\x1b[", text)
        lines = _panel_lines(text)
        self.assertTrue(lines)
        self.assertEqual(len({cell_len(line) for line in lines}), 1)

    def test_group_help_lists_subcommands_and_examples(self):
        group = _group_parser(build_group_parser(), "remote")
        text = group.format_help()
        for expected in (
            "重放攻击",
            "用法：NeoJiYuTrainer remote [选项] 子命令 [参数]...",
            "子命令",
            "message",
            "文本消息：发送自动分条的文本",
            "scan",
            "示例",
            "NeoJiYuTrainer remote scan --start 192.168.1.1 --end 192.168.1.60",
        ):
            self.assertIn(expected, text)
        self.assertNotIn("\x1b[", text)

    def test_subcommand_help_shows_arguments_options_and_examples(self):
        parser = build_group_parser()
        message = _command_parser(parser, "remote", "message")
        text = message.format_help()
        for expected in (
            "用法：NeoJiYuTrainer remote message [选项]",
            "文本消息：发送自动分条的文本",
            "选项",
            "-msg MSG",
            "--msg-file PATH",
            "-ip ADDRESS",
            "显示帮助信息并退出",
        ):
            self.assertIn(expected, text)
        scan_text = _command_parser(parser, "remote", "scan").format_help()
        self.assertIn("示例", scan_text)
        self.assertIn(
            "NeoJiYuTrainer remote scan --start 192.168.1.1 --end 192.168.1.60",
            scan_text,
        )
        self.assertNotIn("\x1b[", text + scan_text)

    def test_group_help_shows_command_aliases(self):
        classroom = _group_parser(build_group_parser(), "classroom")
        text = classroom.format_help()
        self.assertIn("student (endstudent)", text)

    def test_help_action_writes_panel_to_stdout(self):
        parser = build_group_parser()
        buffer = io.StringIO()
        with (
            redirect_stdout(buffer),
            self.assertRaises(SystemExit) as caught,
        ):
            parser.parse_args(["-h"])
        self.assertEqual(caught.exception.code, 0)
        text = buffer.getvalue()
        self.assertIn("用法：NeoJiYuTrainer", text)
        self.assertNotIn("\x1b[", text)

    def test_error_panel_goes_to_stderr_with_exit_code_two(self):
        parser = build_group_parser()
        stdout = io.StringIO()
        stderr = io.StringIO()
        with (
            redirect_stdout(stdout),
            redirect_stderr(stderr),
            self.assertRaises(SystemExit) as caught,
        ):
            parser.parse_args(["remote"])
        self.assertEqual(caught.exception.code, 2)
        self.assertEqual(stdout.getvalue(), "")
        text = stderr.getvalue()
        self.assertIn("参数错误", text)
        self.assertIn("用法：NeoJiYuTrainer remote [选项] 子命令 [参数]...", text)
        self.assertIn("错误：the following arguments are required: 子命令", text)
        self.assertIn("提示：", text)
        self.assertNotIn("\x1b[", text)

    def test_hidden_suppress_items_are_not_in_help(self):
        parser = CliUi.CliParser(prog="demo", description="演示")
        parser.add_argument("visible_pos", nargs="?", help="可见参数")
        parser.add_argument("--visible", help="可见选项")
        parser.add_argument("--hidden", help=argparse.SUPPRESS)
        parser.add_argument("hidden_pos", nargs="?", help=argparse.SUPPRESS)
        commands = parser.add_subparsers(title="子命令", dest="command")
        commands.add_parser("shown", help="公开命令")
        commands.add_parser("secret", help=argparse.SUPPRESS)
        text = parser.format_help()
        for visible in (
            "visible_pos",
            "--visible",
            "shown",
            "可见参数",
            "可见选项",
            "公开命令",
        ):
            self.assertIn(visible, text)
        for hidden in ("--hidden", "hidden_pos", "secret"):
            self.assertNotIn(hidden, text)

    def test_cli_meta_declares_panels_titles_and_examples(self):
        parser = CliUi.CliParser(prog="demo")
        CliUi.cli_meta(
            parser,
            title="演示命令",
            description="演示描述",
            examples=("demo --flag",),
            notes="补充说明",
            argument_panel="输入",
            option_panel="开关",
            command_panel="子项",
        )
        parser.add_argument("target", nargs="?", help="目标")
        parser.add_argument("--flag", action="store_true", help="打开开关")
        commands = parser.add_subparsers(title="内部标题", dest="command")
        commands.add_parser("run", help="执行")
        self.assertEqual(parser.description, "演示描述")
        text = parser.format_help()
        for expected in (
            "演示命令",
            "用法：demo [选项] 命令 [参数]...",
            "演示描述",
            "输入",
            "target",
            "开关",
            "--flag",
            "子项",
            "run",
            "示例",
            "demo --flag",
            "补充说明",
        ):
            self.assertIn(expected, text)

    def test_cli_command_decorator_applies_metadata(self):
        @CliUi.cli_command(
            title="装饰标题",
            description="装饰描述",
            examples=["demo --flag"],
            notes="装饰说明",
            option_panel="装饰选项",
        )
        def handler(arguments):
            return arguments

        self.assertEqual(handler.__name__, "handler")
        parser = CliUi.CliParser(prog="demo")
        parser.add_argument("--flag", help="开关")
        CliUi.apply_cli_meta(parser, handler)
        text = parser.format_help()
        for expected in (
            "装饰标题",
            "装饰描述",
            "装饰选项",
            "--flag",
            "示例",
            "demo --flag",
            "装饰说明",
        ):
            self.assertIn(expected, text)

    def test_cli_main_help_output_has_no_ansi(self):
        buffer = io.StringIO()
        with redirect_stdout(buffer), self.assertRaises(SystemExit) as caught:
            cli.main(["-h"])
        self.assertEqual(caught.exception.code, 0)
        text = buffer.getvalue()
        self.assertIn("用法：NeoJiYuTrainer", text)
        self.assertNotIn("\x1b[", text)

    def test_required_and_exclusive_options_are_marked_in_help(self):
        parser = build_group_parser()
        message = _command_parser(parser, "remote", "message").format_help()
        self.assertIn("（必填）", message)
        self.assertIn("必选其一", message)
        self.assertIn("-msg MSG", message)
        self.assertIn("--msg-file PATH", message)
        device = _command_parser(parser, "remote", "device").format_help()
        self.assertIn("必选其一", device)
        self.assertIn("--reboot", device)
        self.assertIn("--bluescreen", device)

    def test_help_width_is_stable_when_redirected(self):
        with mock.patch.dict(os.environ, {"COLUMNS": "50"}):
            narrow = build_group_parser().format_help()
        with mock.patch.dict(os.environ, {"COLUMNS": "120"}):
            wide = build_group_parser().format_help()
        self.assertEqual(narrow, wide)
        self.assertEqual(CliUi.make_console(file=io.StringIO()).width, 80)

    def test_narrow_help_keeps_option_help_visible(self):
        parser = _command_parser(build_group_parser(), "settings", "set")
        buffer = io.StringIO()
        console = CliUi.make_console(file=buffer, force_terminal=False, width=40)
        parser._render_help(console)
        compact = buffer.getvalue().replace("\n", "").replace(" ", "")
        self.assertIn("user-self-protect", compact)
        self.assertIn("启用用户态自保护与看门狗", compact)

    def test_help_and_error_survive_closed_pipe(self):
        class _BrokenStream:
            encoding = "utf-8"

            def isatty(self):
                return False

            def write(self, _text):
                raise BrokenPipeError()

            def flush(self):
                pass

        parser = build_group_parser()
        with (
            redirect_stdout(_BrokenStream()),
            self.assertRaises(SystemExit) as caught,
        ):
            parser.parse_args(["-h"])
        self.assertEqual(caught.exception.code, 0)
        with (
            redirect_stderr(_BrokenStream()),
            self.assertRaises(SystemExit) as caught,
        ):
            parser.parse_args(["remote"])
        self.assertEqual(caught.exception.code, 2)

    def test_help_and_error_survive_oserror_stream(self):
        class _ErrorStream:
            encoding = "utf-8"

            def isatty(self):
                return False

            def write(self, _text):
                raise OSError(22, "bad file descriptor")

            def flush(self):
                pass

        parser = build_group_parser()
        with (
            redirect_stdout(_ErrorStream()),
            self.assertRaises(SystemExit) as caught,
        ):
            parser.parse_args(["-h"])
        self.assertEqual(caught.exception.code, 0)
        with (
            redirect_stderr(_ErrorStream()),
            self.assertRaises(SystemExit) as caught,
        ):
            parser.parse_args(["remote"])
        self.assertEqual(caught.exception.code, 2)

    def test_parser_handles_tuple_metavar_alias_generator_and_epilog(self):
        parser = CliUi.CliParser(prog="demo", epilog="示例：demo --pair A B")
        CliUi.cli_meta(parser, notes="补充说明")
        parser.add_argument("--pair", nargs=2, metavar=("A", "B"), help="成对参数")
        commands = parser.add_subparsers(dest="command")
        commands.add_parser(
            "alpha", aliases=(name for name in ("a", "al")), help="阿尔法"
        )
        commands.add_parser("beta", description="贝塔说明")
        text = parser.format_help()
        self.assertIn("--pair A B", text)
        self.assertNotIn("A B A B", text)
        self.assertIn("alpha (a, al)", text)
        self.assertIn("贝塔说明", text)
        self.assertIn("补充说明", text)
        self.assertIn("demo --pair A B", text)
        self.assertEqual(parser.parse_args(["a"]).command, "a")


class OutputHelperTests(unittest.TestCase):
    def test_redirected_helpers_emit_plain_text_without_ansi(self):
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            CliUi.print_title("命令行标题")
            CliUi.print_success("发送完成")
            CliUi.print_warning("端口未响应")
            CliUi.print_error("命令失败")
            CliUi.print_panel("扫描完成", title="结果", kind="success")
            CliUi.print_table(
                ("地址", "物理地址"),
                [("10.0.0.1", "AA-BB-CC-DD-EE-FF")],
                title="在线主机",
            )
        text = buffer.getvalue()
        self.assertIn("命令行标题\n", text)
        self.assertIn("[成功] 发送完成\n", text)
        self.assertIn("[警告] 端口未响应\n", text)
        self.assertIn("[错误] 命令失败\n", text)
        self.assertIn("结果", text)
        self.assertIn("扫描完成", text)
        self.assertIn("在线主机", text)
        self.assertIn("地址", text)
        self.assertIn("AA-BB-CC-DD-EE-FF", text)
        self.assertNotIn("\x1b[", text)
        lines = _panel_lines(text)
        self.assertTrue(lines)
        self.assertEqual(len({cell_len(line) for line in lines}), 1)

    def test_force_color_env_does_not_leak_into_redirected_stream(self):
        buffer = io.StringIO()
        with mock.patch.dict(os.environ, {"FORCE_COLOR": "1"}):
            console = CliUi.make_console(file=buffer)
            CliUi.print_success("完成", console=console)
            CliUi.print_error("失败", console=console)
        text = buffer.getvalue()
        self.assertIn("[成功] 完成", text)
        self.assertIn("[错误] 失败", text)
        self.assertNotIn("\x1b[", text)

    def test_no_color_env_disables_styles_on_terminal(self):
        env = os.environ.copy()
        env.pop("FORCE_COLOR", None)
        env["NO_COLOR"] = "1"
        buffer = io.StringIO()
        with mock.patch.dict(os.environ, env, clear=True):
            console = CliUi.make_console(file=buffer, force_terminal=True, width=80)
            CliUi.print_success("完成", console=console)
            CliUi.print_table(
                ("名称", "地址"),
                [("讲台机", "10.0.0.5")],
                title="设备备注",
                console=console,
            )
        text = buffer.getvalue()
        self.assertIn("[成功] 完成", text)
        self.assertIn("讲台机", text)
        self.assertIn("+- ", text)
        self.assertNotIn("\x1b[", text)

    def test_dumb_terminal_disables_styles(self):
        env = os.environ.copy()
        env.pop("FORCE_COLOR", None)
        env["TERM"] = "dumb"
        buffer = io.StringIO()
        with mock.patch.dict(os.environ, env, clear=True):
            console = CliUi.make_console(file=buffer, force_terminal=True, width=80)
            CliUi.print_success("完成", console=console)
        self.assertNotIn("\x1b[", buffer.getvalue())
        self.assertIn("[成功] 完成", buffer.getvalue())

    def test_cli_theme_uses_orange_accent(self):
        self.assertEqual(CliUi.CLI_ACCENT, "#f98524")
        buffer = io.StringIO()
        console = Console(
            file=buffer,
            force_terminal=True,
            color_system="truecolor",
            width=70,
            theme=CliUi.CLI_THEME,
            highlight=False,
            markup=False,
            legacy_windows=False,
            no_color=False,
        )
        CliUi.print_panel("扫描完成", title="结果", kind="info", console=console)
        text = buffer.getvalue()
        self.assertIn("\x1b[", text)
        self.assertIn("38;2;249;133;36", text)

    def test_forced_terminal_uses_color_and_rounded_box(self):
        buffer = io.StringIO()
        console = Console(
            file=buffer,
            force_terminal=True,
            color_system="standard",
            width=70,
            theme=CliUi.CLI_THEME,
            highlight=False,
            markup=False,
            legacy_windows=False,
            no_color=False,
        )
        CliUi.print_table(
            ("名称", "说明"),
            [("讲台机", "教师机"), ("机房", "1-10")],
            title="设备备注",
            console=console,
        )
        text = buffer.getvalue()
        self.assertIn("\x1b[", text)
        self.assertIn("╭", text)
        self.assertIn("讲台机", text)
        self.assertIn("教师机", text)
        plain = _strip_ansi(text)
        self.assertIn("设备备注", plain)
        lines = _panel_lines(plain)
        self.assertTrue(lines)
        self.assertEqual(len({cell_len(line) for line in lines}), 1)

    def test_table_wraps_on_narrow_terminal_without_losing_value(self):
        buffer = io.StringIO()
        console = CliUi.make_console(file=buffer, width=40)
        CliUi.print_table(
            ("设置项", "当前值"),
            [("core/classroom/allow_run_operations", "False")],
            title="课堂助手",
            console=console,
        )
        text = buffer.getvalue()
        self.assertIn("设置项", text)
        self.assertIn("当前值", text)
        self.assertIn("False", text)
        self.assertNotIn("\x1b[", text)
        self.assertEqual(len({cell_len(line) for line in _panel_lines(text)}), 1)

    def test_print_line_does_not_wrap_redirected_output(self):
        buffer = io.StringIO()
        long_text = "长" * 100
        with redirect_stdout(buffer):
            CliUi.print_line(long_text)
        lines = buffer.getvalue().splitlines()
        self.assertEqual(lines, [long_text])

    def test_status_progress_is_silent_when_redirected(self):
        buffer = io.StringIO()
        with redirect_stdout(buffer), CliUi.status_progress("扫描中") as update:
            update(1, 2)
            update(2, 2)
        self.assertEqual(buffer.getvalue(), "")

    def test_status_progress_renders_on_forced_terminal(self):
        buffer = io.StringIO()
        console = Console(
            file=buffer,
            force_terminal=True,
            color_system="standard",
            width=80,
            theme=CliUi.CLI_THEME,
            highlight=False,
            markup=False,
            legacy_windows=False,
            no_color=False,
        )
        with CliUi.status_progress("扫描中", console=console) as update:
            update(1, 2)
            update(2, 2)
        text = buffer.getvalue()
        self.assertIn("\x1b[", text)
        self.assertIn("扫描中", _strip_ansi(text))

    def test_is_terminal_detects_stream_capability(self):
        class Stream:
            def __init__(self, tty):
                self._tty = tty

            def isatty(self):
                return self._tty

        self.assertTrue(CliUi.is_terminal(Stream(True)))
        self.assertFalse(CliUi.is_terminal(Stream(False)))
        self.assertFalse(CliUi.is_terminal(object()))

    def test_non_utf8_terminal_disables_rich_progress(self):
        class _EncodedStream(io.StringIO):
            encoding = "gbk"

            def isatty(self):
                return True

        stream = _EncodedStream()
        console = CliUi.make_console(file=stream, force_terminal=True, width=80)
        self.assertFalse(CliUi.supports_rich_progress(console))
        with CliUi.status_progress("扫描中", console=console) as update:
            update(1, 2)
            update(2, 2)
        self.assertNotIn("\u280b", stream.getvalue())

    def test_utf8_terminal_supports_rich_progress(self):
        class _Utf8Stream(io.StringIO):
            encoding = "utf-8"

            def isatty(self):
                return True

        console = CliUi.CliConsole(
            file=_Utf8Stream(),
            force_terminal=True,
            color_system="standard",
            width=80,
            legacy_windows=False,
            theme=CliUi.CLI_THEME,
            highlight=False,
            markup=False,
        )
        self.assertTrue(CliUi.supports_rich_progress(console))


def _strip_ansi(text):
    """去掉 Rich 输出的 ANSI 样式序列，便于核对原始文字。"""
    result = []
    index = 0
    while index < len(text):
        if text[index] == "\x1b" and index + 1 < len(text) and text[index + 1] == "[":
            end = index + 2
            while end < len(text) and not ("@" <= text[end] <= "~"):
                end += 1
            index = end + 1
            continue
        result.append(text[index])
        index += 1
    return "".join(result)


if __name__ == "__main__":
    unittest.main()
