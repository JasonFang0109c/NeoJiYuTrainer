# SPDX-License-Identifier: MIT
"""命令行的解析、日志生命周期与功能分发。"""

import sys

from NeoJiYuTrainer.Features.Classroom import Cli as classroom_cli
from NeoJiYuTrainer.Features.Debug import Cli as debug_cli
from NeoJiYuTrainer.Features.Files import Cli as files_cli
from NeoJiYuTrainer.Features.Logs import Cli as logs_cli
from NeoJiYuTrainer.Features.Names import Cli as names_cli
from NeoJiYuTrainer.Features.Names.Service import DeviceAliasService
from NeoJiYuTrainer.Features.Scan import Cli as scan_cli
from NeoJiYuTrainer.Features.Send import Cli as send_cli
from NeoJiYuTrainer.Features.Settings import Cli as settings_cli
from NeoJiYuTrainer.Features.Shell import Cli as shell_cli
from NeoJiYuTrainer.Features.Student import Cli as student_cli
from NeoJiYuTrainer.Shared import CliUi
from NeoJiYuTrainer.Shared.Logs import Cli as cli_log
from NeoJiYuTrainer.Shared.Logs import Runtime as runtime
from NeoJiYuTrainer.Shared.Logs.Levels import configured_minimum_level
from NeoJiYuTrainer.Shared.Paths import migrate_legacy_logs, portable_log_path
from NeoJiYuTrainer.Start.Parser import build_group_parser
from NeoJiYuTrainer.System.Windows.Process import Privileges


def start_logging():
    """启用命令行 JSONL 日志；门槛与其他组件共用同一份设置。"""
    # 帮助、版本和许可证由解析器输出，执行命令时才碰数据目录。
    migrate_legacy_logs()
    cli_log.configure(
        portable_log_path().parent,
        minimum_level=configured_minimum_level(),
    )
    log = cli_log.LOG
    # 核心模块（发送、扫描、文件、终端）通过这个出口写同一条命令行日志。
    runtime.set_sink(log.log)
    log.debug("命令行日志已启用", "命令行", "文件：%s" % log.path)
    if log.storage_error:
        CliUi.print_error(log.storage_error, prefix="[-]")
    return log


def log_arguments(arguments):
    """记录参数类别与数量，不把消息或命令正文写入日志。"""
    files = getattr(arguments, "file", None)
    # logs export 的 --file 是单个路径字符串，remote file 的是路径列表。
    file_count = len(files) if isinstance(files, (list, tuple)) else int(bool(files))
    cli_log.LOG.debug(
        "命令行参数",
        "命令行",
        "group=%s；command=%s；target=%s；port=%s；message=%s；command_text=%s；"
        "file_count=%s；loops=%s；interval=%s"
        % (
            getattr(arguments, "group", ""),
            getattr(arguments, "command", ""),
            getattr(arguments, "ip", None),
            getattr(arguments, "p", None),
            "已提供"
            if getattr(arguments, "msg", None) or getattr(arguments, "msg_file", None)
            else "未提供",
            "已提供" if getattr(arguments, "c", None) else "未提供",
            file_count,
            getattr(arguments, "l", None),
            getattr(arguments, "t", None),
        ),
    )


def _resolve_target_alias(arguments):
    """把 -ip 里的设备备注名统一换成地址。"""
    target = getattr(arguments, "ip", None)
    if not target:
        return
    try:
        resolved = DeviceAliasService().resolve(target)
    except (OSError, ValueError, RuntimeError) as error:
        runtime.warning(
            "命令行", "解析设备备注失败", "输入：%s；原因：%s" % (target, error)
        )
        return
    if resolved != target:
        cli_log.LOG.debug(
            "解析设备备注", "命令行", "输入：%s；地址：%s" % (target, resolved)
        )
        arguments.ip = resolved


def run_from_cmd(arguments):
    """校验参数并分发 CLI 请求。"""
    log_arguments(arguments)
    _resolve_target_alias(arguments)
    group = getattr(arguments, "group", "")
    command = getattr(arguments, "command", "")
    try:
        if group == "classroom":
            if command in ("student", "endstudent"):
                return student_cli.run_student_command(arguments)
            return classroom_cli.run_command(arguments)
        if group == "names":
            return names_cli.run_command(arguments)
        if group == "logs":
            return logs_cli.run_command(arguments)
        if group == "settings":
            return settings_cli.run_command(arguments)
        if group == "debug":
            return debug_cli.run_command(arguments)
        if command == "shell":
            return shell_cli.run_shell(arguments)
        if command == "scan":
            return scan_cli.run_scan_command(arguments)
        if command == "file":
            return files_cli.run_file_transfer(arguments)
        return send_cli.run_send(arguments)
    except (ValueError, OSError) as error:
        # 参数取值、文件读取等用户可修正错误只给一行提示，不输出调用栈。
        CliUi.print_error(error, prefix="[-]")
        cli_log.LOG.warning(
            "命令执行失败",
            "命令行",
            "分组：%s；子命令：%s；原因：%s" % (group, command, error),
        )
        return 1
    except Exception as error:
        CliUi.print_error(error, prefix="[-]")
        runtime.exception(
            "命令行",
            "命令执行失败",
            error,
            "分组：%s；子命令：%s" % (group, command),
        )
        return 1


def main(argv=None):
    """解析参数并执行对应的命令行命令。"""
    arguments = list(sys.argv[1:] if argv is None else argv)
    parse_error = None
    try:
        # 由解析器识别帮助、版本和许可证选项，避免把参数值误当成选项。
        options = build_group_parser().parse_args(arguments)
    except SystemExit as error:
        if error.code in (0, None):
            raise
        parse_error = error
    try:
        start_logging()
        # 与 GUI 启动一致：尝试启用调试与关机特权，失败只记日志。
        privileges = Privileges.enable_startup_privileges()
        failed = [name for name, enabled in privileges.items() if not enabled]
        if failed:
            cli_log.LOG.info(
                "启动特权未全部启用",
                "命令行",
                "未启用：%s（普通权限启动属正常）" % "、".join(failed),
            )
        command_context = (
            "分组：%s；子命令：%s" % (options.group, options.command)
            if parse_error is None
            else "参数解析失败"
        )
        cli_log.LOG.info(
            "命令行启动",
            "命令行",
            "参数数量：%d；%s" % (len(arguments), command_context),
        )
        if parse_error is not None:
            cli_log.LOG.warning(
                "参数解析未通过", "命令行", "退出码：%s" % parse_error.code
            )
            raise parse_error
        code = run_from_cmd(options)
        cli_log.LOG.info("命令行结束", "命令行", "退出码：%s" % code)
        return code
    except Exception as error:
        # run_from_cmd 已处理可恢复业务错误；这里仅兜住启动或外层未预期异常。
        cli_log.LOG.error(
            "命令行未捕获异常",
            "命令行",
            event="exception",
            attrs={"phase": "cli-main"},
            error=error,
        )
        raise
    finally:
        runtime.clear_sink(cli_log.LOG.log)
        if cli_log.LOG.storage_error:
            CliUi.print_error(cli_log.LOG.storage_error, prefix="[-]", stderr=True)
        cli_log.configure(None)
