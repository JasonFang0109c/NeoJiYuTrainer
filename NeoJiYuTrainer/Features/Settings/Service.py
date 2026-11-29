"""GUI 设置工厂与高级配置读取；与命令行共享同一份 JSON 存储。"""

from pathlib import Path

from NeoJiYuTrainer.Features.Settings import Native as native_settings
from NeoJiYuTrainer.Features.Settings.Data import (
    ANTIVIRUS_DRIVER_SETTINGS_KEY,
    AUTO_FORCE_KILL_SETTINGS_KEY,
    AUTO_GUARD_SETTINGS_KEY,
    DEFAULT_ANTIVIRUS_DISABLE_DRIVER,
    DEFAULT_AUTO_FORCE_KILL,
    DEFAULT_AUTO_GUARD,
    DEFAULT_DISABLE_DRIVER,
    DEFAULT_DISABLE_WATCHDOG,
    DEFAULT_INJECT_MASTER_HELPER,
    DEFAULT_INJECT_MODE,
    DEFAULT_INJECT_PROC_HELPER,
    DEFAULT_KILL_MODE,
    DEFAULT_SELF_PROTECT,
    DEFAULT_SHOW_TRAY_ICON,
    DEFAULT_TOP_MOST,
    DISABLE_DRIVER_SETTINGS_KEY,
    DISABLE_WATCHDOG_SETTINGS_KEY,
    INJECT_MASTER_HELPER_SETTINGS_KEY,
    INJECT_MODE_SETTINGS_KEY,
    INJECT_PROC_HELPER_SETTINGS_KEY,
    KILL_MODE_SETTINGS_KEY,
    SELF_PROTECT_SETTINGS_KEY,
    SETTINGS_FILE_NAME,
    SHOW_TRAY_ICON_SETTINGS_KEY,
    TOP_MOST_SETTINGS_KEY,
    normalize_inject_mode,
    normalize_kill_mode,
    normalize_switch,
)
from NeoJiYuTrainer.Shared.Paths import portable_data_dir
from NeoJiYuTrainer.Shared.Settings import SettingsStore


def portable_settings(data_dir=None):
    """返回便携设置对象，配置文件位于数据目录下的 settings.json。"""
    root = Path(data_dir).resolve() if data_dir is not None else portable_data_dir()
    return SettingsStore(root / SETTINGS_FILE_NAME)


def _flag(store, key, default):
    """读一个布尔高级配置，非法值退回默认值。"""
    return normalize_switch(store.value(key, default), default)


def advanced_options(data_dir=None):
    """读取「高级配置」里的全部开关，供启动与界面共用。

    这些开关与 JiYuTrainer 配置窗口里的同名项对应：驱动、自保护、托盘图标、
    心跳、注入目标与结束进程方式。

    Args:
        data_dir: 数据目录，测试可指向临时目录；None 用默认数据目录。

    Returns:
        dict: ``disable_driver``、``self_protect``、``auto_force_kill``、
        ``show_tray_icon``、``disable_watchdog``、``inject_master_helper``、
        ``inject_proc_helper``、``kill_mode``、``inject_mode``、``top_most``、
        ``antivirus_disable_driver`` 与 ``auto_guard``。
    """
    store = portable_settings(data_dir)
    return {
        "disable_driver": _flag(
            store, DISABLE_DRIVER_SETTINGS_KEY, DEFAULT_DISABLE_DRIVER
        ),
        "self_protect": _flag(store, SELF_PROTECT_SETTINGS_KEY, DEFAULT_SELF_PROTECT),
        "auto_force_kill": _flag(
            store, AUTO_FORCE_KILL_SETTINGS_KEY, DEFAULT_AUTO_FORCE_KILL
        ),
        "show_tray_icon": _flag(
            store, SHOW_TRAY_ICON_SETTINGS_KEY, DEFAULT_SHOW_TRAY_ICON
        ),
        "disable_watchdog": _flag(
            store, DISABLE_WATCHDOG_SETTINGS_KEY, DEFAULT_DISABLE_WATCHDOG
        ),
        "inject_master_helper": _flag(
            store, INJECT_MASTER_HELPER_SETTINGS_KEY, DEFAULT_INJECT_MASTER_HELPER
        ),
        "inject_proc_helper": _flag(
            store, INJECT_PROC_HELPER_SETTINGS_KEY, DEFAULT_INJECT_PROC_HELPER
        ),
        "kill_mode": normalize_kill_mode(
            store.value(KILL_MODE_SETTINGS_KEY, DEFAULT_KILL_MODE)
        ),
        "inject_mode": normalize_inject_mode(
            store.value(INJECT_MODE_SETTINGS_KEY, DEFAULT_INJECT_MODE)
        ),
        "top_most": _flag(store, TOP_MOST_SETTINGS_KEY, DEFAULT_TOP_MOST),
        "antivirus_disable_driver": _flag(
            store, ANTIVIRUS_DRIVER_SETTINGS_KEY, DEFAULT_ANTIVIRUS_DISABLE_DRIVER
        ),
        "auto_guard": _flag(store, AUTO_GUARD_SETTINGS_KEY, DEFAULT_AUTO_GUARD),
    }


def mirror_to_ini(key, value, data_dir=None):
    """把一项配置同步进原生层用的 JiYuTrainer.ini，失败不打扰界面。"""
    return native_settings.mirror(key, value, data_dir)


def save_advanced_option(key, value, data_dir=None):
    """写入一项高级配置并立即落盘。

    Returns:
        dict: ``ok`` 是否保存成功，``message`` 为失败原因。
    """
    store = portable_settings(data_dir)
    store.set_value(key, value)
    store.sync()
    mirror_to_ini(key, value, data_dir)
    return {"ok": store.status() == 0, "message": store.message}
