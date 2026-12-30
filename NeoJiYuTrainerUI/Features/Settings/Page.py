# SPDX-License-Identifier: GPL-3.0-or-later
"""设置页：界面主题、窗口材质、日志等级、关闭行为、调试选项与数据清理。"""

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

MAC_OVERRIDE_HINT = (
    "解决换电脑后连不上教师端的问题；"
    "开启后每次开机自动使用当前联网网卡的物理地址（MAC），"
    "需要管理员权限，重启极域后生效"
)

MAC_OVERRIDE_TOOLTIP = (
    "Windows To Go 更换电脑或存在虚拟网卡时，极域可能误报网卡地址。"
    "开启后注册开机任务，每次开机按当前联网物理网卡更新极域使用的 MAC；"
    "关闭时恢复极域配置并清理任务、脚本和注册表项，"
    "已有其他 VMTDMAC 配置时拒绝覆盖"
)

# 可见说明保持一句话，较长的限制条件放在悬停提示里。
SETTING_TOOLTIPS = {
    "auto_force_kill": (
        "开启后与课堂防护断开时直接重启本软件并退出防护；"
        "关闭时弹窗选择重启本软件、结束极域学生端或暂不处理，7 秒后默认重启"
    ),
    "user_self_protect": (
        "在已开启课堂防护的极域学生端及辅助程序中，阻止它们用常见方式结束本软件；"
        "本软件异常退出后会自动重启。驱动级结束、管理员直接操作、直接系统调用"
        "或未受防护的进程仍可能结束本软件"
    ),
    "inject_master_helper": (
        "命令行连接课堂防护会话时，一并处理已加载防护的 MasterHelper 进程；"
        "需同目录有 LibTDMaster.dll；启用用户态自保护时也会自动处理该辅助进程"
    ),
    "inject_proc_helper": (
        "命令行连接课堂防护会话时，一并处理已加载防护的 64 位 ProcHelper64 进程；"
        "校验与处理方式同 MasterHelper，启用用户态自保护时也会自动处理"
    ),
    "disable_watchdog": (
        "关闭后不再定时发心跳，防护端也不再检测与本软件的联系；"
        "失联时不会按“失联时自动重启主程序”处理"
    ),
    "auto_guard": (
        "程序启动后自动为运行中的极域学生端开启防护；关闭后仍自动修复课堂窗口，"
        "需要时可在课堂防护页手动开启"
    ),
}

