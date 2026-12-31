# SPDX-License-Identifier: GPL-3.0-or-later
"""设置页：界面主题、窗口材质、日志等级、关闭行为、调试选项与数据清理。"""

from typing import ClassVar

from PySide6.QtCore import QSignalBlocker, Qt, Signal, Slot
from PySide6.QtGui import QFont, QPainter
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    ComboBoxSettingCard,
    LineEdit,
    PushButton,
    PushSettingCard,
    SettingCard,
    SmoothScrollArea,
    SwitchSettingCard,
    Theme,
    qconfig,
)
from qfluentwidgets import FluentIcon as FIF
from qfluentwidgets.common.font import getFont
from qfluentwidgets.common.style_sheet import setCustomStyleSheet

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
from NeoJiYuTrainerUI.Gui.Theme import (
    SUBTITLE_FONT_PIXELS,
    SUBTITLE_LINE_HEIGHT,
    SURFACE_CORNER_RADIUS,
    TEXT_FILL_COLORS,
    card_fill,
    card_stroke,
    qss_text_color,
)
from NeoJiYuTrainerUI.Gui.Widgets.Common import (
    FluentComboBox,
    clear_scroll_background,
    info_button,
    page_heading,
)
from NeoJiYuTrainerUI.Gui.Widgets.Page import Page

HOTKEY_EDIT_WIDTH = 180
# WinUI Gallery 设置页使用 SettingsCardSpacing=4，首个分区标题上边距 30。
# 24 像素标题垂直居中于 28 像素标题行，上下各留 2 像素；
# 组内标题行后再留 10 像素，使标题文字到首张卡片合计 12 像素（WinUI 内容区间距）。
SETTING_ROW_SPACING = 4
SECTION_TOP_SPACING = 30
SECTION_TITLE_GAP = 10
SECTION_HEADING_PIXELS = SUBTITLE_FONT_PIXELS
SECTION_HEADING_LINE_HEIGHT = SUBTITLE_LINE_HEIGHT
SECTION_HEADING_HEIGHT = 28
SECTION_HEADING_INSET = (SECTION_HEADING_HEIGHT - SECTION_HEADING_LINE_HEIGHT) // 2
# 相邻分区之间留 24 像素，为组内标题到卡片间距的两倍；
# 扣除标题行顶部留白 2 像素后，后续分区容器上边距为 22 像素。
SECTION_GROUP_GAP = 24
SECTION_GROUP_SPACING = SECTION_GROUP_GAP - SECTION_HEADING_INSET
# 内置 Windows 设置应用的卡片实测高约 70 像素（CommunityToolkit 最小 68），
# 内边距取 SettingsCardPadding 的 16 像素。
SETTING_CARD_MIN_HEIGHT = 70
SETTING_CARD_PADDING = 16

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


def _style_plain_label(label, role="primary", pixels=14, weight=QFont.Normal):
    """按项目文字令牌设置组件库内置的普通 QLabel。"""
    light, dark = TEXT_FILL_COLORS.get(role, TEXT_FILL_COLORS["primary"])
    label.setFont(getFont(pixels, weight))
    rule = "QLabel { color: %s; font-size: %dpx; font-weight: %d; }"
    setCustomStyleSheet(
        label,
        rule % (light, pixels, int(weight)),
        rule % (dark, pixels, int(weight)),
    )
    label.setStyleSheet(rule % (qss_text_color(role), pixels, int(weight)))


def _set_card_tooltip(card, text, accessible=False):
    """把说明同时挂到设置卡与标题、说明标签上。"""
    card.setToolTip(text)
    card.titleLabel.setToolTip(text)
    card.contentLabel.setToolTip(text)
    if accessible:
        card.titleLabel.setAccessibleDescription(text)


