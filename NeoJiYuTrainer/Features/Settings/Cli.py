"""设置命令行：查看与修改影响 CLI 行为的 core/app、core/classroom 配置。

外观（主题、材质、窗口位置）不在 CLI 暴露，仍由 GUI 管理。设置写入与
GUI 共用同一份 ``settings.json``。
"""

from __future__ import annotations

import json

from NeoJiYuTrainer.Features.Classroom import Service as classroom
from NeoJiYuTrainer.Features.Settings.Data import (
    AUTO_FORCE_KILL_SETTINGS_KEY,
    AUTO_GUARD_SETTINGS_KEY,
    DISABLE_DRIVER_SETTINGS_KEY,
    DISABLE_WATCHDOG_SETTINGS_KEY,
    INJECT_MODE_NT_CREATE_THREAD,
    INJECT_MODE_QUEUE_APC,
    INJECT_MODE_REMOTE_THREAD,
    INJECT_MODE_SETTINGS_KEY,
    KILL_MODE_KERNEL,
    KILL_MODE_NT,
    KILL_MODE_SETTINGS_KEY,
    KILL_MODE_TERMINATE,
    SELF_PROTECT_SETTINGS_KEY,
)
from NeoJiYuTrainer.Features.Settings.Service import (
    advanced_options,
    save_advanced_option,
)
from NeoJiYuTrainer.Shared.Logs import Cli as cli_log

CATEGORY = "设置"
ALLOWED_PREFIXES = ("core/app/", "core/classroom/")
KILL_MODE_ALIASES = {
    "terminate": KILL_MODE_TERMINATE,
    "nt": KILL_MODE_NT,
    "kernel": KILL_MODE_KERNEL,
}
INJECT_MODE_ALIASES = {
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
    except (TypeError, ValueError):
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
    setter.add_argument("--inject-mode", choices=("remote", "nt", "apc"))
    for name, text in (
        ("auto-guard", "启动时自动启用课堂防护"),
        ("disable-watchdog", "禁用防护心跳"),
        ("auto-force-kill", "自动强杀"),
        ("disable-driver", "禁用内核驱动"),
        ("self-protect", "驱动层自我保护"),
    ):
        setter.add_argument("--" + name, choices=("on", "off"), help=text)


def run_command(arguments):
    """执行设置查看或修改。"""
    if arguments.command == "show":
        values = {
            "advanced": advanced_options(),
            "classroom": classroom.load_options(),
        }
        if arguments.json:
            _print_json(values)
            return 0
        for name, value in values["advanced"].items():
            print("%-28s %s" % ("core/app/" + name, value))
        for name, value in values["classroom"].items():
            print("%-28s %s" % ("core/classroom/" + name, value))
        return 0

    updates = []
    if arguments.key:
        if not any(arguments.key.startswith(prefix) for prefix in ALLOWED_PREFIXES):
            raise RuntimeError("只允许修改 core/app/ 与 core/classroom/ 下的设置")
        if arguments.value is None:
            raise RuntimeError("settings set 需要同时提供键和值")
        updates.append((arguments.key, _parse_value(arguments.value)))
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
        result = save_advanced_option(key, value)
        if not result["ok"]:
            print("[-] %s：%s" % (key, result["message"]))
            return 1
        cli_log.LOG.info("修改设置", CATEGORY, "%s = %s" % (key, value))
        print("%s = %s" % (key, value))
    return 0
