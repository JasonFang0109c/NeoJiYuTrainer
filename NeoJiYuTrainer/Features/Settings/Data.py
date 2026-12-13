"""窗口设置的持久化键、默认值与平台能力规则。"""

import sys

SETTINGS_FILE_NAME = "NeoJiYuTrainer.ini"

USAGE_NOTICE_ACCEPTED_SETTINGS_KEY = "gui/notice/accepted"

CLOSE_BEHAVIOR_SETTINGS_KEY = "gui/window/close_behavior"

FIRST_CLOSE_PROMPT_SETTINGS_KEY = "gui/window/first_close_prompt_shown"

WINDOW_GEOMETRY_SETTINGS_KEY = "gui/window/geometry"

NAVIGATION_EXPANDED_SETTINGS_KEY = "gui/window/navigation_expanded"

DEFAULT_NAVIGATION_EXPANDED = False

HOTKEY_SHOW_HIDE_SETTINGS_KEY = "gui/hotkey/show_hide"

HOTKEY_FAKE_FULL_SETTINGS_KEY = "gui/hotkey/fake_full"

DEFAULT_HOTKEY_SHOW_HIDE = "Ctrl+Alt+D"

DEFAULT_HOTKEY_FAKE_FULL = "Ctrl+Alt+F"

WINDOW_MATERIAL_SETTINGS_KEY = "gui/window/material"

MICA_SETTINGS_KEY = "gui/window/mica_enabled"

MATERIAL_MICA = "mica"

MATERIAL_ACRYLIC = "acrylic"

MATERIAL_SOLID = "solid"

WINDOW_MATERIALS = (MATERIAL_MICA, MATERIAL_ACRYLIC, MATERIAL_SOLID)

WINDOW_MATERIAL_LABELS = {
    MATERIAL_MICA: "Mica（云母）",
    MATERIAL_ACRYLIC: "Acrylic（亚克力）",
    MATERIAL_SOLID: "纯色（无材质）",
}

DEFAULT_WINDOW_MATERIAL = MATERIAL_MICA

THEME_ACCENT_SETTINGS_KEY = "gui/theme/accent"

ACCENT_SYSTEM = "system"

ACCENT_BLUE = "blue"

ACCENT_ORANGE = "orange"

THEME_ACCENTS = (ACCENT_SYSTEM, ACCENT_BLUE, ACCENT_ORANGE)

THEME_ACCENT_LABELS = {
    ACCENT_SYSTEM: "跟随系统",
    ACCENT_BLUE: "蓝色",
    ACCENT_ORANGE: "橙色",
}

DEFAULT_THEME_ACCENT = ACCENT_BLUE

SWITCH_TRUE_VALUES = ("true", "1", "yes", "on")

SWITCH_FALSE_VALUES = ("false", "0", "no", "off")

DEFAULT_DISABLE_DRIVER = False

DISABLE_DRIVER_SETTINGS_KEY = "core/app/disable_driver"

SELF_PROTECT_SETTINGS_KEY = "core/app/self_protect"

DEFAULT_SELF_PROTECT = True

AUTO_FORCE_KILL_SETTINGS_KEY = "core/app/auto_force_kill"

DEFAULT_AUTO_FORCE_KILL = False

SHOW_TRAY_ICON_SETTINGS_KEY = "core/app/show_tray_icon"

DEFAULT_SHOW_TRAY_ICON = True

DISABLE_WATCHDOG_SETTINGS_KEY = "core/app/disable_watchdog"

DEFAULT_DISABLE_WATCHDOG = False

# 上游的“启用控制器”默认勾选：程序一起来就开始接管学生端。本项目对应的是
# 课堂防护，默认跟随上游打开。
AUTO_GUARD_SETTINGS_KEY = "core/app/auto_guard"

DEFAULT_AUTO_GUARD = True

# 运行日志写入阈值；GUI 与命令行共用，默认 INFO。
LOG_LEVEL_SETTINGS_KEY = "core/app/log_level"

INJECT_MASTER_HELPER_SETTINGS_KEY = "core/app/inject_master_helper"

