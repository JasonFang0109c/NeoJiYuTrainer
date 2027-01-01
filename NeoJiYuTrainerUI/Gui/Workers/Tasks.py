# SPDX-License-Identifier: GPL-3.0-or-later
"""图形界面的后台任务。"""

import time
import traceback
from queue import Queue
from threading import Event, Thread

from PySide6.QtCore import QObject, QThread, Signal, Slot


def is_cancelled_message(message):
    """判断任务失败消息是否表示用户取消或授权取消。"""
    text = str(message or "")
    return text == "操作已取消" or text.startswith("管理员授权已取消")


def start_worker(worker):
    """启动 QThread；极短任务可能在 start 返回前就已结束，同样视为成功。"""
    worker.start()
    return worker.isRunning() or worker.isFinished()


class _LoggingWorker(QThread):
    """后台线程公共部分：进度、结果、失败信号与可选日志通道。

    Attributes:
        logs: 运行日志存储；为空时不写日志，便于测试单独构造线程。
        category: 写日志时使用的功能分类。
    """

    progress = Signal(str)
    completed = Signal(object)
    failed = Signal(str, str)

    def __init__(self, logs=None, category="应用"):
        super().__init__()
        self.logs = logs
        self.category = category

    def _log(self, level, message, details=""):
        """写线程内日志；没有日志存储时跳过，避免后台线程强依赖界面对象。"""
        if self.logs is None:
            return
        getattr(self.logs, level)(self.category, message, details)


class SendWorker(_LoggingWorker):
    """在后台线程执行报文发送，通过信号回报进度与结果。

    Attributes:
        options: 发送参数，取消时由主窗口置位其中的 cancel_event。
        runner: 实际执行发送的函数，由调用方传入，通常是
            ``send_service.execute_send_report``。
    """

    def __init__(self, options, runner, logs=None, category="应用"):
        super().__init__(logs=logs, category=category)
        self.options = options
        self.runner = runner

    def run(self):
        """执行发送；失败时把消息与堆栈一起交给界面。"""
        started = time.monotonic()
        self._log(
            "debug",
            "发送线程开始执行",
            "目标：%s；端口：%s；轮数：%s；消息长度：%d；命令长度：%d"
            % (
                getattr(self.options, "target", ""),
                getattr(self.options, "port", ""),
                getattr(self.options, "loops", ""),
                len(getattr(self.options, "message", "") or ""),
                len(getattr(self.options, "command", "") or ""),
            ),
        )
        try:
            outcome = self.runner(self.options, report=self.progress.emit)
        except RuntimeError as error:
            details = traceback.format_exc()
            if is_cancelled_message(str(error)):
                self._log(
                    "debug",
                    "发送线程因取消结束",
                    "耗时：%.3f 秒；异常：%s" % (time.monotonic() - started, error),
                )
            else:
                self._log(
                    "debug",
                    "发送线程因异常结束",
                    "耗时：%.3f 秒；异常类型：%s\n%s"
                    % (
                        time.monotonic() - started,
                        type(error).__name__,
                        details.rstrip(),
                    ),
                )
            self.failed.emit(str(error), details)
        except Exception as error:
            details = traceback.format_exc()
            self._log(
                "debug",
                "发送线程因异常结束",
                "耗时：%.3f 秒；异常类型：%s\n%s"
                % (time.monotonic() - started, type(error).__name__, details.rstrip()),
            )
            self.failed.emit("发送失败：%s" % error, details)
        else:
            self._log(
                "debug",
                "发送线程执行完成",
                "耗时：%.3f 秒" % (time.monotonic() - started),
            )
            self.completed.emit(outcome)


class ProbeWorker(_LoggingWorker):
    """在后台线程执行一次无参查询，把结果或异常交给界面。

    进程枚举失败时会退回 tasklist，放在界面线程会卡住绘制，这里统一挪到线程里。

    Attributes:
        function: 要执行的查询函数，调用时不带参数。
    """

    def __init__(self, function, logs=None, category="应用"):
        super().__init__(logs=logs, category=category)
        self.function = function

    def run(self):
        """执行查询；异常连同堆栈返回，确保界面可以解除忙碌状态。"""
        name = getattr(self.function, "__name__", "")
        try:
            result = self.function()
        except Exception as error:
            details = traceback.format_exc()
            self._log("debug", "后台查询失败", "函数：%s\n%s" % (name, details))
            self.failed.emit(str(error), details)
        else:
            self.completed.emit(result)


