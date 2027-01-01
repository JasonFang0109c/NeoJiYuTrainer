# SPDX-License-Identifier: GPL-3.0-or-later
"""课堂助手界面服务：后台任务、设置保存与剪贴板。

页面只负责显示与发信号，所有可能拖慢界面的工作都走仓库现有的 QThread
工作类。课堂窗口的枚举与修复由宿主常驻执行，界面不再轮询窗口列表。
"""

import ctypes
import threading
import time
import traceback
from contextlib import suppress
from functools import partial

from PySide6.QtCore import Q_ARG, QMetaObject, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from qfluentwidgets import CheckBox

import NeoJiYuTrainer.Features.Classroom.Service as classroom
import NeoJiYuTrainer.System.Windows.Guard as guard
from NeoJiYuTrainer.Features.Classroom.Data import (
    OPTION_NAMES,
    SETTINGS_ALLOW_RUN,
    SETTINGS_BAND_ALL_RUN,
    SETTINGS_GUARD_FLAGS,
    SETTINGS_HIDE_CONTROL_WINDOW,
)
from NeoJiYuTrainer.Shared.Resources import persistent_resource_path
from NeoJiYuTrainerUI.Gui.Theme import apply_text_color
from NeoJiYuTrainerUI.Gui.Workers.Tasks import (
    ProbeBridge,
    ProbeJob,
    ProbeRunner,
    ProbeWorker,
    TaskWorker,
    start_worker,
)

CATEGORY = "课堂助手"
# 心跳检查节奏与判定阈值：DLL 每 6666 毫秒加一，连续三个周期没有变化即失联。
HEARTBEAT_CHECK_MS = 3000
HEARTBEAT_STALE_SECONDS = guard.HEARTBEAT_INTERVAL_MS * 3 // 1000


def _fake_full_task(data_dir, report=None):
    """后台任务包装：翻转假全屏。"""
    return classroom.toggle_fake_full(data_dir)


def _guard_start_task(flags, data_dir, report=None):
    """后台任务包装：请求宿主注入课堂防护并连接监控会话。"""
    if report:
        report("正在请求宿主注入课堂防护…")
    return classroom.start_guard(flags, data_dir)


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
    """后台任务包装：由宿主卸载课堂防护，Python 只断开本地监控会话。

    注入与卸载都归宿主所有；Python 不再调用 JiyuGuardUninstall，避免和宿主
    的 hk:ckend 协议互相拆状态窗。取消只在卸载开始前生效，一旦向宿主发出
    卸载请求就完整等待结果。
    """
    sessions = list(sessions)
    if cancel_event is not None and cancel_event.is_set():
        return {
            "guard_stopped": False,
            "cancelled": True,
            "done": 0,
            "remaining": sessions,
        }
    if report:
        report("正在请求宿主卸载课堂防护…")
    if not classroom.Native.available():
        raise RuntimeError(
            classroom.Native.missing_message() or "原生课堂助手组件不可用"
        )
    stopped = []
    remaining = []
    cancelled = False
    if classroom.Native.running():
        if not classroom.Native.unload_virus():
            raise RuntimeError("宿主未能确认卸载课堂防护，详情见 Host.log")
        stopped = list(sessions)
    else:
        # 宿主意外不在运行时仍要把目标进程里的钩子卸掉，不能只丢本地会话。
        # 取消只在两个会话之间生效，已开始的卸载必须完整做完。
        for index, item in enumerate(sessions):
            if cancel_event is not None and cancel_event.is_set():
                remaining = list(sessions[index:])
                cancelled = True
                break
            item.stop()
            stopped.append(item)
    if report:
        report(
            _guard_progress(
                "正在断开本地监控会话",
                max(1, len(stopped)),
                max(1, len(sessions)),
                time.monotonic(),
            )
        )
    for item in stopped:
        with suppress(Exception):
            item.detach()
    return {
        "guard_stopped": not remaining,
        "cancelled": cancelled,
        "done": len(stopped),
        "remaining": remaining,
    }


