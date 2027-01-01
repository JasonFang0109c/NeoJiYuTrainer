# SPDX-License-Identifier: GPL-3.0-or-later
"""界面视觉令牌：圆角、卡片填充与描边统一取 WinUI 3 的主题资源。

数值与圆角分级参照 Windows 11 的 WinUI 3 主题资源，改动时请一并更新
``Docs/Dev/Interface.md`` 的对照表：

- 圆角：WinUI 的 ``ControlCornerRadius`` 4 像素，项目用于表格、文件树、
  首页功能卡与设置卡（组件库按钮、输入框、下拉框仍沿用其 5 像素圆角）；
  ``OverlayCornerRadius`` 8 像素用于弹出菜单（``round_menu`` 把组件库默认的
  9 像素改为 8 像素），对话框沿用组件库/系统默认；``ToolTip`` 例外仍用
  4 像素。大容器与其余卡片沿用 8 像素（项目令牌 ``SURFACE_CORNER_RADIUS``，
  不是 WinUI 资源名）：导航栏右侧内容层左上角、首页横幅与快捷入口、各页面
  卡片与关于页卡片。
- 内容层填充：浅色固定取窗口底色 ``#F3F3F3``，不随窗口材质透出底层，实色
  材质下与标题栏、侧边栏同色；深色沿用 WinUI ``LayerFillColorDefault``
  ``#4C3A3A3A``，在实色底 ``#202020`` 上约呈 ``#282828``。用于导航栏右侧的
  ``ContentPanel``；标题栏与侧边栏保持透明，露出窗口底层的 Mica、亚克力或实色底。
- 卡片填充：浅色取内置 Windows 设置卡片实测的 50% 白 ``#80FFFFFF``，
  深色 ``#0DFFFFFF``；压在内容层上浅色约呈 ``#F9F9F9``、深色约 ``#333333``。
  CommunityToolkit 的 ``CardBackgroundFillColorDefault`` 浅色略高，会继续偏亮。
- 卡片描边：``CardStrokeColorDefault``，浅色 ``#0F000000``、
  深色 ``#19000000``；同一描边色也用于内容层的上、左边缘。
- 窗口底色：``SolidBackgroundFillColorBase``，浅色 ``#F3F3F3``、
  深色 ``#202020``。
- 文本填充：``TextFillColorPrimary`` 用于正文与标题，``TextFillColorSecondary``
  用于说明、元数据和辅助文字，``TextFillColorTertiary``/``TextFillColorDisabled``
  仅用于按压与禁用状态。
- 状态提示：正常、提醒、错误与中性四种语气色，深浅主题各取一档；中性语气沿用
  次要文字色。
- 强调色：默认橙色 ``#F98524``、可选蓝色 ``#0067C0``，也可以跟随 Windows
  设置里的强调色；跟随系统时读注册表里的 ``AccentColorMenu``。
- 首页画廊：链接卡与功能卡布局参考上游 Fluent Pro Gallery；横幅使用暖色
  渐隐底色，右上角放置项目应用图标并随横幅宽度缩放、顶部略裁切；横幅内的
  链接卡使用 95% 不透明的浅灰填充与浅灰描边。
"""

from PySide6.QtCore import QSettings
from PySide6.QtGui import QColor, QFont, QFontDatabase
from qfluentwidgets import isDarkTheme, setCustomStyleSheet

from NeoJiYuTrainer.Features.Settings.Data import (
    ACCENT_BLUE,
    ACCENT_ORANGE,
    ACCENT_SYSTEM,
    DEFAULT_THEME_ACCENT,
)

# 表格、文件树、首页功能卡与设置卡。
CONTROL_CORNER_RADIUS = 4
# 大容器与其余卡片：右侧内容层左上角、首页横幅与快捷入口、页面卡片、关于页卡片。
SURFACE_CORNER_RADIUS = 8
# 弹出菜单（下拉框菜单、托盘菜单）；对话框沿用组件库默认圆角。
OVERLAY_CORNER_RADIUS = 8

