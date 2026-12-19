# SPDX-License-Identifier: GPL-3.0-or-later
"""课堂助手的三个标签页：课堂防护、课堂窗口与破解密码。"""

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    CheckBox,
    PrimaryPushButton,
    PushButton,
    SmoothScrollArea,
    SwitchButton,
    qconfig,
    setFont,
)
from qfluentwidgets import FluentIcon as FIF

from NeoJiYuTrainer.Features.Classroom.Data import (
    DEFAULT_ALLOW_TOP,
    DEFAULT_AUTO_REPAIR,
    DEFAULT_INCLUDE_FULLSCREEN,
    DEFAULT_INTERVAL,
    GUARD_ITEMS,
    INVERTED_GUARD_FLAGS,
    SETTINGS_ALLOW_RUN,
    SETTINGS_ALLOW_TOP,
    SETTINGS_AUTO_REPAIR,
    SETTINGS_BAND_ALL_RUN,
    SETTINGS_GUARD_FLAGS,
    SETTINGS_HIDE_CONTROL_WINDOW,
    SETTINGS_INCLUDE_FULLSCREEN,
    SETTINGS_INTERVAL,
)
from NeoJiYuTrainer.Features.Settings.Data import STARTUP_HOOK_SETTINGS_KEY
from NeoJiYuTrainerUI.Gui.Theme import apply_tone, refresh_tone
from NeoJiYuTrainerUI.Gui.Widgets.Common import (
    ReadableSpinBox,
    SectionCard,
    clear_scroll_background,
    info_button,
    page_heading,
    tool_button,
)
from NeoJiYuTrainerUI.Gui.Widgets.Page import Page


class ClassroomPane(Page):
    """三个标签页共用的骨架：信号、滚动容器与设置项转发。

    每个标签页都带一整套同名信号，服务接上全部页面后只会收到被点击那个
    页面发出的信号；这样拆分标签页不需要服务判断当前显示的是哪一页。

    Attributes:
        password: 最近一次读取到的破解密码，空串表示没读到。
    """

    passwordRequested = Signal()
    copyPasswordRequested = Signal(str)
    # 设置项以键值对发出，键取自 Data.py 的 SETTINGS_* 常量。
    optionChanged = Signal(str, object)
    guardRequested = Signal(int)
    guardStopRequested = Signal()
    guardCancelRequested = Signal()

    TITLE = ""

    def __init__(self, name, parent=None):
        super().__init__(name, parent)
        self.password = ""
        self.guard_enabled = False
        self._suspend_options = False

        # 卡片较多，整页滚动；滚动条贴住窗口右缘并与页面顶部贯通。
        self.vbox.setContentsMargins(0, 0, 0, 0)
        self.vbox.setSpacing(0)
        scroll = SmoothScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setObjectName(name + "Scroll")
        bar_width = scroll.verticalScrollBar().sizeHint().width()
        host = QWidget(scroll)
        host.setObjectName(name + "Content")
        content = QVBoxLayout(host)
        content.setContentsMargins(28, 24, 28 + bar_width, 24)
        content.setSpacing(12)
        page_heading(content, self.TITLE)
        self.scroll = scroll
        self.content = content

        self._fill(host)

        content.addStretch(1)
        scroll.setWidget(host)
        clear_scroll_background(scroll)
        self.vbox.addWidget(scroll)

    def _fill(self, parent):
        """往滚动内容里加本标签页的卡片。

        Args:
            parent: 卡片应该挂到的父控件，即滚动区的内容宿主。
        """
        raise NotImplementedError

    @staticmethod
    def _option_row(card, text, control):
        """在卡片里加一行“说明 + 控件”。"""
        row = QHBoxLayout()
        row.setSpacing(12)
        label = BodyLabel(text, card)
        label.setWordWrap(True)
        row.addWidget(label, 1)
        control.setParent(card)
        row.addWidget(control)
        card.body.addLayout(row)

    def _emit_option(self, key, value):
        """把控件变化转成设置信号；填充设置时忽略。"""
        if self._suspend_options:
            return
        self.optionChanged.emit(key, value)

    def set_busy(self, busy):
        """任务执行期间禁用本页按钮，子类按需覆盖。"""


