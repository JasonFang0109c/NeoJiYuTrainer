"""课堂助手界面服务：后台任务、设置保存与剪贴板。

页面只负责显示与发信号，所有可能拖慢界面的工作都走仓库现有的 QThread
工作类。课堂窗口的枚举与修复由宿主常驻执行，界面不再轮询窗口列表。
"""

import ctypes
import threading
import time
from ctypes import wintypes
from functools import partial

from PySide6.QtCore import QAbstractNativeEventFilter, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication, QCheckBox

import NeoJiYuTrainer.Features.Classroom.Service as classroom
import NeoJiYuTrainer.System.Windows.Guard as guard
from NeoJiYuTrainer.Features.Classroom.Data import (
    OPTION_NAMES,
    SETTINGS_ALLOW_RUN,
    SETTINGS_BAND_ALL_RUN,
    SETTINGS_GUARD_FLAGS,
    SETTINGS_HIDE_CONTROL_WINDOW,
)
from NeoJiYuTrainer.Shared.Resources import resource_path
from NeoJiYuTrainerUI.Features.Classroom.Gui.Help import HelpDialog
from NeoJiYuTrainerUI.Gui.Workers.Tasks import ProbeWorker, TaskWorker

CATEGORY = "课堂助手"
# 心跳检查节奏与判定阈值：DLL 每 6666 毫秒加一，连续三个周期没有变化即失联。
HEARTBEAT_CHECK_MS = 3000
HEARTBEAT_STALE_SECONDS = guard.HEARTBEAT_INTERVAL_MS * 3 // 1000

WM_COPYDATA = 0x004A
HOST_NOTIFY_MAGIC = 0x4E4A


class _CopyData(ctypes.Structure):
    """WM_COPYDATA 的载荷头。"""

    _fields_ = [
        ("dwData", ctypes.c_size_t),
        ("cbData", wintypes.DWORD),
        ("lpData", ctypes.c_void_p),
    ]