# WinUI 3 字号（有效像素）：Caption 12、Body 14、Body Large 18、Subtitle 20、
# Title 28、Title Large 40、Display 68。组件库标签已内置对应字号；直接设置
# 字体时从这里的常用字号取值。
CAPTION_FONT_PIXELS = 12
CAPTION_LINE_HEIGHT = 16
BODY_FONT_PIXELS = 14
BODY_LINE_HEIGHT = 20
BODY_LARGE_FONT_PIXELS = 18
BODY_LARGE_LINE_HEIGHT = 24
TITLE_LARGE_LINE_HEIGHT = 52
# 页面一级标题按 WinUI Title 28 / 36 等比缩放到 24px：
# 行高 36 × 24 ÷ 28 ≈ 30.9，取 31px。
PAGE_TITLE_FONT_PIXELS = 24
PAGE_TITLE_LINE_HEIGHT = 31
# 二级标题取 WinUI Subtitle，按同一 24 / 28 比例折算：
# 字号 20 × 24 ÷ 28 ≈ 17.1 取 17px，行高 28 × 24 ÷ 28 = 24px。
SUBTITLE_FONT_PIXELS = 17
SUBTITLE_LINE_HEIGHT = 24
MONOSPACE_FONT_FAMILIES = ("Cascadia Mono", "Consolas", "Courier New")


def monospace_font(pixel_size=BODY_FONT_PIXELS):
    """返回命令、终端与调试输出使用的等宽字体。"""
    installed = set(QFontDatabase.families())
    families = [name for name in MONOSPACE_FONT_FAMILIES if name in installed]
    font = QFont()
    font.setFamilies(families or ["Consolas"])
    font.setPixelSize(pixel_size)
    return font


CARD_FILL_LIGHT = "#80FFFFFF"
CARD_FILL_DARK = "#0DFFFFFF"
# 内容层：浅色固定取窗口底色 #F3F3F3，实色材质下与侧边栏一致；
# 深色沿用 WinUI LayerFillColorDefault。
LAYER_FILL_LIGHT = "#F3F3F3"
LAYER_FILL_DARK = "#4C3A3A3A"
CARD_STROKE_LIGHT = "#0F000000"
CARD_STROKE_DARK = "#19000000"

# 首页横幅：暖色渐隐底色，右上角绘制项目应用图标；链接卡沿用上游 LinkCard。
BANNER_TOP_LIGHT = "#F7E7D6"
BANNER_TOP_DARK = "#281711"
LINK_CARD_FILL_LIGHT = "#F2F9F9F9"
LINK_CARD_FILL_DARK = "#F2272727"
LINK_CARD_STROKE_LIGHT = "#EAEAEA"
LINK_CARD_STROKE_DARK = "#2E2E2E"

WINDOW_BACKGROUND_LIGHT = "#F3F3F3"
WINDOW_BACKGROUND_DARK = "#202020"

# WinUI 3 文本填充色，顺序为浅色、深色；尚未实现系统高对比度文字色适配。
# primary 用于正文与标题，secondary 用于说明、元数据和辅助文字；
# tertiary 仅按压态，disabled 仅禁用态，不用于普通文本。
TEXT_FILL_COLORS = {
    "primary": ("#E4000000", "#FFFFFFFF"),
    "secondary": ("#9E000000", "#C5FFFFFF"),
    "tertiary": ("#72000000", "#87FFFFFF"),
    "disabled": ("#5C000000", "#5DFFFFFF"),
}

# 状态提示的语义色取自 WinUI 的系统色板，深色主题各换一档更亮的同色系。
TONE_COLORS = {
    "ok": ("#107C10", "#6CCB5F"),
    "warning": ("#9D5D00", "#FCE100"),
    "error": ("#C42B1C", "#FF99A4"),
    "neutral": TEXT_FILL_COLORS["secondary"],
}

# 滚动条滑块用低透明度的黑白覆盖色，浅色主题压黑、深色主题提白。
SCROLL_HANDLE_LIGHT = (0, 0, 0, 70)
SCROLL_HANDLE_DARK = (255, 255, 255, 60)
SCROLL_GROOVE_LIGHT = (0, 0, 0, 0)
SCROLL_GROOVE_DARK = (255, 255, 255, 0)

# 强调色：橙色为默认主题色，取 WinUI 状态橙的浅色档；蓝色保留为可选项。
ACCENT_COLORS = {
    ACCENT_BLUE: "#0067c0",
    ACCENT_ORANGE: "#f98524",
}

SYSTEM_ACCENT_FALLBACK = "#0078d4"

