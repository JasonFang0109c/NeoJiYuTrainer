# SPDX-License-Identifier: GPL-3.0-or-later
"""TaskService 的界面协调逻辑。"""

import re
import time

from PySide6.QtCore import (
    Qt,
)

from NeoJiYuTrainerUI.Gui.Window.Data import CATEGORIES
from NeoJiYuTrainerUI.Gui.Workers.Tasks import start_worker

_FILE_TARGET = re.compile(r"目标\s+(\d+)/(\d+)（([^）]*)）")


class TaskService:
    """组织同一职责的界面操作，保留窗口作为 Qt 信号接收者。"""

    def __init__(self, window):
        self.window = window
        self._file_progress = {}

    def _claim_task(self, category, action):
        """确认当前没有任务在跑；已有任务时记一条 warning 并返回 False。"""
        window = self.window
        if window.thread is None and not getattr(window, "_task_queue", ()):
            return True
        window.logs.warning(
            category,
            "已有任务在运行，%s未开始" % action,
            "当前任务：%s；排队：%d"
            % (window.active_kind or "无", len(getattr(window, "_task_queue", ()))),
        )
        return False

    def _begin_task(self, kind, worker, finished, failed):
        """启动后台任务；已有任务在跑时改为排队，保证同一时间只跑一个。"""
        window = self.window
        if window.thread is not None:
            window._task_queue.append((kind, worker, finished, failed))
            position = len(window._task_queue)
            queued = window.pages[kind]
            if getattr(queued, "footer", None) is not None:
                queued.footer.set_status("已加入队列，前面还有 %d 个任务" % position)
            options = getattr(worker, "options", None)
            target = getattr(options, "target", None)
            details = "待执行任务数：%d" % position
            if target:
                details += "；目标：%s" % target
            window.logs.info(CATEGORIES[kind], "任务已加入队列", details)
            return
        window.active_kind = kind
        window.active_started_at = time.monotonic()
        window.thread = worker
        options = getattr(worker, "options", None)
        cancel_event = getattr(options, "cancel_event", None)
        if cancel_event is None:
            cancel_event = getattr(worker, "kwargs", {}).get("cancel_event")
        window.active_cancel = cancel_event
        if kind == "file":
            self._file_progress.clear()
            window.pages["file"].reset_progress()
        # 线程内日志在此注入：线程对象由各页面创建，统一在启动时补上分类与存储。
        worker.logs = window.logs
        worker.category = CATEGORIES.get(kind, "应用")
        worker.setParent(window)
        worker.progress.connect(window._task_progress, Qt.QueuedConnection)
        worker.completed.connect(finished, Qt.QueuedConnection)
        worker.failed.connect(failed, Qt.QueuedConnection)
        worker.finished.connect(window._thread_finished, Qt.QueuedConnection)
        worker.finished.connect(worker.deleteLater)
        window._set_busy(True)
        if not start_worker(worker):
            window.thread = None
            window.active_cancel = None
            window.active_started_at = None
            window.logs.error(
                CATEGORIES.get(kind, "应用"),
                "后台任务线程未能启动",
                "线程类：%s" % type(worker).__name__,
            )
            # _set_busy(False) 仍要通过 active_kind 找到对应页面，最后再清空。
            window._set_busy(False)
            window.active_kind = ""
            window._notify("任务启动失败", "后台线程未能创建", "错误")
            worker.deleteLater()
            if getattr(window, "_task_queue", ()) and not window.close_after_task:
                window._task_dispatch_timer.start(0)
            return
        window.logs.debug(
            CATEGORIES[kind],
            "后台任务已启动",
            "线程类：%s；排队任务数：%d"
            % (type(worker).__name__, len(window._task_queue)),
        )

    def _set_busy(self, busy):
        """按忙碌状态统一开关各页面的按钮与输入控件。"""
        window = self.window
        for page in window.network_pages:
            page.set_busy(busy, window.active_cancel is not None, queueable=True)
        window.pages["file"].set_busy(
            busy, window.active_cancel is not None, queueable=True
        )
        window.pages["settings"].clear_data_button.setEnabled(not busy)
        window.pages["logs"].cancel_button.setEnabled(
            busy and window.active_cancel is not None
        )
        for key, page in window.pages.items():
            footer = getattr(page, "footer", None)
            if footer is not None and key in CATEGORIES and key != window.active_kind:
                footer.set_temporary_status(
                    "其他任务正在执行，可继续加入队列" if busy else ""
                )
        active = window.pages[window.active_kind]
        active_footer = getattr(active, "footer", None)
        if active_footer is None:
            active.set_busy(busy)
        elif busy:
            active_footer.set_status("执行中，可继续加入队列")
        else:
            active_footer.finish_status()

    def _task_progress(self, message):
        window = self.window
        window.logs.debug(CATEGORIES[window.active_kind], message, "任务函数进度回调")
        active = window.pages[window.active_kind]
        if getattr(active, "footer", None) is not None:
            active.footer.set_status(message)
        if window.active_kind == "file":
            self._update_file_progress(message)

    def _update_file_progress(self, message):
        """解析目标下载进度：单目标直接显示，多目标按目标序号汇总。"""
        if "下载文件：" not in message:
            return
        prefix, separator, tail = message.rpartition("：")
        if not separator:
            return
        try:
            percent = int(tail.rstrip("%"))
        except ValueError:
            return
        match = _FILE_TARGET.search(prefix)
        page = self.window.pages["file"]
        if match is None:
            page.set_progress(percent)
            return
        index, total, host = (
            int(match.group(1)),
            max(1, int(match.group(2))),
            match.group(3),
        )
        self._file_progress[index] = max(0, min(100, percent))
        overall = sum(self._file_progress.values()) / total
        page.set_progress(
            overall,
            "目标 %d/%d（%s）：%d%%" % (index, total, host, max(0, min(100, percent))),
        )

    def cancel_task(self):
        """清空排队任务，并给正在运行的任务置位取消信号。"""
        window = self.window
        if window._task_queue:
            queued = len(window._task_queue)
            queued_kinds = {item[0] for item in window._task_queue}
            window._task_queue.clear()
            for key in queued_kinds:
                page = window.pages.get(key)
                footer = getattr(page, "footer", None)
                if footer is not None and key != window.active_kind:
                    footer.set_status("排队任务已取消")
            window.logs.info(
                CATEGORIES.get(window.active_kind, "任务"),
                "已取消全部排队任务",
                "排队任务数：%d" % queued,
            )
        if window.active_cancel and not window.active_cancel.is_set():
            window.active_cancel.set()
            window.pages[window.active_kind].footer.set_status("正在取消")
            for page in window.task_pages:
                page.footer.cancel_button.setEnabled(False)
            window.pages["logs"].cancel_button.setEnabled(False)
            window.logs.info(
                CATEGORIES[window.active_kind],
                "已请求取消",
                "任务：%s；耗时：%.3f 秒"
                % (
                    CATEGORIES[window.active_kind],
                    time.monotonic() - window.active_started_at,
                ),
            )

    def _thread_finished(self):
        """线程结束后清理状态，必要时关闭窗口或启动下一个排队任务。"""
        window = self.window
        finished_kind = window.active_kind
        started_at = window.active_started_at
        window.thread = None
        window.active_cancel = None
        window.active_started_at = None
        # 无论是否正在退出都复位忙碌状态：取消退出后页面不能残留进度环。
        window._set_busy(False)
        if window.close_after_task:
            dropped = len(window._task_queue)
            window._task_queue.clear()
            if dropped:
                window.logs.warning(
                    "应用", "退出时丢弃未开始的排队任务", "数量：%d" % dropped
                )
            window._task_dispatch_timer.start(0)
        window.active_kind = ""
        if finished_kind:
            elapsed = time.monotonic() - started_at if started_at is not None else 0.0
            window.logs.debug(
                CATEGORIES.get(finished_kind, "应用"),
                "后台线程已结束",
                "任务：%s；耗时：%.3f 秒；排队任务数：%d；关闭延后：%s"
                % (
                    finished_kind,
                    elapsed,
                    len(window._task_queue),
                    "是" if window.close_after_task else "否",
                ),
            )
        if window._task_queue and not window.close_after_task:
            window._task_dispatch_timer.start(0)

    def _dispatch_after_task(self):
        window = self.window
        if window._navigation_closed:
            return
        if window.close_after_task:
            window.close()
        else:
            window._start_next_task()

    def _start_next_task(self):
        """取出队首任务继续执行。"""
        window = self.window
        if window.thread is not None or not window._task_queue:
            return
        kind, worker, finished, failed = window._task_queue.pop(0)
        window.logs.debug(
            CATEGORIES[kind],
            "开始执行排队任务",
            "剩余排队任务数：%d" % len(window._task_queue),
        )
        window._begin_task(kind, worker, finished, failed)
