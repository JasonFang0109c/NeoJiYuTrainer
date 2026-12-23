# SPDX-License-Identifier: MIT
"""调试命令执行：GUI 控制台与命令行 `debug` 分组共用同一套实现。

命令语义对齐上游 JiYuTrainer 的调试控制台；明确不提供的有内核关机/重启
（``ssss`` / ``sssr``），以及随本项目内核驱动一并移除的 ``unloaddrv`` /
``floaddrv`` 与 ``kill`` 的强制/内核选项。图形界面相关的命令通过
:class:`DebugContext` 的回调执行，核心模块本身不依赖 Qt。
"""

from __future__ import annotations

import ctypes
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from NeoJiYuTrainer.Features.Classroom import Service as classroom
from NeoJiYuTrainer.Features.Debug.Data import (
    COMMAND_BY_NAME,
    COMMANDS,
    HELP_WARNING,
    RELEASES_URL,
)
from NeoJiYuTrainer.Features.Settings.Service import advanced_options
from NeoJiYuTrainer.Features.Student import Service as student_service
from NeoJiYuTrainer.Shared import Crash
from NeoJiYuTrainer.Shared.Logs import Runtime as runtime
from NeoJiYuTrainer.Shared.Paths import portable_data_dir, project_root
from NeoJiYuTrainer.Shared.Version import runtime_version
from NeoJiYuTrainer.System.Windows import Native
from NeoJiYuTrainer.System.Windows.Process import Command as windows_command
from NeoJiYuTrainer.System.Windows.Process import Privileges
from NeoJiYuTrainer.System.Windows.Process import Process as process

JIYU_PROTECT_DRIVER = "TDFileFilter"
EWX_SHUTDOWN = 0x00000001
EWX_REBOOT = 0x00000002
EWX_FORCE = 0x00000004


@dataclass
class DebugContext:
    """调试命令需要的界面上下文；命令行不传时全部为空。"""

    data_dir: Path | str | None = None
    guard_sessions: tuple = ()
    on_guard_stopped: Callable[[], None] | None = None
    open_page: Callable[[str], None] | None = None
    open_url: Callable[[str], None] | None = None
    hide_window: Callable[[], None] | None = None
    quit_app: Callable[[], None] | None = None
    refresh_student: Callable[[], None] | None = None


def _result(ok: bool, message: str, action: str | None = None) -> dict:
    """构造统一的命令结果。"""
    return {"ok": bool(ok), "message": str(message), "action": action}


def _attempt(action, description):
    """执行清理动作；失败只记 DEBUG，不打断当前调试命令。"""
    try:
        return action()
    except Exception as error:
        runtime.debug(
            "调试",
            description + "失败",
            "%s：%s" % (type(error).__name__, error),
        )
        return None


def _usage(name: str) -> str:
    """返回命令用法文本。"""
    command = COMMAND_BY_NAME.get(name)
    if command is None:
        return name
    return ("%s %s" % (command.name, command.usage)).strip()


def help_text() -> str:
    """返回调试命令帮助正文，供 GUI 对话框与 CLI 共用。"""
    lines = [HELP_WARNING, ""]
    for command in COMMANDS:
        usage = _usage(command.name)
        lines.append("%-18s %s" % (usage, command.help))
    return "\n".join(lines)


def _guard_sessions(context):
    """返回 (会话列表, 是否临时 attach, 失败原因)。"""
    sessions = [item for item in (context.guard_sessions or ()) if item is not None]
    if sessions:
        return sessions, False, ""
    try:
        session = classroom.attach_guard(data_dir=context.data_dir)
    except (OSError, RuntimeError, ValueError) as error:
        runtime.debug(
            "调试", "连接防护会话失败", "%s：%s" % (type(error).__name__, error)
        )
        return [], False, str(error)
    return [session], True, ""


def _finish_guard(context):
    """通知界面防护会话已经结束，清掉陈旧状态。"""
    callback = context.on_guard_stopped
    if callback is not None:
        _attempt(callback, "清理防护状态")


def _prepare_shutdown(context):
    """关机/重启前尽量卸掉注入端；失败不阻止系统动作。"""
    sessions, attached, _error = _guard_sessions(context)
    for session in sessions:
        _attempt(session.stop, "停止防护会话")
        if attached:
            _attempt(session.detach, "释放防护会话")
    if sessions:
        _finish_guard(context)


