# SPDX-License-Identifier: GPL-3.0-or-later
"""首页：参考 Fluent Pro Gallery 的横幅入口与分组示例卡片。"""

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPixmap,
)
from PySide6.QtWidgets import (
    QHBoxLayout,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    FlowLayout,
    IconWidget,
    LargeTitleLabel,
    StrongBodyLabel,
    SubtitleLabel,
    getFont,
)
from qfluentwidgets import FluentIcon as FIF

from NeoJiYuTrainer.Shared.BuildInfo import version_text
from NeoJiYuTrainer.Shared.Resources import resource_path
from NeoJiYuTrainerUI.Gui.Theme import (
    BODY_LARGE_FONT_PIXELS,
    BODY_LARGE_LINE_HEIGHT,
    BODY_LINE_HEIGHT,
    CAPTION_LINE_HEIGHT,
    CONTROL_CORNER_RADIUS,
    SUBTITLE_FONT_PIXELS,
    SUBTITLE_LINE_HEIGHT,
    SURFACE_CORNER_RADIUS,
    TITLE_LARGE_LINE_HEIGHT,
    apply_text_color,
    banner_background,
    link_card_fill,
    link_card_stroke,
)
from NeoJiYuTrainerUI.Gui.Widgets.Common import (
    FluentCard,
    paint_card_surface,
    scroll_page,
)
from NeoJiYuTrainerUI.Gui.Widgets.Page import Page

# 二级标题到首行卡片 12，分区间 24（WinUI 间距阶梯大间隔，为组内两倍）。
SECTION_GROUP_GAP = 24
SECTION_HEADING_GAP = 12
# 卡片流式排布间距，对应上游 SampleCardView 的横纵 12 像素。
CARD_FLOW_SPACING = 12


class ShortcutCard(FluentCard):
    """横幅内的顶部快捷入口：图标、标题、说明与右下角外链箭头。"""

    WIDTH = 198
    MIN_WIDTH = 160
    HEIGHT = 220
    ICON_SIZE = 48
    ARROW_SIZE = 16
    PADDING_TOP = 24
    PADDING_LEFT = 24
    PADDING_RIGHT = 12
    PADDING_BOTTOM = 12
    ICON_TEXT_GAP = 20
    TITLE_DESCRIPTION_GAP = 12

    def __init__(self, icon, title, description, parent=None):
        super().__init__(parent)
        self.setMinimumWidth(self.MIN_WIDTH)
        self.setMaximumWidth(self.WIDTH)
        self.setFixedHeight(self.HEIGHT)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setBorderRadius(SURFACE_CORNER_RADIUS)
        self.setClickEnabled(True)
        self.setCursor(Qt.PointingHandCursor)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(
            self.PADDING_LEFT,
            self.PADDING_TOP,
            self.PADDING_RIGHT,
            self.PADDING_BOTTOM,
        )
        layout.setSpacing(0)
        layout.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.icon_widget = IconWidget(icon, self)
        self.icon_widget.setFixedSize(self.ICON_SIZE, self.ICON_SIZE)
        layout.addWidget(self.icon_widget)
        layout.addSpacing(self.ICON_TEXT_GAP)
        self.title_label = apply_text_color(BodyLabel(title, self), "primary")
        self.title_label.setFont(getFont(BODY_LARGE_FONT_PIXELS, QFont.Weight.DemiBold))
        self.title_label.setFixedHeight(BODY_LARGE_LINE_HEIGHT)
        layout.addWidget(self.title_label)
        layout.addSpacing(self.TITLE_DESCRIPTION_GAP)
        self.description_label = apply_text_color(
            CaptionLabel(description, self), "secondary"
        )
        self.description_label.setWordWrap(True)
        self.description_label.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.description_label.setFixedHeight(CAPTION_LINE_HEIGHT)
        layout.addWidget(self.description_label)
        layout.addStretch(1)
        footer = QHBoxLayout()
        footer.setContentsMargins(0, 0, 0, 0)
        footer.addStretch()
        self.arrow = IconWidget(FIF.LINK, self)
        self.arrow.setFixedSize(self.ARROW_SIZE, self.ARROW_SIZE)
        footer.addWidget(self.arrow)
        layout.addLayout(footer)
        for child in (
            self.icon_widget,
            self.title_label,
            self.description_label,
            self.arrow,
        ):
            child.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def sizeHint(self):
        """卡片在空间充足时按上游 LinkCard 的 198×220 显示。"""
        return QSize(self.WIDTH, self.HEIGHT)

    def resizeEvent(self, event):
        """宽度变化后让说明按新宽度换行，两块内容始终落在卡片内。"""
        super().resizeEvent(event)
        self.layout().activate()
        self._sync_description_height()

    def _sync_description_height(self):
        """按说明标签当前宽度更新换行后的高度。"""
        width = self.description_label.width()
        if width <= 0:
            return
        needed = max(CAPTION_LINE_HEIGHT, self.description_label.heightForWidth(width))
        if self.description_label.height() != needed:
            self.description_label.setFixedHeight(needed)

    def paintEvent(self, event):
        """按上游 LinkCard 绘制半透明浅灰底与浅灰描边。"""
        paint_card_surface(self, link_card_fill(), link_card_stroke())