DEFAULT_INJECT_MASTER_HELPER = False

INJECT_PROC_HELPER_SETTINGS_KEY = "core/app/inject_proc_helper"

DEFAULT_INJECT_PROC_HELPER = False

KILL_MODE_SETTINGS_KEY = "core/app/kill_mode"

KILL_MODE_TERMINATE = "TerminateProcess"

KILL_MODE_NT = "NtTerminateProcess"

KILL_MODE_KERNEL = "KernelMode"

KILL_MODES = (KILL_MODE_TERMINATE, KILL_MODE_NT, KILL_MODE_KERNEL)

KILL_MODE_LABELS = {
    KILL_MODE_TERMINATE: "TerminateProcess（用户态，最温和）",
    KILL_MODE_NT: "NtTerminateProcess（原生调用，推荐）",
    KILL_MODE_KERNEL: "KernelMode（内核驱动强杀）",
}

DEFAULT_KILL_MODE = KILL_MODE_NT

INJECT_MODE_SETTINGS_KEY = "core/app/inject_mode"

INJECT_MODE_AUTO = "Auto"

INJECT_MODE_REMOTE_THREAD = "RemoteThread"

INJECT_MODE_NT_CREATE_THREAD = "NtCreateThread"

INJECT_MODE_QUEUE_APC = "QueueUserAPC"

INJECT_MODES = (
    INJECT_MODE_AUTO,
    INJECT_MODE_REMOTE_THREAD,
    INJECT_MODE_NT_CREATE_THREAD,
    INJECT_MODE_QUEUE_APC,
)

INJECT_MODE_LABELS = {
    INJECT_MODE_AUTO: "自动（32 位用同位数注入器，64 位用远程线程，推荐）",
    INJECT_MODE_REMOTE_THREAD: "远程线程（CreateRemoteThread）",
    INJECT_MODE_NT_CREATE_THREAD: "原生线程（NtCreateThreadEx，绕开 kernel32 钩子）",
    INJECT_MODE_QUEUE_APC: "线程 APC（QueueUserAPC，不新建线程）",
}

DEFAULT_INJECT_MODE = INJECT_MODE_AUTO

# 学生端启动时自动加载防护：把 GuardX86.dll 复制成极域目录里的
# LibTDAjust.dll，学生端下次启动就会带着防护起来（对应上游的替换桩）。
STARTUP_HOOK_SETTINGS_KEY = "core/app/startup_hook"

DEFAULT_STARTUP_HOOK = False

TOP_MOST_SETTINGS_KEY = "gui/window/top_most"

DEFAULT_TOP_MOST = False

CLOSE_BEHAVIOR_TRAY = "tray"

CLOSE_BEHAVIOR_QUIT = "quit"

DEFAULT_CLOSE_BEHAVIOR = CLOSE_BEHAVIOR_TRAY

CLOSE_BEHAVIOR_LABELS = {
    CLOSE_BEHAVIOR_TRAY: "保留在系统托盘",
    CLOSE_BEHAVIOR_QUIT: "直接退出",
}


def normalize_close_behavior(value):
    """把设置值转换为受支持的关闭窗口行为。"""
    text = str(value or "").strip()
    aliases = {
        CLOSE_BEHAVIOR_TRAY: CLOSE_BEHAVIOR_TRAY,
        CLOSE_BEHAVIOR_QUIT: CLOSE_BEHAVIOR_QUIT,
        CLOSE_BEHAVIOR_LABELS[CLOSE_BEHAVIOR_TRAY]: CLOSE_BEHAVIOR_TRAY,
        CLOSE_BEHAVIOR_LABELS[CLOSE_BEHAVIOR_QUIT]: CLOSE_BEHAVIOR_QUIT,
    }
    try:
        return aliases[text.casefold()]
    except KeyError as error:
        raise ValueError("关闭窗口行为无效：%s" % text) from error