def _exit_windows(flags: int) -> bool:
    """调用 ExitWindowsEx；失败时退回 shutdown.exe。"""
    if sys.platform != "win32":
        raise RuntimeError("此命令仅支持 Windows")
    privileges = Privileges.enable_startup_privileges(("SeShutdownPrivilege",))
    if not privileges.get("SeShutdownPrivilege"):
        runtime.warning("调试", "关机特权未启用", "将尝试 shutdown.exe 兜底")
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.ExitWindowsEx.argtypes = (ctypes.c_uint, ctypes.c_uint)
    user32.ExitWindowsEx.restype = ctypes.c_int
    if user32.ExitWindowsEx(flags, 0):
        return True
    action = "/r" if flags & EWX_REBOOT else "/s"
    completed = windows_command.run_windows_command(
        ["shutdown.exe", action, "/f", "/t", "0"]
    )
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        raise RuntimeError(detail or "关机命令执行失败")
    return True


def _delete_service_registry_keys(service_name: str) -> None:
    """删除服务的注册表键与 LEGACY 枚举键，用于清理极域残留驱动服务。"""
    paths = (
        rf"SYSTEM\CurrentControlSet\Services\{service_name}",
        rf"SYSTEM\CurrentControlSet\Enum\Root\LEGACY_{service_name.upper()}",
    )
    for path in paths:
        error = Native.delete_registry_tree(path)
        if error not in (0, 2, 3):
            raise OSError(error, "删除注册表键失败：%s" % path)


def _stop_delete_service(service_name: str) -> str:
    """停止并删除一个系统服务，最后清理残留注册表键。"""
    results = []
    for action in ("stop", "delete"):
        completed = windows_command.run_windows_command(
            ["sc.exe", action, service_name]
        )
        output = (completed.stdout or "") + (completed.stderr or "")
        results.append((action, completed.returncode, output))
    combined = " ".join(output for _action, _code, output in results)
    absent = "1060" in combined or "指定的服务未安装" in combined
    if absent:
        try:
            _delete_service_registry_keys(service_name)
        except OSError as error:
            runtime.debug(
                "调试", "清理服务注册表失败", "%s：%s" % (service_name, error)
            )
        return "没有找到 %s 服务" % service_name
    failed = [
        "%s（退出码 %d）" % (action, code)
        for action, code, output in results
        if code != 0
        and not (action == "stop" and ("1062" in output or "1060" in output))
        and not (action == "delete" and "1072" in output)
    ]
    if failed:
        raise OSError(
            "停止/删除 %s 失败：%s；详情：%s"
            % (service_name, "、".join(failed), combined.strip())
        )
    try:
        _delete_service_registry_keys(service_name)
    except OSError as error:
        runtime.debug("调试", "清理服务注册表失败", "%s：%s" % (service_name, error))
    return "已停止并删除 %s 服务" % service_name


def _killst(_arguments, _context):
    try:
        results = student_service.stop_student_processes()
    except (OSError, RuntimeError, ValueError) as error:
        return _result(False, str(error))
    done = [item for item in results if item.get("success")]
    failed = [item for item in results if not item.get("success")]
    if results and not failed:
        return _result(
            True,
            "已结束 %d 个学生端进程：%s"
            % (len(done), "、".join(str(item.get("pid")) for item in done)),
        )
    detail = "；".join(
        "PID %s：%s" % (item.get("pid"), item.get("output") or "结束失败")
        for item in failed
    )
    if done:
        return _result(False, "只结束了部分学生端：%s" % (detail or "其余进程仍在运行"))
    return _result(False, "没有成功结束学生端进程：%s" % (detail or "详情见运行日志"))


def _rerunst(_arguments, _context):
    try:
        results = student_service.start_student_process()
    except (OSError, RuntimeError, ValueError) as error:
        return _result(False, str(error))
    for item in results:
        if item.get("success"):
            return _result(
                True,
                "已启动学生端：%s（PID %s）"
                % (item.get("path") or "", item.get("pid") or "未知"),
            )
    return _result(False, "没有确认到学生端进程启动；详情见运行日志")


def _kill(arguments, context):
    if len(arguments) != 1:
        return _result(False, "用法：%s" % _usage("kill"))
    try:
        pid = int(arguments[0])
    except ValueError:
        return _result(False, "pid 必须是数字")
    if pid <= 0:
        return _result(False, "pid 必须大于 0")
    try:
        outcome = process.nt_terminate_process(pid)
    except OSError as error:
        return _result(False, str(error))
    if outcome.get("success"):
        return _result(True, "已结束 PID %d" % pid)
    if outcome.get("critical"):
        return _result(False, "结束 PID %d 失败：%s" % (pid, outcome["output"]))
    if process.is_process_alive(pid):
        creation = process.process_creation_time(pid)
        try:
            inject_mode = advanced_options(context.data_dir).get("inject_mode")
        except OSError, ValueError:
            inject_mode = None
        fallback = process.remote_exit_process(
            pid, creation, 1, 2.5, inject_mode=inject_mode
        )
        if fallback.get("success"):
            return _result(True, "已结束 PID %d（注入退出兜底）" % pid)
        if fallback.get("critical"):
            return _result(False, "结束 PID %d 失败：%s" % (pid, fallback["output"]))
        outcome = dict(outcome)
        outcome["output"] = "%s；%s" % (
            outcome.get("output") or "结束失败",
            fallback.get("output") or "注入退出兜底失败",
        )
    return _result(
        False,
        "结束 PID %d 失败：%s" % (pid, outcome.get("output") or "未知原因"),
    )