COMBO_TOOLTIPS = {
    "kill_mode": (
        "默认会尝试多种方式结束进程；“温和”模式先使用常规方式。"
        "两者失败后都会尝试让目标自行退出，关键系统进程会被拒绝"
    ),
    "inject_mode": (
        "只在连接已有防护会话时生效；极域学生端首次加载防护的方式保持固定。"
        "可选自动、远程线程、原生线程等方式"
    ),
}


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
    macOverrideRequested = Signal(bool)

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
        self.theme_box.setToolTip("仅本次运行有效，重启后恢复浅色。")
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
        self.material_box.setToolTip("云母按桌面壁纸取色；亚克力会模糊窗口后方的内容。")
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
        self.accent_box.setToolTip("默认橙色；跟随系统时使用 Windows 的强调色。")
        self.accent_box.currentIndexChanged.connect(self._select_accent)
        accent_row.addWidget(self.accent_box)
        theme_card.body.addLayout(accent_row)
        content.addWidget(theme_card)

        settings_card = SectionCard(self, spacing=12, margins=(18, 12, 18, 12))
        settings_card.setObjectName("settingsBehaviorCard")
        card_heading(
            settings_card,
            "程序配置",
            "调整关闭窗口的方式和日志详细程度。",
            self,
        )
        close_row = QHBoxLayout()
        close_row.addWidget(setting_label("关闭时最小化到托盘", self))
        close_row.addStretch()
        self.close_behavior_switch = SwitchButton(self)
        self.close_behavior_switch.setAccessibleName("关闭时最小化到系统托盘")
        self.close_behavior_switch.setToolTip(
            "开启后关闭窗口只在右下角托盘保留；关闭则直接退出本软件。"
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
        self.log_level_box.setToolTip("记录越详细，日志文件越大；一般保持默认即可。")
        if FORCED_LEVEL:
            # 调试版本固定记录全部等级，下拉框留着只会让人以为能改。
            self.log_level_box.setEnabled(False)
            self.log_level_box.setToolTip("调试版本固定记录全部日志，无法调整。")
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
            "留空即禁用对应快捷键，修改后立即生效。",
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
            "清除会删除已保存的地址、设置和日志，无法恢复。",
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
            "开启后，防护连接断开时自动重启本软件；关闭时弹窗询问怎么处理。",
        ),
        (
            "show_tray_icon",
            "显示系统托盘图标",
            "关闭后右下角不再显示托盘图标，仍可用快捷键呼出窗口。",
        ),
        ("top_most", "本窗口置顶", "让本窗口始终显示在其他窗口上方。"),
        (
            "user_self_protect",
            "启用用户态自保护（可选）",
            "开启课堂防护后，阻止极域结束本软件，异常退出后自动重启；"
            "管理员强制结束等少数情况除外。",
        ),
    )

    DEBUG_SWITCHES = (
        (
            "inject_master_helper",
            "同时处理 MasterHelper 会话",
            "用命令行连接已开启的课堂防护时，同时处理极域的 MasterHelper 辅助进程；"
            "一般无需开启。",
        ),
        (
            "inject_proc_helper",
            "同时处理 ProcHelper64 会话",
            "用命令行连接已开启的课堂防护时，同时处理 64 位 ProcHelper64 辅助进程；"
            "一般无需开启。",
        ),
        (
            "disable_watchdog",
            "禁用看门狗",
            "停止本软件与课堂防护之间的定时连接检查；一般无需开启。",
        ),
        (
            "auto_guard",
            "启动时自动启用控制器",
            "启动本软件后自动开启课堂防护；关闭后仍修复课堂窗口，但需手动开启防护。",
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
            details = SETTING_TOOLTIPS.get(key, tip)
            title_label.setToolTip(details)
            title_label.setAccessibleDescription(details)
            detail_label = CaptionLabel(tip, parent)
            detail_label.setObjectName("settingDescription_" + key)
            detail_label.setWordWrap(True)
            detail_label.setToolTip(details)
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
            "kill_mode": "选择结束目标程序时使用的方式；一般保持默认即可。",
            "inject_mode": "选择加载防护时使用的方式；一般保持默认即可。",
        }[signal_name]
        details = COMBO_TOOLTIPS.get(signal_name, hint)
        title_label.setToolTip(details)
        title_label.setAccessibleDescription(details)
        detail_label = CaptionLabel(hint, parent)
        detail_label.setObjectName("settingDescription_" + signal_name)
        detail_label.setWordWrap(True)
        detail_label.setToolTip(details)
        apply_text_color(detail_label, "secondary")
        description.addWidget(detail_label)
        row.addLayout(description, 1)
        box = FluentComboBox(parent)
        box.addItems(labels)
        box.setCurrentIndex(index)
        box.setMinimumWidth(240)
        box.setToolTip(details)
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
            "排查异常时使用的进程和兼容选项，一般保持默认即可。",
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
        mac_row = QHBoxLayout()
        mac_row.setSpacing(20)
        mac_description = QVBoxLayout()
        mac_description.setContentsMargins(0, 0, 0, 0)
        mac_description.setSpacing(3)
        self.mac_override_title = setting_label("自动上报物理网卡 MAC", debug_card)
        self.mac_override_title.setObjectName("settingLabel_mac_override")
        self.mac_override_title.setToolTip(MAC_OVERRIDE_TOOLTIP)
        self.mac_override_title.setAccessibleDescription(MAC_OVERRIDE_TOOLTIP)
        self.mac_override_description = CaptionLabel(MAC_OVERRIDE_HINT, debug_card)
        self.mac_override_description.setObjectName("settingDescription_mac_override")
        self.mac_override_description.setWordWrap(True)
        self.mac_override_description.setToolTip(MAC_OVERRIDE_TOOLTIP)
        apply_text_color(self.mac_override_description, "secondary")
        mac_description.addWidget(self.mac_override_title)
        mac_description.addWidget(self.mac_override_description)
        mac_row.addLayout(mac_description, 1)
        self.mac_override_switch = SwitchButton(debug_card)
        self.mac_override_switch.setAccessibleName("自动上报物理网卡 MAC")
        self.mac_override_switch.setToolTip(MAC_OVERRIDE_TOOLTIP)
        self.mac_override_switch.setOnText("")
        self.mac_override_switch.setOffText("")
        self.mac_override_switch.setSpacing(0)
        self.mac_override_switch.label.hide()
        self.mac_override_switch.checkedChanged.connect(self._mac_override_toggled)
        mac_row.addWidget(self.mac_override_switch, 0, Qt.AlignVCenter)
        debug_layout.addLayout(mac_row)
        debug_card.body.addLayout(debug_layout)
        return advanced_card, debug_card

    def _mac_override_toggled(self, checked):
        self.macOverrideRequested.emit(bool(checked))

    def set_mac_override_status(self, enabled, mac="", adapter=""):
        """同步自动上报物理网卡 MAC 开关与当前状态说明。

        Args:
            enabled: 极域配置里是否已写入本功能的覆盖项。
            mac: 当前写入的物理网卡 MAC，未知时为空字符串。
            adapter: 最近一次选中的网卡名称，未知时为空字符串。
        """
        enabled = bool(enabled)
        mac = str(mac or "").strip()
        adapter = str(adapter or "").strip()
        if enabled:
            if mac:
                text = "已开启，当前使用网卡地址：%s；每次开机自动更新" % mac
            else:
                text = "已开启，等待开机时写入当前网卡地址"
            if adapter:
                text += "（%s）" % adapter
        else:
            text = MAC_OVERRIDE_HINT
        with QSignalBlocker(self.mac_override_switch):
            self.mac_override_switch.setChecked(enabled)
        self.mac_override_description.setText(text)
        self.mac_override_title.setToolTip(MAC_OVERRIDE_TOOLTIP)
        self.mac_override_description.setToolTip(MAC_OVERRIDE_TOOLTIP)
        self.mac_override_switch.setToolTip(MAC_OVERRIDE_TOOLTIP)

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
            "开启后关闭窗口只在右下角托盘保留；关闭则直接退出本软件。"
            if available
            else "系统托盘不可用，关闭窗口将直接退出本软件。"
        )
        if tray_supported is not None:
            switch = self.advanced_switches.get("show_tray_icon")
            if switch is not None:
                if not tray_supported:
                    with QSignalBlocker(switch):
                        switch.setChecked(False)
                    switch.setEnabled(False)
                    switch.setToolTip("当前系统托盘不可用，无法显示托盘图标。")
                else:
                    switch.setEnabled(True)
                    switch.setToolTip(
                        "关闭后右下角不再显示托盘图标，仍可用快捷键呼出窗口。"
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

    def set_hotkeys(self, show_hide, fake_full):
        """同步热键输入框，供设置被外部重置后刷新界面。"""
        with QSignalBlocker(self.show_hide_hotkey_edit):
            self.show_hide_hotkey_edit.setText(show_hide)
        with QSignalBlocker(self.fake_full_hotkey_edit):
            self.fake_full_hotkey_edit.setText(fake_full)
