# SPDX-License-Identifier: GPL-3.0-or-later
"""设置页：界面主题、窗口材质、日志等级、关闭行为与数据清理。"""

from PySide6.QtCore import QSignalBlocker, Qt, Signal, Slot
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    LineEdit,
    PushButton,
    SmoothScrollArea,
    SwitchButton,
    Theme,
    qconfig,
)
from qfluentwidgets import FluentIcon as FIF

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
from NeoJiYuTrainerUI.Gui.Theme import apply_text_color
from NeoJiYuTrainerUI.Gui.Widgets.Common import (
    FluentComboBox,
    SectionCard,
    card_heading,
    clear_scroll_background,
    page_heading,
)
from NeoJiYuTrainerUI.Gui.Widgets.Page import Page

HOTKEY_EDIT_WIDTH = 180


def setting_label(text, parent):
    """返回设置行左侧的 Body 14px Regular 标签。"""
    return apply_text_color(BodyLabel(text, parent), "primary")


class ThemeCard(SectionCard):
    """界面主题卡片：标题行加颜色模式、窗口材质、主题色三项设置。

    样式对齐关于页的仓库信息卡片，标题与设置行之间留出固定间距。
    """

    HEADING_GAP = 6

    def __init__(self, parent=None):
        # 行间距比普通卡片大一些，把三项设置分成清晰的行。
        super().__init__(parent, spacing=16, margins=(18, 12, 18, 12))
        self.setObjectName("settingsThemeCard")
        self.heading = apply_text_color(BodyLabel("界面主题", self), "primary")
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
    advancedRequested = Signal(str, object)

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
    ):
        super().__init__("settings", parent)
        self.log_store = log_store
        self.advanced = dict(advanced or {})
        self.advanced_switches = {}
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
            "默认使用橙色；跟随系统时使用 Windows 设置里的强调色，切换系统强调色后回到窗口即同步"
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
            "设置关闭窗口后的行为和日志记录等级。",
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
            "留空可禁用快捷键；修改后立即生效。",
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

        self.advanced_card, self.debug_card = self._build_options_cards()
        content.addWidget(self.advanced_card)
        content.addWidget(self.debug_card)

        self.data_card = SectionCard(self, spacing=12, margins=(18, 12, 18, 12))
        data_card = self.data_card
        data_card.setObjectName("settingsDataCard")
        card_heading(
            data_card,
            "本地数据",
            "清除操作会删除设备备注、设置和运行日志。",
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

    ADVANCED_SWITCHES = (
        (
            "auto_force_kill",
            "失联时自动重启主程序",
            "开启后失联直接重启主程序并退出注入端；关闭时弹三选一对话框",
        ),
        (
            "show_tray_icon",
            "显示系统托盘图标",
            "关掉后托盘里不显示图标，仍可用快捷键唤出窗口",
        ),
        ("top_most", "本窗口置顶", "主窗口始终压在最前面，不会被其他窗口盖住"),
        (
            "user_self_protect",
            "启用用户态自保护（可选）",
            "在已注入防护的极域学生端/助手进程中拦截对本程序的结束操作，并由独立看门狗在异常退出后重启；"
            "防不了驱动级结束、管理员直接操作、直接系统调用或未被注入的进程",
        ),
    )

    DEBUG_SWITCHES = (
        (
            "inject_master_helper",
            "同时处理 MasterHelper 会话",
            "命令行连接课堂防护会话时一并处理已加载防护的 MasterHelper 进程；"
            "需同目录有 LibTDMaster.dll；启用用户态自保护时宿主也会自动注入助手进程",
        ),
        (
            "inject_proc_helper",
            "同时处理 ProcHelper64 会话",
            "命令行连接课堂防护会话时一并处理已加载防护的 64 位助手进程；"
            "校验与处理方式同上；启用用户态自保护时宿主也会自动注入助手进程",
        ),
        (
            "disable_watchdog",
            "禁用看门狗",
            "不再定时发心跳，注入端也不再检测与主程序的联系",
        ),
        (
            "auto_guard",
            "启动时自动启用控制器",
            "程序启动后自动建立防护；关闭后仍修复课堂窗口，但不再自动注入学生端",
        ),
    )

    def _add_switch_rows(self, layout, entries, parent):
        """按 (键, 标题, 提示) 三元组在一个布局里追加若干开关行。"""
        for key, title, tip in entries:
            row = QHBoxLayout()
            row.setSpacing(20)
            description = QVBoxLayout()
            description.setContentsMargins(0, 0, 0, 0)
            description.setSpacing(3)
            # WinUI SettingsCard：Header 为 Body 14 Regular，Description 为
            # Caption 12 Regular 且可换行；不要用 StrongBodyLabel 加粗设置项。
            title_label = setting_label(title, parent)
            title_label.setObjectName("settingLabel_" + key)
            title_label.setToolTip(tip)
            title_label.setAccessibleDescription(tip)
            detail_label = CaptionLabel(tip, parent)
            detail_label.setObjectName("settingDescription_" + key)
            detail_label.setWordWrap(True)
            apply_text_color(detail_label, "secondary")
            description.addWidget(title_label)
            description.addWidget(detail_label)
            row.addLayout(description, 1)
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
        row.setSpacing(20)
        description = QVBoxLayout()
        description.setContentsMargins(0, 0, 0, 0)
        description.setSpacing(3)
        title_label = setting_label(title, parent)
        title_label.setObjectName("settingLabel_" + signal_name)
        description.addWidget(title_label)
        hint = {
            "kill_mode": "默认尝试多种方式结束进程；温和模式会先使用常规方式。",
            "inject_mode": "选择连接已有防护会话时的调用方式。首次加载方式保持固定。",
        }[signal_name]
        detail_label = CaptionLabel(hint, parent)
        detail_label.setObjectName("settingDescription_" + signal_name)
        detail_label.setWordWrap(True)
        apply_text_color(detail_label, "secondary")
        description.addWidget(detail_label)
        row.addLayout(description, 1)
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

    def _build_options_cards(self):
        """把常用高级配置和排障选项分置在两个独立卡片中。"""
        advanced_card = SectionCard(self, spacing=16, margins=(18, 16, 18, 16))
        advanced_card.setObjectName("settingsAdvancedCard")
        card_heading(advanced_card, "高级配置", parent=advanced_card)
        advanced_layout = QVBoxLayout()
        advanced_layout.setSpacing(16)
        self._add_switch_rows(advanced_layout, self.ADVANCED_SWITCHES, advanced_card)
        advanced_card.body.addLayout(advanced_layout)

        debug_card = SectionCard(self, spacing=16, margins=(18, 16, 18, 16))
        debug_card.setObjectName("settingsDebugCard")
        card_heading(
            debug_card,
            "调试",
            "用于调整已有会话与进程操作的高级选项。",
            debug_card,
        )
        debug_layout = QVBoxLayout()
        debug_layout.setSpacing(16)
        current_kill = normalize_kill_mode(self.advanced.get("kill_mode"))
        self.kill_mode_box = self._combo_row(
            debug_layout,
            debug_card,
            "结束进程模式",
            [KILL_MODE_LABELS[mode] for mode in KILL_MODES],
            KILL_MODES.index(current_kill),
            "kill_mode",
            KILL_MODES,
        )
        current_inject = normalize_inject_mode(self.advanced.get("inject_mode"))
        self.inject_mode_box = self._combo_row(
            debug_layout,
            debug_card,
            "病毒注入模式",
            [INJECT_MODE_LABELS[mode] for mode in INJECT_MODES],
            INJECT_MODES.index(current_inject),
            "inject_mode",
            INJECT_MODES,
        )
        self._add_switch_rows(debug_layout, self.DEBUG_SWITCHES, debug_card)
        debug_card.body.addLayout(debug_layout)
        return advanced_card, debug_card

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

    def set_tray_available(self, available, tray_supported=None):
        """系统托盘不可用时禁用关闭行为与托盘图标开关，并说明原因。"""
        if not available:
            with QSignalBlocker(self.close_behavior_switch):
                self.close_behavior_switch.setChecked(False)
        self.close_behavior_switch.setEnabled(available)
        self.close_behavior_switch.setToolTip(
            "开启：关闭窗口后保留在系统托盘；关闭：直接退出应用"
            if available
            else "托盘图标未启用或系统托盘不可用，关闭窗口将直接退出"
        )
        if tray_supported is not None:
            switch = self.advanced_switches.get("show_tray_icon")
            if switch is not None:
                if not tray_supported:
                    with QSignalBlocker(switch):
                        switch.setChecked(False)
                    switch.setEnabled(False)
                    switch.setToolTip("当前系统托盘不可用，无法显示托盘图标")
                else:
                    switch.setEnabled(True)
                    switch.setToolTip("关掉后托盘里不显示图标，仍可用快捷键唤出窗口")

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

    def set_hotkeys(self, show_hide, fake_full):
        """同步热键输入框，供设置被外部重置后刷新界面。"""
        with QSignalBlocker(self.show_hide_hotkey_edit):
            self.show_hide_hotkey_edit.setText(show_hide)
        with QSignalBlocker(self.fake_full_hotkey_edit):
            self.fake_full_hotkey_edit.setText(fake_full)