def _findps(arguments, _context):
    if not arguments:
        return _result(False, "用法：%s" % _usage("findps"))
    wanted = arguments[0].casefold()
    try:
        rows = process.list_processes(include_path=False)
    except OSError as error:
        return _result(False, str(error))
    matches = [row for row in rows if str(row.get("name") or "").casefold() == wanted]
    if not matches:
        return _result(False, "未找到进程：%s" % arguments[0])
    return _result(
        True,
        "\n".join("PID %s  %s" % (row.get("pid"), row.get("name")) for row in matches),
    )


def _boom_guard(_arguments, context):
    sessions, attached, error = _guard_sessions(context)
    if not sessions:
        return _result(False, "没有可操作的注入端：%s" % (error or "未启用课堂防护"))
    boomed = 0
    for session in sessions:
        if _attempt(session.boom, "通知注入端爆破"):
            boomed += 1
        if attached:
            _attempt(session.detach, "释放防护会话")
    if boomed:
        _finish_guard(context)
        return _result(True, "已通知 %d 个注入端退出" % boomed)
    return _result(False, "注入端未响应爆破通知")


def _ckend(_arguments, context):
    sessions, attached, error = _guard_sessions(context)
    if not sessions:
        return _result(False, "没有可操作的注入端：%s" % (error or "未启用课堂防护"))
    try:
        if classroom.Native.available() and classroom.Native.running():
            # 常驻宿主是注入与卸载的唯一所有者，调试命令也只发卸载请求。
            if not classroom.Native.unload_virus():
                return _result(False, "宿主未能确认卸载课堂防护，详情见 Host.log")
        else:
            classroom.stop_guard(sessions)
    finally:
        if attached:
            for session in sessions:
                _attempt(session.detach, "释放防护会话")
    _finish_guard(context)
    return _result(True, "已卸载注入端，极域进程继续运行")


def _ukt(_arguments, context):
    """让注入端调用 LibTDMaster 的解锁导出，解除被极域锁定的键盘与鼠标。"""
    sessions, attached, error = _guard_sessions(context)
    if not sessions:
        return _result(False, "没有可操作的注入端：%s" % (error or "未启用课堂防护"))
    sent = 0
    for session in sessions:
        if _attempt(session.unlock_keyboard, "请求解锁键盘"):
            sent += 1
        if attached:
            _attempt(session.detach, "释放防护会话")
    if sent:
        return _result(True, "已请求 %d 个注入端解锁键盘" % sent)
    return _result(False, "注入端未响应解锁请求")


def _uj(_arguments, context):
    sessions, attached, error = _guard_sessions(context)
    if not sessions:
        return _result(False, "没有可操作的注入端：%s" % (error or "未启用课堂防护"))
    try:
        outcome = classroom.force_stop_guard(sessions)
    finally:
        if attached:
            for session in sessions:
                _attempt(session.detach, "释放防护会话")
    _finish_guard(context)
    return _result(
        True,
        "已强制卸载注入端：爆破 %d 条，处理 %d 条"
        % (outcome.get("boomed", 0), outcome.get("stopped", 0)),
    )


def _sss(_arguments, context):
    _prepare_shutdown(context)
    _exit_windows(EWX_SHUTDOWN | EWX_FORCE)
    return _result(True, "已请求关机")


def _ssr(_arguments, context):
    _prepare_shutdown(context)
    _exit_windows(EWX_REBOOT | EWX_FORCE)
    return _result(True, "已请求重启")


def _sst(arguments, _context):
    if not arguments:
        return _result(False, "用法：%s" % _usage("sst"))
    if arguments[0].casefold() in ("-c", "cancel", "取消"):
        completed = windows_command.run_windows_command(["shutdown.exe", "/a"])
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout or "").strip()
            return _result(False, detail or "取消关机失败")
        return _result(True, "已取消定时关机")
    try:
        seconds = int(arguments[0])
    except ValueError:
        return _result(False, "秒数必须是整数")
    if seconds <= 0:
        return _result(False, "秒数必须大于 0")
    completed = windows_command.run_windows_command(
        ["shutdown.exe", "/s", "/f", "/t", str(seconds)]
    )
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        return _result(False, detail or "设置定时关机失败")
    return _result(True, "已设置 %d 秒后关机，可用 sst -c 取消" % seconds)


