"""课堂助手界面服务：轮询、后台任务、设置保存与剪贴板。

页面只负责显示与发信号，所有可能拖慢界面的工作都走仓库现有的 QThread
工作类；自动看护即使页面隐藏也按设置继续运行。
"""

import contextlib
import ctypes
import threading
import time
from functools import partial

from PySide6.QtCore import QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QCheckBox

import NeoJiYuTrainer.Features.Classroom.Service as classroom
import NeoJiYuTrainer.System.Windows.Guard as guard
from NeoJiYuTrainer.Features.Classroom.Data import (
    OPTION_NAMES,
    SETTINGS_ALLOW_RUN,
    SETTINGS_AUTO_REPAIR,
    SETTINGS_BAND_ALL_RUN,
    SETTINGS_GUARD_FLAGS,
    SETTINGS_HIDE_CONTROL_WINDOW,
    SETTINGS_INTERVAL,
)
from NeoJiYuTrainer.Shared.Resources import resource_path
from NeoJiYuTrainerUI.Gui.Workers.Tasks import ProbeWorker, TaskWorker

CATEGORY = "课堂助手"
# 页面可见时每 2 秒刷新一次窗口列表，与启停学生端页的节奏一致。
POLL_INTERVAL = 2000
# 心跳检查节奏与判定阈值：DLL 每 6666 毫秒加一，连续三个周期没有变化即失联。
HEARTBEAT_CHECK_MS = 3000
HEARTBEAT_STALE_SECONDS = guard.HEARTBEAT_INTERVAL_MS * 3 // 1000


def _repair_task(data_dir, report=None):
    """后台任务包装：立即修复。``report`` 由 TaskWorker 注入。"""
    return classroom.repair(data_dir)


def _auto_tick_task(data_dir, report=None):
    """后台任务包装：自动看护的一次轮询。"""
    return classroom.auto_tick(data_dir)


def _fake_full_task(enabled, data_dir, report=None):
    """后台任务包装：开关假全屏。"""
    return classroom.toggle_fake_full(enabled, data_dir)


def _topmost_task(enabled, data_dir, report=None):
    """后台任务包装：开关窗口置顶。"""
    return classroom.set_topmost(enabled, data_dir)


def _guard_start_task(flags, data_dir, report=None):
    """后台任务包装：给学生端加载课堂防护。"""
    return classroom.start_guard(flags, data_dir)


def _guard_update_task(sessions, flags, data_dir, report=None):
    """后台任务包装：把策略位下发给所有已注入的 DLL。

    远程导出调用最长等待 15 秒，不能放在界面线程里执行；学生端与助手
    进程各自一条会话，策略必须一起下发。
    """
    items = list(sessions) if isinstance(sessions, (list, tuple)) else [sessions]
    for session in items:
        session.update(flags, classroom.guard_extend(data_dir))
    return {"guard_updated": True, "flags": flags}


def _guard_progress(action, index, total, started):
    """生成“第 X/Y 条 + 百分比 + 预计剩余”的进度文本。"""
    completed = max(0, index - 1)
    percent = 0 if total <= 0 else completed * 100 // total
    elapsed = time.monotonic() - started
    text = "%s %d/%d（%d%%" % (action, index, total, percent)
    if completed > 0 and total > completed:
        eta = elapsed / completed * (total - completed)
        text += "，预计剩余 %.1f 秒" % eta
    return text + "）…"


def _guard_stop_task(sessions, report=None, cancel_event=None):
    """后台任务包装：逐条停止并卸载课堂防护。"""
    total = len(sessions)
    started = time.monotonic()
    for index, item in enumerate(sessions, 1):
        if cancel_event is not None and cancel_event.is_set():
            return {"guard_stopped": True, "cancelled": True, "done": index - 1}
        if report:
            report(_guard_progress("正在停止防护会话", index, total, started))
        item.deny_remote_all()
        item.stop(cancel_event)
    return {"guard_stopped": True, "cancelled": False, "done": total}


