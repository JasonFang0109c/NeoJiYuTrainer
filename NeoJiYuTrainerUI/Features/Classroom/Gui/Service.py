"""课堂助手界面服务：后台任务、设置保存与剪贴板。

页面只负责显示与发信号，所有可能拖慢界面的工作都走仓库现有的 QThread
工作类。课堂窗口的枚举与修复由宿主常驻执行，界面不再轮询窗口列表。
"""

import ctypes
import threading
import time
from contextlib import suppress
from functools import partial

from PySide6.QtCore import Q_ARG, QMetaObject, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QCheckBox

import NeoJiYuTrainer.Features.Classroom.Service as classroom
import NeoJiYuTrainer.System.Windows.Guard as guard
from NeoJiYuTrainer.Features.Classroom.Data import (
    OPTION_NAMES,
    SETTINGS_ALLOW_RUN,
    SETTINGS_BAND_ALL_RUN,
    SETTINGS_GUARD_FLAGS,
    SETTINGS_HIDE_CONTROL_WINDOW,
)
from NeoJiYuTrainer.Features.Settings.Data import STARTUP_HOOK_SETTINGS_KEY
from NeoJiYuTrainer.Shared.Resources import resource_path
from NeoJiYuTrainerUI.Gui.Workers.Tasks import ProbeWorker, TaskWorker

CATEGORY = "课堂助手"
# 心跳检查节奏与判定阈值：DLL 每 6666 毫秒加一，连续三个周期没有变化即失联。
HEARTBEAT_CHECK_MS = 3000
HEARTBEAT_STALE_SECONDS = guard.HEARTBEAT_INTERVAL_MS * 3 // 1000


def _fake_full_task(data_dir, report=None):
    """后台任务包装：翻转假全屏。"""
    return classroom.toggle_fake_full(data_dir)


def _guard_start_task(flags, data_dir, report=None):
    """后台任务包装：给学生端加载课堂防护。"""
    return classroom.start_guard(flags, data_dir)


def _guard_restart_task(sessions, flags, data_dir, report=None):
    """后台任务包装：学生端重启后先停旧会话，再按当前策略重新注入。"""
    items = list(sessions) if isinstance(sessions, (list, tuple)) else [sessions]
    for session in items:
        with suppress(Exception):
            session.stop()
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
    """后台任务包装：先让宿主卸载，再逐条停止 Python 会话。

    顺序不能反：宿主卸载协议靠状态窗找到注入端，Python 的会话先停会把
    窗口销毁，宿主随后永远确认不了卸载。取消在每条会话停止前检查：宿主
    已开始卸载时至少完成当前会话，再跳过剩余会话并把它们交回界面。
    """
    sessions = list(sessions)
    if cancel_event is not None and cancel_event.is_set():
        return {
            "guard_stopped": False,
            "cancelled": True,
            "done": 0,
            "remaining": sessions,
        }
    host_running = classroom.Native.running()
    host_unloaded = True
    if host_running:
        # 宿主可能先注入并持有自己的 LoadLibrary 引用；趁状态窗还在，
        # 让它走 hk:ckend 协议。失败不阻断后续 Python 导出卸载。
        host_unloaded = classroom.Native.unload_virus()
    total = len(sessions)
    started = time.monotonic()
    for index, item in enumerate(sessions, 1):
        if (
            cancel_event is not None
            and cancel_event.is_set()
            and (not host_running or index > 1)
        ):
            return {
                "guard_stopped": False,
                "cancelled": True,
                "done": index - 1,
                "remaining": sessions[index - 1 :],
                "host_unloaded": host_unloaded,
            }
        if report:
            report(_guard_progress("正在停止防护会话", index, total, started))
        item.stop(cancel_event)
    return {
        "guard_stopped": True,
        "cancelled": False,
        "done": total,
        "host_unloaded": host_unloaded,
    }


