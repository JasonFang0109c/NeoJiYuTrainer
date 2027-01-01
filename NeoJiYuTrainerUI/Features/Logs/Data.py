# SPDX-License-Identifier: GPL-3.0-or-later
"""GUI 运行日志缓存、JSONL 写入与 Qt 通知适配。"""

import threading
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, QThread, Signal, Slot

from NeoJiYuTrainer.Features.Logs.Data import (
    DEFAULT_LOG_LEVEL,
    LOG_LEVELS,
    LogLevel,
    normalize_log_level,
)
from NeoJiYuTrainer.Shared.Logs import Events, Reader
from NeoJiYuTrainer.Shared.Logs import Runtime as runtime
from NeoJiYuTrainer.Shared.Logs.Files import EventWriter
from NeoJiYuTrainer.Shared.Logs.Levels import FORCED_LEVEL


@dataclass(frozen=True)
class LogEntryView:
    """日志页使用的统一记录视图，兼容新 JSONL 与旧日志格式。"""

    time: str
    category: str
    level: LogLevel
    message: str
    thread_id: int = 0
    thread_name: str = "MainThread"
    logger_name: str = ""
    line_number: int = 0
    details: str = ""
    uid: int = 0
    source: str = "gui"
    pid: int = 0
    run_id: str = ""
    seq: int = 0
    event: str = ""
    attrs: object = None
    error: object = None
    record: object = None

    def as_text(self):
        """返回使用本地时间的可读文本；完整的多行详情保留给工具提示和导出。"""
        if self.record is not None:
            display = dict(self.record)
            if "ts" in display:
                display["ts"] = self.time
            elif "time" in display:
                display["time"] = self.time
            return Events.render_text(display)
        return "%s [%s] [%s] %s - [%s] %s%s" % (
            self.time,
            self.pid,
            self.thread_name,
            self.level,
            self.category,
            self.message,
            ("\n" + self.details) if self.details else "",
        )


SOURCE_LABELS = {
    "gui": "图形界面",
    "cli": "命令行",
    "host": "宿主",
    "net": "网络",
    "guard": "课堂防护",
    "fatal": "崩溃诊断",
}

_SOURCE_CATEGORY_DEFAULTS = {
    "gui": "应用",
    "cli": "命令行",
    "host": "宿主",
    "net": "网络",
    "guard": "课堂防护",
    "fatal": "崩溃诊断",
}


def _local_time(value):
    """把 JSONL 的 UTC 时间转为界面本地时间。"""
    text = str(value or "")
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone()
        return parsed.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    except ValueError:
        return text


def entry_from_record(record, uid=0):
    """从共享读取器产生的记录创建 GUI 表格条目。"""
    record = dict(record)
    level = normalize_log_level(record.get("level", "INFO"))
    return LogEntryView(
        _local_time(record.get("ts", record.get("time", ""))),
        str(
            record.get("category")
            or _SOURCE_CATEGORY_DEFAULTS.get(record.get("source"), "应用")
        ),
        level,
        str(record.get("message") or ""),
        int(record.get("thread_id") or 0),
        str(record.get("thread_name") or "MainThread"),
        str(record.get("logger_name") or ""),
        int(record.get("line_number") or 0),
        str(record.get("details") or ""),
        int(uid),
        str(record.get("source") or "gui"),
        int(record.get("pid") or 0),
        str(record.get("run_id") or ""),
        int(record.get("seq") or 0),
        str(record.get("event") or ""),
        record.get("attrs"),
        record.get("error"),
        record,
    )


