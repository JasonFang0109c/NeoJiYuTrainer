"""课堂助手命令行：学生端之外的课堂窗口、课堂防护与破解密码。

命令按图形界面的课堂助手标签页组织：

- ``classroom window``：课堂窗口页（查看/修复/假全屏/置顶/看护设置）
- ``classroom guard``：课堂防护页（启停/策略/状态/爆破/解除网络控制）
- ``classroom password``：破解极域的密码页

课堂窗口与防护的一次性动作需要 Guard DLL。命令会先连接已经注入的 DLL；
没有注入时临时注入一次，执行完再卸载，避免留下无人管理的会话。
"""

from __future__ import annotations

import contextlib
import json

from NeoJiYuTrainer.Features.Classroom import Service as classroom
from NeoJiYuTrainer.Features.Classroom.Data import (
    DEFAULT_GUARD_FLAGS,
    SETTINGS_ALLOW_TOP,
    SETTINGS_AUTO_REPAIR,
    SETTINGS_BAND_ALL_RUN,
    SETTINGS_GUARD_FLAGS,
    SETTINGS_HIDE_BLACK_SCREEN,
    SETTINGS_HIDE_CONTROL_WINDOW,
    SETTINGS_INCLUDE_FULLSCREEN,
    SETTINGS_INTERVAL,
)
from NeoJiYuTrainer.Shared.Logs import Cli as cli_log

CATEGORY = "课堂助手"


def _on_off(value):
    """把命令行 on/off 转成布尔值；None 表示不改。"""
    if value is None:
        return None
    return str(value).lower() in {"on", "1", "true", "yes"}


def _set_option_if_given(name, value, data_dir):
    """命令行显式给出开关时保存到 NeoJiYuTrainer.ini。"""
    if value is None:
        return False
    result = classroom.save_option(name, value, data_dir)
    if not result["ok"]:
        raise RuntimeError(result["message"] or "设置保存失败")
    return True


def _flags_from_args(arguments, data_dir):
    """按命令行开关计算防护位，未给出的位沿用已保存设置。"""
    base = classroom.load_options(data_dir).get("guard_flags", DEFAULT_GUARD_FLAGS)
    flags = int(arguments.flags) if arguments.flags is not None else int(base)
    for value, bit, invert in (
        (arguments.allow_monitor, 1, True),
        (arguments.allow_control, 2, True),
        (arguments.block_close, 4, False),
        (arguments.block_terminate, 8, False),
    ):
        parsed = _on_off(value)
        if parsed is None:
            continue
        if invert:
            parsed = not parsed
        flags = flags | bit if parsed else flags & ~bit
    return flags


def _apply_policy_settings(arguments, data_dir):
    """保存课堂防护里不属于 flags 的开关；返回是否给出了任一开关。"""
    changed = _set_option_if_given(
        SETTINGS_HIDE_CONTROL_WINDOW, _on_off(arguments.hide_window), data_dir
    )
    changed = (
        _set_option_if_given(
            SETTINGS_BAND_ALL_RUN, _on_off(arguments.band_all), data_dir
        )
        or changed
    )
    monitor = _on_off(arguments.monitor_run)
    if monitor is not None:
        result = classroom.save_option(
            "core/classroom/allow_run_operations", not monitor, data_dir
        )
        if not result["ok"]:
            raise RuntimeError(result["message"] or "设置保存失败")
        changed = True
    return changed


def _extend_from_options(data_dir):
    return classroom.guard_extend(data_dir)


@contextlib.contextmanager
def _window_session(data_dir, flags):
    """优先连接已注入的 DLL；没有时临时注入，结束后按归属决定是否卸载。"""
    status = classroom.guard_status()
    owned = None
    if status.get("loaded"):
        session = classroom.attach_guard(status.get("pid"))
        owned = None
    else:
        info = classroom.start_guard(flags, data_dir)
        session = info["session"]
        owned = info
    classroom.set_window_session(session)
    try:
        yield session
    finally:
        classroom.set_window_session(None)
        if owned is None:
            # 复用的 DLL 不属于本次命令，只关句柄，不卸载。
            session.detach()
        else:
            classroom.stop_guard(owned.get("sessions") or session)


