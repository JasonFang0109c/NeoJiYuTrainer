# SPDX-License-Identifier: GPL-3.0-or-later
"""Fluent 界面共用的连接参数、页面标题与任务栏。"""

from itertools import pairwise

from PySide6.QtCore import (
    QEvent,
    QRect,
    QRectF,
    QRegularExpression,
    QSignalBlocker,
    QSize,
    Qt,
    QTimer,
    Signal,
    Slot,
)
from PySide6.QtGui import (
    QFont,
    QIntValidator,
    QPainter,
    QPainterPath,
    QPen,
    QRegularExpressionValidator,
    QScreen,
)
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLayout,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    ComboBox,
    Dialog,
    DoubleSpinBox,
    FluentIcon,
    IndeterminateProgressRing,
    LineEdit,
    PrimaryPushButton,
    PushButton,
    ScrollBar,
    ScrollBarHandleDisplayMode,
    SimpleCardWidget,
    SmoothScrollArea,
    SpinBox,
    TitleLabel,
    ToolButton,
    ToolTipFilter,
    ToolTipPosition,
    getFont,
    qconfig,
    setCustomStyleSheet,
)
from qfluentwidgets.window.stacked_widget import StackedWidget

import NeoJiYuTrainer.System.Net.Targets as system_net_targets
from NeoJiYuTrainerUI.Gui.Theme import (
    BODY_FONT_PIXELS,
    OVERLAY_CORNER_RADIUS,
    PAGE_TITLE_FONT_PIXELS,
    PAGE_TITLE_LINE_HEIGHT,
    SURFACE_CORNER_RADIUS,
    TEXT_FILL_COLORS,
    apply_text_color,
    apply_tone,
    card_fill,
    card_stroke,
    layer_fill,
    qss_text_color,
    refresh_tone,
    scroll_colors,
)

# 滚动条出现后停留的时长：滚动停下后过一会儿就消失。
SCROLL_BAR_FADE_MS = 900
# 滑块宽度固定成 2 像素，组件库默认会随悬停动画涨到 6 像素。
SCROLL_BAR_HANDLE_SIZE = 2
# WinUI ComboBox 默认 MinWidth=64，宽度随内容，左侧文字边距 12 像素。
COMBO_BOX_MIN_WIDTH = 64
# 组件库 QSS 默认左右内边距 11 / 31（含 1 像素边框即 12 / 32）；
# 右内边距改为 33 后，文字到箭头间距 12 像素，与左侧边距一致。
COMBO_BOX_PADDING_QSS = "ComboBox { padding: 5px 33px 6px 11px; }"


def _overlay_radius_qss(selector):
    """生成把悬浮层圆角改成本项目浮出层圆角的 QSS 片段。"""
    return "%s { border-radius: %dpx; }" % (selector, OVERLAY_CORNER_RADIUS)


def _current_qss(widget):
    """返回控件当前的样式表与已登记的自定义样式，两者都要算上。

    组件库把样式推迟到第一次绘制才落地，未绘制过的控件 ``styleSheet`` 是空的，
    只能从它登记的自定义样式属性里读。
    """
    registered = widget.property("lightCustomQss") or ""
    return widget.styleSheet() + registered


def _append_qss(widget, selector):
    """把圆角片段追加到控件样式表，已追加过就不再重复。"""
    rule = _overlay_radius_qss(selector)
    if rule in _current_qss(widget):
        return
    # 直接拼到 styleSheet 上会在主题重建时被组件库整份覆盖，走它自己的
    # 自定义样式接口才能跟基础样式一起重组。
    setCustomStyleSheet(widget, rule, rule)


def round_menu(menu):
    """覆盖菜单主体的圆角，组件库自己给的是 9 像素。

    Args:
        menu: ``RoundMenu`` 或其子类，菜单主体在它的 ``view`` 上。
    """
    view = getattr(menu, "view", None)
    if view is not None:
        _append_qss(view, "MenuActionListWidget")