def normalize_switch(value, default):
    """把设置里的开关值转换为布尔值，无法识别时退回默认值。

    Args:
        value: 从 ``NeoJiYuTrainer.ini`` 读出的原始值，可能是布尔、字符串或 ``None``。
        default: 配置缺失或格式非法时使用的默认状态。

    Returns:
        bool: 归一化后的开关状态。
    """
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    text = str(value).strip().casefold()
    if text in SWITCH_TRUE_VALUES:
        return True
    if text in SWITCH_FALSE_VALUES:
        return False
    return default


def normalize_kill_mode(value):
    """把设置值转换为受支持的结束进程方式。

    Args:
        value: 从 ``NeoJiYuTrainer.ini`` 读出的方式标识或显示名。

    Returns:
        str: ``KILL_MODES`` 中的标识，无法识别时退回默认的原生调用。
    """
    text = str(value or "").strip()
    for mode in KILL_MODES:
        if text == mode or text.casefold() == KILL_MODE_LABELS[mode].casefold():
            return mode
    return DEFAULT_KILL_MODE


def normalize_inject_mode(value):
    """把设置值转换为受支持的注入方式。

    Args:
        value: 从 ``NeoJiYuTrainer.ini`` 读出的方式标识或显示名。

    Returns:
        str: ``INJECT_MODES`` 中的标识，无法识别时退回默认的自动。
    """
    text = str(value or "").strip()
    for mode in INJECT_MODES:
        if text == mode or text.casefold() == INJECT_MODE_LABELS[mode].casefold():
            return mode
    return DEFAULT_INJECT_MODE


def normalize_theme_accent(value):
    """把设置值转换为受支持的主题色。

    Args:
        value: 从 ``NeoJiYuTrainer.ini`` 读出的主题色标识或显示名。

    Returns:
        str: ``THEME_ACCENTS`` 中的标识，无法识别时退回默认的蓝色。
    """
    text = str(value or "").strip().casefold()
    for accent in THEME_ACCENTS:
        if text in (accent, THEME_ACCENT_LABELS[accent].casefold()):
            return accent
    return DEFAULT_THEME_ACCENT


def _windows_build():
    """返回 Windows 内部版本号，非 Windows 系统返回 0。"""
    if sys.platform != "win32":
        return 0
    try:
        return sys.getwindowsversion().build
    except AttributeError, ValueError:
        return 0


def mica_available():
    """判断当前系统能否给窗口加上云母材质。

    云母由 DWM 按桌面壁纸采样，只在 Windows 11（build 22000）及以上提供。

    Returns:
        bool: 系统支持云母时为 ``True``。
    """
    return _windows_build() >= 22000


def acrylic_available():
    """判断当前系统能否给窗口加上亚克力材质。

    亚克力由 DWM 实时模糊窗口下方的内容，从 Windows 10 1809（build 17763）
    开始提供，比云母的适用范围更宽。

    Returns:
        bool: 系统支持亚克力时为 ``True``。
    """
    return _windows_build() >= 17763


def window_material_available(material):
    """判断某个窗口材质在当前系统上是否可用。

    Args:
        material: ``WINDOW_MATERIALS`` 中的材质标识。

    Returns:
        bool: 该材质可用时为 ``True``；纯色不依赖系统能力，恒为 ``True``。
    """
    if material == MATERIAL_MICA:
        return mica_available()
    if material == MATERIAL_ACRYLIC:
        return acrylic_available()
    return material == MATERIAL_SOLID


def normalize_window_material(value, legacy_switch=None):
    """把设置值转换为受支持的窗口材质。

    Args:
        value: 从 ``NeoJiYuTrainer.ini`` 读出的材质标识或显示名。
        legacy_switch: 旧版“背景模糊”开关状态；只在 ``value`` 缺失时使用，
            ``True`` 视为云母，``False`` 视为纯色。

    Returns:
        str: ``WINDOW_MATERIALS`` 中的材质标识，无法识别时退回默认材质。
    """
    text = str(value or "").strip().casefold()
    for material in WINDOW_MATERIALS:
        if text in (material, WINDOW_MATERIAL_LABELS[material].casefold()):
            return material
    if value is None and legacy_switch is not None:
        return MATERIAL_MICA if legacy_switch else MATERIAL_SOLID
    return DEFAULT_WINDOW_MATERIAL