def _print_json(data):
    print(json.dumps(data, ensure_ascii=False, indent=2, default=str))


def _window_command(arguments, data_dir):
    """课堂窗口页的查看、修复、假全屏、置顶与看护设置。"""
    _set_option_if_given(SETTINGS_AUTO_REPAIR, _on_off(arguments.auto_repair), data_dir)
    if arguments.interval is not None:
        _set_option_if_given(SETTINGS_INTERVAL, arguments.interval, data_dir)
    _set_option_if_given(SETTINGS_ALLOW_TOP, _on_off(arguments.allow_top), data_dir)
    _set_option_if_given(
        SETTINGS_INCLUDE_FULLSCREEN, _on_off(arguments.include_fullscreen), data_dir
    )
    _set_option_if_given(
        SETTINGS_HIDE_BLACK_SCREEN, _on_off(arguments.hide_black), data_dir
    )
    only_options = (
        not arguments.list
        and not arguments.repair
        and arguments.fake_full is None
        and arguments.topmost is None
        and any(
            value is not None
            for value in (
                arguments.auto_repair,
                arguments.interval,
                arguments.allow_top,
                arguments.include_fullscreen,
                arguments.hide_black,
            )
        )
    )
    if only_options:
        # 只改设置时不需要 Guard；直接刷新设置后的状态。
        _print_json({"options": classroom.load_options(data_dir)})
        return 0
    flags = classroom.load_options(data_dir).get("guard_flags", DEFAULT_GUARD_FLAGS)
    with _window_session(data_dir, flags):
        if arguments.repair:
            result = classroom.repair(data_dir)
            if arguments.json:
                _print_json(result)
            else:
                print("已修复 %d 个课堂窗口" % result.get("repaired", 0))
            return 0
        if arguments.fake_full is not None:
            result = classroom.toggle_fake_full(arguments.fake_full, data_dir)
            if arguments.json:
                _print_json(result)
            else:
                print("假全屏：%s" % ("已开启" if arguments.fake_full else "已还原"))
            return 0
        if arguments.topmost is not None:
            result = classroom.set_topmost(arguments.topmost, data_dir)
            if arguments.json:
                _print_json(result)
            else:
                print("窗口置顶：%s" % ("已开启" if arguments.topmost else "已关闭"))
            return 0
        snapshot = classroom.snapshot(data_dir)
    if arguments.json:
        _print_json(snapshot)
        return 0
    print(
        "学生端：%s；PID：%s；注入：%s"
        % (
            "运行中" if snapshot.get("student_running") else "未运行",
            snapshot.get("student_pid") or "-",
            "是" if snapshot.get("injected") else "否",
        )
    )
    windows = snapshot.get("windows") or []
    if not windows:
        print("没有识别到课堂窗口")
        return 0
    for item in windows:
        print(
            "0x%-8X %-10s %s"
            % (int(item.get("hwnd", 0)), item.get("kind", ""), item.get("title", ""))
        )
    return 0


