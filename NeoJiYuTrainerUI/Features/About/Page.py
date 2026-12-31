# SPDX-License-Identifier: GPL-3.0-or-later
"""关于页：展示开发者、仓库、版本与依赖组件信息。"""

from importlib.metadata import PackageNotFoundError, version

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QFont, QPainter
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    GroupHeaderCardWidget,
    HyperlinkButton,
    SimpleCardWidget,
    SmoothScrollArea,
    TitleLabel,
    qconfig,
)
from qfluentwidgets import FluentIcon as FIF
from qfluentwidgets.common.font import getFont
from qfluentwidgets.common.style_sheet import setCustomStyleSheet

from NeoJiYuTrainer.Shared.BuildInfo import build_time_text, version_text
from NeoJiYuTrainerUI.Gui.Resources import app_icon
from NeoJiYuTrainerUI.Gui.Theme import (
    SURFACE_CORNER_RADIUS,
    TEXT_FILL_COLORS,
    apply_text_color,
    card_fill,
    card_stroke,
    qss_text_color,
)
from NeoJiYuTrainerUI.Gui.Widgets.Common import page_heading
from NeoJiYuTrainerUI.Gui.Widgets.Page import Page

# 与 README 的“项目来源和第三方仓库”保持一致；改动文档清单时同步这里。
PROJECT_SOURCES = (
    (
        "jiyutrainer",
        "JiYuTrainer",
        "https://github.com/imengyu/JiYuTrainer",
        FIF.GITHUB,
        "上游与主要功能参考（MIT）",
    ),
    (
        "jiyu_udp_attack",
        "Jiyu_udp_attack",
        "https://github.com/ht0Ruial/Jiyu_udp_attack",
        FIF.GITHUB,
        "UDP 报文结构参考",
    ),
)

THIRD_PARTY_REPOSITORIES = (
    (
        "pyside6_fluent_widgets",
        "PySide6-Fluent-Widgets",
        "https://github.com/zhiyiYo/PyQt-Fluent-Widgets/tree/PySide6",
        FIF.GITHUB,
        "界面使用的 Fluent 风格组件库（GPL-3.0）",
    ),
    (
        "curl",
        "curl",
        "https://github.com/curl/curl",
        FIF.GITHUB,
        "文件传送在目标端调用系统自带 curl.exe",
    ),
    (
        "rich",
        "Rich",
        "https://github.com/Textualize/rich",
        FIF.GITHUB,
        "命令行帮助面板、表格、进度条与彩色输出（MIT）",
    ),
    (
        "mhook",
        "mhook",
        "https://github.com/martona/mhook",
        FIF.GITHUB,
        "课堂防护 DLL 使用的第三方 Hook 库",
    ),
    (
        "disasm_lib",
        "DisasmLib",
        "https://github.com/martona/mhook/tree/master/disasm-lib",
        FIF.GITHUB,
        "随 mhook 引入的反汇编库",
    ),
    (
        "windows",
        "windows",
        "https://crates.io/crates/windows",
        FIF.LINK,
        "Host 与 Net 的原生 Rust 依赖（0.101.0）",
    ),
    (
        "parking_lot",
        "parking_lot",
        "https://crates.io/crates/parking_lot",
        FIF.LINK,
        "Host 与 Net 的原生 Rust 依赖（0.13.0）",
    ),
    (
        "httparse",
        "httparse",
        "https://crates.io/crates/httparse",
        FIF.LINK,
        "Net 的原生 Rust 依赖（1.10.1）",
    ),
)


