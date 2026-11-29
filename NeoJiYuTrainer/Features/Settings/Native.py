"""高级配置与快捷键的原生设置层：调用 ``JiYuTrainerX64.dll`` 里的 SettingHlp。

上游把配置写在 ``JiYuTrainer.ini`` 的 ``JTSettings`` 段，所有读写都经过
``SettingHlp``；本项目界面沿用 ``settings.json``，保存时再同步一份到 INI，
让照搬过来的 C++ 代码（``TrainerWorker.cpp`` 的 ``InitSettings``）读到同一份值。

DLL 缺失、没有初始化或写盘失败时都静默返回，不影响界面继续使用 JSON。
"""

from __future__ import annotations

import ctypes
import sys
from pathlib import Path

from NeoJiYuTrainer.Features.Classroom.Data import (
    SETTINGS_ALLOW_TOP,
    SETTINGS_INCLUDE_FULLSCREEN,
    SETTINGS_INTERVAL,
)
from NeoJiYuTrainer.Features.Settings.Data import (
    AUTO_FORCE_KILL_SETTINGS_KEY,
    DISABLE_DRIVER_SETTINGS_KEY,
    DISABLE_WATCHDOG_SETTINGS_KEY,
    INJECT_MASTER_HELPER_SETTINGS_KEY,
    INJECT_MODE_SETTINGS_KEY,
    INJECT_PROC_HELPER_SETTINGS_KEY,
    KILL_MODE_SETTINGS_KEY,
    SELF_PROTECT_SETTINGS_KEY,
    SHOW_TRAY_ICON_SETTINGS_KEY,
)
from NeoJiYuTrainer.Shared.Paths import portable_data_dir
from NeoJiYuTrainer.Shared.Resources import resource_path

__all__ = [
    "available",
    "get_bool",
    "get_int",
    "get_str",
    "has",
    "hotkey_to_key_code",
    "init",
    "mirror",
    "missing_message",
    "refresh_classroom",
    "set_bool",
    "set_int",
    "set_str",
]

DLL_NAMES = {8: "JiYuTrainerX64.dll", 4: "JiYuTrainerX86.dll"}
TEXT_LENGTH = 256

#: 本项目的配置键对应的上游 INI 键与写法。
#: 第二项是写进 INI 的函数：``bool`` 直写，``bool_not`` 取反再写，
#: ``str`` 原样写，``millis`` 把秒换成毫秒。
INI_KEYS = {
    DISABLE_DRIVER_SETTINGS_KEY: ("DisableDriver", "bool"),
    SELF_PROTECT_SETTINGS_KEY: ("SelfProtect", "bool"),
    AUTO_FORCE_KILL_SETTINGS_KEY: ("AutoForceKill", "bool"),
    SHOW_TRAY_ICON_SETTINGS_KEY: ("DoNotShowTrayIcon", "bool_not"),
    DISABLE_WATCHDOG_SETTINGS_KEY: ("ForceDisableWatchDog", "bool"),
    INJECT_MASTER_HELPER_SETTINGS_KEY: ("InjectMasterHelper", "bool"),
    INJECT_PROC_HELPER_SETTINGS_KEY: ("InjectProcHelper64", "bool"),
    KILL_MODE_SETTINGS_KEY: ("KillProcess", "str"),
    INJECT_MODE_SETTINGS_KEY: ("InjectMode", "str"),
    SETTINGS_INTERVAL: ("CKInterval", "millis"),
    SETTINGS_ALLOW_TOP: ("AllowGbTop", "bool"),
    SETTINGS_INCLUDE_FULLSCREEN: ("AutoIncludeFullWindow", "bool"),
}

_LIBRARY = None
_LOAD_FAILED = False
_INITIALIZED: Path | None = None


def _dll_name() -> str:
    """按当前进程位数选 DLL。"""
    return DLL_NAMES[ctypes.sizeof(ctypes.c_void_p)]


def _declare(library) -> None:
    """声明导出函数的参数与返回值类型。"""
    library.JiyuTrainerInit.argtypes = [ctypes.c_wchar_p]
    library.JiyuTrainerInit.restype = ctypes.c_int

    library.JiyuSettingGetInt.argtypes = [ctypes.c_wchar_p, ctypes.c_int]
    library.JiyuSettingGetInt.restype = ctypes.c_int
    library.JiyuSettingSetInt.argtypes = [ctypes.c_wchar_p, ctypes.c_int]
    library.JiyuSettingSetInt.restype = ctypes.c_int
    library.JiyuSettingGetBool.argtypes = [ctypes.c_wchar_p, ctypes.c_int]
    library.JiyuSettingGetBool.restype = ctypes.c_int
    library.JiyuSettingSetBool.argtypes = [ctypes.c_wchar_p, ctypes.c_int]
    library.JiyuSettingSetBool.restype = ctypes.c_int
    library.JiyuSettingGetStr.argtypes = [
        ctypes.c_wchar_p,
        ctypes.c_wchar_p,
        ctypes.c_int,
    ]
    library.JiyuSettingGetStr.restype = ctypes.c_int
    library.JiyuSettingSetStr.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
    library.JiyuSettingSetStr.restype = ctypes.c_int
    library.JiyuSettingHas.argtypes = [ctypes.c_wchar_p]
    library.JiyuSettingHas.restype = ctypes.c_int

    library.JiyuHotkeyToKeyCode.argtypes = [
        ctypes.c_int,
        ctypes.POINTER(ctypes.c_uint),
        ctypes.POINTER(ctypes.c_uint),
    ]
    library.JiyuHotkeyToKeyCode.restype = ctypes.c_int

    library.JiyuClassroomRefreshSettings.argtypes = []
    library.JiyuClassroomRefreshSettings.restype = ctypes.c_int