class TaskWorker(_LoggingWorker):
    """在后台线程执行任意带 ``report`` 回调的函数。

    Attributes:
        function: 要执行的函数，调用时会自动注入 ``report`` 关键字参数。
        args: 位置参数。
        kwargs: 关键字参数。
    """

    def __init__(self, function, *args, logs=None, category="应用", **kwargs):
        super().__init__(logs=logs, category=category)
        self.function = function
        self.args = args
        self.kwargs = kwargs

    def run(self):
        """执行目标函数；异常统一转成 failed 信号。"""
        started = time.monotonic()
        self._log(
            "debug",
            "后台任务开始执行",
            "函数：%s" % getattr(self.function, "__name__", ""),
        )
        try:
            result = self.function(*self.args, report=self.progress.emit, **self.kwargs)
        except Exception as error:
            details = traceback.format_exc()
            self._log(
                "debug",
                "后台任务因异常结束",
                "函数：%s；耗时：%.3f 秒；异常类型：%s\n%s"
                % (
                    getattr(self.function, "__name__", ""),
                    time.monotonic() - started,
                    type(error).__name__,
                    details.rstrip(),
                ),
            )
            self.failed.emit(str(error), details)
        else:
            self._log(
                "debug",
                "后台任务执行完成",
                "函数：%s；耗时：%.3f 秒"
                % (getattr(self.function, "__name__", ""), time.monotonic() - started),
            )
            self.completed.emit(result)


class ProbeJob:
    """一次提交给常驻查询线程的后台查询句柄。"""

    def __init__(self, purpose, function):
        self.purpose = purpose
        self.function = function
        self._done = Event()

    def wait(self, timeout_ms=None):
        """等待查询完成；timeout_ms 为毫秒，None 表示一直等待。"""
        timeout = None if timeout_ms is None else max(0, timeout_ms) / 1000.0
        return self._done.wait(timeout)

    def mark_done(self):
        """标记查询已经执行完毕。"""
        self._done.set()


class ProbeBridge(QObject):
    """把常驻查询线程的结果切回创建它的界面线程。"""

    def __init__(self, on_completed, on_failed, parent=None):
        super().__init__(parent)
        self._on_completed = on_completed
        self._on_failed = on_failed

    @Slot(object, object)
    def completed(self, job, result):
        self._on_completed(job, result)

    @Slot(object, str, str)
    def failed(self, job, message, details):
        self._on_failed(job, message, details)


class ProbeRunner(QObject):
    """常驻后台查询线程：复用同一守护线程顺序执行提交的查询。

    使用守护线程而不是 QThread，窗口被强制销毁时不会因仍有 QThread
    在运行而触发 Qt 致命退出；正常退出仍由调用方 stop() 并等待收尾。
    """

    completed = Signal(object, object)
    failed = Signal(object, str, str)

    def __init__(self, logs=None, category="应用", parent=None):
        super().__init__(parent)
        self.logs = logs
        self.category = category
        self._queue = Queue()
        self._thread = None
        self._stopping = False

    def submit(self, job):
        """提交一次查询；线程已停止或无法启动时返回 False。"""
        if self._stopping:
            return False
        thread = self._thread
        if thread is None or not thread.is_alive():
            thread = Thread(target=self._run, name="ProbeRunner", daemon=True)
            try:
                thread.start()
            except RuntimeError:
                return False
            self._thread = thread
        self._queue.put(job)
        return True

    def stop(self):
        """请求线程在当前查询结束后退出。"""
        if self._stopping:
            return
        self._stopping = True
        self._queue.put(None)

    def isRunning(self):
        """后台线程是否仍在运行。"""
        thread = self._thread
        return bool(thread is not None and thread.is_alive())

    def wait(self, timeout_ms=None):
        """等待后台线程结束；timeout_ms 为毫秒，None 表示一直等待。"""
        thread = self._thread
        if thread is None:
            return True
        timeout = None if timeout_ms is None else max(0, timeout_ms) / 1000.0
        thread.join(timeout)
        return not thread.is_alive()

    def _run(self):
        while True:
            job = self._queue.get()
            if job is None:
                break
            name = getattr(job.function, "__name__", "")
            try:
                result = job.function()
            except Exception as error:
                details = traceback.format_exc()
                if self.logs is not None:
                    self.logs.debug(
                        self.category,
                        "后台查询失败",
                        "函数：%s\n%s" % (name, details),
                    )
                self.failed.emit(job, str(error), details)
            else:
                self.completed.emit(job, result)
            job.mark_done()