class ActionCard(FluentCard):
    """分组内的功能入口卡片：左侧图标，右侧标题与说明垂直居中。"""

    WIDTH = 360
    HEIGHT = 84
    ICON_SIZE = 32
    PADDING_LEFT = 20
    PADDING_RIGHT = 16
    ICON_TEXT_GAP = 24
    TEXT_GAP = 2
    TEXT_WIDTH = WIDTH - PADDING_LEFT - PADDING_RIGHT - ICON_SIZE - ICON_TEXT_GAP

    def __init__(self, icon, title, description, parent=None):
        super().__init__(parent)
        self.setBorderRadius(CONTROL_CORNER_RADIUS)
        self.setFixedSize(self.WIDTH, self.HEIGHT)
        self.setClickEnabled(True)
        self.setCursor(Qt.PointingHandCursor)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(self.PADDING_LEFT, 0, self.PADDING_RIGHT, 0)
        layout.setSpacing(self.ICON_TEXT_GAP)
        layout.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        self.icon_widget = IconWidget(icon, self)
        self.icon_widget.setFixedSize(self.ICON_SIZE, self.ICON_SIZE)
        layout.addWidget(self.icon_widget, 0, Qt.AlignmentFlag.AlignVCenter)
        text = QVBoxLayout()
        text.setContentsMargins(0, 0, 0, 0)
        text.setSpacing(self.TEXT_GAP)
        text.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        self.title_label = apply_text_color(StrongBodyLabel(title, self), "primary")
        self.title_label.setFixedWidth(self.TEXT_WIDTH)
        self.title_label.setFixedHeight(BODY_LINE_HEIGHT)
        self.description_label = apply_text_color(
            CaptionLabel(description, self), "secondary"
        )
        self.description_label.setWordWrap(True)
        self.description_label.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.description_label.setFixedWidth(self.TEXT_WIDTH)
        self.description_label.setFixedHeight(
            max(
                CAPTION_LINE_HEIGHT,
                self.description_label.heightForWidth(self.TEXT_WIDTH),
            )
        )
        text.addWidget(self.title_label)
        text.addWidget(self.description_label)
        layout.addLayout(text, 1)
        for child in (self.icon_widget, self.title_label, self.description_label):
            child.setAttribute(Qt.WA_TransparentForMouseEvents, True)


