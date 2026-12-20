# SPDX-License-Identifier: GPL-3.0-or-later
"""主窗口组合根：页面接线、Qt 事件与跨功能退出协调。"""

import contextlib
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from PySide6.QtCore import (
    QEvent,
    Qt,
    QTimer,
    Signal,
    Slot,
)
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QSystemTrayIcon
from qfluentwidgets import (
    FluentWindow,
    PrimaryPushButton,
    PushButton,
)

from NeoJiYuTrainer.Features.Classroom import Native as classroom_native
from NeoJiYuTrainer.Features.Classroom.Data import DEFAULT_GUARD_FLAGS
from NeoJiYuTrainer.Features.Classroom.Service import load_options, student_pid
from NeoJiYuTrainer.Features.Logs.Data import (
    DEFAULT_LOG_LEVEL,
    LOG_LEVELS,
    normalize_log_level,
)
from NeoJiYuTrainer.Features.Settings.Data import (
    AUTO_FORCE_KILL_SETTINGS_KEY,
    AUTO_GUARD_SETTINGS_KEY,
    CLOSE_BEHAVIOR_QUIT,
    CLOSE_BEHAVIOR_TRAY,
    DEFAULT_CLOSE_BEHAVIOR,
    DEFAULT_HOTKEY_FAKE_FULL,
    DEFAULT_HOTKEY_SHOW_HIDE,
    DEFAULT_THEME_ACCENT,
    DEFAULT_WINDOW_MATERIAL,
    DISABLE_DRIVER_SETTINGS_KEY,
    DISABLE_WATCHDOG_SETTINGS_KEY,
    HOTKEY_FAKE_FULL_SETTINGS_KEY,
    HOTKEY_SHOW_HIDE_SETTINGS_KEY,
    INJECT_MASTER_HELPER_SETTINGS_KEY,
    INJECT_MODE_SETTINGS_KEY,
    INJECT_PROC_HELPER_SETTINGS_KEY,
    LOG_LEVEL_SETTINGS_KEY,
    MATERIAL_SOLID,
    SELF_PROTECT_SETTINGS_KEY,
    SHOW_TRAY_ICON_SETTINGS_KEY,
    TOP_MOST_SETTINGS_KEY,
)
from NeoJiYuTrainer.Features.Settings.Service import (
    advanced_options,
    portable_settings,
)
from NeoJiYuTrainer.Shared import Crash
from NeoJiYuTrainer.Shared.Paths import (
    clear_data_dir,
    portable_data_dir,
    portable_log_path,
)
from NeoJiYuTrainer.System.Windows.DriverLoader import (
    DriverSession,
    driver_policy_note,
    kernel_kill,
)
from NeoJiYuTrainer.System.Windows.Hotkey import parse_hotkey
from NeoJiYuTrainer.System.Windows.Process import Relaunch
from NeoJiYuTrainer.System.Windows.Process.Privileges import is_admin
from NeoJiYuTrainerUI.Features.About.Page import AboutPage
from NeoJiYuTrainerUI.Features.Classroom.Page import (
    ClassroomGuardPage,
    ClassroomPasswordPage,
    ClassroomViews,
    ClassroomWindowConfigPage,
)
from NeoJiYuTrainerUI.Features.Classroom.Service import ClassroomService
from NeoJiYuTrainerUI.Features.Command.Page import CommandPage
from NeoJiYuTrainerUI.Features.Debug.Page import DebugPage
from NeoJiYuTrainerUI.Features.Debug.Service import DebugGuiService
from NeoJiYuTrainerUI.Features.Device.Page import DevicePage
from NeoJiYuTrainerUI.Features.Files.Page import FilePage
from NeoJiYuTrainerUI.Features.Files.Service import FileService
from NeoJiYuTrainerUI.Features.Home.Page import HomePage
from NeoJiYuTrainerUI.Features.Logs.Data import LogStore
from NeoJiYuTrainerUI.Features.Logs.Page import LogPage
from NeoJiYuTrainerUI.Features.Logs.Service import LogService
from NeoJiYuTrainerUI.Features.Message.Page import MessagePage
from NeoJiYuTrainerUI.Features.Message.Service import MessageService
from NeoJiYuTrainerUI.Features.Names.Data import DeviceAliasStore
from NeoJiYuTrainerUI.Features.Names.Page import AliasPage
from NeoJiYuTrainerUI.Features.Scan.Page import ScanPage
from NeoJiYuTrainerUI.Features.Scan.Service import ScanService
from NeoJiYuTrainerUI.Features.Settings.Page import SettingsPage
from NeoJiYuTrainerUI.Features.Shell.Page import ShellPage
from NeoJiYuTrainerUI.Features.Student.Page import StudentProcessPage
from NeoJiYuTrainerUI.Features.Student.Service import StudentService
from NeoJiYuTrainerUI.Gui.Data import ConnectionState
from NeoJiYuTrainerUI.Gui.Hotkey import HotkeyManager
from NeoJiYuTrainerUI.Gui.Menu.Service import NavigationService
from NeoJiYuTrainerUI.Gui.Resources import app_icon
from NeoJiYuTrainerUI.Gui.Service import GuiService
from NeoJiYuTrainerUI.Gui.Theme import window_background
from NeoJiYuTrainerUI.Gui.Widgets.Page import TabbedPage
from NeoJiYuTrainerUI.Gui.Window.Data import (
    APP_NAME,
    AUTO_GUARD_INTERVAL,
    AUTO_GUARD_MAX_RETRIES,
    AUTO_GUARD_RETRY_SECONDS,
    CAPTION_BUTTON_MARGIN,
    STUDENT_POLL_INTERVAL,
    TAB_GROUPS,
    WINDOW_DEFAULT_HEIGHT,
    WINDOW_DEFAULT_WIDTH,
    WINDOW_MIN_HEIGHT,
    WINDOW_MIN_WIDTH,
)
from NeoJiYuTrainerUI.Gui.Window.Service import WindowService
from NeoJiYuTrainerUI.Gui.Window.Tray import TrayService
from NeoJiYuTrainerUI.Gui.Workers.Service import TaskService
from NeoJiYuTrainerUI.Gui.Workers.Tasks import ProbeWorker, TaskWorker

# 高级配置项到设置键的映射，界面只传短名。
_ADVANCED_KEYS = {
    "disable_driver": DISABLE_DRIVER_SETTINGS_KEY,
    "self_protect": SELF_PROTECT_SETTINGS_KEY,
    "auto_force_kill": AUTO_FORCE_KILL_SETTINGS_KEY,
    "show_tray_icon": SHOW_TRAY_ICON_SETTINGS_KEY,
    "disable_watchdog": DISABLE_WATCHDOG_SETTINGS_KEY,
    "inject_master_helper": INJECT_MASTER_HELPER_SETTINGS_KEY,
    "inject_proc_helper": INJECT_PROC_HELPER_SETTINGS_KEY,
    "inject_mode": INJECT_MODE_SETTINGS_KEY,
    "top_most": TOP_MOST_SETTINGS_KEY,
    "auto_guard": AUTO_GUARD_SETTINGS_KEY,
}


def _self_protect_task(driver_path, pid, report=None):
    """后台任务：安装驱动并保护当前进程，成功后返回会话对象。"""
    session = DriverSession(driver_path)
    try:
        session.install()
        session.open()
        session.protect(int(pid))
    except Exception:
        # 安装到一半失败时清掉半初始化的服务与设备句柄，避免之后
        # “卸载软件”因为 session 为空而漏掉残留。
        with contextlib.suppress(OSError):
            session.close()
            session.uninstall()
        raise
    return session


def _driver_stop_task(session, pid, report=None):
    """后台任务：停止并卸载驱动服务；有会话时先解除自保护。"""
    if session is not None:
        with contextlib.suppress(OSError):
            session.unprotect(int(pid))
        session.close()
        session.uninstall()
    else:
        DriverSession().uninstall()
    return None


def _driver_kill_task(pid, report=None):
    """后台任务：通过内核驱动强杀指定进程。"""
    if not kernel_kill(int(pid)):
        raise OSError("驱动未加载或进程仍在运行")
    return int(pid)


