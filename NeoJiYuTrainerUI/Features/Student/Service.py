# SPDX-License-Identifier: GPL-3.0-or-later
"""StudentService 的界面协调逻辑。"""

from pathlib import Path

import NeoJiYuTrainer.Features.Student.Service as student_service
from NeoJiYuTrainer.Features.Student.Data import (
    STUDENT_PORT,
    process_snapshot_signature,
)
from NeoJiYuTrainerUI.Gui.Workers.Tasks import (
    ProbeBridge,
    ProbeJob,
    ProbeRunner,
    TaskWorker,
)


class StudentService:
    """组织同一职责的界面操作，保留窗口作为 Qt 信号接收者。"""

    def __init__(self, window):
        self.window = window
        self._snapshot_signature = None
        self._exit_restart_path = ""
        # 学生端服务在窗口日志初始化之前构造，常驻查询线程等到首次查询再建。
        self._probe_runner = None
        self._probe_bridge = None

    def _ensure_probe_runner(self):
        """懒创建常驻查询线程，把结果经桥接对象切回界面线程。"""
        runner = self._probe_runner
        if runner is None:
            runner = ProbeRunner(logs=self.window.logs, category="课堂助手")
            bridge = ProbeBridge(
                self._student_probe_completed, self._student_probe_failed
            )
            runner.completed.connect(bridge.completed)
            runner.failed.connect(bridge.failed)
            self._probe_runner = runner
            self._probe_bridge = bridge
        return runner

    def refresh_student_processes(self, purpose="poll"):
        """刷新学生端状态。

        Args:
            purpose: 默认 ``poll`` 静默轮询；``toggle`` 表示启停前的状态确认；
                ``debug`` 由调试命令触发，强制刷新页面快照。页面不再提供
                手动刷新入口。
        """
        self.window._probe_student_processes(purpose)

    def _poll_student_processes(self):
        """页面可见时刷新学生端状态，让按钮始终表示当前能做的事。"""
        window = self.window
        if window.thread is not None:
            return
        window._probe_student_processes("poll")

    def _probe_student_processes(self, purpose):
        """在后台线程读取学生端状态，结束后按用途分发结果。

        Args:
            purpose: 见 :meth:`refresh_student_processes`。
        """
        window = self.window
        if window._quit_requested:
            return
        if window._student_probe_thread is not None:
            # 轮询和同目的请求可以丢弃（在途结果会做同样的事）；动作请求
            # 排队，但调试刷新不能覆盖尚未执行的动作。
            running = getattr(window._student_probe_thread, "purpose", None)
            if purpose == "poll" or purpose == running:
                return
            if purpose == "debug" and window._student_probe_queued in (
                "toggle",
                "stop",
                "start",
            ):
                return
            window._student_probe_queued = purpose
            return
        runner = self._ensure_probe_runner()
        job = ProbeJob(purpose, student_service.student_status)
        window._student_probe_thread = job
        if not runner.submit(job):
            window._student_probe_thread = None
            window._student_probe_queued = None
            details = "常驻查询线程未能启动"
            if purpose == "poll":
                window._poll_failed(
                    "student-poll", "课堂助手", "启动学生端查询线程失败", details
                )
            else:
                window.pages["studentproc"].set_busy(False)
                window.logs.error("课堂助手", "启动学生端查询线程失败", details)
                if not window._quit_requested:
                    window._notify("查询学生端状态失败", "后台线程创建失败", "错误")
            return

    def _student_probe_completed(self, job, result):
        """常驻查询线程返回结果：只在仍是当前查询时处理并释放句柄。"""
        window = self.window
        if job is not window._student_probe_thread:
            return
        window._student_processes_ready(job.purpose, result)
        self._student_probe_finished()

    def _student_probe_failed(self, job, message, details):
        """常驻查询线程返回异常：交给原失败处理并释放句柄。"""
        window = self.window
        if job is not window._student_probe_thread:
            return
        window._student_processes_failed(job.purpose, message, details)
        self._student_probe_finished()

    def shutdown(self):
        """停止常驻查询线程；窗口关闭前调用。"""
        runner = self._probe_runner
        if runner is None:
            return
        runner.stop()
        if runner.isRunning():
            runner.wait(5000)

    def _student_probe_finished(self):
        """查询结束后释放引用，并按排队情况继续下一次查询或任务。"""
        window = self.window
        window._student_probe_thread = None
        purpose, window._student_probe_queued = window._student_probe_queued, None
        if window._quit_requested:
            window._task_dispatch_timer.start(0)
        elif purpose is not None:
            window._probe_student_processes(purpose)

    @staticmethod
    def _signature(snapshot):
        """比较页面实际展示的进程字段与快照状态。"""
        return process_snapshot_signature(snapshot)

    def _student_processes_ready(self, purpose, snapshot):
        """拿到状态：轮询只在集合变化时重绘，动作前先核对再执行。"""
        window = self.window
        if window._quit_requested:
            return
        page = window.pages["studentproc"]
        snapshot = snapshot or {}
        processes = list(snapshot.get("processes") or [])
        signature = self._signature(snapshot)
        if purpose == "poll":
            window._poll_ok("student-poll", "课堂助手", "学生端状态查询已恢复")
            if page.loaded and signature == self._snapshot_signature:
                return
            page.set_snapshot(snapshot)
            self._snapshot_signature = signature
            window.logs.debug(
                "课堂助手",
                "学生端状态变化",
                "当前进程：%s"
                % ("、".join(str(item["pid"]) for item in processes) or "无"),
            )
            return
        page.set_snapshot(snapshot)
        self._snapshot_signature = signature
        if purpose == "toggle":
            if window.thread is not None:
                page.set_busy(False)
                window.logs.info(
                    "课堂助手",
                    "已有任务在运行，本次启停未执行",
                    "任务：%s" % (window.active_kind or "无"),
                )
                return
            if processes:
                self._stop(snapshot)
            else:
                self._start()
            return

    def _student_processes_failed(self, purpose, message, details):
        """查询失败：恢复按钮并记录堆栈，退出过程与轮询不弹提示。"""
        window = self.window
        if window._quit_requested:
            return
        if purpose == "poll":
            window._poll_failed(
                "student-poll",
                "课堂助手",
                "查询学生端状态失败",
                "%s\n%s" % (message, details or ""),
            )
            return
        page = window.pages["studentproc"]
        page.set_busy(False)
        window.logs.error("课堂助手", "查询学生端状态失败", details or message)
        window._notify("查询学生端状态失败", message, "错误")

    # ---- 动作 -------------------------------------------------------------

    def toggle_local_student(self):
        """单按钮入口：先确认最新状态，再决定启动还是结束。"""
        window = self.window
        if not window._claim_task("课堂助手", "启停学生端"):
            return
        window.pages["studentproc"].set_busy(True)
        window._probe_student_processes("toggle")

    def _start(self):
        """最终确认后启动本机学生端，必要时走 UAC 提权。"""
        window = self.window
        page = window.pages["studentproc"]
        if page.processes:
            window.logs.warning("课堂助手", "学生端已在运行，未启动", "先结束再启动")
            window._notify("学生端已在运行", "先结束再启动", "警告")
            page.set_busy(False)
            return
        # 程序位置由核心自动查找（优先用之前记住的路径）。
        shown = "自动查找安装位置"
        if not window._confirm(
            "启动学生端",
            "将按需以管理员权限启动本机极域学生端：\n%s\n\n"
            "启动后本机会重新受课堂管理，过程可能需要几秒。" % shown,
            "启动",
        ):
            window.logs.info("课堂助手", "用户取消了启动学生端", "程序：%s" % shown)
            page.set_busy(False)
            return
        window.logs.info("课堂助手", "开始启动学生端", "程序：%s" % shown)
        page.set_busy(True)
        window._begin_task(
            "studentproc",
            TaskWorker(student_service.start_student_process),
            window._start_student_finished,
            window._local_failed,
        )

    def _stop(self, snapshot):
        """最终确认后结束快照里的学生端进程；是否爆破注入端按上游确认。"""
        window = self.window
        page = window.pages["studentproc"]
        snapshot = snapshot or {}
        processes = list(snapshot.get("processes") or [])
        if not processes:
            window.logs.warning(
                "课堂助手", "没有可结束的学生端进程", "列表每 2 秒自动刷新"
            )
            page.set_busy(False)
            window._notify(
                "没有可结束的进程", "列表每 2 秒自动刷新，稍等一下再试", "警告"
            )
            return
        # 只处理真身或占用 4705 的进程，同名冒牌进程不在默认结束范围内。
        targets = [
            item
            for item in processes
            if item.get("genuine") or STUDENT_PORT in (item.get("ports") or [])
        ]
        if not targets:
            window.logs.warning(
                "课堂助手",
                "没有可结束的学生端真身进程",
                "候选进程：%s" % "、".join(str(item.get("pid")) for item in processes),
            )
            page.set_busy(False)
            window._notify(
                "没有可结束的真身进程",
                "列表中的进程都没有 LibTDMaster.dll，也没有占用 4705",
                "警告",
            )
            return
        processes = targets
        names = "、".join(
            "PID %d %s" % (item["pid"], item["name"]) for item in processes
        )
        port_note = ""
        if any(4705 in (item.get("ports") or []) for item in processes):
            port_note = "\n结束后本机将不再独占 4705 端口，可以正常模拟教师端。"
        if not window._confirm(
            "结束学生端",
            "结束本机学生端进程（%s）？%s\n"
            "普通权限下可能无法结束受保护的学生端；需要时请以管理员身份运行本程序。"
            % (names, port_note),
            "结束",
        ):
            window.logs.info("课堂助手", "用户取消了结束学生端", "目标：%s" % names)
            page.set_busy(False)
            return
        # 与上游一致：受注入端控制时先问是否爆破；用户拒绝就改走普通结束。
        allow_blast = True
        if window._classroom_service.guard_active:
            allow_blast = window._confirm(
                "结束学生端",
                "课堂防护已经接管学生端。\n"
                "是否使用注入端爆破方式结束？选择取消将直接强制结束进程。",
                "爆破结束",
            )
        window.logs.info(
            "课堂助手",
            "开始结束学生端进程",
            "目标：%s；爆破：%s" % (names, "允许" if allow_blast else "跳过"),
        )
        page.set_busy(True)
        window._begin_task(
            "studentproc",
            TaskWorker(
                student_service.stop_student_processes,
                [item["pid"] for item in processes],
                allow_blast=allow_blast,
            ),
            window._stop_student_finished,
            window._local_failed,
        )

    def choose_student_executable(self):
        """用文件对话框手动指定学生端主程序，保存后立即刷新状态。"""
        from PySide6.QtWidgets import QFileDialog

        window = self.window
        current = student_service._saved_executable() or ""
        path, _filter = QFileDialog.getOpenFileName(
            window,
            "选择极域主进程位置",
            current or "C:/",
            "极域学生端 (StudentMain.exe StudentMain64.exe Student.exe);;可执行文件 (*.exe)",
        )
        if not path:
            window.logs.info("课堂助手", "用户取消了选择学生端路径")
            return
        ok = student_service.save_executable(path)
        if not ok:
            window.logs.error("课堂助手", "保存学生端路径失败", "路径：%s" % path)
            window._notify("保存失败", "无法写入设置文件", "错误")
            return
        window.logs.info("课堂助手", "已手动指定学生端路径", "路径：%s" % path)
        window._notify("已保存学生端位置", path, "成功")
        window.refresh_student_processes("poll")

    def probe_student_ports(self):
        """只读查询：列出学生端在回环地址上监听的 TCP 端口。"""
        from NeoJiYuTrainer.System.Windows.Ports import loopback_listen_ports

        window = self.window
        page = window.pages["studentproc"]
        pids = {int(item["pid"]) for item in page.processes if item.get("pid")}
        try:
            ports = loopback_listen_ports(pids) if pids else {}
        except OSError as error:
            window.logs.error("课堂助手", "读取回环监听端口失败", str(error))
            window._notify("读取端口失败", str(error), "错误")
            page.set_port_probe({}, checked=False)
            return
        page.set_port_probe(ports, checked=True)
        hit = [pid for pid, values in ports.items() if values]
        summary = "、".join("PID %d" % pid for pid in hit)
        if summary:
            window.logs.info("课堂助手", "学生端回环监听端口", summary)
            window._notify("检测完成", "查到 %d 个进程的监听端口" % len(hit), "成功")
        else:
            window.logs.info("课堂助手", "学生端没有回环监听端口")
            window._notify(
                "检测完成",
                "没有查到学生端在 127.0.0.1 上的监听端口",
                "警告",
            )

    def kill_before_exit(self):
        """退出前先结束本机学生端，供“重启极域退出”流程使用，只写日志。

        结束后课堂宿主会继续存在一小段时间，因此这里先记住原学生端路径，
        待课堂宿主停止后再由 :meth:`start_before_exit` 启动新进程；连提权
        都失败时也不阻塞退出。

        Returns:
            bool: 所有发现的进程都已结束时为 True。
        """
        self._exit_restart_path = ""
        try:
            for item in student_service.operable_student_processes():
                path = str(item.get("path") or "")
                if path and Path(path).is_file():
                    self._exit_restart_path = path
                    break
        except (OSError, RuntimeError, ValueError) as error:
            self.window.logs.debug("课堂助手", "读取待重启学生端路径失败", str(error))
        try:
            success = bool(student_service.kill_before_exit())
        except Exception as error:
            import traceback

            self.window.logs.error(
                "课堂助手",
                "退出前结束学生端失败",
                "%s\n%s" % (error, traceback.format_exc().rstrip()),
            )
            return False
        if not success:
            self.window.logs.warning(
                "课堂助手",
                "退出前结束学生端失败",
                "学生端可能仍在运行，需要管理员权限",
            )
        return success

    def start_before_exit(self):
        """退出前重新启动学生端，供“重启极域退出”流程使用，只写日志。

        Returns:
            bool: 启动成功且检测到学生端进程时为 True。
        """
        path = self._exit_restart_path or None
        self._exit_restart_path = ""
        try:
            results = student_service.start_student_process(path)
        except Exception as error:
            import traceback

            self.window.logs.error(
                "课堂助手",
                "退出前重启学生端失败",
                "%s\n%s" % (error, traceback.format_exc().rstrip()),
            )
            return False
        results = results or []
        failed = [item for item in results if not item.get("success")]
        if failed:
            self.window.logs.warning(
                "课堂助手",
                "退出前重启学生端失败",
                "；".join(str(item.get("output") or "启动失败") for item in failed),
            )
            return False
        path = results[0].get("path", "") if results else ""
        if not all(item.get("confirmed", True) for item in results):
            self.window.logs.warning(
                "课堂助手",
                "退出前已请求重启学生端但未检测到进程",
                "程序：%s" % path,
            )
            return False
        pid = results[0].get("pid", 0) if results else 0
        self.window.logs.info(
            "课堂助手",
            "退出前已重启学生端",
            "程序：%s；PID：%s" % (path, pid),
        )
        return True

    def copy_student_port(self):
        """把学生端固定的 UDP 端口复制到剪贴板。"""
        window = self.window
        port = str(STUDENT_PORT)
        page = window.pages["studentproc"]
        if page.copy_text(port):
            window.logs.info("课堂助手", "已复制学生端端口", port)
            window._notify("已复制端口", "UDP %s" % port, "成功")
        else:
            window.logs.warning("课堂助手", "复制学生端端口失败", port)

    def copy_row_path(self, path):
        """把进程表格里的完整路径复制到剪贴板。"""
        window = self.window
        text = str(path or "").strip()
        if not text or text == "不可读（需要管理员权限）":
            window.logs.warning("课堂助手", "复制学生端路径失败", "路径不可读或为空")
            window._notify("无法复制路径", "该进程路径不可读，需要管理员权限", "警告")
            return
        page = window.pages["studentproc"]
        if page.copy_text(text):
            window.logs.info("课堂助手", "已复制学生端路径", text)
            window._notify("已复制路径", text, "成功")

    def _start_student_finished(self, results):
        """启动结束后提示结果并刷新状态。"""
        window = self.window
        results = results or []
        failed = [item for item in results if not item.get("success")]
        for item in failed:
            window.logs.error(
                "课堂助手",
                "启动学生端失败",
                "程序：%s；%s" % (item.get("path", ""), item.get("output", "")),
            )
        if failed:
            window._notify(
                "启动学生端失败", failed[0].get("output") or "见运行日志", "错误"
            )
            window.refresh_student_processes("poll")
            return
        path = results[0].get("path", "") if results else ""
        confirmed = all(item.get("confirmed", True) for item in results)
        if confirmed:
            window.logs.info("课堂助手", "已启动学生端", "程序：%s" % path)
            window._notify("已启动学生端", path, "成功")
        else:
            window.logs.warning(
                "课堂助手",
                "已请求启动学生端但没有检测到进程",
                "程序：%s；可能被安全软件拦下" % path,
            )
            window._notify(
                "已请求启动学生端", "没有检测到进程，可能被安全软件拦下", "警告"
            )
        window.refresh_student_processes("poll")

    def _stop_student_finished(self, results):
        """处理结束学生端的结果，并刷新状态。"""
        window = self.window
        results = results or []
        window.pages["studentproc"].set_busy(False)
        respawned = [item for item in results if item.get("respawned")]
        failed = [
            item
            for item in results
            if not item.get("success") and not item.get("respawned")
        ]
        stopped = [item for item in results if item.get("success")]
        if respawned:
            detail = respawned[0].get("output", "学生端被守护服务重新拉起")
            window.logs.warning(
                "课堂助手",
                "学生端被守护服务重新拉起",
                "新进程：%s" % ", ".join(str(item["pid"]) for item in respawned),
            )
            window._notify("学生端又被拉起来了", detail, "警告")
        if failed:
            detail = "；".join(
                "PID %s %s" % (item["pid"], item.get("output", "")) for item in failed
            )
            window.logs.error("课堂助手", "部分学生端进程未能结束", "失败：%s" % detail)
            window._notify("部分进程未能结束", detail, "错误")
        elif stopped and not respawned:
            window.logs.info("课堂助手", "已结束学生端进程", "共 %d 个" % len(stopped))
            window._notify(
                "已结束学生端",
                "共结束 %d 个进程，4705 端口已腾出" % len(stopped),
                "成功",
            )
        window.refresh_student_processes("poll")
