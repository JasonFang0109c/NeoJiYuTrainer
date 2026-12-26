# SPDX-License-Identifier: GPL-3.0-or-later
"""GUI 应用初始化、单实例、启动确认与事件循环。"""

import contextlib
import getpass
import hashlib
import os
import sys
import threading
import traceback
from datetime import datetime

from PySide6.QtCore import (
    QCoreApplication,
    QEvent,
    QLocale,
    QObject,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QToolTip
from qfluentwidgets import (
    CaptionLabel,
    FluentTranslator,
    LineEdit,
    Theme,
    getFont,
    setFontFamilies,
    setTheme,
    setThemeColor,
)

from NeoJiYuTrainer.Features.Settings.Data import (
    DEFAULT_THEME_ACCENT,
    USAGE_NOTICE_ACCEPTED_SETTINGS_KEY,
    normalize_switch,
)
from NeoJiYuTrainer.Features.Settings.Service import portable_settings
from NeoJiYuTrainer.Shared import Crash
from NeoJiYuTrainer.Shared.Paths import (
    migrate_legacy_logs,
    portable_data_dir,
    portable_log_path,
)
from NeoJiYuTrainer.System.Windows.Process import Privileges
from NeoJiYuTrainerUI.Gui.Resources import app_icon
from NeoJiYuTrainerUI.Gui.Splash import create_splash
from NeoJiYuTrainerUI.Gui.Theme import (
    CAPTION_FONT_PIXELS,
    accent_color,
    apply_text_color,
)
from NeoJiYuTrainerUI.Gui.Widgets.Common import FluentDialog, center_dialog
from NeoJiYuTrainerUI.Gui.Window.Data import (
    APP_NAME,
)
from NeoJiYuTrainerUI.Gui.Window.Main import MainWindow

SINGLE_INSTANCE_KEY = "NeoJiYuTrainer-single-instance"

REAL_APPLICATION = QApplication

USAGE_NOTICE_TITLE = "使用须知"

USAGE_NOTICE_TEXT = (
    "本工具仅面向已获授权的教学环境测试与安全研究，"
    "不得用于任何未授权的目标，也不得用于干扰他人正常使用。\n\n"
    "使用前请确认你已取得目标设备与网络的管理或测试授权；"
    "因违规或恶意使用造成的一切后果由使用者自行承担，"
    "作者与本项目不承担任何责任。"
)

# 首次启动需要用户逐字输入的确认语句，内容与提示文字完全一致才算读过。
USAGE_NOTICE_CONFIRM_PHRASE = "我已阅读并同意上述声明"

# 对应上游 -r1/-r2/-r3 三种“重新起来”的方式，启动后弹一次说明。
STARTUP_NOTICE_TEXTS = {
    "crash": (
        "启动提示",
        "刚才软件进程意外退出，已经重新启动。\n"
        "如果反复出现，请查看运行日志与崩溃报告。",
    ),
    "lost": (
        "启动提示",
        "刚才意外与学生端失去联系，已重新启动软件主进程。\n课堂防护需要重新启用。",
    ),
    "restart": ("启动提示", "软件已重新启动。"),
}


def single_instance_key():
    """生成单实例标识：同一登录会话一个标识，多用户会话互不阻塞。

    用会话 ID 而不是用户名：Administrator Protection 的 SMAA 用独立管理员
    账户执行提权，按用户名生成会让提权与未提权实例互相看不见；同一交互
    会话的会话 ID 不变，正好覆盖两边。
    """
    try:
        import ctypes

        session = ctypes.c_ulong()
        if ctypes.windll.kernel32.ProcessIdToSessionId(
            os.getpid(), ctypes.byref(session)
        ):
            return "%s-s%d" % (SINGLE_INSTANCE_KEY, int(session.value))
    except Exception:
        pass
    try:
        user = getpass.getuser()
    except Exception:
        user = ""
    digest = hashlib.sha1(user.encode("utf-8", "replace")).hexdigest()[:12]
    return "%s-%s" % (SINGLE_INSTANCE_KEY, digest)


class SingleInstance(QObject):
    """保证同一时间只运行一个 GUI 实例；再次启动会唤醒已有窗口。"""

    activationRequested = Signal()
    elevatedActivation = Signal()

    def __init__(self, key=None, parent=None):
        super().__init__(parent)
        self.key = key or single_instance_key()
        self.server = None
        self.primary = False
        self.existing = False
        self.elevated_pending = False
        # 日志存储由主窗口创建后回填；就绪前的启动记录先暂存，回填后补写，
        # 第二次启动拿不到主窗口时这些记录仍只留在内存里。
        self._logs = None
        self._pending_logs = []

    @property
    def logs(self):
        """运行日志存储；启动阶段可能为 None。"""
        return self._logs

    @logs.setter
    def logs(self, store):
        self._logs = store
        if store is None or not self._pending_logs:
            return
        pending, self._pending_logs = self._pending_logs, []
        for level, message, details in pending:
            getattr(store, level)("应用", message, details)

    def _log(self, level, message, details=""):
        """写入单实例相关日志；存储尚未就绪时暂存，等待回填后补写。"""
        if self._logs is None:
            if len(self._pending_logs) < 50:
                self._pending_logs.append((level, message, details))
            return
        getattr(self._logs, level)("应用", message, details)

    def acquire(self):
        """尝试成为主实例，成功返回 True；已有实例时唤醒它并返回 False。"""
        if self.notify_existing():
            self.existing = True
            self._log(
                "info",
                "已有实例在运行，已请求其恢复主窗口",
                "单实例标识：%s" % self.key,
            )
            return False
        server = QLocalServer(self)
        # 同一会话内另一个用户（例如 SMAA 提权账户）也要能唤醒已有窗口；
        # 管道名已带会话 ID，跨会话仍然隔离。
        server.setSocketOptions(QLocalServer.SocketOption.OtherAccessOption)
        if not server.listen(self.key):
            # 可能是上次异常退出遗留的管道，也可能已有实例仍在监听只是
            # 首次唤醒超时；能唤醒已有实例时不要清理它的服务。
            if self.notify_existing():
                server.deleteLater()
                self.existing = True
                self._log(
                    "info",
                    "已有实例在运行，已请求其恢复主窗口",
                    "单实例标识：%s" % self.key,
                )
                return False
            QLocalServer.removeServer(self.key)
            if not server.listen(self.key):
                server.deleteLater()
                self._log("error", "单实例服务启动失败", "单实例标识：%s" % self.key)
                return False
        server.newConnection.connect(self._handle_connection)
        self.server = server
        self.primary = True
        self._log("debug", "单实例服务已启动", "单实例标识：%s" % self.key)
        return True

    def acquire_later(self, retries=40, interval=250):
        """崩溃重启时延迟监听：旧实例仍在监听就等它退出，不抢占服务。"""
        if retries <= 0:
            self._log("error", "单实例服务启动失败", "单实例标识：%s" % self.key)
            return False
        if self._listen():
            return True
        QTimer.singleShot(interval, lambda: self.acquire_later(retries - 1, interval))
        return True

    def _listen(self):
        """只尝试监听，不通知已有实例。"""
        server = QLocalServer(self)
        server.setSocketOptions(QLocalServer.SocketOption.OtherAccessOption)
        if not server.listen(self.key):
            # 能连上旧实例说明它还没有退出，等下一轮重试，不能清掉它的服务。
            if self.notify_existing():
                server.deleteLater()
                return False
            QLocalServer.removeServer(self.key)
            if not server.listen(self.key):
                server.deleteLater()
                return False
        server.newConnection.connect(self._handle_connection)
        self.server = server
        self.primary = True
        self._log("debug", "单实例服务已启动", "单实例标识：%s" % self.key)
        return True

    def notify_existing(self):
        """通知已有实例显示窗口。

        套接字用完立刻销毁：它是短连接，跟着 ``SingleInstance`` 活到进程结束
        会在退出阶段留下未处理的网络事件，偶发崩在事件循环里。
        """
        socket = QLocalSocket()
        try:
            socket.connectToServer(self.key)
            if not socket.waitForConnected(500):
                return False
            # 管理员实例被旧实例接管时带上标记，已有非管理员实例可以提示
            # 用户先退出托盘里的旧实例，避免误以为管理员权限已经生效。
            payload = b"show:admin" if Privileges.is_admin() else b"show"
            socket.write(payload)
            socket.flush()
            socket.waitForBytesWritten(500)
            socket.disconnectFromServer()
            socket.waitForDisconnected(500)
            return True
        finally:
            socket.deleteLater()

    def _handle_connection(self):
        """接受新连接并发出唤醒信号，让已运行的窗口显示出来。"""
        while self.server is not None and self.server.hasPendingConnections():
            connection = self.server.nextPendingConnection()
            if connection is None:
                break
            connection.readyRead.connect(
                lambda link=connection: self._read_activation(link)
            )
            connection.disconnected.connect(connection.deleteLater)
            if connection.bytesAvailable():
                self._read_activation(connection)
        self._log("debug", "收到第二次启动的唤醒请求")
        self.activationRequested.emit()

    def _read_activation(self, connection):
        try:
            data = bytes(connection.readAll())
        except RuntimeError:
            self._log("warning", "读取唤醒请求失败，连接可能已关闭")
            return
        if data.strip() == b"show:admin" and not Privileges.is_admin():
            self.elevated_pending = True
            self.elevatedActivation.emit()

    def close(self):
        """关闭本地服务端并移除同名服务，避免下次启动被残留占用。

        已接受的连接由服务端持有，关闭前先断开，防止服务端销毁后仍有
        连接信号指向已释放的对象。
        """
        if self.server is not None:
            for connection in self.server.findChildren(QLocalSocket):
                connection.close()
            self.server.close()
            QLocalServer.removeServer(self.key)
            self.server.deleteLater()
            self.server = None
            self._log("debug", "单实例服务已关闭", "单实例标识：%s" % self.key)
        self.primary = False


LATIN_FONT_CANDIDATES = ("Segoe UI Variable", "Segoe UI")

CHINESE_FONT = "Microsoft YaHei UI"

CJK_FONT_CANDIDATES = ("Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC")


def font_families():
    """按系统已装字体给出界面字体栈，缺失的候选会被跳过。

    WinUI 3 使用 Segoe UI Variable；Qt 选择基础族名才能把 DemiBold 解析为
    Semibold，专用的 ``Segoe UI Variable Text`` 族会被解析成 Bold。Windows 10
    没有可变字体时回退到 Segoe UI，中文由 Microsoft YaHei UI 补足。
    """
    installed = set(QFontDatabase.families())
    families = [name for name in LATIN_FONT_CANDIDATES if name in installed]
    families.extend(name for name in CJK_FONT_CANDIDATES if name in installed)
    return families or [CHINESE_FONT]


def configure_application(application):
    """设置全局字体、中文区域与默认主题色。"""
    families = font_families()
    # 组件库的控件字号由 getFont 统一给出，字体栈必须同步设进去，
    # 否则只有没显式设字体的控件会用上面的 QApplication 字体。
    setFontFamilies(families)
    default_font = QFont()
    default_font.setFamilies(families)
    default_font.setPixelSize(14)
    application.setFont(default_font)
    # 未安装 Fluent 提示过滤器的控件使用 Qt 原生气泡，同样按 Caption 12px 显示。
    QToolTip.setFont(getFont(CAPTION_FONT_PIXELS))
    # 应用级图标会让使用须知等在主窗口之前出现的对话框也用同一个任务栏图标。
    application.setWindowIcon(app_icon())
    locale = QLocale(QLocale.Chinese, QLocale.China)
    QLocale.setDefault(locale)
    application.fluent_translator = FluentTranslator(locale)
    application.installTranslator(application.fluent_translator)
    setTheme(Theme.LIGHT, save=False)
    setThemeColor(accent_color(DEFAULT_THEME_ACCENT), save=False)


def startup_notice(kind):
    """按 ``-r1``/``-r2``/``-r3`` 返回要显示的启动提示文案。

    Args:
        kind: ``crash``、``lost`` 或 ``restart``，来自入口层的参数映射。

    Returns:
        tuple[str, str] | None: ``(标题, 正文)``；未知取值返回 None。
    """
    return STARTUP_NOTICE_TEXTS.get(kind)


def usage_notice_accepted(settings=None):
    """读取存储目录里的记录，判断使用须知是否已经确认过。

    Args:
        settings: 便携设置对象；省略时读取默认数据目录下的
            ``NeoJiYuTrainer.ini``。

    Returns:
        bool: 已经确认过时为 True，首次启动或记录无法识别时为 False。
    """
    store = settings if settings is not None else portable_settings()
    return normalize_switch(
        store.value(USAGE_NOTICE_ACCEPTED_SETTINGS_KEY, False), False
    )


def _mark_usage_notice_accepted(settings=None):
    """把“已确认”写入设置文件，写入失败时下次启动会再询问一次。"""
    store = settings if settings is not None else portable_settings()
    store.set_value(USAGE_NOTICE_ACCEPTED_SETTINGS_KEY, True)
    store.sync()


def build_usage_notice_dialog(parent=None):
    """创建使用须知对话框并要求逐字输入确认语句。

    拆成独立函数便于测试和截图：返回值里的输入框已经接好校验，
    输入内容与确认语句完全一致时“同意并继续”才可用。

    Args:
        parent: 对话框父窗口；启动阶段主窗口尚未创建，通常为 None。

    Returns:
        tuple[FluentDialog, LineEdit]: 对话框与确认输入框。
    """
    dialog = FluentDialog(USAGE_NOTICE_TITLE, USAGE_NOTICE_TEXT, parent)
    dialog.setFixedSize(600, 340)
    dialog.yesButton.setText("同意并继续")
    dialog.cancelButton.setText("不同意，退出")
    # 声明是用户需要逐字比对的文本，允许选中复制，不必手动重抄。
    dialog.setContentCopyable(True)
    # 对话框比正文高时，默认垂直居中会在标题下留一大片空白，这里贴顶排列。
    dialog.contentLabel.setAlignment(
        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
    )

    prompt = apply_text_color(
        CaptionLabel(
            "为确认已阅读，请在下方输入：%s" % USAGE_NOTICE_CONFIRM_PHRASE, dialog
        ),
        "secondary",
    )
    prompt.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    field = LineEdit(dialog)
    field.setPlaceholderText(USAGE_NOTICE_CONFIRM_PHRASE)
    field.setClearButtonEnabled(True)
    field.setMinimumHeight(34)
    dialog.textLayout.addWidget(prompt)
    dialog.textLayout.addWidget(field)
    # 多出来的高度交给末尾的弹性空白，标题、正文与输入框之间保持固定间距。
    dialog.textLayout.addStretch(1)

    def sync_button():
        """输入内容与确认语句完全一致时才允许继续。"""
        dialog.yesButton.setEnabled(field.text().strip() == USAGE_NOTICE_CONFIRM_PHRASE)

    def submit():
        if dialog.yesButton.isEnabled():
            dialog.yesButton.click()

    dialog.yesButton.setEnabled(False)
    field.textChanged.connect(sync_button)
    field.returnPressed.connect(submit)
    center_dialog(dialog)
    return dialog, field


def confirm_usage_notice(settings=None, parent=None):
    """弹出使用须知并要求逐字输入确认语句，返回用户是否同意继续启动。

    只有第一次启动会询问：确认后把记录写进 ``NeoJiYuTrainer.ini``，之后直接进入
    界面；记录文件被删除或无法读取时会重新询问。声明正文可以选中复制，
    输入框里的灰色提示就是需要输入的语句，两者完全一致时“同意并继续”才可用。

    Args:
        settings: 便携设置对象；省略时写入默认数据目录。
        parent: 对话框父窗口；启动阶段主窗口尚未创建，通常为 None。

    Returns:
        bool: 选择“同意并继续”返回 True，选择退出或关闭对话框返回 False。
    """
    dialog, _field = build_usage_notice_dialog(parent)
    accepted = bool(dialog.exec())
    if accepted:
        _mark_usage_notice_accepted(settings)
    return accepted


def _emergency_log(data_directory, message):
    """主窗口日志库尚未创建时的启动失败兜底：写 stderr 并追加一行 Runtime.log。"""
    text = "%s；时间：%s" % (message, datetime.now().isoformat(" "))
    with contextlib.suppress(Exception):
        sys.__stderr__.write("[-] %s\n" % text)
    try:
        path = portable_log_path(data_directory)
        path.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        line = (
            "%s [%d] [%s] ERROR   NeoJiYuTrainerUI.Gui.Application._emergency_log:0 - [应用] %s\n"
            % (stamp, os.getpid(), threading.current_thread().name, text)
        )
        with path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(line)
    except Exception:
        pass


def main(notice=None, skip_single_instance=False):
    """启动图形界面，返回进程退出码。

    Args:
        notice: 入口层识别出的启动提示（``crash``/``lost``/``restart``），
            在主窗口显示后弹一次；None 表示正常启动。
        skip_single_instance: 对应上游 ``-r1``：崩溃后重新拉起时跳过单实例，
            避免旧实例还没退干净就把新实例挡掉。

    Returns:
        int: 进程退出码。
    """
    data_directory = portable_data_dir()
    # 用户确认使用须知前不创建 Data/Log、Fatal.log 等目录与文件；确认后再
    # 迁移旧日志并安装崩溃钩子，避免首次启动被拒绝同意时仍留下数据文件。
    crash_error = None
    # 上游进入主循环前先尝试启用调试与关机特权；普通权限启动失败属于
    # 正常情况，只写日志，不阻止启动。
    startup_privileges = Privileges.enable_startup_privileges()
    QApplication.setApplicationName(APP_NAME)
    QApplication.setOrganizationName("NeoJiYuTrainer")
    application = QApplication(sys.argv)
    configure_application(application)
    instance = None
    if skip_single_instance:
        # -r1 由崩溃/失联恢复拉起；旧进程可能还没释放同名管道，先异步监听。
        instance = SingleInstance(parent=application)
        instance.acquire_later()
    else:
        instance = SingleInstance(parent=application)
        if not instance.acquire():
            # 已有实例在跑属于正常退出；服务端起不来要留下失败退出码。
            if not instance.existing:
                _emergency_log(
                    data_directory,
                    "单实例服务启动失败，无法监听本地唤醒通道；单实例标识：%s"
                    % instance.key,
                )
            return 0 if instance.existing else 1
    # 单实例判定之后再询问：已被唤醒的第二次启动不该再弹一次声明。
    settings = portable_settings(data_directory)
    notice_saved_failed = False
    if not usage_notice_accepted(settings):
        if not confirm_usage_notice(settings):
            if instance is not None:
                instance.close()
            return 0
        notice_saved_failed = settings.status() != 0
    migrate_legacy_logs(data_directory)
    try:
        Crash.install(data_directory)
    except Exception as error:
        crash_error = "%s：%s" % (type(error).__name__, error)
    window = MainWindow()
    window.single_instance = instance
    # 单实例服务在主窗口之前创建，这里补上日志通道，唤醒记录才会进入运行日志。
    if instance is not None:
        instance.logs = window.logs
        instance.activationRequested.connect(window.show_from_tray)

        def warn_elevated_activation():
            instance.elevated_pending = False
            window.logs.warning(
                "应用",
                "收到管理员实例的启动请求，但当前实例不是管理员",
                "请先从托盘菜单退出旧实例，再以管理员身份重新运行",
            )
            window._notify(
                "应用",
                "已有实例未以管理员身份运行，管理员权限不会生效；请先从托盘退出旧实例后再重新运行。",
                "警告",
            )

        instance.elevatedActivation.connect(warn_elevated_activation)
        if getattr(instance, "elevated_pending", False) is True:
            warn_elevated_activation()
    failed_privileges = [
        name for name, enabled in startup_privileges.items() if not enabled
    ]
    if failed_privileges:
        window.logs.info(
            "应用",
            "启动特权未全部启用",
            "未启用：%s（普通权限启动属正常）" % "、".join(failed_privileges),
        )
    else:
        window.logs.debug("应用", "启动特权已启用", "调试/关机")
    if crash_error is not None:
        window.logs.warning(
            "崩溃报告",
            "崩溃钩子初始化失败",
            "%s；数据目录：%s" % (crash_error, data_directory),
        )
    if notice_saved_failed:
        window.logs.warning(
            "设置", "保存使用须知确认失败", settings.message or "写入失败"
        )
    # 关闭清理完成后再退出事件循环：从托盘退出时窗口是隐藏的，
    # 仅靠 Qt 的“最后一个窗口关闭”规则不足以让 exec() 返回。
    window.quitRequested.connect(application.quit)
    install_exception_logging(window.logs, relaunch=window.restart_after_crash)
    # 遮罩在窗口显示前创建：它会自动跟随父窗口尺寸并置顶，
    # 界面搭建期间的半成品布局不会露出来。
    splash = create_splash(window)
    window.show()
    if splash is not None:
        splash.start()
    window.logs.info(
        "应用",
        "主窗口已显示，进入事件循环",
        "单实例标识：%s；Python：%s" % (instance.key, sys.version.split()[0]),
    )
    report = Crash.pending_report(data_directory)
    if report is not None:
        # 放到窗口显示后再提示，默认走窗口内 InfoBar 而不是托盘气泡。
        summary = Crash.summary(report)
        window.logs.warning(
            "崩溃报告", "上次运行异常结束", "%s；报告：%s" % (summary, report)
        )
        window._notify(
            "崩溃报告",
            "上次运行异常结束，%s\n报告位于 %s" % (summary, report),
            "警告",
        )
        Crash.clear_pending(data_directory)
    if notice is not None:
        text = startup_notice(notice)
        if text is not None:
            window._notify(text[0], text[1], "警告" if notice != "restart" else "信息")
            log_level = "info" if notice == "restart" else "warning"
            getattr(window.logs, log_level)(
                "应用", "启动提示", "%s：%s" % (notice, text[1].replace("\n", " "))
            )
        else:
            window.logs.debug("应用", "忽略未知启动提示", str(notice))
    result = application.exec()
    window.logs.info("应用", "事件循环已结束", "退出码：%s" % result)
    window.quit_application()
    if window.isVisible():
        window.hide()
    window.logs.close()
    window.deleteLater()
    # 延迟删除事件只在真实应用实例上派发：测试会用替身替换 QApplication，
    # 此前创建过的实例也可能已被销毁，此时静态调用会让 Qt 直接终止进程。
    if isinstance(application, REAL_APPLICATION):
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        application.processEvents()
    if instance is not None:
        instance.close()
    return result


def install_exception_logging(store, relaunch=None):
    """把未捕获异常写入运行日志，保留原始异常钩子行为。

    Args:
        store: 运行日志存储。
        relaunch: 可选的“意外退出后重新拉起”回调，对应上游 ``-r1``；None 表示
            只记录不重启。

    Returns:
        callable: 被替换下来的原始异常钩子。
    """
    previous_hook = sys.excepthook
    previous_thread_hook = threading.excepthook
    previous_unraisable_hook = sys.unraisablehook

    def handle_exception(exception_type, exception, tb):
        try:
            details = "".join(traceback.format_exception(exception_type, exception, tb))
            store.error(
                "应用",
                "未捕获异常：%s: %s" % (exception_type.__name__, exception),
                details,
            )
            if relaunch is not None:
                relaunch()
        finally:
            previous_hook(exception_type, exception, tb)

    def handle_thread_exception(args):
        try:
            details = "".join(
                traceback.format_exception(
                    args.exc_type, args.exc_value, args.exc_traceback
                )
            )
            thread_name = getattr(args.thread, "name", "?")
            store.error(
                "应用",
                "线程未捕获异常（%s）：%s: %s"
                % (thread_name, args.exc_type.__name__, args.exc_value),
                details,
            )
        finally:
            previous_thread_hook(args)

    def handle_unraisable(args):
        try:
            details = "".join(
                traceback.format_exception(
                    args.exc_type, args.exc_value, args.exc_traceback
                )
            )
            store.error(
                "应用",
                "未释放对象异常：%s: %s" % (args.exc_type.__name__, args.exc_value),
                details,
            )
        finally:
            previous_unraisable_hook(args)

    sys.excepthook = handle_exception
    threading.excepthook = handle_thread_exception
    sys.unraisablehook = handle_unraisable
    return previous_hook
