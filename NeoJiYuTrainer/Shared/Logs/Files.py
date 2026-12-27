# SPDX-License-Identifier: MIT
"""按进程隔离的 JSONL 日志写入、轮转及安全文件操作。"""

import json
import os
import re
import stat
import tempfile
import threading
from contextlib import suppress
from pathlib import Path

from NeoJiYuTrainer.Shared.Logs import Events

MAX_RECORD_BYTES = 64 * 1024
LOG_MAX_BYTES = 5 * 1024 * 1024
LOG_BACKUP_COUNT = 5
LOG_DIRECTORY_MAX_BYTES = 160 * 1024 * 1024

SOURCE_STEMS = {
    "gui": "Runtime",
    "cli": "Cli",
    "host": "Host",
    "net": "Net",
    "guard": "Guard",
}
STEM_SOURCES = {stem: source for source, stem in SOURCE_STEMS.items()}
_FACTORY_LOCK = threading.Lock()
_FACTORIES = {}
# 生产文件名只允许 ASCII 十进制 PID，避免误把相似文件归入自动清理范围。
FAMILY_RE = re.compile(
    r"^(%s)-([0-9]{1,10})(?:-old([1-%d]))?\.jsonl$"
    % ("|".join(SOURCE_STEMS.values()), LOG_BACKUP_COUNT)
)
_RESERVED_NAME = re.compile(FAMILY_RE.pattern, re.IGNORECASE)


class LogFileLock:
    """通过 `.lock` 侧车文件持有跨进程独占字节范围锁。"""

    def __init__(self, path, *, blocking=False):
        self.path = lock_path(path)
        self._handle = None
        self._locked = False
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._handle = self.path.open("a+b")
            self._handle.seek(0)
            try:
                import msvcrt

                mode = msvcrt.LK_LOCK if blocking else msvcrt.LK_NBLCK
                msvcrt.locking(self._handle.fileno(), mode, 1)
            except ImportError:
                import fcntl

                operation = fcntl.LOCK_EX
                if not blocking:
                    operation |= fcntl.LOCK_NB
                fcntl.flock(self._handle.fileno(), operation)
            self._locked = True
        except OSError, ValueError:
            self.close()

    @property
    def locked(self):
        return self._locked

    def close(self):
        handle, self._handle = self._handle, None
        if handle is None:
            return
        if self._locked:
            with suppress(OSError, ValueError):
                handle.seek(0)
                try:
                    import msvcrt

                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                except ImportError:
                    import fcntl

                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        self._locked = False
        with suppress(OSError):
            handle.close()

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()


def active_path(directory, source, pid=None):
    """返回来源的当前 JSONL 路径；directory 必须是完整 Log 目录。"""
    normalized = str(source).strip().lower()
    stem = SOURCE_STEMS.get(normalized)
    if stem is None:
        raise ValueError("未知日志来源：%s" % source)
    process_id = os.getpid() if pid is None else int(pid)
    return Path(directory) / ("%s-%d.jsonl" % (stem, process_id))


def fatal_path(directory, pid=None):
    """返回 faulthandler 使用的纯文本兜底路径。"""
    process_id = os.getpid() if pid is None else int(pid)
    return Path(directory) / ("Fatal-%d.log" % process_id)


def lock_path(path):
    """返回日志对应的共享锁侧车路径，例如 `Runtime-123.jsonl.lock`。"""
    return Path(str(path) + ".lock")


def get_factory(source):
    """返回当前进程中指定来源共享的事件工厂。"""
    normalized = str(source).strip().lower()
    key = (os.getpid(), normalized)
    with _FACTORY_LOCK:
        factory = _FACTORIES.get(key)
        if factory is None:
            factory = Events.EventFactory(normalized)
            _FACTORIES[key] = factory
        return factory