class MainWindow(FluentWindow):
    """主窗口：持有连接状态、日志与全部页面，并串行调度后台任务。

    Attributes:
        connection_state: 目标、端口、轮数与设备备注等共享状态。
        logs: 运行日志存储，同时写入界面与日志文件。
        pages: 页面名到页面实例的映射，键与 ``CATEGORIES`` 保持一致。
        thread: 正在运行的后台线程，空闲时为 None。
        _task_queue: 排队等待执行的任务，元素为 (kind, worker, finished, failed)。
    """

    # 退出清理完成后显式请求结束事件循环：从托盘退出时窗口已隐藏，
    # Qt 的“最后一个窗口关闭”不会触发，只靠关闭窗口会让进程一直空转。
    quitRequested = Signal()

    def __init__(self, alias_store=None, data_dir=None, enable_tray=True):
        super().__init__()
        self._task_service = TaskService(self)
        self._student_service = StudentService(self)
        self._tray_service = TrayService(self)
        self._window_service = WindowService(self)
        self._navigation_service = NavigationService(self)
        self._file_service = FileService(self)
        self._message_service = MessageService(self)
        self._log_service = LogService(self)
        self._scan_service = ScanService(self)
        self._gui_service = GuiService(self)
        self._debug_service = DebugGuiService(self)
        self.data_dir = (
            Path(data_dir).resolve() if data_dir is not None else portable_data_dir()
        )
        self.settings = portable_settings(self.data_dir)
        if alias_store is None:
            alias_store = DeviceAliasStore(settings=self.settings)
        self.thread = None
        self.worker = None
        self._task_queue = []
        self.active_cancel = None
        self.active_kind = ""
        self.active_started_at = None
        self.close_after_task = False
        # 高级配置决定驱动、托盘、置顶与看门狗行为，启动时一次性读出来。
        self.advanced = advanced_options(self.data_dir)
        self.enable_tray = bool(enable_tray) and bool(self.advanced["show_tray_icon"])
        self.close_behavior = self._load_close_behavior()
        if not self.enable_tray:
            self.close_behavior = CLOSE_BEHAVIOR_QUIT
        self._settings_error = getattr(self, "_close_behavior_error", "")
        # 配置文件整体读取失败时也要提示一次；与关闭行为错误合并，避免互相覆盖。
        if self.settings.message:
            parts = [
                item for item in (self._settings_error, self.settings.message) if item
            ]
            self._settings_error = "；".join(parts)
        self.first_close_prompt_shown = self._load_first_close_prompt_shown()
        self._quit_requested = False
        self._quit_finished = False
        # 由崩溃重启流程置位：退出后不再按“意外退出”再拉起一次。
        self._relaunching = False
        # 已确认卸载：删除 EXE 的批处理已排定，退出过程不再提供取消入口。
        self._uninstalling = False
        self._uninstall_pending = False
        self._navigation_closed = False
        self._navigation_refresh_timer = QTimer(self)
        self._navigation_refresh_timer.setSingleShot(True)
        self._navigation_refresh_timer.timeout.connect(self._refresh_navigation)
        self._task_dispatch_timer = QTimer(self)
        self._task_dispatch_timer.setSingleShot(True)
        self._task_dispatch_timer.timeout.connect(self._dispatch_after_task)
        # 学生端可能被课堂软件自己拉起或结束，页面可见时按节奏轮询状态。
        self._studentproc_timer = QTimer(self)
        self._studentproc_timer.setInterval(STUDENT_POLL_INTERVAL)
        self._studentproc_timer.timeout.connect(self._poll_student_processes)
        # 上游的“启用控制器”默认勾选：学生端没起来时按两秒重试，起来就接管。
        self._auto_guard_timer = QTimer(self)
        self._auto_guard_timer.setInterval(AUTO_GUARD_INTERVAL)
        self._auto_guard_timer.timeout.connect(self._auto_guard_tick)
        self._auto_guard_probe = None
        # 自动启用防护失败时记录失效目标与冷却时间；同一 PID 冷却期内不再
        # 重复注入，切换到新学生端 PID 后立即重试。
        self._auto_guard_pending_pid = 0
        self._auto_guard_failed_pid = 0
        self._auto_guard_retry_at = 0.0
        self._auto_guard_retry_count = 0
        # 进程枚举会拉起子进程，只在后台线程里跑，界面线程只取结果。
        self._student_probe_thread = None
        self._student_probe_queued = None
        self._first_close_dialog_open = False
        # 退出三分支的选择只问一次：取消后再次关闭时重新询问。
        self._exit_student_choice = None
        # 受控时先问三选一；后台工作都空闲时在本次关闭里立即执行，否则等
        # 这些工作收尾、重新走关闭流程时再执行，避免半清理状态。
        self._pending_exit_student_action = None
        # 选择“重启极域退出”时先结束旧学生端，待课堂宿主停掉后再启动新进程，
        # 避免宿主在退出过程中又把防护注入到刚启动的学生端。
        self._restart_student_after_exit = False
        self._poll_errors = set()
        self.tray_icon = None
        self.tray_menu = None
        self.connection_state = ConnectionState(alias_store, parent=self)
        self.alias_store = self.connection_state.aliases
        self.alias_store.changed.connect(self._aliases_changed)
        log_level_error = ""
        saved_level = self.settings.value(LOG_LEVEL_SETTINGS_KEY, None)
        try:
            log_level = (
                None if saved_level is None else normalize_log_level(saved_level)
            )
        except ValueError as error:
            log_level = None
            log_level_error = "日志等级配置无效，使用默认等级：%s" % error
        if log_level is not None and log_level not in LOG_LEVELS:
            # 正常版设置文件里如果残留 DEBUG，按界面可选等级回落，不恢复低等级日志。
            log_level_error = (
                "日志等级配置不在当前版本可选范围内，已回落到默认等级：%s" % log_level
            )
            log_level = None
        self.logs = LogStore(
            self,
            log_path=portable_log_path(self.data_dir),
            minimum_level=log_level,
        )
        self.logs.storageError.connect(self._log_storage_changed)
        self._configure_file_logging()
        if log_level_error:
            self.logs.warning("设置", log_level_error)
        self.setWindowTitle(APP_NAME)
        # 组件库把三个窗口按钮顶对齐在 48 像素标题栏里，补上等分留白才居中。
        self.titleBar.buttonLayout.setContentsMargins(
            0, CAPTION_BUTTON_MARGIN, 0, CAPTION_BUTTON_MARGIN
        )
        self.setWindowIcon(app_icon())
        self._setup_tray()
        self.window_material = self._load_window_material()
        self.apply_window_material(self.window_material)
        self.theme_accent = self._load_theme_accent()
        self.system_accent_color = QColor()
        # 页面按最终主题色创建，建好后不必再整页重绘一次。
        self._window_service.prepare_theme_accent(self.theme_accent)
        self.setMinimumSize(WINDOW_MIN_WIDTH, WINDOW_MIN_HEIGHT)
        self.resize(WINDOW_DEFAULT_WIDTH, WINDOW_DEFAULT_HEIGHT)
        self._restore_window_geometry()
        self.stackedWidget.setAnimationEnabled(False)
        self._classroom_service = ClassroomService(self)
        self.show_hide_hotkey = self._load_hotkey(
            HOTKEY_SHOW_HIDE_SETTINGS_KEY, DEFAULT_HOTKEY_SHOW_HIDE
        )
        self.fake_full_hotkey = self._load_hotkey(
            HOTKEY_FAKE_FULL_SETTINGS_KEY, DEFAULT_HOTKEY_FAKE_FULL
        )
        self._hotkeys = HotkeyManager(self)
        self._driver_session = None
        self._driver_worker = None
        if self.advanced["top_most"]:
            self.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        self.pages = {
            "home": HomePage(self),
            "message": MessagePage(self.connection_state, self),
            "shell": ShellPage(self.connection_state, self.logs, self),
            "command": CommandPage(self.connection_state, self),
            "device": DevicePage(self.connection_state, self),
            "file": FilePage(self.connection_state, self),
            "scan": ScanPage(self),
            "aliases": AliasPage(self.connection_state, self, logs=self.logs),
            "classroomguard": ClassroomGuardPage(self),
            "classroomwindow": ClassroomWindowConfigPage(self),
            "classroompassword": ClassroomPasswordPage(self),
            "studentproc": StudentProcessPage(self),
            "logs": LogPage(self.logs, self),
            "debug": DebugPage(self),
            "settings": SettingsPage(
                self.logs,
                self.close_behavior,
                self.window_material,
                self.theme_accent,
                self.show_hide_hotkey,
                self.fake_full_hotkey,
                self.advanced,
                self,
            ),
            "about": AboutPage(self),
        }
        tray_supported = QSystemTrayIcon.isSystemTrayAvailable()
        self.pages["settings"].set_tray_available(
            self.enable_tray and tray_supported, tray_supported
        )
        # 组内页面收进导航容器，侧边栏只保留一级入口。
        for host_key, _icon, title, children in TAB_GROUPS:
            host = TabbedPage(host_key, title, self)
            for child_key, child_icon, child_title in children:
                host.add_tab(self.pages[child_key], child_title, child_icon)
            self.pages[host_key] = host
        self._classroom_service.attach(
            ClassroomViews(
                self.pages["classroomguard"],
                self.pages["classroomwindow"],
                self.pages["classroompassword"],
            )
        )
        # 网络页都带目标输入区与底栏，忙碌状态由主窗口统一开关。
        self.network_pages = [
            self.pages[key] for key in ("message", "command", "device")
        ]
        self.task_pages = [
            *self.network_pages,
            self.pages["file"],
        ]
        self._build_navigation()
        self._connect_actions()
        self._register_hotkeys()
        self._tune_scroll_bars()
        self.logs.info(
            "应用",
            "界面已就绪",
            details="数据目录：%s；关闭行为：%s；运行等级：%s；Python：%s；日志格式：规范文本"
            % (
                self.data_dir,
                self.close_behavior,
                self.logs.minimum_level,
                sys.version.split()[0],
            ),
        )
        if self.logs.storage_error:
            self.logs.warning("运行日志", self.logs.storage_error)
            self._notify("运行日志", self.logs.storage_error, "警告")
        if self._settings_error:
            self.logs.warning("设置", self._settings_error)
        self._start_auto_guard()

    @Slot(str)
    def _log_storage_changed(self, message):
        """运行日志写盘异常或恢复时提示并记录状态变化。"""
        if message:
            self.logs.warning("运行日志", "运行日志文件写入异常", message)
            self._notify("运行日志", message, "警告")
        else:
            self.logs.info("运行日志", "运行日志文件写入已恢复")

    def _poll_failed(self, key, category, message, details=""):
        """轮询失败按状态转换记录：首次 WARNING 带堆栈，重复失败降为 DEBUG。"""
        if key in self._poll_errors:
            self.logs.debug(category, message + "（持续失败）", details)
            return
        self._poll_errors.add(key)
        self.logs.warning(category, message, details)

    def _poll_ok(self, key, category, message, details=""):
        if key in self._poll_errors:
            self._poll_errors.discard(key)
            self.logs.info(category, message, details)

    def start_background_tasks(self):
        """遮罩显示后再安装驱动自保护。

        ``_start_self_protect`` 会连续调用 ``sc.exe`` 与 ``CiTool.exe``；
        即使子进程已经用 ``CREATE_NO_WINDOW``，也不该让它抢在启动遮罩前面
        执行，否则用户会先看到主窗口空壳或一串短暂的系统窗口。
        """
        self._start_self_protect()

    def _start_auto_guard(self):
        """按高级配置决定是否自动接管学生端；开关关掉时什么也不做。"""
        if not self.advanced.get("auto_guard"):
            return
        # 手动重新打开自动看护或启动时，允许立即检查一次，不沿用上次冷却。
        self._auto_guard_failed_pid = 0
        self._auto_guard_retry_at = 0.0
        self._auto_guard_retry_count = 0
        self._auto_guard_timer.start()
        self._auto_guard_tick()

    def _auto_guard_tick(self):
        """学生端出现就启用课堂防护，已启用或开关关闭后停止轮询。

        进程枚举放到 ProbeWorker，避免每 2 秒在主线程同步扫描一遍进程表。
        """
        if not self.advanced.get("auto_guard"):
            self._auto_guard_timer.stop()
            return
        if self._classroom_service.guard_active:
            self._auto_guard_timer.stop()
            return
        if self._classroom_service.busy():
            return
        if self._auto_guard_probe is not None:
            return
        worker = ProbeWorker(student_pid, logs=self.logs, category="课堂助手")
        worker.setObjectName("auto-guard-probe")
        worker.completed.connect(self._auto_guard_probe_done)
        worker.failed.connect(self._auto_guard_probe_failed)
        worker.finished.connect(lambda w=worker: self._auto_guard_probe_finished(w))
        self._auto_guard_probe = worker
        worker.start()

    def _auto_guard_probe_failed(self, message, details=""):
        self._poll_failed(
            "auto-guard",
            "课堂助手",
            "自动防护状态查询失败",
            "%s\n%s" % (message, details),
        )

    def _auto_guard_probe_done(self, pid):
        """后台枚举结束：确实有学生端时才启用防护。"""
        self._poll_ok("auto-guard", "课堂助手", "自动防护状态查询已恢复")
        if self._quit_requested or not pid or self._classroom_service.guard_active:
            return
        if not self.advanced.get("auto_guard"):
            self._auto_guard_timer.stop()
            return
        pid = int(pid)
        # 同一学生端刚失败过时不立即重试；保留定时器继续探测新 PID，
        # 冷却结束后再对同一 PID 重试。
        if (
            pid == self._auto_guard_failed_pid
            and time.monotonic() < self._auto_guard_retry_at
        ):
            return
        if pid != self._auto_guard_failed_pid:
            self._auto_guard_retry_count = 0
        self._auto_guard_timer.stop()
        self._auto_guard_pending_pid = pid
        saved = self._classroom_service.options.get("guard_flags")
        flags = DEFAULT_GUARD_FLAGS if saved is None else int(saved)
        self.logs.info(
            "课堂助手",
            "启动时自动启用课堂防护",
            details="拦截策略：%d" % flags,
        )
        self._classroom_service.apply_guard(flags)

    def _auto_guard_failed(self):
        """自动启用防护失败：进入冷却并保持定时器，继续等待学生端重启。"""
        if not self.advanced.get("auto_guard"):
            self._auto_guard_timer.stop()
            return
        self._auto_guard_retry_count += 1
        if self._auto_guard_retry_count > AUTO_GUARD_MAX_RETRIES:
            self._auto_guard_timer.stop()
            self.logs.warning(
                "课堂助手",
                "自动启用课堂防护连续失败，停止自动重试",
                "可在课堂防护页手动重试，或重启学生端；详情见运行日志与 Host.log",
            )
            return
        self._auto_guard_failed_pid = int(self._auto_guard_pending_pid or 0)
        self._auto_guard_retry_at = time.monotonic() + AUTO_GUARD_RETRY_SECONDS
        self._auto_guard_timer.start()

    def _auto_guard_succeeded(self):
        """防护会话建立成功时清空失败冷却记录。"""
        self._auto_guard_pending_pid = 0
        self._auto_guard_failed_pid = 0
        self._auto_guard_retry_at = 0.0
        self._auto_guard_retry_count = 0

    def _auto_guard_probe_finished(self, worker):
        """释放探针线程；下一次定时器拍点会重新检查。"""
        if self._auto_guard_probe is worker:
            self._auto_guard_probe = None
        # 不在 finished 里立即销毁线程对象：completed 信号可能仍在事件队列里。
        QTimer.singleShot(0, worker.deleteLater)
        if self._quit_requested:
            QTimer.singleShot(0, self.close)

    def _load_close_behavior(self):
        return self._window_service._load_close_behavior()

    def _load_hotkey(self, key, default):
        """读取热键配置，空串表示用户主动禁用。"""
        value = self.settings.value(key, default)
        return str(value) if value is not None else default

    def _register_hotkeys(self):
        """重新注册两个全局热键；失败只记日志，不阻塞启动。"""
        self._hotkeys.unregister_all()
        self._hotkeys.install()
        failed = []
        if self.show_hide_hotkey and not self._hotkeys.register(
            self.show_hide_hotkey, self._toggle_window_visibility
        ):
            failed.append(self.show_hide_hotkey)
        if self.fake_full_hotkey and not self._hotkeys.register(
            self.fake_full_hotkey, self._toggle_fake_full
        ):
            failed.append(self.fake_full_hotkey)
        if failed:
            self.logs.warning("热键", "注册失败：" + "、".join(failed))
            # 崩溃重启时旧实例可能还没完全退出，热键会短暂被占用；隔两秒再试，
            # 最多重试两次，避免和用户主动设置的冲突无限重试。
            if getattr(self, "_hotkey_retry_count", 0) < 2:
                self._hotkey_retry_count = getattr(self, "_hotkey_retry_count", 0) + 1
                self.logs.debug(
                    "热键",
                    "稍后重试注册",
                    "第 %d 次；失败项：%s"
                    % (self._hotkey_retry_count, "、".join(failed)),
                )
                QTimer.singleShot(2000, self._register_hotkeys)
        else:
            self._hotkey_retry_count = 0

    def _toggle_window_visibility(self):
        """全局热键：显示或隐藏主窗口。"""
        if self.isVisible() and not self.isMinimized():
            self._hide_to_tray()
        else:
            self.show_from_tray()

    def _toggle_fake_full(self):
        """全局热键：切换课堂假全屏。"""
        self._classroom_service.toggle_fake_full()

    def _set_hotkey(self, kind, text):
        """保存并立即应用热键设置；写入失败时回滚界面与内存热键。"""
        text = str(text or "").strip()
        if kind == "show_hide":
            previous = self.show_hide_hotkey
            setting_key = HOTKEY_SHOW_HIDE_SETTINGS_KEY
        elif kind == "fake_full":
            previous = self.fake_full_hotkey
            setting_key = HOTKEY_FAKE_FULL_SETTINGS_KEY
        else:
            return
        if text == previous:
            return
        if text and parse_hotkey(text) is None:
            self.logs.warning("设置", "快捷键格式无效", "%s = %s" % (kind, text))
            self._notify(
                "快捷键格式无效", "请使用 Ctrl+Alt+字母 等格式，留空可禁用", "警告"
            )
            self.pages["settings"].set_hotkeys(
                self.show_hide_hotkey, self.fake_full_hotkey
            )
            return
        if kind == "show_hide":
            self.show_hide_hotkey = text
        else:
            self.fake_full_hotkey = text
        self.settings.set_value(setting_key, text)
        self.settings.sync()
        if self.settings.status() != 0:
            self.logs.warning(
                "设置",
                "快捷键保存失败",
                "设置文件：%s；原因：%s"
                % (self.settings.file_name(), self.settings.message or "写入失败"),
            )
            self._notify(
                "设置保存失败", self.settings.message or "无法写入设置文件", "错误"
            )
            if kind == "show_hide":
                self.show_hide_hotkey = previous
            else:
                self.fake_full_hotkey = previous
            self.settings.set_value(setting_key, previous)
            self.pages["settings"].set_hotkeys(
                self.show_hide_hotkey, self.fake_full_hotkey
            )
            return
        self.logs.info("设置", "快捷键已保存", "%s = %s" % (kind, text or "禁用"))
        self._register_hotkeys()
        self.pages["settings"].set_hotkeys(self.show_hide_hotkey, self.fake_full_hotkey)

    def _apply_tray_setting(self, enabled):
        """运行中切换系统托盘图标，并同步关闭行为与开关可用性。"""
        tray_supported = QSystemTrayIcon.isSystemTrayAvailable()
        self.enable_tray = bool(enabled)
        if self.enable_tray:
            if self.tray_icon is None:
                self._setup_tray()
            # _setup_tray 在系统托盘不可用时会自行把 enable_tray 改回 False，
            # 这里按最终状态同步，避免开关又能保存一个不生效的托盘模式。
            self.pages["settings"].set_tray_available(
                self.enable_tray and tray_supported, tray_supported
            )
            if not self.enable_tray:
                self.close_behavior = CLOSE_BEHAVIOR_QUIT
                self.pages["settings"].set_close_behavior(CLOSE_BEHAVIOR_QUIT)
            return
        self._remove_tray()
        self.close_behavior = CLOSE_BEHAVIOR_QUIT
        self.pages["settings"].set_close_behavior(CLOSE_BEHAVIOR_QUIT)
        self.pages["settings"].set_tray_available(False, tray_supported)

    def _driver_action(self, action, pid=0):
        """处理设置页的内核驱动操作；sc.exe 与 IOCTL 放到后台线程执行。"""
        if self._driver_worker is not None:
            self.logs.warning("驱动", "驱动操作被忽略", "已有驱动操作正在执行")
            self._notify("驱动操作进行中", "请等待当前驱动操作结束", "警告")
            return
        if action == "start":
            if self._driver_session is not None:
                self.logs.info("驱动", "驱动已启用，跳过重复安装")
                self.pages["settings"].set_driver_status(
                    "驱动已启用，无需重复安装", True
                )
                return
            if not os.path.exists(str(self._driver_path())):
                message = "驱动文件不存在，请先构建原生组件"
                self.logs.error("驱动", "操作失败", message)
                self._notify("驱动操作失败", message, "错误")
                return
            worker = TaskWorker(
                _self_protect_task,
                str(self._driver_path()),
                os.getpid(),
                logs=self.logs,
                category="驱动",
            )
            worker.completed.connect(
                lambda result: self._driver_action_done("start", result)
            )
        elif action == "stop":
            session = self._driver_session
            self._driver_session = None
            worker = TaskWorker(
                _driver_stop_task,
                session,
                os.getpid(),
                logs=self.logs,
                category="驱动",
            )
            worker.completed.connect(
                lambda _result: self._driver_action_done("stop", None)
            )
        elif action == "kill" and pid > 0:
            worker = TaskWorker(
                _driver_kill_task, int(pid), logs=self.logs, category="驱动"
            )
            worker.completed.connect(
                lambda result: self._driver_action_done("kill", result)
            )
        else:
            return
        worker.setObjectName("driver-action")
        worker.failed.connect(self._driver_action_failed)
        worker.finished.connect(lambda item=worker: self._self_protect_finished(item))
        worker.finished.connect(worker.deleteLater)
        self._driver_worker = worker
        worker.start()

    def _driver_action_done(self, action, result):
        """后台驱动操作成功：更新会话引用与设置页状态。"""
        if self._quit_requested:
            if action == "start" and result is not None:
                with contextlib.suppress(OSError):
                    result.close()
                    result.uninstall()
            return
        if action == "start":
            # 设置页点击“安装并启用”是用户显式动作，不受启动自保护开关影响；
            # disable_driver/self_protect 只决定程序启动时是否自动安装。
            if self._driver_session is not None:
                with contextlib.suppress(OSError):
                    result.close()
                return
            self._driver_session = result
            status = result.status()
            self.pages["settings"].set_driver_status(
                "已启用，保护 %d 个进程，回调=%s，清理=%s"
                % (
                    status.protected_count,
                    status.callback_active,
                    status.monitor_active,
                ),
                True,
            )
        elif action == "stop":
            self.logs.info("驱动", "已手动停止并卸载驱动服务")
            self.pages["settings"].set_driver_status("已停止并卸载驱动服务。", False)
        elif action == "kill":
            self.logs.info("驱动", "已确认结束进程", "PID：%d" % int(result))
        if action in ("start", "stop"):
            self.logs.info("驱动", "驱动操作完成", "动作：%s" % action)

    def _driver_action_failed(self, message, details=""):
        """后台驱动操作失败：记录原因、堆栈与策略说明并提示。"""
        note = driver_policy_note()
        detail = "%s（%s）" % (message, note) if note else str(message)
        if details:
            detail += "\n" + str(details)
        self.logs.error("驱动", "操作失败", detail)
        self._notify("驱动操作失败", str(message), "错误")

    def _start_self_protect(self):
        """按高级配置在后台安装驱动并保护本进程。

        ``sc.exe`` 与 ``CiTool.exe`` 可能各花几秒，不能占用界面线程；安装
        期间若启动遮罩还在，显示“正在安装驱动”，结束后再关闭遮罩。
        """
        if self.advanced["disable_driver"] or not self.advanced["self_protect"]:
            self.logs.info("驱动", "高级配置已关闭驱动或自保护，跳过启动自保护")
            return
        if not is_admin():
            # 普通权限无法创建内核服务；不要每次启动都尝试 sc create 并留下
            # “拒绝访问”的失败日志。用户仍可在设置页手动操作或提权后重启。
            self.logs.info(
                "驱动",
                "普通权限，跳过启动自保护",
                "需要管理员权限；可选驱动不影响课堂助手、防护与窗口修复",
            )
            self.pages["settings"].set_driver_status("需要管理员权限（可选）", False)
            return
        if self._driver_session is not None or self._driver_worker is not None:
            return
        driver_path = str(self._driver_path())
        if not os.path.exists(driver_path):
            self.logs.warning("驱动", "驱动文件不存在，跳过启动自保护")
            return
        splash = getattr(self, "splash", None)
        if splash is not None and not splash.is_finished():
            splash.hold("正在安装驱动…")
        worker = TaskWorker(
            _self_protect_task,
            driver_path,
            os.getpid(),
            logs=self.logs,
            category="驱动",
        )
        worker.setObjectName("driver-protect")
        worker.completed.connect(self._self_protect_done)
        worker.failed.connect(self._self_protect_failed)
        worker.finished.connect(lambda item=worker: self._self_protect_finished(item))
        worker.finished.connect(worker.deleteLater)
        self._driver_worker = worker
        worker.start()

    def _self_protect_done(self, session):
        """后台安装完成：保存会话并刷新设置页。"""
        splash = getattr(self, "splash", None)
        if splash is not None:
            splash.release()
        if self._quit_requested:
            with contextlib.suppress(OSError):
                session.close()
                session.uninstall()
            return
        disabled = self.advanced.get("disable_driver") or not self.advanced.get(
            "self_protect"
        )
        if disabled:
            # 安装期间用户关闭了自保护：刚装好的服务也要立即卸掉。
            with contextlib.suppress(OSError):
                session.close()
                session.uninstall()
            return
        if self._driver_session is not None:
            # 安装期间已手动启用驱动，保留手动会话，只关闭多出来的句柄。
            with contextlib.suppress(OSError):
                session.close()
            return
        self._driver_session = session
        self.logs.info("驱动", "启动自保护已启用", "PID：%d" % os.getpid())
        self.pages["settings"].set_driver_status("已启用（启动自保护）", True)

    def _self_protect_failed(self, message, details=""):
        """后台安装失败：记录原因，驱动策略说明一并写进日志。"""
        splash = getattr(self, "splash", None)
        if splash is not None:
            splash.release()
        note = driver_policy_note()
        self.logs.warning(
            "驱动",
            "启动自保护失败",
            "%s%s%s"
            % (
                message,
                "；" + note if note else "",
                ("\n" + str(details)) if details else "",
            ),
        )

    def _self_protect_finished(self, worker):
        """线程结束后释放引用；关闭被推迟时重新触发关闭。"""
        if self._driver_worker is worker:
            self._driver_worker = None
        if self._quit_requested:
            QTimer.singleShot(0, self.close)

    def _change_advanced_option(self, key, value):
        """保存一项高级配置，并把即时生效的项应用到当前窗口。"""
        from NeoJiYuTrainer.Features.Settings.Data import (
            KILL_MODE_SETTINGS_KEY,
            normalize_inject_mode,
            normalize_kill_mode,
        )
        from NeoJiYuTrainer.Features.Settings.Service import save_advanced_option

        if key == "kill_mode":
            value = normalize_kill_mode(value)
            settings_key = KILL_MODE_SETTINGS_KEY
        elif key == "inject_mode":
            value = normalize_inject_mode(value)
            settings_key = INJECT_MODE_SETTINGS_KEY
        else:
            settings_key = _ADVANCED_KEYS.get(key)
            if settings_key is None:
                return
            value = bool(value)
        result = save_advanced_option(settings_key, value, self.data_dir)
        if not result["ok"]:
            self.logs.error(
                "设置", "高级配置保存失败", str(result.get("message") or settings_key)
            )
            self.pages["settings"].set_advanced(self.advanced)
            self._notify("设置保存失败", "无法写入设置文件", "错误")
            return
        self.advanced[key] = value
        self.logs.info("设置", "高级配置已更新", "%s：%s" % (settings_key, value))
        if key == "show_tray_icon":
            self._apply_tray_setting(bool(value))
        if key == "top_most":
            self.setWindowFlag(Qt.WindowStaysOnTopHint, bool(value))
            self.show()
        if key in ("disable_driver", "self_protect"):
            self._apply_advanced_driver()
        if key in ("disable_watchdog", "auto_force_kill"):
            self._classroom_service.refresh_guard_policy()
        if key == "auto_guard":
            # 让常驻宿主也读取新的 AutoGuard：关闭后只跳过后续自动注入，
            # 已注入的防护与窗口修复保持不动；重新打开时对当前学生端补注入。
            classroom_native.reload_settings()
            if value:
                self._start_auto_guard()
            else:
                self._auto_guard_timer.stop()

    def _stop_driver(self):
        """关掉已加载的驱动自保护；没有会话时什么也不做。"""
        if self._driver_session is None:
            return
        with contextlib.suppress(OSError):
            self._driver_session.unprotect(os.getpid())
        self._driver_session.close()
        self._driver_session = None

    def _debug_driver_changed(self):
        """调试页的驱动命令执行后，清掉本窗口的旧驱动会话并刷新状态。"""
        self._stop_driver()
        self.pages["settings"].set_driver_status(
            "驱动状态已由调试命令更新，详见运行日志", False
        )

    def _apply_advanced_driver(self):
        """按高级配置启用或停用驱动自保护，无需重启程序。"""
        if self.advanced["disable_driver"] or not self.advanced["self_protect"]:
            self._stop_driver()
            self.pages["settings"].set_driver_status("已按高级配置停用驱动。", False)
            return
        self._start_self_protect()

    def _apply_advanced_state(self, apply_driver=True):
        """把高级配置里立即生效的项应用到当前窗口。

        清除数据后设置回到默认值，需要重新应用窗顶、自动看护与托盘，
        否则内存里仍是旧状态。``apply_driver`` 为 False 时不动驱动，避免
        清除数据后突然弹出 UAC 安装驱动。
        """
        top_most = bool(self.advanced.get("top_most"))
        was_visible = self.isVisible()
        self.setWindowFlag(Qt.WindowStaysOnTopHint, top_most)
        if was_visible:
            self.show()
        if self.advanced.get("auto_guard"):
            self._start_auto_guard()
        else:
            self._auto_guard_timer.stop()
        self._apply_tray_setting(bool(self.advanced.get("show_tray_icon")))
        if apply_driver:
            self._apply_advanced_driver()
        elif self._driver_session is None:
            # 上游没有“清除数据”概念，驱动在每次启动时按配置安装；这里
            # 保留当前驱动状态，只提示下次启动会按恢复后的默认配置加载。
            self.pages["settings"].set_driver_status(
                "默认配置已恢复；驱动保持当前状态，下次启动按默认配置加载", False
            )

    def _driver_path(self):
        from NeoJiYuTrainer.System.Windows.DriverLoader import default_driver_path

        return default_driver_path()

    def _load_first_close_prompt_shown(self):
        return self._window_service._load_first_close_prompt_shown()

    def _load_window_material(self):
        return self._window_service._load_window_material()

    def _updateBackgroundColor(self):
        """底色目标没变时跳过 120ms 动画，避免悬停/激活触发全窗口重绘。"""
        target = self._normalBackgroundColor()
        current = self.backgroundColor
        if current.isValid() and current == target:
            return
        super()._updateBackgroundColor()

    def _normalBackgroundColor(self):
        """返回窗口常态底色，材质开启时必须是全透明。

        库的 ``_normalBackgroundColor`` 只在它自己的云母开关打开时返回透明，
        而这里改走 ``windowEffect`` 直接施加材质，开关始终是关的。若沿用库的
        实现，窗口获得焦点、鼠标移入移出都会把底色动画回不透明色，材质随之
        被完全盖住，表现就是“设置了却没生效、切换后也不生效”。
        """
        if getattr(self, "window_material", None) in (None, MATERIAL_SOLID):
            return window_background()
        return QColor(0, 0, 0, 0)

    def apply_window_material(self, material):
        return self._window_service.apply_window_material(material)

    def _load_theme_accent(self):
        return self._window_service._load_theme_accent()

    def apply_theme_accent(self, accent):
        return self._window_service.apply_theme_accent(accent)

    def set_theme_accent(self, accent):
        return self._window_service.set_theme_accent(accent)

    def refresh_system_accent(self):
        return self._window_service.refresh_system_accent()

    def _refresh_background_effect(self):
        """重新应用材质，系统在窗口显示与主题切换时会把背景重置回云母。"""
        if self.window_material == MATERIAL_SOLID:
            return
        self.apply_window_material(self.window_material)

    def showEvent(self, event):
        """窗口显示后再应用一次模糊，覆盖库在 showEvent 里设下的云母。"""
        super().showEvent(event)
        self._refresh_background_effect()
        self._window_service.watch_screen_geometry()
        # 滚动区要等窗口真正显示才有尺寸，等这一轮事件走完再滚到当前页面。
        self._navigation_refresh_timer.start()

    def changeEvent(self, event):
        """窗口重新获得焦点时跟随系统强调色的变化。"""
        super().changeEvent(event)
        if event.type() == QEvent.Type.ActivationChange and self.isActiveWindow():
            self.refresh_system_accent()

    def _refresh_navigation(self):
        """把当前页面所在的可见导航项滚进视口。"""
        if getattr(self, "_navigation_closed", False):
            return
        current = self.stackedWidget.currentWidget()
        if current is not None:
            self._reveal_navigation_item(current.objectName())

    def _onThemeChangedFinished(self):
        """主题切换后重新应用模糊，深浅色决定染色与标题栏明暗。"""
        super()._onThemeChangedFinished()
        self._refresh_background_effect()

    def _restore_window_geometry(self):
        return self._window_service._restore_window_geometry()

    def _clamp_to_screen(self):
        return self._window_service._clamp_to_screen()

    def _center_on_screen(self):
        return self._window_service._center_on_screen()

    def _save_window_geometry(self):
        return self._window_service._save_window_geometry()

    def _save_first_close_prompt_shown(self):
        return self._tray_service._save_first_close_prompt_shown()

    def _setup_tray(self):
        return self._tray_service._setup_tray()

    def _configure_file_logging(self):
        return self._log_service._configure_file_logging()

    def _build_navigation(self):
        return self._navigation_service._build_navigation()

    def _tune_scroll_bars(self):
        return self._navigation_service._tune_scroll_bars()

    def expand_navigation(self):
        return self._navigation_service.expand_navigation()

    def _save_navigation_expanded(self, expanded):
        return self._navigation_service._save_navigation_expanded(expanded)

    def _update_return_button(self, _index=0):
        return self._navigation_service._update_return_button(_index)

    def _on_current_page_changed(self, _index=0):
        return self._navigation_service._on_current_page_changed(_index)

    def _sync_page_polling(self):
        return self._navigation_service._sync_page_polling()

    def _connect_actions(self):
        """把各页面的按钮与信号接到主窗口的处理方法。"""
        for kind in ("message", "command", "device"):
            self.pages[kind].footer.requested.connect(
                lambda key=kind: self.start_send(key)
            )
        self.pages["file"].footer.requested.connect(self.start_file_transfer)
        self.pages["file"].chooseFilesRequested.connect(self.choose_transfer_files)
        self.pages["file"].chooseFolderRequested.connect(self.choose_transfer_folder)
        self.pages["file"].deleteRequested.connect(self.delete_transfer_files)
        self.pages["studentproc"].toggleRequested.connect(self.toggle_local_student)
        self.pages["studentproc"].copyPortRequested.connect(self.copy_student_port)
        self.pages["studentproc"].rowPathRequested.connect(self.copy_student_row_path)
        self.pages["studentproc"].choosePathRequested.connect(
            self.choose_student_executable
        )
        self.pages["studentproc"].probePortsRequested.connect(self.probe_student_ports)
        for page in self.task_pages:
            page.footer.cancelled.connect(self.cancel_task)
            page.footer.viewLogs.connect(lambda: self.show_page("logs"))
        message = self.pages["message"]
        message.importRequested.connect(self.import_message)
        message.saveRequested.connect(self.save_message)
        self.pages["logs"].exportSelectedRequested.connect(self.export_selected_logs)
        self.pages["logs"].deleteSelectedRequested.connect(self.delete_selected_logs)
        self.pages["logs"].cancelRequested.connect(self.cancel_task)
        self.pages["settings"].themeRequested.connect(self.set_theme)
        self.pages["settings"].themeColorRequested.connect(self.set_theme_accent)
        self.pages["settings"].materialRequested.connect(self.set_window_material)
        self.pages["settings"].closeBehaviorRequested.connect(self.set_close_behavior)
        self.pages["settings"].logLevelRequested.connect(self.set_log_level)
        self.pages["settings"].clearDataRequested.connect(self.clear_data)
        self.pages["settings"].uninstallRequested.connect(self.uninstall_app)
        self.pages["settings"].hotkeyRequested.connect(self._set_hotkey)
        self.pages["settings"].driverRequested.connect(self._driver_action)
        self.pages["settings"].advancedRequested.connect(self._change_advanced_option)
        self.pages["debug"].commandRequested.connect(self._debug_service.execute)
        self.pages["debug"].quickCommandRequested.connect(
            lambda command: self._debug_service.execute(command, quick=True)
        )
        self.pages["home"].pageRequested.connect(self._open_home_link)
        self._scan_service.attach(self.pages["scan"])

    def _open_home_link(self, target):
        return self._navigation_service._open_home_link(target)

    def show_page(self, key):
        return self._navigation_service.show_page(key)

    def _navigation_item(self, key):
        return self._navigation_service._navigation_item(key)

    def _reveal_navigation_item(self, key):
        return self._navigation_service._reveal_navigation_item(key)

    def current_page(self):
        return self._navigation_service.current_page()

    def _notify(self, title, message, level="信息"):
        return self._gui_service._notify(title, message, level)

    def _dialog(self, title, content, confirm_text=None):
        return self._gui_service._dialog(title, content, confirm_text)

    def _ask_student_exit_choice(self):
        """极域正在运行时询问退出方式，返回 ``restart``/``detach``/``cancel``。

        沿用上游退出提示的三选一布局、按钮顺序与主次样式，首项改为“重启极域
        退出”；取消是默认按钮，避免误按回车重启学生端。
        """
        dialog = self._dialog(
            "极域正在运行，您是否还要退出？",
            "当前正在控制极域，退出软件会非常不安全。\n"
            "你可以选择强制分离极域，但会导致极域脱离控制(不推荐)；"
            "也可以选择退出本软件，并重启极域。",
        )
        # 上游是窗口内提示，只有一行标题；这里隐藏重复的窗口标题，
        # 让正文与上游的标题/说明保持一致。
        dialog.setTitleBarVisible(False)
        # 组件库自带的确认/取消按钮顺序与主次样式和上游相反，隐藏后按
        # 上游的“首项、分离、取消”顺序重新排一行。
        dialog.buttonLayout.removeWidget(dialog.yesButton)
        dialog.buttonLayout.removeWidget(dialog.cancelButton)
        dialog.yesButton.hide()
        dialog.cancelButton.hide()
        restart = PushButton("重启极域退出", dialog)
        detach = PushButton("分离极域退出(不推荐)", dialog)
        cancel = PrimaryPushButton("取消", dialog)
        for index, button in enumerate((restart, detach, cancel)):
            dialog.buttonLayout.insertWidget(index, button, 1)
        choice = {"value": "cancel"}

        def choose(value):
            choice["value"] = value
            dialog.accept()

        restart.clicked.connect(lambda: choose("restart"))
        detach.clicked.connect(lambda: choose("detach"))
        cancel.clicked.connect(lambda: choose("cancel"))
        cancel.setFocus()
        try:
            dialog.exec()
        finally:
            self._first_close_dialog_open = False
        return choice["value"]

    def restart_after_crash(self):
        """未捕获异常导致退出时，按上游 ``-r1`` 重新拉起主程序。

        新进程会弹一次「刚才软件进程意外退出」的提示；用户主动退出时不重启。
        拉起成功后旧进程必须立即退出，否则 -r1 跳过单实例会留下双实例、
        双托盘与双份轮询/注入。
        """
        if self._quit_requested or self._relaunching:
            return False
        if not Relaunch.schedule_relaunch(Relaunch.NOTICE_CRASH):
            return False
        self._quit_requested = True
        self._relaunching = True
        self.logs.warning(
            "应用",
            "未捕获异常，已重新拉起主程序",
            "启动参数：%s；当前实例即将退出" % Relaunch.NOTICE_CRASH,
        )
        QTimer.singleShot(0, self.quit_application)
        return True

    def _confirm(self, title, content, confirm_text="确认执行"):
        return self._gui_service._confirm(title, content, confirm_text)

    def _options_for_page(self, kind):
        return self._gui_service._options_for_page(kind)

    def start_send(self, kind):
        return self._gui_service.start_send(kind)

    def _validation_error(self, kind, message, details=""):
        return self._gui_service._validation_error(kind, message, details)

    def choose_transfer_files(self):
        return self._file_service.choose_transfer_files()

    def choose_transfer_folder(self):
        return self._file_service.choose_transfer_folder()

    def _add_transfer_paths(self, paths):
        return self._file_service._add_transfer_paths(paths)

    def delete_transfer_files(self):
        return self._file_service.delete_transfer_files()

    def start_file_transfer(self):
        return self._file_service.start_file_transfer()

    @Slot(object)
    def _file_finished(self, result):
        return self._file_service._file_finished(result)

    def _report_failure(self, category, message, details, titles):
        return self._gui_service._report_failure(category, message, details, titles)

    @Slot(str, str)
    def _file_failed(self, message, details=""):
        return self._file_service._file_failed(message, details)

    def _claim_task(self, category, action):
        return self._task_service._claim_task(category, action)

    def refresh_student_processes(self, purpose="poll"):
        return self._student_service.refresh_student_processes(purpose)

    @Slot()
    def _poll_student_processes(self):
        return self._student_service._poll_student_processes()

    def _probe_student_processes(self, purpose):
        return self._student_service._probe_student_processes(purpose)

    @Slot()
    def _student_probe_finished(self):
        return self._student_service._student_probe_finished()

    @Slot(str)
    def _deliver_host_notice(self, text):
        """宿主通知回到 Qt 主线程后分发给课堂助手服务。"""
        if self._quit_requested:
            return
        self._classroom_service._host_notice(text)

    def _student_processes_ready(self, purpose, processes):
        return self._student_service._student_processes_ready(purpose, processes)

    def _student_processes_failed(self, purpose, message, details):
        return self._student_service._student_processes_failed(
            purpose, message, details
        )

    def toggle_local_student(self):
        return self._student_service.toggle_local_student()

    @Slot(object)
    def _start_student_finished(self, results):
        return self._student_service._start_student_finished(results)

    def _stop_student_finished(self, results):
        return self._student_service._stop_student_finished(results)

    def copy_student_port(self):
        return self._student_service.copy_student_port()

    def choose_student_executable(self):
        return self._student_service.choose_student_executable()

    def probe_student_ports(self):
        return self._student_service.probe_student_ports()

    @Slot(str)
    def copy_student_row_path(self, path):
        return self._student_service.copy_row_path(path)

    def _begin_task(self, kind, worker, finished, failed):
        return self._task_service._begin_task(kind, worker, finished, failed)

    def _set_busy(self, busy):
        return self._task_service._set_busy(busy)

    @Slot(str)
    def _task_progress(self, message):
        return self._task_service._task_progress(message)

    @Slot(object)
    def _send_finished(self, outcome):
        return self._gui_service._send_finished(outcome)

    @Slot(str, str)
    def _send_failed(self, message, details=""):
        return self._gui_service._send_failed(message, details)

    @Slot(str, str)
    def _local_failed(self, message, details=""):
        return self._gui_service._local_failed(message, details)

    def cancel_task(self):
        return self._task_service.cancel_task()

    @Slot()
    def _thread_finished(self):
        return self._task_service._thread_finished()

    def _dispatch_after_task(self):
        return self._task_service._dispatch_after_task()

    def _start_next_task(self):
        return self._task_service._start_next_task()

    def import_message(self):
        return self._message_service.import_message()

    def save_message(self):
        return self._message_service.save_message()

    @Slot(object)
    def export_selected_logs(self, entries):
        return self._log_service.export_selected_logs(entries)

    @Slot(object)
    def delete_selected_logs(self, uids):
        return self._log_service.delete_selected_logs(uids)

    @Slot(str)
    def set_log_level(self, level):
        return self._log_service.set_log_level(level)

    def _save_text(self, filename, text):
        return self._gui_service._save_text(filename, text)

    @Slot(object)
    def set_theme(self, theme):
        return self._window_service.set_theme(theme)

    @Slot(str)
    def set_window_material(self, material):
        return self._window_service.set_window_material(material)

    @Slot(str)
    def set_close_behavior(self, behavior):
        return self._window_service.set_close_behavior(behavior)

    def _tray_activated(self, reason):
        return self._tray_service._tray_activated(reason)

    def show_from_tray(self):
        return self._tray_service.show_from_tray()

    def quit_from_tray(self):
        return self._tray_service.quit_from_tray()

    def _hide_to_tray(self):
        return self._tray_service._hide_to_tray()

    def _ask_first_close_behavior(self):
        return self._tray_service._ask_first_close_behavior()

    def quit_application(self):
        return self._tray_service.quit_application()

    def _remove_tray(self, destroy=True):
        return self._tray_service._remove_tray(destroy)

    @Slot()
    def clear_data(self):
        """确认后删除数据目录并恢复默认设置。

        有任务运行时直接拒绝，避免正在写入的日志与备注文件被删除一半；
        删除失败时还原托盘与日志路径，让本次运行继续可用。
        """
        busy_reason = ""
        if self.thread is not None:
            busy_reason = self.active_kind or "发送任务"
        elif self._classroom_service.busy():
            busy_reason = "课堂助手操作"
        elif self._debug_service.busy():
            busy_reason = "调试命令"
        elif self._driver_worker is not None:
            busy_reason = "驱动操作"
        if busy_reason:
            self.logs.warning(
                "关于",
                "有任务正在执行，清除本地数据被拒绝",
                "当前任务：%s" % busy_reason,
            )
            self._notify("无法清除数据", "请等待当前任务结束后再试", "警告")
            return
        confirmed = self._confirm(
            "清除本地数据",
            "将删除 Data 文件夹中的设备备注、界面设置和运行日志。\n此操作无法撤销。",
            "确认清除",
        )
        if not confirmed:
            self.logs.info("关于", "用户取消了清除本地数据")
            return
        self.logs.info("关于", "开始清除本地数据", "目录：%s" % self.data_dir)
        target = self.data_dir
        log_path = self.logs.log_path
        self.logs.log_path = None
        # 宿主常驻后也会打开 Data 下的 INI/日志；不先停掉，删除目录后它会
        # 立刻把文件写回来。删除完成后若它原本在运行，再重新拉起。
        had_host = classroom_native.running()
        self._classroom_service._stop_classroom_host()
        self._remove_tray()
        try:
            if target.exists():
                resolved = target.resolve()
                if (
                    resolved == Path(resolved.anchor)
                    or resolved == Path.cwd().resolve()
                ):
                    raise OSError("拒绝删除非数据目录路径：%s" % resolved)
                # Fatal.log 由 faulthandler 长期持有，Windows 上不关句柄删不掉。
                Crash.close()
                # 驱动服务 ImagePath 指向 Data/Driver，安装过驱动时保留该副本。
                driver_copy = resolved / "Driver" / "JiYuGuardDriver.sys"
                keeps_driver = driver_copy.is_file()
                clear_data_dir(resolved)
                if keeps_driver:
                    self.logs.info(
                        "关于",
                        "已安装的内核驱动副本保留在 Data/Driver",
                        "需要移除请使用设置页的“停止并卸载”",
                    )
        except OSError as error:
            self.logs.log_path = log_path
            if self.enable_tray and QSystemTrayIcon.isSystemTrayAvailable():
                self._setup_tray()
            if had_host:
                with contextlib.suppress(Exception):
                    self._classroom_service._start_classroom_host()
            self.logs.error(
                "关于", "清除本地数据失败", "目录：%s；异常：%s" % (target, error)
            )
            self._notify("清除数据失败", str(error), "错误")
            return
        # 删除成功后本次运行不再写入旧日志文件，避免重新创建数据目录。
        self.logs.log_path = None
        self.alias_store.clear(persist=False)
        self.connection_state.reset()
        self.logs.clear(persist=False)
        self.settings = portable_settings(self.data_dir)
        self.advanced = advanced_options(self.data_dir)
        classroom_options = load_options(self.data_dir)
        self._classroom_service.options = classroom_options
        if self._classroom_service.page is not None:
            self._classroom_service.page.set_options(classroom_options)
        self.close_behavior = DEFAULT_CLOSE_BEHAVIOR
        self.first_close_prompt_shown = False
        self.show_hide_hotkey = DEFAULT_HOTKEY_SHOW_HIDE
        self.fake_full_hotkey = DEFAULT_HOTKEY_FAKE_FULL
        self.theme_accent = DEFAULT_THEME_ACCENT
        self._window_service.apply_theme_accent(self.theme_accent)
        self.pages["settings"].set_theme_accent(self.theme_accent)
        self.pages["settings"].set_hotkeys(self.show_hide_hotkey, self.fake_full_hotkey)
        self.pages["settings"].set_advanced(self.advanced)
        self._apply_advanced_state(apply_driver=False)
        if self.enable_tray:
            self.close_behavior = DEFAULT_CLOSE_BEHAVIOR
            self.pages["settings"].set_close_behavior(self.close_behavior)
        if had_host:
            with contextlib.suppress(Exception):
                self._classroom_service._start_classroom_host()
        self._register_hotkeys()
        # 设置文件已删除，窗口材质与窗口位置一并回到默认状态。
        self.window_material = DEFAULT_WINDOW_MATERIAL
        self.apply_window_material(self.window_material)
        self.pages["settings"].set_window_material(self.window_material)
        self.resize(WINDOW_DEFAULT_WIDTH, WINDOW_DEFAULT_HEIGHT)
        self._clamp_to_screen()
        self._center_on_screen()
        self.logs.warning(
            "关于",
            "本地数据已清除",
            "目录：%s；关闭行为已恢复默认托盘模式；本次运行文件日志暂停"
            % self.data_dir,
        )
        self.logs.set_level(DEFAULT_LOG_LEVEL)
        self._notify("数据已清除", "已删除 Data 文件夹并恢复默认设置", "成功")

    @Slot()
    def uninstall_app(self):
        """内置卸载：停掉防护与驱动服务，退出后删除 EXE，保留 Data。

        上游卸载会连日志与 INI 一起删；本仓库把 ``Output/Data`` 视为用户
        数据，不在这里删除，确认框里明确说明。
        """
        if self.thread is not None:
            self.logs.warning(
                "设置",
                "卸载被拒绝",
                "当前有任务正在执行：%s" % (self.active_kind or "无"),
            )
            self._notify("无法卸载", "请等待当前任务结束后再试", "警告")
            return
        if not self._confirm(
            "卸载 NeoJiYuTrainer",
            "将停止课堂防护与 JiyuGuard 驱动服务，并在本程序退出后删除 EXE。\n"
            "Data 文件夹里的设备备注、设置与运行日志会保留；需要清理请另点“清除数据”。",
            "卸载软件",
        ):
            self.logs.info("设置", "用户取消了卸载软件")
            return
        self.logs.info("设置", "开始卸载软件")
        if self._classroom_service.guard_active:
            try:
                self._classroom_service.stop_guard(blocking=True)
            except Exception as error:
                self.logs.warning("设置", "卸载时停止课堂防护失败", str(error))
        if self._driver_session is not None:
            try:
                self._driver_session.unprotect(os.getpid())
                self._driver_session.close()
                self._driver_session.uninstall()
            except Exception as error:
                self.logs.warning("设置", "卸载时停止驱动服务失败", str(error))
            self._driver_session = None
        else:
            # 本次没有持有会话时也要清理上次安装残留的 JiyuGuard 服务。
            try:
                DriverSession().uninstall()
            except Exception as error:
                self.logs.warning("设置", "卸载时清理驱动服务失败", str(error))
        self._uninstalling = True
        self._uninstall_pending = True
        self._quit_requested = True
        self.close()

    def _schedule_uninstall_delete(self):
        """在所有后台工作收尾、窗口真正退出时安排删除 EXE 的批处理。"""
        if not self._uninstall_pending:
            return
        self._uninstall_pending = False
        exe = Path(sys.executable).resolve() if getattr(sys, "frozen", False) else None
        if exe is None or not exe.exists():
            self.logs.info("设置", "源码运行，不删除解释器")
            return
        script = Path(tempfile.gettempdir()) / "NeoJiYuTrainer-uninstall.bat"
        lines = [
            "@echo off",
            "ping -n 3 127.0.0.1 >nul",
            'del /f /q "%s"' % exe,
            'del /f /q "%%~f0"',
        ]
        try:
            script.write_text("\r\n".join(lines) + "\r\n", encoding="mbcs")
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
                subprocess, "DETACHED_PROCESS", 0x8
            )
            subprocess.Popen(
                ["cmd.exe", "/c", str(script)],
                creationflags=flags,
                close_fds=True,
            )
            self.logs.info("设置", "已安排退出后删除 EXE", str(exe))
        except OSError as error:
            self.logs.warning("设置", "安排删除 EXE 失败", str(error))

    def _aliases_changed(self):
        """设备备注变化后记录数量，页面通过信号自行刷新。"""
        self.logs.info(
            "应用", "设备备注已更新", "当前备注数：%d" % len(self.alias_store.items())
        )

    def _student_controlled(self):
        """对应上游 ``currentControlled``：防护是否已经控制住学生端。"""
        return bool(
            self._classroom_service.guard_active or classroom_native.controlled()
        )

    def _run_pending_exit_student_action(self):
        """执行退出前选择的学生端处理；已经执行过时直接返回。"""
        action = self._pending_exit_student_action
        if action is None:
            return
        self._pending_exit_student_action = None
        if action == "restart":
            self.logs.info("应用", "退出前重启极域", "按用户选择结束并重新启动学生端")
            self._restart_student_after_exit = self._student_service.kill_before_exit()
        elif action == "detach":
            self.logs.info("应用", "退出前分离极域", "按用户选择只卸载课堂防护")
            self._classroom_service.detach_guard()

    def closeEvent(self, event):
        """按关闭行为决定隐藏到托盘还是退出；有任务时先取消再退出。"""
        # 退出提示是嵌套事件循环；Alt+F4 或托盘菜单等路径可能再次进来，
        # 这里直接忽略，避免叠出第二个提示并重复执行清理。
        if self._first_close_dialog_open:
            event.ignore()
            return
        # 隐藏到托盘的分支会提前 return，所以几何必须在函数开头就写盘。
        self._save_window_geometry()
        selected_behavior = None
        if (
            not self._quit_requested
            and self.tray_icon is not None
            and self.enable_tray
            and not self.first_close_prompt_shown
        ):
            selected_behavior = self._ask_first_close_behavior()

        effective_behavior = selected_behavior or self.close_behavior
        if (
            not self._quit_requested
            and effective_behavior == CLOSE_BEHAVIOR_TRAY
            and self._hide_to_tray()
        ):
            event.ignore()
            return

        if (
            not self._exit_student_choice
            and not self._relaunching
            and not self._uninstalling
            and self._student_controlled()
        ):
            self._first_close_dialog_open = True
            self._exit_student_choice = self._ask_student_exit_choice()
            if self._exit_student_choice == "cancel":
                # 取消后把选择清空，下次关闭窗口时重新询问。退出请求可能
                # 来自首次关闭提示或托盘菜单，取消必须撤销退出意图并恢复
                # 界面入口，否则后台回调全部提前返回、窗口也无处找回。
                self._exit_student_choice = None
                self.close_after_task = False
                if not self._relaunching and not self._uninstalling:
                    self._quit_requested = False
                    if self.tray_icon is not None and not self.tray_icon.isVisible():
                        self.tray_icon.show()
                    if not self.isVisible() and self.enable_tray:
                        self.show_from_tray()
                event.ignore()
                return
            if self._exit_student_choice == "restart":
                self._pending_exit_student_action = "restart"
            else:
                self._pending_exit_student_action = "detach"
        self._quit_requested = True
        self.close_after_task = True
        if self._debug_service.busy():
            # 调试命令可能正在等 UAC 助手或 sc.exe；等它结束后 _finished
            # 会按 close_after_task 重新触发关闭，避免销毁仍在运行的线程。
            self.logs.warning("应用", "调试命令仍在执行，延后退出", "")
            event.ignore()
            return
        if self._driver_worker is not None:
            # 启动自保护还在安装驱动；等 finished 后再走关闭流程。
            self.logs.warning("应用", "驱动安装仍在进行，延后退出", "")
            event.ignore()
            return
        self._student_probe_queued = None
        if self.thread is not None:
            if self.thread.isRunning():
                # 任务可能在设置开始时间之前就被关闭，取不到时按 0 秒记录。
                elapsed = (
                    time.monotonic() - self.active_started_at
                    if self.active_started_at is not None
                    else 0.0
                )
                self.logs.warning(
                    "应用",
                    "任务运行中，已取消任务并延后退出",
                    "任务：%s；已运行：%.3f 秒" % (self.active_kind or "无", elapsed),
                )
                self.cancel_task()
            # 线程已返回但结束槽还没跑完时同样不能继续关闭，否则排队中的
            # 任务结果会写到“应用退出”之后；等 _thread_finished 再次触发。
            event.ignore()
            return
        # 查询线程也会回调页面；等 finished 被处理后再释放窗口与日志。
        if self._student_probe_thread is not None:
            self.logs.warning("应用", "学生端状态查询线程仍在运行，延后退出")
            event.ignore()
            return
        if not self._scan_service.shutdown():
            # 扫描线程还在收尾，等它结束再关窗口，避免销毁运行中的 QThread。
            self.logs.warning("应用", "扫描线程仍在运行，延后退出", "")
            event.ignore()
            return
        if self._classroom_service.busy():
            # 课堂助手动作仍在改同一批防护会话，等它结束后重新走关闭流程，
            # 避免分离/停止与策略更新并发操作同一批对象。
            self.logs.warning("应用", "课堂助手动作仍在执行，延后退出", "")
            event.ignore()
            return
        # 任务、查询与扫描线程已收尾，执行退出前的学生端处理与不可逆清理；
        # 文件展开、自动防护探针与课堂助手线程若仍在运行，会忽略本次关闭
        # 并在结束后重新触发。
        self._auto_guard_timer.stop()
        if not self._file_service.shutdown():
            self.logs.warning("应用", "文件展开线程仍在运行，延后退出", "")
            event.ignore()
            return
        if self._auto_guard_probe is not None:
            # 探针很快结束；finished 处理会重新触发关闭。
            self.logs.warning("应用", "自动防护状态查询线程仍在运行，延后退出")
            event.ignore()
            return
        self._run_pending_exit_student_action()
        self._hotkeys.shutdown()
        if self._driver_session is not None:
            try:
                self._driver_session.unprotect(os.getpid())
            except OSError as error:
                self.logs.warning("应用", "退出时取消驱动保护失败", str(error))
            self._driver_session.close()
            self._driver_session = None
        # 课堂助手自带查询/自动看护线程；退出流程可能因任务线程提前 return，
        # 必须在这里先停掉，避免窗口销毁时仍有 QThread 在运行。
        if not self._classroom_service.stop():
            self.logs.warning("应用", "课堂助手线程仍在运行，延后退出", "")
            event.ignore()
            return
        if self._restart_student_after_exit:
            self._restart_student_after_exit = False
            self._student_service.start_before_exit()
        self.pages["shell"].stop_listen()
        for page in self.task_pages:
            page.footer.ring.stop()
        self.logs.info("应用", "应用退出", "关闭行为：%s" % self.close_behavior)
        self._remove_tray()
        instance = getattr(self, "single_instance", None)
        if instance is not None:
            instance.close()
        self._navigation_closed = True
        self._navigation_refresh_timer.stop()
        self._task_dispatch_timer.stop()
        self._studentproc_timer.stop()
        super().closeEvent(event)
        if not event.isAccepted():
            return
        self._schedule_uninstall_delete()
        self._quit_finished = True
        # 窗口从托盘隐藏状态下关闭时 Qt 不认为“最后一个窗口已关闭”，
        # 事件循环会继续空转、进程留在后台，这里显式通知 main() 退出。
        self.quitRequested.emit()