def _fuljydrv(_arguments, _context):
    try:
        message = _stop_delete_service(JIYU_PROTECT_DRIVER)
    except (OSError, RuntimeError) as error:
        return _result(False, str(error))
    return _result(True, message)


def _unload_netfilter(_arguments, context):
    result = classroom.uninstall_net_filter(context.data_dir or portable_data_dir())
    return _result(bool(result.get("ok")), result.get("message") or "")


def _jypasswd(arguments, context):
    force = bool(arguments) and arguments[0].casefold().lstrip("-") in (
        "force",
        "knock",
        "force-knock",
        "true",
    )
    result = classroom.read_password(
        force=force, data_dir=context.data_dir or portable_data_dir()
    )
    password = result.get("password") or ""
    if password:
        return _result(True, "解锁密码：%s" % password)
    return _result(False, result.get("error") or "没有读到解锁密码")


def _attack(_arguments, context):
    if context.open_page is None:
        return _result(False, "打开重放攻击页需要在图形界面中使用")
    context.open_page("remote")
    return _result(True, "已打开重放攻击页")


def _config(_arguments, context):
    if context.open_page is None:
        return _result(False, "打开设置页需要在图形界面中使用")
    context.open_page("settings")
    return _result(True, "已打开设置页")


def _version(_arguments, _context):
    return _result(True, runtime_version())


def _whereisi(_arguments, _context):
    directory = (
        Path(sys.executable).resolve().parent
        if getattr(sys, "frozen", False)
        else project_root()
    )
    return _result(True, "当前程序目录：%s" % directory)


def _testupdate(_arguments, context):
    if context.open_url is not None:
        context.open_url(RELEASES_URL)
        return _result(True, "已打开 Releases 页面")
    return _result(True, "本项目没有内置更新器，请打开：%s" % RELEASES_URL)


def _crash(_arguments, context):
    directory = Path(context.data_dir or portable_data_dir())
    path = Crash.write_report(
        directory,
        "调试崩溃测试",
        "由调试命令 crash 写入的测试报告，不会结束当前进程。",
        pending=False,
    )
    return _result(True, "已写入调试崩溃报告：%s" % path)


def _hide(_arguments, context):
    if context.hide_window is None:
        return _result(False, "隐藏主界面需要在图形界面中使用")
    context.hide_window()
    return _result(True, "已隐藏主界面")


def _exit(_arguments, context):
    if context.quit_app is None:
        return _result(True, "命令行已经结束", action="exit")
    context.quit_app()
    return _result(True, "正在退出程序", action="exit")


def _help(_arguments, _context):
    return _result(True, help_text())


_HANDLERS = {
    "killst": _killst,
    "rerunst": _rerunst,
    "kill": _kill,
    "findps": _findps,
    "ss": _boom_guard,
    "ckend": _ckend,
    "ukt": _ukt,
    "uj": _uj,
    "sss": _sss,
    "ssr": _ssr,
    "sst": _sst,
    "fuljydrv": _fuljydrv,
    "unload-netfilter": _unload_netfilter,
    "unload_netfilter": _unload_netfilter,
    "jypasswd": _jypasswd,
    "attack": _attack,
    "config": _config,
    "version": _version,
    "whereisi": _whereisi,
    "testupdate": _testupdate,
    "crash": _crash,
    "hide": _hide,
    "exit": _exit,
    "quit": _exit,
    "help": _help,
}


def run_command(text, context=None):
    """执行一条调试命令，返回 ``ok``、``message`` 与可选 ``action``。"""
    context = context or DebugContext()
    line = str(text or "").strip()
    if not line:
        runtime.warning("调试", "调试命令为空", "未执行任何操作")
        return _result(False, "请输入调试命令；输入 help 查看全部命令")
    parts = line.split()
    name = parts[0].casefold()
    handler = _HANDLERS.get(name)
    if handler is None:
        runtime.warning("调试", "未知调试命令", "命令：%s" % parts[0])
        return _result(False, "未知命令：%s；输入 help 查看全部命令" % parts[0])
    try:
        result = handler(parts[1:], context)
    # 调试命令不应因单条失败拖垮界面。
    except Exception as error:
        runtime.exception("调试", "调试命令执行失败", error, "命令：%s" % name)
        return _result(False, str(error))
    if name == "jypasswd":
        # 解锁密码只回给调用方展示，不能写进运行日志。
        detail = (
            "已读取解锁密码（内容不写入日志）" if result.get("ok") else "未读到解锁密码"
        )
    else:
        detail = result.get("message") or ""
    if result.get("ok"):
        runtime.info("调试", "执行调试命令", "%s；%s" % (name, detail))
    else:
        runtime.warning("调试", "调试命令执行失败", "%s；%s" % (name, detail))
    if name in ("killst", "rerunst") and context.refresh_student is not None:
        _attempt(context.refresh_student, "刷新学生端状态")
    return result
