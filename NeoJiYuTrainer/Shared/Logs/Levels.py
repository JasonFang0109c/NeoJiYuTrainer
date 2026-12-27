# SPDX-License-Identifier: MIT
"""全组件共享的日志等级与本地设置读取。

正常版本的下拉框只给 ``INFO``、``WARNING``、``ERROR``；调试版本强制从
``DEBUG`` 起，界面与设置文件都改不动它。各进程启动时从同一份设置读取阈值。
"""

from NeoJiYuTrainer.Shared.BuildVariant import IS_DEBUG

LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")
_ALIASES = {"WARN": "WARNING", "ERR": "ERROR", "TRACE": "DEBUG"}
# 正常版默认记录有诊断价值的操作结果；调试版固定记录 DEBUG。
SELECTABLE_LEVELS = LEVELS if IS_DEBUG else ("INFO", "WARNING", "ERROR")
DEFAULT_LEVEL = "DEBUG" if IS_DEBUG else "INFO"
MINIMUM_LEVEL = DEFAULT_LEVEL
# 调试版本固定阈值：设置文件里的默认等级不参与判断，界面也不给改。
FORCED_LEVEL = "DEBUG" if IS_DEBUG else None


def configured_minimum_level(data_dir=None):
    """返回正常版的共享日志等级；调试版固定为 DEBUG。

    Args:
        data_dir: 可选的数据目录，用于测试或显式隔离运行。

    Returns:
        str: ``DEBUG``、``INFO``、``WARNING`` 或 ``ERROR``。
    """
    if FORCED_LEVEL:
        return FORCED_LEVEL

    try:
        from pathlib import Path

        from NeoJiYuTrainer.Shared.Paths import portable_data_dir
        from NeoJiYuTrainer.Shared.Settings import SettingsStore

        root = Path(data_dir) if data_dir is not None else portable_data_dir()
        store = SettingsStore(root / "NeoJiYuTrainer.ini")
        configured = store.value("core/app/log_level", DEFAULT_LEVEL)
        normalized = normalize(configured)
        # 正常版从 INFO 起；历史或手工配置里的 DEBUG 不允许降低默认门槛。
        if normalized == "DEBUG":
            return DEFAULT_LEVEL
        return normalized
    except OSError, TypeError, ValueError:
        return DEFAULT_LEVEL


def normalize(level):
    """把等级文本统一成规范写法，未知等级抛 ``ValueError``。

    Args:
        level: 等级文本，大小写不敏感；``WARN``/``ERR``/``TRACE`` 视为别名。

    Returns:
        str: ``DEBUG``、``INFO``、``WARNING`` 或 ``ERROR``。

    Raises:
        ValueError: 等级不在规范内。
    """
    text = str(level).strip().upper()
    normalized = _ALIASES.get(text, text)
    if normalized not in LEVELS:
        raise ValueError("未知日志等级：%s" % level)
    return normalized


def allows(level):
    """判断某个等级的记录是否达到写入阈值。

    Args:
        level: 等级文本，大小写不敏感。

    Returns:
        bool: 达到阈值返回 True，未知等级返回 False。
    """
    try:
        return LEVELS.index(normalize(level)) >= LEVELS.index(MINIMUM_LEVEL)
    except ValueError:
        return False