def _load():
    """懒加载原生 DLL，失败返回 None。"""
    global _LIBRARY, _LOAD_FAILED
    if _LIBRARY is not None or _LOAD_FAILED:
        return _LIBRARY
    if sys.platform != "win32":
        _LOAD_FAILED = True
        return None
    try:
        library = ctypes.WinDLL(str(resource_path("Native", _dll_name())))
    except OSError:
        _LOAD_FAILED = True
        return None
    _declare(library)
    _LIBRARY = library
    return _LIBRARY


def available() -> bool:
    """原生设置层是否可用。"""
    return _load() is not None


def missing_message() -> str:
    """缺失 DLL 时的提示。"""
    return (
        "缺少原生主程序层 %s，请用 JiYuTrainer/Build.ps1 重新构建，"
        "或从仓库的 Resources/Native 目录补齐" % _dll_name()
    )


def init(data_dir=None) -> bool:
    """让原生层指向同一个数据目录，重复调用只初始化一次。"""
    global _INITIALIZED
    library = _load()
    if library is None:
        return False
    root = Path(data_dir).resolve() if data_dir is not None else portable_data_dir()
    if root == _INITIALIZED:
        return True
    if not library.JiyuTrainerInit(str(root)):
        return False
    _INITIALIZED = root
    return True


def _ready(data_dir=None) -> bool:
    """DLL 可用并且已经指向数据目录。"""
    return available() and init(data_dir)


def get_int(name, default=0, data_dir=None) -> int:
    """读一个整数配置。"""
    if not _ready(data_dir):
        return int(default)
    return int(_load().JiyuSettingGetInt(str(name), int(default)))


def set_int(name, value, data_dir=None) -> bool:
    """写一个整数配置。"""
    if not _ready(data_dir):
        return False
    return bool(_load().JiyuSettingSetInt(str(name), int(value)))


def get_bool(name, default=False, data_dir=None) -> bool:
    """读一个开关。"""
    if not _ready(data_dir):
        return bool(default)
    return bool(_load().JiyuSettingGetBool(str(name), 1 if default else 0))


def set_bool(name, value, data_dir=None) -> bool:
    """写一个开关。"""
    if not _ready(data_dir):
        return False
    return bool(_load().JiyuSettingSetBool(str(name), 1 if value else 0))


def get_str(name, data_dir=None) -> str:
    """读一个文本配置，缺失返回空串。"""
    if not _ready(data_dir):
        return ""
    buffer = ctypes.create_unicode_buffer(TEXT_LENGTH)
    if not _load().JiyuSettingGetStr(str(name), buffer, TEXT_LENGTH):
        return ""
    return buffer.value


def set_str(name, value, data_dir=None) -> bool:
    """写一个文本配置。"""
    if not _ready(data_dir):
        return False
    return bool(_load().JiyuSettingSetStr(str(name), str(value)))


def has(name, data_dir=None) -> bool:
    """INI 里是否已经有这一项。"""
    if not _ready(data_dir):
        return False
    return bool(_load().JiyuSettingHas(str(name)))


def hotkey_to_key_code(code: int):
    """把整数快捷键拆成 ``(modifiers, virtual_key)``，失败返回 None。"""
    library = _load()
    if library is None:
        return None
    modifiers = ctypes.c_uint(0)
    key = ctypes.c_uint(0)
    if not library.JiyuHotkeyToKeyCode(
        int(code), ctypes.byref(modifiers), ctypes.byref(key)
    ):
        return None
    return modifiers.value, key.value


def mirror(settings_key, value, data_dir=None) -> bool:
    """把一项配置同步进 ``JiYuTrainer.ini``。

    Args:
        settings_key: 本项目的配置键，例如 ``core/app/disable_driver``。
        value: 界面上的值，布尔、整数或字符串。
        data_dir: 数据目录，None 用默认目录。

    Returns:
        bool: 是否写进了 INI；没有对应键或 DLL 不可用时为 False。
    """
    entry = INI_KEYS.get(settings_key)
    if entry is None:
        return False
    name, kind = entry
    try:
        if not _ready(data_dir):
            return False
        if kind == "bool":
            return set_bool(name, bool(value), data_dir)
        if kind == "bool_not":
            return set_bool(name, not bool(value), data_dir)
        if kind == "millis":
            return set_int(name, round(float(value) * 1000), data_dir)
        return set_str(name, value, data_dir)
    except (OSError, ValueError, TypeError):
        return False


def refresh_classroom(data_dir=None) -> bool:
    """让原生课堂助手重读刚写好的配置。"""
    from NeoJiYuTrainer.Features.Classroom import Native as classroom

    try:
        if not classroom.available():
            return False
        return bool(classroom.refresh_settings())
    except OSError:
        return False
