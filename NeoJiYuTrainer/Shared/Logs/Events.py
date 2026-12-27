# SPDX-License-Identifier: MIT
"""规范化运行日志记录及其可读文本表示。"""

import json
import math
import os
import threading
import uuid
from datetime import datetime, timezone

LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")
LOG_SOURCES = ("gui", "cli", "host", "net", "guard", "fatal")
_LEVEL_ALIASES = {
    "D": "DEBUG",
    "DEBUG": "DEBUG",
    "调试": "DEBUG",
    "I": "INFO",
    "INFO": "INFO",
    "信息": "INFO",
    "成功": "INFO",
    "W": "WARNING",
    "WARN": "WARNING",
    "WARNING": "WARNING",
    "警告": "WARNING",
    "E": "ERROR",
    "ERR": "ERROR",
    "ERROR": "ERROR",
    "错误": "ERROR",
    "失败": "ERROR",
}


def normalize_level(level):
    """将旧缩写或等级文本归一为完整等级名称。"""
    normalized = _LEVEL_ALIASES.get(str(level).strip().upper())
    if normalized is None:
        raise ValueError("未知日志等级：%s" % level)
    return normalized


def _json_safe(value):
    """把扩展字段限制为 JSON 基本类型。"""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, BaseException):
        return {"type": type(value).__name__, "message": str(value)}
    return str(value)


def _utc_timestamp():
    """返回毫秒精度 RFC 3339 UTC 时间。"""
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


class EventFactory:
    """为一个进程中的一个日志来源生成带稳定运行标识的记录。"""

    def __init__(self, source):
        normalized = str(source).strip().lower()
        if normalized not in LOG_SOURCES:
            raise ValueError("未知日志来源：%s" % source)
        self.source = normalized
        self.pid = os.getpid()
        self.run_id = uuid.uuid4().hex
        self._sequence = 0
        self._lock = threading.Lock()

    def create(
        self,
        level,
        category,
        message,
        details="",
        logger_name="",
        line_number=0,
        *,
        event="",
        attrs=None,
        error=None,
    ):
        """构造一条规范日志记录，不负责写盘。

        Args:
            level: DEBUG、INFO、WARNING 或 ERROR，也接受原生 D/I/W/E。
            category: 功能分类。
            message: 人可读摘要。
            details: 可选详情或堆栈。
            logger_name: 模块、组件或函数名称。
            line_number: 代码行号；不可用时为零。
            event: 可选稳定事件名。
            attrs: 可选 JSON 兼容扩展字段。
            error: 可选异常对象或结构化异常字典。

        Returns:
            dict: 可直接作为一行 JSONL 写入的记录。
        """
        normalized_error = None
        if error is not None:
            normalized_error = _json_safe(error)
            if not isinstance(normalized_error, dict):
                normalized_error = {"message": str(normalized_error)}

        with self._lock:
            self._sequence += 1
            record = {
                "v": 1,
                "ts": _utc_timestamp(),
                "level": normalize_level(level),
                "source": self.source,
                "pid": self.pid,
                "run_id": self.run_id,
                "seq": self._sequence,
                "message": str(message),
            }
            if category:
                record["category"] = str(category)
            if details:
                record["details"] = str(details)
            if logger_name:
                record["logger_name"] = str(logger_name)
            if line_number:
                record["line_number"] = int(line_number)
            try:
                record["thread_id"] = threading.get_ident()
                record["thread_name"] = threading.current_thread().name
            except RuntimeError:
                pass
            if event:
                record["event"] = str(event)
            if attrs is not None:
                normalized_attrs = _json_safe(attrs)
                record["attrs"] = (
                    normalized_attrs
                    if isinstance(normalized_attrs, dict)
                    else {"value": normalized_attrs}
                )
            if normalized_error is not None:
                record["error"] = normalized_error
            return record


def record_key(record):
    """返回跨读取、筛选和删除保持稳定的记录键。"""
    if not isinstance(record, dict):
        return ("invalid", repr(record))
    return (
        str(record.get("source", "unknown")),
        int(record.get("pid") or 0),
        str(record.get("run_id") or ""),
        int(record.get("seq") or 0),
    )


def render_text(record):
    """将规范记录渲染为便于终端阅读和关键词搜索的文本。"""
    if not isinstance(record, dict):
        return str(record)
    timestamp = str(record.get("ts") or record.get("time") or "")
    level = str(record.get("level") or "INFO")
    source = str(record.get("source") or "unknown")
    category = str(record.get("category") or source)
    pid = record.get("pid")
    location = str(record.get("logger_name") or record.get("logger") or "")
    line = int(record.get("line_number") or record.get("line") or 0)
    if location and line:
        location = "%s:%d" % (location, line)
    elif line:
        location = str(line)
    message = str(record.get("message") or "")
    prefix = "%s [%s]" % (timestamp, level)
    if pid:
        prefix += " [PID %s]" % pid
    prefix += " [%s] [%s]" % (source, category)
    if location:
        prefix += " %s" % location
    rendered = "%s - %s" % (prefix, message)
    details = record.get("details")
    if details:
        rendered += "\n" + str(details).rstrip()
    error = record.get("error")
    if error:
        if isinstance(error, dict):
            error_text = "\n".join(
                "%s: %s" % (key, value)
                for key, value in error.items()
                if value not in (None, "")
            )
        else:
            error_text = str(error)
        if error_text:
            rendered += "\n" + error_text.rstrip()
    attrs = record.get("attrs")
    if attrs:
        try:
            attrs_text = json.dumps(attrs, ensure_ascii=False, sort_keys=True)
        except TypeError, ValueError:
            attrs_text = str(attrs)
        rendered += "\nattrs: " + attrs_text
    return rendered