def _guard_command(arguments, data_dir):
    """课堂防护页的启停、策略、状态、爆破与网络控制。"""
    option_changed = _apply_policy_settings(arguments, data_dir)
    flags = _flags_from_args(arguments, data_dir)
    flags_given = arguments.flags is not None or any(
        value is not None
        for value in (
            arguments.allow_monitor,
            arguments.allow_control,
            arguments.block_close,
            arguments.block_terminate,
        )
    )
    terminal = (
        arguments.start
        or arguments.stop
        or arguments.boom
        or arguments.force_stop
        or arguments.unload_netfilter
    )
    if flags_given:
        result = classroom.save_option(SETTINGS_GUARD_FLAGS, flags, data_dir)
        if not result["ok"]:
            raise RuntimeError(result["message"] or "防护位保存失败")
    # 已注入时把 flags 与其它策略开关立即下发；任意一项变化都要刷新，
    # 否则命令行改了界面选项，运行中的 DLL 仍按旧策略工作。
    if (flags_given or option_changed) and not terminal:
        status = classroom.guard_status()
        if status.get("loaded"):
            sessions = classroom.attach_guard_sessions(data_dir)
            try:
                for session in sessions:
                    session.update(flags, classroom.guard_extend(data_dir))
            finally:
                for session in sessions:
                    session.detach()
    if arguments.unload_netfilter:
        result = classroom.uninstall_net_filter()
        if arguments.json:
            _print_json(result)
        else:
            print(result["message"])
        return 0 if result["ok"] else 1
    if arguments.stop:
        sessions = classroom.attach_guard_sessions(data_dir)
        if not sessions:
            print("[-] 没有找到已注入的课堂防护")
            return 1
        try:
            for session in sessions:
                session.stop()
        finally:
            for session in sessions:
                session.detach()
        pid = next(
            (item.pid for item in sessions if item.role == "student"),
            sessions[0].pid,
        )
        if arguments.json:
            _print_json({"stopped": True, "pid": pid, "sessions": len(sessions)})
        else:
            print("已停止课堂防护（PID %d，共 %d 个会话）" % (pid, len(sessions)))
        return 0
    if arguments.status:
        status = classroom.guard_status()
        if arguments.json:
            _print_json(status)
        else:
            print(
                "学生端 PID：%s；DLL：%s；心跳：%s"
                % (
                    status.get("pid") or "-",
                    "已加载" if status.get("loaded") else "未加载",
                    status.get("heartbeat") if status.get("heartbeat") else "无",
                )
            )
        return 0
    if arguments.boom or arguments.force_stop:
        sessions = classroom.attach_guard_sessions(data_dir)
        if not sessions:
            print("[-] 没有找到已注入的课堂防护")
            return 1
        boomed = 0
        try:
            for session in sessions:
                if arguments.boom:
                    boomed += 1 if session.boom() else 0
                else:
                    boomed += 1 if session.force_stop() else 0
        finally:
            for session in sessions:
                session.detach()
        if arguments.json:
            _print_json(
                {
                    "boomed": bool(boomed),
                    "forced": bool(arguments.force_stop),
                    "sessions": len(sessions),
                }
            )
        else:
            print("已爆破注入端" if boomed else "注入端未响应")
        return 0
    flags = _flags_from_args(arguments, data_dir)
    if arguments.start:
        result = classroom.start_guard(flags, data_dir)
        if arguments.json:
            _print_json(
                {
                    "pid": result.get("pid"),
                    "flags": result.get("flags"),
                    "inject_mode": result.get("inject_mode"),
                    "sessions": len(result.get("sessions") or ()),
                    "skipped": list(result.get("skipped") or ()),
                    "running": True,
                }
            )
            return 0
        print(
            "课堂防护已启用：PID %s，策略位 %s，注入方式 %s，会话数 %s"
            % (
                result.get("pid"),
                result.get("flags"),
                result.get("inject_mode"),
                len(result.get("sessions") or ()),
            )
        )
        for item in result.get("skipped") or ():
            print("[-] 助手进程注入失败：%s" % item)
        print("CLI 退出后防护继续运行；用 classroom guard --stop 停止")
        return 0
    # 没有动作时只保存/显示策略。
    _print_json({"guard_flags": flags, "extend": _extend_from_options(data_dir)})
    return 0


def _password_command(arguments, data_dir):
    result = classroom.read_password(force=arguments.force_knock)
    if result.get("password"):
        print(result["password"])
        cli_log.LOG.info("破解密码", CATEGORY, "来源：%s" % result.get("source"))
        return 0
    print("[-] %s" % (result.get("error") or "没有读到解锁密码"))
    return 1