class _BannerWidget(QWidget):
    """首页顶部横幅：暖色渐隐底与右上角应用图标，承托标题和四张链接卡。"""

    HEIGHT = 336
    TITLE_MARGIN_LEFT = 28
    LINK_MARGIN_LEFT = 36
    LINK_MARGIN_RIGHT = 36
    APP_ICON_WIDTH_RATIO = 0.27
    APP_ICON_MIN_SIZE = 189.0
    APP_ICON_MAX_SIZE = 270.0
    APP_ICON_CENTER_X_FACTOR = 0.58
    APP_ICON_CENTER_Y_FACTOR = 0.27

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(self.HEIGHT)
        self._app_icon = QPixmap(str(resource_path("Icons", "App-512.png")))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 20, 0, 0)
        layout.setSpacing(0)

        title_row = QHBoxLayout()
        title_row.setContentsMargins(self.TITLE_MARGIN_LEFT, 0, 0, 0)
        self.title_label = apply_text_color(
            LargeTitleLabel("NeoJiYuTrainer", self), "primary"
        )
        self.title_label.setFixedHeight(TITLE_LARGE_LINE_HEIGHT)
        title_row.addWidget(self.title_label)
        title_row.addStretch(1)
        layout.addLayout(title_row)

        subtitle_row = QHBoxLayout()
        subtitle_row.setContentsMargins(self.TITLE_MARGIN_LEFT, 4, 0, 0)
        self.subtitle_label = apply_text_color(
            CaptionLabel("对抗极域电子教室的课堂工具 · 版本 %s" % version_text(), self),
            "secondary",
        )
        self.subtitle_label.setFixedHeight(CAPTION_LINE_HEIGHT)
        subtitle_row.addWidget(self.subtitle_label)
        subtitle_row.addStretch(1)
        layout.addLayout(subtitle_row)
        layout.addStretch(1)

        self.link_host = QWidget(self)
        self.link_layout = QHBoxLayout(self.link_host)
        self.link_layout.setContentsMargins(
            self.LINK_MARGIN_LEFT, 0, self.LINK_MARGIN_RIGHT, 0
        )
        self.link_layout.setSpacing(CARD_FLOW_SPACING)
        self.link_layout.setAlignment(Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.link_host)

    def paintEvent(self, event):
        """绘制圆角横幅底色和右上角应用图标。"""
        painter = QPainter(self)
        painter.setRenderHints(
            QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
        )
        painter.setPen(Qt.PenStyle.NoPen)
        width = float(self.width())
        height = float(self.height())
        if width <= 0 or height <= 0:
            return
        radius = float(SURFACE_CORNER_RADIUS)
        clip = QPainterPath()
        clip.moveTo(0.0, height)
        clip.lineTo(0.0, radius)
        clip.quadTo(0.0, 0.0, radius, 0.0)
        clip.lineTo(width, 0.0)
        clip.lineTo(width, height)
        clip.closeSubpath()
        top_color = banner_background()
        fade = QColor(top_color)
        fade.setAlpha(0)
        gradient = QLinearGradient(0.0, 0.0, 0.0, height)
        gradient.setColorAt(0.0, top_color)
        gradient.setColorAt(1.0, fade)
        painter.fillPath(clip, gradient)
        painter.setClipPath(clip)
        self._paint_app_icon(painter, width)

    @classmethod
    def _app_icon_geometry(cls, width):
        """按横幅宽度返回应用图标的尺寸与中心坐标。

        中心纵坐标落在图标高度的 27% 处，使图标顶部超出横幅并被裁掉约 23%。
        """
        size = max(
            cls.APP_ICON_MIN_SIZE,
            min(cls.APP_ICON_MAX_SIZE, width * cls.APP_ICON_WIDTH_RATIO),
        )
        center_x = width - size * cls.APP_ICON_CENTER_X_FACTOR
        center_y = size * cls.APP_ICON_CENTER_Y_FACTOR
        return size, center_x, center_y

    def _paint_app_icon(self, painter, width):
        """在右上角按原布局位置绘制应用图标，随横幅宽度缩放并裁切顶部。"""
        if self._app_icon.isNull():
            return
        size, center_x, center_y = self._app_icon_geometry(width)
        target = QRectF(
            center_x - size / 2,
            center_y - size / 2,
            size,
            size,
        )
        painter.drawPixmap(target, self._app_icon, QRectF(self._app_icon.rect()))


