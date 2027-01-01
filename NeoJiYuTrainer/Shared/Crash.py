# SPDX-License-Identifier: MIT
"""运行异常事件与严重崩溃的原始 Python 堆栈兜底。"""

from __future__ import annotations

import contextlib
import faulthandler
import os
import sys
import tempfile
import threading
import traceback
import uuid
import weakref
from datetime import datetime
from pathlib import Path

from NeoJiYuTrainer.Shared.Logs import Files as event_files
from NeoJiYuTrainer.Shared.Paths import log_dir

_MAX_EXCEPTION_TEXT = 12 * 1024
_fatal_stream = None
_fatal_dir: Path | None = None
_fatal_pid: int | None = None
_install_dir: Path | None = None
_log_store_ref = None
_source = "gui"
_relaunch = None


def crash_dir(directory):
    """返回崩溃兜底文件所在的日志目录。"""
    return log_dir(directory)


def set_log_store(store):
    """绑定 GUI 日志存储；尚未创建窗口时异常走共享 JSONL 写入器。"""
    global _log_store_ref
    if store is None:
        _log_store_ref = None
        return
    try:
        _log_store_ref = weakref.ref(store)
    except TypeError:
        # 极少数测试替身不支持弱引用；仅测试期间持有它们的强引用。
        def get_store():
            return store

        _log_store_ref = get_store


def _current_log_store():
    """返回仍存活的 GUI 日志存储，避免进程级异常钩子延长窗口生命周期。"""
    return _log_store_ref() if _log_store_ref is not None else None


def install_exception_hooks(store=None, relaunch=None):
    """接入异常事件存储和可选重启回调；重复调用不会重复包装钩子。"""
    global _relaunch
    if store is not None:
        set_log_store(store)
    _relaunch = relaunch
    previous = sys.excepthook
    _patch_excepthook()
    _patch_thread_hook()
    _patch_unraisable_hook()
    return previous


def _thread_dump():
    """返回当前全部线程的 Python 栈；该文本只用于普通异常事件。"""
    try:
        with tempfile.TemporaryFile("w+b") as stream:
            faulthandler.dump_traceback(file=stream, all_threads=True)
            stream.seek(0)
            return stream.read().decode("utf-8", errors="replace")
    except OSError, ValueError:
        return ""


def _bounded_text(text):
    """限制普通异常事件的详情大小，保留明确的截断标记。"""
    value = str(text or "").rstrip()
    if len(value) <= _MAX_EXCEPTION_TEXT:
        return value
    marker = "\n……异常详情过长，已截断……"
    return value[: _MAX_EXCEPTION_TEXT - len(marker)] + marker


def _write_exception(
    exception_type, exception, tb, *, title, thread_name="", all_threads=False
):
    """写入一条结构化异常事件，不创建独立 CrashInfo/Pending 文件。"""
    store = _current_log_store()
    if _install_dir is None and store is None:
        return
    try:
        details = "".join(traceback.format_exception(exception_type, exception, tb))
        if all_threads:
            other_threads = _thread_dump().strip()
            if other_threads:
                details = "%s\n其他线程堆栈：\n%s" % (details.rstrip(), other_threads)
        details = _bounded_text(details)
        exception_type_name = "%s.%s" % (
            getattr(exception_type, "__module__", "builtins"),
            getattr(
                exception_type,
                "__qualname__",
                getattr(exception_type, "__name__", "Exception"),
            ),
        )
        exception_message = str(exception)
        if len(exception_message) > 4096:
            exception_message = exception_message[:4093] + "..."
        message = "%s：%s: %s" % (
            title,
            getattr(exception_type, "__name__", "Exception"),
            exception_message,
        )
        if thread_name:
            message = "%s（线程：%s）" % (message, thread_name)
        attrs = {
            "exception.type": exception_type_name,
            "exception.message": exception_message,
        }
        error = {
            "type": exception_type_name,
            "message": exception_message,
        }
        logger_name = "NeoJiYuTrainer.Shared.Crash._write_exception"
        if store is not None:
            store.add(
                "应用",
                message,
                level="ERROR",
                details=details,
                logger_name=logger_name,
                event="exception",
                attrs=attrs,
                error=error,
            )
        else:
            record = event_files.append_event(
                crash_dir(_install_dir),
                _source,
                "应用",
                "ERROR",
                "exception",
                message,
                attrs=attrs,
                error=error,
                details=details,
                logger_name=logger_name,
                line_number=0,
            )
            if record is None:
                raise OSError("早期异常事件未能写入 JSONL")
    except Exception as error:
        with contextlib.suppress(Exception):
            sys.__stderr__.write(
                "异常日志记录失败：%s；原异常：%s: %s\n"
                % (error, getattr(exception_type, "__name__", "Exception"), exception)
            )


