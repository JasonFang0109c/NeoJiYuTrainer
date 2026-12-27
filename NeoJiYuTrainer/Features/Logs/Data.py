# SPDX-License-Identifier: MIT
"""运行日志等级与功能分类。"""

from enum import StrEnum

from NeoJiYuTrainer.Shared.Logs.Levels import DEFAULT_LEVEL, SELECTABLE_LEVELS


class LogLevel(StrEnum):
    """运行日志等级，数值越大越严重。

    等级是写入阈值：低于阈值的记录既不进列表也不写文件。
    """

    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"

    @property
    def rank(self):
        """返回等级序号，用于比较严重程度。"""
        return LOG_LEVEL_RANK[self]


LOG_LEVEL_RANK = {level: index for index, level in enumerate(LogLevel)}

LOG_LEVELS = tuple(LogLevel(name) for name in SELECTABLE_LEVELS)

DEFAULT_LOG_LEVEL = LogLevel(DEFAULT_LEVEL)
# 日志页筛选下拉框的功能列表；新增功能分类时只改这里。
LOG_CATEGORY_NAMES = (
    "全部功能",
    "应用",
    "文本消息",
    "文件传送",
    "设备操作",
    "远程命令",
    "反弹终端",
    "局域网扫描",
    "重放攻击",
    "课堂助手",
    "课堂防护",
    "网络",
    "运行日志",
    "设备备注",
    "设置",
    "调试",
    "热键",
    "系统托盘",
    "崩溃报告",
    "命令行",
    "发送",
    "消息",
    "关于",
)

_LEVEL_ALIASES = {
    "DEBUG": LogLevel.DEBUG,
    "调试": LogLevel.DEBUG,
    "INFO": LogLevel.INFO,
    "信息": LogLevel.INFO,
    "成功": LogLevel.INFO,
    "WARN": LogLevel.WARNING,
    "WARNING": LogLevel.WARNING,
    "警告": LogLevel.WARNING,
    "ERROR": LogLevel.ERROR,
    "错误": LogLevel.ERROR,
    "失败": LogLevel.ERROR,
}


def normalize_log_level(level):
    """把新旧日志等级统一为规范中的 DEBUG|INFO|WARNING|ERROR。"""
    if isinstance(level, LogLevel):
        return level
    value = str(level).strip().upper()
    normalized = _LEVEL_ALIASES.get(value)
    if normalized is None:
        raise ValueError("未知日志等级：%s" % level)
    return normalized