class ClassroomGuardPage(ClassroomPane):
    """课堂防护：把只读策略注入学生端进程。"""

    TITLE = "课堂防护"

    def __init__(self, parent=None):
        super().__init__("classroomguard", parent)
        self.guard_enabled = False
        self._guard_pid = 0
        self._guard_detail = ""

    def _fill(self, parent):
        self.content.addWidget(self._build_guard_card(parent))

    def _build_guard_card(self, parent):
        """课堂防护卡片：把只读策略注入学生端进程。"""
        card = SectionCard(parent)
        header = QHBoxLayout()
        title = BodyLabel("课堂防护", card)
        setFont(title, 16)
        header.addWidget(title)
        header.addWidget(
            info_button(
                "启用后向学生端加载 guard DLL，可拦截监视、控制、关闭窗口和结束进程；"
                "“监控极域运行进程”开启时，教师启动程序会按“禁止极域运行进程”"
                "静默拒绝或弹确认框。"
                "不加载驱动，退出课堂助手或点“停止防护”即可卸载。",
                card,
            )
        )
        header.addStretch()
        self.guard_status = CaptionLabel("未启用", card)
        self._guard_tone = "neutral"
        apply_tone(self.guard_status, self._guard_tone)
        qconfig.themeChanged.connect(self._refresh_theme_tones)
        header.addWidget(self.guard_status)
        card.body.addLayout(header)

        self._guard_switches = []
        for flag, label in GUARD_ITEMS:
            switch = SwitchButton(card)
            # 勾选即保存策略位；已启用时服务会同步刷新 DLL 策略。
            switch.checkedChanged.connect(
                lambda checked: self._emit_option(
                    SETTINGS_GUARD_FLAGS, self._guard_flags()
                )
            )
            self._guard_switches.append((flag, switch))
            self._option_row(card, label, switch)

        self.hide_control_switch = SwitchButton(card)
        self.hide_control_switch.checkedChanged.connect(
            lambda checked: self._emit_option(
                SETTINGS_HIDE_CONTROL_WINDOW, bool(checked)
            )
        )
        self._option_row(card, "隐藏防护状态窗口", self.hide_control_switch)
        self.monitor_run_switch = SwitchButton(card)
        self.monitor_run_switch.setToolTip(
            "对应上游的“监控极域运行进程”：勾选时 CreateProcess 钩子始终评估 "
            "BandAllRunOp 或弹确认框；取消勾选等于 AllowAllRunOp，教师程序全部放行。"
        )
        self.monitor_run_switch.checkedChanged.connect(
            lambda checked: self._emit_option(SETTINGS_ALLOW_RUN, not bool(checked))
        )
        self._option_row(card, "监控极域运行进程", self.monitor_run_switch)
        self.band_all_run_switch = SwitchButton(card)
        self.band_all_run_switch.setToolTip(
            "对应上游的 BandAllRunOp：打开后除白名单与常见输入法/资源管理器外，"
            "教师程序静默拒绝，不弹确认框；关闭后改为逐条弹窗确认。"
        )
        self.band_all_run_switch.checkedChanged.connect(
            lambda checked: self._emit_option(SETTINGS_BAND_ALL_RUN, bool(checked))
        )
        self._option_row(card, "禁止极域运行进程", self.band_all_run_switch)
        self.startup_hook_switch = SwitchButton(card)
        self.startup_hook_switch.setToolTip(
            "对应上游的替换桩：把 GuardX86.dll 安装为极域目录下的 LibTDAjust.dll，"
            "学生端下次启动时自动带防护。通常可直接启用，若旧桩正被学生端加载而"
            "无法替换，请先结束学生端再试；关闭开关会恢复原组件。"
        )
        self.startup_hook_switch.checkedChanged.connect(
            lambda checked: self._emit_option(STARTUP_HOOK_SETTINGS_KEY, bool(checked))
        )
        self._option_row(card, "学生端启动时自动加载防护", self.startup_hook_switch)

        card.body.addWidget(CaptionLabel("启停防护", card))
        primary = QHBoxLayout()
        primary.setSpacing(8)
        self.guard_start_button = PrimaryPushButton(FIF.PLAY, "启用防护", card)
        self.guard_start_button.setMinimumHeight(34)
        self.guard_start_button.clicked.connect(
            lambda: self.guardRequested.emit(self._guard_flags())
        )
        primary.addWidget(self.guard_start_button)
        self.guard_stop_button = PushButton(FIF.CANCEL_MEDIUM, "停止防护", card)
        self.guard_stop_button.setMinimumHeight(34)
        self.guard_stop_button.setEnabled(False)
        self.guard_stop_button.clicked.connect(self.guardStopRequested.emit)
        primary.addWidget(self.guard_stop_button)
        primary.addStretch()
        card.body.addLayout(primary)

        self.guard_cancel_button = PushButton(FIF.CANCEL_MEDIUM, "取消当前操作", card)
        recovery = QHBoxLayout()
        recovery.setSpacing(8)
        self.guard_cancel_button.setMinimumHeight(34)
        self.guard_cancel_button.setToolTip(
            "当前会话结束后停止处理剩余会话；已经发往目标的调用会等待自身超时"
        )
        self.guard_cancel_button.hide()
        self.guard_cancel_button.clicked.connect(self.guardCancelRequested.emit)
        recovery.addWidget(self.guard_cancel_button)
        recovery.addStretch()
        card.body.addLayout(recovery)
        return card

    def _guard_flags(self):
        """把四个开关合成一个防护位掩码。

        上游“允许教师监视/控制”两个开关是允许语义，勾选表示去掉防护位；
        其余两个是禁止语义，勾选表示加上防护位。
        """
        flags = 0
        for flag, switch in self._guard_switches:
            checked = switch.isChecked()
            if flag in INVERTED_GUARD_FLAGS:
                if not checked:
                    flags |= flag
            elif checked:
                flags |= flag
        return flags

    def set_guard_state(self, enabled, flags=0, pid=None, detail=None):
        """刷新课堂防护的启用状态与按钮。

        Args:
            enabled: 当前是否有 Python 防护会话。
            flags: 当前生效的四个防护位。
            pid: 学生端进程号；None 表示沿用上次值，0 表示未知。
            detail: 钩子安装与策略来源摘要；None 表示沿用上次值，空串清除。
        """
        self.guard_enabled = bool(enabled)
        self._guard_tone = "ok" if enabled else "neutral"
        if enabled:
            if pid is not None:
                self._guard_pid = int(pid or 0)
            if detail is not None:
                self._guard_detail = str(detail or "")
            count = sum(1 for flag, _ in self._guard_switches if flags & flag)
            text = "已启用 %d 项" % count
            if self._guard_pid:
                text += " · 学生端 %d" % self._guard_pid
            if self._guard_detail:
                text += " · " + self._guard_detail
            self.guard_status.setText(text)
            apply_tone(self.guard_status, self._guard_tone)
        else:
            self._guard_pid = 0
            self._guard_detail = ""
            self.guard_status.setText("未启用")
            apply_tone(self.guard_status, self._guard_tone)
        self.guard_start_button.setEnabled(not enabled)
        self.guard_stop_button.setEnabled(enabled)

    def _refresh_theme_tones(self):
        refresh_tone(self.guard_status)

    def set_options(self, options):
        """把保存的防护位填进开关，不触发保存。"""
        self._suspend_options = True
        try:
            flags = int(options.get("guard_flags") or 0)
            for flag, switch in self._guard_switches:
                if flag in INVERTED_GUARD_FLAGS:
                    switch.setChecked(not bool(flags & flag))
                else:
                    switch.setChecked(bool(flags & flag))
            self.hide_control_switch.setChecked(
                bool(options.get("hide_control_window", True))
            )
            self.monitor_run_switch.setChecked(
                not bool(options.get("allow_run_operations", False))
            )
            self.band_all_run_switch.setChecked(
                bool(options.get("band_all_run_operations", True))
            )
            self.startup_hook_switch.setChecked(
                bool(options.get("startup_hook", False))
            )
        finally:
            self._suspend_options = False

    def set_busy(self, busy):
        """任务执行期间禁用防护按钮，恢复后按启用状态复位。"""
        if busy:
            self.guard_start_button.setEnabled(False)
            self.guard_stop_button.setEnabled(False)
            self.guard_cancel_button.show()
            self.guard_cancel_button.setEnabled(True)
            return
        self.guard_cancel_button.hide()
        self.guard_start_button.setEnabled(not self.guard_enabled)
        self.guard_stop_button.setEnabled(self.guard_enabled)


