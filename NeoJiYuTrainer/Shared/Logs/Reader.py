# SPDX-License-Identifier: MIT
"""只读汇总新旧运行日志，并把来源归一为统一事件字典。"""

import hashlib
import heapq
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from NeoJiYuTrainer.Shared.Logs import Events
from NeoJiYuTrainer.Shared.Logs.Files import FAMILY_RE, MAX_RECORD_BYTES, STEM_SOURCES

_PYTHON_HEADER_RE = re.compile(
    r"^(?P<time>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3}) "
    r"\[(?P<thread_id>\d+)\] \[(?P<thread_name>[^\]]+)\] "
    r"(?P<level>DEBUG|INFO|WARNING|ERROR)\s+"
    r"(?P<logger>[^:\s]+):(?P<line>\d+) - \[(?P<category>[^\]]*)\] "
    r"(?P<message>.*)$"
)
_HOST_HEADER_RE = re.compile(
    r"^\[(?P<time>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3})\] "
    r"\[(?P<level>[DIWE])\] (?P<message>.*)$"
)
_NET_HEADER_RE = re.compile(
    r"^\[(?P<time>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3})\] "
    r"\[(?P<pid>\d+)\] \[(?P<level>[DIWE])\] (?P<message>.*)$"
)
_GUARD_HEADER_RE = re.compile(
    r"^(?P<time>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3}) "
    r"\[(?P<pid>\d+)\] \[(?P<level>[DIWE])\] (?P<message>.*)$"
)
_FATAL_MARKER_RE = re.compile(r"(?m)^(?:Fatal Python error:|Windows fatal exception:)")
_FATAL_START_RE = re.compile(
    r"(?m)^===== 进程启动 (?P<time>.+?) pid=(?P<pid>\d+) "
    r"run_id=(?P<run_id>[A-Za-z0-9_-]+) =====$"
)
_FATAL_LEGACY_START_RE = re.compile(r"(?m)^===== 进程启动 (?P<time>.+?) =====$")
_FATAL_LOG_RE = re.compile(r"^Fatal-(\d+)\.log$")


def _legacy_run_id(path):
    return (
        "legacy-"
        + hashlib.sha256(str(path).encode("utf-8", "replace")).hexdigest()[:16]
    )


def _iso_utc(value, path):
    """把记录时间转换到 RFC3339 UTC；旧无时区时间按本地时间解释。"""
    text = str(value or "").strip()
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(
            timezone.utc
        )
    except OSError, ValueError, OverflowError:
        try:
            parsed = datetime.fromtimestamp(Path(path).stat().st_mtime, timezone.utc)
        except OSError, ValueError, OverflowError:
            parsed = datetime.now(timezone.utc)
    return parsed.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _source_from_path(path):
    name = Path(path).name
    match = FAMILY_RE.fullmatch(name)
    if match:
        return STEM_SOURCES[match.group(1)]
    if name.startswith("Runtime"):
        return "gui"
    if name.startswith("Cli"):
        return "cli"
    if name.startswith("Host"):
        return "host"
    if name.startswith("Net"):
        return "net"
    if name.startswith("Guard-"):
        return "guard"
    return "unknown"


def _pid_from_path(path):
    name = Path(path).name
    match = re.search(r"(?:Runtime|Cli|Host|Net|Guard|Fatal)-(\d+)(?:-|\.)", name)
    return _integer(match.group(1)) if match else 0


def _integer(value, default=0):
    """损坏的数字字段不应中断整个文件的显示和导出。"""
    try:
        return int(value or default)
    except TypeError, ValueError, OverflowError:
        return default


def _normalize_record(record, path, line_number, source=None, fallback_pid=0):
    if not isinstance(record, dict):
        return None
    normalized_source = str(
        source or record.get("source") or _source_from_path(path)
    ).lower()
    if normalized_source not in Events.LOG_SOURCES:
        normalized_source = _source_from_path(path)
    if normalized_source not in Events.LOG_SOURCES:
        return None
    try:
        level = Events.normalize_level(record.get("level", "INFO"))
    except ValueError:
        return None
    record_pid = _integer(record.get("pid"), fallback_pid)
    run_id = str(record.get("run_id") or _legacy_run_id(path))
    seq = _integer(record.get("seq"), line_number)
    message = record.get("message", record.get("body", ""))
    normalized = {
        "v": 1,
        "ts": _iso_utc(record.get("ts", record.get("time")), path),
        "level": level,
        "source": normalized_source,
        "pid": record_pid,
        "run_id": run_id,
        "seq": seq,
        "message": str(message),
        "_path": str(path),
        "_line": int(line_number),
    }
    for key in (
        "category",
        "details",
        "logger_name",
        "thread_name",
        "event",
        "attrs",
        "error",
        "truncated",
    ):
        if key in record and record[key] not in (None, ""):
            normalized[key] = record[key]
    if "logger_name" not in normalized and record.get("logger"):
        normalized["logger_name"] = str(record["logger"])
    if "line_number" in record or "line" in record:
        normalized["line_number"] = _integer(
            record.get("line_number") or record.get("line")
        )
    if "thread_id" in record:
        normalized["thread_id"] = _integer(record["thread_id"])
    for key in ("category", "thread_name", "logger_name", "event", "details"):
        if key in normalized:
            normalized[key] = str(normalized[key])
    if "category" not in normalized:
        normalized["category"] = {
            "gui": "应用",
            "cli": "命令行",
            "host": "宿主",
            "net": "网络",
            "guard": "课堂防护",
            "fatal": "崩溃诊断",
        }[normalized_source]
    return normalized


