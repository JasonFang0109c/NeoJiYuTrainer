# SPDX-License-Identifier: MIT
"""课堂助手命令行：课堂防护与破解密码。

命令按图形界面的课堂助手标签页组织：

- ``classroom guard``：课堂防护页（启停/策略/状态/爆破/解除网络控制）
- ``classroom window``：课堂窗口配置与假全屏切换
- ``classroom password``：破解极域的密码页

课堂窗口的自动修复由主程序宿主常驻执行，命令行只读写窗口配置与切换假全屏。
"""

from __future__ import annotations

import json
import sys

from NeoJiYuTrainer.Features.Classroom import Service as classroom
from NeoJiYuTrainer.Features.Classroom.Data import (
    DEFAULT_GUARD_FLAGS,
    INTERVAL_RANGE,
    SETTINGS_ALLOW_TOP,
    SETTINGS_AUTO_REPAIR,
    SETTINGS_BAND_ALL_RUN,
    SETTINGS_GUARD_FLAGS,
    SETTINGS_HIDE_CONTROL_WINDOW,
    SETTINGS_INCLUDE_FULLSCREEN,
    SETTINGS_INTERVAL,
)
from NeoJiYuTrainer.Shared.Logs import Cli as cli_log
from NeoJiYuTrainer.Shared.Resources import resource_path
from NeoJiYuTrainer.System.Windows import Guard as guard

CATEGORY = "课堂助手"
GUARD_CATEGORY = "课堂防护"


def _print_json(data):
    """把结果按 JSON 打印，保持与其它命令行子命令一致的格式。"""
    print(json.dumps(data, ensure_ascii=False, indent=2, default=str))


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
    return flags & guard.GUARD_ALL


