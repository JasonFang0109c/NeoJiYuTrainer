# SPDX-License-Identifier: MIT
"""设置命令行：查看与修改 CLI 与 GUI 共用的配置。

外观、快捷键、日志等级与驱动操作与图形界面使用同一份
``NeoJiYuTrainer.ini``；设置写入后由 GUI 下次启动时生效，驱动操作则立即执行。
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from contextlib import suppress
from pathlib import Path

from NeoJiYuTrainer.Features.Classroom import Service as classroom
from NeoJiYuTrainer.Features.Classroom.Data import (
    INTERVAL_RANGE,
    SETTINGS_ALLOW_RUN,
    SETTINGS_ALLOW_TOP,
    SETTINGS_AUTO_REPAIR,
    SETTINGS_BAND_ALL_RUN,
    SETTINGS_GUARD_FLAGS,
    SETTINGS_HIDE_CONTROL_WINDOW,
    SETTINGS_INCLUDE_FULLSCREEN,
    SETTINGS_INTERVAL,
)
from NeoJiYuTrainer.Features.Logs.Data import (
    DEFAULT_LOG_LEVEL,
    LOG_LEVELS,
    normalize_log_level,
)
from NeoJiYuTrainer.Features.Settings.Data import (
    AUTO_FORCE_KILL_SETTINGS_KEY,
    AUTO_GUARD_SETTINGS_KEY,
    CLOSE_BEHAVIOR_SETTINGS_KEY,
    DEFAULT_CLOSE_BEHAVIOR,
    DEFAULT_HOTKEY_FAKE_FULL,
    DEFAULT_HOTKEY_SHOW_HIDE,
    DEFAULT_THEME_ACCENT,
    DEFAULT_TOP_MOST,
    DEFAULT_WINDOW_MATERIAL,
    DISABLE_DRIVER_SETTINGS_KEY,
    DISABLE_WATCHDOG_SETTINGS_KEY,
    HOTKEY_FAKE_FULL_SETTINGS_KEY,
    HOTKEY_SHOW_HIDE_SETTINGS_KEY,
    INJECT_MASTER_HELPER_SETTINGS_KEY,
    INJECT_MODE_AUTO,
    INJECT_MODE_NT_CREATE_THREAD,
    INJECT_MODE_QUEUE_APC,
    INJECT_MODE_REMOTE_THREAD,
    INJECT_MODE_SETTINGS_KEY,
    INJECT_PROC_HELPER_SETTINGS_KEY,
    KILL_MODE_KERNEL,
    KILL_MODE_NT,
    KILL_MODE_SETTINGS_KEY,
    KILL_MODE_TERMINATE,
    LOG_LEVEL_SETTINGS_KEY,
    SELF_PROTECT_SETTINGS_KEY,
    SHOW_TRAY_ICON_SETTINGS_KEY,
    STARTUP_HOOK_SETTINGS_KEY,
    THEME_ACCENT_SETTINGS_KEY,
    THEME_ACCENTS,
    TOP_MOST_SETTINGS_KEY,
    WINDOW_MATERIAL_SETTINGS_KEY,
    WINDOW_MATERIALS,
    normalize_close_behavior,
    normalize_inject_mode,
    normalize_kill_mode,
    normalize_theme_accent,
    normalize_window_material,
)
from NeoJiYuTrainer.Features.Settings.Service import (
    advanced_options,
    portable_settings,
    save_advanced_option,
)
from NeoJiYuTrainer.Shared import Crash
from NeoJiYuTrainer.Shared.Logs import Cli as cli_log
from NeoJiYuTrainer.Shared.Logs.Levels import FORCED_LEVEL
from NeoJiYuTrainer.Shared.Paths import clear_data_dir, portable_data_dir
from NeoJiYuTrainer.System.Windows.DriverLoader import (
    DriverSession,
    default_driver_path,
    driver_policy_note,
    kernel_kill,
)
from NeoJiYuTrainer.System.Windows.Hotkey import parse_hotkey

CATEGORY = "设置"
BOOL_KEYS = frozenset(
    (
        DISABLE_DRIVER_SETTINGS_KEY,
        SELF_PROTECT_SETTINGS_KEY,
        AUTO_FORCE_KILL_SETTINGS_KEY,
        SHOW_TRAY_ICON_SETTINGS_KEY,
        DISABLE_WATCHDOG_SETTINGS_KEY,
        INJECT_MASTER_HELPER_SETTINGS_KEY,
        INJECT_PROC_HELPER_SETTINGS_KEY,
        AUTO_GUARD_SETTINGS_KEY,
        STARTUP_HOOK_SETTINGS_KEY,
        SETTINGS_AUTO_REPAIR,
        SETTINGS_ALLOW_TOP,
        SETTINGS_INCLUDE_FULLSCREEN,
        SETTINGS_HIDE_CONTROL_WINDOW,
        SETTINGS_ALLOW_RUN,
        SETTINGS_BAND_ALL_RUN,
    )
)
INT_KEYS = frozenset((SETTINGS_INTERVAL, SETTINGS_GUARD_FLAGS))
KNOWN_KEYS = frozenset(
    BOOL_KEYS
    | INT_KEYS
    | {
        KILL_MODE_SETTINGS_KEY,
        INJECT_MODE_SETTINGS_KEY,
        LOG_LEVEL_SETTINGS_KEY,
    }
)
CLASSROOM_OPTION_KEYS = frozenset(
    {
        SETTINGS_AUTO_REPAIR,
        SETTINGS_INTERVAL,
        SETTINGS_ALLOW_TOP,
        SETTINGS_INCLUDE_FULLSCREEN,
        SETTINGS_HIDE_CONTROL_WINDOW,
        SETTINGS_ALLOW_RUN,
        SETTINGS_BAND_ALL_RUN,
        SETTINGS_GUARD_FLAGS,
    }
)
KILL_MODE_ALIASES = {
    "terminate": KILL_MODE_TERMINATE,
    "nt": KILL_MODE_NT,
    "kernel": KILL_MODE_KERNEL,
}
INJECT_MODE_ALIASES = {
    "auto": INJECT_MODE_AUTO,
    "remote": INJECT_MODE_REMOTE_THREAD,
    "nt": INJECT_MODE_NT_CREATE_THREAD,
    "apc": INJECT_MODE_QUEUE_APC,
}


def _parse_value(text):
    """把命令行值转成布尔/整数/字符串。"""
    lowered = str(text).strip().lower()
    if lowered in {"on", "true", "yes", "1"}:
        return True
    if lowered in {"off", "false", "no", "0"}:
        return False
    try:
        return int(text)
    except TypeError, ValueError:
        return str(text)


def _print_json(data):
    print(json.dumps(data, ensure_ascii=False, indent=2, default=str))


def register(commands, defaults):
    """注册 settings show/set。"""
    show = commands.add_parser("show", help="查看当前设置")
    show.set_defaults(**dict(defaults))
    show.add_argument("--json", action="store_true", help="输出 JSON")

    setter = commands.add_parser("set", help="修改一项设置")
    setter.set_defaults(**dict(defaults))
    setter.add_argument("key", nargs="?", help="设置键，例如 core/app/kill_mode")
    setter.add_argument("value", nargs="?", help="设置值")
    setter.add_argument("--kill-mode", choices=("terminate", "nt", "kernel"))
    setter.add_argument("--inject-mode", choices=("auto", "remote", "nt", "apc"))
    for name, text in (
        ("auto-guard", "启动时自动启用课堂防护"),
        ("disable-watchdog", "禁用防护心跳"),
        ("auto-force-kill", "失联时自动重启主程序并退出注入端"),
        ("disable-driver", "禁用内核驱动"),
        ("self-protect", "驱动层自我保护"),
    ):
        setter.add_argument("--" + name, choices=("on", "off"), help=text)

    appearance = commands.add_parser("appearance", help="修改窗口外观与窗口行为")
    appearance.set_defaults(**dict(defaults))
    appearance.add_argument("--accent", choices=THEME_ACCENTS, help="主题色")
    appearance.add_argument("--material", choices=WINDOW_MATERIALS, help="窗口材质")
    appearance.add_argument(
        "--close-behavior", choices=("tray", "quit"), help="关闭窗口行为"
    )
    appearance.add_argument(
        "--top-most", choices=("on", "off"), help="主窗口是否始终置顶"
    )

    hotkey = commands.add_parser("hotkey", help="修改全局快捷键")
    hotkey.set_defaults(**dict(defaults))
    hotkey.add_argument("--show-hide", help="快速显示/隐藏窗口，留空表示禁用")
    hotkey.add_argument("--fake-full", help="紧急全屏，留空表示禁用")

    log_level = commands.add_parser("log-level", help="修改运行日志等级")
    log_level.set_defaults(**dict(defaults))
    log_level.add_argument("level", choices=tuple(str(level) for level in LOG_LEVELS))

    driver = commands.add_parser("driver", help="安装、停止驱动或内核强杀")
    driver.set_defaults(**dict(defaults))
    driver_actions = driver.add_mutually_exclusive_group(required=True)
    driver_actions.add_argument("--start", action="store_true", help="安装并启用驱动")
    driver_actions.add_argument("--stop", action="store_true", help="停止并卸载驱动")
    driver_actions.add_argument("--kill", type=int, metavar="PID", help="内核强杀进程")

    clear_data = commands.add_parser("clear-data", help="删除本地 Data 数据目录")
    clear_data.set_defaults(**dict(defaults))
    clear_data.add_argument("--yes", action="store_true", help="确认删除，不能撤销")

    uninstall = commands.add_parser(
        "uninstall", help="卸载软件：停止防护与驱动并删除 EXE"
    )
    uninstall.set_defaults(**dict(defaults))
    uninstall.add_argument("--yes", action="store_true", help="确认卸载，不能撤销")


def _save_option(key, value):
    """保存一项设置并打印结果，返回是否成功。"""
    result = save_advanced_option(key, value)
    if not result["ok"]:
        cli_log.LOG.error(
            "修改设置失败",
            CATEGORY,
            "键：%s；值：%s；原因：%s" % (key, value, result["message"]),
        )
        print("[-] %s：%s" % (key, result["message"]))
        return False
    cli_log.LOG.info("修改设置", CATEGORY, "%s = %s" % (key, value))
    print("%s = %s" % (key, value))
    return True


def _run_appearance(arguments):
    """保存外观与窗口行为设置，GUI 下次启动时生效。"""
    updates = []
    if arguments.accent:
        updates.append(
            (THEME_ACCENT_SETTINGS_KEY, normalize_theme_accent(arguments.accent))
        )
    if arguments.material:
        updates.append(
            (
                WINDOW_MATERIAL_SETTINGS_KEY,
                normalize_window_material(arguments.material),
            )
        )
    if arguments.close_behavior:
        updates.append(
            (
                CLOSE_BEHAVIOR_SETTINGS_KEY,
                normalize_close_behavior(arguments.close_behavior),
            )
        )
    if arguments.top_most is not None:
        updates.append((TOP_MOST_SETTINGS_KEY, arguments.top_most == "on"))
    if not updates:
        cli_log.LOG.warning("修改外观失败", CATEGORY, "未提供任何外观选项")
        print("settings appearance 至少需要一个外观选项")
        return 1
    for key, value in updates:
        if not _save_option(key, value):
            return 1
    return 0


def _run_hotkey(arguments):
    """保存全局快捷键；空字符串表示禁用。"""
    updates = []
    for attr, key in (
        ("show_hide", HOTKEY_SHOW_HIDE_SETTINGS_KEY),
        ("fake_full", HOTKEY_FAKE_FULL_SETTINGS_KEY),
    ):
        text = getattr(arguments, attr)
        if text is None:
            continue
        text = str(text).strip()
        if text and parse_hotkey(text) is None:
            cli_log.LOG.warning("快捷键格式无效", CATEGORY, "按键：%s" % text)
            print("[-] 快捷键格式无效：%s；示例：Ctrl+Alt+D" % text)
            return 1
        updates.append((key, text))
    if not updates:
        cli_log.LOG.warning("修改快捷键失败", CATEGORY, "未提供任何快捷键选项")
        print("settings hotkey 至少需要 --show-hide 或 --fake-full")
        return 1
    for key, value in updates:
        if not _save_option(key, value):
            return 1
    print("快捷键已保存，GUI 下次启动时生效")
    return 0


def _run_log_level(arguments):
    """保存运行日志等级。"""
    if FORCED_LEVEL:
        cli_log.LOG.warning(
            "修改日志等级被拒绝", CATEGORY, "调试版固定为 %s" % FORCED_LEVEL
        )
        print("调试版固定记录 %s 及以上，不能修改日志等级" % FORCED_LEVEL)
        return 1
    try:
        value = str(normalize_log_level(arguments.level))
    except ValueError as error:
        cli_log.LOG.warning("日志等级无效", CATEGORY, str(error))
        print("[-] %s" % error)
        return 1
    if not _save_option(LOG_LEVEL_SETTINGS_KEY, value):
        return 1
    print("运行日志等级已保存，GUI 下次启动时生效")
    return 0


def _run_driver(arguments):
    """安装/停止驱动或执行内核强杀。"""
    cli_log.LOG.debug(
        "驱动操作开始",
        CATEGORY,
        "动作：%s；PID：%s"
        % (
            "start" if arguments.start else ("stop" if arguments.stop else "kill"),
            getattr(arguments, "kill", None),
        ),
    )
    try:
        if arguments.start:
            path = default_driver_path()
            if not path.is_file():
                raise OSError("驱动文件不存在：%s" % path)
            session = DriverSession()
            try:
                session.install()
                session.open()
                status = session.status()
            finally:
                session.close()
            cli_log.LOG.info(
                "驱动已启用",
                CATEGORY,
                "受保护进程：%d；回调：%s；清理：%s"
                % (
                    status.protected_count,
                    status.callback_active,
                    status.monitor_active,
                ),
            )
            print(
                "已启用驱动：保护 %d 个进程，回调=%s，清理=%s"
                % (
                    status.protected_count,
                    status.callback_active,
                    status.monitor_active,
                )
            )
        elif arguments.stop:
            DriverSession().uninstall()
            cli_log.LOG.info("驱动已停止并卸载", CATEGORY)
            print("已停止并卸载驱动服务")
        else:
            pid = int(arguments.kill)
            if pid <= 0:
                raise ValueError("PID 必须大于 0")
            if not kernel_kill(pid):
                raise OSError("驱动未加载或进程仍在运行")
            cli_log.LOG.info("内核强杀已确认", CATEGORY, "PID：%d" % pid)
            print("已确认结束 PID %d" % pid)
    except (OSError, ValueError) as error:
        note = driver_policy_note()
        cli_log.LOG.error(
            "驱动操作失败",
            CATEGORY,
            "%s%s" % (error, "；策略：" + note if note else ""),
        )
        print("[-] %s%s" % (error, "（%s）" % note if note else ""))
        return 1
    return 0


def _run_clear_data(arguments):
    """删除本地 Data 目录里的用户数据，保留已安装的驱动副本。"""
    target = portable_data_dir()
    if not target.exists():
        cli_log.LOG.debug("清除数据跳过", CATEGORY, "数据目录不存在：%s" % target)
        print("数据目录不存在：%s" % target)
        return 0
    resolved = target.resolve()
    if resolved == Path(resolved.anchor) or resolved == Path.cwd().resolve():
        cli_log.LOG.error("拒绝删除非数据目录路径", CATEGORY, str(resolved))
        print("[-] 拒绝删除非数据目录路径：%s" % resolved)
        return 1
    if not arguments.yes:
        cli_log.LOG.warning("清除数据未确认", CATEGORY, "目录：%s" % resolved)
        print("将删除数据目录：%s" % resolved)
        print("设备备注、设置与运行日志都会丢失，此操作不能撤销；确认请加 --yes")
        return 1
    # Windows 上已打开的日志句柄会阻止删除，先关掉命令行日志；删除成功后
    # 连路径也清掉，避免命令行收尾日志把 Data/Log 重新建出来。
    with suppress(OSError):
        cli_log.LOG.close()
    Crash.close()
    driver_copy = resolved / "Driver" / "JiYuGuardDriver.sys"
    keeps_driver = driver_copy.is_file()
    try:
        clear_data_dir(resolved)
    except OSError as error:
        cli_log.LOG.error(
            "清除数据失败", CATEGORY, "目录：%s；原因：%s" % (resolved, error)
        )
        print("[-] 清除数据失败：%s" % error)
        return 1
    cli_log.configure(None)
    print("已清除数据目录：%s" % resolved)
    if keeps_driver:
        print("已安装的内核驱动副本保留在：%s" % driver_copy.parent)
    return 0


def _run_uninstall(arguments):
    """停止课堂防护与驱动，并在退出后删除 EXE；Data 目录保留。"""
    frozen = bool(getattr(sys, "frozen", False))
    exe = Path(sys.executable).resolve() if frozen else None
    if not arguments.yes:
        cli_log.LOG.warning("卸载软件未确认", CATEGORY, "EXE：%s" % exe)
        print("将停止课堂防护与 JiyuGuard 驱动服务")
        if exe is not None:
            print("并在本命令退出后删除：%s" % exe)
        else:
            print("当前是源码运行，不会删除 Python 解释器")
        print("Data 目录会保留；确认请加 --yes")
        return 1
    errors = []
    cli_log.LOG.info("卸载软件开始", CATEGORY, "EXE：%s" % exe)
    try:
        status = classroom.guard_status()
        if status.get("loaded"):
            classroom.stop_guard_pid(status.get("pid"))
            cli_log.LOG.info(
                "卸载软件停止课堂防护", CATEGORY, "PID：%s" % status.get("pid")
            )
            print("已停止课堂防护")
    except (OSError, RuntimeError) as error:
        errors.append("停止课堂防护失败：%s" % error)
    try:
        DriverSession().uninstall()
        cli_log.LOG.info("卸载软件停止驱动服务", CATEGORY)
        print("已停止并卸载驱动服务")
    except OSError as error:
        errors.append("卸载驱动服务失败：%s" % error)
    try:
        classroom.Native.close()
    except Exception as error:
        cli_log.LOG.debug("卸载软件关闭原生组件失败", CATEGORY, str(error))
    if exe is not None and exe.is_file():
        script = Path(tempfile.gettempdir()) / "NeoJiYuTrainer-uninstall.bat"
        lines = [
            "@echo off",
            "ping -n 3 127.0.0.1 >nul",
            'del /f /q "%s"' % exe,
            'del /f /q "%%~f0"',
        ]
        try:
            script.write_text("\r\n".join(lines) + "\r\n", encoding="mbcs")
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
                subprocess, "DETACHED_PROCESS", 0x8
            )
            subprocess.Popen(
                ["cmd.exe", "/c", str(script)],
                creationflags=flags,
                close_fds=True,
            )
            print("已安排退出后删除 EXE：%s" % exe)
        except OSError as error:
            errors.append("安排删除 EXE 失败：%s" % error)
    elif not frozen:
        print("源码运行，不删除解释器")
    for message in errors:
        cli_log.LOG.error("卸载软件失败项", CATEGORY, message)
        print("[-] %s" % message)
    if errors:
        return 1
    cli_log.LOG.info("卸载软件完成", CATEGORY, "Data 目录已保留")
    print("卸载完成；Data 目录已保留")
    return 0


def _normalize_set_value(key, raw):
    """按设置键校验并规范化通用 set 的值。"""
    if key == KILL_MODE_SETTINGS_KEY:
        text = str(raw).strip()
        return normalize_kill_mode(KILL_MODE_ALIASES.get(text.casefold(), text))
    if key == INJECT_MODE_SETTINGS_KEY:
        text = str(raw).strip()
        return normalize_inject_mode(INJECT_MODE_ALIASES.get(text.casefold(), text))
    if key == LOG_LEVEL_SETTINGS_KEY:
        if FORCED_LEVEL:
            raise ValueError(
                "调试版固定记录 %s 及以上，不能修改日志等级" % FORCED_LEVEL
            )
        level = normalize_log_level(raw)
        if level not in LOG_LEVELS:
            raise ValueError("正常版本只支持 INFO、WARNING、ERROR")
        return str(level)
    if key in INT_KEYS:
        try:
            value = int(str(raw).strip())
        except (TypeError, ValueError) as error:
            raise ValueError("%s 需要整数" % key) from error
        if key == SETTINGS_INTERVAL:
            if not INTERVAL_RANGE[0] <= value <= INTERVAL_RANGE[1]:
                raise ValueError("看护间隔必须在 %d-%d 秒之间" % INTERVAL_RANGE)
        elif not 0 <= value <= 15:
            raise ValueError("guard_flags 必须在 0-15 之间")
        return value
    value = _parse_value(raw)
    if key in BOOL_KEYS:
        if not isinstance(value, bool):
            raise ValueError("%s 需要 on/off（或 true/false）" % key)
        return value
    raise ValueError("未知设置键：%s" % key)


def _save_setting_update(key, value):
    """按设置所属模块保存；课堂键走课堂服务以同步宿主派生键与启动桩。"""
    if key == STARTUP_HOOK_SETTINGS_KEY:
        return classroom.set_startup_hook(bool(value))
    if key in CLASSROOM_OPTION_KEYS:
        return classroom.save_option(key, value)
    return save_advanced_option(key, value)


def run_command(arguments):
    """执行设置查看或修改。"""
    if arguments.command == "show":
        store = portable_settings()
        advanced = advanced_options()
        advanced.pop("top_most", None)
        classroom_values = classroom.load_options()
        # startup_hook 属于 core/app，高级配置里已经输出，不能在课堂助手
        # 段重复打印一个不存在的 core/classroom/startup_hook。
        classroom_values.pop("startup_hook", None)
        values = {
            "advanced": advanced,
            "classroom": classroom_values,
            "log_level": FORCED_LEVEL
            or store.value(LOG_LEVEL_SETTINGS_KEY, str(DEFAULT_LOG_LEVEL)),
            "gui": {
                "theme/accent": store.value(
                    THEME_ACCENT_SETTINGS_KEY, DEFAULT_THEME_ACCENT
                ),
                "window/material": store.value(
                    WINDOW_MATERIAL_SETTINGS_KEY, DEFAULT_WINDOW_MATERIAL
                ),
                "window/close_behavior": store.value(
                    CLOSE_BEHAVIOR_SETTINGS_KEY, DEFAULT_CLOSE_BEHAVIOR
                ),
                "window/top_most": store.value(TOP_MOST_SETTINGS_KEY, DEFAULT_TOP_MOST),
                "hotkey/show_hide": store.value(
                    HOTKEY_SHOW_HIDE_SETTINGS_KEY, DEFAULT_HOTKEY_SHOW_HIDE
                ),
                "hotkey/fake_full": store.value(
                    HOTKEY_FAKE_FULL_SETTINGS_KEY, DEFAULT_HOTKEY_FAKE_FULL
                ),
            },
        }
        if arguments.json:
            _print_json(values)
            return 0
        for name, value in values["advanced"].items():
            if name == "top_most":
                continue
            print("%-28s %s" % ("core/app/" + name, value))
        for name, value in values["classroom"].items():
            print("%-28s %s" % ("core/classroom/" + name, value))
        print("%-28s %s" % (LOG_LEVEL_SETTINGS_KEY, values["log_level"]))
        for name, value in values["gui"].items():
            print("%-28s %s" % ("gui/" + name, value))
        return 0
    if arguments.command == "clear-data":
        return _run_clear_data(arguments)
    if arguments.command == "uninstall":
        return _run_uninstall(arguments)
    if arguments.command == "appearance":
        return _run_appearance(arguments)
    if arguments.command == "hotkey":
        return _run_hotkey(arguments)
    if arguments.command == "log-level":
        return _run_log_level(arguments)
    if arguments.command == "driver":
        return _run_driver(arguments)

    updates = []
    if arguments.key:
        if arguments.key not in KNOWN_KEYS:
            raise RuntimeError(
                "未知设置键：%s；可先用 settings show 查看可用键" % arguments.key
            )
        if arguments.value is None:
            raise RuntimeError("settings set 需要同时提供键和值")
        updates.append(
            (arguments.key, _normalize_set_value(arguments.key, arguments.value))
        )
    for attr, key in (
        ("kill_mode", KILL_MODE_SETTINGS_KEY),
        ("inject_mode", INJECT_MODE_SETTINGS_KEY),
        ("auto_guard", AUTO_GUARD_SETTINGS_KEY),
        ("disable_watchdog", DISABLE_WATCHDOG_SETTINGS_KEY),
        ("auto_force_kill", AUTO_FORCE_KILL_SETTINGS_KEY),
        ("disable_driver", DISABLE_DRIVER_SETTINGS_KEY),
        ("self_protect", SELF_PROTECT_SETTINGS_KEY),
    ):
        value = getattr(arguments, attr, None)
        if value is None:
            continue
        if attr == "kill_mode":
            value = KILL_MODE_ALIASES.get(str(value).casefold(), value)
        elif attr == "inject_mode":
            value = INJECT_MODE_ALIASES.get(str(value).casefold(), value)
        else:
            value = _parse_value(value)
        updates.append((key, value))
    if not updates:
        raise RuntimeError("没有要修改的设置项")
    for key, value in updates:
        result = _save_setting_update(key, value)
        if not result["ok"]:
            cli_log.LOG.error(
                "修改设置失败",
                CATEGORY,
                "键：%s；值：%s；原因：%s" % (key, value, result["message"]),
            )
            print("[-] %s：%s" % (key, result["message"]))
            return 1
        cli_log.LOG.info("修改设置", CATEGORY, "%s = %s" % (key, value))
        print("%s = %s" % (key, value))
    return 0