def _poll_remote_sessions(sessions):
    """在后台线程逐个轮询会话，返回 (会话, 请求, 错误, 堆栈) 列表。"""
    results = []
    for session in sessions:
        try:
            requests = session.poll_remote()
        except Exception as error:
            results.append((session, None, str(error), traceback.format_exc().rstrip()))
        else:
            results.append((session, requests, "", ""))
    return results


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
        self._quit = False
        self._fake_full = False
        self._guard = None
        self._guard_sessions = []
        self._remote_timer = QTimer(window)
        self._remote_timer.setInterval(250)
        self._remote_timer.timeout.connect(self._poll_remote)
        self._remote_runner = None
        self._remote_bridge = None
        self._remote_poll_job = None
        self._remote_paused = False
        self._remote_dialog_open = False
        self._remote_allow_all = False
        self._remote_poll_error = False
        self._remote_resolve_error = False
        # 心跳看护：DLL 每 6666 毫秒把计数加一；连续几个周期不动就按失联处理，
        # 对应上游“与病毒失去联系”的那条路径。
        self._heartbeat_last = None
        self._heartbeat_seen = time.monotonic()
        self._heartbeat_timer = QTimer(window)
        self._heartbeat_timer.setInterval(HEARTBEAT_CHECK_MS)
        self._heartbeat_timer.timeout.connect(self._check_heartbeat)
        # 学生端重启看护：注入与重试由宿主负责；这里只轮询 PID，发现重启或
        # 退出时断开旧的监控句柄，等待宿主回调新的注入结果。
        self._guard_pid_timer = QTimer(window)
        self._guard_pid_timer.setInterval(2000)
        self._guard_pid_timer.timeout.connect(self._check_guard_pid)
        self._guard_pid_probe = None
        self._guard_pid_runner = None
        self._guard_pid_bridge = None
        self._guard_missing_logged = False
        self._host_failed_pid = 0
        self._notice_callback = None
        self._close_retry_count = 0

    # ---- 装配 -------------------------------------------------------------

    def attach(self, views):
        """接上三个标签页的信号并填入已保存的设置。

        Args:
            views: ``Page`` 模块的 ``ClassroomViews``，把课堂防护、课堂窗口与
                解锁密码三个标签页合成一个对象；服务按用途调用它，不用关心
                当前显示的是哪个标签页。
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
        if not classroom.Native.set_notify_callback(self._notice_callback):
            self.window.logs.debug(
                CATEGORY, "注册宿主通知回调失败", "原生宿主可能尚未就绪"
            )
        # 上游主程序启动时就运行窗口修复定时器；这里同步改成程序启动即常驻，
        # 宿主会在 2 秒探测后自动注入 64 位学生端。
        self._start_classroom_host()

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
        for name in ("_password_probe", "_action"):
            worker = getattr(self, name)
            if worker is None:
                continue
            if worker.isRunning() and not worker.wait(10000):
                # 不能丢掉仍在运行的线程引用：finished 处理里还会用到，
                # 窗口关闭也由它结束后再次触发。
                return False
            setattr(self, name, None)
        guard_job = getattr(self, "_guard_pid_probe", None)
        if guard_job is not None:
            if not guard_job.wait(10000):
                return False
            self._guard_pid_probe = None
        runner = getattr(self, "_guard_pid_runner", None)
        if runner is not None:
            runner.stop()
            if runner.isRunning() and not runner.wait(5000):
                self._schedule_close_retry()
                return False
            self._guard_pid_runner = None
            self._guard_pid_bridge = None
        remote_job = getattr(self, "_remote_poll_job", None)
        if remote_job is not None:
            if not remote_job.wait(10000):
                return False
            self._remote_poll_job = None
        remote_runner = getattr(self, "_remote_runner", None)
        if remote_runner is not None:
            remote_runner.stop()
            if remote_runner.isRunning() and not remote_runner.wait(5000):
                self._schedule_close_retry()
                return False
            self._remote_runner = None
            self._remote_bridge = None
        if self._notice_callback is not None:
            classroom.Native.set_notify_callback(None)
            self._notice_callback = None
        if self._guard_sessions or self._guard is not None:
            sessions = self._guard_sessions or [self._guard]
            try:
                # 注入与卸载都由宿主负责；这里只请求宿主卸载并关闭本地监控句柄。
                if classroom.Native.running() and not classroom.Native.unload_virus():
                    self.window.logs.warning(
                        CATEGORY, "停止课堂防护失败", "宿主未确认卸载，详情见 Host.log"
                    )
                for item in sessions:
                    if item is None:
                        continue
                    try:
                        item.detach()
                    except Exception as error:
                        self.window.logs.warning(
                            CATEGORY,
                            "释放防护会话失败",
                            "%s\n%s" % (error, traceback.format_exc().rstrip()),
                        )
                classroom.Native.detach()
            except Exception as error:
                self.window.logs.warning(
                    CATEGORY,
                    "停止课堂防护失败",
                    "%s\n%s" % (error, traceback.format_exc().rstrip()),
                )
            self._guard = None
            self._guard_sessions = []
        elif classroom.Native.controlled() and classroom.Native.running():
            # 宿主控制但 Python 没有监控会话：仍由宿主卸载。
            try:
                classroom.Native.unload_virus()
            except Exception as error:
                self.window.logs.warning(CATEGORY, "停止课堂防护失败", str(error))
            classroom.Native.detach()
        # 程序退出时再停宿主；停止防护不再影响窗口修复。
        self._stop_classroom_host()
        self._close_retry_count = 0
        return True

    def _schedule_close_retry(self):
        """常驻查询线程等待超时后重新触发关闭流程，避免窗口永远忽略关闭。"""
        window = self.window
        if not getattr(window, "_quit_requested", False):
            return
        self._close_retry_count += 1
        if self._close_retry_count > 5:
            window.logs.error(
                CATEGORY, "退出时查询线程仍未结束", "已停止重新尝试关闭窗口"
            )
            return
        QTimer.singleShot(100, window.close)

    # ---- 动作 -------------------------------------------------------------

    def _debug_busy(self):
        """调试命令是否正在执行，执行期间不能并发操作防护会话。"""
        service = getattr(self.window, "_debug_service", None)
        return bool(service is not None and service.busy())

    def _blocked_by_other_action(self, action):
        """调试命令或密码读取占用原生会话时拒绝新动作并提示。"""
        if self._debug_busy():
            self.window.logs.warning(CATEGORY, "调试命令正在执行，%s未执行" % action)
            self.window._notify("课堂助手", "调试命令正在执行，请稍后再试", "警告")
            return True
        if getattr(self, "_password_probe", None) is not None:
            self.window.logs.warning(CATEGORY, "正在读取解锁密码，%s未执行" % action)
            self.window._notify("课堂助手", "正在读取解锁密码，请稍后再试", "警告")
            return True
        return False

    def _start_worker(
        self,
        worker,
        *,
        attr,
        completed,
        failed,
        finished,
        object_name,
        cancellable=False,
        with_progress=False,
    ):
        """装配并启动后台线程；未能启动时回滚引用与页面忙碌状态。"""
        worker.setObjectName(object_name)
        if with_progress:
            worker.progress.connect(self._action_progress)
        worker.completed.connect(completed)
        worker.failed.connect(failed)
        worker.finished.connect(lambda w=worker: finished(w))
        worker.finished.connect(worker.deleteLater)
        setattr(self, attr, worker)
        if self.page is not None:
            self.page.set_busy(True, cancellable)
        if start_worker(worker):
            return True
        setattr(self, attr, None)
        if attr == "_action":
            self._guard_cancel = None
        if self.page is not None:
            self.page.set_busy(False)
        worker.deleteLater()
        return False

    def _run_action(self, worker, cancellable=False):
        """启动一个动作线程；同一时刻只跑一个，避免窗口状态互相覆盖。"""
        if self._quit or self._action is not None or self.page is None:
            return False
        if self._blocked_by_other_action("课堂操作"):
            return False
        started = self._start_worker(
            worker,
            attr="_action",
            completed=self._action_done,
            failed=self._action_failed,
            finished=self._action_finished,
            object_name="classroom-action",
            cancellable=cancellable,
            with_progress=True,
        )
        if not started:
            self.window.logs.error(
                CATEGORY,
                "课堂助手操作线程未能启动",
                "线程类：%s" % type(worker).__name__,
            )
            self.window._notify("课堂助手", "后台线程未能创建，操作未执行", "错误")
        return started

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

    def _drop_guard_sessions(self, *, detach_host, status_message=None):
        """断开并清空本地监控会话、定时器与页面状态。

        Args:
            detach_host: 是否同时清除宿主受控登记；仅等待宿主重新注入时保留。
            status_message: 非 None 时把防护状态文字改为该提示。
        """
        sessions = self._guard_sessions or (
            [self._guard] if self._guard is not None else []
        )
        for item in sessions:
            if item is None:
                continue
            try:
                item.detach()
            except Exception as error:
                self.window.logs.warning(CATEGORY, "释放防护会话失败", str(error))
        self._guard = None
        self._guard_sessions = []
        self._guard_pid_timer.stop()
        self._remote_timer.stop()
        self._heartbeat_timer.stop()
        self._remote_allow_all = False
        if detach_host:
            classroom.Native.detach()
        if self.page is not None:
            self.page.set_guard_state(False)
            if status_message is not None:
                self.page.set_action_status(status_message)

    def _render_guard_state(self):
        """动作失败或取消后按当前会话恢复防护状态文字。"""
        if self.page is None:
            return
        setter = getattr(self.page, "set_guard_state", None)
        if not callable(setter):
            return
        if self._guard is None:
            setter(False)
        else:
            flags = int(self.options.get("guard_flags") or 0)
            setter(True, flags)

    def _clear_guard_runtime(self):
        """动作线程完成后清理本进程持有的监控会话与定时器。"""
        self._drop_guard_sessions(detach_host=True)

    def _action_done(self, result):
        """动作完成：更新按钮状态并写日志。"""
        if self._quit or self.page is None:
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
                self._guard_pid_timer.start()
                self._sync_remote_timer()
                message = "停止已取消，仍有 %d 条防护会话" % len(remaining)
            else:
                self._clear_guard_runtime()
                message = "停止已取消，剩余防护已不存在"
            self.window.logs.info(CATEGORY, message)
            self.window._notify("课堂助手", message, "信息")
            return
        if result.get("guard_stopped"):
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
            if result.get("failed"):
                message = "极域尚未锁屏/锁键，无法开启假全屏"
                level = "警告"
            elif self._fake_full:
                message = "已开启假全屏"
                level = "成功"
            elif previous:
                message = "已还原广播窗口"
                level = "成功"
            else:
                message = "假全屏已关闭"
                level = "成功"
            if level == "警告":
                self.window.logs.warning(CATEGORY, message)
            else:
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
        self._render_guard_state()
        self.page.set_busy(False)
        self.window.logs.error(
            CATEGORY, "课堂助手操作失败", "%s\n%s" % (message, details)
        )
        self.window._notify("课堂助手", message, "错误")
        if self._guard is not None:
            # 停止防护失败时会话仍然有效，重新接回被暂停的监控，避免界面
            # 显示已启用却不再看护 PID、心跳与远程命令。
            self._guard_pid_timer.start()
            self._sync_remote_timer()

    def _action_finished(self, worker):
        """动作线程结束后释放引用；finished 已表示线程真正停止。"""
        if self._action is worker:
            self._action = None
            self._guard_cancel = None
            if getattr(self.window, "_quit_requested", False):
                QTimer.singleShot(0, self.window.close)

    def _action_progress(self, message):
        """把后台动作的阶段写到课堂防护页。"""
        if self._quit or self.page is None:
            return
        self.page.set_action_status(message)
        self.window.logs.debug(CATEGORY, message)

    def cancel_guard_action(self):
        """请求取消停止防护：仅在向宿主发出卸载请求前生效。"""
        event = self._guard_cancel
        if event is None or event.is_set():
            return
        event.set()
        if self.page is not None:
            self.page.set_action_status("正在取消，等待卸载开始前的检查…")
        self.window.logs.info(CATEGORY, "已请求取消课堂防护操作")

    def apply_guard(self, flags):
        """启用课堂防护；已启用时只更新策略位。

        Returns:
            bool: 是否已更新已有会话或成功启动注入线程；提前失败时为 False，
            供自动看护决定是否进入重试冷却。
        """
        if self.page is None or self._quit:
            return False
        if self._blocked_by_other_action("启用课堂防护"):
            return False
        flags = int(flags) & guard.GUARD_ALL
        saved = classroom.save_option(SETTINGS_GUARD_FLAGS, flags, self.window.data_dir)
        if not saved.get("ok"):
            self.window.logs.warning(
                CATEGORY, "课堂防护策略保存失败", saved.get("message") or ""
            )
            self.window._notify(
                "课堂助手", saved.get("message") or "课堂防护策略保存失败", "警告"
            )
            return False
        self.options["guard_flags"] = flags
        if self._guard is not None:
            # save_option 已通知宿主重读并重写策略，这里只同步远程计时器。
            self.page.set_guard_state(True, flags)
            self._sync_remote_timer()
            self.window._notify("课堂助手", "课堂防护策略已更新", "成功")
            return True
        if self._action is not None or self._password_probe is not None:
            return False
        # 窗口宿主在程序启动时已经常驻；若上一次启动失败，这里补一次。
        if not classroom.Native.running():
            self._start_classroom_host()
        worker = TaskWorker(
            _guard_start_task,
            int(flags),
            self.window.data_dir,
            logs=self.window.logs,
            category=CATEGORY,
        )
        started = self._start_worker(
            worker,
            attr="_action",
            completed=self._guard_started,
            failed=self._guard_failed,
            finished=self._action_finished,
            object_name="classroom-guard",
        )
        if not started:
            self.window.logs.error(
                CATEGORY,
                "启用课堂防护线程未能启动",
                "线程类：%s" % type(worker).__name__,
            )
            self.window._notify("课堂助手", "后台线程未能创建，课堂防护未启用", "错误")
        return started

    def _start_classroom_host(self):
        """启动常驻宿主：扫描并修复课堂窗口，同时作为课堂防护的唯一注入方。"""
        if not classroom.Native.available():
            self.window.logs.debug(
                CATEGORY,
                "原生课堂助手不可用，跳过启动宿主",
                classroom.Native.missing_message(),
            )
            return False
        written = classroom.write_host_ini(self.window.data_dir)
        name = "GuardX86.dll" if ctypes.sizeof(ctypes.c_void_p) == 4 else "GuardX64.dll"
        # 宿主会把 Guard DLL 映射到学生端和助手进程，必须使用打包后可长期
        # 存活的缓存副本；指向 _MEI 临时目录会让退出时无法清理解包目录。
        hooker = persistent_resource_path("Native", name)
        if not classroom.Native.watch(self.window.data_dir, hooker=hooker):
            self.window.logs.warning(
                CATEGORY,
                "启动常驻宿主失败",
                "宿主未接受窗口扫描请求；Hooker：%s" % hooker,
            )
            return False
        if self._notice_callback is not None:
            classroom.Native.set_notify_callback(self._notice_callback)
        if not classroom.sync_repair_interval(
            self.window.data_dir, write_host=not written
        ):
            self.window.logs.warning(CATEGORY, "下推窗口扫描间隔失败")
        return True

    def _stop_classroom_host(self):
        """停掉原生宿主；它只负责上游那套窗口重扫与解锁密码。"""
        if not classroom.Native.available():
            return
        classroom.Native.stop()
        classroom.Native.close()

    @staticmethod
    def _guard_detail(status):
        """把状态通道读到的钩子/策略信息折叠成界面的一行说明。"""
        if not status:
            return ""
        hooked = int(status.get("hooked", 0))
        failed = int(status.get("failed", 0))
        source = status.get("source_label", "未知")
        detail = "钩子 %d/%d · 策略 %s" % (
            bin(hooked).count("1"),
            guard.GUARD_HOOK_TOTAL,
            source,
        )
        if failed:
            detail += " · 失败 0x%X" % failed
        return detail

    def _log_guard_hook_failures(self, status):
        """记录部分钩子安装失败的可定位提示。"""
        failed = int((status or {}).get("failed", 0))
        if not failed:
            return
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

    def _attach_guard_monitor(self, pid, notify=True):
        """连接宿主已经注入的防护模块；只打开句柄，不加载或卸载 DLL。"""
        if self._quit or self.page is None or pid <= 0:
            return False
        if self._guard is not None and int(self._guard.pid) == pid:
            return True
        old_sessions = self._guard_sessions or (
            [self._guard] if self._guard is not None else []
        )
        try:
            session = guard.GuardSession(
                pid,
                str(classroom._guard_dll(pid)),
                inject_mode=self.window.advanced.get("inject_mode"),
            )
            session.attach()
        except Exception as error:
            self.window.logs.warning(
                CATEGORY,
                "连接已注入的课堂防护失败",
                "PID：%d；%s" % (pid, error),
            )
            return False
        for item in old_sessions:
            if item is not None and item is not session:
                with suppress(Exception):
                    item.detach()
        self._guard = session
        self._guard_sessions = [session]
        self._guard_missing_logged = False
        status = session.status() or {}
        flags = int(self.options.get("guard_flags") or 0)
        self.page.set_busy(False)
        self._log_guard_hook_failures(status)
        self.page.set_guard_state(True, flags, pid, self._guard_detail(status))
        self._guard_pid_timer.start()
        self._sync_remote_timer()
        succeeded = getattr(self.window, "_auto_guard_succeeded", None)
        if succeeded is not None:
            succeeded()
        self._host_failed_pid = 0
        if notify:
            self.window.logs.info(
                CATEGORY,
                "宿主已注入课堂防护",
                "PID：%d；%s" % (pid, self._guard_detail(status) or "状态未知"),
            )
            self.window._notify("课堂助手", "课堂防护已启用", "成功")
        return True

    def _on_host_injected(self, pid):
        """宿主自动或手动注入成功：连接已有模块刷新界面。"""
        if self._quit or self.page is None or pid <= 0:
            return
        if self._guard is not None and int(self._guard.pid) == pid:
            return
        action = getattr(self, "_action", None)
        if action is not None and action.objectName() == "classroom-guard":
            # 启用动作线程稍后会用它自己的会话回报结果，这里再连一次只会
            # 多建一份句柄并立刻释放，日志看起来像刚启用就被断开。
            return
        self._attach_guard_monitor(pid, notify=True)

    def _on_host_inject_failed(self, pid):
        """宿主注入失败：清理失效监控会话并提示一次。"""
        if self._quit or self.page is None or pid <= 0:
            return
        action = getattr(self, "_action", None)
        if action is not None and action.objectName() == "classroom-guard":
            # 启用动作线程会通过 _guard_failed 统一回报失败与提示。
            return
        if self._guard is not None and int(self._guard.pid) != pid:
            return
        if self._guard is not None:
            self._clear_guard_runtime()
        if pid == getattr(self, "_host_failed_pid", 0):
            return
        self._host_failed_pid = pid
        self.window.logs.warning(
            CATEGORY,
            "宿主自动注入课堂防护失败",
            "PID：%s；请确认以管理员身份运行（极域以管理员身份运行时必须），"
            "或到课堂防护页手动重试；详细原因见 Host.log" % (pid or "-"),
        )
        self.window._notify(
            "课堂助手",
            "自动注入学生端失败，请检查权限或重启学生端；详见运行日志",
            "警告",
        )

    def _guard_started(self, result):
        """宿主注入成功并连接监控后刷新界面状态。"""
        if self._quit or self.page is None:
            session = result.get("session")
            if session is not None:
                with suppress(Exception):
                    session.detach()
            return
        pid = int(result.get("pid") or 0)
        flags = int(result.get("flags") or 0)
        session = result.get("session")
        if self._guard is not None and int(self._guard.pid) == pid:
            if session is not None and session is not self._guard:
                with suppress(Exception):
                    session.detach()
            self.page.set_busy(False)
            self._guard_missing_logged = False
            self._guard_pid_timer.start()
            self._sync_remote_timer()
            return
        if session is None and pid > 0:
            if not self._attach_guard_monitor(pid, notify=False):
                self.page.set_busy(False)
                self.window._notify("课堂助手", "连接已注入的课堂防护失败", "错误")
                return
            session = self._guard
        old_sessions = self._guard_sessions
        for item in old_sessions:
            if item is not None and item is not session:
                with suppress(Exception):
                    item.detach()
        self._guard = session
        self._guard_sessions = [session] if session is not None else []
        self._guard_missing_logged = False
        status = result.get("status") or (
            session.status() if session is not None else None
        )
        status = status or {}
        self.page.set_busy(False)
        self._log_guard_hook_failures(status)
        self.page.set_guard_state(True, flags, pid, self._guard_detail(status))
        self._guard_pid_timer.start()
        if not classroom.Native.running():
            self._start_classroom_host()
        self._sync_remote_timer()
        succeeded = getattr(self.window, "_auto_guard_succeeded", None)
        if succeeded is not None:
            succeeded()
        self._host_failed_pid = 0
        self.window.logs.info(
            CATEGORY,
            "已启用课堂防护",
            "学生端进程 %s，策略位 %s，注入路径 %s，%s"
            % (
                pid,
                flags,
                result.get("inject_path") or result.get("inject_mode"),
                self._guard_detail(status) or "状态未知",
            ),
        )
        self.window._notify("课堂助手", "课堂防护已启用", "成功")

    def _guard_failed(self, message, details):
        """防护加载失败：恢复按钮并提示。"""
        if self._quit or self.page is None:
            return
        self._render_guard_state()
        self.page.set_busy(False)
        friendly = message
        if (
            "WinError 5" in message
            or "拒绝访问" in message
            or "宿主未能注入" in message
        ):
            friendly = (
                "课堂防护注入失败：请确认学生端正在运行且本程序有足够权限；"
                "如果极域以管理员身份运行，请先从托盘退出旧实例，"
                "再以管理员身份重新运行本程序。"
            )
        self.window.logs.error(
            CATEGORY, "启用课堂防护失败", "%s\n%s" % (message, details)
        )
        self.window._notify("课堂助手", friendly, "错误")
        # 自动看护开启时主窗口继续按时探测，后续请求仍全部交给宿主执行；
        # 同一 PID 的失败由主窗口按冷却时间节流，不会频繁提示。
        if self.window.advanced.get("auto_guard") and not self._guard:
            failed = getattr(self.window, "_auto_guard_failed", None)
            if failed is not None:
                failed()

    def refresh_guard_policy(self, reload=True):
        """高级配置变化后把扩展位重新下发给已注入的 DLL。

        Args:
            reload: 是否先通知宿主重读设置；调用方已经重读过时传 False。
        """
        if self._guard is None or getattr(self, "_action", None) is not None:
            return
        if reload:
            self._push_guard_policy()
        self._sync_heartbeat_timer()

    def _push_guard_policy(self):
        """让宿主重读 INI、重写策略共享内存并通知注入端刷新。"""
        if self._quit or self.page is None or self._guard is None:
            return
        if not classroom.Native.reload_settings():
            self.window.logs.warning(CATEGORY, "刷新防护策略失败", "宿主未确认重读设置")

    def _sync_remote_timer(self):
        """按当前策略启停远程命令轮询，同时决定心跳看护是否开启。

        上游没有独立“监控”位：只要 AllowAllRunOp 没开，CreateProcess 钩子
        就会评估 BandAllRunOp 或弹确认框，确认框起不来时才落到共享内存。
        """
        monitor = self._guard is not None and not bool(
            self.options.get("allow_run_operations", False)
        )
        self._remote_paused = not monitor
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
        except Exception as error:
            self.window.logs.warning(
                CATEGORY,
                "读取心跳失败",
                "%s\n%s" % (error, traceback.format_exc().rstrip()),
            )
            self._heartbeat_timer.stop()
            return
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
            self.window.logs.warning(
                CATEGORY,
                "读取心跳失败",
                "%s\n%s" % (error, traceback.format_exc().rstrip()),
            )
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
        """心跳停了：只记录诊断信息，由注入端/宿主按上游流程处理失联。"""
        self._heartbeat_timer.stop()
        self._heartbeat_last = None
        self.window.logs.warning(
            CATEGORY,
            "注入端心跳停止",
            "连续 %d 秒没有收到心跳；失联处理由注入端与宿主按上游流程执行"
            % HEARTBEAT_STALE_SECONDS,
        )

    def _ensure_guard_pid_runner(self):
        """懒创建常驻 PID 查询线程，避免每 2 秒新建 QThread。"""
        runner = getattr(self, "_guard_pid_runner", None)
        if runner is None:
            runner = ProbeRunner(
                logs=getattr(self.window, "logs", None), category=CATEGORY
            )
            bridge = ProbeBridge(
                self._guard_pid_job_completed, self._guard_pid_job_failed
            )
            runner.completed.connect(bridge.completed)
            runner.failed.connect(bridge.failed)
            self._guard_pid_runner = runner
            self._guard_pid_bridge = bridge
        return runner

    def _check_guard_pid(self):
        """轮询学生端 PID；变化或退出时只断开本地监控，注入仍由宿主完成。"""
        if (
            self._quit
            or self._guard is None
            or self._action is not None
            or self._guard_pid_probe is not None
        ):
            return
        runner = self._ensure_guard_pid_runner()
        job = ProbeJob("guard_pid", classroom.student_pid)
        self._guard_pid_probe = job
        if not runner.submit(job):
            self._guard_pid_probe = None

    def _guard_pid_job_completed(self, job, pid):
        """常驻线程返回 PID：仍是当前查询时处理并释放句柄。"""
        if job is not self._guard_pid_probe:
            return
        self._guard_pid_checked(pid)
        self._guard_pid_probe_finished(job)

    def _guard_pid_job_failed(self, job, message, details):
        """常驻线程返回异常：仍是当前查询时记录并释放句柄。"""
        if job is not self._guard_pid_probe:
            return
        self._guard_pid_probe_failed(message, details)
        self._guard_pid_probe_finished(job)

    def _guard_pid_probe_finished(self, worker):
        """PID 探测结束：释放引用，允许下一轮。"""
        if self._guard_pid_probe is worker:
            self._guard_pid_probe = None
        if getattr(self.window, "_quit_requested", False):
            QTimer.singleShot(0, self.window.close)

    def _guard_pid_probe_failed(self, message, details=""):
        """PID 探测失败：首次告警，避免每轮探测重复刷屏。"""
        if self._quit or self._guard is None:
            return
        if getattr(self, "_guard_pid_probe_error", False):
            return
        self._guard_pid_probe_error = True
        self.window.logs.warning(
            CATEGORY,
            "学生端进程检查失败",
            "%s；%s" % (message, details) if details else str(message),
        )

    def _detach_guard_monitor(self, message):
        """断开本地监控会话；宿主注入的钩子不在这里卸载。"""
        self._drop_guard_sessions(detach_host=False, status_message=message)

    def _guard_pid_checked(self, pid):
        """PID 探测结果：发现学生端重启/退出时等待宿主重新注入。"""
        if self._quit or self._guard is None or self.page is None:
            return
        self._guard_pid_probe_error = False
        current = int(self._guard.pid)
        new_pid = int(pid or 0)
        if new_pid == current:
            self._guard_missing_logged = False
            return
        if not new_pid:
            if not self._guard_missing_logged:
                self.window.logs.info(
                    CATEGORY,
                    "学生端已退出",
                    "等待宿主检测到新进程后自动注入",
                )
                self._guard_missing_logged = True
            self._detach_guard_monitor("学生端已退出，等待重新运行…")
            return
        self.window.logs.info(
            CATEGORY,
            "学生端已重启，等待宿主重新注入",
            "旧 PID：%d；新 PID：%d" % (current, new_pid),
        )
        self._detach_guard_monitor("学生端已重启，等待宿主自动注入…")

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
        """处理宿主直接发来的通知：黑屏窗口、注入结果与解锁结果。"""
        if self._quit:
            return
        if text == "black":
            # 与上游 MainWindow::OnResolveBlackScreenWindow 的快速提示一致。
            self.window.logs.info(CATEGORY, "已自动关闭极域黑屏窗口")
            self.window._notify(
                "课堂助手",
                "已关闭极域的黑屏窗口，您可以继续自己的工作了",
                "信息",
            )
        elif text.startswith("inject_failed:"):
            pid_text = text.split(":", 1)[1].strip()
            try:
                pid = int(pid_text)
            except ValueError:
                self.window.logs.warning(
                    CATEGORY, "宿主注入失败通知 PID 无效", pid_text
                )
                pid = 0
            self._on_host_inject_failed(pid)
        elif text.startswith("inject_ok:"):
            pid_text = text.split(":", 1)[1].strip()
            try:
                pid = int(pid_text)
            except ValueError:
                self.window.logs.warning(
                    CATEGORY, "宿主注入成功通知 PID 无效", pid_text
                )
                pid = 0
            self._on_host_injected(pid)
        elif text == "unlock_ok":
            self.window.logs.info(CATEGORY, "已解锁被极域锁定的键盘与鼠标")
        elif text == "unlock_failed":
            self.window.logs.warning(
                CATEGORY, "解锁键盘失败", "注入端未找到 LibTDMaster 的解锁导出"
            )
        elif text == "allow_top":
            # 右键菜单首次置顶时宿主会自动打开 AllowGbTop；同步课堂窗口页开关。
            self.options["allow_top"] = True
            self.window.logs.info(CATEGORY, "宿主已开启广播窗口置顶")
            if self.page is not None:
                self.page.window.set_options(self.options)
        else:
            self.window.logs.debug(CATEGORY, "忽略未知宿主通知", str(text)[:200])

    def _ensure_remote_runner(self):
        """懒创建常驻远程命令轮询线程，避免 250ms 原生调用阻塞界面。"""
        runner = getattr(self, "_remote_runner", None)
        if runner is None:
            runner = ProbeRunner(
                logs=getattr(self.window, "logs", None), category=CATEGORY
            )
            bridge = ProbeBridge(self._remote_job_completed, self._remote_job_failed)
            runner.completed.connect(bridge.completed)
            runner.failed.connect(bridge.failed)
            self._remote_runner = runner
            self._remote_bridge = bridge
        return runner

    def _poll_remote(self):
        """在常驻后台线程轮询待确认远程命令，界面线程只处理结果与弹窗。"""
        if (
            self._quit
            or self._guard is None
            or self._remote_dialog_open
            or self._remote_paused
            or self._remote_poll_job is not None
        ):
            return
        sessions = [
            item for item in (self._guard_sessions or [self._guard]) if item is not None
        ]
        if not sessions:
            return
        runner = self._ensure_remote_runner()
        job = ProbeJob("remote", lambda: _poll_remote_sessions(sessions))
        self._remote_poll_job = job
        if not runner.submit(job):
            self._remote_poll_job = None

    def _remote_job_completed(self, job, results):
        """后台轮询返回结果：在界面线程处理自动放行或弹窗。"""
        if job is not self._remote_poll_job:
            return
        self._remote_poll_job = None
        if self._quit:
            QTimer.singleShot(0, self.window.close)
            return
        if self._guard is None or self._remote_paused:
            return
        current = [
            item for item in (self._guard_sessions or [self._guard]) if item is not None
        ]
        for session, requests, error, details in results:
            if session not in current:
                continue
            if error:
                if self._remote_poll_error:
                    self.window.logs.debug(CATEGORY, "读取远程命令请求持续失败", error)
                else:
                    self.window.logs.warning(
                        CATEGORY,
                        "读取远程命令请求失败",
                        "%s\n%s" % (error, details),
                    )
                    self._remote_poll_error = True
                continue
            self._remote_poll_error = False
            for request in requests:
                if self._remote_allow_all:
                    try:
                        session.resolve_remote(request.index, True, request.generation)
                        self._remote_resolve_error = False
                    except Exception as resolve_error:
                        if self._remote_resolve_error:
                            self.window.logs.debug(
                                CATEGORY,
                                "自动放行远程命令持续失败",
                                str(resolve_error),
                            )
                        else:
                            self.window.logs.warning(
                                CATEGORY,
                                "自动放行远程命令失败",
                                "%s\n%s"
                                % (resolve_error, traceback.format_exc().rstrip()),
                            )
                            self._remote_resolve_error = True
                        continue
                    self.window.logs.info(
                        CATEGORY,
                        "远程命令已按“全部允许”自动放行",
                        "PID：%s；命令长度：%d"
                        % (
                            getattr(request, "process_id", "未知"),
                            len(request.command),
                        ),
                    )
                    continue
                self._show_remote_dialog(request, session)
                return

    def _remote_job_failed(self, job, message, details):
        """后台轮询线程异常：记录一次失败并允许下一轮重试。"""
        if job is not self._remote_poll_job:
            return
        self._remote_poll_job = None
        if self._quit:
            QTimer.singleShot(0, self.window.close)
            return
        if self._guard is None or self._remote_paused:
            return
        if self._remote_poll_error:
            self.window.logs.debug(CATEGORY, "读取远程命令请求持续失败", message)
        else:
            self.window.logs.warning(
                CATEGORY,
                "读取远程命令请求失败",
                "%s\n%s" % (message, details),
            )
            self._remote_poll_error = True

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
            allow_all = CheckBox("本次运行期间全部允许", dialog)
            apply_text_color(allow_all, "primary")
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
                "PID：%s；命令长度：%d"
                % (getattr(request, "process_id", "未知"), len(request.command)),
            )
        except Exception as error:
            self.window.logs.error(
                CATEGORY,
                "处理远程命令请求失败",
                "%s\n%s" % (error, traceback.format_exc().rstrip()),
            )
            if session is not None:
                with suppress(Exception):
                    session.resolve_remote(request.index, False, request.generation)
        finally:
            self._remote_dialog_open = False

    def _unload_host_guard(self):
        """请求宿主卸载课堂防护；没有宿主运行时视为无需卸载。"""
        if not classroom.Native.running():
            return True
        if classroom.Native.unload_virus():
            return True
        self.window.logs.warning(
            CATEGORY, "停止课堂防护失败", "宿主未确认卸载，详情见 Host.log"
        )
        return False

    def detach_guard(self):
        """只卸掉注入的课堂防护，保留学生端进程（退出前的“分离极域”）。"""
        try:
            if not self._unload_host_guard():
                return False
            self._drop_guard_sessions(detach_host=True)
        except Exception as error:
            self.window.logs.warning(CATEGORY, "分离极域失败", str(error))
            return False
        return True

    def stop_guard(self, blocking=False):
        """停止课堂防护；卸载由宿主完成，Python 只释放监控句柄。"""
        if self._guard is None or self._action is not None or self.page is None:
            return
        if self._blocked_by_other_action("停止课堂防护"):
            return
        sessions = self._guard_sessions or (
            [self._guard] if self._guard is not None else []
        )
        if blocking:
            try:
                self._unload_host_guard()
                self._drop_guard_sessions(detach_host=True)
            except Exception as error:
                self.window.logs.error(
                    CATEGORY,
                    "停止课堂防护失败",
                    "%s\n%s" % (error, traceback.format_exc().rstrip()),
                )
                self._drop_guard_sessions(detach_host=True)
            return
        # 非阻塞停止：会话状态等动作线程真正完成后再清，失败时页面仍显示
        # 防护存在，不会出现“显示已停止但实际还在跑”。
        self._guard_pid_timer.stop()
        self._heartbeat_timer.stop()
        self._remote_timer.stop()
        cancel_event = threading.Event()
        self._guard_cancel = cancel_event
        started = self._run_action(
            TaskWorker(
                _guard_stop_task,
                sessions,
                cancel_event=cancel_event,
                logs=self.window.logs,
                category=CATEGORY,
            ),
            cancellable=True,
        )
        if not started:
            if self._guard_cancel is cancel_event:
                self._guard_cancel = None
            if not self._quit and self._guard is not None:
                self._guard_pid_timer.start()
                self._sync_remote_timer()

    def pause_guard_monitoring(self):
        """调试命令操作会话期间暂停界面定时器，避免并发访问原生句柄。"""
        self._remote_paused = True
        self._guard_pid_timer.stop()
        self._remote_timer.stop()
        self._heartbeat_timer.stop()

    def resume_guard_monitoring(self):
        """调试命令结束后恢复监控；会话已被调试命令清理时保持停止。"""
        if self._quit or self._guard is None:
            return
        self._guard_pid_timer.start()
        self._sync_remote_timer()

    def debug_guard_sessions(self):
        """返回当前防护会话，供调试页执行 ss/ckend/uj。"""
        sessions = self._guard_sessions or ([self._guard] if self._guard else [])
        return [item for item in sessions if item is not None]

    def debug_clear_guard(self):
        """调试命令结束防护后清掉窗口侧的监控状态与宿主受控登记。"""
        self._drop_guard_sessions(detach_host=True)

    # ---- 密码 -------------------------------------------------------------

    def read_password(self):
        """后台读取注册表里的极域解锁密码。"""
        if self._quit or self._password_probe is not None or self._action is not None:
            return
        if self.page is None:
            return
        if self._debug_busy():
            self.window.logs.warning(CATEGORY, "调试命令正在执行，读取解锁密码未执行")
            self.window._notify("课堂助手", "调试命令正在执行，请稍后再试", "警告")
            return
        force = self.page.force_knock
        worker = ProbeWorker(
            partial(classroom.read_password, force, data_dir=self.window.data_dir),
            logs=self.window.logs,
            category=CATEGORY,
        )
        started = self._start_worker(
            worker,
            attr="_password_probe",
            completed=self._password_done,
            failed=self._password_failed,
            finished=self._password_finished,
            object_name="classroom-password",
        )
        if not started:
            self.window.logs.error(
                CATEGORY,
                "读取解锁密码线程未能启动",
                "线程类：%s" % type(worker).__name__,
            )
            self.window._notify("课堂助手", "后台线程未能创建，密码未读取", "错误")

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
            if self.page is not None:
                self.page.set_options(self.options)
            return
        name = OPTION_NAMES.get(key)
        if name:
            self.options[name] = value
        if (
            key
            in (
                SETTINGS_GUARD_FLAGS,
                SETTINGS_HIDE_CONTROL_WINDOW,
                SETTINGS_ALLOW_RUN,
                SETTINGS_BAND_ALL_RUN,
            )
            and (self._guard is not None)
            and getattr(self, "_action", None) is None
        ):
            # classroom.save_option 已通知宿主重读设置并重写策略共享内存，
            # 这里不再重复推送，只同步依赖这些键的界面状态与计时器。
            if key in (SETTINGS_GUARD_FLAGS, SETTINGS_ALLOW_RUN, SETTINGS_BAND_ALL_RUN):
                self._sync_remote_timer()
            if key == SETTINGS_GUARD_FLAGS and self.page is not None:
                flags = int(self.options.get("guard_flags") or 0)
                self.page.set_guard_state(True, flags)