def _apply_policy_settings(arguments, data_dir):
    """保存课堂防护里不属于 flags 的开关；返回是否给出了任一开关。"""
    changed = _set_option_if_given(
        SETTINGS_HIDE_CONTROL_WINDOW, _on_off(arguments.hide_window), data_dir
    )
    changed = (
        _set_option_if_given(
            SETTINGS_AUTO_REPAIR, _on_off(arguments.auto_repair), data_dir
        )
        or changed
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


def _host_hooker():
    name = "GuardX86.dll" if sys.maxsize <= 2**32 else "GuardX64.dll"
    return resource_path("Native", name)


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
        if result.get("ok"):
            cli_log.LOG.info(
                "解除极域网络控制", GUARD_CATEGORY, result.get("message") or ""
            )
        else:
            cli_log.LOG.warning(
                "解除极域网络控制失败", GUARD_CATEGORY, result.get("message") or ""
            )
        if arguments.json:
            _print_json(result)
        else:
            print(result["message"])
        return 0 if result["ok"] else 1
    if arguments.startup_hook is not None:
        enabled = _on_off(arguments.startup_hook)
        result = classroom.set_startup_hook(enabled, data_dir)
        level = "info" if result.get("ok") else "warning"
        getattr(cli_log.LOG, level)(
            "设置启动时自动加载防护",
            GUARD_CATEGORY,
            "%s；结果：%s"
            % ("启用" if enabled else "关闭", result.get("message") or ""),
        )
        if arguments.json:
            _print_json(result)
        else:
            print(result.get("message") or ("已启用" if enabled else "已关闭"))
        return 0 if result.get("ok") else 1
    if arguments.stop:
        pid = classroom.student_pid()
        if not pid:
            cli_log.LOG.warning(
                "停止课堂防护失败", GUARD_CATEGORY, "没有找到学生端进程"
            )
            print("[-] 没有找到学生端进程")
            return 1
        if not classroom.guard_status(pid).get("loaded"):
            cli_log.LOG.warning(
                "停止课堂防护失败", GUARD_CATEGORY, "学生端未加载防护；PID：%s" % pid
            )
            print("[-] 没有找到已注入的课堂防护")
            return 1
        if not classroom.Native.available():
            message = classroom.Native.missing_message() or "原生课堂助手组件不可用"
            cli_log.LOG.error("停止课堂防护失败", GUARD_CATEGORY, message)
            print("[-] %s" % message)
            return 1
        hooker = _host_hooker()
        classroom.write_host_ini(data_dir)
        if not classroom.Native.init(data_dir, hooker):
            cli_log.LOG.error(
                "停止课堂防护失败", GUARD_CATEGORY, "无法初始化课堂助手宿主"
            )
            print("[-] 无法初始化课堂助手宿主")
            return 1
        try:
            classroom.Native.attach(pid)
            unloaded = classroom.Native.unload_virus()
        finally:
            classroom.Native.close()
        if not unloaded:
            cli_log.LOG.warning(
                "停止课堂防护未确认", GUARD_CATEGORY, "宿主未能确认卸载；PID：%s" % pid
            )
            print("[-] 宿主未能确认卸载课堂防护，详情见 Host.log")
            return 1
        cli_log.LOG.info("已停止课堂防护", GUARD_CATEGORY, "PID：%s；会话：1" % pid)
        if arguments.json:
            _print_json({"stopped": True, "pid": pid, "sessions": 1})
        else:
            print("已停止课堂防护（PID %d，共 1 个会话）" % pid)
        return 0
    if arguments.status:
        status = classroom.guard_status()
        cli_log.LOG.debug(
            "查看课堂防护状态",
            GUARD_CATEGORY,
            "PID：%s；已加载：%s" % (status.get("pid"), status.get("loaded")),
        )
        if arguments.json:
            _print_json(status)
        else:
            hooked = int(status.get("hooked") or 0)
            failed = int(status.get("failed") or 0)
            source = status.get("policy_source") or "未知"
            print(
                "学生端 PID：%s；DLL：%s；心跳：%s；钩子：%d/%d（失败位 0x%X）；"
                "策略来源：%s"
                % (
                    status.get("pid") or "-",
                    "已加载" if status.get("loaded") else "未加载",
                    status.get("heartbeat") if status.get("heartbeat") else "无",
                    bin(hooked).count("1"),
                    guard.GUARD_HOOK_TOTAL,
                    failed,
                    source,
                )
            )
        return 0
    if arguments.unlock_keyboard:
        sessions = classroom.attach_guard_sessions(data_dir)
        if not sessions:
            cli_log.LOG.warning(
                "解锁键盘失败", GUARD_CATEGORY, "没有找到已注入的课堂防护"
            )
            print("[-] 没有找到已注入的课堂防护")
            return 1
        sent = 0
        try:
            for session in sessions:
                sent += 1 if session.unlock_keyboard() else 0
        finally:
            for session in sessions:
                session.detach()
        if sent:
            cli_log.LOG.info(
                "已请求解锁键盘",
                GUARD_CATEGORY,
                "成功：%d；会话：%d" % (sent, len(sessions)),
            )
        else:
            cli_log.LOG.warning(
                "解锁键盘未响应", GUARD_CATEGORY, "会话：%d" % len(sessions)
            )
        if arguments.json:
            _print_json({"unlock_requested": sent, "sessions": len(sessions)})
        else:
            print("已请求解锁键盘" if sent else "[-] 注入端未响应解锁请求")
        return 0 if sent else 1
    if arguments.boom or arguments.force_stop:
        sessions = classroom.attach_guard_sessions(data_dir)
        if not sessions:
            cli_log.LOG.warning(
                "爆破注入端失败", GUARD_CATEGORY, "没有找到已注入的课堂防护"
            )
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
        action = "爆破注入端" if arguments.boom else "强制停止注入端"
        log = cli_log.LOG.info if boomed else cli_log.LOG.warning
        log(
            action + ("成功" if boomed else "未确认"),
            GUARD_CATEGORY,
            "成功：%d；会话：%d" % (boomed, len(sessions)),
        )
        if arguments.json:
            _print_json(
                {
                    "boomed": bool(boomed),
                    "forced": bool(arguments.force_stop),
                    "sessions": len(sessions),
                }
            )
        elif arguments.boom:
            print("已爆破注入端" if boomed else "注入端未响应")
        else:
            print(
                "已强制停止注入端" if boomed else "[-] 注入端未确认爆破，已尝试卸载钩子"
            )
        return 0 if boomed else 1
    if arguments.start:
        result = classroom.start_guard(flags, data_dir)
        status = result.get("status") or {}
        sessions = list(result.get("sessions") or ())
        inject_mode = result.get("inject_mode")
        inject_path = result.get("inject_path")
        pid = result.get("pid")
        for session in sessions:
            if session is not None:
                session.detach()
        try:
            classroom.Native.host_bye()
            classroom.Native.stop()
        except Exception as error:
            cli_log.LOG.warning(
                "解除宿主托管失败", GUARD_CATEGORY, "PID：%s；原因：%s" % (pid, error)
            )
        if arguments.json:
            _print_json(
                {
                    "pid": pid,
                    "flags": result.get("flags"),
                    "inject_mode": inject_mode,
                    "inject_path": inject_path,
                    "status": status,
                    "sessions": len(sessions),
                    "skipped": list(result.get("skipped") or ()),
                    "running": True,
                }
            )
            return 0
        cli_log.LOG.info(
            "课堂防护已启用",
            GUARD_CATEGORY,
            "PID：%s；策略位：%s；注入路径：%s；会话：%d；失败位：0x%X；来源：%s"
            % (
                pid,
                result.get("flags"),
                inject_path or inject_mode,
                len(sessions),
                int(status.get("failed") or 0),
                status.get("source_label") or "未知",
            ),
        )
        print(
            "课堂防护已启用：PID %s，策略位 %s，注入路径 %s，会话数 %s，"
            "钩子失败位 0x%X，策略来源 %s"
            % (
                pid,
                result.get("flags"),
                inject_path or inject_mode,
                len(sessions),
                int(status.get("failed") or 0),
                status.get("source_label") or "未知",
            )
        )
        for item in result.get("skipped") or ():
            cli_log.LOG.warning("助手进程注入失败", GUARD_CATEGORY, str(item))
            print("[-] 助手进程注入失败：%s" % item)
        print("CLI 退出后防护继续运行；用 classroom guard --stop 停止")
        return 0
    # 没有动作时只保存/显示策略。
    _print_json({"guard_flags": flags, "extend": _extend_from_options(data_dir)})
    return 0


def _window_command(arguments, data_dir):
    """课堂窗口配置与假全屏切换。"""
    updates = []
    if arguments.window_auto_repair is not None:
        updates.append((SETTINGS_AUTO_REPAIR, _on_off(arguments.window_auto_repair)))
    if arguments.window_interval is not None:
        if not INTERVAL_RANGE[0] <= arguments.window_interval <= INTERVAL_RANGE[1]:
            cli_log.LOG.warning("课堂窗口参数错误", CATEGORY, "扫描间隔超出范围")
            print("[-] 扫描间隔必须在 %d-%d 秒之间" % INTERVAL_RANGE)
            return 2
        updates.append((SETTINGS_INTERVAL, arguments.window_interval))
    if arguments.window_allow_top is not None:
        updates.append((SETTINGS_ALLOW_TOP, _on_off(arguments.window_allow_top)))
    if arguments.window_include_fullscreen is not None:
        updates.append(
            (SETTINGS_INCLUDE_FULLSCREEN, _on_off(arguments.window_include_fullscreen))
        )
    if arguments.fake_full:
        if updates:
            print("[-] --fake-full 不能与窗口配置选项同时使用")
            return 2
        try:
            result = classroom.toggle_fake_full(data_dir)
        except (OSError, RuntimeError) as error:
            cli_log.LOG.warning("切换假全屏失败", CATEGORY, str(error))
            print("[-] %s" % error)
            return 1
        if arguments.json:
            _print_json(result)
        else:
            print("假全屏已%s" % ("开启" if result.get("enabled") else "关闭"))
        return 0
    for key, value in updates:
        result = classroom.save_option(key, value, data_dir)
        if not result.get("ok"):
            raise RuntimeError(result.get("message") or "课堂窗口设置保存失败")
    current = classroom.load_options(data_dir)
    if arguments.json:
        _print_json(
            {
                "auto_repair": bool(current.get("auto_repair")),
                "interval": int(current.get("interval") or 3),
                "allow_top": bool(current.get("allow_top")),
                "include_fullscreen": bool(current.get("include_fullscreen")),
            }
        )
        return 0
    if updates:
        print("课堂窗口设置已保存")
    print(
        "自动修复：%s；扫描间隔：%s 秒；允许广播窗口置顶：%s；处理铺满屏幕窗口：%s"
        % (
            "开" if current.get("auto_repair") else "关",
            current.get("interval"),
            "开" if current.get("allow_top") else "关",
            "开" if current.get("include_fullscreen") else "关",
        )
    )
    return 0


def _password_command(arguments, data_dir):
    result = classroom.read_password(force=arguments.force_knock)
    if result.get("password"):
        print(result["password"])
        cli_log.LOG.info("破解密码", CATEGORY, "来源：%s" % result.get("source"))
        return 0
    message = result.get("error") or "没有读到解锁密码"
    cli_log.LOG.warning("破解密码失败", CATEGORY, message)
    print("[-] %s" % message)
    return 1


def register(commands, defaults):
    """注册 classroom guard/password 两组子命令。"""
    guard_command = commands.add_parser(
        "guard",
        help="课堂防护：启停、策略、状态、爆破与解除网络控制",
        description="不带动作时显示当前策略；--start 注入后 CLI 退出仍继续运行。",
    )
    guard_command.set_defaults(**dict(defaults))
    guard_actions = guard_command.add_mutually_exclusive_group()
    guard_actions.add_argument("--start", action="store_true", help="启用课堂防护")
    guard_actions.add_argument(
        "--stop", action="store_true", help="停止防护钩子（模块映射保留到学生端退出）"
    )
    guard_actions.add_argument(
        "--status", action="store_true", help="查看模块、心跳与钩子安装状态"
    )
    guard_actions.add_argument("--boom", action="store_true", help="通知注入端退出")
    guard_actions.add_argument(
        "--force-stop", action="store_true", help="强制卸载注入端"
    )
    guard_actions.add_argument(
        "--unlock-keyboard", action="store_true", help="解锁被极域锁定的键盘与鼠标"
    )
    guard_actions.add_argument(
        "--unload-netfilter", action="store_true", help="停止并删除 TDNetFilter"
    )
    guard_actions.add_argument(
        "--startup-hook",
        choices=("on", "off"),
        help="学生端启动时自动加载防护（把 GuardX86.dll 安装为 LibTDAjust.dll）",
    )
    guard_command.add_argument("--flags", type=int, help="直接指定防护位掩码")
    guard_command.add_argument("--allow-monitor", choices=("on", "off"))
    guard_command.add_argument("--allow-control", choices=("on", "off"))
    guard_command.add_argument("--block-close", choices=("on", "off"))
    guard_command.add_argument("--block-terminate", choices=("on", "off"))
    guard_command.add_argument("--monitor-run", choices=("on", "off"))
    guard_command.add_argument("--band-all", choices=("on", "off"))
    guard_command.add_argument("--hide-window", choices=("on", "off"))
    guard_command.add_argument(
        "--auto-repair", choices=("on", "off"), help="是否自动修复课堂窗口"
    )
    guard_command.add_argument("--json", action="store_true", help="输出 JSON")

    password = commands.add_parser("password", help="破解极域的密码：读取解锁/卸载密码")
    password.set_defaults(**dict(defaults))
    password.add_argument(
        "--force-knock", action="store_true", help="跳过明文，强制按 Knock1 解密"
    )

    window = commands.add_parser(
        "window",
        help="课堂窗口：自动修复开关、扫描间隔、置顶与假全屏",
        description="不带修改选项时显示当前课堂窗口配置；--fake-full 翻转假全屏。",
    )
    window.set_defaults(**dict(defaults))
    window.add_argument(
        "--auto-repair", dest="window_auto_repair", choices=("on", "off")
    )
    window.add_argument(
        "--interval", dest="window_interval", type=int, metavar="SECONDS"
    )
    window.add_argument("--allow-top", dest="window_allow_top", choices=("on", "off"))
    window.add_argument(
        "--include-fullscreen", dest="window_include_fullscreen", choices=("on", "off")
    )
    window.add_argument("--fake-full", action="store_true", help="翻转假全屏状态")
    window.add_argument("--json", action="store_true", help="输出 JSON")


def run_command(arguments):
    """按 classroom 子命令分发。"""
    data_dir = None
    if arguments.command == "guard":
        return _guard_command(arguments, data_dir)
    if arguments.command == "password":
        return _password_command(arguments, data_dir)
    if arguments.command == "window":
        return _window_command(arguments, data_dir)
    raise RuntimeError("未知的课堂助手子命令：%s" % arguments.command)