class LogStore(QObject):
    """有界的 GUI 日志快照和当前进程 JSONL 写入器。"""

    added = Signal(object)
    removed = Signal(object)
    cleared = Signal()
    levelChanged = Signal(str)
    storageError = Signal(str)
    _notificationReady = Signal()

    def __init__(
        self,
        parent=None,
        limit=2000,
        log_path=None,
        minimum_level=None,
        *,
        log_directory=None,
    ):
        super().__init__(parent)
        self._lock = threading.RLock()
        self._pending_notifications = deque()
        self._draining_notifications = False
        self._notificationReady.connect(self._drain_notifications)
        self._closed = False
        self._storage_error = ""
        self.entries = deque(maxlen=limit)
        self._next_uid = 1
        self._writer = None
        self._log_directory = None
        self._log_path = None
        self._clear_all_sources = False
        self._factory = Events.EventFactory("gui")
        if FORCED_LEVEL:
            self._minimum_level = LogLevel(FORCED_LEVEL)
        elif minimum_level is None:
            self._minimum_level = DEFAULT_LOG_LEVEL
        else:
            self._minimum_level = normalize_log_level(minimum_level)
        directory = Path(log_directory) if log_directory is not None else None
        if directory is None and log_path is not None:
            # Backward-compatible constructor for tests and callers that supplied
            # Runtime.log. New storage is still placed under its parent directory.
            directory = Path(log_path).parent
        if directory is not None:
            self._enable_directory(directory)
        runtime.set_sink(self.log)

    @property
    def storage_error(self):
        return self._storage_error

    @storage_error.setter
    def storage_error(self, value):
        text = str(value or "")
        if text == self._storage_error:
            return
        self._storage_error = text
        self.storageError.emit(text)

    @property
    def minimum_level(self):
        with self._lock:
            return self._minimum_level

    @property
    def log_directory(self):
        return self._log_directory

    @property
    def log_path(self):
        """当前进程的 JSONL 文件路径，禁用写入时返回 None。"""
        return self._log_path

    @log_path.setter
    def log_path(self, value):
        if value is None:
            self._disable_writer()
            return
        self._enable_directory(Path(value).parent, notify=True)

    @property
    def writer(self):
        return self._writer

    def _enable_directory(self, directory, *, notify=False):
        directory = Path(directory)
        changed = False
        with self._lock:
            if self._writer is not None:
                self._writer.close()
            self._log_directory = directory
            self._writer = EventWriter(directory, "gui", factory=self._factory)
            self._factory = self._writer.factory
            self._log_path = self._writer.path
            self._closed = False
            loaded = self._load()
            if notify and loaded:
                self._pending_notifications.append(("cleared", None))
                changed = True
        if changed:
            self._notify_changes()

    def _disable_writer(self):
        with self._lock:
            writer, self._writer = self._writer, None
            self._log_path = None
            if writer is not None:
                writer.close()

    def close(self):
        self._closed = True
        runtime.clear_sink(self.log)
        self._disable_writer()

    def _load(self):
        if self._log_directory is None:
            return False
        try:
            rows = Reader.recent_records(
                self._log_directory,
                source="gui",
                limit=self.entries.maxlen or 2000,
                include_backups=False,
            )
        except (OSError, UnicodeError, ValueError) as error:
            self.storage_error = "运行日志读取失败：%s" % error
            return False
        self.entries.clear()
        for record in rows:
            self.entries.append(entry_from_record(record, self._next_uid))
            self._next_uid += 1
        if self._storage_error:
            self.storage_error = ""
        return True

    def _caller_location(self, skip=3):
        """返回调用模块、方法和行号。"""
        frame = None
        try:
            frame = __import__("inspect").currentframe()
            for _ in range(skip):
                if frame is None:
                    break
                frame = frame.f_back
            if frame is None:
                return "NeoJiYuTrainerUI.Gui", 0
            module = frame.f_globals.get("__name__", "NeoJiYuTrainerUI.Gui")
            owner = frame.f_locals.get("self")
            qualname = (
                type(owner).__qualname__ if owner is not None else frame.f_code.co_name
            )
            return "%s.%s" % (module, qualname), frame.f_lineno
        finally:
            del frame

    def _emit(
        self,
        category,
        message,
        level,
        details="",
        logger_name=None,
        line_number=None,
        *,
        event="",
        attrs=None,
        error=None,
        skip=3,
    ):
        normalized = normalize_log_level(level)
        if normalized.rank < self.minimum_level.rank:
            return None
        if logger_name is None:
            logger_name, captured_line = self._caller_location(skip)
            line_number = captured_line
        with self._lock:
            if normalized.rank < self._minimum_level.rank:
                return None
            record = self._factory.create(
                str(normalized),
                str(category),
                str(message),
                str(details or ""),
                str(logger_name or "NeoJiYuTrainerUI.Gui"),
                int(line_number or 0),
                event=str(event or ""),
                attrs=attrs,
                error=error,
            )
            entry = entry_from_record(record, self._next_uid)
            self._next_uid += 1
            self.entries.append(entry)
            writer = self._writer
            if writer is not None and not self._closed:
                if writer.append(record):
                    self.storage_error = ""
                else:
                    self.storage_error = writer.storage_error or "运行日志保存失败"
            self._pending_notifications.append(("added", entry))
        self._notify_changes()
        return entry

    def add(
        self,
        category,
        message,
        level=DEFAULT_LOG_LEVEL,
        details="",
        *,
        logger_name=None,
        line_number=None,
        event="",
        attrs=None,
        error=None,
    ):
        return self._emit(
            category,
            message,
            level,
            details,
            logger_name,
            line_number,
            event=event,
            attrs=attrs,
            error=error,
            skip=3,
        )

    def log(
        self,
        level,
        category,
        message,
        details="",
        logger_name="",
        line_number=0,
        event="",
        attrs=None,
        error=None,
    ):
        return self._emit(
            category,
            message,
            level,
            details,
            logger_name or "NeoJiYuTrainer",
            int(line_number or 0),
            event=event,
            attrs=attrs,
            error=error,
            skip=3,
        )

    def debug(self, category, message, details="", **fields):
        return self._emit(category, message, LogLevel.DEBUG, details, skip=3, **fields)

    def info(self, category, message, details="", **fields):
        return self._emit(category, message, LogLevel.INFO, details, skip=3, **fields)

    def warning(self, category, message, details="", **fields):
        return self._emit(
            category, message, LogLevel.WARNING, details, skip=3, **fields
        )

    def error(self, category, message, details="", **fields):
        return self._emit(category, message, LogLevel.ERROR, details, skip=3, **fields)

    def set_level(self, level):
        if FORCED_LEVEL:
            return
        normalized = normalize_log_level(level)
        if normalized.rank < LOG_LEVELS[0].rank:
            normalized = LOG_LEVELS[0]
        with self._lock:
            if normalized == self._minimum_level:
                return
            self._minimum_level = normalized
        self.levelChanged.emit(str(normalized))

    def _notify_changes(self):
        if QThread.currentThread() == self.thread():
            self._drain_notifications()
        else:
            self._notificationReady.emit()

    @Slot()
    def _drain_notifications(self):
        if self._draining_notifications:
            return
        self._draining_notifications = True
        try:
            while True:
                with self._lock:
                    if not self._pending_notifications:
                        return
                    kind, payload = self._pending_notifications.popleft()
                if kind == "added":
                    self.added.emit(payload)
                elif kind == "removed":
                    self.removed.emit(payload)
                elif kind == "refreshed":
                    self.refreshed.emit(payload)
                else:
                    self.cleared.emit()
        finally:
            self._draining_notifications = False

    @property
    def current_record_keys(self):
        with self._lock:
            return frozenset(Events.record_key(entry.record) for entry in self.entries)

    def is_deletable(self, entry):
        writer = self._writer
        pid = writer.pid if writer is not None else self._factory.pid
        run_id = writer.run_id if writer is not None else self._factory.run_id
        return bool(
            entry.source == "gui" and entry.pid == pid and entry.run_id == run_id
        )

    def replace_external(self, records):
        """为外部来源记录分配 uid 并发出 refreshed 通知，由日志页合并只读行。"""
        entries = []
        with self._lock:
            keys = self.current_record_keys
            for record in records:
                if Events.record_key(record) in keys:
                    continue
                entries.append(entry_from_record(record, self._next_uid))
                self._next_uid += 1
            self._pending_notifications.append(("refreshed", entries))
        self._notify_changes()

    def snapshot_entries(self):
        with self._lock:
            return tuple(self.entries)

    def allocate_entry(self, record):
        """Allocate a GUI-wide uid for one read-only record from another source."""
        with self._lock:
            entry = entry_from_record(record, self._next_uid)
            self._next_uid += 1
            return entry

    def remove_entries(self, uids):
        selected = {int(uid) for uid in uids}
        with self._lock:
            removed = [
                entry
                for entry in self.entries
                if entry.uid in selected and self.is_deletable(entry)
            ]
            if not removed:
                return []
            writer = self._writer
            keys = [Events.record_key(entry.record) for entry in removed]
            if writer is None:
                removed_uids = {entry.uid for entry in removed}
                self.entries = deque(
                    (entry for entry in self.entries if entry.uid not in removed_uids),
                    maxlen=self.entries.maxlen,
                )
                self.storage_error = ""
                self._pending_notifications.append(("removed", removed))
                self._notify_changes()
                return removed
            count = writer.remove(keys)
            if count != len(keys):
                self.storage_error = writer.storage_error or "删除日志条数与预期不符"
                return []
            self.storage_error = ""
            removed_uids = {entry.uid for entry in removed}
            self.entries = deque(
                (entry for entry in self.entries if entry.uid not in removed_uids),
                maxlen=self.entries.maxlen,
            )
            self._pending_notifications.append(("removed", removed))
        self._notify_changes()
        return removed

    def clear(self, persist=True):
        with self._lock:
            own = [entry for entry in self.entries if self.is_deletable(entry)]
            if persist and self._writer is not None:
                # PID 可能被复用。磁盘修改范围与界面中的本次运行记录保持一致，
                # 不能按文件名清掉其他运行实例或未显示的备份。
                self._writer.remove(Events.record_key(entry.record) for entry in own)
                if self._writer.storage_error:
                    self.storage_error = self._writer.storage_error
                    return
            if persist:
                own_ids = {entry.uid for entry in own}
                self.entries = deque(
                    (entry for entry in self.entries if entry.uid not in own_ids),
                    maxlen=self.entries.maxlen,
                )
            else:
                self.entries.clear()
            self.storage_error = ""
            self._clear_all_sources = not persist
            self._pending_notifications.append(("cleared", None))
        self._notify_changes()

    @property
    def clear_all_sources(self):
        """Indicate whether the latest clear removed the complete data directory."""
        return self._clear_all_sources

    refreshed = Signal(object)