class ClassroomWindowConfigPage(ClassroomPane):
    """课堂窗口配置：对应上游的 AutoIncludeFullWindow、CKInterval 与 AllowGbTop。"""

    TITLE = "课堂窗口"

    def __init__(self, parent=None):
        super().__init__("classroomwindow", parent)

    def _fill(self, parent):
        card = SectionCard(parent)
        header = QHBoxLayout()
        title = BodyLabel("课堂窗口", card)
        setFont(title, 16)
        header.addWidget(title)
        header.addStretch()
        card.body.addLayout(header)

        self.auto_repair_switch = SwitchButton(card)
        self.auto_repair_switch.setToolTip(
            "对应上游的“启用控制器”：关闭后宿主不再定时扫描和修复课堂窗口，"
            "已打开的全屏/黑屏窗口保持现状；课堂防护本身不受影响。"
        )
        self.auto_repair_switch.checkedChanged.connect(
            lambda checked: self._emit_option(SETTINGS_AUTO_REPAIR, bool(checked))
        )
        self._option_row(card, "自动修复课堂窗口", self.auto_repair_switch)

        self.interval_box = ReadableSpinBox(card)
        self.interval_box.setRange(1, 10)
        self.interval_box.setSuffix(" 秒")
        self.interval_box.valueChanged.connect(
            lambda value: self._emit_option(SETTINGS_INTERVAL, int(value))
        )
        self._option_row(card, "窗口扫描间隔", self.interval_box)

        self.allow_top_switch = SwitchButton(card)
        self.allow_top_switch.checkedChanged.connect(
            lambda checked: self._emit_option(SETTINGS_ALLOW_TOP, bool(checked))
        )
        self._option_row(card, "允许广播窗口保持置顶", self.allow_top_switch)

        self.auto_include_switch = SwitchButton(card)
        self.auto_include_switch.checkedChanged.connect(
            lambda checked: self._emit_option(
                SETTINGS_INCLUDE_FULLSCREEN, bool(checked)
            )
        )
        self._option_row(card, "把铺满屏幕的其它窗口一起处理", self.auto_include_switch)

        self.content.addWidget(card)

    def set_options(self, options):
        """把保存的窗口设置填进控件，不触发保存。"""
        self._suspend_options = True
        try:
            for control, value in (
                (
                    self.auto_include_switch,
                    options.get("include_fullscreen", DEFAULT_INCLUDE_FULLSCREEN),
                ),
                (
                    self.allow_top_switch,
                    options.get("allow_top", DEFAULT_ALLOW_TOP),
                ),
                (
                    self.auto_repair_switch,
                    options.get("auto_repair", DEFAULT_AUTO_REPAIR),
                ),
            ):
                with QSignalBlocker(control):
                    control.setChecked(bool(value))
            with QSignalBlocker(self.interval_box):
                self.interval_box.setValue(
                    int(options.get("interval", DEFAULT_INTERVAL))
                )
        finally:
            self._suspend_options = False


