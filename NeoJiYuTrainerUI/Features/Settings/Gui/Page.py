"""设置页：界面主题、窗口材质、日志等级、关闭行为与数据清理。"""

from PySide6.QtCore import QSignalBlocker, Qt, Signal, Slot
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    LineEdit,
    Pivot,
    PushButton,
    SmoothScrollArea,
    SwitchButton,
    Theme,
    getFont,
    qconfig,
)
from qfluentwidgets import FluentIcon as FIF

from NeoJiYuTrainer.Features.Classroom.Data import (
    DEFAULT_ALLOW_TOP,
    DEFAULT_INCLUDE_FULLSCREEN,
    DEFAULT_INTERVAL,
    SETTINGS_ALLOW_TOP,
    SETTINGS_INCLUDE_FULLSCREEN,
    SETTINGS_INTERVAL,
)
from NeoJiYuTrainer.Features.Logs.Data import LOG_LEVELS, normalize_log_level
from NeoJiYuTrainer.Features.Settings.Data import (
    DEFAULT_HOTKEY_FAKE_FULL,
    DEFAULT_HOTKEY_SHOW_HIDE,
    INJECT_MODE_LABELS,
    INJECT_MODES,
    KILL_MODE_LABELS,
    KILL_MODES,
    THEME_ACCENT_LABELS,
    THEME_ACCENTS,
    WINDOW_MATERIAL_LABELS,
    WINDOW_MATERIALS,
    normalize_inject_mode,
    normalize_kill_mode,
    normalize_theme_accent,
    normalize_window_material,
    window_material_available,
)
from NeoJiYuTrainer.Shared.Logs.Levels import FORCED_LEVEL
from NeoJiYuTrainerUI.Gui.Widgets.Common import (
    FluentComboBox,
    ReadableSpinBox,
    SectionCard,
    card_heading,
    clear_scroll_background,
    page_heading,
)
from NeoJiYuTrainerUI.Gui.Widgets.Page import Page

# 设置项标签用 13 像素：比卡片标题（BodyLabel 默认 14）小一档，
# 又比关于页的 CaptionLabel（12）大一点，保证中文小字仍清晰。
SETTING_LABEL_PIXELS = 13
HOTKEY_EDIT_WIDTH = 180


def setting_label(text, parent):
    """返回设置行左侧的标签，字号小于卡片标题。"""
    label = BodyLabel(text, parent)
    label.setFont(getFont(SETTING_LABEL_PIXELS))
    return label


class ThemeCard(SectionCard):
    """界面主题卡片：标题行加颜色模式、窗口材质两项设置。

    样式对齐关于页的仓库信息卡片，标题与设置行之间留出固定间距。
    """

    HEADING_GAP = 6

    def __init__(self, parent=None):
        # 行间距比普通卡片大一些，把颜色模式与窗口材质分成两组。
        super().__init__(parent, spacing=16, margins=(18, 12, 18, 12))
        self.setObjectName("settingsThemeCard")
        self.heading = BodyLabel("界面主题", self)
        self.body.addWidget(self.heading)
        self.body.addSpacing(self.HEADING_GAP)


