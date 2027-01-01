# SPDX-License-Identifier: GPL-3.0-or-later
"""局域网扫描页的服务：跑后台扫描、填表、把结果设为当前目标。"""

import threading

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot

import NeoJiYuTrainer.System.Net.Scanner as net_scanner
from NeoJiYuTrainer.Features.Scan import Service as scan_service
from NeoJiYuTrainerUI.Gui.Workers.Tasks import TaskWorker, start_worker

CATEGORY = "局域网扫描"
# 一个 /24 有 254 个地址，每扫描 8 个地址报一次进度，界面上看到的是连续走动而不是刷屏。
PROGRESS_STEP = 8


def _scan_task(start, end, report, cancel=None, on_host=None):
    """后台执行的扫描任务；把 ``(已完成, 总数)`` 换算成进度文字。

    原生库可能并发回调进度，这里用锁把「判断是否够一格」与 ``report``
    串行化，避免多个线程同时改 ``last`` 或并发 emit。发现一台主机就通过
    ``on_host`` 立即上报一次，不等待整段扫描结束。
    """
    last = {"done": 0}
    lock = threading.Lock()

    def progress(done, total):
        with lock:
            if done == total or done - last["done"] >= PROGRESS_STEP:
                last["done"] = done
                report("已扫描 %d/%d" % (done, total))

    return scan_service.scan(
        start, end, progress=progress, cancel=cancel, on_host=on_host
    )