class FluentComboBox(ComboBox):
    """下拉框：宽度贴合当前文字，弹出菜单跟随浮出层圆角。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        setCustomStyleSheet(self, COMBO_BOX_PADDING_QSS, COMBO_BOX_PADDING_QSS)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def sizeHint(self):
        """按当前文字宽度计算，至少 64 像素。"""
        hint = super().sizeHint()
        return QSize(max(COMBO_BOX_MIN_WIDTH, hint.width()), hint.height())

    def setText(self, text):
        """更新文字后同步收缩或展开宽度；基类 MRO 中 QPushButton 不会自动调整。"""
        super().setText(text)
        self.adjustSize()

    def _createComboMenu(self):
        menu = super()._createComboMenu()
        round_menu(menu)
        return menu


def clear_scroll_background(scroll):
    """让滚动区透出主窗口绘制的内容层与底色。

    主窗口右侧由 ``ContentPanel`` 画内容层（侧栏与标题栏露出窗口底层），页面
    自己再刷一层不透明白底会和其它页面不一致，滚动区与承载内容的容器统一
    改成透明。
    """
    scroll.setStyleSheet("SmoothScrollArea, QScrollArea { background: transparent; }")
    scroll.viewport().setAutoFillBackground(False)
    scroll.viewport().setAttribute(Qt.WA_StyledBackground, False)
    host = scroll.widget()
    if host is not None:
        host.setAutoFillBackground(False)
        host.setAttribute(Qt.WA_StyledBackground, False)


def scroll_page(
    parent,
    margins=(0, 0, 0, 0),
    spacing=0,
    horizontal_policy=Qt.ScrollBarPolicy.ScrollBarAlwaysOff,
):
    """创建整页滚动脚手架，返回 ``(滚动区, 内容宿主, 内容布局)``。"""
    scroll = SmoothScrollArea(parent)
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setHorizontalScrollBarPolicy(horizontal_policy)
    host = QWidget(scroll)
    scroll.setWidget(host)
    clear_scroll_background(scroll)
    layout = QVBoxLayout(host)
    layout.setContentsMargins(*margins)
    layout.setSpacing(spacing)
    return scroll, host, layout


def fit_dialog(dialog, width, min_height=0, max_ratio=0.85):
    """按正文换行后的高度调整对话框尺寸，并限制在屏幕可用范围内。"""
    dialog.setFixedWidth(width)
    label = dialog.contentLabel
    label.setMinimumWidth(0)
    label.setFixedWidth(width - 48)
    dialog.layout().activate()
    height = max(min_height, dialog.sizeHint().height())
    screen = dialog.screen() or QApplication.primaryScreen()
    if screen is not None:
        available = int(screen.availableGeometry().height() * max_ratio)
        height = min(height, max(min_height, available))
    dialog.setFixedHeight(height)


def _keep_thin(bar):
    """把滑块压回固定尺寸；组件库会在悬停动画里把它改宽。"""
    if bar.orientation() == Qt.Orientation.Vertical:
        bar.handle.setFixedWidth(SCROLL_BAR_HANDLE_SIZE)
    else:
        bar.handle.setFixedHeight(SCROLL_BAR_HANDLE_SIZE)
    # 宽度变了，位置也要按新宽度重新算，否则滑块会偏出轨道右缘。
    bar._adjustHandlePos()


def _fade_scroll_bar(bar):
    """让滚动条只在滚动时短暂出现，且始终是一条很细的淡色滑块。"""
    if getattr(bar, "_transient_scroll_timer", None) is not None:
        return
    groove_light, groove_dark, handle_light, handle_dark = scroll_colors()
    bar.setGrooveColor(groove_light, groove_dark)
    bar.setHandleColor(handle_light, handle_dark)
    bar.setHandleDisplayMode(ScrollBarHandleDisplayMode.ALWAYS)
    _keep_thin(bar)
    bar.handle.setOpacity(0)

    timer = QTimer(bar)
    bar._transient_scroll_timer = timer
    timer.setSingleShot(True)
    timer.setInterval(SCROLL_BAR_FADE_MS)
    timer.timeout.connect(lambda: bar.handle.setOpacity(0))

    def reveal(*_args):
        bar.handle.setOpacity(1)
        timer.start()

    # 值变化即用户真的在滚；范围变化说明内容变了，也让它露个面。
    bar.partnerBar.valueChanged.connect(reveal)
    bar.partnerBar.rangeChanged.connect(reveal)
    # 悬停时组件库会把滑块加粗，这里把它压回去。
    bar.groove.opacityAni.valueChanged.connect(lambda *_: _keep_thin(bar))


def soften_scroll_bars(widget):
    """把区域内所有滚动条调成滚动时才出现的细淡滑块。"""
    for bar in widget.findChildren(ScrollBar):
        _fade_scroll_bar(bar)


def tool_button(icon, text, parent, callback):
    """创建统一的 34×34 图标按钮，悬停时显示 Fluent 提示。"""
    button = ToolButton(icon, parent)
    button.setToolTip(text)
    button.setAccessibleName(text)
    button.setFixedSize(34, 34)
    button.installEventFilter(
        ToolTipFilter(button, showDelay=300, position=ToolTipPosition.TOP)
    )
    button.clicked.connect(lambda checked=False: callback())
    return button


def info_button(text, parent):
    """创建带 Fluent 悬停提示的信息图标按钮。"""
    button = ToolButton(FluentIcon.INFO, parent)
    button.setObjectName("pageInfoButton")
    button.setAccessibleName("查看说明")
    button.setAccessibleDescription(text)
    button.setToolTip(text)
    button.setFixedSize(28, 28)
    button.setIconSize(QSize(16, 16))
    button.installEventFilter(
        ToolTipFilter(button, showDelay=300, position=ToolTipPosition.TOP)
    )
    return button


def center_dialog(dialog):
    """把对话框对齐到主窗口中心，并保证完整落在屏幕上。

    ``Dialog`` 是独立的顶层窗口，Qt 只会按屏幕摆放，主窗口移动后弹窗
    就偏离父窗口中心；这里在 ``exec()`` 前按主窗口外框（含标题栏）修正，
    再把结果夹回屏幕可用区域，避免主窗口贴边时弹窗一半跑到屏幕外。
    弹窗的父对象往往是页面里的子控件，``frameGeometry()`` 此时是父控件
    坐标系下的值，所以统一上溯到主窗口再取全局坐标。
    """
    parent = dialog.parentWidget()
    window = parent.window() if parent is not None else None
    area = window.frameGeometry() if isinstance(window, QWidget) else None
    screen = (window.screen() if isinstance(window, QWidget) else None) or (
        dialog.screen()
    )
    # 测试会用替身对象整体替换 Dialog，此时屏幕与窗口几何都不是真实对象。
    if not isinstance(screen, QScreen):
        screen = None
    if not isinstance(area, QRect) or not area.isValid():
        if screen is None:
            return
        area = screen.availableGeometry()
    bounds = screen.availableGeometry() if screen is not None else None
    target = area.center() - dialog.rect().center()
    if bounds is not None:
        target.setX(
            min(
                max(target.x(), bounds.left()),
                bounds.right() - dialog.width() + 1,
            )
        )
        target.setY(
            min(
                max(target.y(), bounds.top()),
                bounds.bottom() - dialog.height() + 1,
            )
        )
    dialog.move(target)


def page_title_label(title, parent=None):
    """创建页面一级标题：24px Semibold 主文字色，行高 31px。

    按 WinUI Title 28 / 36 等比折算，行高取 36 × 24 ÷ 28 的整数结果。
    """
    label = apply_text_color(TitleLabel(title, parent), "primary")
    label.setFont(getFont(PAGE_TITLE_FONT_PIXELS, QFont.Weight.DemiBold))
    label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    label.setFixedHeight(PAGE_TITLE_LINE_HEIGHT)
    return label


def page_heading(layout, title, action=None):
    """在页面顶部插入“标题 + 右侧操作区”的一行。

    整行装进带 ``pageHeading`` 对象名的容器：页面被放进顶部导航容器时，
    容器隐藏这一行就够了。只隐藏标题文字的话，行里空出来的高度仍会按页面
    边距把下面的卡片推下去，和没有操作区的页面差出一截。
    """
    row_widget = QWidget()
    row_widget.setObjectName("pageHeading")
    row = QHBoxLayout(row_widget)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(12)
    label = page_title_label(title, row_widget)
    label.setObjectName("pageTitle")
    row.addWidget(label)
    row.addStretch()
    if action is not None:
        action.setParent(row_widget)
        row.addWidget(action)
    layout.addWidget(row_widget)
    return label


def card_heading(card, title, hint=None, parent=None):
    """在卡片顶部插入“标题 + 可选信息图标”的一行。

    ``hint`` 不为空时，说明文字收进标题行最右端的信息图标，鼠标悬停才展开，
    卡片里只留控件本身，避免每张卡都先摆一段解释。整行装成单独控件再加
    进 ``card.body``，这样 ``body`` 的布局项仍是控件而不是子布局，按布局
    项取标签的既有页面测试不受影响。返回标题标签本身，方便调用方改字号。
    """
    holder = QWidget(parent or card)
    row = QHBoxLayout(holder)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(8)
    label = apply_text_color(BodyLabel(title, holder), "primary")
    row.addWidget(label)
    row.addStretch()
    if hint:
        holder.info_button = info_button(hint, holder)
        row.addWidget(holder.info_button)
    card.body.addWidget(holder)
    return label


def style_plain_label(
    label,
    role="primary",
    pixels=BODY_FONT_PIXELS,
    weight=QFont.Weight.Normal,
    selector="QLabel",
):
    """按项目文字令牌设置组件库内置的普通 QLabel。"""
    light, dark = TEXT_FILL_COLORS.get(role, TEXT_FILL_COLORS["primary"])
    label.setFont(getFont(pixels, weight))
    rule = selector + " { color: %s; font-size: %dpx; font-weight: %d; }"
    setCustomStyleSheet(
        label,
        rule % (light, pixels, int(weight)),
        rule % (dark, pixels, int(weight)),
    )
    label.setStyleSheet(rule % (qss_text_color(role), pixels, int(weight)))


def paint_card_surface(widget, fill=None, stroke=None, radius=None):
    """按主题卡片令牌为控件绘制圆角填充与描边。"""
    painter = QPainter(widget)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(card_fill() if fill is None else fill)
    painter.setPen(card_stroke() if stroke is None else stroke)
    corner_radius = widget.borderRadius if radius is None else radius
    painter.drawRoundedRect(
        widget.rect().adjusted(1, 1, -1, -1), corner_radius, corner_radius
    )


class FluentCard(SimpleCardWidget):
    """按 WinUI 3 的卡片资源绘制圆角、填充与描边。

    组件库自带的 ``SimpleCardWidget`` 直接用 Qt 的默认画笔与半透明白，
    浅色主题下描边只有 4.7% 的黑。这里换成 WinUI 3 的
    ``CardBackgroundFillColorDefault`` 与 ``CardStrokeColorDefault``，
    与 Windows 11 原生卡片的深浅一致。默认按大容器卡片使用 8 像素圆角；
    二级标题下的卡片可在子类中改用 ``CONTROL_CORNER_RADIUS``。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setBorderRadius(SURFACE_CORNER_RADIUS)

    def paintEvent(self, event):
        """用主题令牌绘制圆角卡片。"""
        paint_card_surface(self)