class ClassroomPasswordPage(ClassroomPane):
    """解锁密码：读取并复制极域卸载/解锁密码。"""

    TITLE = "破解密码"

    def __init__(self, parent=None):
        super().__init__("classroompassword", parent)

    def _fill(self, parent):
        self.content.addWidget(self._build_password_card(parent))

    def _build_password_card(self, parent):
        """密码卡片：读取并复制极域解锁密码。"""
        card = SectionCard(parent)
        row = QHBoxLayout()
        row.setSpacing(12)
        row.addWidget(BodyLabel("破解密码", card))
        self.password_label = BodyLabel("未读取", card)
        self._password_tone = "neutral"
        apply_tone(self.password_label, self._password_tone)
        qconfig.themeChanged.connect(self._refresh_theme_tones)
        setFont(self.password_label, 16)
        row.addWidget(self.password_label)
        row.addStretch()
        self.read_password_button = PushButton(FIF.FINGERPRINT, "读取", card)
        self.read_password_button.setMinimumHeight(34)
        self.read_password_button.clicked.connect(lambda: self.passwordRequested.emit())
        row.addWidget(self.read_password_button)
        self.copy_password_button = tool_button(
            FIF.COPY,
            "复制破解密码",
            card,
            self._request_password_copy,
        )
        self.copy_password_button.setEnabled(False)
        row.addWidget(self.copy_password_button)
        card.body.addLayout(row)

        self.password_detail = CaptionLabel(
            "密码来自本机注册表，只读不改；读不到时会尝试解 Knock1。", card
        )
        self.password_detail.setWordWrap(True)
        card.body.addWidget(self.password_detail)
        self.force_knock_switch = CheckBox("强制按 Knock1 解密", card)
        self.force_knock_switch.setToolTip(
            "对应上游破解密码页的“强制 Knock 解密”：跳过 UninstallPasswd 明文，"
            "直接解密注册表里的 Knock1。旧版或明文异常时使用。"
        )
        card.body.addWidget(self.force_knock_switch)
        return card

    def _refresh_theme_tones(self):
        refresh_tone(self.password_label)

    def set_password(self, result):
        """显示读取到的密码或失败原因。"""
        password = result.get("password") or ""
        error = result.get("error") or ""
        self.password = password
        self._password_tone = "ok" if password else "warning"
        if password:
            self.password_label.setText(password)
            apply_tone(self.password_label, self._password_tone)
            source = (
                "注册表明文"
                if result.get("source") == "plain"
                else "注册表（明文或 Knock1 自动）"
                if result.get("source") == "auto"
                else "Knock1 解密"
            )
            self.password_detail.setText("来源：%s；只读，不修改注册表。" % source)
            self.copy_password_button.setEnabled(True)
        else:
            self.password_label.setText("未读取")
            apply_tone(self.password_label, self._password_tone)
            self.password_detail.setText(error or "点“读取”从本机注册表取密码。")
            self.copy_password_button.setEnabled(False)

    def set_busy(self, busy):
        """任务执行期间禁用读取按钮。"""
        self.read_password_button.setEnabled(not busy)

    def _request_password_copy(self):
        """有密码时把复制请求发给界面服务。"""
        if self.password:
            self.copyPasswordRequested.emit(self.password)