def _style_plain_label(
    label, role="primary", pixels=14, weight=QFont.Normal, selector="QLabel"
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


class _AboutCardSurfaceMixin:
    """让组件库卡片使用项目统一的填充、描边和圆角。"""

    def _init_about_surface(self):
        self.setBorderRadius(SURFACE_CORNER_RADIUS)
        qconfig.themeChanged.connect(self._refresh_about_surface)

    def _refresh_about_surface(self, *_theme):
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(card_fill())
        painter.setPen(card_stroke())
        painter.drawRoundedRect(
            self.rect().adjusted(1, 1, -1, -1),
            SURFACE_CORNER_RADIUS,
            SURFACE_CORNER_RADIUS,
        )


class AboutHeroCard(_AboutCardSurfaceMixin, SimpleCardWidget):
    """关于页顶部品牌卡片。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("aboutHero")
        self._init_about_surface()


class AboutGroupCard(_AboutCardSurfaceMixin, GroupHeaderCardWidget):
    """以分组标题卡片盛放关于页的信息行。"""

    def __init__(self, title, parent=None, object_name=None):
        super().__init__(parent)
        self.setTitle(title)
        if object_name:
            self.setObjectName(object_name)
        self._init_about_surface()
        self._style_header()
        qconfig.themeChanged.connect(self._style_header)

    def _style_header(self, *_theme):
        # 卡片内分组标题对齐 WinUI SettingsCard 的 Body 14 Regular；
        # 中文回退字体没有 Semibold，600 会被 Qt 解析为 Bold。
        _style_plain_label(
            self.headerLabel,
            "primary",
            14,
            selector="QLabel#headerLabel",
        )

    def add_info_group(self, icon, title, content, widget):
        """追加一行带图标、标题和说明的信息组，并统一文字层级。"""
        group = self.addGroup(icon, title, content, widget)
        apply_text_color(group.titleLabel, "primary")
        apply_text_color(group.contentLabel, "secondary")
        return group


def package_version(package):
    """读取已安装包的版本号，元数据缺失时返回占位文本。

    Args:
        package: 包名，例如 ``PySide6-Fluent-Widgets``。

    Returns:
        str: 版本号；读取失败时为 ``未知``。
    """
    try:
        return version(package)
    # 打包时漏掉元数据只应影响这一行，不能让整个关于页构造失败。
    except PackageNotFoundError:
        return "未知"


def _value_label(text, parent, object_name=None):
    label = apply_text_color(CaptionLabel(text, parent), "secondary")
    label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
    if object_name:
        label.setObjectName(object_name)
    return label


def _link_button(url, text, icon, parent):
    button = HyperlinkButton(url, text, parent, icon=icon)
    button.setMaximumWidth(button.sizeHint().width())
    button.setToolTip(url)
    return button


class AboutPage(Page):
    """整页滚动布局的关于页，内容与 README 首页保持一致。"""

    def __init__(self, parent=None):
        super().__init__("about", parent)
        # 滚动区域铺满整页：滚动条因此贴住窗口右缘并从页面顶部贯通到底部。
        self.vbox.setContentsMargins(0, 0, 0, 0)
        self.vbox.setSpacing(0)
        scroll = SmoothScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroll.setObjectName("aboutScroll")
        bar_width = scroll.verticalScrollBar().sizeHint().width()
        content_host = QWidget(scroll)
        content_host.setObjectName("aboutContent")
        content = QVBoxLayout(content_host)
        # 右侧只让出滚动条宽度，卡片与滚动条之间保留页面常规留白。
        content.setContentsMargins(28, 24, 28 + bar_width, 24)
        content.setSpacing(20)
        page_heading(content, "关于")

        hero = AboutHeroCard(content_host)
        hero_body = QHBoxLayout(hero)
        hero_body.setContentsMargins(20, 18, 20, 18)
        hero_body.setSpacing(20)
        icon = QApplication.windowIcon()
        if icon.isNull():
            icon = app_icon()
        icon_label = QLabel(hero)
        # 首页隐藏时不必提前光栅化图标；showEvent 首次显示前再取图。
        self._hero_icon_source = icon
        self._hero_icon_label = icon_label
        self._hero_icon_loaded = False
        icon_label.setFixedSize(72, 72)
        icon_label.setAlignment(Qt.AlignCenter)
        hero_body.addWidget(icon_label, 0, Qt.AlignVCenter)
        hero_text = QVBoxLayout()
        hero_text.setSpacing(6)
        title = apply_text_color(TitleLabel("NeoJiYuTrainer", hero), "primary")
        title.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        hero_text.addWidget(title)
        # 与 README 首页说明保持一致。
        for line in (
            "极域电子教室辅助工具：自动将全屏广播切换为窗口，处理黑屏并支持课堂防护",
            "完整版支持学生端管理、消息发送、文件传送以及图形界面和命令行操作",
            "图形界面采用 PySide6-Fluent-Widgets",
        ):
            subtitle = apply_text_color(BodyLabel(line, hero), "primary")
            subtitle.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            # 窗口变窄时按可用宽度换行，否则整句会被裁在右边界外。
            subtitle.setWordWrap(True)
            hero_text.addWidget(subtitle)
        hero_body.addLayout(hero_text, 1)
        content.addWidget(hero)

        self.project_card = AboutGroupCard(
            "项目", content_host, object_name="aboutProjectCard"
        )
        self.project_link = _link_button(
            "https://github.com/JasonFang0109c/NeoJiYuTrainer",
            "打开",
            FIF.GITHUB,
            self.project_card,
        )
        self.project_card.add_info_group(
            FIF.GITHUB,
            "项目仓库",
            "项目主页与源代码",
            self.project_link,
        )
        self.developer_link = _link_button(
            "https://github.com/JasonFang0109c",
            "JasonFang0109c",
            FIF.GITHUB,
            self.project_card,
        )
        self.project_card.add_info_group(
            FIF.PEOPLE,
            "开发者",
            "GitHub 主页",
            self.developer_link,
        )
        content.addWidget(self.project_card)

        self.repository_card = AboutGroupCard(
            "项目来源和第三方仓库",
            content_host,
            object_name="aboutRepositoryCard",
        )
        self.repository_groups = {}
        self.repository_links = {}
        for key, label, url, icon, tooltip in (
            *PROJECT_SOURCES,
            *THIRD_PARTY_REPOSITORIES,
        ):
            link = _link_button(url, "打开", icon, self.repository_card)
            link.setAccessibleName("打开 " + label)
            group = self.repository_card.add_info_group(icon, label, tooltip, link)
            group.setToolTip(tooltip)
            self.repository_groups[key] = group
            self.repository_links[key] = link
        content.addWidget(self.repository_card)

        self.version_card = AboutGroupCard(
            "版本信息", content_host, object_name="aboutVersionCard"
        )
        self.version_value = _value_label(
            version_text(), self.version_card, "aboutVersion"
        )
        self.version_value.setToolTip(
            "版本号遵循语义化版本，canary 构建可能带预发布后缀"
        )
        self.version_card.add_info_group(
            FIF.INFO, "版本", "当前运行版本", self.version_value
        )
        self.build_time_value = _value_label(
            build_time_text(), self.version_card, "aboutBuildTime"
        )
        self.build_time_value.setToolTip("打包 EXE 的时间；源码运行时不会生成构建时间")
        self.version_card.add_info_group(
            FIF.DATE_TIME, "构建时间", "打包生成时间", self.build_time_value
        )
        content.addWidget(self.version_card)

        self.component_card = AboutGroupCard(
            "组件信息", content_host, object_name="aboutComponentCard"
        )
        self.component_values = {}
        for title_text, package, description, icon in (
            ("PySide6", "PySide6", "图形界面框架", FIF.CODE),
            (
                "Fluent Widgets",
                "PySide6-Fluent-Widgets",
                "界面组件库",
                FIF.BRUSH,
            ),
        ):
            value_label = _value_label(package_version(package), self.component_card)
            self.component_values[package] = value_label
            self.component_card.add_info_group(
                icon, title_text, description, value_label
            )
        content.addWidget(self.component_card)

        self.license_card = AboutGroupCard(
            "许可信息", content_host, object_name="aboutLicenseCard"
        )
        self.license_link = _link_button(
            "https://www.gnu.org/licenses/gpl-3.0.html",
            "GNU General Public License v3.0",
            FIF.LINK,
            self.license_card,
        )
        self.license_card.add_info_group(
            FIF.CERTIFICATE,
            "许可证",
            "允许自由使用、修改和分发",
            self.license_link,
        )
        self.copyright_value = _value_label(
            "Copyright (C) 2026 JasonFang0109c", self.license_card
        )
        self.license_card.add_info_group(
            FIF.PEOPLE, "版权所有", "许可证归属", self.copyright_value
        )
        content.addWidget(self.license_card)

        content.addStretch()
        scroll.setWidget(content_host)
        # 必须在 setWidget 之后调用：transparent 背景要同时作用于滚动区域
        # 与内容宿主，调用时机不对会漏掉后者，留下默认灰底。
        scroll.enableTransparentBackground()
        self.vbox.addWidget(scroll)

    def showEvent(self, event):
        """首次显示时才光栅化首屏图标。"""
        super().showEvent(event)
        if not self._hero_icon_loaded:
            self._hero_icon_loaded = True
            ratio = self.devicePixelRatioF()
            self._hero_icon_label.setPixmap(
                self._hero_icon_source.pixmap(QSize(72, 72), ratio)
            )