class FluentDialog(Dialog):
    """统一的对话框入口，按 WinUI ContentDialog 排版。

    组件库默认把标题画成 20px Regular，并在上方多留一条 12px 的窗口标题。
    这里给标题补上 Semibold 与主文字色，正文也使用主文字色，并隐藏重复的
    窗口标题条；对话框尺寸和各页面添加的控件保持不变。
    """

    def __init__(self, title, content, parent=None):
        super().__init__(title, content, parent)
        self.windowTitleLabel.hide()
        # 组件库构造时按父窗口宽度手工插入换行；清回原文，交给 wordWrap 按
        # 对话框正文区的实际宽度排布。
        self.contentLabel.setText(content)
        self.contentLabel.setWordWrap(True)
        self._refresh_typography()
        qconfig.themeChanged.connect(self._refresh_typography)

    def exec(self):
        """模态显示对话框，结束后延迟销毁，避免对话框与主题订阅累积。"""
        try:
            return super().exec()
        finally:
            self.deleteLater()

    def _refresh_typography(self, *_theme):
        """按当前主题同步标题、正文与取消按钮的文字样式。"""
        color = qss_text_color("primary")
        title_rule = "QLabel { font-weight: 600; color: %s; }"
        self.titleLabel.setStyleSheet(title_rule % color)
        apply_text_color(self.contentLabel, "primary")
        self.cancelButton.setStyleSheet(
            "QPushButton { color: %s; }"
            "QPushButton:pressed { color: %s; }"
            "QPushButton:disabled { color: %s; }"
            % (color, qss_text_color("secondary"), qss_text_color("disabled"))
        )