def _candidate_paths(directory, source, include_backups):
    root = Path(directory)
    if not root.is_dir():
        return []
    allowed = set(Events.LOG_SOURCES if source == "all" else (source,))
    paths = set()
    for path in root.iterdir():
        if not path.is_file() or path.is_symlink():
            continue
        name = path.name
        json_match = FAMILY_RE.fullmatch(name)
        if json_match:
            mapped = STEM_SOURCES[json_match.group(1)]
            is_backup = json_match.group(3) is not None
            if mapped in allowed and (include_backups or not is_backup):
                paths.add(path)
            continue
        fatal_match = _FATAL_LOG_RE.match(name)
        if fatal_match and "fatal" in allowed:
            paths.add(path)
            continue
        if name == "Fatal.log" and "fatal" in allowed:
            paths.add(path)
            continue
        for stem, mapped in (
            ("Runtime", "gui"),
            ("Cli", "cli"),
            ("Host", "host"),
            ("Net", "net"),
        ):
            current_name = stem + ".log"
            backup_re = re.compile(r"^%s-old[1-5]\.log$" % stem)
            if mapped in allowed and (
                name == current_name or (include_backups and backup_re.match(name))
            ):
                paths.add(path)
        guard = re.match(r"^Guard-(\d+)(?:-old[1-5])?\.log$", name)
        if guard and "guard" in allowed and (include_backups or "-old" not in name):
            paths.add(path)
    return sorted(paths, key=lambda item: item.name.casefold())


def _records_from_jsonl(path, source):
    path_pid = _pid_from_path(path)
    try:
        handle = path.open("rb")
    except OSError:
        return
    with handle:
        line_number = 0
        draining_long_line = False
        while True:
            raw = handle.readline(MAX_RECORD_BYTES + 1)
            if not raw:
                break
            line_number += 1
            if draining_long_line:
                if raw.endswith(b"\n"):
                    draining_long_line = False
                continue
            if len(raw) > MAX_RECORD_BYTES:
                draining_long_line = not raw.endswith(b"\n")
                continue
            try:
                data = json.loads(raw.decode("utf-8-sig"))
            except ValueError, RecursionError:
                # 进程中断可能留下半条记录，只跳过损坏的这一行。
                continue
            normalized = _normalize_record(
                data, path, line_number, source=source, fallback_pid=path_pid
            )
            if normalized is not None:
                yield normalized


def _legacy_text_record(block, path, line_number, source):
    head = block[0]
    match = _PYTHON_HEADER_RE.match(head)
    if match:
        data = {
            "time": match.group("time"),
            "level": match.group("level"),
            "message": match.group("message"),
            "thread_id": match.group("thread_id"),
            "thread_name": match.group("thread_name"),
            "logger_name": match.group("logger"),
            "line_number": match.group("line"),
            "category": match.group("category"),
        }
        if len(block) > 1:
            data["details"] = "\n".join(
                line[4:] if line.startswith("    ") else line for line in block[1:]
            )
    else:
        match = {
            "host": _HOST_HEADER_RE,
            "net": _NET_HEADER_RE,
            "guard": _GUARD_HEADER_RE,
        }.get(source)
        parsed = match.match(head) if match else None
        if parsed:
            data = {
                "time": parsed.group("time"),
                "level": parsed.group("level"),
                "message": parsed.group("message"),
            }
            if parsed.groupdict().get("pid"):
                data["pid"] = parsed.group("pid")
            if len(block) > 1:
                data["details"] = "\n".join(block[1:])
        else:
            data = {
                "time": "",
                "level": "INFO",
                "message": head,
                "details": "\n".join(block[1:]) if len(block) > 1 else "",
            }
    return _normalize_record(
        data, path, line_number, source=source, fallback_pid=_pid_from_path(path)
    )