# 强调色在注册表里按 ABGR 存放，先读“设置里选的强调色”，再退回 DWM 的窗口色。
SYSTEM_ACCENT_REGISTRY = (
    (
        "HKEY_CURRENT_USER\\Software\\Microsoft\\Windows\\CurrentVersion\\Explorer\\Accent",
        "AccentColorMenu",
    ),
    ("HKEY_CURRENT_USER\\Software\\Microsoft\\Windows\\DWM", "AccentColor"),
)


def system_accent_color():
    """返回 Windows 设置里的强调色。

    强调色以 ``0xAABBGGRR`` 存在注册表里，按 ABGR 取出 RGB；注册表读不到
    （非 Windows 或键被清理）时退回 Windows 11 的系统默认蓝。

    Returns:
        QColor: 系统强调色。
    """
    for path, name in SYSTEM_ACCENT_REGISTRY:
        store = QSettings(path, QSettings.Format.NativeFormat)
        value = store.value(name)
        if isinstance(value, int) and value & 0xFFFFFF:
            return QColor(value & 0xFF, (value >> 8) & 0xFF, (value >> 16) & 0xFF)
    return QColor(SYSTEM_ACCENT_FALLBACK)


def accent_color(accent):
    """把设置页选中的主题色换算成颜色。

    Args:
        accent: ``system``、``orange`` 或 ``blue``；未知值按默认橙色处理。

    Returns:
        QColor: 该选项对应的强调色。
    """
    if accent == ACCENT_SYSTEM:
        return system_accent_color()
    return QColor(ACCENT_COLORS.get(accent, ACCENT_COLORS[DEFAULT_THEME_ACCENT]))


_CARD_FILL = {True: QColor(CARD_FILL_DARK), False: QColor(CARD_FILL_LIGHT)}
_LAYER_FILL = {True: QColor(LAYER_FILL_DARK), False: QColor(LAYER_FILL_LIGHT)}
_CARD_STROKE = {True: QColor(CARD_STROKE_DARK), False: QColor(CARD_STROKE_LIGHT)}
_LINK_CARD_FILL = {
    True: QColor(LINK_CARD_FILL_DARK),
    False: QColor(LINK_CARD_FILL_LIGHT),
}
_LINK_CARD_STROKE = {
    True: QColor(LINK_CARD_STROKE_DARK),
    False: QColor(LINK_CARD_STROKE_LIGHT),
}
_BANNER_TOP = {True: QColor(BANNER_TOP_DARK), False: QColor(BANNER_TOP_LIGHT)}


def card_fill():
    """返回当前主题下的卡片填充色。"""
    return QColor(_CARD_FILL[isDarkTheme()])


def link_card_fill(dark=None):
    """返回首页横幅内链接卡的填充色；``None`` 表示跟随当前主题。"""
    if dark is None:
        dark = isDarkTheme()
    return QColor(_LINK_CARD_FILL[dark])


def link_card_stroke(dark=None):
    """返回首页横幅内链接卡的描边色；``None`` 表示跟随当前主题。"""
    if dark is None:
        dark = isDarkTheme()
    return QColor(_LINK_CARD_STROKE[dark])


def banner_background(dark=None):
    """返回首页横幅的顶部渐变色；``None`` 表示跟随当前主题。"""
    if dark is None:
        dark = isDarkTheme()
    return QColor(_BANNER_TOP[dark])


def layer_fill(dark=None):
    """返回内容层填充色；``None`` 表示跟随当前主题。"""
    if dark is None:
        dark = isDarkTheme()
    return QColor(_LAYER_FILL[dark])


def card_stroke():
    """返回当前主题下的卡片与内容层描边色。"""
    return QColor(_CARD_STROKE[isDarkTheme()])


_WINDOW_BACKGROUND = {
    True: QColor(WINDOW_BACKGROUND_DARK),
    False: QColor(WINDOW_BACKGROUND_LIGHT),
}


def window_background(dark=None):
    """返回窗口底色；``None`` 表示跟随当前主题。

    Args:
        dark: 指定深色或浅色，省略时按当前主题判断。

    Returns:
        QColor: 对应主题的窗口底色。
    """
    if dark is None:
        dark = isDarkTheme()
    return QColor(_WINDOW_BACKGROUND[dark])