class _SampleSection(QWidget):
    """一组示例卡片：17px 项目二级标题加流式排布的 360×84 卡片。"""

    def __init__(self, title, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(36, 0, 36, 0)
        layout.setSpacing(SECTION_HEADING_GAP)
        self.title_label = apply_text_color(SubtitleLabel(title, self), "primary")
        self.title_label.setFont(getFont(SUBTITLE_FONT_PIXELS, QFont.Weight.DemiBold))
        self.title_label.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        self.title_label.setFixedHeight(SUBTITLE_LINE_HEIGHT)
        self.flow_layout = FlowLayout()
        self.flow_layout.setContentsMargins(0, 0, 0, 0)
        self.flow_layout.setHorizontalSpacing(CARD_FLOW_SPACING)
        self.flow_layout.setVerticalSpacing(CARD_FLOW_SPACING)
        layout.addWidget(self.title_label)
        layout.addLayout(self.flow_layout, 1)

    def add_card(self, card):
        """把功能卡加入流式排布。"""
        self.flow_layout.addWidget(card)


# 分组内的入口：课堂助手放在最前，其余按使用频率与用途排。
SECTIONS = (
    (
        "课堂助手",
        (
            (
                "studentproc",
                FIF.POWER_BUTTON,
                "启停学生端",
                "结束或启动本机极域学生端，处理被它独占的 4705 端口",
            ),
            (
                "classroomguard",
                FIF.CERTIFICATE,
                "课堂防护",
                "向学生端加载 guard DLL，拦截监视、控制与结束进程",
            ),
            (
                "classroomwindow",
                FIF.SCROLL,
                "课堂窗口",
                "设置窗口扫描间隔、全屏窗口处理与广播窗口置顶",
            ),
            (
                "classroompassword",
                FIF.FINGERPRINT,
                "破解密码",
                "从本机注册表读取极域解锁密码，读不到时解 Knock1",
            ),
        ),
    ),
    (
        "重放攻击",
        (
            (
                "message",
                FIF.MESSAGE,
                "文本消息",
                "编辑多行文本，按报文长度自动分条发送",
            ),
            ("file", FIF.SEND, "文件传送", "勾选文件或文件夹，发送到目标学生端桌面"),
            (
                "device",
                FIF.POWER_BUTTON,
                "设备操作",
                "重启、关机、注销或蓝屏，发送前预览目标设备",
            ),
            ("command", FIF.COMMAND_PROMPT, "远程命令", "编辑并发送单条远程命令"),
            (
                "shell",
                FIF.SPEED_HIGH,
                "反弹终端",
                "本机监听并让目标主动连回，得到可交互的命令行",
            ),
            (
                "scan",
                FIF.SEARCH,
                "局域网扫描",
                "用 ARP 扫一段地址，列出在线主机的 IP 与 MAC",
            ),
        ),
    ),
    (
        "本机工具",
        (
            (
                "aliases",
                FIF.QUICK_NOTE,
                "设备备注",
                "给地址起个好记的名字",
            ),
        ),
    ),
)

# 顶部的四个入口：发布、文档、仓库与反馈。
SHORTCUTS = (
    ("release", FIF.DOWNLOAD, "版本发布", "下载最新版本与查看更新记录"),
    ("document", FIF.DOCUMENT, "使用文档", "图形界面的完整说明"),
    ("repository", FIF.GITHUB, "项目仓库", "查看源码与项目说明"),
    ("feedback", FIF.FEEDBACK, "问题反馈", "提交 issue 描述异常现象"),
)


class HomePage(Page):
    """首页，结构与上游 Fluent Pro Gallery 一致：横幅、链接卡、分组示例卡。"""

    pageRequested = Signal(str)

    def __init__(self, parent=None):
        super().__init__("home", parent)
        # 与关于页一致：滚动区域铺满整页，内容超高时整页滚动。
        self.vbox.setContentsMargins(0, 0, 0, 0)
        self.vbox.setSpacing(0)
        scroll, host, content = scroll_page(self, (0, 0, 0, 36), SECTION_GROUP_GAP)
        content.setAlignment(Qt.AlignmentFlag.AlignTop)

        self.banner = _BannerWidget(host)
        self.title_label = self.banner.title_label
        self.subtitle_label = self.banner.subtitle_label
        content.addWidget(self.banner)

        self.shortcuts = {}
        for key, icon, title, description in SHORTCUTS:
            card = ShortcutCard(icon, title, description, self.banner.link_host)
            card.setObjectName("homeShortcut_" + key)
            card.clicked.connect(lambda page=key: self.emit_page(page))
            self.banner.link_layout.addWidget(card, 1)
            self.shortcuts[key] = card

        self.cards = {}
        for section, entries in SECTIONS:
            group = _SampleSection(section, host)
            for key, icon, title, description in entries:
                card = ActionCard(icon, title, description, group)
                card.setObjectName("homeCard_" + key)
                card.clicked.connect(lambda page=key: self.emit_page(page))
                group.add_card(card)
                self.cards[key] = card
            content.addWidget(group)
        # 剩余高度留在最后，避免大窗口把分组纵向拉长、撑开标题与上方卡片间距。
        content.addStretch(1)
        self.vbox.addWidget(scroll)

    def emit_page(self, key):
        """卡片点击后请求主窗口切换页面。"""
        self.pageRequested.emit(key)
