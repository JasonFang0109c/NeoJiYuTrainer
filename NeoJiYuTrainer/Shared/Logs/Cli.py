# SPDX-License-Identifier: MIT
"""命令行模式的 JSONL 运行日志。"""

import inspect
import threading
import traceback
from pathlib import Path

from NeoJiYuTrainer.Shared.Logs.Events import EventFactory, render_text
from NeoJiYuTrainer.Shared.Logs.Files import EventWriter
from NeoJiYuTrainer.Shared.Logs.Levels import (
    FORCED_LEVEL,
    LEVELS,
    configured_minimum_level,
    normalize,
)

DEFAULT_CATEGORY = "命令行"


class CliLog:
    """把命令行日志按共享事件格式追加到 ``Cli-<pid>.jsonl``。"""

    def __init__(self, directory=None, category=DEFAULT_CATEGORY, minimum_level=None):
        self._directory = Path(directory) if directory is not None else None
        self._category = category
        data_dir = self._directory.parent if self._directory is not None else None
        self._minimum_level = normalize(
            minimum_level or configured_minimum_level(data_dir)
        )
        self._factory = EventFactory("cli")
        self._writer = (
            EventWriter(self._directory, "cli") if self._directory is not None else None
        )
        self._lock = threading.RLock()
        self.storage_error = ""

    @property
    def path(self):
        """返回当前进程的命令行 JSONL 文件。"""
        return self._writer.path if self._writer is not None else None

    @property
    def minimum_level(self):
        """返回当前 CLI 进程实际使用的写入门槛。"""
        return self._minimum_level

    def close(self):
        """关闭文件写入器。"""
        writer = self._writer
        self._writer = None
        if writer is not None:
            writer.close()
            self.storage_error = getattr(writer, "storage_error", "")

    def set_level(self, level):
        """设置当前进程的写入门槛；调试版固定为 DEBUG。"""
        if FORCED_LEVEL:
            self._minimum_level = FORCED_LEVEL
            return
        self._minimum_level = normalize(level)

    def debug(self, message, category=None, details="", **kwargs):
        """记录调试信息：参数、路径与中间结果。"""
        return self.add("DEBUG", message, category, details, **kwargs)

    def info(self, message, category=None, details="", **kwargs):
        """记录关键节点：任务开始、完成与结果。"""
        return self.add("INFO", message, category, details, **kwargs)

    def warning(self, message, category=None, details="", **kwargs):
        """记录可恢复的问题：参数不合法、目标未响应。"""
        return self.add("WARNING", message, category, details, **kwargs)

    def error(self, message, category=None, details="", **kwargs):
        """记录失败；详情或异常堆栈作为同一 JSONL 事件字段保存。"""
        return self.add("ERROR", message, category, details, **kwargs)

    def add(
        self,
        level,
        message,
        category=None,
        details="",
        *,
        event="",
        attrs=None,
        error=None,
        skip=2,
    ):
        """构建并追加一条日志事件。"""
        normalized = normalize(level)
        if LEVELS.index(normalized) < LEVELS.index(self._minimum_level):
            return None
        logger_name, line_number = self._caller_location(skip + 1)
        error_data = self._error_data(error)
        record = self._factory.create(
            normalized,
            str(category or self._category),
            str(message),
            str(details or ""),
            logger_name,
            line_number,
            event=event,
            attrs=attrs,
            error=error_data,
        )
        return self._append(record)

    def log(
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
        """供 ``Shared.Logs.Runtime`` 调用的轻量日志接收器。"""
        normalized = normalize(level)
        if LEVELS.index(normalized) < LEVELS.index(self._minimum_level):
            return None
        record = self._factory.create(
            normalized,
            str(category or self._category),
            str(message),
            str(details or ""),
            logger_name or "NeoJiYuTrainer",
            int(line_number or 0),
            event=event,
            attrs=attrs,
            error=self._error_data(error),
        )
        return self._append(record)

    def _append(self, record):
        writer = self._writer
        if writer is None:
            return record
        try:
            writer.append(record)
            self.storage_error = getattr(writer, "storage_error", "")
        except OSError as error:
            self.storage_error = "命令行日志保存失败：%s" % error
        return record

    @staticmethod
    def _error_data(error):
        """返回异常的结构化诊断字段；不序列化任意对象。"""
        if error is None:
            return None
        if isinstance(error, BaseException):
            return {
                "type": "%s.%s" % (type(error).__module__, type(error).__qualname__),
                "message": str(error),
                "stacktrace": "".join(
                    traceback.format_exception(type(error), error, error.__traceback__)
                ).rstrip(),
            }
        if isinstance(error, dict):
            return error
        return {"message": str(error)}

    @staticmethod
    def _caller_location(skip):
        """沿调用栈上溯，返回模块和行号。"""
        frame = inspect.currentframe()
        try:
            for _ in range(skip):
                if frame is None:
                    break
                frame = frame.f_back
            if frame is None:
                return "NeoJiYuTrainer.cli", 0
            module = frame.f_globals.get("__name__", "NeoJiYuTrainer")
            return "%s.%s" % (module, frame.f_code.co_name), frame.f_lineno
        finally:
            del frame

    @staticmethod
    def format_record(record):
        """把结构化记录格式化为用户可读的文本。"""
        return render_text(record)


LOG = CliLog()


def configure(directory=None, category=DEFAULT_CATEGORY, minimum_level=None):
    """配置全局 CLI 日志器并返回实例。``directory`` 是 ``Data/Log``。"""
    LOG.close()
    replacement = CliLog(directory, category, minimum_level)
    LOG.__dict__.update(replacement.__dict__)
    replacement._writer = None
    return LOG


def close():
    """关闭全局日志文件句柄。"""
    LOG.close()


def report(message, category=None):
    """把命令行进度同时打印到终端并写入 DEBUG 日志。"""
    print(message)
    LOG.debug(message, category)