class ClassroomViews:
    """课堂助手三个标签页的集合，服务只跟它打交道。

    Attributes:
        guard: 课堂防护页，承载防护开关与启用按钮。
        window: 课堂窗口页，承载上游的三项窗口配置。
        password: 破解密码页，承载密码显示与读取按钮。
        pages: 三个页面的元组，按侧边栏标签顺序排列。
    """

    def __init__(self, guard, window, password):
        self.guard = guard
        self.window = window
        self.password = password
        self.pages = (guard, window, password)

    @property
    def force_knock(self):
        """密码页的“强制按 Knock1 解密”是否勾选。

        服务层拿到的是 ClassroomViews，不是 PasswordPage 本身；把访问器
        收在这里，避免再直接点到不存在的属性。
        """
        return bool(self.password.force_knock_switch.isChecked())

    def set_options(self, options):
        """把已保存的设置填进课堂防护页与课堂窗口页，不触发保存。"""
        self.guard.set_options(options)
        self.window.set_options(options)

    def set_busy(self, busy):
        """同时切换三个页面的忙碌状态。"""
        for page in self.pages:
            page.set_busy(busy)

    def set_guard_state(self, enabled, flags=0, pid=0, detail=""):
        """刷新课堂防护页的启用状态。"""
        self.guard.set_guard_state(enabled, flags, pid, detail)

    def set_action_status(self, text):
        """在课堂防护页显示当前后台动作的进度。"""
        self.guard.guard_status.setText(text)

    def set_password(self, result):
        """把读取结果显示到解锁密码页。"""
        self.password.set_password(result)