def register(commands, defaults):
    """注册 classroom window/guard/password 三组子命令。"""
    window = commands.add_parser(
        "window",
        help="课堂窗口：查看、修复、假全屏、置顶与看护设置",
        description="默认列出课堂窗口；可执行修复/假全屏/置顶，或保存自动看护设置。",
    )
    window.set_defaults(**dict(defaults))
    actions = window.add_mutually_exclusive_group()
    actions.add_argument("--list", action="store_true", help="列出课堂窗口（默认）")
    actions.add_argument("--repair", action="store_true", help="立即修复课堂窗口")
    actions.add_argument(
        "--fake-full",
        dest="fake_full",
        action="store_const",
        const=True,
        help="开启假全屏",
    )
    actions.add_argument(
        "--no-fake-full",
        dest="fake_full",
        action="store_const",
        const=False,
        help="还原假全屏",
    )
    actions.add_argument(
        "--topmost",
        dest="topmost",
        action="store_const",
        const=True,
        help="置顶广播窗口",
    )
    actions.add_argument(
        "--no-topmost",
        dest="topmost",
        action="store_const",
        const=False,
        help="取消广播窗口置顶",
    )
    window.set_defaults(fake_full=None, topmost=None)
    window.add_argument("--interval", type=int, help="自动看护间隔（秒）")
    window.add_argument("--auto-repair", choices=("on", "off"), help="自动看护开关")
    window.add_argument("--allow-top", choices=("on", "off"), help="允许广播窗口置顶")
    window.add_argument(
        "--include-fullscreen", choices=("on", "off"), help="一并处理全屏窗口"
    )
    window.add_argument("--hide-black", choices=("on", "off"), help="隐藏黑屏窗口")
    window.add_argument("--json", action="store_true", help="输出 JSON")

    guard_command = commands.add_parser(
        "guard",
        help="课堂防护：启停、策略、状态、爆破与解除网络控制",
        description="不带动作时显示当前策略；--start 注入后 CLI 退出仍继续运行。",
    )
    guard_command.set_defaults(**dict(defaults))
    guard_actions = guard_command.add_mutually_exclusive_group()
    guard_actions.add_argument("--start", action="store_true", help="启用课堂防护")
    guard_actions.add_argument("--stop", action="store_true", help="停止并卸载防护")
    guard_actions.add_argument("--status", action="store_true", help="查看防护状态")
    guard_actions.add_argument("--boom", action="store_true", help="通知注入端退出")
    guard_actions.add_argument(
        "--force-stop", action="store_true", help="强制卸载注入端"
    )
    guard_actions.add_argument(
        "--unload-netfilter", action="store_true", help="停止并删除 TDNetFilter"
    )
    guard_command.add_argument("--flags", type=int, help="直接指定防护位掩码")
    guard_command.add_argument("--allow-monitor", choices=("on", "off"))
    guard_command.add_argument("--allow-control", choices=("on", "off"))
    guard_command.add_argument("--block-close", choices=("on", "off"))
    guard_command.add_argument("--block-terminate", choices=("on", "off"))
    guard_command.add_argument("--monitor-run", choices=("on", "off"))
    guard_command.add_argument("--band-all", choices=("on", "off"))
    guard_command.add_argument("--hide-window", choices=("on", "off"))
    guard_command.add_argument("--json", action="store_true", help="输出 JSON")

    password = commands.add_parser("password", help="破解极域的密码：读取解锁/卸载密码")
    password.set_defaults(**dict(defaults))
    password.add_argument(
        "--force-knock", action="store_true", help="跳过明文，强制按 Knock1 解密"
    )


def run_command(arguments):
    """按 classroom 子命令分发。"""
    data_dir = None
    if arguments.command == "window":
        return _window_command(arguments, data_dir)
    if arguments.command == "guard":
        return _guard_command(arguments, data_dir)
    if arguments.command == "password":
        return _password_command(arguments, data_dir)
    raise RuntimeError("未知的课堂助手子命令：%s" % arguments.command)