class ClassroomService:
    """组织课堂助手页的轮询、动作与设置持久化。"""

    @property
    def guard_active(self):
        """当前是否已经加载了防护会话；自动接管靠它判断要不要继续等。"""
        return self._guard is not None

    def busy(self):
        """是否还有课堂动作、密码查询或 PID 探测线程在跑，退出前需要等它们收尾。"""
        return (
            self._action is not None
            or self._password_probe is not None
            or self._guard_pid_probe is not None
        )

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
        # 学生端重启看护：上游控制器按 PID 变化重新注入；这里轮询当前学生端，
        # PID 变了就停掉旧会话并按原策略重新注入，避免界面一直绑着已退出的进程。
        self._guard_pid_timer = QTimer(window)
        self._guard_pid_timer.setInterval(2000)
        self._guard_pid_timer.timeout.connect(self._check_guard_pid)
        self._guard_pid_probe = None
        self._guard_missing_logged = False
        self._guard_rebuild_at = 0.0
        self._notice_callback = None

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
        # 与上游一样由宿主直接回调界面：注册一个进程内 C 回调，回调线程里
        # 通过队列信号切回 Qt 主线程。
        self._notice_callback = classroom.Native.NOTIFY_CALLBACK(self._on_host_notify)
        classroom.Native.set_notify_callback(self._notice_callback)
        # 上游主程序启动时就运行窗口修复定时器；这里同步改成程序启动即常驻，
        # 宿主会在 2 秒探测后自动注入 64 位学生端。
        self._start_classroom_host()
        # 上一次启用的“启动时自动加载”在这里修复或恢复；失败只写日志，
        # 不阻断程序启动，用户可以在课堂防护页重新开关。
        hook = classroom.ensure_startup_hook(self.window.data_dir)
        if hook and not hook.get("ok"):
            self.window.logs.warning(
                CATEGORY,
                "检查学生端启动时自动加载失败",
                hook.get("message") or "未知原因",
            )

    def stop(self):
        """窗口关闭前停掉定时器，避免回调打到已销毁的页面。

        Returns:
            bool: 查询/动作线程是否都已结束；仍有一个在跑时返回 False，
            调用方应推迟关闭窗口，等 finished 信号再次触发。
        """
        self._quit = True
        self._remote_timer.stop()
        self._heartbeat_timer.stop()
        self._guard_pid_timer.stop()
        # 先等查询/动作线程结束，再拆防护会话；否则 stop_guard/unload 会和
        # 正在更新同一批 GuardSession 的动作线程并发操作。
        for name in ("_password_probe", "_action", "_guard_pid_probe"):
            worker = getattr(self, name)
            if worker is None:
                continue
            if worker.isRunning() and not worker.wait(10000):
                # 不能丢掉仍在运行的线程引用：finished 处理里还会用到，
                # 窗口关闭也由它结束后再次触发。
                return False
            setattr(self, name, None)
        if self._notice_callback is not None:
            classroom.Native.set_notify_callback(None)
            self._notice_callback = None
        if self._guard_sessions or self._guard is not None:
            sessions = self._guard_sessions or [self._guard]
            try:
                # 先让宿主卸载（状态窗还在），再停 Python 会话。
                classroom.Native.unload_virus()
                classroom.stop_guard(sessions)
            except Exception as error:
                self.window.logs.warning(CATEGORY, "停止课堂防护失败", str(error))
            self._guard = None
            self._guard_sessions = []
        # 程序退出时再停宿主；停止防护不再影响窗口修复。
        self._stop_classroom_host()
        return True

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
            self._sync_remote_timer()
            self.window.logs.debug(CATEGORY, "课堂防护策略已更新", "策略位：%d" % flags)
            return
        if result.get("cancelled") and not result.get("guard_stopped"):
            remaining = result.get("remaining") or []
            self.page.set_busy(False)
            if remaining:
                # 取消发生在真正卸载之前，原会话的句柄/角色都还有效；
                # 直接沿用，不能重新 attach（会丢 helper 角色并泄漏旧句柄）。
                self._guard_sessions = list(remaining)
                self._guard = next(
                    (item for item in remaining if item.role == "student"),
                    remaining[0],
                )
                flags = int(self.options.get("guard_flags") or 0)
                self.page.set_guard_state(True, flags, self._guard.pid)
                self._sync_remote_timer()
                message = "停止已取消，仍有 %d 条防护会话" % len(remaining)
            else:
                self._clear_guard_runtime()
                message = "停止已取消，剩余防护已不存在"
            self.window.logs.info(CATEGORY, message)
            self.window._notify("课堂助手", message, "信息")
            return
        if result.get("guard_stopped"):
            if not result.get("host_unloaded", True):
                # 宿主没有确认卸载不代表钩子还在：Python 已经直接调用导出
                # 撤掉了钩子，这里只提示宿主侧状态可能需要重试同步。
                self.window.logs.warning(
                    CATEGORY,
                    "宿主未确认卸载课堂防护",
                    "钩子已由注入端直接卸载；宿主状态会在下一次通信时同步",
                )
                self.window._notify(
                    "课堂助手", "课堂防护已停止（宿主回执异常）", "警告"
                )
            self._clear_guard_runtime()
            message = "课堂防护已停止"
            if result.get("cancelled"):
                message += "（已取消剩余会话）"
            self.page.set_busy(False)
            self.window.logs.info(CATEGORY, message)
            self.window._notify("课堂助手", message, "成功")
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
                if not getattr(self.window, "_quit_requested", False):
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
            self._sync_remote_timer()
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
        同一条启动路径；32 位学生端由宿主启动 NeoJiYuTrainerInject32.exe 注入。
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
        status = result.get("status") or {}
        hooked = int(status.get("hooked", 0))
        failed = int(status.get("failed", 0))
        source = status.get("source_label", "未知")
        detail = ""
        if status:
            detail = "钩子 %d/%d · 策略 %s" % (
                bin(hooked).count("1"),
                guard.GUARD_HOOK_TOTAL,
                source,
            )
            if failed:
                detail += " · 失败 0x%X" % failed
        self.page.set_guard_state(
            True, result.get("flags", 0), result.get("pid", 0), detail
        )
        if failed:
            self.window.logs.warning(
                CATEGORY, "部分防护钩子安装失败", "失败位：0x%X" % failed
            )
            if failed & (1 << 11):
                self.window.logs.warning(
                    CATEGORY,
                    "CreateProcessW 钩子未安装",
                    "拦截教师运行程序所需的钩子安装失败（失败位 0x800），请查看 Guard 日志",
                )
            if failed & (1 << 37):
                self.window.logs.warning(
                    CATEGORY,
                    "CreateProcessAsUserW 钩子未安装",
                    "服务/跨会话启动路径将无法拦截（失败位 bit37），请查看 Guard 日志",
                )
            if failed & (1 << 38):
                self.window.logs.warning(
                    CATEGORY,
                    "CreateProcessWithTokenW 钩子未安装",
                    "令牌启动路径将无法拦截（失败位 bit38），请查看 Guard 日志",
                )
        self._guard_pid_timer.start()
        self._guard_missing_logged = False
        skipped = result.get("skipped") or []
        if skipped:
            self.window.logs.warning(
                CATEGORY, "助手进程注入失败，已跳过", "；".join(skipped)
            )
        if not classroom.Native.running():
            self._start_classroom_host()
        self._sync_remote_timer()
        self._auto_guard_failures = 0
        self.window.logs.info(
            CATEGORY,
            "已启用课堂防护",
            "学生端进程 %s，策略位 %s，注入路径 %s，钩子失败位 0x%X，策略来源 %s"
            % (
                result.get("pid"),
                result.get("flags"),
                result.get("inject_path") or result.get("inject_mode"),
                failed,
                source,
            ),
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
        if self.window.advanced.get("auto_guard") and self._guard is not None:
            # 重建失败时旧会话还在，继续看护 PID，等学生端就绪后再试。
            self._guard_pid_timer.start()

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

    def _sync_remote_timer(self):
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
        """心跳停了：记录诊断信息；自动看护开启时尝试重建防护。"""
        self._heartbeat_timer.stop()
        self._heartbeat_last = None
        self.window.logs.warning(
            CATEGORY,
            "注入端心跳停止",
            "连续 %d 秒没有收到心跳；失联处理由注入端按上游流程执行"
            % HEARTBEAT_STALE_SECONDS,
        )
        if self.window.advanced.get("auto_guard") and self._guard is not None:
            self._schedule_guard_rebuild("注入端心跳停止")

    def _schedule_guard_rebuild(self, reason):
        """按冷却时间安排一次重建，避免学生端启动过程中反复注入。"""
        now = time.monotonic()
        if now - self._guard_rebuild_at < 10:
            return
        self._guard_rebuild_at = now
        self.window.logs.info(CATEGORY, "尝试重建课堂防护", reason)
        self._guard_pid_timer.stop()
        self._rebuild_guard()

    def _check_guard_pid(self):
        """轮询学生端 PID；变化或退出时重建/等待，对应上游控制器。"""
        if (
            self._quit
            or self._guard is None
            or self._action is not None
            or self._guard_pid_probe is not None
        ):
            return
        worker = ProbeWorker(
            classroom.student_pid, logs=self.window.logs, category=CATEGORY
        )
        worker.setObjectName("classroom-guard-pid")
        worker.completed.connect(self._guard_pid_checked)
        # QThread.finished 不带参数，槽函数要 worker 引用时必须在连接处
        # 用默认参数捕获；直接连需要参数的槽会被 Qt 以 0 个参数调用，
        # 触发 TypeError 并让整个界面崩溃。
        worker.finished.connect(lambda w=worker: self._guard_pid_probe_finished(w))
        if hasattr(worker, "deleteLater"):
            worker.finished.connect(worker.deleteLater)
        self._guard_pid_probe = worker
        worker.start()
        if hasattr(worker, "isRunning") and not (
            worker.isRunning() or worker.isFinished()
        ):
            self._guard_pid_probe = None
            if hasattr(worker, "deleteLater"):
                worker.deleteLater()

    def _guard_pid_probe_finished(self, worker):
        """PID 探测线程结束：释放引用，允许下一轮。"""
        if self._guard_pid_probe is worker:
            self._guard_pid_probe = None
        if getattr(self.window, "_quit_requested", False):
            QTimer.singleShot(0, self.window.close)

    def _guard_pid_checked(self, pid):
        """PID 探测结果：重启则准备重建，退出则等待学生端回来。"""
        if self._quit or self._guard is None or self.page is None:
            return
        current = int(self._guard.pid)
        new_pid = int(pid or 0)
        if new_pid and new_pid != current:
            self.window.logs.info(
                CATEGORY,
                "学生端已重启，准备重建课堂防护",
                "旧 PID：%d；新 PID：%d" % (current, new_pid),
            )
            self._schedule_guard_rebuild("学生端 PID 变化")
            return
        if not new_pid:
            if not self._guard_missing_logged:
                self.window.logs.info(
                    CATEGORY,
                    "学生端已退出",
                    "等待学生端重新运行后自动补注入",
                )
                self._guard_missing_logged = True
            self.page.set_action_status("学生端已退出，等待重新运行…")
            return
        self._guard_missing_logged = False

    def _rebuild_guard(self):
        """学生端重启后停掉旧会话，按保存的策略重新注入。"""
        if self._quit or self.page is None or self._action is not None:
            return
        sessions = list(self._guard_sessions) or ([self._guard] if self._guard else [])
        flags = int(self.options.get("guard_flags") or 0)
        self.page.set_busy(True)
        worker = TaskWorker(
            _guard_restart_task,
            sessions,
            flags,
            self.window.data_dir,
            logs=self.window.logs,
            category=CATEGORY,
        )
        worker.setObjectName("classroom-guard-restart")
        worker.completed.connect(self._guard_started)
        worker.failed.connect(self._guard_failed)
        worker.finished.connect(lambda w=worker: self._action_finished(w))
        worker.finished.connect(worker.deleteLater)
        self._action = worker
        worker.start()

    def _on_host_notify(self, text):
        """宿主线程回调：把文本排队到 Qt 主线程处理。"""
        if self._quit:
            return
        QMetaObject.invokeMethod(
            self.window,
            "_deliver_host_notice",
            Qt.QueuedConnection,
            Q_ARG(str, str(text)),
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
        elif text.startswith("inject_failed:"):
            pid = text.split(":", 1)[1]
            self.window.logs.warning(
                CATEGORY,
                "宿主自动注入课堂防护失败",
                "PID：%s；请确认以管理员身份运行，或在课堂防护页手动启用；"
                "详细原因见 Host.log" % pid,
            )
            self.window._notify("课堂助手", "自动注入学生端失败，详见运行日志", "警告")
        elif text.startswith("inject_ok:"):
            pid = text.split(":", 1)[1]
            self.window.logs.info(CATEGORY, "宿主已自动注入课堂防护", "PID：%s" % pid)
        elif text == "unlock_ok":
            self.window.logs.info(CATEGORY, "已解锁被极域锁定的键盘与鼠标")
        elif text == "unlock_failed":
            self.window.logs.warning(
                CATEGORY, "解锁键盘失败", "注入端未找到 LibTDMaster 的解锁导出"
            )
        elif text == "allow_top":
            # 右键菜单首次置顶时宿主会自动打开 AllowGbTop；同步课堂窗口页开关。
            self.options["allow_top"] = True
            if self.page is not None:
                self.page.window.set_options(self.options)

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
                    try:
                        session.resolve_remote(request.index, True, request.generation)
                    except Exception as error:
                        self.window.logs.warning(
                            CATEGORY, "自动放行远程命令失败", str(error)
                        )
                        continue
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
                with suppress(Exception):
                    session.resolve_remote(request.index, False, request.generation)
        finally:
            self._remote_dialog_open = False

    def detach_guard(self):
        """只卸掉注入的课堂防护，保留学生端进程（退出前的“分离极域”）。"""
        sessions = self._guard_sessions or ([self._guard] if self._guard else [])
        try:
            # 宿主持有自己的模块引用，趁状态窗还在先让它走卸载协议；
            # 反过来会因窗口已销毁而无法确认。
            if classroom.Native.running():
                classroom.Native.unload_virus()
            if sessions:
                classroom.stop_guard(sessions)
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
        if blocking:
            self._guard = None
            self._guard_sessions = []
            self._remote_timer.stop()
            self._heartbeat_timer.stop()
            self._guard_pid_timer.stop()
            self._remote_allow_all = False
            if self.page is not None:
                self.page.set_guard_state(False)
            try:
                # 与后台停止一致：宿主先卸，Python 会话后停。
                if classroom.Native.running():
                    classroom.Native.unload_virus()
                classroom.stop_guard(sessions)
            except Exception as error:
                self.window.logs.error(CATEGORY, "停止课堂防护失败", str(error))
            classroom.Native.detach()
            return
        # 非阻塞停止：会话状态等动作线程真正完成后再清，取消/失败时
        # 页面仍显示防护存在，不会出现“显示已停止但实际还在跑”。
        # 心跳/远程轮询也先停，避免后台 stop 关闭共享内存视图时轮询线程
        # 还在读；取消分支会通过 _sync_remote_timer 重新启动。
        self._guard_pid_timer.stop()
        self._heartbeat_timer.stop()
        self._remote_timer.stop()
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
        self._guard_pid_timer.stop()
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
        if key == STARTUP_HOOK_SETTINGS_KEY:
            self._set_startup_hook(bool(value))
            return
        result = classroom.save_option(key, value, self.window.data_dir)
        if not result["ok"]:
            self.window.logs.warning(
                CATEGORY, "课堂助手设置保存失败", result["message"]
            )
            self.window._notify("课堂助手", result["message"], "警告")
            if self.page is not None:
                self.page.set_options(self.options)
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

    def _set_startup_hook(self, enabled):
        """启用/关闭学生端启动时自动加载；失败时把开关拨回原状态。"""
        result = classroom.set_startup_hook(enabled, self.window.data_dir)
        if not result.get("ok"):
            message = result.get("message") or "设置失败"
            self.window.logs.warning(CATEGORY, "设置启动时自动加载失败", message)
            self.window._notify("课堂助手", message, "警告")
            if self.page is not None:
                self.page.set_options(self.options)
            return
        self.options["startup_hook"] = bool(enabled)
        if self.page is not None:
            self.page.set_options(self.options)
        message = (
            "已启用学生端启动时自动加载防护"
            if enabled
            else "已关闭学生端启动时自动加载防护"
        )
        self.window.logs.info(CATEGORY, message, result.get("message") or "")
        self.window._notify("课堂助手", message, "成功")