class _SettingCardStyleMixin:
    """给组件库设置卡套用项目圆角、卡片配色与文字层级。"""

    borderRadius = SURFACE_CORNER_RADIUS

    def _init_setting_card_style(self, key=None):
        if key:
            self.titleLabel.setObjectName("settingLabel_" + key)
            self.contentLabel.setObjectName("settingDescription_" + key)
        self.contentLabel.setWordWrap(True)
        self.contentLabel.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        self.vBoxLayout.setAlignment(self.contentLabel, Qt.Alignment())
        # 组件库在右侧控件后自带 16 像素固定间隔，改由四边统一内边距提供。
        last = self.hBoxLayout.itemAt(self.hBoxLayout.count() - 1)
        trailing = last.spacerItem() if last is not None else None
        if trailing is not None and trailing.sizeHint().width() == SETTING_CARD_PADDING:
            self.hBoxLayout.takeAt(self.hBoxLayout.count() - 1)
        self.hBoxLayout.setContentsMargins(
            SETTING_CARD_PADDING,
            SETTING_CARD_PADDING,
            SETTING_CARD_PADDING,
            SETTING_CARD_PADDING,
        )
        # 组件库按有无说明固定为 50 或 70 像素；统一最小 70 像素，
        # 多行说明再按实际内容增高，避免同一页面卡片高低不齐。
        self.setMinimumHeight(SETTING_CARD_MIN_HEIGHT)
        self.setMaximumHeight(16777215)
        # 组件库把文字列按固定宽度放在弹簧左侧，中文说明会被压窄后截断；
        # 移除弹簧并让文字列占满剩余宽度，右侧控件仍保持贴右。
        for index in reversed(range(self.hBoxLayout.count())):
            item = self.hBoxLayout.itemAt(index)
            spacer = item.spacerItem() if item is not None else None
            if (
                spacer is not None
                and spacer.expandingDirections() & Qt.Orientation.Horizontal
            ):
                self.hBoxLayout.takeAt(index)
                break
        for index in range(self.hBoxLayout.count()):
            item = self.hBoxLayout.itemAt(index)
            if item is not None and item.layout() is self.vBoxLayout:
                self.hBoxLayout.setStretch(index, 1)
                gap = self.hBoxLayout.itemAt(index + 1)
                if gap is not None and gap.spacerItem() is not None:
                    gap.changeSize(
                        20, 0, QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Minimum
                    )
                break
        self._apply_setting_card_theme()
        qconfig.themeChanged.connect(self._apply_setting_card_theme)

    def _apply_setting_card_theme(self, *_theme):
        _style_plain_label(self.titleLabel, "primary", 14)
        if self.contentLabel.text():
            _style_plain_label(self.contentLabel, "secondary", 12)
        self._sync_description_height()
        self.update()

    def _sync_description_height(self):
        """按文字列实际宽度为换行说明计算高度，并允许内容变短后回落。"""
        label = self.contentLabel
        if not label.text():
            if label.minimumHeight():
                label.setMinimumHeight(0)
                self.updateGeometry()
            return
        self.hBoxLayout.activate()
        width = label.width()
        if width < 50:
            return
        # heightForWidth 会被旧 minimumHeight 钳制，先清空再测，避免高度只增不减。
        label.setMinimumHeight(0)
        needed = label.heightForWidth(width)
        if needed <= 0:
            needed = label.sizeHint().height()
        if label.minimumHeight() != needed:
            label.setMinimumHeight(needed)
            self.vBoxLayout.activate()
            self.hBoxLayout.activate()
            self.updateGeometry()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_description_height()

    def paintEvent(self, event):
        """按 WinUI 卡片令牌绘制设置卡背景与描边。"""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(card_fill())
        painter.setPen(card_stroke())
        painter.drawRoundedRect(
            self.rect().adjusted(1, 1, -1, -1),
            SURFACE_CORNER_RADIUS,
            SURFACE_CORNER_RADIUS,
        )


class SettingSwitchCard(_SettingCardStyleMixin, SwitchSettingCard):
    """右侧带开关的设置卡。"""

    def __init__(self, icon, title, content=None, parent=None, key=None):
        super().__init__(icon, title, content, None, parent)
        self.switchButton.setOnText("")
        self.switchButton.setOffText("")
        self.switchButton.setSpacing(0)
        self.switchButton.label.hide()
        self.switchButton.setText("")
        self.switchButton.setAccessibleName(title)
        self._init_setting_card_style(key)

    def setValue(self, isChecked):
        """同步开关状态，不写入组件库全局配置也不显示 On/Off 文本。"""
        with QSignalBlocker(self.switchButton):
            self.switchButton.setChecked(bool(isChecked))
            self.switchButton.setText("")


class SettingComboCard(_SettingCardStyleMixin, ComboBoxSettingCard):
    """右侧带下拉框的设置卡。"""

    def __init__(self, icon, title, content=None, parent=None, key=None):
        SettingCard.__init__(self, icon, title, content, parent)
        self.comboBox = FluentComboBox(self)
        self.comboBox.setAccessibleName(title)
        self.hBoxLayout.addWidget(self.comboBox, 0, Qt.AlignRight)
        self.hBoxLayout.addSpacing(16)
        self._init_setting_card_style(key)


