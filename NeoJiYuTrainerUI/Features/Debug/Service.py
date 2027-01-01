# SPDX-License-Identifier: GPL-3.0-or-later
"""调试页的界面协调：构造上下文、执行命令并回写输出。"""

import traceback

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices

from NeoJiYuTrainer.Features.Debug import Service as debug
from NeoJiYuTrainer.Features.Debug.Data import COMMAND_BY_NAME, DANGEROUS_COMMANDS
from NeoJiYuTrainerUI.Gui.Workers.Tasks import TaskWorker, start_worker

CATEGORY = "调试"
# 这些命令会从后台线程操作 GuardSession 的句柄与共享内存，执行期间必须暂停
# 界面线程的 PID 看护、心跳与远程命令轮询，避免两边同时读写同一句柄。
GUARD_COMMANDS = frozenset({"ss", "ckend", "uj", "ukt", "sss", "ssr"})


def _run_debug_task(line, context, report=None):
    """后台任务包装：执行一条调试命令并返回结果字典。"""
    return debug.run_command(line, context)


class DebugGuiService(QObject):
    """把调试命令接到当前窗口的页面与防护会话。

    命令在后台线程执行：结束学生端进程等操作会等待系统命令或进程退出，
    最长可达十几秒，放在界面线程里会让整个窗口无响应。
    需要操作界面的回调通过 ``uiCall`` 排队回界面线程执行。
    """

    uiCall = Signal(object)

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self._worker = None
        self._guard_monitoring_paused = False
        self.uiCall.connect(self._run_ui_call, Qt.ConnectionType.QueuedConnection)

    def _run_ui_call(self, callback):
        """在界面线程执行命令的回调；回调失败只记日志。"""
        try:
            callback()
        except Exception as error:
            self.window.logs.warning(
                CATEGORY,
                "调试命令界面回调失败",
                "%s\n%s" % (error, traceback.format_exc().rstrip()),
            )

    def _ui(self, callback):
        """把回调排到界面线程，供后台线程里的命令调用。"""
        self.uiCall.emit(callback)

    def busy(self):
        """是否有调试命令仍在后台执行或等待结束槽处理。"""
        return self._worker is not None

    def execute(self, line, quick=False):
        """执行一条命令；快捷按钮触发的危险命令先二次确认。"""
        window = self.window
        page = window.pages.get("debug")
        if page is None:
            return
        name = str(line or "").strip().split(maxsplit=1)
        name = name[0].casefold() if name else ""
        if self._worker is not None:
            window.logs.warning(CATEGORY, "调试命令被忽略", "上一条命令仍在执行")
            page.append_output("warning", "上一条调试命令还在执行，请稍候")
            return
        if window._classroom_service.busy():
            # 课堂页的注入/停止/策略更新可能正在改同一批会话与共享内存；
            # 调试命令（ss/uj/ukt 等）不能并发插进来。
            window.logs.warning(CATEGORY, "调试命令被忽略", "课堂助手正在执行操作")
            page.append_output("warning", "课堂助手正在执行操作，请等它完成后再试")
            return
        if quick and name in DANGEROUS_COMMANDS:
            command = COMMAND_BY_NAME.get(name)
            title = command.help if command is not None else name
            if not window._confirm(
                "调试操作",
                "即将执行调试命令：%s\n该命令可能存在危险，确定继续吗？" % title,
                "执行",
            ):
                window.logs.info(CATEGORY, "用户取消了危险调试命令", title)
                return
        context = debug.DebugContext(
            data_dir=window.data_dir,
            guard_sessions=tuple(window._classroom_service.debug_guard_sessions()),
            on_guard_stopped=lambda: self._ui(
                window._classroom_service.debug_clear_guard
            ),
            open_page=lambda path: self._ui(lambda: window.show_page(path)),
            open_url=lambda url: self._ui(lambda: QDesktopServices.openUrl(QUrl(url))),
            hide_window=lambda: self._ui(window.hide),
            quit_app=lambda: self._ui(window.quit_application),
            refresh_student=lambda: self._ui(
                lambda: window.refresh_student_processes("debug")
            ),
        )
        worker = TaskWorker(
            _run_debug_task,
            str(line or ""),
            context,
            logs=window.logs,
            category=CATEGORY,
        )
        worker.setObjectName("debug-command")
        worker.completed.connect(
            lambda result, text=str(line or ""): self._done(text, result)
        )
        worker.failed.connect(self._failed)
        worker.finished.connect(lambda item=worker: self._finished(item))
        worker.finished.connect(worker.deleteLater)
        self._worker = worker
        page.set_busy(True)
        paused = name in GUARD_COMMANDS
        if paused:
            window._classroom_service.pause_guard_monitoring()
            self._guard_monitoring_paused = True
        if not start_worker(worker):
            self._worker = None
            page.set_busy(False)
            if self._guard_monitoring_paused:
                self._guard_monitoring_paused = False
                window._classroom_service.resume_guard_monitoring()
            self.window.logs.error(
                CATEGORY,
                "调试命令线程未能启动",
                "线程类：%s" % type(worker).__name__,
            )
            page.append_output("error", "后台线程未能创建，命令未执行")
            worker.deleteLater()
            return
        if not quick:
            record = getattr(page, "record_command", None)
            if callable(record):
                record(line)

    def _done(self, line, result):
        """命令完成：把结果写进调试页并记录日志。"""
        page = self.window.pages.get("debug")
        if page is not None:
            page.append_output(
                "info" if result.get("ok") else "error", result.get("message", "")
            )
        if result.get("ok"):
            self.window.logs.info(CATEGORY, "调试命令执行完成", line)
        else:
            self.window.logs.warning(
                CATEGORY,
                "调试命令执行失败",
                "%s；%s" % (line, result.get("message") or "未知失败原因"),
            )

    def _resume_guard_monitoring(self):
        """恢复课堂助手定时器；新防护命令已重新暂停时跳过。"""
        if not self._guard_monitoring_paused:
            self.window._classroom_service.resume_guard_monitoring()

    def _failed(self, message, details):
        """命令异常：显示原因并写日志。"""
        page = self.window.pages.get("debug")
        if page is not None:
            page.append_output("error", message)
        self.window.logs.error(
            CATEGORY, "调试命令异常结束", "%s\n%s" % (message, details)
        )

    def _finished(self, worker):
        """线程真正结束后释放引用并恢复输入。"""
        if self._worker is worker:
            self._worker = None
        page = self.window.pages.get("debug")
        if page is not None:
            page.set_busy(False)
        if self._guard_monitoring_paused:
            self._guard_monitoring_paused = False
            # 先让命令通过 uiCall 排队的“清理防护状态”回调执行完，再恢复定时器。
            QTimer.singleShot(0, self._resume_guard_monitoring)
        # 关闭请求因调试命令未结束被推迟时，命令结束后重新走一遍关闭流程。
        if getattr(self.window, "_quit_requested", False) and getattr(
            self.window, "close_after_task", False
        ):
            self.window.close()