class ContentPanel(StackedWidget):
    """导航栏右侧的主内容层，按 WinUI NavigationView Left 模式绘制。

    标题栏与侧边栏保持透明露出窗口底层；这里绘制内容层、左上角 8 像素圆角
    以及上、左 1 像素 ``CardStrokeColorDefault`` 描边。浅色内容层固定取窗口
    底色 ``#F3F3F3``，不随窗口材质透出底层，实色材质下与侧边栏一致；深色沿用
    ``LayerFillColorDefault``，替代组件库默认的 10 像素圆角和固定底色。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("contentPanel")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.setAutoFillBackground(False)
        qconfig.themeChanged.connect(self.update)

    def paintEvent(self, event):
        """绘制内容层背景、左上圆角与上/左边缘描边。"""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        width = float(self.width())
        height = float(self.height())
        if width <= 0 or height <= 0:
            return
        radius = float(SURFACE_CORNER_RADIUS)
        fill = QPainterPath()
        fill.moveTo(0.0, height + 1.0)
        fill.lineTo(0.0, radius)
        fill.arcTo(QRectF(0.0, 0.0, radius * 2, radius * 2), 180.0, -90.0)
        fill.lineTo(width + 1.0, 0.0)
        fill.lineTo(width + 1.0, height + 1.0)
        fill.closeSubpath()
        painter.fillPath(fill, layer_fill())
        inside_radius = radius - 0.5
        border = QPainterPath()
        border.moveTo(0.5, height + 1.0)
        border.lineTo(0.5, radius)
        border.arcTo(
            QRectF(0.5, 0.5, inside_radius * 2, inside_radius * 2), 180.0, -90.0
        )
        border.lineTo(width + 1.0, 0.5)
        pen = QPen(card_stroke(), 1)
        pen.setCapStyle(Qt.PenCapStyle.FlatCap)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(border)


class SectionCard(FluentCard):
    """带圆角与内边距的页面功能分区。"""

    def __init__(self, parent=None, spacing=12, margins=(20, 18, 20, 18)):
        super().__init__(parent)
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(*margins)
        self.body.setSpacing(spacing)


class _SpinEditorGeometry:
    """修复 Fluent 步进框的编辑区域被压缩的问题。

    当前 Qt 版本下编辑区会被压成 1px 宽，输入内容不可见，这里在尺寸变化、
    显示与主题切换后重新摆正编辑区。
    """

    def _restore_editor(self):
        """编辑区宽度异常时按控件宽度重新布局。"""
        if not hasattr(self, "upButton"):
            return
        editor = self.lineEdit()
        if editor is not None and editor.width() <= 1:
            editor.setGeometry(11, 1, max(1, self.width() - 91), self.height() - 2)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._restore_editor()

    def showEvent(self, event):
        super().showEvent(event)
        self._restore_editor()

    def changeEvent(self, event):
        super().changeEvent(event)
        # 只有样式变化会影响编辑区的内边距；忙碌/字体等事件不必重摆几何。
        if event.type() == QEvent.Type.StyleChange:
            self._restore_editor()


class ReadableSpinBox(_SpinEditorGeometry, SpinBox):
    """整数步进框，编辑区不会被压成 1px。"""


class ReadableDoubleSpinBox(_SpinEditorGeometry, DoubleSpinBox):
    """浮点步进框，编辑区不会被压成 1px。"""


class Ipv4TargetInput(QWidget):
    """四段式 IPv4 目标输入框。"""

    textChanged = Signal(str)
    nextFieldRequested = Signal()

    SEGMENT_WIDTHS = (64, 64, 64, 148)
    PLACEHOLDERS = ("192", "168", "1", "20、1-10、0/24")

    def __init__(
        self, parent=None, object_name="targetAddressInput", field_label="目标地址"
    ):
        super().__init__(parent)
        self.setObjectName(object_name)
        self.segments = []
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(5)
        last_validator = QRegularExpressionValidator(
            QRegularExpression(r"[0-9]{0,3}(?:-[0-9]{0,3}|/[0-9]{0,2})?"), self
        )
        for index, width in enumerate(self.SEGMENT_WIDTHS):
            if index:
                dot = apply_text_color(BodyLabel(".", self), "primary")
                dot.setAlignment(Qt.AlignCenter)
                dot.setFixedWidth(4)
                layout.addWidget(dot)
            edit = LineEdit(self)
            edit.setObjectName("%sSegment%d" % (object_name, index + 1))
            edit.setAccessibleName("%s第 %d 段" % (field_label, index + 1))
            edit.setAlignment(Qt.AlignCenter)
            edit.setFixedWidth(width)
            edit.setMaxLength(3 if index < 3 else 8)
            edit.setPlaceholderText(self.PLACEHOLDERS[index])
            if index < 3:
                edit.setValidator(QIntValidator(0, 255, edit))
                edit.setToolTip("IPv4 第 %d 段（0–255）" % (index + 1))
            else:
                edit.setValidator(last_validator)
                edit.setToolTip("最后一段 IPv4、末段范围或 /24 网段")
            edit.textChanged.connect(self._segments_changed)
            edit.returnPressed.connect(lambda key=index: self._advance(key))
            # 点号由本控件拦截：段内输入“.”等同于按回车，不会写进数字框。
            edit.installEventFilter(self)
            layout.addWidget(edit)
            self.segments.append(edit)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setMinimumWidth(sum(self.SEGMENT_WIDTHS) + 42)

    def text(self):
        """返回四段拼起来的地址文本；四段全空时返回空串。"""
        parts = [edit.text() for edit in self.segments]
        return ".".join(parts) if any(part.strip() for part in parts) else ""

    def setText(self, value):
        """按输入格式拆成四段填入；单段写法支持范围与 /24 后缀。"""
        value = str(value or "").strip()
        if not value:
            parts = ("", "", "", "")
        elif "." in value:
            raw_parts = value.split(".", 3)
            parts = tuple((raw_parts + [""] * 4)[:4])
        elif value.isdigit() or "-" in value or "/" in value:
            parts = (value, "", "", "")
        else:
            parts = ("", "", "", "")
        changed = False
        for edit, part in zip(self.segments, parts, strict=True):
            if edit.text() == part:
                continue
            with QSignalBlocker(edit):
                edit.setText(part)
            changed = True
        if changed:
            self.textChanged.emit(self.text())

    def clear(self):
        """清空四段输入。"""
        self.setText("")

    def is_complete(self):
        """四段都填了内容时返回 True。"""
        return all(edit.text().strip() for edit in self.segments)

    def setError(self, is_error):
        """统一设置四段的错误边框状态。"""
        for edit in self.segments:
            edit.setError(bool(is_error))

    @Slot(str)
    def _segments_changed(self, value):
        self.textChanged.emit(self.text())

    def _advance(self, index):
        """回车后跳到下一段，最后一段则请求聚焦到下一个控件。"""
        if index < len(self.segments) - 1:
            target = self.segments[index + 1]
            target.setFocus()
            target.selectAll()
        else:
            self.nextFieldRequested.emit()

    def eventFilter(self, obj, event):
        """拦截段内的点号按键，按回车的方式跳到下一段。"""
        # 小键盘点号与主键盘点号都送 Key_Period；中文输入法可能在
        # InputMethod 事件里给出“。”，这里一并处理。
        if (
            event.type() == QEvent.Type.KeyPress
            and obj in self.segments
            and (event.key() == Qt.Key.Key_Period or event.text() in (".", "。"))
        ):
            self._advance(self.segments.index(obj))
            return True
        return super().eventFilter(obj, event)


class TargetControls(QWidget):
    """目标地址、端口、轮数与间隔的组合输入区。

    输入值直接写回共享的 ``ConnectionState``，其它页面通过它的 changed
    信号保持同步；地址未填完整时右侧会显示“地址未完成”。文本消息、文件
    传送、设备操作、远程命令与反弹终端共用同一份目标，页面上不重复出现
    第二套目标输入；局域网扫描页选中结果后也写这一份地址。
    """

    def __init__(self, state, parent=None, show_round_options=True):
        super().__init__(parent)
        self.state = state
        # 目标输入区包含固定高度控件，不能被页面的垂直伸缩空间压扁。
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        layout = QVBoxLayout(self)
        layout.setSizeConstraint(QLayout.SetMinimumSize)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        heading = QHBoxLayout()
        heading.addWidget(apply_text_color(BodyLabel("目标设备", self), "primary"))
        heading.addStretch()
        self.target_count = CaptionLabel("0 个目标", self)
        self._target_count_tone = "neutral"
        apply_tone(self.target_count, self._target_count_tone)
        qconfig.themeChanged.connect(self._refresh_theme_tones)
        heading.addWidget(self.target_count)
        layout.addLayout(heading)

        self.target_input = Ipv4TargetInput(self)
        self.device_button = PushButton("选择设备", self)
        self.device_button.setIcon(FluentIcon.PEOPLE)
        self.device_button.setMinimumWidth(106)
        self.device_button.setToolTip("从设备备注中选择目标")
        self.device_button.clicked.connect(self.choose_device)
        self.port_input = ReadableSpinBox(self)
        self.port_input.setRange(1, 65535)
        self.port_input.setFixedWidth(140)
        self.loop_input = ReadableSpinBox(self)
        self.loop_input.setRange(1, 10000)
        self.loop_input.setFixedWidth(124)
        self.interval_input = ReadableDoubleSpinBox(self)
        self.interval_input.setRange(0, 86400)
        self.interval_input.setDecimals(1)
        self.interval_input.setFixedWidth(140)
        self.fields = {
            "target": self.target_input,
            "port": self.port_input,
            "loops": self.loop_input,
            "interval": self.interval_input,
        }
        self.port_input.setValue(state.values["port"])
        self.loop_input.setValue(state.values["loops"])
        self.interval_input.setValue(state.values["interval"])
        if not show_round_options:
            self.loop_input.hide()
            self.interval_input.hide()
        self.target_input.setText(state.resolve_target(state.values["target"]))

        target_column = QVBoxLayout()
        target_column.setSpacing(6)
        target_column.addWidget(
            apply_text_color(CaptionLabel("目标地址", self), "secondary")
        )
        target_row = QHBoxLayout()
        target_row.setSpacing(8)
        target_row.addWidget(self.target_input)
        target_row.addWidget(self.device_button)
        target_row.addStretch()
        target_column.addLayout(target_row)
        layout.addLayout(target_column)

        options_row = QHBoxLayout()
        options_row.setSpacing(16)
        labels = {"port": "UDP 端口", "loops": "发送轮数", "interval": "间隔（秒）"}
        option_names = (
            ("port", "loops", "interval") if show_round_options else ("port",)
        )
        for name in option_names:
            field = self.fields[name]
            column = QVBoxLayout()
            column.setSpacing(6)
            column.addWidget(
                apply_text_color(CaptionLabel(labels[name], self), "secondary")
            )
            column.addWidget(field)
            options_row.addLayout(column)
        options_row.addStretch()
        layout.addLayout(options_row)

        self.alias_hint = apply_text_color(CaptionLabel("", self), "secondary")
        self.alias_hint.setWordWrap(True)
        self.alias_hint.hide()
        layout.addWidget(self.alias_hint)

        self.target_input.textChanged.connect(
            lambda value: state.set_value("target", value)
        )
        self.port_input.valueChanged.connect(
            lambda value: state.set_value("port", value)
        )
        self.loop_input.valueChanged.connect(
            lambda value: state.set_value("loops", value)
        )
        self.interval_input.valueChanged.connect(
            lambda value: state.set_value("interval", value)
        )
        self.target_input.nextFieldRequested.connect(self._focus_options)
        state.changed.connect(self._on_changed)
        state.aliases.changed.connect(self._aliases_changed)
        self._set_tab_order()
        self._update_count()
        self.interval_input.setEnabled(state.values["loops"] > 1)

    def _set_tab_order(self):
        """让 Tab 依次经过四段地址、选择设备、端口、轮数与间隔。"""
        segments = self.target_input.segments
        for current, following in pairwise(segments):
            QWidget.setTabOrder(current, following)
        QWidget.setTabOrder(segments[-1], self.device_button)
        QWidget.setTabOrder(self.device_button, self.port_input)
        QWidget.setTabOrder(self.port_input, self.loop_input)
        QWidget.setTabOrder(self.loop_input, self.interval_input)

    def _focus_options(self):
        """地址填完后把焦点交给端口输入框。"""
        self.port_input.setFocus()
        self.port_input.selectAll()

    @Slot()
    def _aliases_changed(self):
        """备注被改名或改地址后，同步刷新输入框里的显示值。"""
        matched = self.state.aliases.match(self.state.values["target"])
        if matched is not None:
            with QSignalBlocker(self.target_input):
                if self.target_input.text() != matched[1]:
                    self.target_input.setText(matched[1])
        self._update_count()

    def choose_device(self):
        """从设备备注里挑一个作为目标；没有备注时给出引导。"""
        if not self.state.aliases.items():
            self._show_empty_alias_dialog()
            return
        dialog, selector = self._create_device_dialog()
        if dialog.exec():
            name = selector.currentData()
            if name:
                self.state.set_value("target", name)

    def _show_empty_alias_dialog(self):
        dialog = FluentDialog(
            "选择设备", "还没有设备备注，请先在“设备备注”页面添加。", self
        )
        dialog.cancelButton.hide()
        dialog.yesButton.setText("知道了")
        dialog.setFixedSize(360, 196)
        center_dialog(dialog)
        dialog.exec()

    def _create_device_dialog(self):
        dialog = FluentDialog("选择设备", "选择一个设备备注作为当前目标：", self)
        dialog.setFixedSize(420, 236)
        selector = FluentComboBox(dialog)
        for name, address in self.state.aliases.items():
            selector.addItem("%s  ·  %s" % (name, address), userData=name)
        current = self.state.aliases.match(self.state.values["target"])
        if current is not None:
            index = selector.findData(current[0])
            if index >= 0:
                selector.setCurrentIndex(index)
        dialog.textLayout.addWidget(selector, 0, Qt.AlignmentFlag.AlignLeft)
        dialog.yesButton.setText("选择")
        dialog.cancelButton.setText("取消")
        center_dialog(dialog)
        return dialog, selector

    @Slot(str, object)
    def _on_changed(self, name, value):
        """共享状态变化时回写控件，期间屏蔽信号避免循环触发。"""
        field = self.fields[name]
        if name == "target":
            display = self.state.resolve_target(value) if str(value).strip() else ""
            with QSignalBlocker(field):
                if field.text() != display:
                    field.setText(display)
                field.setError(False)
                self._update_count()
        else:
            with QSignalBlocker(field):
                if field.value() != value:
                    field.setValue(value)
        self.interval_input.setEnabled(self.state.values["loops"] > 1)

    def _update_alias_hint(self, text):
        """命中设备备注时在输入框下方提示对应地址。"""
        matched = self.state.aliases.match(text)
        if matched:
            self.alias_hint.setText("备注「%s」→ %s" % matched)
            self.alias_hint.show()
        else:
            self.alias_hint.hide()

    def _set_target_count(self, text, tone="neutral"):
        """更新目标计数文字与语义色；文本和语气都没变时跳过重绘。"""
        if text == self.target_count.text() and tone == self._target_count_tone:
            return
        self._target_count_tone = tone
        self.target_count.setText(text)
        apply_tone(self.target_count, tone)

    def _refresh_theme_tones(self):
        refresh_tone(self.target_count)

    def _update_count(self):
        """按当前地址重新计算目标数量并提示地址是否可用。"""
        text = self.state.values["target"].strip()
        self._update_alias_hint(text)
        if not text:
            self._set_target_count("0 个目标")
            self.target_input.setError(False)
            return
        try:
            # 输入过程中只关心数量，不需要把 /24 展开成 254 个地址对象。
            count = system_net_targets.count_targets(self.state.resolve_target(text))
        except OSError, ValueError:
            incomplete = not self.target_input.is_complete()
            self._set_target_count("地址未完成", "warning" if incomplete else "error")
            self.target_input.setError(not incomplete)
        else:
            self._set_target_count("%d 个目标" % count)
            self.target_input.setError(False)


class TaskFooter(QWidget):
    """页面底部的任务栏：状态文字、进度环与发送、取消按钮。

    Attributes:
        ring: 不确定进度环，任务运行时显示。
        log_button: 任务结束后出现的“查看运行日志”按钮。
    """

    requested = Signal()
    cancelled = Signal()
    viewLogs = Signal()

    def __init__(self, button_text, parent=None, icon=FluentIcon.SEND):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 12, 0, 0)
        layout.setSpacing(12)
        self.ring = IndeterminateProgressRing(self, start=False)
        self.ring.setFixedSize(18, 18)
        self.ring.setStrokeWidth(2)
        self.ring.hide()
        self._busy = False
        self._keep_status = False
        self._status_tone = "neutral"
        self.status = CaptionLabel("", self)
        apply_tone(self.status, self._status_tone)
        qconfig.themeChanged.connect(self._refresh_theme_tones)
        self.status.hide()
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.status.setMinimumWidth(0)
        self.status.setWordWrap(True)
        self.log_button = tool_button(
            FluentIcon.HISTORY, "查看运行日志", self, self.viewLogs.emit
        )
        self.log_button.setVisible(False)
        self.cancel_button = PushButton("取消", self)
        self.cancel_button.setIcon(FluentIcon.CANCEL)
        self.cancel_button.setEnabled(False)
        self.cancel_button.setMinimumWidth(92)
        self.send_button = PrimaryPushButton(button_text, self)
        self.send_button.setIcon(icon)
        self.send_button.setMinimumWidth(130)
        self.send_button.setMinimumHeight(36)
        self.cancel_button.clicked.connect(lambda checked=False: self.cancelled.emit())
        self.send_button.clicked.connect(lambda checked=False: self.requested.emit())
        layout.addWidget(self.ring)
        layout.addWidget(self.status, 1)
        layout.addWidget(self.log_button)
        layout.addWidget(self.cancel_button)
        layout.addWidget(self.send_button)

    def set_busy(self, busy, cancellable=False, queueable=False):
        """按忙碌状态切换按钮可用性与进度环。"""
        self.send_button.setEnabled(not busy or queueable)
        self.cancel_button.setEnabled(busy and cancellable)
        if busy:
            self.log_button.setVisible(False)
        self._busy = bool(busy)
        self.ring.setVisible(busy)
        # 隐藏页面的进度环不必运行动画，切回时 showEvent 再启动。
        if busy and self.isVisible():
            self.ring.start()
        else:
            self.ring.stop()

    def showEvent(self, event):
        """页面显示时恢复忙碌状态下的进度环动画。"""
        super().showEvent(event)
        if self._busy:
            self.ring.start()

    def hideEvent(self, event):
        """页面隐藏时停掉进度环，避免隐藏页持续重绘。"""
        self.ring.stop()
        super().hideEvent(event)

    def set_status(self, text="", tone="neutral"):
        """显示状态文字，空文本时隐藏该行。"""
        self._keep_status = False
        self.log_button.setVisible(False)
        self._status_tone = tone
        apply_tone(self.status, tone)
        self.status.setText(text)
        self.status.setVisible(bool(text))

    def set_result(self, text, tone="neutral"):
        """显示任务最终结果，并在忙碌状态解除后继续保留。"""
        self.set_status(text, tone)
        self._keep_status = bool(text)
        self.log_button.setVisible(bool(text))

    def set_temporary_status(self, text="", tone="neutral"):
        """显示临时状态；已有保留的任务结果时不要把它和日志按钮抹掉。"""
        if self._keep_status:
            return
        self.set_status(text, tone)

    def finish_status(self):
        """任务结束后清空进度文字；最终结果由 ``set_result`` 保留。"""
        if self._keep_status:
            return
        self.status.hide()

    def _refresh_theme_tones(self):
        refresh_tone(self.status)


def task_footer_card(parent, button_text, icon=FluentIcon.SEND, hide_cancel=False):
    """创建统一样式的任务底栏卡片。

    Args:
        parent: 卡片所属页面。
        button_text: 主操作按钮文字。
        icon: 主操作按钮图标。
        hide_cancel: 是否隐藏取消按钮。

    Returns:
        ``(card, footer)`` 元组。
    """
    card = SectionCard(parent, spacing=0, margins=(8, 8, 8, 8))
    footer = TaskFooter(button_text, card, icon)
    if hide_cancel:
        footer.cancel_button.hide()
    card.body.addWidget(footer)
    return card, footer