def _patch_excepthook():
    """把主线程未捕获异常写成一条运行日志事件。"""
    previous = sys.excepthook
    if getattr(previous, "_jiyu_exception_event_hook", False):
        return

    def handle(exception_type, exception, tb):
        try:
            _write_exception(
                exception_type,
                exception,
                tb,
                title="未捕获异常",
                all_threads=True,
            )
        finally:
            try:
                if _relaunch is not None:
                    _relaunch()
            finally:
                previous(exception_type, exception, tb)

    handle._jiyu_exception_event_hook = True
    sys.excepthook = handle


def _patch_thread_hook():
    """把线程未捕获异常写成一条运行日志事件。"""
    previous = threading.excepthook
    if getattr(previous, "_jiyu_exception_event_hook", False):
        return

    def handle(args):
        try:
            if _install_dir is not None or _current_log_store() is not None:
                _write_exception(
                    args.exc_type,
                    args.exc_value,
                    args.exc_traceback,
                    title="线程未捕获异常",
                    thread_name=getattr(args.thread, "name", "?"),
                )
        finally:
            previous(args)

    handle._jiyu_exception_event_hook = True
    threading.excepthook = handle


def _patch_unraisable_hook():
    """把无法抛出的异常写成一条运行日志事件。"""
    previous = sys.unraisablehook
    if getattr(previous, "_jiyu_exception_event_hook", False):
        return

    def handle(args):
        try:
            if _install_dir is not None or _current_log_store() is not None:
                label = getattr(args.object, "__qualname__", type(args.object).__name__)
                _write_exception(
                    args.exc_type,
                    args.exc_value,
                    args.exc_traceback,
                    title="无法抛出的异常（%s）" % label,
                )
        finally:
            previous(args)

    handle._jiyu_exception_event_hook = True
    sys.unraisablehook = handle


def _close_fatal_stream():
    """关闭 faulthandler 的文件句柄并清除当前文件身份。"""
    global _fatal_stream, _fatal_dir, _fatal_pid
    with contextlib.suppress(Exception):
        faulthandler.disable()
    stream = _fatal_stream
    _fatal_stream = None
    _fatal_dir = None
    _fatal_pid = None
    if stream is not None:
        with contextlib.suppress(OSError):
            stream.close()


def install(directory, source="gui"):
    """安装普通异常事件钩子和硬崩溃原始堆栈兜底。

    调用方必须在用户同意使用须知后调用，避免同意前创建日志目录或文件。
    """
    global _fatal_stream, _fatal_dir, _fatal_pid, _install_dir, _source
    target = crash_dir(directory)
    _install_dir = Path(directory).resolve()
    _source = str(source or "gui")
    install_exception_hooks()
    target.mkdir(parents=True, exist_ok=True)

    pid = os.getpid()
    if _fatal_dir != target or _fatal_pid != pid or _fatal_stream is None:
        _close_fatal_stream()
        stream = open(  # noqa: SIM115 - faulthandler must retain this handle.
            event_files.fatal_path(target, pid),
            "a",
            encoding="utf-8",
            errors="replace",
        )
        run_id = uuid.uuid4().hex
        stream.write(
            "\n===== 进程启动 %s pid=%d run_id=%s =====\n"
            % (
                datetime.now().astimezone().isoformat(timespec="milliseconds"),
                pid,
                run_id,
            )
        )
        stream.flush()
        faulthandler.enable(file=stream, all_threads=True)
        _fatal_stream = stream
        _fatal_dir = target
        _fatal_pid = pid
    return target


def rebind_exception_logging(store, relaunch=None):
    """恢复内存异常日志存储与重启回调，不重新创建硬崩溃日志文件。"""
    global _relaunch
    set_log_store(store)
    _relaunch = relaunch


def close():
    """关闭硬崩溃兜底文件并解除日志存储绑定，供清除数据时使用。"""
    global _install_dir, _relaunch
    _close_fatal_stream()
    _install_dir = None
    set_log_store(None)
    _relaunch = None