class ScanService(QObject):
    """把扫描页的请求接到后台线程，结果直接回填到页面。

    Attributes:
        window: 主窗口，用来写日志、弹提示与读写共享的目标地址。
        page: 扫描页；``attach`` 之后才有值。
    """

    hostFound = Signal(object)

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.page = None
        self._worker = None
        self._cancel = None

    def attach(self, page):
        """连接页面信号，并先把本机网段填进输入框。"""
        self.page = page
        page.scanRequested.connect(self.start_scan)
        page.cancelRequested.connect(self.cancel_scan)
        page.targetRequested.connect(self.use_as_target)
        page.localRangeRequested.connect(self.fill_local_range)
        page.footer.viewLogs.connect(lambda: self.window.show_page("logs"))
        self.hostFound.connect(page.add_host, Qt.QueuedConnection)
        self.fill_local_range()

    @Slot()
    def fill_local_range(self):
        """按当前目标所在网卡填出扫描范围，多网卡机器不用手输。"""
        page = self.page
        if page is None:
            return
        target = self.window.connection_state.resolve_target()
        try:
            start, end = scan_service.default_range(target or None)
        except Exception as error:
            self.window.logs.warning(CATEGORY, "推算本机网段失败", str(error))
            return
        page.set_range(start, end)

    @Slot(str, str)
    def start_scan(self, start, end):
        """校验范围后启动后台扫描；已有扫描在跑时提示等待。"""
        page = self.page
        window = self.window
        if self._worker is not None:
            window.logs.warning(CATEGORY, "扫描请求被忽略", "上一轮扫描仍在进行")
            window._notify("扫描正在进行", "等这一轮结束，或先点取消", "警告")
            return
        if not start or not end:
            try:
                target = window.connection_state.resolve_target()
                start, end = scan_service.complete_range(start, end, target or None)
            except Exception as error:
                window.logs.error(CATEGORY, "推算本机网段失败", str(error))
                window._notify("无法确定扫描范围", str(error), "错误")
                return
            page.set_range(start, end)
        try:
            hosts = net_scanner.expand_range(start, end)
        except (OSError, ValueError) as error:
            window.logs.warning(
                CATEGORY, "扫描范围无效", "范围：%s-%s；%s" % (start, end, error)
            )
            window._notify("扫描范围无效", str(error), "警告")
            return
        page.set_range(start, end)
        page.reset_progress()
        page.set_busy(True, cancellable=True)
        window.logs.info(
            CATEGORY,
            "开始扫描局域网",
            "范围：%s-%s；地址数：%d" % (start, end, len(hosts)),
        )
        self._cancel = scan_service.cancel_event()
        worker = TaskWorker(
            _scan_task,
            start,
            end,
            cancel=self._cancel,
            on_host=self.hostFound.emit,
            logs=window.logs,
            category=CATEGORY,
        )
        worker.setObjectName("scan-worker")
        worker.progress.connect(page.set_status)
        worker.completed.connect(self._scan_done)
        worker.failed.connect(self._scan_failed)
        worker.finished.connect(lambda w=worker: self._worker_finished(w))
        worker.finished.connect(worker.deleteLater)
        self._worker = worker
        if not start_worker(worker):
            self._worker = None
            self._cancel = None
            worker.deleteLater()
            self._scan_failed("后台线程未能创建", "QThread::start 未能创建线程")

    @Slot()
    def cancel_scan(self):
        """置位取消标志：已经发出去的请求跑完就停，不再继续下一批。"""
        if self._cancel is None:
            self.window.logs.debug(CATEGORY, "取消扫描被忽略", "当前没有取消事件")
            return
        self._cancel.set()
        self.window.logs.info(CATEGORY, "已请求停止扫描", "")
        if self.page is not None:
            self.page.set_status("正在停止…")
            self.page.footer.cancel_button.setEnabled(False)

    @Slot(str)
    def use_as_target(self, host):
        """把选中的地址写进“目标地址”，后续页面直接用。"""
        if not host:
            return
        self.window.connection_state.set_value("target", host)
        self.window.logs.info(CATEGORY, "已将扫描结果设为当前目标", "地址：%s" % host)
        if self.page is not None:
            self.page.set_status("已将 %s 设为当前目标" % host)

    @Slot(object)
    def shutdown(self):
        """取消并等待扫描线程结束；返回是否已经安全退出。

        线程刚返回时 finished 槽可能仍在队列里，必须由它清掉引用并重新
        触发关闭，因此只要 ``_worker`` 仍非空就返回 False。
        """
        if self._cancel is not None:
            self._cancel.set()
        worker = self._worker
        if worker is None:
            return True
        if worker.isRunning():
            worker.wait(5000)
        return False

    def _scan_done(self, result):
        """扫描结束：回填列表，并在日志里记下范围与在线数。"""
        page = self.page
        if page is None or getattr(self.window, "_quit_requested", False):
            return
        hosts = result.get("hosts") or []
        total = int(result.get("total") or 0)
        completed = int(result.get("completed", total))
        cancelled = self._cancel is not None and self._cancel.is_set()
        page.set_hosts(hosts, total, completed)
        if cancelled:
            page.footer.set_result(
                "已取消：已扫描 %d/%d 个地址，发现 %d 台在线"
                % (completed, total, len(hosts))
            )
        else:
            page.footer.set_result(
                "扫描完成：已扫描 %d 个地址，发现 %d 台在线" % (completed, len(hosts)),
                "ok" if hosts else "neutral",
            )
        self.window.logs.info(
            CATEGORY,
            "已取消局域网扫描" if cancelled else "局域网扫描完成",
            "完成：%d/%d；在线：%d" % (completed, total, len(hosts)),
        )
        if not hosts:
            self.window.logs.warning(
                CATEGORY, "扫描范围内没有主机响应", "地址数：%d" % total
            )

    @Slot(str, str)
    def _scan_failed(self, message, details=""):
        """扫描失败：写日志并弹一次错误提示。"""
        page = self.page
        if getattr(self.window, "_quit_requested", False):
            return
        if page is not None:
            page.set_busy(False)
            page.set_scan_failed()
            page.footer.set_result("扫描失败：%s" % message, "error")
        self.window.logs.error(CATEGORY, "局域网扫描失败", details or message)
        self.window._notify("局域网扫描失败", message, "错误")

    def _worker_finished(self, worker):
        """线程收尾：清掉引用并解除页面忙碌状态。"""
        if worker is self._worker:
            self._worker = None
            self._cancel = None
        page = self.page
        if page is not None:
            page.set_busy(False)
        # 关闭流程曾因扫描未结束被推迟，线程真正停止后重新触发关闭。
        if getattr(self.window, "_quit_requested", False):
            QTimer.singleShot(0, self.window.close)