class SettingsPage(Page):
    """集中放置全局开关，所有改动通过信号交给主窗口处理。"""

    themeRequested = Signal(object)
    themeColorRequested = Signal(str)
    materialRequested = Signal(str)
    closeBehaviorRequested = Signal(str)
    logLevelRequested = Signal(str)
    clearDataRequested = Signal()
    uninstallRequested = Signal()
    hotkeyRequested = Signal(str, str)
    driverRequested = Signal(str, int)
    advancedRequested = Signal(str, object)
    classroomOptionRequested = Signal(str, object)

    def __init__(
        self,
        log_store,
        close_behavior,
        window_material,
        theme_accent,
        show_hide_hotkey=DEFAULT_HOTKEY_SHOW_HIDE,
        fake_full_hotkey=DEFAULT_HOTKEY_FAKE_FULL,
        advanced=None,
        parent=None,
        classroom_options=None,
    ):
        super().__init__("settings", parent)
        self.log_store = log_store
        self.advanced = dict(advanced or {})
        self.advanced_switches = {}
        self.classroom_options = dict(classroom_options or {})
        self._suspend_classroom = False
        # 卡片总高度超过窗口可视区，整页改成滚动容器，控件才不会被压扁
        # （下拉框曾经被压到 9 像素，文字整行看不见）。
        self.vbox.setContentsMargins(0, 0, 0, 0)
        self.vbox.setSpacing(0)
        scroll = SmoothScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setObjectName("settingsScroll")
        bar_width = scroll.verticalScrollBar().sizeHint().width()
        host = QWidget(scroll)
        host.setObjectName("settingsContent")
        content = QVBoxLayout(host)
        content.setContentsMargins(28, 24, 28 + bar_width, 24)
        content.setSpacing(20)
        page_heading(content, "设置")

        self.theme_card = ThemeCard(self)
        theme_card = self.theme_card
        theme_row = QHBoxLayout()
        theme_row.addWidget(setting_label("颜色模式", self))
        theme_row.addStretch()
        self.theme_box = FluentComboBox(self)
        self.theme_box.addItems(["浅色", "深色", "跟随系统"])
        themes = [Theme.LIGHT, Theme.DARK, Theme.AUTO]
        # 配置被手改成未知值时退回“跟随系统”，避免设置页构造失败。
        current = qconfig.themeMode.value
        self.theme_box.setCurrentIndex(
            themes.index(current) if current in themes else 2
        )
        self.theme_box.setMinimumWidth(180)
        self.theme_box.setToolTip("颜色模式仅本次运行有效，重启后恢复浅色")
        self.theme_box.currentIndexChanged.connect(self._select_theme)
        theme_row.addWidget(self.theme_box)
        theme_card.body.addLayout(theme_row)

        material_row = QHBoxLayout()
        material_row.addWidget(setting_label("窗口材质", self))
        material_row.addStretch()
        self.material_box = FluentComboBox(self)
        for material in WINDOW_MATERIALS:
            self.material_box.addItem(
                WINDOW_MATERIAL_LABELS[material], userData=material
            )
        current_material = normalize_window_material(window_material)
        # 系统不支持时保留选项但置灰，让用户知道该项依赖系统能力。
        self.supported_materials = {
            material: window_material_available(material)
            for material in WINDOW_MATERIALS
        }
        for index, material in enumerate(WINDOW_MATERIALS):
            self.material_box.setItemEnabled(index, self.supported_materials[material])
        self.material_box.setCurrentIndex(WINDOW_MATERIALS.index(current_material))
        self.material_box.setMinimumWidth(180)
        self.material_box.setToolTip(
            "Mica 由系统按桌面壁纸采样；Acrylic 实时模糊窗口下方的内容，包括其他应用窗口"
        )
        self.material_box.currentIndexChanged.connect(self._select_material)
        material_row.addWidget(self.material_box)
        theme_card.body.addLayout(material_row)

        accent_row = QHBoxLayout()
        accent_row.addWidget(setting_label("主题色", self))
        accent_row.addStretch()
        self.accent_box = FluentComboBox(self)
        for accent in THEME_ACCENTS:
            self.accent_box.addItem(THEME_ACCENT_LABELS[accent], userData=accent)
        self.accent_box.setCurrentIndex(
            THEME_ACCENTS.index(normalize_theme_accent(theme_accent))
        )
        self.accent_box.setMinimumWidth(180)
        self.accent_box.setToolTip(
            "跟随系统时使用 Windows 设置里的强调色，切换系统强调色后回到窗口即同步"
        )
        self.accent_box.currentIndexChanged.connect(self._select_accent)
        accent_row.addWidget(self.accent_box)
        theme_card.body.addLayout(accent_row)
        content.addWidget(theme_card)

        settings_card = SectionCard(self, spacing=12, margins=(18, 12, 18, 12))
        settings_card.setObjectName("settingsBehaviorCard")
        card_heading(
            settings_card,
            "程序配置",
            "关掉窗口以后怎么走，以及记多少日志。",
            self,
        )
        close_row = QHBoxLayout()
        close_row.addWidget(setting_label("关闭时最小化到托盘", self))
        close_row.addStretch()
        self.close_behavior_switch = SwitchButton(self)
        self.close_behavior_switch.setAccessibleName("关闭时最小化到系统托盘")
        self.close_behavior_switch.setToolTip(
            "开启：关闭窗口后保留在系统托盘；关闭：直接退出应用"
        )
        self.close_behavior_switch.setOnText("")
        self.close_behavior_switch.setOffText("")
        self.close_behavior_switch.setSpacing(0)
        self.close_behavior_switch.label.hide()
        self.close_behavior_switch.setChecked(close_behavior == "tray")
        self.close_behavior_switch.checkedChanged.connect(self._select_close_behavior)
        close_row.addWidget(self.close_behavior_switch)
        settings_card.body.addLayout(close_row)

        log_row = QHBoxLayout()
        log_row.addWidget(setting_label("运行日志等级", self))
        log_row.addStretch()
        self.log_level_box = FluentComboBox(self)
        levels = [str(level) for level in LOG_LEVELS]
        self.log_level_box.addItems(levels)
        current = str(self.log_store.minimum_level)
        self.log_level_box.setCurrentIndex(
            levels.index(current) if current in levels else 0
        )
        self.log_level_box.setMinimumWidth(160)
        if FORCED_LEVEL:
            # 调试版本固定记录全部等级，下拉框留着只会让人以为能改。
            self.log_level_box.setEnabled(False)
            self.log_level_box.setToolTip(
                "调试版本固定记录 DEBUG 及以上的全部日志，无法调整"
            )
        self.log_level_box.currentIndexChanged.connect(self._select_log_level)
        log_row.addWidget(self.log_level_box)
        settings_card.body.addLayout(log_row)

        content.addWidget(settings_card)
        self.log_store.levelChanged.connect(self._log_level_changed)

        hotkey_card = SectionCard(self, spacing=12, margins=(18, 12, 18, 12))
        hotkey_card.setObjectName("settingsHotkeyCard")
        card_heading(
            hotkey_card,
            "快捷键",
            "留空表示禁用，格式如 Ctrl+Alt+D，保存后立即生效。",
            hotkey_card,
        )
        self.fake_full_hotkey_edit = LineEdit(hotkey_card)
        self.fake_full_hotkey_edit.setText(fake_full_hotkey)
        self.fake_full_hotkey_edit.setPlaceholderText(DEFAULT_HOTKEY_FAKE_FULL)
        self.fake_full_hotkey_edit.editingFinished.connect(
            lambda: self.hotkeyRequested.emit(
                "fake_full", self.fake_full_hotkey_edit.text().strip()
            )
        )
        fake_full_row = QHBoxLayout()
        fake_full_row.addWidget(setting_label("紧急全屏", hotkey_card))
        fake_full_row.addStretch()
        self.fake_full_hotkey_edit.setFixedWidth(HOTKEY_EDIT_WIDTH)
        fake_full_row.addWidget(self.fake_full_hotkey_edit)
        hotkey_card.body.addLayout(fake_full_row)
        self.show_hide_hotkey_edit = LineEdit(hotkey_card)
        self.show_hide_hotkey_edit.setText(show_hide_hotkey)
        self.show_hide_hotkey_edit.setPlaceholderText(DEFAULT_HOTKEY_SHOW_HIDE)
        self.show_hide_hotkey_edit.editingFinished.connect(
            lambda: self.hotkeyRequested.emit(
                "show_hide", self.show_hide_hotkey_edit.text().strip()
            )
        )
        show_hide_row = QHBoxLayout()
        show_hide_row.addWidget(setting_label("快速显示 / 隐藏窗口", hotkey_card))
        show_hide_row.addStretch()
        self.show_hide_hotkey_edit.setFixedWidth(HOTKEY_EDIT_WIDTH)
        show_hide_row.addWidget(self.show_hide_hotkey_edit)
        hotkey_card.body.addLayout(show_hide_row)
        content.addWidget(hotkey_card)

        window_card = SectionCard(self, spacing=12, margins=(18, 12, 18, 12))
        window_card.setObjectName("settingsClassroomWindowCard")
        card_heading(
            window_card,
            "课堂窗口",
            "对应上游配置窗口的 AutoIncludeFullWindow、CKInterval 与 AllowGbTop。",
            window_card,
        )
        self.auto_include_switch = SwitchButton(window_card)
        self.auto_include_switch.setOnText("")
        self.auto_include_switch.setOffText("")
        self.auto_include_switch.setSpacing(0)
        self.auto_include_switch.label.hide()
        self.auto_include_switch.setChecked(
            bool(
                self.classroom_options.get(
                    "include_fullscreen", DEFAULT_INCLUDE_FULLSCREEN
                )
            )
        )
        self.auto_include_switch.checkedChanged.connect(
            lambda checked: self._emit_classroom_option(
                SETTINGS_INCLUDE_FULLSCREEN, bool(checked)
            )
        )
        include_row = QHBoxLayout()
        include_row.addWidget(
            setting_label("把铺满屏幕的其它窗口一起处理", window_card)
        )
        include_row.addStretch()
        include_row.addWidget(self.auto_include_switch)
        window_card.body.addLayout(include_row)

        self.interval_box = ReadableSpinBox(window_card)
        self.interval_box.setRange(1, 10)
        self.interval_box.setSuffix(" 秒")
        self.interval_box.setValue(
            int(self.classroom_options.get("interval", DEFAULT_INTERVAL))
        )
        self.interval_box.valueChanged.connect(
            lambda value: self._emit_classroom_option(SETTINGS_INTERVAL, int(value))
        )
        interval_row = QHBoxLayout()
        interval_row.addWidget(setting_label("窗口扫描间隔", window_card))
        interval_row.addStretch()
        interval_row.addWidget(self.interval_box)
        window_card.body.addLayout(interval_row)

        self.allow_top_switch = SwitchButton(window_card)
        self.allow_top_switch.setOnText("")
        self.allow_top_switch.setOffText("")
        self.allow_top_switch.setSpacing(0)
        self.allow_top_switch.label.hide()
        self.allow_top_switch.setChecked(
            bool(self.classroom_options.get("allow_top", DEFAULT_ALLOW_TOP))
        )
        self.allow_top_switch.checkedChanged.connect(
            lambda checked: self._emit_classroom_option(
                SETTINGS_ALLOW_TOP, bool(checked)
            )
        )
        allow_top_row = QHBoxLayout()
        allow_top_row.addWidget(setting_label("允许广播窗口保持置顶", window_card))
        allow_top_row.addStretch()
        allow_top_row.addWidget(self.allow_top_switch)
        window_card.body.addLayout(allow_top_row)
        content.addWidget(window_card)

        driver_card = SectionCard(self, spacing=12, margins=(18, 12, 18, 12))
        driver_card.setObjectName("settingsDriverCard")
        card_heading(
            driver_card,
            "本软件驱动（可选）",
            "驱动可能不适用于较新的系统，出现蓝屏等故障时勾选「禁用内核驱动」。",
            driver_card,
        )
        self.driver_status_label = CaptionLabel(
            "未启用。驱动需要管理员权限与测试签名环境。", driver_card
        )
        self.driver_status_label.setWordWrap(True)
        driver_card.body.addWidget(self.driver_status_label)
        self._add_switch_rows(driver_card.body, self.DRIVER_SWITCHES, driver_card)
        driver_row = QHBoxLayout()
        self.driver_start_button = PushButton("安装并启用", driver_card)
        self.driver_start_button.setIcon(FIF.PLAY)
        self.driver_start_button.clicked.connect(
            lambda checked=False: self.driverRequested.emit("start", 0)
        )
        self.driver_stop_button = PushButton("停止并卸载", driver_card)
        self.driver_stop_button.setIcon(FIF.CANCEL_MEDIUM)
        self.driver_stop_button.clicked.connect(
            lambda checked=False: self.driverRequested.emit("stop", 0)
        )
        driver_row.addWidget(self.driver_start_button)
        driver_row.addWidget(self.driver_stop_button)
        driver_row.addStretch()
        self.driver_pid_edit = LineEdit(driver_card)
        self.driver_pid_edit.setPlaceholderText("PID")
        self.driver_pid_edit.setFixedWidth(90)
        self.driver_kill_button = PushButton("强杀", driver_card)
        self.driver_kill_button.clicked.connect(self._emit_driver_kill)
        driver_row.addWidget(self.driver_pid_edit)
        driver_row.addWidget(self.driver_kill_button)
        driver_card.body.addLayout(driver_row)
        content.addWidget(driver_card)

        content.addWidget(self._build_options_card())

        self.data_card = SectionCard(self, spacing=12, margins=(18, 12, 18, 12))
        data_card = self.data_card
        data_card.setObjectName("settingsDataCard")
        card_heading(
            data_card,
            "本地数据",
            "删除设备备注、界面设置与运行日志所在的 Data 文件夹。",
            data_card,
        )
        data_row = QHBoxLayout()
        data_row.addStretch()
        self.uninstall_button = PushButton("卸载软件", data_card)
        self.uninstall_button.setIcon(FIF.REMOVE)
        self.uninstall_button.clicked.connect(
            lambda checked=False: self.uninstallRequested.emit()
        )
        data_row.addWidget(self.uninstall_button, 0, Qt.AlignVCenter)
        self.clear_data_button = PushButton("清除数据", data_card)
        self.clear_data_button.setIcon(FIF.DELETE)
        self.clear_data_button.clicked.connect(
            lambda checked=False: self.clearDataRequested.emit()
        )
        data_row.addWidget(self.clear_data_button, 0, Qt.AlignVCenter)
        data_card.body.addLayout(data_row)
        content.addWidget(data_card)

        content.addStretch(1)
        scroll.setWidget(host)
        clear_scroll_background(scroll)
        self.vbox.addWidget(scroll)

    DRIVER_SWITCHES = (
        (
            "disable_driver",
            "禁用内核驱动",
            "不加载本程序的内核驱动，只用用户态方式工作",
        ),
        (
            "self_protect",
            "驱动层自我保护",
            "驱动加载期间一并保护本进程，被结束时由驱动拦下",
        ),
    )

    ADVANCED_SWITCHES = (
        (
            "auto_force_kill",
            "失联时自动重启主程序",
            "与上游 AutoForceKill 一致：开启后失联直接重启主程序并退出注入端；关闭时弹三选一对话框",
        ),
        (
            "show_tray_icon",
            "显示系统托盘图标",
            "关掉后托盘里不显示图标，仍可用快捷键唤出窗口",
        ),
        ("top_most", "本窗口置顶", "主窗口始终压在最前面，不会被其他窗口盖住"),
    )

    DEBUG_SWITCHES = (
        (
            "inject_master_helper",
            "同时注入 MasterHelper",
            "注入防护时一并处理 MasterHelper 进程；需同目录有 LibTDMaster.dll，"
            "失败只写日志，属于调试用途",
        ),
        (
            "inject_proc_helper",
            "同时注入 ProcHelper64",
            "注入防护时一并处理 64 位助手进程；校验与失败行为同上",
        ),
        (
            "disable_watchdog",
            "禁用看门狗",
            "不再定时发心跳，注入端也不再检测与主程序的联系",
        ),
        (
            "auto_guard",
            "启动时自动启用控制器",
            "程序一起来就接管学生端，与上游默认勾选的启用控制器一致",
        ),
    )

    def _add_switch_rows(self, layout, entries, parent):
        """按 (键, 标题, 提示) 三元组在一个布局里追加若干开关行。"""
        for key, title, tip in entries:
            row = QHBoxLayout()
            label = setting_label(title, parent)
            label.setToolTip(tip)
            row.addWidget(label, 1)
            switch = SwitchButton(parent)
            switch.setChecked(bool(self.advanced.get(key, False)))
            switch.setOnText("")
            switch.setOffText("")
            switch.setSpacing(0)
            switch.label.hide()
            switch.checkedChanged.connect(
                lambda checked, name=key: self.advancedRequested.emit(name, checked)
            )
            self.advanced_switches[key] = switch
            row.addWidget(switch, 0, Qt.AlignVCenter)
            layout.addLayout(row)

    def _combo_row(self, layout, parent, title, labels, index, signal_name, values):
        """加一行“标题 + 下拉框”，选中变化时发出 ``advancedRequested``。"""
        row = QHBoxLayout()
        row.addWidget(setting_label(title, parent), 1)
        box = FluentComboBox(parent)
        box.addItems(labels)
        box.setCurrentIndex(index)
        box.setMinimumWidth(240)
        box.currentIndexChanged.connect(
            lambda selected: self.advancedRequested.emit(signal_name, values[selected])
        )
        row.addWidget(box, 0, Qt.AlignVCenter)
        layout.addLayout(row)
        return box

    def _build_options_card(self):
        """构造“高级配置/调试”两个标签页，分组与上游配置窗口一致。"""
        card = SectionCard(self, spacing=12, margins=(18, 12, 18, 12))
        card.setObjectName("settingsOptionsCard")
        card_heading(
            card,
            "软件高级配置",
            "按“高级配置 / 调试”两个标签页分组，改动立即保存。",
            card,
        )
        pivot = Pivot(card)
        pivot.setObjectName("settingsOptionsPivot")
        pivot.setIndicatorLength(16)
        stack = QStackedWidget(card)
        advanced_page = QWidget(card)
        advanced_layout = QVBoxLayout(advanced_page)
        advanced_layout.setContentsMargins(0, 8, 0, 0)
        advanced_layout.setSpacing(12)
        self._add_switch_rows(advanced_layout, self.ADVANCED_SWITCHES, advanced_page)
        debug_page = QWidget(card)
        debug_layout = QVBoxLayout(debug_page)
        debug_layout.setContentsMargins(0, 8, 0, 0)
        debug_layout.setSpacing(12)
        current_kill = normalize_kill_mode(self.advanced.get("kill_mode"))
        self.kill_mode_box = self._combo_row(
            debug_layout,
            debug_page,
            "结束进程模式",
            [KILL_MODE_LABELS[mode] for mode in KILL_MODES],
            KILL_MODES.index(current_kill),
            "kill_mode",
            KILL_MODES,
        )
        current_inject = normalize_inject_mode(self.advanced.get("inject_mode"))
        self.inject_mode_box = self._combo_row(
            debug_layout,
            debug_page,
            "病毒注入模式",
            [INJECT_MODE_LABELS[mode] for mode in INJECT_MODES],
            INJECT_MODES.index(current_inject),
            "inject_mode",
            INJECT_MODES,
        )
        self._add_switch_rows(debug_layout, self.DEBUG_SWITCHES, debug_page)
        stack.addWidget(advanced_page)
        stack.addWidget(debug_page)
        pivot.addItem(routeKey="advanced", text="高级配置")
        pivot.addItem(routeKey="debug", text="调试")
        pivot.setCurrentItem("advanced")
        pivot.currentItemChanged.connect(
            lambda key: stack.setCurrentIndex(0 if key == "advanced" else 1)
        )
        card.body.addWidget(pivot)
        card.body.addWidget(stack)
        return card

    def set_advanced(self, options):
        """同步高级配置控件，供设置被外部改动后刷新界面。

        Args:
            options: 与 ``advanced_options`` 同结构的字典。
        """
        self.advanced = dict(options or {})
        for key, switch in self.advanced_switches.items():
            with QSignalBlocker(switch):
                switch.setChecked(bool(self.advanced.get(key, False)))
        with QSignalBlocker(self.kill_mode_box):
            mode = normalize_kill_mode(self.advanced.get("kill_mode"))
            self.kill_mode_box.setCurrentIndex(KILL_MODES.index(mode))
        with QSignalBlocker(self.inject_mode_box):
            inject = normalize_inject_mode(self.advanced.get("inject_mode"))
            self.inject_mode_box.setCurrentIndex(INJECT_MODES.index(inject))

    def _emit_classroom_option(self, key, value):
        """课堂窗口设置变化时转给主窗口保存。"""
        if self._suspend_classroom:
            return
        self.classroom_options[key] = value
        self.classroomOptionRequested.emit(key, value)

    def set_classroom_options(self, options):
        """同步课堂窗口设置控件，供清除数据后恢复默认值。"""
        self.classroom_options = dict(options or {})
        for control, value in (
            (
                self.auto_include_switch,
                self.classroom_options.get(
                    "include_fullscreen", DEFAULT_INCLUDE_FULLSCREEN
                ),
            ),
            (
                self.allow_top_switch,
                self.classroom_options.get("allow_top", DEFAULT_ALLOW_TOP),
            ),
        ):
            with QSignalBlocker(control):
                control.setChecked(bool(value))
        with QSignalBlocker(self.interval_box):
            self.interval_box.setValue(
                int(self.classroom_options.get("interval", DEFAULT_INTERVAL))
            )

    def _select_theme(self, index):
        self.themeRequested.emit([Theme.LIGHT, Theme.DARK, Theme.AUTO][index])

    def _select_accent(self, index):
        if 0 <= index < len(THEME_ACCENTS):
            self.themeColorRequested.emit(THEME_ACCENTS[index])

    def set_theme_accent(self, accent):
        """按当前配置同步主题色下拉框，期间屏蔽下拉框自身的信号。

        Args:
            accent: 当前生效的主题色标识。
        """
        index = THEME_ACCENTS.index(normalize_theme_accent(accent))
        if self.accent_box.currentIndex() == index:
            return
        with QSignalBlocker(self.accent_box):
            self.accent_box.setCurrentIndex(index)

    def _select_material(self, index):
        if 0 <= index < len(WINDOW_MATERIALS):
            self.materialRequested.emit(WINDOW_MATERIALS[index])

    def set_window_material(self, material):
        """按当前配置同步窗口材质下拉框，期间屏蔽下拉框自身的信号。

        Args:
            material: 当前生效的材质标识。
        """
        material = normalize_window_material(material)
        index = WINDOW_MATERIALS.index(material)
        if self.material_box.currentIndex() == index:
            return
        with QSignalBlocker(self.material_box):
            self.material_box.setCurrentIndex(index)

    def _select_close_behavior(self, checked):
        self.closeBehaviorRequested.emit("tray" if checked else "quit")

    def set_close_behavior(self, behavior):
        """按当前配置同步关闭行为开关，期间屏蔽开关自身的信号。

        Args:
            behavior: ``tray`` 表示最小化到托盘，其他值表示直接退出。
        """
        with QSignalBlocker(self.close_behavior_switch):
            self.close_behavior_switch.setChecked(behavior == "tray")

    def set_tray_available(self, available):
        """系统托盘不可用时禁用关闭行为开关并说明原因。"""
        if not available:
            with QSignalBlocker(self.close_behavior_switch):
                self.close_behavior_switch.setChecked(False)
        self.close_behavior_switch.setEnabled(available)
        self.close_behavior_switch.setToolTip(
            "开启：关闭窗口后保留在系统托盘；关闭：直接退出应用"
            if available
            else "系统托盘当前不可用，关闭窗口将直接退出"
        )

    def _select_log_level(self, index):
        if 0 <= index < len(LOG_LEVELS):
            self.logLevelRequested.emit(str(LOG_LEVELS[index]))

    @Slot(str)
    def _log_level_changed(self, level):
        normalized = str(normalize_log_level(level))
        levels = [str(level) for level in LOG_LEVELS]
        if normalized not in levels:
            return
        with QSignalBlocker(self.log_level_box):
            self.log_level_box.setCurrentIndex(levels.index(normalized))

    def _emit_driver_kill(self):
        text = self.driver_pid_edit.text().strip()
        try:
            pid = int(text)
        except ValueError:
            return
        if pid > 0:
            self.driverRequested.emit("kill", pid)

    def set_driver_status(self, text, active=False):
        """更新驱动状态文案与按钮可用性。"""
        self.driver_status_label.setText(text)
        self.driver_start_button.setEnabled(not active)
        self.driver_stop_button.setEnabled(active)

    def set_hotkeys(self, show_hide, fake_full):
        """同步热键输入框，供设置被外部重置后刷新界面。"""
        with QSignalBlocker(self.show_hide_hotkey_edit):
            self.show_hide_hotkey_edit.setText(show_hide)
        with QSignalBlocker(self.fake_full_hotkey_edit):
            self.fake_full_hotkey_edit.setText(fake_full)