class _HostNoticeFilter(QAbstractNativeEventFilter):
    """接收宿主直接发到主窗口的 WM_COPYDATA 通知。"""

    def __init__(self, service):
        super().__init__()
        self.service = service

    def nativeEventFilter(self, event_type, message):
        try:
            if bytes(event_type) not in (
                b"windows_generic_MSG",
                b"windows_dispatcher_MSG",
            ):
                return False, 0
            msg = wintypes.MSG.from_address(int(message))
            if msg.message != WM_COPYDATA or not msg.lParam:
                return False, 0
            data = ctypes.cast(msg.lParam, ctypes.POINTER(_CopyData)).contents
            if data.dwData != HOST_NOTIFY_MAGIC or not data.lpData:
                return False, 0
            length = max(0, int(data.cbData) // ctypes.sizeof(ctypes.c_wchar))
            text = ctypes.wstring_at(data.lpData, length).split("\0", 1)[0]
            if text:
                QTimer.singleShot(
                    0, lambda value=text: self.service._host_notice(value)
                )
        except ValueError, OSError:
            pass
        return False, 0


def _fake_full_task(data_dir, report=None):
    """后台任务包装：翻转假全屏。"""
    return classroom.toggle_fake_full(data_dir)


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
    # 宿主可能也持有一次 LoadLibrary 引用；让宿主释放，避免 DLL 留在学生端。
    classroom.Native.unload_virus()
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
        self._password_probe = None
        self._action = None
        self._guard_cancel = None
        self._pending_policy = False
        self._quit = False
        self._fake_full = False
        self._guard = None
        self._guard_sessions = []
        self._remote_timer = QTimer(window)
        self._remote_timer.setInterval(250)
        self._remote_timer.timeout.connect(self._poll_remote)
        self._remote_dialog_open = False
        self._remote_allow_all = False
        # 心跳看护：DLL 每 6666 毫秒把计数加一；连续几个周期不动就按失联处理，
        # 对应上游“与病毒失去联系”的那条路径。
        self._heartbeat_last = None
        self._heartbeat_seen = time.monotonic()
        self._heartbeat_timer = QTimer(window)
        self._heartbeat_timer.setInterval(HEARTBEAT_CHECK_MS)
        self._heartbeat_timer.timeout.connect(self._check_heartbeat)
        self._notice_filter = None
        self._help_dialog = None

    # ---- 装配 -------------------------------------------------------------

    def attach(self, views):
        """接上三个标签页的信号并填入已保存的设置。

        Args:
            views: ``Page`` 模块的 ``ClassroomViews``，把课堂防护与解锁密码
                两个页面合成一个对象；服务按用途调用它，不用关心当前显示的
                是哪个标签页。
        """
        self.page = views
        views.set_options(self.options)
        views.set_guard_state(False)
        for page in views.pages:
            page.passwordRequested.connect(self.read_password)
            page.copyPasswordRequested.connect(self.copy_password)
            page.optionChanged.connect(self.set_option)
            page.guardRequested.connect(self.apply_guard)
            page.guardStopRequested.connect(self.stop_guard)
            page.guardCancelRequested.connect(self.cancel_guard_action)
        # 上游主程序启动时就运行窗口修复定时器；这里同步改成程序启动即常驻，
        # 不再等课堂防护注入成功。
        self._start_classroom_host()
        # 宿主通过 WM_COPYDATA 直接通知主窗口，不再轮询。
        self._notice_filter = _HostNoticeFilter(self)
        application = QApplication.instance()
        if application is not None:
            application.installNativeEventFilter(self._notice_filter)
        classroom.Native.set_notify_window(int(self.window.winId()))

    def stop(self):
        """窗口关闭前停掉定时器，避免回调打到已销毁的页面。

        Returns:
            bool: 查询/动作线程是否都已结束；仍有一个在跑时返回 False，
            调用方应推迟关闭窗口，等 finished 信号再次触发。
        """
        self._quit = True
        self._remote_timer.stop()
        self._heartbeat_timer.stop()
        if self._notice_filter is not None:
            application = QApplication.instance()
            if application is not None:
                application.removeNativeEventFilter(self._notice_filter)
            self._notice_filter = None
        classroom.Native.set_notify_window(0)
        if self._help_dialog is not None:
            self._help_dialog.close()
            self._help_dialog = None
        if self._guard_sessions or self._guard is not None:
            sessions = self._guard_sessions or [self._guard]
            try:
                for item in sessions:
                    if item is not None:
                        item.deny_remote_all()
                classroom.stop_guard(sessions)
                classroom.Native.unload_virus()
            except Exception as error:
                self.window.logs.warning(CATEGORY, "停止课堂防护失败", str(error))
            self._guard = None
            self._guard_sessions = []
        # 程序退出时再停宿主；停止防护不再影响窗口修复。
        self._stop_classroom_host()
        # 关闭时等待查询/动作线程结束，避免 QThread 在运行中被析构导致进程退出。
        safe = True
        for name in ("_password_probe", "_action"):
            worker = getattr(self, name)
            if worker is not None:
                if worker.isRunning() and not worker.wait(10000):
                    # 不能丢掉仍在运行的线程引用：finished 处理里还会用到，
                    # 窗口关闭也由它结束后再次触发。
                    safe = False
                    continue
                setattr(self, name, None)
        return safe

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

    def toggle_fake_full(self):
        """翻转假全屏；只走宿主，和上游热键一样受锁屏/锁键限制。"""
        self._run_action(
            TaskWorker(
                _fake_full_task,
                self.window.data_dir,
                logs=self.window.logs,
                category=CATEGORY,
            )
        )

    def _clear_guard_runtime(self):
        """动作线程完成后清理本进程持有的防护会话与定时器。"""
        self._guard = None
        self._guard_sessions = []
        self._remote_timer.stop()
        self._heartbeat_timer.stop()
        self._remote_allow_all = False
        classroom.Native.detach()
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
        if "enabled" in result:
            previous = self._fake_full
            self._fake_full = bool(result["enabled"])
            if self._fake_full:
                message = "已开启假全屏"
                level = "成功"
            elif previous:
                message = "已还原广播窗口"
                level = "成功"
            else:
                message = "极域尚未锁屏/锁键，无法开启假全屏"
                level = "警告"
            self.window.logs.info(CATEGORY, message)
        else:
            message = "课堂助手操作完成"
            level = "信息"
        self.page.set_busy(False)
        self.window._notify("课堂助手", message, level)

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
        # 窗口宿主在程序启动时已经常驻；若上一次启动失败，这里补一次。
        if not classroom.Native.running():
            self._start_classroom_host()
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

    def _start_classroom_host(self):
        """启动常驻宿主：按上游流程扫描窗口并自动注入 x64 学生端。

        上游主窗口启动时就 ``Start`` 了 ``TrainerWorker``，窗口修复与注入是
        同一条启动路径；32 位学生端仍由 Python 的 GuardSession 注入。
        """
        if not classroom.Native.available():
            return False
        classroom.write_host_ini(self.window.data_dir)
        name = "GuardX86.dll" if ctypes.sizeof(ctypes.c_void_p) == 4 else "GuardX64.dll"
        hooker = resource_path("Native", name)
        if not classroom.Native.watch(self.window.data_dir, hooker=hooker):
            return False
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
                classroom.Native.unload_virus()
            except Exception as error:
                self.window.logs.warning(CATEGORY, "停止课堂防护失败", str(error))
            return
        self._guard = result.get("session")
        self._guard_sessions = list(result.get("sessions") or [self._guard])
        # 把 Python 已注入的 PID 登记给宿主；宿主自己的注入与窗口扫描
        # 走同一条上游路径，这里只避免同一 PID 再重复注入。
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
        if not classroom.Native.running():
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

    def _host_notice(self, text):
        """处理宿主直接发来的通知：黑屏窗口提示或右键菜单“帮助”。"""
        if self._quit:
            return
        if text == "black":
            # 与上游 MainWindow::OnResolveBlackScreenWindow 的快速提示一致。
            self.window._notify(
                "课堂助手",
                "已关闭极域的黑屏窗口，您可以继续自己的工作了",
                "信息",
            )
        elif text == "help":
            self._show_help()
        elif text == "allow_top":
            # 右键菜单首次置顶时宿主会自动打开 AllowGbTop；同步设置页开关。
            self.options["allow_top"] = True
            self.window.pages["settings"].set_classroom_options(self.options)

    def _show_help(self):
        """右键菜单“帮助”：打开内置帮助窗口，对应上游 HelpWindow。"""
        if self._help_dialog is None:
            self._help_dialog = HelpDialog(self.window)
            self._help_dialog.finished.connect(self._help_closed)
        self._help_dialog.show()
        self._help_dialog.raise_()
        self._help_dialog.activateWindow()

    def _help_closed(self, _result):
        """帮助窗口关闭后释放引用。"""
        self._help_dialog = None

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
            classroom.Native.unload_virus()
        except Exception as error:
            self.window.logs.warning(CATEGORY, "分离极域失败", str(error))
            return False
        self._guard = None
        self._guard_sessions = []
        self._remote_timer.stop()
        self._heartbeat_timer.stop()
        classroom.Native.detach()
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
                classroom.Native.unload_virus()
            except Exception as error:
                self.window.logs.error(CATEGORY, "停止课堂防护失败", str(error))
            classroom.Native.detach()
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
        self._remote_timer.stop()
        self._heartbeat_timer.stop()
        self._remote_allow_all = False
        if self.page is not None:
            self.page.set_guard_state(False)

    # ---- 密码 -------------------------------------------------------------

    def read_password(self):
        """后台读取注册表里的极域解锁密码。"""
        if self._quit or self._password_probe is not None or self._action is not None:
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
        worker.finished.connect(lambda w=worker: self._password_finished(w))
        worker.finished.connect(worker.deleteLater)
        self._password_probe = worker
        worker.start()

    def _password_finished(self, worker):
        """密码查询线程结束后释放引用。"""
        if self._password_probe is worker:
            self._password_probe = None
        if getattr(self.window, "_quit_requested", False):
            QTimer.singleShot(0, self.window.close)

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
        """保存单项设置；防护位变化立即下发给已注入的 DLL。"""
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
        if key in (
            SETTINGS_GUARD_FLAGS,
            SETTINGS_HIDE_CONTROL_WINDOW,
            SETTINGS_ALLOW_RUN,
            SETTINGS_BAND_ALL_RUN,
        ) and (self._guard is not None):
            self._push_guard_policy()
