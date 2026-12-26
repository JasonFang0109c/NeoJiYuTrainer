# SPDX-License-Identifier: GPL-3.0-or-later
"""关于页：展示开发者、仓库、版本与依赖组件信息。"""

from importlib.metadata import PackageNotFoundError, version

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QFontMetrics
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
    HyperlinkButton,
    SmoothScrollArea,
    TitleLabel,
)
from qfluentwidgets import FluentIcon as FIF

from NeoJiYuTrainer.Shared.BuildInfo import build_time_text, version_text
from NeoJiYuTrainerUI.Gui.Resources import app_icon
from NeoJiYuTrainerUI.Gui.Theme import apply_text_color
from NeoJiYuTrainerUI.Gui.Widgets.Common import SectionCard, page_heading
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


class _ValueInsetMixin:
    """为纯文字行计算与超链接内边距等宽的右侧留白。"""

    # 超链接按钮左右各有内边距，文字并不贴住按钮边缘；纯文字行按同样的
    # 留白往回缩，两类行的右端才会落在同一条竖线上。
    LINK_TEXT_GAP = 4

    def value_inset(self):
        """超链接文字距按钮右缘的留白，纯文字行据此对齐右端。"""
        if getattr(self, "_value_inset", None) is None:
            probe = HyperlinkButton(
                "https://example.invalid", "示例", self, icon=FIF.LINK
            )
            # 探针只量尺寸，留在界面上会在卡片标题上叠一行“示例”。
            probe.hide()
            metrics = QFontMetrics(probe.font())
            spare = (
                probe.sizeHint().width()
                - metrics.horizontalAdvance("示例")
                - probe.iconSize().width()
                - self.LINK_TEXT_GAP
            )
            self._value_inset = max(0, spare // 2)
            probe.deleteLater()
        return self._value_inset


class AboutInfoCard(_ValueInsetMixin, SectionCard):
    """关于页中每一项独立的信息卡片。"""

    def __init__(self, label, value, parent=None, url=None, icon=None):
        super().__init__(parent, spacing=0, margins=(18, 12, 18, 12))
        self.setObjectName("aboutInfoCard")
        row = QHBoxLayout()
        row.setSpacing(16)
        row.addWidget(apply_text_color(BodyLabel(label, self), "primary"))
        row.addStretch()
        if url is None:
            detail = apply_text_color(BodyLabel(value, self), "primary")
            detail.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            row.addWidget(detail)
        else:
            detail = HyperlinkButton(url, value, self, icon=icon)
            detail.setMaximumWidth(detail.sizeHint().width())
            row.addWidget(detail)
        if url is None:
            # 纯文字行留出与超链接内边距等宽的空白，右端才对得齐。
            row.addSpacing(self.value_inset())
        self.body.addLayout(row)
        self.detail = detail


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


class AboutDetailCard(_ValueInsetMixin, SectionCard):
    """关于页中带标题的多行信息卡片，行样式与组件信息一致。"""

    # 标题与内容行之间额外留白，比行与行之间更大，形成分组层次。
    HEADING_GAP = 6

    def __init__(self, heading, parent=None):
        super().__init__(parent, spacing=8, margins=(18, 12, 18, 12))
        self.setObjectName("aboutDetailCard")
        self.heading = apply_text_color(BodyLabel(heading, self), "primary")
        self.body.addWidget(self.heading)
        self.body.addSpacing(self.HEADING_GAP)
        self.rows = {}
        self.sections = {}
        self._row_height = None
        self._value_inset = None

    def row_height(self):
        """超链接按钮的自然高度；文字行据此对齐。

        用最小高度而非固定高度：固定值会随 DPI 变化裁掉按钮下缘的下划线，
        最小高度只保证等高，不会限制按钮自身绘制。
        """
        if self._row_height is None:
            probe = HyperlinkButton("https://example.invalid", "参考", self)
            # 探针只用来量高度，必须藏起来：否则会在卡片左上角画出“参考”两字。
            probe.hide()
            self._row_height = probe.sizeHint().height()
            probe.deleteLater()
        return self._row_height

    def add_section(self, key, label):
        """追加一行分组标题，后续添加的行归属于该分组。"""
        if self.sections:
            self.body.addSpacing(self.HEADING_GAP)
        header = apply_text_color(CaptionLabel(label, self), "secondary")
        header.setMinimumHeight(self.row_height())
        header.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.body.addWidget(header)
        self.sections[key] = header
        return header

    def add_row(self, key, label, value, url=None, icon=None, tooltip=None):
        """追加一行“名称 + 值”，值可以是纯文本或超链接。"""
        row = QHBoxLayout()
        row.setSpacing(16)
        name = apply_text_color(CaptionLabel(label, self), "secondary")
        name.setMinimumHeight(self.row_height())
        name.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        row.addWidget(name)
        row.addStretch()
        if url is None:
            detail = apply_text_color(CaptionLabel(value, self), "secondary")
            detail.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            detail.setMinimumHeight(self.row_height())
        else:
            detail = HyperlinkButton(url, value, self, icon=icon)
            detail.setMaximumWidth(detail.sizeHint().width())
        if tooltip:
            detail.setToolTip(tooltip)
        row.addWidget(detail)
        if url is None:
            # 纯文字行留出与超链接内边距等宽的空白，右端才对得齐。
            row.addSpacing(self.value_inset())
        self.body.addLayout(row)
        self.rows[key] = detail
        return detail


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
        content.setSpacing(12)
        page_heading(content, "关于")
        content.addSpacing(8)

        hero = SectionCard(content_host, spacing=0, margins=(20, 18, 20, 18))
        hero.setObjectName("aboutHero")
        hero_body = QHBoxLayout()
        hero_body.setContentsMargins(0, 0, 0, 0)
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
        hero.body.addLayout(hero_body)
        content.addWidget(hero)

        self.project_card = AboutInfoCard(
            "项目仓库",
            "https://github.com/JasonFang0109c/NeoJiYuTrainer",
            content_host,
            url="https://github.com/JasonFang0109c/NeoJiYuTrainer",
            icon=FIF.GITHUB,
        )
        content.addWidget(self.project_card)

        self.developer_card = AboutInfoCard(
            "开发者",
            "JasonFang0109c",
            content_host,
            url="https://github.com/JasonFang0109c",
            icon=FIF.GITHUB,
        )
        content.addWidget(self.developer_card)

        self.repository_card = AboutDetailCard("项目来源和第三方仓库", content_host)
        self.repository_card.add_section("sources", "项目来源")
        for key, label, url, icon, tooltip in PROJECT_SOURCES:
            self.repository_card.add_row(
                key, label, url, url=url, icon=icon, tooltip=tooltip
            )
        self.repository_card.add_section("third_party", "第三方仓库")
        for key, label, url, icon, tooltip in THIRD_PARTY_REPOSITORIES:
            self.repository_card.add_row(
                key, label, url, url=url, icon=icon, tooltip=tooltip
            )
        content.addWidget(self.repository_card)

        self.version_card = AboutDetailCard("版本信息", content_host)
        self.version_value = self.version_card.add_row(
            "version",
            "版本",
            version_text(),
            tooltip="版本号遵循语义化版本，nightly 构建可能带预发布后缀",
        )
        self.version_value.setObjectName("aboutVersion")
        self.build_time_value = self.version_card.add_row(
            "build_time",
            "构建时间",
            build_time_text(),
            tooltip="打包 EXE 的时间；源码运行时不会生成构建时间",
        )
        self.build_time_value.setObjectName("aboutBuildTime")
        content.addWidget(self.version_card)

        self.component_card = AboutDetailCard("组件信息", content_host)
        for title_text, package in [
            ("PySide6", "PySide6"),
            ("Fluent Widgets", "PySide6-Fluent-Widgets"),
        ]:
            self.component_card.add_row(package, title_text, package_version(package))
        content.addWidget(self.component_card)

        self.license_card = AboutDetailCard("许可信息", content_host)
        self.license_card.add_row(
            "license",
            "许可证",
            "GNU General Public License v3.0",
            url="https://www.gnu.org/licenses/gpl-3.0.html",
            icon=FIF.LINK,
        )
        self.license_card.add_row(
            "copyright",
            "版权所有",
            "Copyright (C) 2026 JasonFang0109c",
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
