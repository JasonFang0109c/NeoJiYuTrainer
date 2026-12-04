"""课堂助手的三个标签页：课堂窗口、课堂防护与破解密码。"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QTableWidgetItem,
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
    setFont,
)
from qfluentwidgets import FluentIcon as FIF

from NeoJiYuTrainer.Features.Classroom.Data import (
    DEFAULT_ALLOW_TOP,
    DEFAULT_AUTO_REPAIR,
    DEFAULT_HIDE_BLACK_SCREEN,
    DEFAULT_INCLUDE_FULLSCREEN,
    GUARD_ITEMS,
    INTERVAL_RANGE,
    INVERTED_GUARD_FLAGS,
    SETTINGS_ALLOW_RUN,
    SETTINGS_ALLOW_TOP,
    SETTINGS_AUTO_REPAIR,
    SETTINGS_BAND_ALL_RUN,
    SETTINGS_GUARD_FLAGS,
    SETTINGS_HIDE_BLACK_SCREEN,
    SETTINGS_HIDE_CONTROL_WINDOW,
    SETTINGS_INCLUDE_FULLSCREEN,
    SETTINGS_INTERVAL,
)
from NeoJiYuTrainerUI.Gui.Theme import tone_color
from NeoJiYuTrainerUI.Gui.Widgets.Common import (
    ReadableSpinBox,
    SectionCard,
    clear_scroll_background,
    hint_row,
    info_button,
    page_heading,
    tool_button,
)
from NeoJiYuTrainerUI.Gui.Widgets.Page import Page, table_widget

WINDOW_COLUMNS = ("窗口", "类型", "进程号", "状态")
KIND_LABELS = {
    "broadcast": "广播",
    "black": "黑屏",
    "fullscreen": "全屏窗口",
}


class ClassroomPane(Page):
    """三个标签页共用的骨架：信号、滚动容器与设置项转发。

    每个标签页都带一整套同名信号，服务接上全部页面后只会收到被点击那个
    页面发出的信号；这样拆分标签页不需要服务判断当前显示的是哪一页。

    Attributes:
        windows: 当前展示的课堂窗口记录，只有课堂窗口页会用到。
        fake_full_enabled: 假全屏当前是否开启。
        topmost_enabled: 广播窗口是否被本页置顶。
        password: 最近一次读取到的破解密码，空串表示没读到。
    """

    refreshRequested = Signal()
    repairRequested = Signal()
    fakeFullRequested = Signal(bool)
    topmostRequested = Signal(bool)
    passwordRequested = Signal()
    copyPasswordRequested = Signal(str)
    # 设置项以键值对发出，键取自 Data.py 的 SETTINGS_* 常量。
    optionChanged = Signal(str, object)
    guardRequested = Signal(int)
    guardStopRequested = Signal()
    guardBoomRequested = Signal()
    guardForceStopRequested = Signal()
    netFilterRequested = Signal()
    guardCancelRequested = Signal()
    # 标签页被切换显示时才轮询，隐藏后不再占用后台线程。
    activated = Signal()
    deactivated = Signal()

    TITLE = ""

    def __init__(self, name, parent=None):
        super().__init__(name, parent)
        self.windows = []
        self.fake_full_enabled = False
        self.topmost_enabled = False
        self.password = ""
        self.guard_flags = 0
        self.guard_enabled = False
        self.busy = False
        self.injected = False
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
        """在卡片里加一行“说明 + 控件”。”"""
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

    # ---- 可见性 -----------------------------------------------------------

    def showEvent(self, event):
        """标签页显示时通知服务开始轮询。"""
        super().showEvent(event)
        self.activated.emit()

    def hideEvent(self, event):
        """标签页隐藏时停止轮询。"""
        self.deactivated.emit()
        super().hideEvent(event)


class ClassroomWindowPage(ClassroomPane):
    """课堂窗口：窗口列表、修复按钮与自动看护规则。"""

    TITLE = "课堂窗口"

    def __init__(self, parent=None):
        super().__init__("classroom", parent)

    def _fill(self, parent):
        self.content.addWidget(self._build_window_card(parent))
        self.content.addWidget(self._build_option_card(parent))

    # ---- 布局 -------------------------------------------------------------

    def _build_window_card(self, parent):
        """窗口卡片：列表、修复按钮与假全屏、置顶开关。"""
        card = SectionCard(parent)
        header = QHBoxLayout()
        title = BodyLabel("课堂窗口", card)
        setFont(title, 16)
        header.addWidget(title)
        header.addWidget(
            info_button(
                "修复只改窗口样式，由注入学生端的 DLL 执行（对应上游的"
                " FixWindow）：先去“课堂防护”里启用防护，这里才会出现窗口。"
                "需要反监视、防控制时同样在那一页开关。",
                card,
            )
        )
        header.addStretch()
        self.refresh_button = tool_button(
            FIF.SYNC,
            "重新扫描课堂窗口",
            card,
            lambda: self.refreshRequested.emit(),
        )
        header.addWidget(self.refresh_button)
        card.body.addLayout(header)

        self.table = table_widget(list(WINDOW_COLUMNS), card)
        self.table.setColumnWidth(0, 240)
        self.table.setColumnWidth(1, 96)
        self.table.setColumnWidth(2, 96)
        self.table.setMinimumHeight(170)
        card.body.addWidget(self.table, 1)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.repair_button = PrimaryPushButton(FIF.VIEW, "立即修复", card)
        self.repair_button.setMinimumHeight(34)
        self.repair_button.setToolTip("把广播窗口恢复成可移动、可缩放的普通窗口")
        self.repair_button.clicked.connect(lambda: self.repairRequested.emit())
        buttons.addWidget(self.repair_button)

        self.fake_full_button = PushButton(FIF.FULL_SCREEN, "开启假全屏", card)
        self.fake_full_button.setMinimumHeight(34)
        self.fake_full_button.setToolTip("临时铺满屏幕但不进入真正的全屏模式")
        self.fake_full_button.clicked.connect(
            lambda: self.fakeFullRequested.emit(not self.fake_full_enabled)
        )
        buttons.addWidget(self.fake_full_button)

        self.topmost_button = PushButton(FIF.PIN, "窗口置顶", card)
        self.topmost_button.setMinimumHeight(34)
        self.topmost_button.setToolTip("让广播窗口保持在其他窗口之上")
        self.topmost_button.clicked.connect(
            lambda: self.topmostRequested.emit(not self.topmost_enabled)
        )
        buttons.addWidget(self.topmost_button)
        buttons.addStretch()
        card.body.addLayout(buttons)
        return card

    def _build_option_card(self, parent):
        """看护设置卡片：自动看护、轮询间隔与三条窗口处理规则。"""
        card = SectionCard(parent)
        title = BodyLabel("自动看护", card)
        setFont(title, 16)
        card.body.addWidget(title)

        self.auto_switch = SwitchButton(card)
        self.auto_switch.setOnText("已开启")
        self.auto_switch.setOffText("已关闭")
        self.auto_switch.setChecked(DEFAULT_AUTO_REPAIR)
        self.auto_switch.checkedChanged.connect(
            lambda checked: self._emit_option(SETTINGS_AUTO_REPAIR, checked)
        )
        self._option_row(
            card,
            "在后台定时修复广播窗口",
            self.auto_switch,
        )

        self.interval_box = ReadableSpinBox(card)
        low, high = INTERVAL_RANGE
        self.interval_box.setRange(low, high)
        self.interval_box.setSuffix(" 秒")
        self.interval_box.setFixedWidth(150)
        self.interval_box.valueChanged.connect(
            lambda value: self._emit_option(SETTINGS_INTERVAL, value)
        )
        self._option_row(card, "自动看护间隔", self.interval_box)

        self.allow_top_switch = SwitchButton(card)
        self.allow_top_switch.setChecked(DEFAULT_ALLOW_TOP)
        self.allow_top_switch.checkedChanged.connect(
            lambda checked: self._emit_option(SETTINGS_ALLOW_TOP, checked)
        )
        self._option_row(
            card,
            "允许屏幕广播窗口置顶",
            self.allow_top_switch,
        )

        self.include_fullscreen_switch = SwitchButton(card)
        self.include_fullscreen_switch.setChecked(DEFAULT_INCLUDE_FULLSCREEN)
        self.include_fullscreen_switch.checkedChanged.connect(
            lambda checked: self._emit_option(SETTINGS_INCLUDE_FULLSCREEN, checked)
        )
        self._option_row(
            card,
            "把铺满屏幕的其它窗口一起处理",
            self.include_fullscreen_switch,
        )

        self.hide_black_switch = SwitchButton(card)
        self.hide_black_switch.setChecked(DEFAULT_HIDE_BLACK_SCREEN)
        self.hide_black_switch.checkedChanged.connect(
            lambda checked: self._emit_option(SETTINGS_HIDE_BLACK_SCREEN, checked)
        )
        self._option_row(card, "隐藏黑屏安静窗口", self.hide_black_switch)
        return card

    # ---- 状态刷新 ---------------------------------------------------------

    def set_snapshot(self, snapshot):
        """按一次完整状态快照刷新页面。

        Args:
            snapshot: ``classroom.service.snapshot`` 的返回值。
        """
        options = snapshot.get("options") or {}
        if options:
            self.set_options(options)
        self.injected = bool(snapshot.get("injected"))
        self.windows = snapshot.get("windows") or []
        self._fill_table()
        self._sync_actions()

    def _fill_table(self):
        """把窗口记录写进表格，状态列组合出全屏、置顶与待修复。"""
        signature = tuple(
            (
                str(window.get("title", "")),
                str(window.get("kind", "")),
                int(window.get("pid", 0)),
                bool(window.get("visible")),
                bool(window.get("fullscreen")),
                bool(window.get("topmost")),
                bool(window.get("sizable")),
            )
            for window in self.windows
        )
        if getattr(self, "_window_signature", None) == signature:
            return
        self._window_signature = signature
        self.table.setRowCount(len(self.windows))
        for row, window in enumerate(self.windows):
            if window["kind"] == "black":
                state = "已隐藏" if not window["visible"] else "待隐藏"
            else:
                parts = []
                if window["fullscreen"]:
                    parts.append("全屏")
                if window["topmost"]:
                    parts.append("置顶")
                if window["sizable"]:
                    parts.append("窗口化")
                state = "、".join(parts) or "待修复"
            values = (
                window["title"],
                KIND_LABELS.get(window["kind"], window["kind"]),
                str(window["pid"]),
                state,
            )
            for column, value in enumerate(values):
                cell = QTableWidgetItem(value)
                if column == 3 and state in ("待修复", "待隐藏", "全屏"):
                    cell.setForeground(tone_color("warning"))
                self.table.setItem(row, column, cell)
            self.table.setRowHeight(row, 38)

    def set_options(self, options):
        """把设置值填进控件，不触发保存。"""
        self._suspend_options = True
        try:
            self.auto_switch.setChecked(bool(options.get("auto_repair")))
            self.interval_box.setValue(int(options.get("interval", 3)))
            self.allow_top_switch.setChecked(bool(options.get("allow_top")))
            self.include_fullscreen_switch.setChecked(
                bool(options.get("include_fullscreen"))
            )
            self.hide_black_switch.setChecked(bool(options.get("hide_black_screen")))
        finally:
            self._suspend_options = False

    def set_fake_full(self, enabled):
        """刷新假全屏按钮文案与图标。"""
        self.fake_full_enabled = bool(enabled)
        if enabled:
            self.fake_full_button.setText("还原窗口")
            self.fake_full_button.setIcon(FIF.BACK_TO_WINDOW)
        else:
            self.fake_full_button.setText("开启假全屏")
            self.fake_full_button.setIcon(FIF.FULL_SCREEN)

    def set_topmost(self, enabled):
        """刷新置顶按钮文案与图标。"""
        self.topmost_enabled = bool(enabled)
        if enabled:
            self.topmost_button.setText("取消置顶")
            self.topmost_button.setIcon(FIF.UNPIN)
        else:
            self.topmost_button.setText("窗口置顶")
            self.topmost_button.setIcon(FIF.PIN)

    def set_busy(self, busy):
        """任务执行期间禁用本页按钮，避免重复触发。"""
        self.busy = bool(busy)
        self.refresh_button.setEnabled(not self.busy)
        self._sync_actions()

    def _sync_actions(self):
        """没有注入 DLL 时禁用三个动作按钮，修复只能由 DLL 完成。"""
        enabled = self.injected and not self.busy
        for button in (
            self.repair_button,
            self.fake_full_button,
            self.topmost_button,
        ):
            button.setEnabled(enabled)


class ClassroomGuardPage(ClassroomPane):
    """课堂防护：把只读策略注入学生端进程。"""

    TITLE = "课堂防护"

    def __init__(self, parent=None):
        super().__init__("classroomguard", parent)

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

        card.body.addSpacing(4)
        card.body.addWidget(
            hint_row(
                "应急处理",
                "只在上面的按钮不管用时才用：“爆破注入端”只发通知让 DLL 自己退出，"
                "“强制卸载注入端”先爆破再调用卸载导出，两者都要二次确认。",
                card,
            )
        )
        recovery = QHBoxLayout()
        recovery.setSpacing(8)
        self.guard_boom_button = PushButton(FIF.BROOM, "爆破注入端", card)
        self.guard_boom_button.setMinimumHeight(34)
        self.guard_boom_button.setEnabled(False)
        self.guard_boom_button.setToolTip(
            "通知注入的 DLL 走失联自杀路径，模拟与桌面端失去联系；"
            "只发通知，不卸载这里的会话。"
        )
        self.guard_boom_button.clicked.connect(self.guardBoomRequested.emit)
        recovery.addWidget(self.guard_boom_button)
        self.guard_force_stop_button = PushButton(FIF.REMOVE, "强制卸载注入端", card)
        self.guard_force_stop_button.setMinimumHeight(34)
        self.guard_force_stop_button.setEnabled(False)
        self.guard_force_stop_button.setToolTip(
            "先爆破再强制卸载：DLL 拒绝卸载或学生端卡死时仍然清理本地句柄与共享内存。"
        )
        self.guard_force_stop_button.clicked.connect(self.guardForceStopRequested.emit)
        recovery.addWidget(self.guard_force_stop_button)
        self.netfilter_button = PushButton(FIF.DELETE, "解除网络控制", card)
        self.netfilter_button.setMinimumHeight(34)
        self.netfilter_button.setToolTip(
            "停止并删除极域安装的 TDNetFilter 服务；没有安装时只提示，不会报错。"
        )
        self.netfilter_button.clicked.connect(self.netFilterRequested.emit)
        recovery.addWidget(self.netfilter_button)
        self.guard_cancel_button = PushButton(FIF.CANCEL_MEDIUM, "取消当前操作", card)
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
        """把五个开关合成一个防护位掩码。

        上游“允许教师监视/控制”两个开关是允许语义，勾选表示去掉防护位；
        其余三个是禁止语义，勾选表示加上防护位。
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

    def set_guard_state(self, enabled, flags=0, pid=0):
        """刷新课堂防护的启用状态与按钮。"""
        self.guard_enabled = bool(enabled)
        self.guard_flags = int(flags)
        if enabled:
            count = sum(1 for flag, _ in self._guard_switches if flags & flag)
            text = "已启用 %d 项" % count
            if pid:
                text += " · 学生端 %d" % pid
            self.guard_status.setText(text)
            self.guard_status.setStyleSheet("color: %s;" % tone_color("ok").name())
        else:
            self.guard_status.setText("未启用")
            self.guard_status.setStyleSheet("color: %s;" % tone_color("neutral").name())
        self.guard_start_button.setEnabled(not enabled)
        self.guard_stop_button.setEnabled(enabled)
        self.guard_boom_button.setEnabled(enabled)
        self.guard_force_stop_button.setEnabled(enabled)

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
        finally:
            self._suspend_options = False

    def set_busy(self, busy):
        """任务执行期间禁用防护按钮，恢复后按启用状态复位。"""
        if busy:
            self.guard_start_button.setEnabled(False)
            self.guard_stop_button.setEnabled(False)
            self.guard_boom_button.setEnabled(False)
            self.guard_force_stop_button.setEnabled(False)
            self.guard_cancel_button.show()
            self.guard_cancel_button.setEnabled(True)
            return
        self.guard_cancel_button.hide()
        self.guard_start_button.setEnabled(not self.guard_enabled)
        self.guard_stop_button.setEnabled(self.guard_enabled)
        self.guard_boom_button.setEnabled(self.guard_enabled)
        self.guard_force_stop_button.setEnabled(self.guard_enabled)