class SettingTextCard(_SettingCardStyleMixin, SettingCard):
    """右侧带单行输入框的设置卡。"""

    editingFinished = Signal(str)

    def __init__(self, icon, title, content=None, parent=None, key=None):
        super().__init__(icon, title, content, parent)
        self.lineEdit = LineEdit(self)
        self.lineEdit.setAccessibleName(title)
        self.lineEdit.setFixedWidth(HOTKEY_EDIT_WIDTH)
        self.hBoxLayout.addWidget(self.lineEdit, 0, Qt.AlignRight)
        self.hBoxLayout.addSpacing(16)
        self.lineEdit.editingFinished.connect(self._emit_editing_finished)
        self._init_setting_card_style(key)

    def _emit_editing_finished(self):
        self.editingFinished.emit(self.lineEdit.text().strip())


class SettingActionCard(_SettingCardStyleMixin, PushSettingCard):
    """右侧带操作按钮的设置卡。"""

    def __init__(self, button_text, icon, title, content=None, parent=None, key=None):
        SettingCard.__init__(self, icon, title, content, parent)
        self.button = PushButton(button_text, self)
        self.button.setIcon(icon)
        self.button.setAccessibleName(button_text)
        self.hBoxLayout.addWidget(self.button, 0, Qt.AlignRight)
        self.hBoxLayout.addSpacing(16)
        self.button.clicked.connect(self.clicked)
        self._init_setting_card_style(key)