def _records_from_legacy(path, source):
    if source not in ("gui", "cli", "host", "net", "guard"):
        return
    try:
        lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    except OSError:
        return
    header_re = {
        "gui": _PYTHON_HEADER_RE,
        "cli": _PYTHON_HEADER_RE,
        "host": _HOST_HEADER_RE,
        "net": _NET_HEADER_RE,
        "guard": _GUARD_HEADER_RE,
    }[source]
    block = []
    block_line = 0

    def flush():
        if not block:
            return None
        result = _legacy_text_record(block, path, block_line, source)
        block.clear()
        return result

    for line_number, line in enumerate(lines, start=1):
        if line.lstrip().startswith("{"):
            previous = flush()
            if previous is not None:
                yield previous
            try:
                data = json.loads(line)
            except ValueError, RecursionError:
                continue
            normalized = _normalize_record(
                data,
                path,
                line_number,
                source=source,
                fallback_pid=_pid_from_path(path),
            )
            if normalized is not None:
                yield normalized
            continue
        match = header_re.match(line)
        if match:
            previous = flush()
            if previous is not None:
                yield previous
            block.append(line)
            block_line = line_number
        elif block:
            block.append(line)
        elif line.strip():
            block.append(line)
            block_line = line_number
    previous = flush()
    if previous is not None:
        yield previous


def _fatal_records(path):
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return
    markers = list(_FATAL_MARKER_RE.finditer(text))
    if not markers:
        return
    filename_pid = _pid_from_path(path)
    starts = list(_FATAL_START_RE.finditer(text))
    legacy_starts = list(_FATAL_LEGACY_START_RE.finditer(text))
    for sequence, marker in enumerate(markers, start=1):
        next_marker = markers[sequence] if sequence < len(markers) else None
        end = next_marker.start() if next_marker else len(text)
        raw = text[marker.start() : end].strip()
        start = None
        for candidate in starts:
            if candidate.start() <= marker.start():
                start = candidate
        pid = filename_pid
        run_id = _legacy_run_id(path)
        timestamp = ""
        if start:
            pid = _integer(start.group("pid"), filename_pid)
            run_id = start.group("run_id")
            timestamp = start.group("time")
        else:
            for candidate in legacy_starts:
                if candidate.start() <= marker.start():
                    timestamp = candidate.group("time")
        first_line = raw.splitlines()[0] if raw else marker.group(0)
        record = {
            "v": 1,
            "ts": _iso_utc(timestamp, path),
            "level": "ERROR",
            "source": "fatal",
            "pid": pid,
            "run_id": run_id,
            "seq": sequence,
            "category": "崩溃诊断",
            "event": "process.fatal",
            "message": first_line,
            "details": raw,
            "attrs": {"path": path.name},
            "_path": str(path),
            "_line": text.count("\n", 0, marker.start()) + 1,
        }
        yield record


def iter_records(directory, source="all", *, include_backups=False):
    """逐条读取 JSONL、早期 JSONL、旧文本及硬崩溃记录。

    `source` 可为 `all`、`gui`、`cli`、`host`、`net`、`guard` 或 `fatal`。
    读取为只读操作，不迁移、不改写任何旧文件。
    """
    normalized_source = str(source).strip().lower()
    if normalized_source != "all" and normalized_source not in Events.LOG_SOURCES:
        raise ValueError("未知日志来源：%s" % source)
    for path in _candidate_paths(directory, normalized_source, include_backups):
        if path.suffix.lower() == ".jsonl":
            yield from _records_from_jsonl(path, _source_from_path(path))
            continue
        if path.name.startswith("Fatal"):
            yield from _fatal_records(path)
            continue
        mapped_source = _source_from_path(path)
        yield from _records_from_legacy(path, mapped_source)


def recent_records(directory, source="all", limit=2000, *, include_backups=False):
    """返回按时间升序排列的最近 `limit` 条记录。

    只在内存中保留最新的 `limit` 条，避免启用轮转备份或多来源查看时
    因长时间积累的旧日志而把整个日志目录读入内存。
    """
    count = max(0, int(limit))
    if count == 0:
        return []

    def key(item):
        return (
            str(item.get("ts", "")),
            str(item.get("_path", "")),
            int(item.get("_line", 0)),
        )

    records = heapq.nlargest(
        count,
        iter_records(directory, source=source, include_backups=include_backups),
        key=key,
    )
    records.sort(key=key)
    return records