class ClassroomService:
    """组织课堂助手页的轮询、动作与设置持久化。"""

    @property
    def guard_active(self):
        """当前是否已经加载了防护会话；自动接管靠它判断要不要继续等。"""
        return self._guard is not None

    def __init__(self, window):
        self.window = window
        self.page = None
        self.options = classroom.load_options(window.data_dir)
        self._probe = None
        self._action = None
        self._guard_cancel = None
        self._pending_policy = False
        self._quit = False
        self._fake_full = False
        self._topmost = False
        self._guard = None
        self._guard_sessions = []
        self._remote_timer = QTimer(window)
        self._remote_timer.setInterval(250)
        self._remote_timer.timeout.connect(self._poll_remote)
        self._remote_dialog_open = False
        self._remote_allow_all = False
        self._poll_timer = QTimer(window)
        self._poll_timer.setInterval(POLL_INTERVAL)
        self._poll_timer.timeout.connect(self._poll)
        self._care_timer = QTimer(window)
        self._care_timer.timeout.connect(self._auto_tick)
        self._apply_care_timer()
        # 心跳看护：DLL 每 6666 毫秒把计数加一；连续几个周期不动就按失联处理，
        # 对应上游“与病毒失去联系”的那条路径。
        self._heartbeat_last = None
        self._heartbeat_seen = time.monotonic()
        self._heartbeat_timer = QTimer(window)
        self._heartbeat_timer.setInterval(HEARTBEAT_CHECK_MS)
        self._heartbeat_timer.timeout.connect(self._check_heartbeat)

    # ---- 装配 -------------------------------------------------------------

    def attach(self, views):
        """接上三个标签页的信号并填入已保存的设置。

        Args:
            views: ``Page`` 模块的 ``ClassroomViews``，把课堂窗口、课堂防护与
                解锁密码三个页面合成一个对象；服务按用途调用它，不用关心
                当前显示的是哪个标签页。
        """
        self.page = views
        views.set_options(self.options)
        views.set_fake_full(False)
        views.set_topmost(False)
        views.set_guard_state(False)
        for page in views.pages:
            page.refreshRequested.connect(self.refresh)
            page.repairRequested.connect(self.repair)
            page.fakeFullRequested.connect(self.set_fake_full)
            page.topmostRequested.connect(self.set_topmost)
            page.passwordRequested.connect(self.read_password)
            page.copyPasswordRequested.connect(self.copy_password)
            page.optionChanged.connect(self.set_option)
            page.guardRequested.connect(self.apply_guard)
            page.guardStopRequested.connect(self.stop_guard)
            page.guardCancelRequested.connect(self.cancel_guard_action)
        # 只有课堂窗口页负责轮询：它一显示就开始扫描，切走就停。
        views.window.activated.connect(self._start_polling)
        views.window.deactivated.connect(self._stop_polling)

    def stop(self):
        """窗口关闭前停掉定时器，避免回调打到已销毁的页面。

        Returns:
            bool: 查询/动作线程是否都已结束；仍有一个在跑时返回 False，
            调用方应推迟关闭窗口，等 finished 信号再次触发。
        """
        self._quit = True
        self._poll_timer.stop()
        self._care_timer.stop()
        self._remote_timer.stop()
        self._heartbeat_timer.stop()
        if self._guard_sessions or self._guard is not None:
            sessions = self._guard_sessions or [self._guard]
            try:
                for item in sessions:
                    if item is not None:
                        item.deny_remote_all()
                classroom.stop_guard(sessions)
            except Exception as error:
                self.window.logs.warning(CATEGORY, "停止课堂防护失败", str(error))
            self._guard = None
            self._guard_sessions = []
            classroom.set_window_session(None)
            self._stop_classroom_host()
        # 关闭时等待查询/动作线程结束，避免 QThread 在运行中被析构导致进程退出。
        safe = True
        for name in ("_probe", "_action"):
            worker = getattr(self, name)
            if worker is not None:
                if worker.isRunning() and not worker.wait(10000):
                    # 不能丢掉仍在运行的线程引用：finished 处理里还会用到，
                    # 窗口关闭也由它结束后再次触发。
                    safe = False
                    continue
                setattr(self, name, None)
        return safe

    # ---- 轮询 -------------------------------------------------------------

    def _start_polling(self):
        """页面可见：立刻刷新一次，并按固定节奏继续。"""
        if self._quit:
            return
        self._poll_timer.start()
        self.refresh()

    def _stop_polling(self):
        """页面隐藏：停掉列表轮询，自动看护不受影响。"""
        self._poll_timer.stop()

    def _poll(self):
        """定时刷新窗口列表。"""
        self.refresh()

    def refresh(self):
        """后台读取学生端与课堂窗口状态。"""
        if self._quit or self._probe is not None:
            return
        worker = ProbeWorker(
            partial(classroom.snapshot, self.window.data_dir),
            logs=self.window.logs,
            category=CATEGORY,
        )
        worker.setObjectName("classroom-probe")
        worker.completed.connect(self._probe_done)
        worker.failed.connect(self._probe_failed)
        worker.finished.connect(lambda w=worker: self._probe_finished(w))
        worker.finished.connect(worker.deleteLater)
        self._probe = worker
        worker.start()

    def _probe_done(self, snapshot):
        """把快照写进页面；设置以磁盘上的值为准。"""
        if self._quit or self.page is None:
            return
        self.options = snapshot.get("options") or self.options
        self.page.set_snapshot(snapshot)
        self._release_stale_guard(snapshot)

    def _release_stale_guard(self, snapshot):
        """学生端退出/重启后释放旧会话，否则自动看护会一直以为已启用。"""
        if self._guard is None:
            return
        pid = int(snapshot.get("student_pid") or 0)
        if snapshot.get("student_running") and pid == int(self._guard.pid):
            return
        self.window.logs.warning(
            CATEGORY,
            "课堂防护会话已失效",
            "旧学生端 PID：%s；当前 PID：%s"
            % (getattr(self._guard, "pid", "-"), pid or "-"),
        )
        with contextlib.suppress(Exception):
            # 学生端退出后助手会话也可能仍在；一起停止，避免留下守卫 DLL。
            classroom.stop_guard(self._guard_sessions or [self._guard])
        self._guard = None
        self._guard_sessions = []
        classroom.set_window_session(None)
        self._remote_timer.stop()
        self._heartbeat_timer.stop()
        if self.page is not None:
            self.page.set_guard_state(False)
        if self.window.advanced.get("auto_guard"):
            self.window._start_auto_guard()

    def _probe_failed(self, message, details):
        """轮询失败只写日志，避免每 2 秒弹一次提示。"""
        if self._quit:
            return
        self.window.logs.warning(
            CATEGORY, "读取课堂窗口失败", "%s\n%s" % (message, details)
        )

    def _probe_finished(self, worker):
        """查询线程结束后释放引用；finished 已表示线程真正停止。"""
        if self._probe is worker:
            self._probe = None
        if getattr(self.window, "_quit_requested", False):
            QTimer.singleShot(0, self.window.close)

    # ---- 动作 -------------------------------------------------------------

    def _run_action(self, worker):
        """启动一个动作线程；同一时刻只跑一个，避免窗口状态互相覆盖。"""
        if self._quit or self._action is not None or self.page is None:
            return
        self.page.set_busy(True)
        worker.setObjectName("classroom-action")
        worker.progress.connect(self._action_progress)
        worker.completed.connect(self._action_done)
        worker.failed.connect(self._action_failed)
        worker.finished.connect(lambda w=worker: self._action_finished(w))
        worker.finished.connect(worker.deleteLater)
        self._action = worker
        worker.start()

    def repair(self):
        """立即修复所有课堂窗口。"""
        self._run_action(
            TaskWorker(
                _repair_task,
                self.window.data_dir,
                logs=self.window.logs,
                category=CATEGORY,
            )
        )

    def set_fake_full(self, enabled):
        """开启或还原假全屏。"""
        self._run_action(
            TaskWorker(
                _fake_full_task,
                bool(enabled),
                self.window.data_dir,
                logs=self.window.logs,
                category=CATEGORY,
            )
        )

    def set_topmost(self, enabled):
        """设置广播窗口置顶。"""
        self._run_action(
            TaskWorker(
                _topmost_task,
                bool(enabled),
                self.window.data_dir,
                logs=self.window.logs,
                category=CATEGORY,
            )
        )

    def _clear_guard_runtime(self):
        """动作线程完成后清理本进程持有的防护会话与定时器。"""
        self._guard = None
        self._guard_sessions = []
        classroom.set_window_session(None)
        self._remote_timer.stop()
        self._heartbeat_timer.stop()
        self._remote_allow_all = False
        classroom.Native.detach()
        self._stop_classroom_host()
        if self.page is not None:
            self.page.set_guard_state(False)

    def _action_done(self, result):
        """动作完成：更新按钮状态、写日志并刷新列表。"""
        if self._quit or self.page is None:
            return
        if result.get("guard_updated"):
            flags = int(result.get("flags") or 0)
            self.page.set_busy(False)
            self.page.set_guard_state(True, flags)
            self._sync_remote_timer(flags)
            self.window.logs.debug(CATEGORY, "课堂防护策略已更新", "策略位：%d" % flags)
            return
        if result.get("guard_forced") or result.get("guard_stopped"):
            self._clear_guard_runtime()
            if result.get("guard_forced"):
                message = "注入端已强制卸载（爆破 %d 条，处理 %d 条）" % (
                    result.get("boomed", 0),
                    result.get("stopped", 0),
                )
            else:
                message = "课堂防护已停止"
            if result.get("cancelled"):
                message += "（已取消剩余会话）"
            self.page.set_busy(False)
            self.window.logs.info(CATEGORY, message)
            self.window._notify("课堂助手", message, "成功")
            self.refresh()
            return
        if "boomed" in result:
            message = "已通知注入端退出（%d 条会话）" % result.get("boomed", 0)
            if result.get("cancelled"):
                message += "，已取消剩余会话"
            self.page.set_busy(False)
            self.window.logs.info(CATEGORY, message)
            self.window._notify("课堂助手", message, "成功")
            return
        if "netfilter" in result:
            payload = result.get("netfilter") or {}
            self.page.set_busy(False)
            message = payload.get("message") or "操作完成"
            if payload.get("ok"):
                self.window.logs.info(CATEGORY, "卸载网络过滤驱动", message)
                self.window._notify("课堂助手", message, "成功")
            else:
                self.window.logs.warning(CATEGORY, "卸载网络过滤驱动失败", message)
                self.window._notify("课堂助手", message, "警告")
            return
        if "repaired" in result:
            if result["repaired"]:
                message = "已修复 %d 个课堂窗口" % result["repaired"]
                level = "成功"
            else:
                message = "没有需要修复的课堂窗口"
                level = "信息"
            self.window.logs.info(CATEGORY, "修复课堂窗口", message)
        elif "enabled" in result:
            self._fake_full = bool(result["enabled"])
            self.page.set_fake_full(self._fake_full)
            message = "已开启假全屏" if self._fake_full else "已还原广播窗口"
            level = "成功"
            self.window.logs.info(CATEGORY, message)
        elif "topmost" in result:
            self._topmost = bool(result["topmost"])
            self.page.set_topmost(self._topmost)
            message = "广播窗口已置顶" if self._topmost else "已取消广播窗口置顶"
            level = "成功"
            self.window.logs.info(CATEGORY, message)
        else:
            message = "课堂助手操作完成"
            level = "信息"
        self.page.set_busy(False)
        self.window._notify("课堂助手", message, level)
        self.refresh()

    def _action_failed(self, message, details):
        """动作失败：恢复按钮并提示原因。"""
        if self._quit or self.page is None:
            return
        self.page.set_busy(False)
        self.window.logs.error(
            CATEGORY, "课堂助手操作失败", "%s\n%s" % (message, details)
        )
        self.window._notify("课堂助手", message, "错误")

    def _action_finished(self, worker):
        """动作线程结束后释放引用；finished 已表示线程真正停止。"""
        if self._action is worker:
            self._action = None
            self._guard_cancel = None
            if self._pending_policy:
                self._pending_policy = False
                self._push_guard_policy()
            if getattr(self.window, "_quit_requested", False):
                QTimer.singleShot(0, self.window.close)

    def _action_progress(self, message):
        """把后台动作的阶段写到课堂防护页。"""
        if self._quit or self.page is None:
            return
        self.page.set_action_status(message)
        self.window.logs.debug(CATEGORY, message)

    def cancel_guard_action(self):
        """请求停止处理剩余防护会话；正在等待的远程调用会被立即中断。"""
        event = self._guard_cancel
        if event is None or event.is_set():
            return
        event.set()
        if self.page is not None:
            self.page.set_action_status("正在取消，等待当前会话返回…")
        self.window.logs.info(CATEGORY, "已请求取消课堂防护操作")

    def apply_guard(self, flags):
        """启用课堂防护；已启用时只更新策略位。"""
        if self.page is None or self._quit:
            return
        if self._guard is not None:
            flags = int(flags)
            self.options["guard_flags"] = flags
            self.page.set_guard_state(True, flags)
            self._sync_remote_timer(flags)
            self._push_guard_policy()
            self.window._notify("课堂助手", "课堂防护策略已更新", "成功")
            return
        if self._action is not None:
            return
        # 上游主窗口在启动时就 Init 了 TrainerWorker；这里在注入前先把宿主
        # 建起来，让 DLL 安装后能通过 hkb:succ 找到宿主。两秒探测等注入成功
        # 并 Attach 之后再开，避免宿主抢先注入。
        self._start_classroom_host(init_only=True)
        self.page.set_busy(True)
        worker = TaskWorker(
            _guard_start_task,
            int(flags),
            self.window.data_dir,
            logs=self.window.logs,
            category=CATEGORY,
        )
        worker.setObjectName("classroom-guard")
        worker.completed.connect(self._guard_started)
        worker.failed.connect(self._guard_failed)
        worker.finished.connect(lambda w=worker: self._action_finished(w))
        worker.finished.connect(worker.deleteLater)
        self._action = worker
        worker.start()

    def _start_classroom_host(self, init_only=False):
        """启动原生主程序宿主并把 CKInterval 下推过去。

        上游主窗口在启动时就 ``Init/Start`` 了 ``TrainerWorker``；这里改成
        跟随「启用防护」启动。``init_only`` 只建宿主，不开始两秒探测。
        """
        if not classroom.Native.available():
            return False
        classroom.write_host_ini(self.window.data_dir)
        name = "GuardX86.dll" if ctypes.sizeof(ctypes.c_void_p) == 4 else "GuardX64.dll"
        hooker = resource_path("Native", name)
        if init_only:
            return classroom.Native.host_init(self.window.data_dir, hooker=hooker)
        classroom.Native.start(self.window.data_dir, hooker=hooker)
        classroom.sync_repair_interval(self.window.data_dir)
        return True

    def _stop_classroom_host(self):
        """停掉原生宿主；它只负责上游那套窗口重扫与解锁密码。"""
        if not classroom.Native.available():
            return
        classroom.Native.stop()
        classroom.Native.close()

    def _guard_started(self, result):
        """防护加载成功：保存会话并更新状态。"""
        if self._quit or self.page is None:
            # 窗口在注入期间关闭时信号仍会到达，必须在这里卸掉已注入的 DLL。
            try:
                classroom.stop_guard(result.get("sessions") or result.get("session"))
            except Exception as error:
                self.window.logs.warning(CATEGORY, "停止课堂防护失败", str(error))
            return
        self._guard = result.get("session")
        self._guard_sessions = list(result.get("sessions") or [self._guard])
        classroom.set_window_session(self._guard)
        # 把 Python 已注入的 PID 登记给宿主，再开启两秒探测；否则宿主会在
        # 下一个探测周期用 LoadLibrary 再注入一次。announce 对应上游
        # hk:path / hk:inipath，让 DLL 拿到主程序路径与 INI。
        pid = int(result.get("pid") or 0)
        if pid:
            classroom.Native.attach(pid)
        classroom.Native.announce()
        self.page.set_busy(False)
        self.page.set_guard_state(True, result.get("flags", 0), result.get("pid", 0))
        skipped = result.get("skipped") or []
        if skipped:
            self.window.logs.warning(
                CATEGORY, "助手进程注入失败，已跳过", "；".join(skipped)
            )
        self._start_classroom_host()
        self._sync_remote_timer(int(result.get("flags", 0)))
        self._auto_guard_failures = 0
        self.window.logs.info(
            CATEGORY,
            "已启用课堂防护",
            "学生端进程 %s，策略位 %s" % (result.get("pid"), result.get("flags")),
        )
        self.window._notify("课堂助手", "课堂防护已启用", "成功")

    def _guard_failed(self, message, details):
        """防护加载失败：恢复按钮并提示。"""
        if self._quit or self.page is None:
            return
        self.page.set_busy(False)
        self._stop_classroom_host()
        friendly = message
        if "WinError 5" in message or "拒绝访问" in message:
            friendly = (
                "需要管理员权限才能向受保护的学生端注入防护；"
                "请以管理员身份运行本程序，或先结束学生端再重试。"
            )
        self.window.logs.error(
            CATEGORY, "启用课堂防护失败", "%s\n%s" % (message, details)
        )
        self.window._notify("课堂助手", friendly, "错误")
        # 自动看护在启动时只尝试一次；权限/占用导致的失败留两次退避重试，
        # 避免用户以为 auto_guard 永远不工作。
        if self.window.advanced.get("auto_guard") and not self._guard:
            attempts = getattr(self, "_auto_guard_failures", 0) + 1
            self._auto_guard_failures = attempts
            if attempts <= 2:
                QTimer.singleShot(5000, self.window._auto_guard_tick)

    def refresh_guard_policy(self):
        """高级配置变化后把扩展位重新下发给已注入的 DLL。"""
        if self._guard is None:
            return
        self._push_guard_policy()

    def _push_guard_policy(self):
        """把当前策略位交给后台线程下发，避免远程调用冻结界面。

        同一时刻只允许一个动作线程；正在停止/爆破时记下待办，等它结束后
        再补发一次，用户连续切换开关不会被吞掉。
        """
        if self._quit or self.page is None or self._guard is None:
            return
        if self._action is not None:
            self._pending_policy = True
            return
        self._pending_policy = False
        flags_now = int(self.options.get("guard_flags") or 0)
        sessions = list(self._guard_sessions) or [self._guard]
        self._run_action(
            TaskWorker(
                _guard_update_task,
                sessions,
                flags_now,
                self.window.data_dir,
                logs=self.window.logs,
                category=CATEGORY,
            )
        )

    def _sync_remote_timer(self, flags=0):
        """按当前策略启停远程命令轮询，同时决定心跳看护是否开启。

        上游没有独立“监控”位：只要 AllowAllRunOp 没开，CreateProcess 钩子
        就会评估 BandAllRunOp 或弹确认框，确认框起不来时才落到共享内存。
        """
        monitor = self._guard is not None and not bool(
            self.options.get("allow_run_operations", False)
        )
        if monitor:
            self._remote_timer.start()
        else:
            self._remote_timer.stop()
            self._remote_allow_all = False
        self._sync_heartbeat_timer()

    def _sync_heartbeat_timer(self):
        """策略有防护位时开始看护心跳，否则停掉。"""
        if self._quit or self._guard is None:
            self._heartbeat_timer.stop()
            return
        # 上游的失联处理在 DLL 侧（找不到主窗口才弹框/重启）；这里的
        # 心跳只用于界面诊断，关闭看门狗时不再轮询，避免误报。
        if self.window.advanced.get("disable_watchdog"):
            self._heartbeat_timer.stop()
            return
        try:
            state = self._guard.heartbeat_state()
        except Exception:
            state = None
        if state is None:
            self._heartbeat_timer.stop()
            return
        self._heartbeat_last = state[0]
        self._heartbeat_seen = time.monotonic()
        self._heartbeat_timer.start()

    def _check_heartbeat(self):
        """检查 DLL 心跳；连续几个周期不动就按失联处理。"""
        if self._quit or self._guard is None:
            self._heartbeat_timer.stop()
            return
        try:
            state = self._guard.heartbeat_state()
        except Exception as error:
            self.window.logs.warning(CATEGORY, "读取心跳失败", str(error))
            self._heartbeat_timer.stop()
            return
        if state is None:
            # 没有心跳区说明这个 DLL 版本不带看门狗，停掉检查即可。
            self._heartbeat_timer.stop()
            return
        counter = state[0]
        if counter != self._heartbeat_last:
            self._heartbeat_last = counter
            self._heartbeat_seen = time.monotonic()
            return
        if time.monotonic() - self._heartbeat_seen < HEARTBEAT_STALE_SECONDS:
            return
        self._handle_heartbeat_lost()

    def _handle_heartbeat_lost(self):
        """心跳停了：只记录诊断信息。

        上游由注入端在找不到主窗口时弹框并重启/结束学生端；方向相反，
        这里不能替它结束学生端，否则会抢在 DLL 的处理之前把目标杀掉。
        """
        self._heartbeat_timer.stop()
        self._heartbeat_last = None
        self.window.logs.warning(
            CATEGORY,
            "注入端心跳停止",
            "连续 %d 秒没有收到心跳；失联处理由注入端按上游流程执行"
            % HEARTBEAT_STALE_SECONDS,
        )

    def restart_requested(self):
        """请求主程序带 ``-r2`` 重启；由窗口转交给启动器。"""
        handler = getattr(self.window, "restart_after_guard_lost", None)
        if handler is not None:
            handler()

    def _poll_remote(self):
        """轮询所有会话的待确认远程命令，一次只弹一个对话框。"""
        if self._quit or self._guard is None or self._remote_dialog_open:
            return
        sessions = list(self._guard_sessions) or [self._guard]
        for session in sessions:
            try:
                requests = session.poll_remote()
            except Exception as error:
                self.window.logs.warning(CATEGORY, "读取远程命令请求失败", str(error))
                continue
            for request in requests:
                if self._remote_allow_all:
                    session.resolve_remote(request.index, True, request.generation)
                    self.window.logs.info(
                        CATEGORY,
                        "远程命令已按“全部允许”自动放行",
                        request.command,
                    )
                    continue
                self._show_remote_dialog(request, session)
                return

    def _show_remote_dialog(self, request, session=None):
        """弹窗询问一条远程命令是否允许执行。"""
        session = session or self._guard
        self._remote_dialog_open = True
        try:
            dialog = self.window._dialog(
                "远程命令请求",
                "目标进程 %d 收到一条远程命令：\n\n%s\n\n是否允许执行？"
                % (request.process_id, request.command),
                "允许执行",
            )
            allow_all = QCheckBox("本次运行期间全部允许", dialog)
            dialog.textLayout.addWidget(allow_all)
            allowed = bool(dialog.exec())
            if session is None:
                return
            session.resolve_remote(request.index, allowed, request.generation)
            if allowed and allow_all.isChecked():
                self._remote_allow_all = True
            self.window.logs.info(
                CATEGORY,
                "远程命令已允许" if allowed else "远程命令已拒绝",
                request.command,
            )
        except Exception as error:
            self.window.logs.error(CATEGORY, "处理远程命令请求失败", str(error))
            if session is not None:
                session.resolve_remote(request.index, False, request.generation)
        finally:
            self._remote_dialog_open = False

    def detach_guard(self):
        """只卸掉注入的课堂防护，保留学生端进程（退出前的“分离极域”）。"""
        sessions = self._guard_sessions or ([self._guard] if self._guard else [])
        if not sessions:
            return False
        try:
            classroom.stop_guard(sessions)
        except Exception as error:
            self.window.logs.warning(CATEGORY, "分离极域失败", str(error))
            return False
        self._guard = None
        self._guard_sessions = []
        self._remote_timer.stop()
        self._heartbeat_timer.stop()
        classroom.Native.detach()
        self._stop_classroom_host()
        if self.page is not None:
            self.page.set_guard_state(False)
        return True

    def stop_guard(self, blocking=False):
        """停止课堂防护并卸载 DLL；``blocking`` 供卸载流程同步使用。"""
        if self._guard is None or self._action is not None or self.page is None:
            return
        sessions = self._guard_sessions or ([self._guard] if self._guard else [])
        self._guard = None
        self._guard_sessions = []
        classroom.set_window_session(None)
        self._remote_timer.stop()
        self._heartbeat_timer.stop()
        self._remote_allow_all = False
        if self.page is not None:
            self.page.set_guard_state(False)
        if blocking:
            try:
                for item in sessions:
                    item.deny_remote_all()
                classroom.stop_guard(sessions)
            except Exception as error:
                self.window.logs.error(CATEGORY, "停止课堂防护失败", str(error))
            classroom.Native.detach()
            self._stop_classroom_host()
            return
        cancel_event = threading.Event()
        self._guard_cancel = cancel_event
        self._run_action(
            TaskWorker(
                _guard_stop_task,
                sessions,
                cancel_event=cancel_event,
                logs=self.window.logs,
                category=CATEGORY,
            )
        )

    def debug_guard_sessions(self):
        """返回当前防护会话，供调试页执行 ss/ckend/uj。"""
        sessions = self._guard_sessions or ([self._guard] if self._guard else [])
        return [item for item in sessions if item is not None]

    def debug_clear_guard(self):
        """调试命令结束防护后清掉窗口侧的会话状态。"""
        self._guard = None
        self._guard_sessions = []
        classroom.set_window_session(None)
        self._remote_timer.stop()
        self._heartbeat_timer.stop()
        self._remote_allow_all = False
        if self.page is not None:
            self.page.set_guard_state(False)

    # ---- 密码 -------------------------------------------------------------

    def read_password(self):
        """后台读取注册表里的极域解锁密码。"""
        if self._quit or self._probe is not None or self._action is not None:
            return
        if self.page is None:
            return
        self.page.set_busy(True)
        force = self.page.force_knock
        worker = ProbeWorker(
            partial(classroom.read_password, force),
            logs=self.window.logs,
            category=CATEGORY,
        )
        worker.completed.connect(self._password_done)
        worker.failed.connect(self._password_failed)
        worker.finished.connect(lambda w=worker: self._probe_finished(w))
        worker.finished.connect(worker.deleteLater)
        self._probe = worker
        worker.start()

    def _password_done(self, result):
        """展示密码或失败原因。"""
        if self._quit or self.page is None:
            return
        self.page.set_busy(False)
        self.page.set_password(result)
        if result.get("password"):
            self.window.logs.info(
                CATEGORY,
                "已读取解锁密码",
                "来源：%s" % result.get("source"),
            )
        else:
            self.window.logs.warning(
                CATEGORY,
                "没有读到解锁密码",
                result.get("error") or "注册表中没有可用的值",
            )

    def _password_failed(self, message, details):
        """读取异常：恢复按钮并写日志。"""
        if self._quit or self.page is None:
            return
        self.page.set_busy(False)
        self.window.logs.error(
            CATEGORY, "读取解锁密码失败", "%s\n%s" % (message, details)
        )
        self.window._notify("课堂助手", message, "错误")

    def copy_password(self, text):
        """把密码复制到剪贴板。"""
        if not text:
            self.window._notify("尚未读取", "先读取解锁密码再复制", "警告")
            return
        QGuiApplication.clipboard().setText(text)
        self.window.logs.info(CATEGORY, "已复制解锁密码", "内容不写入日志")
        self.window._notify("已复制", "解锁密码已复制到剪贴板", "成功")

    # ---- 设置 -------------------------------------------------------------

    def set_option(self, key, value):
        """保存单项设置；看护相关改动立即生效。"""
        result = classroom.save_option(key, value, self.window.data_dir)
        if not result["ok"]:
            self.window.logs.warning(
                CATEGORY, "课堂助手设置保存失败", result["message"]
            )
            self.window._notify("课堂助手", result["message"], "警告")
            return
        name = OPTION_NAMES.get(key)
        if name:
            self.options[name] = value
        if key in (SETTINGS_AUTO_REPAIR, SETTINGS_INTERVAL):
            self._apply_care_timer()
        if key in (
            SETTINGS_GUARD_FLAGS,
            SETTINGS_HIDE_CONTROL_WINDOW,
            SETTINGS_ALLOW_RUN,
            SETTINGS_BAND_ALL_RUN,
        ) and (self._guard is not None):
            self._push_guard_policy()
        if key == SETTINGS_AUTO_REPAIR and value:
            self._auto_tick()

    def _apply_care_timer(self):
        """按设置启动或停掉自动看护定时器。"""
        if self._quit:
            self._care_timer.stop()
            return
        interval = int(self.options.get("interval", 3)) * 1000
        self._care_timer.setInterval(max(interval, 1000))
        if self.options.get("auto_repair"):
            self._care_timer.start()
        else:
            self._care_timer.stop()

    def _auto_tick(self):
        """自动看护的一次轮询；有任务在跑时跳过这一拍。

        后台看护不占用页面忙碌状态，也不弹提示，只在真的修了窗口时写日志。
        """
        if self._quit or self._guard is None:
            return
        if self._action is not None or self._probe is not None:
            return
        worker = TaskWorker(
            _auto_tick_task,
            self.window.data_dir,
            logs=self.window.logs,
            category=CATEGORY,
        )
        worker.setObjectName("classroom-auto")
        worker.completed.connect(self._auto_tick_done)
        worker.failed.connect(self._auto_tick_failed)
        worker.finished.connect(lambda w=worker: self._action_finished(w))
        worker.finished.connect(worker.deleteLater)
        self._action = worker
        worker.start()

    def _auto_tick_done(self, result):
        """看护完成：只有真的修复了窗口才记日志并刷新列表。"""
        if self._quit or not result.get("repaired"):
            return
        self.window.logs.info(
            CATEGORY,
            "自动看护修复课堂窗口",
            "本次修复 %d 个" % result["repaired"],
        )
        self.refresh()

    def _auto_tick_failed(self, message, details):
        """看护失败只写日志，避免每个间隔弹一次提示。"""
        if self._quit:
            return
        self.window.logs.warning(
            CATEGORY, "自动看护失败", "%s\n%s" % (message, details)
        )