def text_color(role="primary", dark=None):
    """返回 WinUI 文本填充色。

    Args:
        role: ``primary``、``secondary``、``tertiary`` 或 ``disabled``。
        dark: 指定深色或浅色，省略时按当前主题判断。

    Returns:
        QColor: 对应角色的文本颜色。
    """
    light, dark_color = TEXT_FILL_COLORS.get(role, TEXT_FILL_COLORS["primary"])
    if dark is None:
        dark = isDarkTheme()
    return QColor(dark_color if dark else light)


def qss_text_color(role="primary", dark=None):
    """返回可直接写入 QSS 的 WinUI 文本填充色。

    Args:
        role: ``primary``、``secondary``、``tertiary`` 或 ``disabled``。
        dark: 指定深色或浅色，省略时按当前主题判断。

    Returns:
        str: 始终为 ``#AARRGGBB`` 颜色文本，不透明色的 alpha 为 ``ff``。
    """
    return text_color(role, dark).name(QColor.NameFormat.HexArgb)


def _color_text(color):
    """输出 CSS 颜色文本；带透明度时使用 Qt 的 #AARRGGBB 格式。"""
    if color.alpha() != 255:
        return color.name(QColor.NameFormat.HexArgb)
    return color.name()


def qss_color(color):
    """把颜色转为 QSS 或富文本可用的文本，半透明色保留 alpha。"""
    return _color_text(QColor(color))


def apply_text_color(widget, role="primary"):
    """把 WinUI 文本填充色写到标签，返回该控件。

    Fluent 标签通过 ``setTextColor`` 同时登记深浅两套颜色，主题切换时自动
    跟随；其他控件退回普通样式表。说明和元数据使用 ``secondary``。

    Args:
        widget: 标签控件。
        role: ``primary``、``secondary``、``tertiary`` 或 ``disabled``。

    Returns:
        传入的控件，方便在构造表达式里链式调用。
    """
    light, dark = TEXT_FILL_COLORS.get(role, TEXT_FILL_COLORS["primary"])
    if hasattr(widget, "setTextColor"):
        widget.setTextColor(QColor(light), QColor(dark))
        return widget
    setCustomStyleSheet(
        widget,
        "QLabel { color: %s; }" % light,
        "QLabel { color: %s; }" % dark,
    )
    widget.setStyleSheet("QLabel { color: %s; }" % _color_text(text_color(role)))
    return widget


def tone_color(tone):
    """返回状态提示文字的颜色。

    Args:
        tone: ``ok``、``warning``、``error`` 或 ``neutral``。

    Returns:
        QColor: 当前主题下的语义色。
    """
    light, dark = TONE_COLORS[tone]
    return QColor(dark if isDarkTheme() else light)


def apply_tone(widget, tone, force=False):
    """把语气色写到控件并登记深浅两套值，供主题切换后保持颜色。

    组件库标签在主题变化时会重设整段样式表；只写 ``setStyleSheet`` 会被
    覆盖，必须同时用 ``setCustomStyleSheet`` 登记深色/浅色两套自定义样式。

    Args:
        widget: 任意 Qt 控件。
        tone: ``ok``、``warning``、``error`` 或 ``neutral``；None/空串清除样式。
        force: 为真时即使语气未变也强制重设（主题切换时使用）。
    """
    key = str(tone) if tone else ""
    if not force and widget.property("jiyuTone") == key:
        return
    widget.setProperty("jiyuTone", key)
    if tone:
        light, dark = TONE_COLORS[str(tone)]
        setCustomStyleSheet(
            widget,
            "QLabel { color: %s; }" % light,
            "QLabel { color: %s; }" % dark,
        )
        widget.setStyleSheet(
            "QLabel { color: %s; }" % _color_text(tone_color(str(tone)))
        )
    else:
        setCustomStyleSheet(widget, "", "")
        widget.setStyleSheet("")


def refresh_tone(widget):
    """按控件记录的语气重新应用当前主题下的颜色。"""
    tone = widget.property("jiyuTone")
    if tone:
        apply_tone(widget, tone, force=True)


def scroll_colors():
    """返回滚动条的轨道色与滑块色，顺序为浅色、深色两套。

    Returns:
        tuple: ``(groove_light, groove_dark, handle_light, handle_dark)``，
            每项都是 ``QColor``。
    """
    return (
        QColor(*SCROLL_GROOVE_LIGHT),
        QColor(*SCROLL_GROOVE_DARK),
        QColor(*SCROLL_HANDLE_LIGHT),
        QColor(*SCROLL_HANDLE_DARK),
    )