class SettingsSection(QWidget):
    """WinUI 风格的设置分区：Body Strong 标题行加直排的设置卡。"""

    def __init__(
        self, title, parent=None, *, hint=None, object_name=None, top_spacing=None
    ):
        super().__init__(parent)
        if object_name:
            self.setObjectName(object_name)
        self.titleLabel = QLabel(title, self)
        self.titleLabel.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self.titleLabel.setFixedHeight(SECTION_HEADING_LINE_HEIGHT)
        self.title_row = QWidget(self)
        self.title_row.setObjectName("settingsSectionHeading")
        self.title_row.setFixedHeight(SECTION_HEADING_HEIGHT)
        row = QHBoxLayout(self.title_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        row.addWidget(self.titleLabel)
        row.addStretch()
        if hint:
            self.info_button = info_button(hint, self.title_row)
            row.addWidget(self.info_button)
        self.card_layout = QVBoxLayout()
        self.card_layout.setContentsMargins(0, 0, 0, 0)
        self.card_layout.setSpacing(SETTING_ROW_SPACING)
        self.card_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(
            0,
            SECTION_GROUP_SPACING if top_spacing is None else top_spacing,
            0,
            0,
        )
        layout.setSpacing(0)
        layout.addWidget(self.title_row)
        layout.addSpacing(SECTION_TITLE_GAP)
        layout.addLayout(self.card_layout)
        self._apply_theme()
        qconfig.themeChanged.connect(self._apply_theme)

    def _apply_theme(self, *_theme):
        _style_plain_label(
            self.titleLabel,
            "primary",
            SECTION_HEADING_PIXELS,
            QFont.Weight.DemiBold,
        )

    def addSettingCard(self, card):
        """把设置卡追加到分区末尾。"""
        self.card_layout.addWidget(card)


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
        self.setting_cards = {}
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
        # 分区间距由 SettingsSection 的顶部留白提供，与 WinUI 设置页一致。
        content.setSpacing(0)
        page_heading(content, "设置")

        self.theme_group = SettingsSection(
            "界面主题",
            self,
            top_spacing=SECTION_TOP_SPACING,
            object_name="settingsThemeGroup",
        )
        self._build_theme_group(window_material, theme_accent)
        content.addWidget(self.theme_group)

        self.behavior_group = SettingsSection(
            "程序配置",
            self,
            hint="调整关闭窗口的方式和日志详细程度。",
            object_name="settingsBehaviorGroup",
        )
        self._build_behavior_group(close_behavior)
        content.addWidget(self.behavior_group)
        self.log_store.levelChanged.connect(self._log_level_changed)

        self.hotkey_group = SettingsSection(
            "快捷键",
            self,
            hint="留空即禁用对应快捷键，修改后立即生效。",
            object_name="settingsHotkeyGroup",
        )
        self._build_hotkey_group(show_hide_hotkey, fake_full_hotkey)
        content.addWidget(self.hotkey_group)

        self.advanced_group, self.debug_group = self._build_options_groups()
        content.addWidget(self.advanced_group)
        content.addWidget(self.debug_group)

        self.data_group = SettingsSection(
            "本地数据",
            self,
            hint="清除会删除已保存的地址、设置和日志，无法恢复。",
            object_name="settingsDataGroup",
        )
        self._build_data_group()
        content.addWidget(self.data_group)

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

    SWITCH_ICONS: ClassVar[dict] = {
        "auto_force_kill": FIF.SYNC,
        "show_tray_icon": FIF.MINIMIZE,
        "top_most": FIF.PIN,
        "user_self_protect": FIF.FINGERPRINT,
        "inject_master_helper": FIF.ROBOT,
        "inject_proc_helper": FIF.ROBOT,
        "disable_watchdog": FIF.STOP_WATCH,
        "auto_guard": FIF.SETTING,
    }

    def _build_theme_group(self, window_material, theme_accent):
        self.theme_card = SettingComboCard(
            FIF.BRIGHTNESS,
            "颜色模式",
            parent=self.theme_group,
            key="theme_mode",
        )
        self.theme_box = self.theme_card.comboBox
        self.theme_box.addItems(["浅色", "深色", "跟随系统"])
        themes = [Theme.LIGHT, Theme.DARK, Theme.AUTO]
        # 配置被手改成未知值时退回“跟随系统”，避免设置页构造失败。
        current = qconfig.themeMode.value
        self.theme_box.setCurrentIndex(
            themes.index(current) if current in themes else 2
        )
        self.theme_box.setMinimumWidth(180)
        theme_tip = "仅本次运行有效，重启后恢复浅色。"
        _set_card_tooltip(self.theme_card, theme_tip)
        self.theme_box.setToolTip(theme_tip)
        self.theme_box.currentIndexChanged.connect(self._select_theme)
        self.theme_group.addSettingCard(self.theme_card)

        self.material_card = SettingComboCard(
            FIF.TRANSPARENT,
            "窗口材质",
            parent=self.theme_group,
            key="window_material",
        )
        self.material_box = self.material_card.comboBox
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
        material_tip = "云母按桌面壁纸取色；亚克力会模糊窗口后方的内容。"
        _set_card_tooltip(self.material_card, material_tip)
        self.material_box.setToolTip(material_tip)
        self.material_box.currentIndexChanged.connect(self._select_material)
        self.theme_group.addSettingCard(self.material_card)

        self.accent_card = SettingComboCard(
            FIF.PALETTE,
            "主题色",
            parent=self.theme_group,
            key="theme_accent",
        )
        self.accent_box = self.accent_card.comboBox
        for accent in THEME_ACCENTS:
            self.accent_box.addItem(THEME_ACCENT_LABELS[accent], userData=accent)
        self.accent_box.setCurrentIndex(
            THEME_ACCENTS.index(normalize_theme_accent(theme_accent))
        )
        self.accent_box.setMinimumWidth(180)
        accent_tip = "默认橙色；跟随系统时使用 Windows 的强调色。"
        _set_card_tooltip(self.accent_card, accent_tip)
        self.accent_box.setToolTip(accent_tip)
        self.accent_box.currentIndexChanged.connect(self._select_accent)
        self.theme_group.addSettingCard(self.accent_card)

    def _build_behavior_group(self, close_behavior):
        self.close_card = SettingSwitchCard(
            FIF.HIDE,
            "关闭时最小化到托盘",
            parent=self.behavior_group,
            key="close_behavior",
        )
        self.close_behavior_switch = self.close_card.switchButton
        self.close_behavior_switch.setAccessibleName("关闭时最小化到系统托盘")
        close_tip = "开启后关闭窗口只在右下角托盘保留；关闭则直接退出本软件。"
        _set_card_tooltip(self.close_card, close_tip)
        self.close_behavior_switch.setToolTip(close_tip)
        self.close_behavior_switch.setChecked(close_behavior == "tray")
        self.close_behavior_switch.checkedChanged.connect(self._select_close_behavior)
        self.behavior_group.addSettingCard(self.close_card)

        self.log_card = SettingComboCard(
            FIF.DOCUMENT,
            "运行日志等级",
            parent=self.behavior_group,
            key="log_level",
        )
        self.log_level_box = self.log_card.comboBox
        levels = [str(level) for level in LOG_LEVELS]
        self.log_level_box.addItems(levels)
        current = str(self.log_store.minimum_level)
        self.log_level_box.setCurrentIndex(
            levels.index(current) if current in levels else 0
        )
        self.log_level_box.setMinimumWidth(160)
        log_tip = "记录越详细，日志文件越大；一般保持默认即可。"
        if FORCED_LEVEL:
            # 调试版本固定记录全部等级，下拉框留着只会让人以为能改。
            self.log_level_box.setEnabled(False)
            log_tip = "调试版本固定记录全部日志，无法调整。"
        _set_card_tooltip(self.log_card, log_tip)
        self.log_level_box.setToolTip(log_tip)
        self.log_level_box.currentIndexChanged.connect(self._select_log_level)
        self.behavior_group.addSettingCard(self.log_card)

    def _build_hotkey_group(self, show_hide_hotkey, fake_full_hotkey):
        self.fake_full_card = SettingTextCard(
            FIF.FULL_SCREEN,
            "紧急全屏",
            parent=self.hotkey_group,
            key="fake_full",
        )
        self.fake_full_hotkey_edit = self.fake_full_card.lineEdit
        self.fake_full_hotkey_edit.setText(fake_full_hotkey)
        self.fake_full_hotkey_edit.setPlaceholderText(DEFAULT_HOTKEY_FAKE_FULL)
        self.fake_full_card.editingFinished.connect(
            lambda value: self.hotkeyRequested.emit("fake_full", value)
        )
        self.hotkey_group.addSettingCard(self.fake_full_card)

        self.show_hide_card = SettingTextCard(
            FIF.VIEW,
            "快速显示 / 隐藏窗口",
            parent=self.hotkey_group,
            key="show_hide",
        )
        self.show_hide_hotkey_edit = self.show_hide_card.lineEdit
        self.show_hide_hotkey_edit.setText(show_hide_hotkey)
        self.show_hide_hotkey_edit.setPlaceholderText(DEFAULT_HOTKEY_SHOW_HIDE)
        self.show_hide_card.editingFinished.connect(
            lambda value: self.hotkeyRequested.emit("show_hide", value)
        )
        self.hotkey_group.addSettingCard(self.show_hide_card)

    def _add_switch_card(self, group, key, title, tip):
        card = SettingSwitchCard(
            self.SWITCH_ICONS.get(key, FIF.SETTING),
            title,
            tip,
            parent=group,
            key=key,
        )
        details = SETTING_TOOLTIPS.get(key, tip)
        _set_card_tooltip(card, details, accessible=True)
        card.switchButton.setToolTip(details)
        card.switchButton.setChecked(bool(self.advanced.get(key, False)))
        card.switchButton.checkedChanged.connect(
            lambda checked, name=key: self.advancedRequested.emit(name, checked)
        )
        self.advanced_switches[key] = card.switchButton
        self.setting_cards[key] = card
        group.addSettingCard(card)
        return card

    def _combo_card(self, parent, title, labels, index, signal_name, values):
        hints = {
            "kill_mode": "选择结束目标程序时使用的方式；一般保持默认即可。",
            "inject_mode": "选择加载防护时使用的方式；一般保持默认即可。",
        }
        hint = hints[signal_name]
        icon = FIF.CANCEL if signal_name == "kill_mode" else FIF.CODE
        card = SettingComboCard(icon, title, hint, parent=parent, key=signal_name)
        box = card.comboBox
        box.addItems(labels)
        box.setCurrentIndex(index)
        box.setMinimumWidth(240)
        details = COMBO_TOOLTIPS.get(signal_name, hint)
        _set_card_tooltip(card, details, accessible=True)
        box.setToolTip(details)
        box.currentIndexChanged.connect(
            lambda selected: self.advancedRequested.emit(signal_name, values[selected])
        )
        parent.addSettingCard(card)
        return card, box

    def _build_options_groups(self):
        """把常用高级配置和排障选项分置在两个独立设置卡分区中。"""
        advanced_group = SettingsSection(
            "高级配置", self, object_name="settingsAdvancedGroup"
        )
        self.advanced_cards = {}
        for key, title, tip in self.ADVANCED_SWITCHES:
            self.advanced_cards[key] = self._add_switch_card(
                advanced_group, key, title, tip
            )

        debug_group = SettingsSection(
            "调试",
            self,
            hint="排查异常时使用的进程和兼容选项，一般保持默认即可。",
            object_name="settingsDebugGroup",
        )
        self.debug_cards = []
        current_kill = normalize_kill_mode(self.advanced.get("kill_mode"))
        self.kill_mode_card, self.kill_mode_box = self._combo_card(
            debug_group,
            "结束进程模式",
            [KILL_MODE_LABELS[mode] for mode in KILL_MODES],
            KILL_MODES.index(current_kill),
            "kill_mode",
            KILL_MODES,
        )
        self.debug_cards.append(self.kill_mode_card)
        current_inject = normalize_inject_mode(self.advanced.get("inject_mode"))
        self.inject_mode_card, self.inject_mode_box = self._combo_card(
            debug_group,
            "病毒注入模式",
            [INJECT_MODE_LABELS[mode] for mode in INJECT_MODES],
            INJECT_MODES.index(current_inject),
            "inject_mode",
            INJECT_MODES,
        )
        self.debug_cards.append(self.inject_mode_card)
        for key, title, tip in self.DEBUG_SWITCHES:
            self.debug_cards.append(self._add_switch_card(debug_group, key, title, tip))

        self.mac_override_card = SettingSwitchCard(
            FIF.WIFI,
            "自动上报物理网卡 MAC",
            MAC_OVERRIDE_HINT,
            parent=debug_group,
            key="mac_override",
        )
        self.mac_override_title = self.mac_override_card.titleLabel
        self.mac_override_description = self.mac_override_card.contentLabel
        self.mac_override_switch = self.mac_override_card.switchButton
        self.mac_override_switch.setAccessibleName("自动上报物理网卡 MAC")
        _set_card_tooltip(self.mac_override_card, MAC_OVERRIDE_TOOLTIP, accessible=True)
        self.mac_override_switch.setToolTip(MAC_OVERRIDE_TOOLTIP)
        self.mac_override_switch.checkedChanged.connect(self._mac_override_toggled)
        debug_group.addSettingCard(self.mac_override_card)
        self.debug_cards.append(self.mac_override_card)
        self.setting_cards["mac_override"] = self.mac_override_card
        return advanced_group, debug_group

    def _build_data_group(self):
        self.uninstall_card = SettingActionCard(
            "卸载软件",
            FIF.REMOVE,
            "卸载软件",
            "退出后删除当前程序，保留本地数据。",
            parent=self.data_group,
            key="uninstall",
        )
        self.uninstall_button = self.uninstall_card.button
        self.uninstall_card.clicked.connect(lambda: self.uninstallRequested.emit())
        self.data_group.addSettingCard(self.uninstall_card)

        self.clear_data_card = SettingActionCard(
            "清除数据",
            FIF.DELETE,
            "清除数据",
            "清除已保存的地址、设置和日志，无法恢复。",
            parent=self.data_group,
            key="clear_data",
        )
        self.clear_data_button = self.clear_data_card.button
        self.clear_data_card.clicked.connect(lambda: self.clearDataRequested.emit())
        self.data_group.addSettingCard(self.clear_data_card)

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
        self.mac_override_card.setContent(text)
        self.mac_override_card._apply_setting_card_theme()
        self.mac_override_title.setToolTip(MAC_OVERRIDE_TOOLTIP)
        self.mac_override_description.setToolTip(MAC_OVERRIDE_TOOLTIP)
        self.mac_override_switch.setToolTip(MAC_OVERRIDE_TOOLTIP)
        self.mac_override_card.setToolTip(MAC_OVERRIDE_TOOLTIP)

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
        close_tip = (
            "开启后关闭窗口只在右下角托盘保留；关闭则直接退出本软件。"
            if available
            else "系统托盘不可用，关闭窗口将直接退出本软件。"
        )
        self.close_behavior_switch.setToolTip(close_tip)
        _set_card_tooltip(self.close_card, close_tip)
        if tray_supported is not None:
            switch = self.advanced_switches.get("show_tray_icon")
            if switch is not None:
                card = self.setting_cards.get("show_tray_icon")
                if not tray_supported:
                    with QSignalBlocker(switch):
                        switch.setChecked(False)
                    switch.setEnabled(False)
                    tip = "当前系统托盘不可用，无法显示托盘图标。"
                else:
                    switch.setEnabled(True)
                    tip = "关闭后右下角不再显示托盘图标，仍可用快捷键呼出窗口。"
                switch.setToolTip(tip)
                if card is not None:
                    _set_card_tooltip(card, tip)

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