def _encode_record(record):
    try:
        return json.dumps(
            record, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
    except (TypeError, ValueError) as error:
        raise ValueError("日志记录不能编码为 JSON：%s" % error) from error


def _clip_utf8(value, size):
    text = str(value)
    encoded = text.encode("utf-8", errors="replace")
    if len(encoded) <= size:
        return text
    return encoded[:size].decode("utf-8", errors="ignore") + "…"


def _bounded_record(record):
    """确保一条记录不超过 64 KiB，尽可能保留摘要和异常类型。"""
    safe = Events._json_safe(record)
    if not isinstance(safe, dict):
        raise ValueError("日志记录必须是 JSON 对象")
    if len(_encode_record(safe)) <= MAX_RECORD_BYTES:
        return safe
    safe["truncated"] = True
    if isinstance(safe.get("details"), str):
        safe["details"] = _clip_utf8(safe["details"], 12 * 1024)
    error = safe.get("error")
    if isinstance(error, dict) and isinstance(error.get("stacktrace"), str):
        error["stacktrace"] = _clip_utf8(error["stacktrace"], 16 * 1024)
    if isinstance(safe.get("attrs"), dict):
        attrs = safe["attrs"]
        try:
            attrs_size = len(_encode_record(attrs))
        except ValueError:
            attrs_size = MAX_RECORD_BYTES + 1
        if attrs_size > 8 * 1024:
            safe["attrs"] = {"truncated": True}
    safe["message"] = _clip_utf8(safe.get("message", ""), 2048)
    if len(_encode_record(safe)) > MAX_RECORD_BYTES:
        # Rarely, user-controlled field names or exception metadata may also be
        # huge. Keep schema-required identity and a bounded visible summary.
        minimal = {
            "v": 1,
            "ts": _clip_utf8(safe.get("ts", ""), 40),
            "level": Events.normalize_level(safe.get("level", "ERROR")),
            "source": _clip_utf8(safe.get("source", "unknown"), 16),
            "pid": int(safe.get("pid") or 0),
            "run_id": _clip_utf8(safe.get("run_id", ""), 64),
            "seq": int(safe.get("seq") or 0),
            "message": _clip_utf8(safe.get("message", ""), 1024),
            "truncated": True,
        }
        if safe.get("category"):
            minimal["category"] = _clip_utf8(safe["category"], 128)
        if safe.get("event"):
            minimal["event"] = _clip_utf8(safe["event"], 128)
        safe = minimal
    return safe


def _family_files(path):
    match = FAMILY_RE.fullmatch(Path(path).name)
    if match is None:
        return [Path(path)]
    stem, process_id, _backup_index = match.groups()
    current = Path(path).with_name("%s-%s.jsonl" % (stem, process_id))
    return [current] + [
        current.with_name("%s-old%d.jsonl" % (current.stem, index))
        for index in range(1, LOG_BACKUP_COUNT + 1)
    ]


def _rotate(path):
    """在持有家族锁时把当前文件向后轮转一次。"""
    path = Path(path)
    try:
        for index in range(LOG_BACKUP_COUNT - 1, 0, -1):
            previous = path.with_name("%s-old%d.jsonl" % (path.stem, index))
            if previous.exists():
                previous.replace(
                    path.with_name("%s-old%d.jsonl" % (path.stem, index + 1))
                )
        if path.exists():
            path.replace(path.with_name("%s-old1.jsonl" % path.stem))
    except OSError as error:
        raise OSError("JSONL 日志轮转失败：%s" % error) from error


def _replace_lines(path, lines):
    """独占创建同目录临时文件，写入完成前不触碰原件和其他同名文件。"""
    with tempfile.NamedTemporaryFile(
        dir=path.parent, prefix=".log-", suffix=".tmp", delete_on_close=False
    ) as temporary:
        temporary.writelines(lines)
        temporary.flush()
        os.fsync(temporary.fileno())
        temporary.close()
        os.replace(temporary.name, path)


def save_export(directory, target, text):
    """导出到独立文件，拒绝覆盖日志、备份、锁、旧报告或它们的链接。"""
    target = Path(target)
    # 不把 NTFS 备用数据流当普通文件，避免写入其他文件的附加内容。
    if os.name == "nt" and any(
        ":" in part for part in target.parts if part != target.anchor
    ):
        raise PermissionError("日志只能导出到普通文件")
    resolved = target.resolve()
    if target.is_symlink() or (
        target.exists() and (not target.is_file() or target.stat().st_nlink > 1)
    ):
        raise PermissionError("导出目标不能是源日志或它的备份文件的链接")
    if directory is not None and resolved.parent == Path(directory).resolve():
        name = resolved.name.rstrip(" .").casefold()
        if (
            _RESERVED_NAME.fullmatch(name)
            or (name.endswith(".jsonl") and resolved.exists())
            or name.endswith((".log", ".jsonl.lock"))
            or (name.startswith("crashinfo-") and name.endswith(".txt"))
            or name == "pending.txt"
        ):
            raise PermissionError("导出目标不能是源日志或它的备份文件")
    encoded = text.encode("utf-8")
    target.parent.mkdir(parents=True, exist_ok=True)
    _replace_lines(target, (encoded,))


def _remove_from_files(paths, keys):
    key_set = set(keys)
    if not key_set:
        return 0
    removed = 0
    for path in paths:
        if not path.is_file() or path.is_symlink() or path.stat().st_nlink != 1:
            continue
        kept = []
        changed = False
        with path.open("rb") as handle:
            for raw in handle:
                try:
                    record = json.loads(raw.decode("utf-8"))
                except ValueError, RecursionError:
                    kept.append(raw)
                    continue
                if (
                    isinstance(record, dict)
                    and type(record.get("pid")) is int
                    and type(record.get("seq")) is int
                    and isinstance(record.get("run_id"), str)
                    and record["run_id"]
                    and Events.record_key(record) in key_set
                ):
                    removed += 1
                    changed = True
                else:
                    kept.append(raw)
        if changed:
            _replace_lines(path, kept)
    return removed


def _record_count(paths):
    count = 0
    for path in paths:
        if not path.is_file() or path.is_symlink():
            continue
        with suppress(OSError), path.open("rb") as handle:
            count += sum(1 for _line in handle)
    return count


def _families(paths, stems=STEM_SOURCES):
    """只管理本程序命名的文件；备份和当前文件共用一把锁。"""
    groups = {}
    for path in paths:
        match = FAMILY_RE.fullmatch(path.name)
        if match and match.group(1) in stems and not path.is_symlink():
            groups[(match.group(1), match.group(2))] = path.with_name(
                "%s-%s.jsonl" % (match.group(1), match.group(2))
            )
    return groups


def _enforce_soft_limit(directory, active_path_for_writer):
    """回收最旧的新格式日志，绝不删除有活跃写入者的文件。"""
    root = Path(directory)
    snapshot = {}
    total = 0
    for path in root.glob("*.jsonl"):
        if not FAMILY_RE.fullmatch(path.name) or path.is_symlink():
            continue
        try:
            info = path.stat()
        except OSError:
            continue
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            continue
        snapshot[path] = info
        total += info.st_size
    if total <= LOG_DIRECTORY_MAX_BYTES:
        return

    groups = _families(snapshot)
    ordered_groups = sorted(
        groups.values(),
        key=lambda current: min(
            (
                snapshot[path].st_mtime_ns
                for path in _family_files(current)
                if path in snapshot
            ),
            default=0,
        ),
    )
    for current in ordered_groups:
        if current == active_path_for_writer:
            continue
        with LogFileLock(current, blocking=False) as lock:
            if not lock.locked:
                continue
            # 先回收备份。拿到锁之前可能已经换过文件，不删后来写入的数据。
            family = [path for path in _family_files(current) if path in snapshot]
            family.sort(key=lambda path: (path == current, snapshot[path].st_mtime_ns))
            for path in family:
                if total <= LOG_DIRECTORY_MAX_BYTES:
                    return
                try:
                    info = path.stat(follow_symlinks=False)
                    original = snapshot[path]
                    if (
                        not os.path.samestat(info, original)
                        or info.st_mtime_ns != original.st_mtime_ns
                        or info.st_size != original.st_size
                        or info.st_nlink != 1
                    ):
                        continue
                    path.unlink()
                except OSError:
                    continue
                total -= info.st_size


class EventWriter:
    """将单进程、单来源的规范记录追加到对应 JSONL 文件。"""

    def __init__(self, directory, source, *, factory=None):
        self.source = str(source).strip().lower()
        self.factory = factory or get_factory(self.source)
        if self.factory.source != self.source:
            raise ValueError("事件工厂来源与写入器来源不一致")
        self.pid = self.factory.pid
        self.run_id = self.factory.run_id
        self.path = active_path(directory, self.source, self.pid)
        self.storage_error = ""
        self._lock = threading.RLock()
        self._file_lock = LogFileLock(self.path, blocking=False)
        self._closed = False
        if not self._file_lock.locked:
            self.storage_error = "日志文件正由另一写入者使用：%s" % self.path

    @property
    def locked(self):
        """指示当前写入器是否拥有对应文件家族锁。"""
        return self._file_lock.locked

    def append(self, record):
        """追加一条 JSONL 记录，写入失败时返回 False 并记录原因。"""
        with self._lock:
            if self._closed or not self._file_lock.locked:
                if not self.storage_error:
                    self.storage_error = "日志写入器未持有文件锁"
                return False
            try:
                # 不能沿目录中伪装成 PID 日志的链接向别的文件追加数据。
                if self.path.is_symlink() or (
                    self.path.exists() and self.path.stat().st_nlink != 1
                ):
                    raise PermissionError("拒绝写入指向其他文件的日志链接")
                bounded = _bounded_record(record)
                if bounded.get("source") != self.source:
                    raise ValueError("日志来源与写入器不一致")
                encoded = _encode_record(bounded) + b"\n"
                if len(encoded) > MAX_RECORD_BYTES:
                    raise ValueError("日志记录超过 64 KiB 上限")
                if (
                    self.path.exists()
                    and self.path.stat().st_size + len(encoded) > LOG_MAX_BYTES
                ):
                    _rotate(self.path)
                with self.path.open("ab", buffering=0) as handle:
                    written = handle.write(encoded)
                    if written != len(encoded):
                        raise OSError("日志记录未完整写入")
                # 追加已成功，其他进程恰好轮转或退出不应让调用者重写这一条。
                with suppress(OSError):
                    _enforce_soft_limit(self.path.parent, self.path)
                self.storage_error = ""
                return True
            except (OSError, TypeError, ValueError) as error:
                self.storage_error = "日志保存失败：%s" % error
                return False

    def remove(self, keys):
        """仅在持有家族锁时删除本 PID 当前文件及轮转备份中的记录。"""
        with self._lock:
            if not self._file_lock.locked:
                self.storage_error = "无法安全删除：日志文件由其他进程使用"
                return 0
            try:
                removed = _remove_from_files(_family_files(self.path), keys)
                self.storage_error = ""
                return removed
            except OSError as error:
                self.storage_error = "日志删除失败：%s" % error
                return 0

    def close(self):
        """释放本进程对当前日志家族的排他锁。"""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._file_lock.close()


def append_event(
    directory,
    source,
    category,
    level,
    event,
    message,
    attrs=None,
    error=None,
    details="",
    logger_name="",
    line_number=0,
):
    """用短生命周期写入器追加一条早期启动或应急日志记录。"""
    factory = get_factory(source)
    writer = EventWriter(directory, source, factory=factory)
    try:
        record = factory.create(
            level,
            category,
            message,
            details,
            logger_name,
            line_number,
            event=event,
            attrs=attrs,
            error=error,
        )
        return record if writer.append(record) else None
    finally:
        writer.close()


def mutate_group(directory, source, operation, keys=None):
    """安全修改指定来源的非活跃 JSONL 文件家族。

    Returns:
        tuple[int, tuple[str, ...]]: 变更记录数，以及因有活动写入者而跳过的 PID。
    """
    normalized_source = str(source).strip().lower()
    if normalized_source not in SOURCE_STEMS:
        raise ValueError("未知日志来源：%s" % source)
    if operation not in ("clear", "remove"):
        raise ValueError("不支持的日志操作：%s" % operation)
    root = Path(directory)
    groups = _families(root.glob("*.jsonl"), {SOURCE_STEMS[normalized_source]})
    changed = 0
    skipped = []
    for (_stem, process_id), current in sorted(groups.items()):
        lock = LogFileLock(current, blocking=False)
        if not lock.locked:
            skipped.append(process_id)
            continue
        try:
            paths = _family_files(current)
            if any(
                path.is_symlink()
                or (path.exists() and (not path.is_file() or path.stat().st_nlink != 1))
                for path in paths
            ):
                skipped.append(process_id)
                continue
            if operation == "clear":
                changed += _record_count(paths)
                for path in paths:
                    with suppress(FileNotFoundError):
                        path.unlink()
            else:
                changed += _remove_from_files(paths, keys or ())
        except OSError:
            skipped.append(process_id)
        finally:
            lock.close()
    return changed, tuple(sorted(set(skipped)))