class ClassroomPasswordPage(ClassroomPane):
    """解锁密码：读取并复制极域卸载/解锁密码。"""

    TITLE = "破解极域的密码"

    def __init__(self, parent=None):
        super().__init__("classroompassword", parent)

    def _fill(self, parent):
        self.content.addWidget(self._build_password_card(parent))

    def _build_password_card(self, parent):
        """密码卡片：读取并复制极域解锁密码。"""
        card = SectionCard(parent)
        row = QHBoxLayout()
        row.setSpacing(12)
        row.addWidget(BodyLabel("破解极域的密码", card))
        self.password_label = BodyLabel("未读取", card)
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

    def set_password(self, result):
        """显示读取到的密码或失败原因。"""
        password = result.get("password") or ""
        error = result.get("error") or ""
        self.password = password
        if password:
            self.password_label.setText(password)
            self.password_label.setStyleSheet("color: %s;" % tone_color("ok").name())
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
            self.password_label.setStyleSheet(
                "color: %s;" % tone_color("warning").name()
            )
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

    拆分标签页后页面不再是一个对象，服务侧仍然按“填设置、刷快照、置忙”
    这些用途调用，由这里分派到具体标签页。

    Attributes:
        window: 课堂窗口页，承载表格、修复按钮与看护设置。
        guard: 课堂防护页，承载防护开关与启用按钮。
        password: 解锁密码页，承载密码显示与读取按钮。
        pages: 三个页面的元组，按侧边栏标签顺序排列。
    """

    def __init__(self, window, guard, password):
        self.window = window
        self.guard = guard
        self.password = password
        self.pages = (window, guard, password)

    @property
    def force_knock(self):
        """密码页的“强制按 Knock1 解密”是否勾选。

        服务层拿到的是 ClassroomViews，不是 PasswordPage 本身；把访问器
        收在这里，避免再直接点到不存在的属性。
        """
        return bool(self.password.force_knock_switch.isChecked())

    def set_options(self, options):
        """把已保存的设置填进两个页面，不触发保存。"""
        self.window.set_options(options)
        self.guard.set_options(options)

    def set_snapshot(self, snapshot):
        """把一次状态快照交给课堂窗口页。"""
        self.window.set_snapshot(snapshot)

    def set_busy(self, busy):
        """同时切换三个页面的忙碌状态。"""
        for page in self.pages:
            page.set_busy(busy)

    def set_fake_full(self, enabled):
        """刷新课堂窗口页的假全屏按钮。"""
        self.window.set_fake_full(enabled)

    def set_topmost(self, enabled):
        """刷新课堂窗口页的置顶按钮。"""
        self.window.set_topmost(enabled)

    def set_guard_state(self, enabled, flags=0, pid=0):
        """刷新课堂防护页的启用状态。"""
        self.guard.set_guard_state(enabled, flags, pid)

    def set_action_status(self, text):
        """在课堂防护页显示当前后台动作的进度。"""
        self.guard.guard_status.setText(text)

    def set_password(self, result):
        """把读取结果显示到解锁密码页。"""
        self.password.set_password(result)
