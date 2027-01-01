# SPDX-License-Identifier: GPL-3.0-or-later
"""图形界面的离线测试：窗口装配、页面交互、日志与单实例行为。"""

import base64
import io
import itertools
import json
import os
import re
import shutil
import socket
import struct
import sys
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

os.environ.setdefault(
    "QT_QPA_PLATFORM", "windows" if sys.platform == "win32" else "offscreen"
)

import PySide6.QtWidgets
from PySide6.QtCore import (
    QAbstractAnimation,
    QBuffer,
    QCoreApplication,
    QEvent,
    QPoint,
    QPointF,
    QSize,
    Qt,
    QThread,
    QTimer,
)
from PySide6.QtGui import QColor, QFont, QFontDatabase, QImage, QMouseEvent, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHeaderView,
    QLabel,
    QStyle,
    QStyleOptionButton,
    QSystemTrayIcon,
    QToolTip,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    CardGroupWidget,
    ComboBoxSettingCard,
    Dialog,
    FluentIcon,
    FluentWindow,
    GroupHeaderCardWidget,
    HyperlinkButton,
    LineEdit,
    NavigationDisplayMode,
    NavigationItemHeader,
    Pivot,
    PushButton,
    PushSettingCard,
    SettingCard,
    SettingCardGroup,
    SimpleCardWidget,
    SmoothScrollArea,
    StrongBodyLabel,
    SubtitleLabel,
    SwitchSettingCard,
    Theme,
    TitleLabel,
    ToolTip,
    qconfig,
    setTheme,
)
from qframelesswindow.titlebar.title_bar_buttons import (
    CloseButton,
    MaximizeButton,
    MinimizeButton,
)

import NeoJiYuTrainer.Features.Classroom.Data as classroom_data
import NeoJiYuTrainer.Features.Files.Service as files_service_business
import NeoJiYuTrainer.Features.Logs.Data as logs_data
import NeoJiYuTrainer.Features.Names.Data as names_data
import NeoJiYuTrainer.Features.Send.Service as send_service
import NeoJiYuTrainer.Features.Settings.Data as settings_data
import NeoJiYuTrainer.Features.Settings.Service as settings_service
import NeoJiYuTrainer.Features.Shell.Service as shell_service_business
import NeoJiYuTrainer.Features.Student.Service as student_service
import NeoJiYuTrainer.Shared.Paths as data_paths
import NeoJiYuTrainer.Shared.Settings as settings_store
import NeoJiYuTrainer.System.Net.Data as system_net_data
import NeoJiYuTrainer.System.Net.Targets as system_net_targets
import NeoJiYuTrainerUI.Features.Logs.Data as log_store
import NeoJiYuTrainerUI.Gui.Widgets.Page as page_widgets
import NeoJiYuTrainerUI.Gui.Window.Data as gui_data
from NeoJiYuTrainer.Shared.BuildInfo import version_text
from NeoJiYuTrainer.Shared.Logs import Levels as levels
from NeoJiYuTrainerUI.Features.Files import Service as files_service
from NeoJiYuTrainerUI.Features.Settings.Page import SettingsSection
from NeoJiYuTrainerUI.Gui import Application as startup
from NeoJiYuTrainerUI.Gui import Resources as gui_resources
from NeoJiYuTrainerUI.Gui import Service as gui_service
from NeoJiYuTrainerUI.Gui import Splash as splash
from NeoJiYuTrainerUI.Gui import Theme as theme
from NeoJiYuTrainerUI.Gui import WindowEffect as window_effect
from NeoJiYuTrainerUI.Gui.Menu import Service as navigation_service
from NeoJiYuTrainerUI.Gui.Menu.Sidebar import SidebarTreeWidget
from NeoJiYuTrainerUI.Gui.Widgets import Common as components
from NeoJiYuTrainerUI.Gui.Widgets.Page import (
    CompactHeaderCheckBox,
    CompactTreeItemDelegate,
    FileTreeHeader,
)
from NeoJiYuTrainerUI.Gui.Window import Main as gui
from NeoJiYuTrainerUI.Gui.Window import Tray as tray_service
from NeoJiYuTrainerUI.Gui.Window.Data import HOME_LINKS
from NeoJiYuTrainerUI.Gui.Workers.Tasks import (
    ProbeBridge,
    ProbeJob,
    ProbeRunner,
    ProbeWorker,
    TaskWorker,
)

TEST_ROOT = Path("Build") / "TestData" / "Gui"


def tearDownModule():
    """模块跑完后整目录删除，避免用例中途的残留文件越积越多。"""
    shutil.rmtree(TEST_ROOT, ignore_errors=True)


class GuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])
        startup.configure_application(cls.application)

    def setUp(self):
        setTheme(Theme.LIGHT)
        guard = patch.object(
            socket, "socket", side_effect=AssertionError("禁止真实网络通信")
        )
        guard.start()
        self.addCleanup(guard.stop)
        # 宿主会在 2 秒定时器里扫描并注入本机真实运行的极域；测试环境必须
        # 屏蔽宿主启动，避免把测试用的临时配置注入到用户的学生端进程。
        from NeoJiYuTrainer.Features.Classroom import Native as classroom_native

        native_watch = patch.object(classroom_native, "watch", return_value=False)
        native_watch.start()
        self.addCleanup(native_watch.stop)
        # 用测试名而不是 id(self) 命名：CPython 会复用对象地址，id 命名会让
        # 不同测试共用同一临时目录，残留的 Runtime.log 干扰后续断言。
        self.temp_root = TEST_ROOT / self._testMethodName.replace("/", "_")
        shutil.rmtree(self.temp_root, ignore_errors=True)
        self.temp_root.mkdir(parents=True, exist_ok=True)
        self.addCleanup(lambda: shutil.rmtree(self.temp_root, ignore_errors=True))
        self.data_dir = self.temp_root / "Data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.settings_path = str(self.data_dir / "NeoJiYuTrainer.ini")
        # 正常构建只写 WARNING 及以上，而这些用例验证 INFO 记录的内容与联动，
        # 所以整个用例期间把默认阈值放宽到 INFO。必须在建窗口之前换掉，
        # LogStore 在构造时读取该常量；发版阈值由
        # test_log_level_is_fixed_by_build_variant 单独校验。
        level_patch = patch.object(
            log_store, "DEFAULT_LOG_LEVEL", logs_data.LogLevel.INFO
        )
        self.default_log_level = level_patch.start()
        self.addCleanup(level_patch.stop)
        self.alias_store = gui.DeviceAliasStore(
            settings=settings_service.portable_settings(self.data_dir)
        )
        # 自动看护会在窗口构造后枚举真实学生端；测试统一按“没有学生端”
        # 处理，避免向本机正在运行的 StudentMain 注入防护或在退出流程中
        # 走“重启极域退出”分支误结束或重启它。需要验证自动启用的用例自行覆盖。
        student_pid = patch.object(gui, "student_pid", return_value=0)
        student_pid.start()
        self.addCleanup(student_pid.stop)
        # MAC 覆盖状态读取的是本机 ProgramData，测试不依赖当前机器是否已开启。
        mac_override_status = patch.object(
            gui.mac_override,
            "status",
            return_value={
                "supported": True,
                "enabled": False,
                "mac": "",
                "adapter": "",
                "install_dir": "",
                "message": "",
            },
        )
        mac_override_status.start()
        self.addCleanup(mac_override_status.stop)
        self.window = gui.MainWindow(
            alias_store=self.alias_store, data_dir=self.data_dir, enable_tray=False
        )
        self.message = self.window.pages["message"]
        self.command = self.window.pages["command"]
        self.device = self.window.pages["device"]
        self.state = self.window.connection_state
        notify = patch.object(self.window, "_notify")
        self.notify = notify.start()
        self.addCleanup(notify.stop)
        # 退出三分支会弹模态框；用例里只关心关闭流程本身，统一按“取消”之外的
        # “重启极域退出”处理，避免模态框阻塞事件循环。
        exit_choice = patch.object(
            self.window, "_ask_student_exit_choice", return_value="restart"
        )
        self.exit_choice = exit_choice.start()
        self.addCleanup(exit_choice.stop)
        confirm = patch.object(self.window, "_confirm", return_value=True)
        self.confirm_patcher = confirm
        self.confirm = confirm.start()
        self.addCleanup(confirm.stop)
        self.addCleanup(self.dispose_window)

    def test_task_footer_card_factory_keeps_page_structure(self):
        host = QWidget()
        card, footer = components.task_footer_card(
            host, "测试操作", FluentIcon.SEND, hide_cancel=True
        )
        self.assertIs(card.parentWidget(), host)
        self.assertIs(footer.parentWidget(), card)
        self.assertIs(card.body.itemAt(0).widget(), footer)
        self.assertFalse(footer.cancel_button.isVisible())
        self.assertEqual(footer.send_button.text(), "测试操作")
        host.deleteLater()
        QCoreApplication.sendPostedEvents(host, QEvent.Type.DeferredDelete)

    def wait_for(self, predicate):
        # 关闭/停止流程可能同步等待后台线程，整套 GUI 用例并发时 5 秒偏紧；
        # 15 秒仍能暴露真正卡死的流程。
        deadline = time.monotonic() + 15
        while not predicate() and time.monotonic() < deadline:
            QTest.qWait(10)
        self.assertTrue(predicate(), "界面任务未在预期时间内结束")

    def hover(self, widget, position, wait=30):
        """投递进入与移动事件，模拟鼠标悬停。

        不依赖系统光标位置：QTest.mouseMove 在 Windows 上驱动真实光标，
        光标已在该位置时不产生移动事件；ToolTipFilter 也只在 Enter 事件
        上启动计时，仅发送移动事件不会触发提示。

        ``wait`` 为事件处理后的等待毫秒数。断言悬停状态的用例传 0，
        在真实光标事件插入之前同步检查，避免结果受鼠标位置影响。
        """
        self.leave(widget, wait=wait)
        QApplication.sendEvent(widget, QEvent(QEvent.Type.Enter))
        event = QMouseEvent(
            QEvent.Type.MouseMove,
            QPointF(position),
            widget.mapToGlobal(QPointF(position)),
            Qt.MouseButton.NoButton,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(widget, event)
        if wait:
            QTest.qWait(wait)

    def leave(self, widget, wait=30):
        """投递离开事件，模拟鼠标移出控件。"""
        QApplication.sendEvent(widget, QEvent(QEvent.Type.Leave))
        if wait:
            QTest.qWait(wait)

    def dispose_window(self):
        # 学生端查询线程在 qWait 空转时抢不到 GIL，先让它跑完再关窗口。
        probe = getattr(self.window, "_student_probe_thread", None)
        if probe is not None:
            probe.wait(10000)
            self.application.processEvents()
        guard_probe = getattr(self.window, "_auto_guard_probe", None)
        if guard_probe is not None:
            guard_probe.wait(10000)
            self.application.processEvents()
        # 测试窗口可能在清除数据后重新启用托盘；跳过首次关闭询问，
        # 否则 dispose 会停在模态对话框里。
        self.window._quit_requested = True
        self.window.close()
        if not self.window._quit_finished:
            self.wait_for(lambda: self.window._quit_finished)
        self.window.deleteLater()
        QCoreApplication.sendPostedEvents(self.window, QEvent.Type.DeferredDelete)
        self.application.processEvents()

    def dispose_widget(self, widget):
        widget.close()
        widget.deleteLater()
        QCoreApplication.sendPostedEvents(widget, QEvent.Type.DeferredDelete)

    def test_fluent_window_has_all_function_pages(self):
        self.assertIsInstance(self.window, FluentWindow)
        self.assertEqual(self.window.windowTitle(), gui.APP_NAME)
        self.assertFalse(self.window.windowIcon().isNull())
        # 首页、两个顶部导航容器（课堂助手与重放攻击）、设备备注、
        # 运行日志、设置、调试与关于，共 8 个一级页面。
        self.assertEqual(self.window.stackedWidget.count(), 8)
        self.assertEqual(self.window.current_page(), "home")
        self.assertEqual(self.state.values["target"], "")
        self.assertEqual(self.state.values["port"], 4705)
        self.assertEqual(self.window.logs.minimum_level, logs_data.LogLevel.INFO)
        self.assertIn("0 个字符", self.command.statistics.text())

    def test_application_font_stack_matches_component_fonts(self):
        # 组件库控件按 getFont 取字体，QApplication 的字体管不到它们，
        # 两处必须给同一个字体栈，否则中文与西文会混用不同字族。
        families = startup.font_families()
        self.assertTrue(families)
        if "Segoe UI Variable" in set(QFontDatabase.families()):
            self.assertEqual(families[0], "Segoe UI Variable")
        self.assertEqual(qconfig.get(qconfig.fontFamilies), families)
        self.assertEqual(self.application.font().families(), families)
        strong_font = StrongBodyLabel().font()
        self.assertEqual(strong_font.families(), families)
        self.assertEqual(self.application.font().pixelSize(), 14)
        self.assertEqual(CaptionLabel().font().pixelSize(), 12)
        self.assertEqual(BodyLabel().font().pixelSize(), 14)
        self.assertEqual(strong_font.pixelSize(), 14)
        # QFontInfo 的实际字重取决于系统匹配的字体，离线测试校验请求字重。
        self.assertEqual(strong_font.weight(), QFont.Weight.DemiBold)
        self.assertEqual(theme.monospace_font().pixelSize(), 14)
        self.assertEqual(QToolTip.font().pixelSize(), 12)
        self.assertEqual(QToolTip.font().families(), families)

    def test_window_title_uses_caption_primary_and_follows_theme(self):
        title = self.window.titleBar.titleLabel
        style = title.styleSheet().lower().replace(" ", "")
        self.assertIn("font:12px", style)
        self.assertIn("color:#e4000000", style)
        setTheme(Theme.DARK)
        self.application.processEvents()
        style = title.styleSheet().lower().replace(" ", "")
        self.assertIn("font:12px", style)
        self.assertIn("color:#ffffffff", style)
        setTheme(Theme.LIGHT)
        self.application.processEvents()
        style = title.styleSheet().lower().replace(" ", "")
        self.assertIn("font:12px", style)
        self.assertIn("color:#e4000000", style)

    def test_idle_status_is_hidden_and_about_page_has_project_info(self):
        self.assertFalse(self.message.footer.status.isVisible())
        self.assertEqual(self.message.footer.status.text(), "")
        about = self.window.pages["about"]
        self.assertEqual(about.objectName(), "about")
        links = [
            button.getUrl().toString() for button in about.findChildren(HyperlinkButton)
        ]
        self.assertIn("https://github.com/JasonFang0109c", links)
        self.assertIn("https://github.com/JasonFang0109c/NeoJiYuTrainer", links)
        self.assertIn("https://github.com/imengyu/JiYuTrainer", links)
        self.assertIn("https://github.com/ht0Ruial/Jiyu_udp_attack", links)
        self.assertIsInstance(about.project_card, GroupHeaderCardWidget)
        self.assertEqual(about.project_card.objectName(), "aboutProjectCard")
        self.assertEqual(about.project_card.borderRadius, theme.SURFACE_CORNER_RADIUS)
        self.assertEqual(
            about.project_link.getUrl().toString(),
            "https://github.com/JasonFang0109c/NeoJiYuTrainer",
        )
        self.assertEqual(
            about.developer_link.getUrl().toString(),
            "https://github.com/JasonFang0109c",
        )
        self.assertEqual(about.developer_link.text(), "JasonFang0109c")
        self.assertIsInstance(about.project_card.groupWidgets[0], CardGroupWidget)
        titles = [group.titleLabel.text() for group in about.project_card.groupWidgets]
        self.assertEqual(titles, ["项目仓库", "开发者"])
        self.assertNotIn("作者", titles)
        hero = about.findChild(QWidget, "aboutHero")
        self.assertIsInstance(hero, SimpleCardWidget)
        self.assertEqual(hero.borderRadius, theme.SURFACE_CORNER_RADIUS)

    def test_about_project_group_keeps_project_above_developer(self):
        about = self.show_about_page()
        groups = about.project_card.groupWidgets
        self.assertEqual(
            [group.titleLabel.text() for group in groups],
            ["项目仓库", "开发者"],
        )
        self.assertLess(groups[0].geometry().top(), groups[1].geometry().top())

    def test_about_page_groups_version_and_repository_info(self):
        from NeoJiYuTrainer.Shared import BuildInfo as build_info

        about = self.window.pages["about"]
        self.assertIsInstance(about.version_card, GroupHeaderCardWidget)
        self.assertEqual(about.version_card.title, "版本信息")
        self.assertEqual(about.version_card.objectName(), "aboutVersionCard")
        self.assertEqual(about.version_card.borderRadius, theme.SURFACE_CORNER_RADIUS)
        self.assertEqual(about.version_value.text(), build_info.version_text())
        self.assertEqual(about.version_value.objectName(), "aboutVersion")
        self.assertEqual(about.build_time_value.text(), "源码运行")
        self.assertEqual(about.build_time_value.objectName(), "aboutBuildTime")
        self.assertEqual(
            [group.titleLabel.text() for group in about.version_card.groupWidgets],
            ["版本", "构建时间"],
        )
        self.assertIsInstance(about.component_card, GroupHeaderCardWidget)
        self.assertEqual(about.component_card.title, "组件信息")
        self.assertEqual(about.component_card.objectName(), "aboutComponentCard")
        self.assertIn("PySide6", about.component_values)
        self.assertIn("PySide6-Fluent-Widgets", about.component_values)
        self.assertEqual(
            [group.titleLabel.text() for group in about.component_card.groupWidgets],
            ["PySide6", "Fluent Widgets"],
        )
        self.assertEqual(about.license_card.title, "许可信息")
        self.assertEqual(about.license_link.text(), "GNU General Public License v3.0")
        self.assertEqual(
            about.license_link.getUrl().toString(),
            "https://www.gnu.org/licenses/gpl-3.0.html",
        )
        self.assertEqual(
            about.copyright_value.text(), "Copyright (C) 2026 JasonFang0109c"
        )
        self.assertNotIn(
            "组件版本", [label.text() for label in about.findChildren(BodyLabel)]
        )

    def show_about_page(self):
        """关于页放在 stacked 容器中，未切换过去时几何信息无效。"""
        self.window.show_page("about")
        self.window.show()
        self.application.processEvents()
        return self.window.pages["about"]

    def test_about_group_rows_keep_order_and_text_visible(self):
        about = self.show_about_page()
        cards = (
            about.project_card,
            about.repository_card,
            about.version_card,
            about.component_card,
            about.license_card,
        )
        for card in cards:
            groups = card.groupWidgets
            self.assertTrue(groups, card.title)
            offsets = [group.geometry().top() for group in groups]
            self.assertEqual(offsets, sorted(offsets))
            for group in groups:
                self.assertGreaterEqual(
                    group.height(),
                    group.titleLabel.height() + group.contentLabel.height(),
                    group.titleLabel.text(),
                )
                self.assertGreaterEqual(
                    group.contentLabel.height(),
                    group.contentLabel.sizeHint().height(),
                    group.titleLabel.text(),
                )

    def test_about_links_are_not_clipped(self):
        about = self.show_about_page()
        for card in (
            about.project_card,
            about.repository_card,
            about.component_card,
            about.license_card,
        ):
            for button in card.findChildren(HyperlinkButton):
                # 下划线位于按钮下缘，高度小于 sizeHint 就会被裁掉。
                self.assertGreaterEqual(
                    button.height(), button.sizeHint().height(), button.text()
                )

    def test_about_group_header_sits_above_rows(self):
        about = self.show_about_page()
        card = about.repository_card
        self.assertGreater(card.headerLabel.width(), 0)
        self.assertGreaterEqual(
            card.view.geometry().top(), card.headerView.geometry().bottom()
        )
        first_row = card.groupWidgets[0]
        self.assertLess(
            card.headerLabel.mapTo(card, card.headerLabel.rect().bottomLeft()).y(),
            first_row.mapTo(card, first_row.rect().topLeft()).y(),
        )

    def test_about_page_scrolls_when_window_is_short(self):
        about = self.show_about_page()
        scroll = about.findChild(SmoothScrollArea)
        self.assertIsNotNone(scroll)
        self.assertTrue(scroll.widgetResizable())
        # 内容高于视口时可通过滚动查看，而不是压缩布局。
        self.assertGreater(scroll.widget().sizeHint().height(), 0)
        self.assertGreater(scroll.verticalScrollBar().maximum(), 0)

    def test_about_value_labels_align_right(self):
        about = self.window.pages["about"]
        for label in (about.version_value, about.build_time_value):
            self.assertTrue(label.alignment() & Qt.AlignmentFlag.AlignRight)
        for label in about.component_values.values():
            self.assertTrue(label.alignment() & Qt.AlignmentFlag.AlignRight)
        self.assertTrue(about.copyright_value.alignment() & Qt.AlignmentFlag.AlignRight)

    def test_about_hero_subtitle_matches_readme(self):
        about = self.window.pages["about"]
        hero = about.findChild(QWidget, "aboutHero")
        texts = [label.text() for label in hero.findChildren(BodyLabel)]
        readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(
            encoding="utf-8"
        )
        header = readme.split("</div>", 1)[0]
        self.assertEqual(len(texts), 3)
        self.assertEqual(texts, re.findall(r"^<p>(.+)</p>$", header, re.MULTILINE))
        for label in hero.findChildren(BodyLabel):
            self.assertIn(
                theme.TEXT_FILL_COLORS["primary"][0].lower(),
                label.styleSheet().lower(),
            )

    def test_about_page_matches_readme_repository_links(self):
        about = self.window.pages["about"]
        self.assertEqual(about.repository_card.title, "项目来源和第三方仓库")
        self.assertEqual(about.repository_card.objectName(), "aboutRepositoryCard")
        self.assertIsInstance(about.repository_card, GroupHeaderCardWidget)
        self.assertEqual(
            list(about.repository_links),
            [
                "jiyutrainer",
                "jiyu_udp_attack",
                "pyside6_fluent_widgets",
                "curl",
                "rich",
                "mhook",
                "disasm_lib",
                "windows",
                "parking_lot",
                "httparse",
            ],
        )
        self.assertEqual(
            [group.titleLabel.text() for group in about.repository_card.groupWidgets],
            [
                "JiYuTrainer",
                "Jiyu_udp_attack",
                "PySide6-Fluent-Widgets",
                "curl",
                "Rich",
                "mhook",
                "DisasmLib",
                "windows",
                "parking_lot",
                "httparse",
            ],
        )
        readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(
            encoding="utf-8"
        )
        section = readme.split("## 项目来源和第三方仓库", 1)[1].split("\n## ", 1)[0]
        transitive_urls = {
            "https://github.com/executablebooks/markdown-it-py",
            "https://github.com/executablebooks/mdurl",
            "https://pygments.org/",
        }
        readme_urls = [
            url
            for url in re.findall(r"https?://[^\s)]+", section)
            if url not in transitive_urls
        ]
        ui_urls = [link.getUrl().toString() for link in about.repository_links.values()]
        self.assertEqual(ui_urls, readme_urls)
        self.assertNotIn("repository", about.repository_links)
        self.assertEqual(
            about.project_link.getUrl().toString(),
            "https://github.com/JasonFang0109c/NeoJiYuTrainer",
        )
        self.assertTrue(
            all(
                link.text() in ("打开", "JasonFang0109c")
                for link in about.findChildren(HyperlinkButton)
                if link.getUrl().toString().startswith("https://github.com/")
            )
        )
        self.assertNotIn(
            "GitHub 仓库", [label.text() for label in about.findChildren(BodyLabel)]
        )

    def test_build_time_comes_from_bundle_asset(self):
        from NeoJiYuTrainer.Shared import BuildInfo as build_info

        self.assertEqual(build_info.build_time_text(), "源码运行")
        time_file = self.temp_root / "bundle" / build_info.BUILD_TIME_FILE_NAME
        build_info.write_build_time(time_file)
        with patch.object(gui.sys, "_MEIPASS", str(time_file.parent), create=True):
            self.assertRegex(
                build_info.build_time_text(), r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$"
            )
        with patch.object(
            gui.sys, "_MEIPASS", str(self.temp_root / "missing"), create=True
        ):
            self.assertEqual(build_info.build_time_text(), "源码运行")

    def test_version_comes_from_bundle_asset(self):
        from NeoJiYuTrainer import __version__
        from NeoJiYuTrainer.Shared import BuildInfo as build_info

        self.assertEqual(build_info.version_text(), __version__)
        version_file = self.temp_root / "bundle" / build_info.VERSION_FILE_NAME
        build_info.write_version(version_file, "9.9.9")
        with patch.object(gui.sys, "_MEIPASS", str(version_file.parent), create=True):
            self.assertEqual(build_info.version_text(), "9.9.9")

    def test_every_page_uses_rounded_section_cards(self):
        home = self.window.pages["home"]
        self.assertTrue(home.shortcuts)
        self.assertTrue(
            all(
                card.borderRadius == theme.SURFACE_CORNER_RADIUS
                for card in home.shortcuts.values()
            )
        )
        self.assertTrue(home.cards)
        self.assertTrue(
            all(
                card.borderRadius == theme.CONTROL_CORNER_RADIUS
                for card in home.cards.values()
            )
        )
        for key, page in self.window.pages.items():
            if key == "home":
                continue
            if key == "settings":
                cards = page.findChildren(SettingCard)
            elif key == "about":
                cards = page.findChildren(SimpleCardWidget)
            else:
                cards = page.findChildren(components.SectionCard)
            self.assertGreaterEqual(len(cards), 1, page.objectName())
            expected = (
                theme.CONTROL_CORNER_RADIUS
                if key == "settings"
                else theme.SURFACE_CORNER_RADIUS
            )
            self.assertTrue(all(card.borderRadius == expected for card in cards))

    def test_title_bar_keeps_icon_and_title(self):
        self.assertFalse(self.window.titleBar.iconLabel.isHidden())
        self.assertFalse(self.window.titleBar.titleLabel.isHidden())
        self.assertEqual(self.window.titleBar.titleLabel.text(), gui.APP_NAME)
        self.assertFalse(hasattr(self.window, "global_status"))
        self.window.show()
        self.application.processEvents()
        menu = self.window.navigationInterface.panel.menuButton
        icon = self.window.titleBar.iconLabel
        menu_center = menu.mapTo(self.window, menu.rect().center()).y()
        icon_center = icon.mapTo(self.window, icon.rect().center()).y()
        self.assertLessEqual(abs(menu_center - icon_center), 1)
        gap = (
            icon.mapTo(self.window, icon.rect().topLeft()).x()
            - menu.mapTo(self.window, menu.rect().topRight()).x()
        )
        self.assertGreaterEqual(gap, 5)

    def test_caption_buttons_are_vertically_centered(self):
        self.window.show()
        self.application.processEvents()
        bar = self.window.titleBar
        center = bar.height() / 2
        for button in (bar.minBtn, bar.maxBtn, bar.closeBtn):
            point = button.mapTo(bar, button.rect().center()).y()
            self.assertLessEqual(abs(point - center), 1)

    def test_caption_buttons_fill_title_bar_height(self):
        self.window.show()
        self.application.processEvents()
        bar = self.window.titleBar
        margins = bar.buttonLayout.contentsMargins()
        self.assertEqual((margins.top(), margins.bottom()), (0, 0))
        for button in (bar.minBtn, bar.maxBtn, bar.closeBtn):
            top = button.mapTo(bar, button.rect().topLeft()).y()
            self.assertEqual(button.width(), 46)
            self.assertEqual(button.height(), bar.height())
            self.assertEqual(top, 0)

    def test_caption_button_icons_keep_size_and_vertical_center(self):
        def icon_bounds(button):
            image = QImage(button.size(), QImage.Format.Format_ARGB32)
            image.fill(Qt.GlobalColor.transparent)
            painter = QPainter(image)
            button.render(
                painter, QPoint(), button.rect(), QWidget.RenderFlag.DrawChildren
            )
            painter.end()
            points = [
                (x, y)
                for y in range(image.height())
                for x in range(image.width())
                if image.pixelColor(x, y).alpha()
            ]
            xs = [x for x, _y in points]
            ys = [y for _x, y in points]
            return min(xs), min(ys), max(xs), max(ys)

        self.window.show()
        self.application.processEvents()
        bar = self.window.titleBar
        pairs = (
            (bar.minBtn, MinimizeButton),
            (bar.maxBtn, MaximizeButton),
            (bar.closeBtn, CloseButton),
        )
        for button, reference_class in pairs:
            reference = reference_class()
            self.addCleanup(reference.deleteLater)
            reference.setFixedSize(46, 32)
            actual = icon_bounds(button)
            expected = icon_bounds(reference)
            self.assertEqual(
                (actual[2] - actual[0] + 1, actual[3] - actual[1] + 1),
                (expected[2] - expected[0] + 1, expected[3] - expected[1] + 1),
            )
            self.assertLessEqual(
                abs((actual[1] + actual[3]) / 2 - button.height() / 2), 0.5
            )

    def _chrome_snapshot(self):
        """取标题栏与顶部按钮的窗口坐标，用于判断是否发生位移。"""
        window = self.window
        panel = window.navigationInterface.panel
        bar = window.titleBar

        def left(widget):
            return widget.mapTo(window, widget.rect().topLeft())

        return (
            bar.x(),
            left(panel.returnButton),
            left(panel.menuButton),
            left(bar.iconLabel),
            left(bar.titleLabel),
        )

    def _content_is_right_of_sidebar(self):
        window = self.window
        panel = window.navigationInterface.panel
        content_left = window.stackedWidget.mapTo(window, QPoint()).x()
        sidebar_right = panel.mapTo(window, panel.rect().topRight()).x()
        return content_left >= sidebar_right

    def test_return_button_visibility_keeps_menu_and_title_aligned(self):
        self.window.show()
        self.window.expand_navigation()
        self.application.processEvents()
        panel = self.window.navigationInterface.panel
        bar = self.window.titleBar
        self.window.show_page("home")
        self.application.processEvents()
        self.assertFalse(panel.returnButton.isVisible())
        home_menu = panel.menuButton.mapTo(
            self.window, panel.menuButton.rect().topLeft()
        )
        self.assertEqual(home_menu.x(), gui_data.SIDEBAR_BUTTON_INSET)
        home_icon = bar.iconLabel.mapTo(self.window, bar.iconLabel.rect().topLeft()).x()
        home_title = bar.titleLabel.mapTo(
            self.window, bar.titleLabel.rect().topLeft()
        ).x()
        self.assertEqual(
            home_icon,
            gui_data.TITLE_BAR_OFFSET + gui_data.TITLE_BAR_MARGIN,
        )
        self.window.show_page("message")
        self.application.processEvents()
        self.assertTrue(panel.returnButton.isVisible())
        return_left = panel.returnButton.mapTo(
            self.window, panel.returnButton.rect().topLeft()
        )
        menu_left = panel.menuButton.mapTo(
            self.window, panel.menuButton.rect().topLeft()
        )
        self.assertEqual(return_left.x(), gui_data.SIDEBAR_BUTTON_INSET)
        self.assertEqual(menu_left.x(), home_menu.x() + gui_data.SIDEBAR_BUTTON_WIDTH)
        self.assertLessEqual(abs(menu_left.y() - return_left.y()), 1)
        icon_left = bar.iconLabel.mapTo(self.window, bar.iconLabel.rect().topLeft()).x()
        title_left = bar.titleLabel.mapTo(
            self.window, bar.titleLabel.rect().topLeft()
        ).x()
        self.assertEqual(icon_left, home_icon + gui_data.SIDEBAR_BUTTON_WIDTH)
        self.assertEqual(title_left, home_title + gui_data.SIDEBAR_BUTTON_WIDTH)
        self.assertEqual(
            icon_left - (menu_left.x() + gui_data.SIDEBAR_BUTTON_WIDTH),
            gui_data.TITLE_BAR_OFFSET
            + gui_data.TITLE_BAR_MARGIN
            - gui_data.SIDEBAR_BUTTON_INSET
            - gui_data.SIDEBAR_BUTTON_WIDTH,
        )
        self.assertEqual(bar.x(), gui_data.TITLE_BAR_OFFSET)
        # 返回键显隐切换槽位：返回首页时菜单与标题同时回到左槽对应的位置。
        panel.returnButton.click()
        self.application.processEvents()
        self.assertEqual(self.window.current_page(), "home")
        self.assertFalse(panel.returnButton.isVisible())
        self.assertEqual(
            panel.menuButton.mapTo(self.window, panel.menuButton.rect().topLeft()).x(),
            home_menu.x(),
        )
        self.assertEqual(
            bar.iconLabel.mapTo(self.window, bar.iconLabel.rect().topLeft()).x(),
            home_icon,
        )
        self.assertEqual(
            bar.titleLabel.mapTo(self.window, bar.titleLabel.rect().topLeft()).x(),
            home_title,
        )

    def test_sidebar_tools_stay_put_when_collapsing(self):
        self.window.show()
        self.window.expand_navigation()
        self.application.processEvents()
        panel = self.window.navigationInterface.panel
        self.window.show_page("message")
        self.application.processEvents()
        tools = panel.menuButton.parentWidget()
        self.assertIs(panel.menuButton.parent(), tools)
        self.assertIs(panel.returnButton.parent(), tools)
        before = self._chrome_snapshot()
        # 动画每一帧都取一次坐标，中途换宿主或挪位置会立刻被记下来。
        frames = []
        panel.expandAni.valueChanged.connect(
            lambda _value: frames.append(self._chrome_snapshot())
        )
        panel.menuButton.click()
        self.wait_for(lambda: panel.isCollapsed() and panel.width() <= 48)
        self.application.processEvents()
        self.assertTrue(frames)
        self.assertTrue(all(frame == before for frame in frames), frames)
        self.assertEqual(self._chrome_snapshot(), before)
        self.assertEqual(self.window.titleBar.x(), gui_data.TITLE_BAR_OFFSET)
        self.assertIs(panel.menuButton.parent(), tools)
        # 收起后返回按钮仍在；返回首页时菜单同步回到左侧槽位。
        self.assertTrue(panel.returnButton.isVisible())
        panel.returnButton.click()
        self.application.processEvents()
        self.assertEqual(self.window.current_page(), "home")
        self.assertEqual(
            panel.menuButton.mapTo(self.window, panel.menuButton.rect().topLeft()).x(),
            gui_data.SIDEBAR_BUTTON_INSET,
        )

    def test_sidebar_tools_follow_panel_visibility(self):
        self.window.show()
        panel = self.window.navigationInterface.panel
        tools = panel.menuButton.parentWidget()
        self.application.processEvents()
        self.assertTrue(tools.isVisible())

        panel.hide()
        self.application.processEvents()
        self.assertFalse(tools.isVisible())

        panel.show()
        self.application.processEvents()
        self.assertTrue(tools.isVisible())

    def test_tools_are_clickable_over_the_expanded_panel(self):
        # 窄窗口里侧边栏浮在内容之上，按钮必须是那一坐标上的顶层控件。
        self.window.resize(1000, 800)
        self.window.show()
        panel = self.window.navigationInterface.panel
        panel.setMinimumExpandWidth(1050)
        self.window.expand_navigation()
        self.wait_for(lambda: not panel.isCollapsed() and panel.width() >= 200)
        self.application.processEvents()
        point = panel.menuButton.mapTo(self.window, panel.menuButton.rect().center())
        self.assertIs(self.window.childAt(point), panel.menuButton)
        self.assertFalse(panel.isCollapsed())
        panel.menuButton.click()
        self.wait_for(lambda: panel.isCollapsed())

    def test_expanding_keeps_title_bar_and_tools_still(self):
        self.window.show()
        self.application.processEvents()
        panel = self.window.navigationInterface.panel
        panel.collapse()
        self.wait_for(lambda: panel.isCollapsed() and panel.width() <= 48)
        self.window.show_page("message")
        self.application.processEvents()
        before = self._chrome_snapshot()
        panel.expand()
        self.wait_for(lambda: not panel.isCollapsed() and panel.width() >= 200)
        self.application.processEvents()
        self.assertEqual(self._chrome_snapshot(), before)

    def test_default_sidebar_expands_inline_after_switching_pages(self):
        self.window.resize(
            gui_data.WINDOW_DEFAULT_WIDTH, gui_data.WINDOW_DEFAULT_HEIGHT
        )
        self.window.show()
        panel = self.window.navigationInterface.panel
        self.window.expand_navigation()
        self.wait_for(lambda: not panel.isCollapsed() and panel.width() >= 200)

        self.assertEqual(panel.displayMode, NavigationDisplayMode.EXPAND)
        self.assertIs(panel.parent(), self.window.navigationInterface)
        self.assertTrue(
            self._content_is_right_of_sidebar(),
            (
                self.window.navigationInterface.width(),
                self.window.stackedWidget.mapTo(self.window, QPoint()).x(),
                panel.mapTo(self.window, panel.rect().topRight()).x(),
            ),
        )

        item = panel.widget("aliases")
        item.clicked.emit(True)
        self.wait_for(lambda: self.window.current_page() == "aliases")
        self.assertFalse(panel.isCollapsed())
        self.assertEqual(panel.displayMode, NavigationDisplayMode.EXPAND)

        QTest.mouseClick(panel.menuButton, Qt.MouseButton.LeftButton)
        self.wait_for(lambda: panel.isCollapsed() and panel.width() <= 48)
        QTest.mouseClick(panel.menuButton, Qt.MouseButton.LeftButton)
        self.wait_for(lambda: not panel.isCollapsed() and panel.width() >= 200)
        self.assertEqual(panel.displayMode, NavigationDisplayMode.EXPAND)
        self.assertTrue(self._content_is_right_of_sidebar())

    def test_navigation_click_starts_student_polling(self):
        self.window.show()
        self.window.show_page("home")
        self.application.processEvents()
        self.assertFalse(self.window._studentproc_timer.isActive())
        # 侧边栏点进「课堂助手」分组，再切到组内的启停学生端，
        # 要走和 show_page 相同的轮询与首查逻辑。
        item = self.window._navigation_item("classroomhub")
        item.clicked.emit(True)
        self.application.processEvents()
        hub = self.window.pages["classroomhub"]
        QTest.mouseClick(hub.pivot.items["studentproc"], Qt.MouseButton.LeftButton)
        self.application.processEvents()
        self.assertEqual(self.window.current_page(), "studentproc")
        self.assertTrue(self.window._studentproc_timer.isActive())
        self.assertTrue(
            self.window._student_probe_thread is not None
            or self.window.pages["studentproc"].loaded
        )
        self.window.show_page("remote")
        self.application.processEvents()
        self.assertFalse(self.window._studentproc_timer.isActive())

    def test_top_nav_uses_pivot(self):
        remote = self.window.pages["remote"]
        # 页面自上而下是组标题、导航栏、子页面内容；首项默认选中并画出指示条。
        self.assertEqual(remote.vbox.contentsMargins().top(), 0)
        self.assertIsInstance(remote.pivot, Pivot)
        self.assertEqual(remote.vbox.indexOf(remote.pivot.parentWidget()), 1)
        # 子页面放进可滚动区域，矮窗口也能滚到底部按钮。
        self.assertLess(
            remote.vbox.indexOf(remote.pivot.parentWidget()),
            remote.vbox.indexOf(remote.scroll),
        )
        self.assertIs(remote.scroll.widget(), remote.stack)
        self.assertEqual(remote.pivot.currentRouteKey(), "scan")
        self.assertEqual(remote.stack.currentIndex(), 0)
        # 指示条沿用 WinUI 选中条的 16×3，导航项字号与卡片正文一致。
        self.assertEqual(remote.pivot.indicatorLength(), 16)
        title_label = remote.findChild(TitleLabel)
        title_font = title_label.font()
        self.assertEqual(title_font.pixelSize(), 24)
        self.assertEqual(title_font.weight(), QFont.Weight.DemiBold)
        self.assertEqual(title_label.height(), 31)
        body_pixels = BodyLabel().font().pixelSize()
        for item in remote.pivot.items.values():
            self.assertEqual(item.font().pixelSize(), page_widgets.NAV_ITEM_PIXELS)
            self.assertEqual(item.font().pixelSize(), body_pixels)
            self.assertLess(item.font().pixelSize(), title_font.pixelSize())
        # 点击导航项切到对应子页面。
        self.window.show()
        self.window.show_page("remote")
        self.application.processEvents()
        # 导航栏只占自身宽度，不能被行内的多余空间撑开。
        self.assertEqual(remote.pivot.width(), remote.pivot.sizeHint().width())
        # 组标题的顶部留白与普通页一致，换页时标题不会上下跳。
        title = remote.findChild(TitleLabel)
        self.window.show_page("logs")
        self.application.processEvents()
        plain = self.window.pages["logs"].findChild(TitleLabel)
        self.assertEqual(
            title.mapTo(self.window, title.rect().topLeft()).y(),
            plain.mapTo(self.window, plain.rect().topLeft()).y(),
        )
        self.window.show_page("remote")
        self.application.processEvents()
        QTest.mouseClick(remote.pivot.items["file"], Qt.MouseButton.LeftButton)
        self.application.processEvents()
        self.assertEqual(remote.pivot.currentRouteKey(), "file")
        self.assertEqual(remote.stack.currentIndex(), 2)
        self.assertEqual(self.window.current_page(), "file")

    def test_tables_allow_column_resizing(self):
        tables = [
            self.window.pages["studentproc"].table,
            self.window.pages["device"].preview,
            self.window.pages["logs"].table,
            self.window.pages["aliases"].table,
        ]
        for table in tables:
            header = table.horizontalHeader()
            self.assertTrue(
                header.defaultAlignment() & Qt.AlignmentFlag.AlignLeft,
                ("表头默认左对齐", table.objectName()),
            )
            self.assertIn(
                "padding-left:16px",
                header.styleSheet().lower().replace(" ", ""),
            )
            for column in range(table.columnCount()):
                self.assertEqual(
                    header.sectionResizeMode(column),
                    QHeaderView.Interactive,
                    (table.objectName(), column),
                )
        tree_header = self.window.pages["file"].tree.header()
        self.assertTrue(tree_header.defaultAlignment() & Qt.AlignmentFlag.AlignLeft)
        tree_style = tree_header.styleSheet().lower().replace(" ", "")
        self.assertIn("padding-left:16px", tree_style)
        self.assertIn("qheaderview::section:first{padding-left:", tree_style)

    def test_sidebar_routes_preserve_drafts(self):
        self.message.editor.setPlainText("测试通知")
        self.command.editor.setPlainText("whoami")
        routes = (
            "home",
            "studentproc",
            "scan",
            "message",
            "file",
            "device",
            "command",
            "shell",
            "aliases",
            "logs",
            "settings",
            "about",
        )
        for key in routes:
            self.window.show_page(key)
            self.assertEqual(self.window.current_page(), key)
        self.assertEqual(self.message.editor.toPlainText(), "测试通知")
        self.assertEqual(self.command.editor.toPlainText(), "whoami")

    def test_navigation_items_are_flat_and_tabbed(self):
        # 一级入口顺序固定，展开的子项改为容器页里的标签。
        panel = self.window.navigationInterface.panel
        top = [
            item.routeKey
            for item in panel.items.values()
            if not item.parentRouteKey
            and item.routeKey not in ("logs", "settings", "debug", "about")
        ]
        self.assertEqual(top, ["home", "classroomhub", "remote", "aliases"])
        for route in ("classroomhub", "remote", "aliases"):
            self.assertEqual(panel.widget(route).treeChildren, [])
        hub = self.window.pages["classroomhub"]
        self.assertEqual(
            [item.text() for item in hub.pivot.items.values()],
            ["启停学生端", "课堂防护", "课堂窗口", "破解密码"],
        )
        remote = self.window.pages["remote"]
        self.assertEqual(
            [item.text() for item in remote.pivot.items.values()],
            ["局域网扫描", "文本消息", "文件传送", "设备操作", "远程命令", "反弹终端"],
        )

    def test_navigation_groups_have_no_header_text(self):
        # 分组靠缩进表达层级，侧边栏不再出现灰色小字分类标题。
        headers = [
            widget.text()
            for widget in self.window.navigationInterface.panel.findChildren(
                NavigationItemHeader
            )
        ]
        self.assertEqual(headers, [])

    def test_sidebar_starts_collapsed_and_remembers_expanded_state(self):
        # 首次使用保持图标模式；展开后写进设置，下次启动按它恢复。
        panel = self.window.navigationInterface.panel
        self.assertTrue(panel.isCollapsed())
        # 收展请求立即保存，不依赖动画是否完整播放。
        self.window.navigationInterface.expand()
        self.assertFalse(panel.isCollapsed())
        self.assertTrue(
            self.window.settings.value(
                settings_data.NAVIGATION_EXPANDED_SETTINGS_KEY, False
            )
        )
        another = gui.MainWindow(
            alias_store=gui.DeviceAliasStore(
                settings=settings_service.portable_settings(self.data_dir)
            ),
            data_dir=self.data_dir,
            enable_tray=False,
        )
        try:
            self.assertFalse(another.navigationInterface.panel.isCollapsed())
        finally:
            another.close()
            another.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
            self.application.processEvents()

    def test_switching_to_child_page_selects_tab_and_sidebar_item(self):
        panel = self.window.navigationInterface.panel
        self.window.show_page("command")
        self.assertEqual(self.window.current_page(), "command")
        self.assertIs(
            self.window.stackedWidget.currentWidget(),
            self.window.pages["remote"],
        )
        self.assertEqual(self.window.pages["remote"].current_route(), "command")
        self.assertTrue(panel.widget("remote").isSelected)
        self.assertFalse(panel.widget("aliases").isSelected)

    def test_collapsed_sidebar_keeps_flat_items_selected(self):
        self.window.apply_window_material(settings_data.MATERIAL_SOLID)
        self.window.show()
        panel = self.window.navigationInterface.panel
        for route in ("remote", "aliases"):
            with self.subTest(route=route):
                self.window.expand_navigation()
                self.window.show_page(route)
                self.application.processEvents()
                item = panel.widget(route)
                self.assertEqual(item.treeChildren, [])
                panel.collapse()
                self.wait_for(
                    lambda: panel.expandAni.state() == QAbstractAnimation.State.Stopped
                )
                self.assertEqual(panel.width(), 48)
                self.assertFalse(item.isHidden())
                self.assertTrue(item.itemWidget._canDrawIndicator())
                panel.expand(useAni=False)
                self.application.processEvents()
                expected = {"remote": "scan", "aliases": "aliases"}[route]
                self.assertEqual(self.window.current_page(), expected)
                self.assertEqual(item.itemWidget.width(), 190)

    def test_sidebar_animation_reverses_and_preserves_window_height(self):
        self.window.show()
        self.application.processEvents()
        panel = self.window.navigationInterface.panel
        self.window.show_page("message")
        for _ in range(3):
            panel.expand()
            QTest.qWait(25)
            panel.collapse()
            self.assertEqual(self.window.current_page(), "message")
            QTest.qWait(20)
            panel.expand()
            self.window.resize(1200, self.window.height() - 15)
            self.wait_for(
                lambda: panel.expandAni.state() == QAbstractAnimation.State.Stopped
            )
            self.assertFalse(panel.isCollapsed())
            self.assertEqual(panel.width(), 200)
            self.assertEqual(panel.height(), self.window.navigationInterface.height())
            self.assertFalse(panel.widget("remote").isHidden())
        panel.collapse()
        self.wait_for(
            lambda: panel.expandAni.state() == QAbstractAnimation.State.Stopped
        )
        self.assertEqual(panel.width(), 48)
        self.assertEqual(self.window.navigationInterface.width(), 48)

    def test_flat_items_survive_compact_mode_and_programmatic_navigation(self):
        panel = self.window.navigationInterface.panel
        self.window.expand_navigation()
        panel.collapse()
        self.wait_for(
            lambda: panel.expandAni.state() == QAbstractAnimation.State.Stopped
        )
        self.window.show_page("command")
        self.assertEqual(self.window.current_page(), "command")
        self.assertFalse(panel.widget("remote").isHidden())
        panel.expand(useAni=False)
        self.assertFalse(panel.widget("remote").isHidden())

    def test_sidebar_narrow_overlay_returns_to_interface(self):
        self.window.show()
        panel = self.window.navigationInterface.panel
        panel.setMinimumExpandWidth(1050)
        for width in (960, 1049, 1050, 1200):
            with self.subTest(width=width):
                self.window.resize(width, 760)
                self.application.processEvents()
                panel.expand(useAni=False)
                if width < panel.minimumExpandWidth:
                    self.assertEqual(panel.displayMode, NavigationDisplayMode.MENU)
                    self.assertIs(panel.parent(), self.window)
                    self.assertEqual(self.window.navigationInterface.width(), 48)
                else:
                    self.assertEqual(panel.displayMode, NavigationDisplayMode.EXPAND)
                    self.assertIs(panel.parent(), self.window.navigationInterface)
                panel.collapse()
                self.wait_for(
                    lambda: panel.expandAni.state() == QAbstractAnimation.State.Stopped
                )
                self.assertIs(panel.parent(), self.window.navigationInterface)
                self.assertEqual(panel.width(), 48)
        self.window.resize(1300, 820)
        self.application.processEvents()
        self.assertTrue(panel.isCollapsed())

    def test_sidebar_overlay_can_become_inline_without_collapsing(self):
        self.window.show()
        panel = self.window.navigationInterface.panel
        panel.setMinimumExpandWidth(1050)
        self.window.resize(960, 760)
        self.application.processEvents()
        panel.expand(useAni=False)
        self.assertEqual(self.window.navigationInterface.width(), 48)
        self.window.resize(1200, 760)
        self.application.processEvents()
        panel.expand(useAni=False)
        self.assertIs(panel.parent(), self.window.navigationInterface)
        self.assertEqual(self.window.navigationInterface.width(), 200)
        self.window.resize(960, 760)
        self.application.processEvents()
        panel.expand(useAni=False)
        self.assertEqual(panel.displayMode, NavigationDisplayMode.MENU)
        self.assertEqual(self.window.navigationInterface.width(), 48)

    def test_sidebar_overlay_becomes_inline_when_window_grows(self):
        """窄窗浮出侧栏后窗口变宽，面板要回到布局里，不再盖住内容。"""
        self.window.show()
        panel = self.window.navigationInterface.panel
        panel.setMinimumExpandWidth(1050)
        self.window.resize(960, 760)
        self.application.processEvents()
        panel.expand(useAni=False)
        self.assertEqual(panel.displayMode, NavigationDisplayMode.MENU)
        self.assertIs(panel.parent(), self.window)
        self.window.resize(1280, 800)
        self.wait_for(lambda: panel.displayMode == NavigationDisplayMode.EXPAND)
        self.assertIs(panel.parent(), self.window.navigationInterface)
        self.assertEqual(panel.width(), 200)
        self.assertEqual(self.window.navigationInterface.width(), 200)
        self.assertFalse(panel.isCollapsed())
        # 面板回到布局后，窗口的分栏布局要把内容区推到面板右侧。
        self.wait_for(
            lambda: (
                self.window.stackedWidget.geometry().left() >= panel.geometry().right()
            )
        )

    def test_sidebar_overlay_stays_floating_below_expand_width(self):
        """窗口仍低于展开阈值时保持浮出，不要把内容挤窄。"""
        self.window.show()
        panel = self.window.navigationInterface.panel
        panel.setMinimumExpandWidth(1050)
        self.window.resize(960, 760)
        self.application.processEvents()
        panel.expand(useAni=False)
        self.window.resize(1000, 800)
        self.application.processEvents()
        self.assertEqual(panel.displayMode, NavigationDisplayMode.MENU)
        self.assertIs(panel.parent(), self.window)
        self.assertEqual(self.window.navigationInterface.width(), 48)

    def test_compact_sidebar_updates_selection_marker(self):
        self.window.show()
        panel = self.window.navigationInterface.panel
        first = panel.widget("remote")
        second = panel.widget("aliases")
        self.window.show_page("message")
        self.application.processEvents()
        self.assertTrue(first.itemWidget._canDrawIndicator())
        self.assertFalse(second.itemWidget._canDrawIndicator())
        with (
            patch.object(first.itemWidget, "update") as first_update,
            patch.object(second.itemWidget, "update") as second_update,
        ):
            self.window.show_page("aliases")
            first_update.assert_called()
            second_update.assert_called()
        self.assertFalse(first.itemWidget._canDrawIndicator())
        self.assertTrue(second.itemWidget._canDrawIndicator())
        self.assertFalse(second.isHidden())

    def test_sidebar_flyout_clone_keeps_leaf_clicks_free_of_geometry_animation(self):
        panel = self.window.navigationInterface.panel
        original = panel.widget("remote")
        clone = original.clone()
        self.addCleanup(clone.deleteLater)
        self.assertIsInstance(clone, SidebarTreeWidget)
        clone.setCompacted(False)
        clone._onClicked(True, False)
        self.assertEqual(self.window.current_page(), "scan")
        self.assertEqual(clone.expandAni.state(), QAbstractAnimation.State.Stopped)
        self.assertEqual(original.expandAni.state(), QAbstractAnimation.State.Stopped)
        # 一级入口没有子项，收起时仍以图标形式可见。
        self.assertFalse(original.isHidden())
        self.assertTrue(panel.isCollapsed())

    def test_ipv4_assignment_preserves_existing_signal_block(self):
        target = self.message.targets.target_input
        segment = target.segments[0]
        segment.blockSignals(True)
        try:
            target.setText("10.2.3.4")
            self.assertTrue(segment.signalsBlocked())
            self.assertEqual(target.text(), "10.2.3.4")
            self.assertFalse(target.segments[1].signalsBlocked())
        finally:
            segment.blockSignals(False)

    def test_student_process_page_switches_single_button(self):
        page = self.window.pages["studentproc"]
        page.set_processes([])
        self.assertEqual(page.toggle_button.text(), "启动学生端")
        self.assertTrue(page.toggle_button.isEnabled())
        self.assertIn("没有正在运行", page.status.text())
        page.set_processes(
            [
                {
                    "pid": 17600,
                    "name": "StudentMain.exe",
                    "ports": [4705, 51767],
                    "path": "",
                    "genuine": False,
                }
            ]
        )
        # 有进程时同一个按钮变成结束。
        self.assertEqual(page.toggle_button.text(), "结束学生端")
        self.assertEqual(page.table.item(0, 2).text(), "4705、51767")
        self.assertTrue(page.is_running())
        # 任务进行中按钮要禁用，避免重复提权。
        page.set_busy(True)
        self.assertFalse(page.toggle_button.isEnabled())
        page.set_busy(False)
        self.assertTrue(page.toggle_button.isEnabled())

    def test_student_page_empty_path_copy_and_port_tone_follow_theme(self):
        page = self.window.pages["studentproc"]
        requests = []
        page.rowPathRequested.connect(requests.append)
        page.set_processes(
            [
                {
                    "pid": 17600,
                    "name": "StudentMain.exe",
                    "ports": [4705],
                    "path": "",
                    "genuine": False,
                }
            ]
        )
        page._copy_row(0, 3)
        self.assertEqual(requests, [""])
        cell = page.table.item(0, 2)
        self.assertEqual(
            cell.foreground().color().name(), theme.tone_color("error").name()
        )
        setTheme(Theme.DARK)
        self.addCleanup(setTheme, Theme.LIGHT)
        self.assertEqual(
            cell.foreground().color().name(), theme.tone_color("error").name()
        )

    def test_toggle_local_student_stops_when_running(self):
        record = {
            "pid": 17600,
            "name": "StudentMain.exe",
            "ports": [4705],
            "path": "",
            "genuine": False,
        }
        with (
            patch.object(self.window, "_begin_task") as begin_task,
            patch.object(self.window, "thread", None),
            patch.object(
                student_service,
                "stop_student_processes",
                return_value=[{"pid": 17600, "success": True}],
            ) as stop,
        ):
            # 单按钮先探进程再决定方向，这里直接投递探测结果。
            self.window._student_processes_ready("toggle", {"processes": [record]})
            worker = begin_task.call_args.args[1]
            self.assertEqual(begin_task.call_args.args[0], "studentproc")
            worker.run()
        self.confirm.assert_called_once()
        # 后台任务会额外传入进度回调，这里只核对结束的进程号。
        self.assertEqual(stop.call_args.args, ([17600],))

    def test_toggle_local_student_starts_when_idle(self):
        with (
            patch.object(self.window, "_begin_task") as begin_task,
            patch.object(self.window, "thread", None),
            patch.object(
                student_service,
                "start_student_process",
                return_value=[
                    {
                        "path": "C:/x/StudentMain.exe",
                        "success": True,
                        "output": "已启动",
                    }
                ],
            ) as start,
        ):
            self.window._student_processes_ready("toggle", {"processes": []})
            self.assertEqual(begin_task.call_args.args[0], "studentproc")
            worker = begin_task.call_args.args[1]
            worker.run()
        # 程序位置由核心自动查找，界面不再传路径。
        self.assertEqual(start.call_args.args, ())

    def test_stop_action_cancelled_by_user_keeps_page_idle(self):
        record = {
            "pid": 17600,
            "name": "StudentMain.exe",
            "ports": [4705],
            "path": "",
            "genuine": False,
        }
        page = self.window.pages["studentproc"]
        page.set_processes([record])
        with (
            patch.object(self.window, "_confirm", return_value=False),
            patch.object(self.window, "_begin_task") as begin_task,
            patch.object(self.window, "thread", None),
        ):
            self.window._student_processes_ready("toggle", {"processes": [record]})
        begin_task.assert_not_called()
        self.assertTrue(page.toggle_button.isEnabled())

    def test_stop_of_empty_snapshot_warns(self):
        page = self.window.pages["studentproc"]
        with patch.object(self.window, "_begin_task") as begin_task:
            self.window._student_service._stop({"processes": []})
        begin_task.assert_not_called()
        self.notify.assert_called_once()
        self.assertIn("没有可结束", self.notify.call_args.args[0])
        self.assertTrue(page.toggle_button.isEnabled())

    def test_busy_state_handles_page_without_status_bar(self):
        page = self.window.pages["studentproc"]
        page.set_processes(
            [
                {
                    "pid": 17600,
                    "name": "StudentMain.exe",
                    "ports": [4705],
                    "path": "",
                    "genuine": False,
                }
            ]
        )
        # 本机进程页没有状态栏，忙碌开关要走页面自己的按钮控制。
        self.window.active_kind = "studentproc"
        self.window._set_busy(True)
        self.assertFalse(page.toggle_button.isEnabled())
        self.window._set_busy(False)
        self.assertTrue(page.toggle_button.isEnabled())
        self.window.active_kind = ""

    def test_student_poll_shows_first_result_even_when_empty(self):
        page = self.window.pages["studentproc"]
        self.assertFalse(page.loaded)
        # 首次查询没有进程时也要把占位文字换成真实状态。
        self.window._student_processes_ready(
            "poll", {"processes": [], "port_owner": 0, "exe_path": "", "port": 4705}
        )
        self.assertTrue(page.loaded)
        self.assertIn("没有正在运行", page.status.text())

    def test_student_page_is_fully_automatic(self):
        page = self.window.pages["studentproc"]
        # 程序路径与刷新都是自动的，页面上不再保留这些控件与信号。
        for name in (
            "exe_input",
            "choose_button",
            "locate_button",
            "refresh_button",
            "chooseRequested",
            "locateRequested",
            "forgetRequested",
            "copyPathRequested",
            "refreshRequested",
        ):
            self.assertFalse(hasattr(page, name), name)
        self.window.show_page("studentproc")
        self.assertTrue(self.window._studentproc_timer.isActive())

    def test_show_studentproc_page_starts_polling_timer(self):
        self.window.show_page("studentproc")
        self.assertTrue(self.window._studentproc_timer.isActive())
        self.window.show_page("home")
        self.assertFalse(self.window._studentproc_timer.isActive())

    def test_studentproc_poll_updates_button_when_state_changes(self):
        page = self.window.pages["studentproc"]
        page.set_processes([])
        record = {
            "pid": 17600,
            "name": "StudentMain.exe",
            "ports": [4705],
            "path": r"C:\Program Files\StudentMain\StudentMain.exe",
            "genuine": False,
        }
        self.window._student_processes_ready("poll", {"processes": [record]})
        self.assertEqual(page.toggle_button.text(), "结束学生端")
        self.window._student_processes_ready("poll", {"processes": []})
        self.assertEqual(page.toggle_button.text(), "启动学生端")

    def test_studentproc_poll_updates_genuine_status_for_same_process(self):
        page = self.window.pages["studentproc"]
        record = {
            "pid": 17600,
            "name": "StudentMain.exe",
            "ports": [],
            "path": r"C:\Program Files\StudentMain\StudentMain.exe",
            "genuine": False,
        }
        self.window._student_processes_ready("poll", {"processes": [record]})
        self.assertIn("LibTDMaster.dll", page.table.item(0, 3).text())

        updated_record = {**record, "genuine": True}
        self.window._student_processes_ready("poll", {"processes": [updated_record]})

        self.assertTrue(page.processes[0]["genuine"])
        self.assertNotIn("LibTDMaster.dll", page.table.item(0, 3).text())

    def test_probe_failure_reports_message_and_traceback(self):
        with patch.object(
            student_service,
            "student_status",
            side_effect=OSError("probe failed"),
        ):
            self.window._probe_student_processes("refresh")
            self.wait_for(lambda: self.window._student_probe_thread is None)
        self.notify.assert_called_once_with(
            "查询学生端状态失败", "probe failed", "错误"
        )
        self.assertTrue(self.window.pages["studentproc"].toggle_button.isEnabled())
        failures = [
            entry
            for entry in self.window.logs.snapshot_entries()
            if entry.message == "查询学生端状态失败"
        ]
        self.assertEqual(len(failures), 1)
        self.assertIn("Traceback", failures[0].details)

    def test_probe_callbacks_run_on_gui_thread(self):
        threads = []
        with (
            patch.object(
                student_service,
                "student_status",
                return_value={"processes": []},
            ),
            patch.object(
                self.window,
                "_student_processes_ready",
                side_effect=lambda *args: threads.append(QThread.currentThread()),
            ),
        ):
            self.window._probe_student_processes("refresh")
            self.wait_for(lambda: self.window._student_probe_thread is None)
        self.assertEqual(threads, [self.application.thread()])

    def test_quit_waits_for_probe_and_discards_queued_refresh(self):
        started, release = Event(), Event()

        def query():
            started.set()
            release.wait(5)
            return {"processes": []}

        with patch.object(
            student_service, "student_status", side_effect=query
        ) as probe:
            self.window._probe_student_processes("refresh")
            worker = self.window._student_probe_thread
            self.wait_for(started.is_set)
            self.window._probe_student_processes("refresh")
            try:
                self.window.quit_application()
                self.assertFalse(self.window._quit_finished)
                self.assertFalse(self.window._studentproc_timer.isActive())
            finally:
                release.set()
                worker.wait(5000)
            self.wait_for(lambda: self.window._student_probe_thread is None)
            self.wait_for(lambda: self.window._quit_finished)
            probe.assert_called_once()
        self.notify.assert_not_called()

    def test_probe_worker_returns_unexpected_exception_details(self):
        worker = ProbeWorker(lambda: int("invalid"))
        self.addCleanup(worker.deleteLater)
        failures = []
        worker.failed.connect(
            lambda message, details: failures.append((message, details))
        )
        worker.run()
        self.assertEqual(len(failures), 1)
        self.assertIn("invalid", failures[0][0])
        self.assertIn("ValueError", failures[0][1])

    def test_probe_runner_reuses_thread_and_bridges_results_to_gui(self):
        gui_thread = threading.get_ident()
        worker_threads = []
        results = []
        failures = []
        runner = ProbeRunner(logs=self.window.logs, category="课堂助手")
        bridge = ProbeBridge(
            lambda job, value: results.append(
                (job.purpose, value, threading.get_ident())
            ),
            lambda job, message, details: failures.append(
                (job.purpose, message, threading.get_ident())
            ),
        )
        runner.completed.connect(bridge.completed)
        runner.failed.connect(bridge.failed)

        def query(value):
            def run():
                worker_threads.append(threading.get_ident())
                return value

            return run

        def boom():
            worker_threads.append(threading.get_ident())
            raise ValueError("坏了")

        jobs = [
            ProbeJob("one", query(1)),
            ProbeJob("two", query(2)),
            ProbeJob("bad", boom),
        ]
        try:
            for job in jobs:
                self.assertTrue(runner.submit(job))
            self.wait_for(lambda: len(results) == 2 and len(failures) == 1)
            for job in jobs:
                self.assertTrue(job.wait(5000))
        finally:
            runner.stop()
            self.assertTrue(runner.wait(5000))
            runner.deleteLater()
        self.assertEqual(len(set(worker_threads)), 1)
        self.assertNotEqual(worker_threads[0], gui_thread)
        self.assertEqual({item[0] for item in results}, {"one", "two"})
        self.assertTrue(all(item[2] == gui_thread for item in results))
        self.assertEqual(failures[0][0], "bad")
        self.assertIn("坏了", failures[0][1])
        self.assertEqual(failures[0][2], gui_thread)

    def test_remote_poll_runs_in_background_and_returns_to_gui_thread(self):
        service = self.window._classroom_service
        gui_thread = threading.get_ident()
        poll_threads = []
        dialog_threads = []
        requests = [
            SimpleNamespace(index=0, process_id=123, command="cmd", generation=1)
        ]

        class _Session:
            pid = 4321

            def poll_remote(self):
                poll_threads.append(threading.get_ident())
                return requests

        session = _Session()
        service._guard = session
        service._guard_sessions = [session]
        service._remote_dialog_open = False
        service._remote_paused = False
        service._remote_poll_job = None
        service._remote_allow_all = False
        service._remote_poll_error = False
        service._quit = False
        with patch.object(
            service,
            "_show_remote_dialog",
            side_effect=lambda request, owner=None: dialog_threads.append(
                threading.get_ident()
            ),
        ):
            service._poll_remote()
            self.wait_for(lambda: service._remote_poll_job is None)
            self.wait_for(lambda: len(dialog_threads) == 1)
        self.assertEqual(len(poll_threads), 1)
        self.assertNotEqual(poll_threads[0], gui_thread)
        self.assertEqual(dialog_threads, [gui_thread])

    def png_bytes(self):
        """生成一张最小的 PNG，用来验证缩略图能真正解析成图片。"""
        image = QImage(8, 8, QImage.Format.Format_RGB32)
        image.fill(QColor("#0f6cbd"))
        buffer = QBuffer()
        buffer.open(QBuffer.OpenModeFlag.WriteOnly)
        image.save(buffer, "PNG")
        return bytes(buffer.data())

    def test_home_page_lists_shortcuts_and_function_cards(self):
        self.window.show_page("home")
        self.window.show()
        self.application.processEvents()
        QTest.qWait(20)
        home = self.window.pages["home"]
        self.assertEqual(home.objectName(), "home")
        families = qconfig.get(qconfig.fontFamilies)

        def assert_font(label, pixel_size, weight, height, role):
            self.assertEqual(label.font().pixelSize(), pixel_size, label.text())
            self.assertEqual(int(label.font().weight()), weight, label.text())
            self.assertEqual(label.font().families(), families, label.text())
            if height is not None:
                self.assertEqual(label.height(), height, label.text())
            self.assertTrue(
                any(
                    color.lower() in label.styleSheet().lower()
                    for color in theme.TEXT_FILL_COLORS[role]
                ),
                label.text(),
            )

        self.assertEqual(home.title_label.text(), "NeoJiYuTrainer")
        assert_font(home.title_label, 40, 600, 52, "primary")
        self.assertEqual(
            home.subtitle_label.text(),
            "对抗极域电子教室的课堂工具 · 版本 %s" % version_text(),
        )
        assert_font(home.subtitle_label, 12, 400, 16, "secondary")
        self.assertEqual(
            list(home.shortcuts),
            ["release", "document", "repository", "feedback"],
        )
        self.assertEqual(
            [card.title_label.text() for card in home.shortcuts.values()],
            ["版本发布", "使用文档", "项目仓库", "问题反馈"],
        )
        # 功能卡片覆盖除首页、设置、关于、快捷入口与运行日志以外的全部页面。
        self.assertEqual(
            set(home.cards),
            set(self.window.pages)
            - {
                "home",
                "settings",
                "debug",
                "about",
                "remote",
                "classroomhub",
                "logs",
            },
        )
        self.assertNotIn("logs", home.cards)
        self.assertEqual(home.cards["aliases"].objectName(), "homeCard_aliases")
        self.assertEqual(home.cards["message"].objectName(), "homeCard_message")
        headings = sorted(
            home.findChildren(SubtitleLabel),
            key=lambda label: label.mapTo(home, QPoint(0, 0)).y(),
        )
        for label in headings:
            assert_font(label, 17, 600, 24, "primary")
            heading_bottom = label.mapTo(home, QPoint(0, label.height())).y()
            card_tops = [
                card.mapTo(home, QPoint(0, 0)).y()
                for card in home.cards.values()
                if card.mapTo(home, QPoint(0, 0)).y() >= heading_bottom
            ]
            self.assertEqual(min(card_tops) - heading_bottom, 12, label.text())
        for previous, current in itertools.pairwise(headings):
            previous_top = previous.mapTo(home, QPoint(0, 0)).y()
            current_top = current.mapTo(home, QPoint(0, 0)).y()
            group_bottoms = [
                card.mapTo(home, QPoint(0, 0)).y() + card.height()
                for card in home.cards.values()
                if previous_top <= card.mapTo(home, QPoint(0, 0)).y() < current_top
            ]
            self.assertTrue(group_bottoms, previous.text())
            self.assertEqual(
                current_top - max(group_bottoms), 24, (previous.text(), current.text())
            )
        for card in home.shortcuts.values():
            self.assertEqual(card.height(), 220)
            self.assertTrue(160 <= card.width() <= 198)
            self.assertEqual(card.borderRadius, theme.SURFACE_CORNER_RADIUS)
            self.assertEqual(
                (card.icon_widget.width(), card.icon_widget.height()), (48, 48)
            )
            self.assertEqual(card.icon_widget.mapTo(card, QPoint(0, 0)), QPoint(24, 24))
            title_pos = card.title_label.mapTo(card, QPoint(0, 0))
            self.assertEqual(title_pos.y(), 24 + 48 + 20)
            self.assertEqual(
                card.description_label.mapTo(card, QPoint(0, 0)).y(),
                title_pos.y() + card.title_label.height() + 12,
            )
            assert_font(card.title_label, 18, 600, 24, "primary")
            assert_font(card.description_label, 12, 400, None, "secondary")
            self.assertGreaterEqual(card.description_label.height(), 16)
            self.assertGreaterEqual(
                card.description_label.height(),
                card.description_label.heightForWidth(card.description_label.width()),
            )
            self.assertTrue(card.description_label.alignment() & Qt.AlignTop)
            self.assertTrue(card.description_label.alignment() & Qt.AlignLeft)
            arrow_pos = card.arrow.mapTo(card, QPoint(0, 0))
            self.assertEqual((arrow_pos.x(), arrow_pos.y()), (card.width() - 28, 192))
            self.assertEqual((card.arrow.width(), card.arrow.height()), (16, 16))
        shortcut_positions = [
            card.mapTo(home, QPoint(0, 0)) for card in home.shortcuts.values()
        ]
        self.assertTrue(
            all(pos.y() == shortcut_positions[0].y() for pos in shortcut_positions)
        )
        for previous, current in itertools.pairwise(shortcut_positions):
            self.assertEqual(
                current.x() - previous.x(), home.shortcuts["release"].width() + 12
            )
        last = home.shortcuts["feedback"]
        self.assertLessEqual(
            last.mapTo(home, QPoint(last.width(), 0)).x(), home.banner.width()
        )
        self.assertEqual(home.banner.height(), 336)
        banner_width = home.banner.width()
        icon_size, icon_center_x, icon_center_y = home.banner._app_icon_geometry(
            banner_width
        )
        self.assertAlmostEqual(
            icon_size, max(189.0, min(270.0, banner_width * 0.27)), places=4
        )
        self.assertAlmostEqual(icon_center_x, banner_width - icon_size * 0.58, places=4)
        self.assertAlmostEqual(icon_center_y, icon_size * 0.27, places=4)
        for card in home.cards.values():
            self.assertEqual((card.width(), card.height()), (360, 84))
            self.assertEqual(card.borderRadius, theme.CONTROL_CORNER_RADIUS)
            margins = card.layout().contentsMargins()
            self.assertEqual(
                (margins.left(), margins.top(), margins.right(), margins.bottom()),
                (20, 0, 16, 0),
            )
            self.assertEqual(card.layout().spacing(), 24)
            icon_pos = card.icon_widget.mapTo(card, QPoint(0, 0))
            self.assertEqual(icon_pos.x(), 20)
            self.assertLessEqual(abs(icon_pos.y() + 16 - 42), 1)
            self.assertEqual(
                (card.icon_widget.width(), card.icon_widget.height()), (32, 32)
            )
            self.assertEqual(card.title_label.mapTo(card, QPoint(0, 0)).x(), 76)
            self.assertEqual(card.title_label.width(), 268)
            self.assertEqual(card.description_label.width(), 268)
            assert_font(card.title_label, 14, 600, 20, "primary")
            assert_font(card.description_label, 12, 400, None, "secondary")
            self.assertGreaterEqual(card.description_label.height(), 16)
            self.assertGreaterEqual(
                card.description_label.height(),
                card.description_label.heightForWidth(268),
            )
            text_bottom = (
                card.description_label.mapTo(card, QPoint(0, 0)).y()
                + card.description_label.height()
            )
            text_top = card.title_label.mapTo(card, QPoint(0, 0)).y()
            self.assertLessEqual(abs((text_top + text_bottom) / 2 - 42), 1)
        first = home.cards["studentproc"].mapTo(home, QPoint(0, 0))
        second = home.cards["classroomguard"].mapTo(home, QPoint(0, 0))
        third = home.cards["classroomwindow"].mapTo(home, QPoint(0, 0))
        self.assertEqual(second.y(), first.y())
        self.assertEqual(second.x() - first.x() - 360, 12)
        self.assertEqual(third.x(), first.x())
        self.assertEqual(third.y() - first.y() - 84, 12)
        home.cards["aliases"].clicked.emit()
        self.assertEqual(self.window.current_page(), "aliases")

    def test_home_section_spacing_stays_fixed_in_large_window(self):
        """大窗口下首页横幅、分组与卡片间距仍保持规范值，不被纵向拉伸。"""
        self.window.show_page("home")
        self.window.resize(2600, 1400)
        self.window.show()
        self.application.processEvents()
        QTest.qWait(20)
        home = self.window.pages["home"]
        headings = sorted(
            home.findChildren(SubtitleLabel),
            key=lambda label: label.mapTo(home, QPoint(0, 0)).y(),
        )
        self.assertEqual(len(headings), 3)
        banner_bottom = home.banner.mapTo(home, QPoint(0, home.banner.height())).y()
        self.assertEqual(
            headings[0].mapTo(home, QPoint(0, 0)).y() - banner_bottom,
            24,
            headings[0].text(),
        )
        for previous, current in itertools.pairwise(headings):
            previous_top = previous.mapTo(home, QPoint(0, 0)).y()
            current_top = current.mapTo(home, QPoint(0, 0)).y()
            group_bottoms = [
                card.mapTo(home, QPoint(0, 0)).y() + card.height()
                for card in home.cards.values()
                if previous_top <= card.mapTo(home, QPoint(0, 0)).y() < current_top
            ]
            self.assertTrue(group_bottoms, previous.text())
            self.assertEqual(
                current_top - max(group_bottoms),
                24,
                (previous.text(), current.text()),
            )

    def test_debug_page_has_console_and_moved_actions(self):
        page = self.window.pages["debug"]
        self.assertEqual(page.objectName(), "debug")
        self.assertTrue(hasattr(page, "input"))
        self.assertTrue(hasattr(page, "execute_button"))
        self.assertTrue(hasattr(page, "help_button"))
        commands = []
        page.commandRequested.connect(commands.append)
        page.input.setText("version")
        page._submit()
        self.assertEqual(commands, ["version"])
        self.assertEqual(page.input.text(), "")
        page.append_output("warning", "测试警告")
        self.assertIn("[W]", page.output.toPlainText())
        labels = {button.text() for button in page.findChildren(PushButton)}
        for text in (
            "爆破注入端",
            "强制卸载注入端",
            "解除网络控制",
            "卸载极域保护驱动",
            "启动学生端",
            "结束学生端",
            "读取极域密码",
        ):
            self.assertIn(text, labels)
        self.window.show_page("debug")
        self.assertEqual(self.window.current_page(), "debug")

    def test_home_shortcut_opens_page_or_external_link(self):
        home = self.window.pages["home"]
        opened = []
        with patch.object(navigation_service, "QDesktopServices") as desktop:
            desktop.openUrl.side_effect = lambda url: opened.append(url.toString())
            home.pageRequested.emit("release")
            home.pageRequested.emit("repository")
            home.pageRequested.emit("file")
        self.assertEqual(opened, [HOME_LINKS["release"], HOME_LINKS["repository"]])
        self.assertEqual(
            HOME_LINKS["release"],
            "https://github.com/JasonFang0109c/NeoJiYuTrainer/releases",
        )
        self.assertEqual(self.window.current_page(), "file")

    def test_dialog_centers_on_parent_and_falls_back_to_screen(self):
        parent = QWidget()
        parent.resize(640, 480)
        parent.move(40, 40)
        parent.show()
        self.addCleanup(parent.deleteLater)
        QTest.qWait(10)
        dialog = Dialog("标题", "内容", parent)
        dialog.setFixedSize(400, 200)
        components.center_dialog(dialog)
        self.addCleanup(dialog.deleteLater)
        frame = parent.frameGeometry()
        expected = frame.center() - dialog.rect().center()
        self.assertEqual(dialog.pos(), expected)

        # 启动阶段没有主窗口，退回屏幕可用区域居中。
        screen = dialog.screen().availableGeometry()
        loose = Dialog("标题", "内容")
        loose.setFixedSize(560, 300)
        components.center_dialog(loose)
        self.addCleanup(loose.deleteLater)
        self.assertEqual(loose.pos(), screen.center() - loose.rect().center())

    def test_device_alias_can_be_added_edited_used_and_removed(self):
        page = self.window.pages["aliases"]
        self.assertEqual(
            page.info_button.toolTip(),
            "备注名可直接用作目标，地址支持单个设备或一段连续地址。",
        )
        self.assertEqual(page.info_button.size().width(), 28)
        page.name_input.setText("教室 A")
        for edit, text in zip(
            page.address_input.segments, ("192", "168", "1", "10"), strict=True
        ):
            edit.setText(text)
        page.save_button.click()
        self.assertEqual(self.alias_store.match("教室 a"), ("教室 A", "192.168.1.10"))
        self.assertEqual(page.table.item(0, 1).text(), "192.168.1.10")

        page.table.setCurrentCell(0, 0)
        page.use_button.click()
        self.assertEqual(self.state.values["target"], "教室 A")
        self.assertEqual(self.state.resolve_target(), "192.168.1.10")
        self.assertIn("192.168.1.10", self.message.targets.alias_hint.text())

        page.edit_button.click()
        page.name_input.setText("一号机房")
        for edit, text in zip(
            page.address_input.segments, ("192", "168", "1", "11"), strict=True
        ):
            edit.setText(text)
        page.save_button.click()
        self.assertEqual(self.state.values["target"], "一号机房")
        self.assertEqual(
            self.alias_store.match("一号机房"), ("一号机房", "192.168.1.11")
        )
        self.assertEqual(self.message.targets.target_input.text(), "192.168.1.11")
        self.assertEqual(
            [edit.text() for edit in self.message.targets.target_input.segments],
            ["192", "168", "1", "11"],
        )

        page.table.setCurrentCell(0, 0)
        with patch.object(gui_service.FluentDialog, "exec", return_value=1):
            page.delete_button.click()
        self.assertIsNone(self.alias_store.match("一号机房"))
        self.assertEqual(self.state.values["target"], "")

    def test_device_alias_supports_ranges_and_is_persisted(self):
        page = self.window.pages["aliases"]
        page.name_input.setText("机房范围")
        for edit, text in zip(
            page.address_input.segments, ("10", "0", "0", "1-10"), strict=True
        ):
            edit.setText(text)
        page.save_button.click()
        self.assertEqual(
            self.alias_store.match("机房范围"), ("机房范围", "10.0.0.1-10")
        )
        self.assertEqual(page.table.item(0, 1).text(), "10.0.0.1-10")

        reloaded = gui.DeviceAliasStore(
            settings=settings_service.portable_settings(self.data_dir)
        )
        self.assertEqual(reloaded.match("机房范围"), ("机房范围", "10.0.0.1-10"))
        self.state.set_value("target", "机房范围")
        options = self.window._options_for_page("message")
        self.assertEqual(options.target, "10.0.0.1-10")
        self.assertEqual(self.message.targets.target_count.text(), "10 个目标")

    def test_alias_address_advances_on_enter_and_enters_four_segments(self):
        page = self.window.pages["aliases"]
        self.window.show()
        self.window.show_page("aliases")
        self.application.processEvents()
        page.name_input.setFocus()
        page.name_input.setText("回车设备")
        QTest.keyClick(page.name_input, Qt.Key_Return)
        self.application.processEvents()
        self.assertTrue(page.address_input.segments[0].hasFocus())
        for index, text in enumerate(("10", "1", "2")):
            page.address_input.segments[index].setText(text)
            QTest.keyClick(page.address_input.segments[index], Qt.Key_Return)
            self.application.processEvents()
        self.assertTrue(page.address_input.segments[3].hasFocus())
        page.address_input.segments[3].setText("20")
        QTest.keyClick(page.address_input.segments[3], Qt.Key_Return)
        self.application.processEvents()
        self.assertEqual(self.alias_store.match("回车设备"), ("回车设备", "10.1.2.20"))

    def test_portable_paths_are_based_on_executable_directory(self):
        executable = Path(self.temp_root) / "portable" / "NeoJiYuTrainer.exe"
        data_dir = data_paths.portable_data_dir(executable)
        self.assertEqual(
            data_dir, executable.parent.resolve() / data_paths.DATA_DIRECTORY_NAME
        )
        self.assertEqual(
            data_paths.portable_log_path(data_dir),
            data_dir / data_paths.LOG_DIRECTORY_NAME / data_paths.LOG_FILE_NAME,
        )
        self.assertTrue(
            settings_service.portable_settings(data_dir)
            .file_name()
            .endswith(settings_data.SETTINGS_FILE_NAME)
        )

    def test_settings_ini_uses_upstream_sections(self):
        self.alias_store.add("配置分组", "10.0.0.9")
        self.window.set_close_behavior(settings_data.CLOSE_BEHAVIOR_QUIT)
        path = self.data_dir / settings_data.SETTINGS_FILE_NAME
        self.assertTrue(path.exists())
        text = path.read_text(encoding="utf-16")
        self.assertIn("[JTSettings]", text)
        self.assertIn("CloseBehavior=quit", text)
        self.assertIn("[DeviceAliases]", text)
        self.assertIn("配置分组=10.0.0.9", text)

    def test_settings_ini_accepts_handwritten_comments(self):
        path = self.data_dir / settings_data.SETTINGS_FILE_NAME
        self.alias_store.add("手写注释", "10.0.0.8")
        text = path.read_text(encoding="utf-16")
        edited = text.replace("[JTSettings]", "; 手写的段说明\r\n[JTSettings]", 1)
        path.write_text(edited, encoding="utf-16")
        reloaded = settings_store.SettingsStore(path)
        self.assertEqual(reloaded.status(), settings_store.STATUS_NO_ERROR)
        self.assertEqual(
            reloaded.value(names_data.DEVICE_ALIAS_SETTINGS_KEY),
            {"手写注释": "10.0.0.8"},
        )

    def test_dialogs_use_application_icon(self):
        self.assertFalse(self.application.windowIcon().isNull())
        dialog = Dialog("标题", "内容")
        try:
            self.assertFalse(dialog.windowIcon().isNull())
            self.assertEqual(
                dialog.windowIcon().pixmap(16, 16).toImage(),
                self.application.windowIcon().pixmap(16, 16).toImage(),
            )
        finally:
            dialog.deleteLater()

    def test_application_icon_provides_all_runtime_sizes(self):
        icon = self.application.windowIcon()
        self.assertFalse(icon.isNull())
        self.assertEqual(
            sorted((size.width(), size.height()) for size in icon.availableSizes()),
            [(size, size) for size in gui_resources.ICON_SIZES],
        )
        for size in (16, 32, 128, 512):
            pixmap = icon.pixmap(QSize(size, size), 1.0)
            self.assertFalse(pixmap.isNull())
            self.assertEqual((pixmap.width(), pixmap.height()), (size, size))

    def test_runtime_logs_are_persisted_and_loaded(self):
        self.window.logs.clear()
        self.window.logs.add("应用", "第一行\n第二行", "成功")
        log_path = self.window.logs.log_path
        self.assertTrue(log_path.exists())
        record = json.loads(log_path.read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual(record["level"], "INFO")
        self.assertEqual(record["category"], "应用")
        self.assertEqual(record["message"], "第一行\n第二行")
        reloaded = log_store.LogStore(log_directory=log_path.parent)
        self.assertEqual(reloaded.entries[-1].message, "第一行\n第二行")
        self.assertEqual(reloaded.entries[-1].level, logs_data.LogLevel.INFO)
        self.assertGreater(reloaded.entries[-1].line_number, 0)
        self.assertTrue(reloaded.entries[-1].logger_name.endswith(".GuiTests"))
        self.window.logs.clear()
        self.assertNotIn("第一行", log_path.read_text(encoding="utf-8"))

    def test_target_has_four_ipv4_segments_and_manual_address_still_works(self):
        targets = self.message.targets
        self.assertEqual(targets.device_button.text(), "选择设备")
        self.assertEqual(targets.device_button.parentWidget(), targets)
        self.assertEqual(len(targets.target_input.segments), 4)
        for edit, text in zip(
            targets.target_input.segments, ("192", "168", "1", "20"), strict=True
        ):
            edit.setText(text)
        self.assertEqual(targets.target_input.text(), "192.168.1.20")
        self.assertEqual(self.state.values["target"], "192.168.1.20")
        self.assertEqual(targets.target_count.text(), "1 个目标")
        self.assertIn(
            theme.qss_color(theme.tone_color("neutral")),
            targets.target_count.styleSheet().lower(),
        )
        targets.target_input.segments[3].setText("")
        self.assertEqual(targets.target_count.text(), "地址未完成")
        self.assertIn(
            theme.qss_color(theme.tone_color("warning")),
            targets.target_count.styleSheet().lower(),
        )

    def test_ipv4_segments_advance_on_enter_and_accept_last_segment_forms(self):
        targets = self.message.targets
        segments = targets.target_input.segments
        self.window.show()
        self.window.show_page("message")
        self.application.processEvents()
        segments[0].setFocus()
        for edit, text in zip(segments[:3], ("10", "49", "151"), strict=True):
            edit.setText(text)
            QTest.keyClick(edit, Qt.Key_Return)
            self.application.processEvents()
        self.assertTrue(segments[3].hasFocus())
        segments[3].setText("1-10")
        self.assertEqual(self.state.values["target"], "10.49.151.1-10")
        self.assertEqual(targets.target_count.text(), "10 个目标")
        segments[3].setText("0/24")
        self.assertEqual(self.state.values["target"], "10.49.151.0/24")
        self.assertEqual(targets.target_count.text(), "254 个目标")
        QTest.keyClick(segments[3], Qt.Key_Return)
        self.application.processEvents()
        self.assertTrue(targets.port_input.hasFocus())

    def test_ipv4_segments_advance_on_dot_key(self):
        targets = self.message.targets
        segments = targets.target_input.segments
        self.window.show()
        self.window.show_page("message")
        self.application.processEvents()
        segments[0].setFocus()
        for edit, text in zip(segments[:3], ("10", "49", "151"), strict=True):
            edit.setText(text)
            QTest.keyClick(edit, Qt.Key_Period)
            self.application.processEvents()
        self.assertTrue(segments[3].hasFocus())
        # 点号只用于跳段，不进入输入框，四段仍是纯数字。
        self.assertEqual([edit.text() for edit in segments[:3]], ["10", "49", "151"])
        segments[3].setText("7")
        self.assertEqual(self.state.values["target"], "10.49.151.7")
        # 回车行为保持不变：最后一段回车进入端口输入框。
        QTest.keyClick(segments[3], Qt.Key_Return)
        self.application.processEvents()
        self.assertTrue(targets.port_input.hasFocus())

    def test_device_picker_lists_aliases_and_selects_target(self):
        self.alias_store.add("教室 A", "192.168.1.10")
        self.alias_store.add("一号机房", "192.168.1.11")
        targets = self.message.targets
        dialog, selector = targets._create_device_dialog()
        try:
            self.assertEqual(selector.count(), 2)
            self.assertEqual(selector.itemData(0), "教室 A")
            self.assertEqual(selector.itemText(1), "一号机房  ·  192.168.1.11")
        finally:
            dialog.deleteLater()
        targets.state.set_value("target", "一号机房")
        self.assertEqual(targets.target_input.text(), "192.168.1.11")
        self.assertEqual(
            [edit.text() for edit in targets.target_input.segments],
            ["192", "168", "1", "11"],
        )
        self.assertIn("192.168.1.11", targets.alias_hint.text())

    def test_device_picker_handles_no_aliases(self):
        targets = self.message.targets
        with patch.object(components.FluentDialog, "exec", return_value=1) as execute:
            targets.choose_device()
        execute.assert_called_once()
        self.assertEqual(self.state.values["target"], "")

    def test_shell_page_reuses_shared_target_controls(self):
        shell = self.window.pages["shell"]
        self.assertIs(shell.targets.state, self.state)
        self.message.targets.target_input.setText("10.1.2.3")
        self.message.targets.port_input.setValue(4800)
        self.assertEqual(shell.targets.target_input.text(), "10.1.2.3")
        self.assertEqual(shell.targets.port_input.value(), 4800)
        # 反弹终端不再自带目标地址、本机地址与监听端口输入框。
        for name in ("local_input", "udp_port_input", "port_input", "target_input"):
            self.assertFalse(hasattr(shell, name), name)

    def test_shell_listen_auto_selects_local_address_and_port(self):
        shell = self.window.pages["shell"]
        self.state.set_value("target", "10.1.2.3")
        fake = MagicMock()
        fake.port = 51234
        fake.http_port = 51235
        fake.callback_host.return_value = "10.1.2.99"
        fake.connected = False
        with patch.object(
            shell_service_business, "ShellServer", return_value=fake
        ) as server_class:
            shell.toggle_listen()
        try:
            server_class.assert_called_once_with(
                port=0, local_ip=None, target="10.1.2.3"
            )
            fake.start.assert_called_once_with()
            self.assertIn("51234", shell.status.text())
            self.assertIn("10.1.2.99", shell.status.text())
            self.assertTrue(shell.timer.isActive())
        finally:
            shell.stop_listen()
        self.assertEqual(shell.status.text(), "未监听")

    def test_shell_connect_command_uses_shared_target_and_port(self):
        shell = self.window.pages["shell"]
        self.state.set_value("target", "10.1.2.3")
        self.state.set_value("port", 4800)
        fake = MagicMock()
        fake.command.return_value = "powershell -c 1"
        shell.server = fake
        try:
            with patch.object(
                shell_service_business, "send_command", return_value=42
            ) as send:
                shell.send_connect_command()
        finally:
            shell.server = None
        send.assert_called_once_with("10.1.2.3", "powershell -c 1", port=4800)
        self.assertIn("已向 10.1.2.3 发送连接命令", shell.status.text())
        self.assertEqual(fake.target, "10.1.2.3")

    def test_shell_connect_command_requires_shared_target(self):
        shell = self.window.pages["shell"]
        self.assertIsInstance(shell.command_input, LineEdit)
        self.assertIn(
            shell.command_input.font().families()[0], theme.MONOSPACE_FONT_FAMILIES
        )
        self.state.set_value("target", "")
        shell.server = MagicMock()
        try:
            shell.send_connect_command()
        finally:
            shell.server = None
        self.assertIn("请先填写目标设备", shell.status.text())
        self.assertIn(
            theme.tone_color("warning").name().lower(),
            shell.status.styleSheet().lower(),
        )

    def test_connection_fields_are_shared_between_pages(self):
        self.command.targets.target_input.setText("10.0.0.8")
        self.message.targets.port_input.setValue(8800)
        self.device.targets.loop_input.setValue(3)
        self.command.targets.interval_input.setValue(0.5)
        for page in self.window.network_pages:
            self.assertEqual(page.targets.target_input.text(), "10.0.0.8")
            self.assertEqual(
                [edit.text() for edit in page.targets.target_input.segments],
                ["10", "0", "0", "8"],
            )
            self.assertEqual(page.targets.port_input.value(), 8800)
            self.assertEqual(page.targets.loop_input.value(), 3)
            self.assertEqual(page.targets.interval_input.value(), 0.5)
            self.assertTrue(page.targets.interval_input.isEnabled())

    def test_interval_is_disabled_for_single_round(self):
        self.assertFalse(self.message.targets.interval_input.isEnabled())
        self.state.set_value("loops", 2)
        self.assertTrue(self.message.targets.interval_input.isEnabled())
        self.state.set_value("loops", 1)
        self.assertFalse(self.message.targets.interval_input.isEnabled())

    def test_message_and_command_statistics(self):
        self.message.editor.setPlainText("a" * 449)
        self.assertIn("2 条报文", self.message.statistics.text())
        self.command.editor.setPlainText("中文")
        self.assertIn("2 个字符", self.command.statistics.text())

    def test_message_statistics_uses_error_tone_for_invalid_text(self):
        with patch(
            "NeoJiYuTrainerUI.Features.Message.Page.packets_codec.split_message",
            side_effect=ValueError("不支持的内容"),
        ):
            self.message.update_statistics()
        self.assertEqual(self.message.statistics.text(), "文本包含不可发送字符")
        self.assertIn(
            theme.tone_color("error").name().lower(),
            self.message.statistics.styleSheet().lower(),
        )
        self.message.editor.setPlainText("正常文本")
        self.assertIn(
            theme.qss_color(theme.tone_color("neutral")),
            self.message.statistics.styleSheet().lower(),
        )

    def test_command_statistics_accepts_long_text(self):
        # 命令经托管脚本下发，页面只统计字符数，不再提示报文容量。
        self.command.editor.setPlainText("a" * 400)
        self.assertEqual(self.command.statistics.text(), "400 个字符")
        self.assertEqual(self.window._options_for_page("command").command, "a" * 400)

    def test_command_busy_locks_editor_and_clear_button(self):
        self.command.set_busy(True)
        self.assertFalse(self.command.clear_button.isEnabled())
        self.assertTrue(self.command.editor.isReadOnly())
        self.command.set_busy(False)
        self.assertTrue(self.command.clear_button.isEnabled())
        self.assertFalse(self.command.editor.isReadOnly())

    def test_each_page_only_sends_its_own_payload(self):
        self.message.editor.setPlainText("通知")
        self.command.editor.setPlainText("whoami")
        self.device.set_action("s")
        message = self.window._options_for_page("message")
        command = self.window._options_for_page("command")
        device = self.window._options_for_page("device")
        self.assertEqual(
            (message.message, message.command, message.extra), ("通知", "", "")
        )
        self.assertEqual(
            (command.message, command.command, command.extra), ("", "whoami", "")
        )
        self.assertEqual((device.message, device.command, device.extra), ("", "", "s"))
        self.assertEqual(self.device.action(), "s")
        self.device.set_action("l")
        self.assertEqual(self.device.action(), "l")
        self.assertEqual(self.device.footer.send_button.text(), "执行注销")
        self.assertEqual(self.device.action_box.currentText(), "注销")
        self.assertEqual(self.window._options_for_page("device").extra, "l")
        self.device.set_action("b")
        self.assertEqual(self.device.action(), "b")
        self.assertEqual(self.device.footer.send_button.text(), "执行蓝屏")
        self.assertEqual(self.device.action_box.currentText(), "蓝屏")
        self.assertEqual(self.window._options_for_page("device").extra, "b")
        self.device.set_action("r")
        self.assertEqual(self.device.footer.send_button.text(), "执行重启")

    def test_target_preview_is_local_parsing_only(self):
        self.window.show()
        self.window.show_page("device")
        self.application.processEvents()
        with patch.object(
            system_net_targets, "get_ip", return_value=["模拟目标甲", "模拟目标乙"]
        ):
            self.state.set_value("target", "模拟范围")
        self.assertEqual(self.device.preview.rowCount(), 2)
        self.assertEqual(self.device.preview.item(1, 0).text(), "模拟目标乙")
        self.assertEqual(self.device.preview.item(1, 1).text(), "4705")

    def test_network_cards_keep_intrinsic_rows_when_resized(self):
        self.window.show()
        for width, height in ((960, 640), (1024, 768), (960, 640)):
            self.window.resize(width, height)
            for page in self.window.network_pages:
                self.window.show_page(page.objectName())
                self.application.processEvents()
                targets = page.targets
                # 目标输入区不能被中间内容卡片的伸缩空间压扁，否则标签与控件
                # 会在最小窗口和连续缩放时贴在一起。
                self.assertGreaterEqual(
                    targets.height(),
                    targets.sizeHint().height(),
                    page.objectName(),
                )
                self.assertGreaterEqual(
                    targets.target_input.height(),
                    targets.target_input.sizeHint().height(),
                    page.objectName(),
                )
                self.assertGreaterEqual(
                    targets.device_button.height(),
                    targets.device_button.sizeHint().height(),
                    page.objectName(),
                )
                self.assertLess(
                    page.target_card.geometry().bottom(),
                    page.content_card.geometry().top(),
                    page.objectName(),
                )
                self.assertLess(
                    page.content_card.geometry().bottom(),
                    page.footer_card.geometry().top(),
                    page.objectName(),
                )

    def test_footer_and_numeric_text_fit_at_minimum_size(self):
        self.window.resize(960, 640)
        self.window.show()
        self.application.processEvents()
        for page in self.window.task_pages:
            self.window.show_page(page.objectName())
            self.application.processEvents()
            # 组内页面在可滚动区域里，先滚到底部再检查底栏没有被窗口裁掉。
            scroll = self.window.pages["remote"].scroll
            scroll.verticalScrollBar().setValue(scroll.verticalScrollBar().maximum())
            self.application.processEvents()
            for button in [page.footer.send_button, page.footer.cancel_button]:
                if button.isHidden():
                    continue
                point = button.mapTo(self.window, button.rect().center())
                self.assertTrue(self.window.rect().contains(point))
        self.window.show_page("message")
        self.application.processEvents()
        for spin in [
            self.message.targets.port_input,
            self.message.targets.loop_input,
            self.message.targets.interval_input,
        ]:
            self.assertGreater(spin.lineEdit().width(), 30)
        self.message.targets.port_input.setValue(65535)
        self.message.targets.loop_input.setValue(10000)
        self.application.processEvents()
        self.assertGreater(self.message.targets.port_input.lineEdit().width(), 30)
        self.assertEqual(self.message.targets.port_input.lineEdit().text(), "65535")

    def test_target_and_device_picker_do_not_overlap_at_narrow_widths(self):
        self.window.show()
        self.window.show_page("message")
        for width in (1050, 960):
            self.window.resize(width, 640)
            QTest.qWait(300)
            self.application.processEvents()
            targets = self.message.targets
            self.assertLess(
                targets.target_input.geometry().right(),
                targets.device_button.geometry().left(),
                "窗口宽度 %d 时目标地址与选择设备按钮重叠" % width,
            )

    def test_invalid_target_does_not_start_worker(self):
        self.message.footer.send_button.click()
        self.assertIsNone(self.window.thread)
        self.assertTrue(self.message.targets.target_input.segments[-1].isError())
        self.assertIn("目标地址", self.message.footer.status.text())

    def test_long_command_passes_validation(self):
        # 命令正文随托管脚本下发，不走命令通道，长度不再受限。
        self.state.set_value("target", "192.168.1.10")
        self.command.editor.setPlainText("a" * 400)
        options = self.window._options_for_page("command")
        send_service.validate_options(options)
        self.assertEqual(len(options.command), 400)

    def test_file_page_selects_file_and_starts_transfer(self):
        page = self.window.pages["file"]
        self.assertEqual(page.objectName(), "file")
        self.assertEqual(page.targets.loop_input.isVisibleTo(page), False)
        source = self.temp_root / "报告.txt"
        source.write_text("测试文件", encoding="utf-8")
        page.set_file(source)
        self.state.set_value("target", "192.168.1.10")
        self.assertEqual(page.selected_items(), [(str(source.resolve()), "报告.txt")])

        def fake_transfer(
            target,
            port,
            path,
            listen_ip,
            timeout,
            cancel_event=None,
            report=None,
            items=None,
        ):
            report("目标正在下载文件：50%")
            report("目标正在下载文件：100%")
            return {
                "name": "报告.txt",
                "size": 8,
                "target": target,
                "listen_ip": listen_ip,
                "file_count": 1,
            }

        with (
            patch.object(system_net_targets, "get_ip", return_value=["模拟目标"]),
            patch.object(
                files_service_business, "transfer_file", side_effect=fake_transfer
            ) as transfer,
        ):
            self.window.start_file_transfer()
            self.wait_for(lambda: self.window.thread is None)
        transfer.assert_called_once()
        self.assertEqual(
            transfer.call_args.kwargs["items"], [(str(source.resolve()), "报告.txt")]
        )
        self.assertEqual(page.progress.value(), 100)
        self.assertIn("文件已传送到目标桌面", page.footer.status.text())
        self.assertEqual(self.window.logs.entries[-1].category, "文件传送")
        self.assertEqual(self.window.logs.entries[-1].level, logs_data.LogLevel.INFO)

    def test_file_transfer_confirmation_is_active_and_responsive(self):
        page = self.window.pages["file"]
        source = self.temp_root / "确认测试.txt"
        source.write_text("确认测试", encoding="utf-8")
        page.set_file(source)
        self.state.set_value("target", "192.168.1.10")
        dialogs = []

        def click_dialog(button_name):
            timer = QTimer(self.window)
            timer.setInterval(20)

            def attempt():
                modal = QApplication.activeModalWidget()
                dialog = modal or next(
                    (
                        widget
                        for widget in self.window.findChildren(QDialog)
                        if widget.isVisible()
                    ),
                    None,
                )
                if dialog is None:
                    return
                timer.stop()
                timer.deleteLater()
                dialogs.append(
                    (
                        dialog,
                        modal is dialog,
                        dialog.yesButton.text(),
                        dialog.cancelButton.text(),
                    )
                )
                QTest.mouseClick(getattr(dialog, button_name), Qt.LeftButton)

            timer.timeout.connect(attempt)
            timer.start()

        self.window.show()
        self.window.activateWindow()
        self.window.raise_()
        QTest.qWait(200)
        self.confirm_patcher.stop()
        try:
            with (
                patch.object(system_net_targets, "get_ip", return_value=["模拟目标"]),
                patch.object(
                    files_service_business,
                    "transfer_file",
                    return_value={
                        "name": source.name,
                        "size": source.stat().st_size,
                        "target": "模拟目标",
                        "listen_ip": "127.0.0.1",
                        "file_count": 1,
                    },
                ) as transfer,
            ):
                QTimer.singleShot(150, lambda: click_dialog("yesButton"))
                self.window.start_file_transfer()
                self.wait_for(lambda: self.window.thread is None)
            transfer.assert_called_once()
            with (
                patch.object(system_net_targets, "get_ip", return_value=["模拟目标"]),
                patch.object(
                    files_service_business, "transfer_file"
                ) as cancelled_transfer,
            ):
                QTimer.singleShot(150, lambda: click_dialog("cancelButton"))
                self.window.start_file_transfer()
                self.assertIsNone(self.window.thread)
            cancelled_transfer.assert_not_called()
        finally:
            self.confirm_patcher.start()
        self.assertEqual(len(dialogs), 2)
        for dialog, active, yes_text, cancel_text in dialogs:
            self.assertIsNotNone(dialog)
            self.assertTrue(active)
            self.assertEqual(yes_text, "确认执行")
            self.assertEqual(cancel_text, "取消")
        self.assertIn("文件已传送到目标桌面", page.footer.status.text())

    def test_file_page_shows_tree_with_checkboxes_and_select_all(self):
        page = self.window.pages["file"]
        folder = self.temp_root / "课件"
        (folder / "第二章").mkdir(parents=True)
        (folder / "说明.txt").write_text("说明", encoding="utf-8")
        (folder / "第二章" / "示例.docx").write_text("示例", encoding="utf-8")
        single = self.temp_root / "通知.txt"
        single.write_text("通知", encoding="utf-8")
        page.add_paths([folder, single])
        self.assertEqual(len(page.items), 3)
        self.assertEqual(page.tree.topLevelItemCount(), 2)
        self.assertEqual(
            page.selected_items(),
            [
                (
                    str((folder / "第二章" / "示例.docx").resolve()),
                    "课件/第二章/示例.docx",
                ),
                (str((folder / "说明.txt").resolve()), "课件/说明.txt"),
                (str(single.resolve()), "通知.txt"),
            ],
        )
        self.assertEqual(page.select_all_checkbox.checkState(), Qt.Checked)
        self.assertTrue(page.footer.send_button.isEnabled())
        self.assertTrue(page.delete_button.isEnabled())
        self.assertIn("3 个文件", page.count_label.text())
        self.assertEqual(page.tree.columnCount(), 3)
        self.assertEqual(FileTreeHeader.CHECKBOX_SIZE, 16)
        self.assertEqual(CompactHeaderCheckBox.INDICATOR_SIZE, 16)
        self.assertEqual(CompactTreeItemDelegate.CHECKBOX_SIZE, 16)
        self.assertEqual(page.tree.headerItem().text(0), "名称")
        self.assertEqual(page.select_all_checkbox.size().width(), 16)
        self.assertEqual(page.select_all_checkbox.size().height(), 16)
        self.assertEqual(
            page.select_all_checkbox.objectName(), "fileTreeSelectAllCheckbox"
        )
        self.assertIs(page.info_button.parent(), page.content_card)
        self.assertEqual(
            page.info_button.toolTip(),
            "可添加多个文件或文件夹；选中后发送到目标电脑，并保留文件夹结构。",
        )
        self.assertEqual(page.info_button.size().width(), 28)
        self.assertEqual(page.info_button.size().height(), 28)
        self.assertTrue(
            all(
                Qt.CheckState(item.data(0, Qt.CheckStateRole)) == Qt.Checked
                and item.icon(0).isNull()
                for item in page._file_items()
            )
        )

        page.select_all_checkbox.click()
        self.assertEqual(page.selected_items(), [])
        self.assertFalse(page.footer.send_button.isEnabled())
        self.assertFalse(page.delete_button.isEnabled())
        self.assertEqual(page.delete_button.toolTip(), "删除选中文件")

        page.select_all_checkbox.click()
        self.assertEqual(len(page.selected_items()), 3)

        folder_item = page.tree.topLevelItem(0)
        self.assertEqual(folder_item.text(0), "课件")
        folder_item.setCheckState(0, Qt.Unchecked)
        self.assertEqual(page.selected_items(), [(str(single.resolve()), "通知.txt")])
        self.assertEqual(page.select_all_checkbox.checkState(), Qt.PartiallyChecked)
        self.assertIsNone(folder_item.data(0, Qt.CheckStateRole))
        self.assertFalse(folder_item.icon(0).isNull())
        folder_item.setCheckState(0, Qt.Checked)
        self.assertEqual(len(page.selected_items()), 3)
        self.assertEqual(page.select_all_checkbox.checkState(), Qt.Checked)

    def test_page_info_buttons_show_fluent_tooltip_on_hover(self):
        for key in ("file", "aliases"):
            self.window.show_page(key)
            self.window.show()
            QTest.qWait(80)
            button = self.window.pages[key].info_button
            # 悬停提示要等计时器，期间真实光标事件可能把 Enter 状态冲掉；
            # 让按钮不参与真实命中测试，只接受下面直接投递的合成事件。
            button.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            self.hover(button, button.rect().center())
            QTest.qWait(400)
            visible_tips = [
                widget
                for widget in QApplication.topLevelWidgets()
                if isinstance(widget, ToolTip) and widget.isVisible()
            ]
            self.assertTrue(
                any(tip.text() == button.toolTip() for tip in visible_tips), key
            )
            self.leave(button)

    def test_info_button_text_is_user_facing_and_compact(self):
        self.window.show()
        self.window.show_page("settings")
        self.application.processEvents()
        buttons = self.window.findChildren(components.ToolButton, "pageInfoButton")
        self.assertGreaterEqual(len(buttons), 7)
        for button in buttons:
            text = button.toolTip()
            self.assertNotRegex(text, r"(?i)\b(arp|dll|curl|jiyutrainer|data)\b")
            if len(text) > 50:
                self.assertIn("\n", text)

    def test_info_buttons_align_to_right_edge(self):
        self.window.show()

        def assert_flush_right(button, container, label):
            # 信息按钮必须贴住所在标题行或卡片内容区的最右端，而不是紧跟标题。
            self.assertLessEqual(
                abs((button.geometry().right() + 1) - container), 1, label
            )

        # 卡片标题行：card_heading 把 ⓘ 放在 addStretch() 之后。
        self.window.show_page("settings")
        self.application.processEvents()
        settings_page = self.window.pages["settings"]
        for button in settings_page.findChildren(
            components.ToolButton, "pageInfoButton"
        ):
            parent = button.parentWidget()
            self.assertIsNotNone(parent)
            self.assertGreater(parent.width(), button.width())
            assert_flush_right(button, parent.width(), "settings card")
        self.window.show_page("scan")
        self.application.processEvents()
        scan_card = self.window.pages["scan"].range_card
        scan_info = scan_card.findChild(components.ToolButton, "pageInfoButton")
        self.assertIsNotNone(scan_info)
        scan_holder = scan_info.parentWidget()
        assert_flush_right(scan_info, scan_holder.width(), "scan card")

        # 文件传送：ⓘ 在工具按钮之后、贴住卡片内容区右端。
        self.window.show_page("file")
        self.application.processEvents()
        file_page = self.window.pages["file"]
        self.assertGreater(
            file_page.info_button.geometry().left(),
            file_page.choose_folder_button.geometry().left(),
        )
        assert_flush_right(
            file_page.info_button,
            file_page.content_card.body.contentsRect().right() + 1,
            "file card",
        )

        # 课堂防护：状态文字之后的最右端。
        self.window.show_page("classroomguard")
        self.application.processEvents()
        guard_page = self.window.pages["classroomguard"]
        guard_info = guard_page.findChild(components.ToolButton, "pageInfoButton")
        self.assertIsNotNone(guard_info)
        self.assertGreater(
            guard_info.geometry().left(), guard_page.guard_status.geometry().left()
        )
        guard_card = guard_info.parentWidget()
        assert_flush_right(
            guard_info,
            guard_card.body.contentsRect().right() + 1,
            "classroom guard card",
        )

        # 设备备注：页标题右侧操作区里的 ⓘ 同样贴右。
        self.window.show_page("aliases")
        self.application.processEvents()
        alias_page = self.window.pages["aliases"]
        alias_parent = alias_page.info_button.parentWidget()
        assert_flush_right(
            alias_page.info_button, alias_parent.width(), "aliases heading"
        )

    def test_file_tree_toggles_icon_and_checkbox_on_hover(self):
        page = self.window.pages["file"]
        path = self.temp_root / "hover.txt"
        path.write_text("hover", encoding="utf-8")
        folder = self.temp_root / "hover-folder"
        folder.mkdir()
        (folder / "nested.txt").write_text("nested", encoding="utf-8")
        page.add_paths([path, folder])
        item = next(
            item
            for item in page._file_items()
            if item.data(0, Qt.UserRole)[1] == "hover.txt"
        )
        item.setCheckState(0, Qt.Unchecked)
        self.assertIsNone(item.data(0, Qt.CheckStateRole))
        self.assertFalse(item.icon(0).isNull())

        folder_item = next(
            item
            for item in page._all_visible_items()
            if item.data(0, Qt.UserRole) == ("dir", "hover-folder")
        )
        folder_item.setCheckState(0, Qt.Unchecked)
        self.assertIsNone(folder_item.data(0, Qt.CheckStateRole))
        self.assertFalse(folder_item.icon(0).isNull())

        self.window.show_page("file")
        self.window.show()
        QTest.qWait(200)
        # 先滚到条目再取位置：窗口刚显示时条目可能还没完成布局，
        # visualItemRect 为空会让悬停落到别的行，断言随之失真。
        page.tree.scrollToItem(item)
        QTest.qWait(20)
        rect = page.tree.visualItemRect(item)
        self.assertTrue(rect.isValid() and not rect.isEmpty(), rect)
        hover_pos = QPoint(rect.x() + 32, rect.center().y())
        self.assertTrue(page.tree.viewport().rect().contains(hover_pos), hover_pos)
        self.hover(page.tree.viewport(), hover_pos, wait=0)
        self.assertIs(page._hovered_item, item)
        self.assertEqual(item.checkState(0), Qt.Unchecked)
        self.assertEqual(item.data(0, Qt.CheckStateRole), Qt.Unchecked.value)
        self.assertTrue(item.icon(0).isNull())

        checkbox_pos = QPoint(rect.x() + 32, rect.center().y())
        QTest.mouseClick(page.tree.viewport(), Qt.LeftButton, pos=checkbox_pos)
        QTest.qWait(150)
        self.assertEqual(item.checkState(0), Qt.Checked)
        self.leave(page.tree.viewport(), wait=0)
        self.assertEqual(item.data(0, Qt.CheckStateRole), Qt.Checked.value)
        self.assertTrue(item.icon(0).isNull())

        item.setCheckState(0, Qt.Unchecked)
        self.leave(page.tree.viewport(), wait=0)
        self.assertIsNone(item.data(0, Qt.CheckStateRole))
        self.assertFalse(item.icon(0).isNull())

        page.tree.scrollToItem(folder_item)
        QTest.qWait(20)
        folder_rect = page.tree.visualItemRect(folder_item)
        self.assertTrue(
            folder_rect.isValid() and not folder_rect.isEmpty(), folder_rect
        )
        folder_pos = QPoint(folder_rect.x() + 32, folder_rect.center().y())
        self.assertTrue(page.tree.viewport().rect().contains(folder_pos), folder_pos)
        self.hover(page.tree.viewport(), folder_pos, wait=0)
        self.assertIs(page._hovered_item, folder_item)
        self.assertEqual(folder_item.data(0, Qt.CheckStateRole), Qt.Unchecked.value)
        self.assertTrue(folder_item.icon(0).isNull())
        self.leave(page.tree.viewport(), wait=0)
        self.assertIsNone(folder_item.data(0, Qt.CheckStateRole))
        self.assertFalse(folder_item.icon(0).isNull())

        folder_item.setCheckState(0, Qt.Checked)
        self.leave(page.tree.viewport())
        self.assertEqual(folder_item.checkState(0), Qt.Checked)
        self.assertEqual(folder_item.data(0, Qt.CheckStateRole), Qt.Checked.value)
        self.assertTrue(folder_item.icon(0).isNull())

    def test_file_page_deletes_selected_tree_items_only(self):
        page = self.window.pages["file"]
        folder = self.temp_root / "素材"
        folder.mkdir()
        (folder / "a.bin").write_bytes(b"a")
        (folder / "b.bin").write_bytes(b"b")
        single = self.temp_root / "保留.txt"
        single.write_text("保留", encoding="utf-8")
        page.add_paths([folder, single])
        folder_item = page.tree.topLevelItem(0)
        folder_item.setCheckState(0, Qt.Unchecked)
        for index in range(page.tree.topLevelItemCount()):
            item = page.tree.topLevelItem(index)
            if item.text(0) == "保留.txt":
                item.setCheckState(0, Qt.Checked)
        removed = page.remove_selected()
        self.assertEqual([relative for _, relative, _ in removed], ["保留.txt"])
        self.assertEqual(
            [relative for _, relative, _ in page.items], ["素材/a.bin", "素材/b.bin"]
        )
        self.assertTrue((single).exists())
        self.assertTrue(page.has_files())

        page.select_all_checkbox.click()
        removed = page.remove_selected()
        self.assertEqual(len(removed), 2)
        self.assertFalse(page.has_files())
        self.assertFalse(page.tree.isVisibleTo(page))
        self.assertFalse(page.footer.send_button.isEnabled())

    def test_file_transfer_sends_only_checked_files(self):
        page = self.window.pages["file"]
        folder = self.temp_root / "选中测试"
        folder.mkdir()
        (folder / "a.txt").write_text("a", encoding="utf-8")
        (folder / "b.txt").write_text("bb", encoding="utf-8")
        page.add_paths([folder])
        folder_item = page.tree.topLevelItem(0)
        for index in range(folder_item.childCount()):
            child = folder_item.child(index)
            child.setCheckState(
                0, Qt.Checked if child.text(0) == "b.txt" else Qt.Unchecked
            )
        self.state.set_value("target", "192.168.1.10")
        captured = {}

        def fake_transfer(
            target,
            port,
            path,
            listen_ip,
            timeout,
            cancel_event=None,
            report=None,
            items=None,
        ):
            captured["items"] = items
            return {
                "name": "1 个文件",
                "size": 2,
                "target": target,
                "listen_ip": listen_ip,
                "file_count": 1,
            }

        with (
            patch.object(system_net_targets, "get_ip", return_value=["模拟目标"]),
            patch.object(
                files_service_business, "transfer_file", side_effect=fake_transfer
            ) as transfer,
        ):
            self.window.start_file_transfer()
            self.wait_for(lambda: self.window.thread is None)
        transfer.assert_called_once()
        self.assertEqual(
            captured["items"], [(str((folder / "b.txt").resolve()), "选中测试/b.txt")]
        )
        self.assertIn("1 个文件", page.footer.status.text())

    def test_file_transfer_requires_checked_tree_items(self):
        page = self.window.pages["file"]
        self.window.start_file_transfer()
        self.assertIsNone(self.window.thread)
        self.assertIn("请先选择要传送的文件", page.footer.status.text())
        source = self.temp_root / "未勾选.txt"
        source.write_text("未勾选", encoding="utf-8")
        page.set_file(source)
        page.select_all_checkbox.click()
        self.window.start_file_transfer()
        self.assertIsNone(self.window.thread)
        self.assertIn("请勾选要传送的文件或文件夹", page.footer.status.text())

    def test_file_page_requires_file_and_accepts_target_range(self):
        page = self.window.pages["file"]
        self.window.start_file_transfer()
        self.assertIsNone(self.window.thread)
        self.assertIn("请先选择要传送的文件", page.footer.status.text())
        source = self.temp_root / "报告.txt"
        source.write_text("测试文件", encoding="utf-8")
        page.set_file(source)
        self.state.set_value("target", "192.168.1.1-2")

        requested = []

        def fake_transfer(
            target,
            port,
            path,
            listen_ip,
            timeout,
            cancel_event=None,
            report=None,
            items=None,
        ):
            requested.append(target)
            report("目标 1/2（192.168.1.1）正在下载文件：100%")
            return {
                "name": source.name,
                "size": source.stat().st_size,
                "target": target,
                "targets": ["192.168.1.1", "192.168.1.2"],
                "transferred": ["192.168.1.1", "192.168.1.2"],
                "listen_ip": "127.0.0.1",
                "port": None,
                "file_count": 1,
            }

        with patch.object(
            files_service_business, "transfer_file", side_effect=fake_transfer
        ) as transfer:
            self.window.start_file_transfer()
            self.wait_for(lambda: self.window.thread is None)
        transfer.assert_called_once()
        self.assertEqual(requested, ["192.168.1.1-2"])
        self.assertIn("2 个目标桌面", page.footer.status.text())
        self.assertEqual(page.progress.value(), 100)
        self.assertEqual(self.window.logs.entries[-1].level, logs_data.LogLevel.INFO)

    def test_worker_completes_and_reenables_controls(self):
        self.state.set_value("target", "192.168.1.10")
        self.message.editor.setPlainText("测试通知")

        def fake_send(options, report):
            report("模拟发送完成")
            return system_net_data.SendOutcome(
                sent=2,
                deliveries=(
                    system_net_data.Delivery(
                        "模拟目标", 2, system_net_data.DeliveryState.DELIVERED
                    ),
                ),
            )

        with (
            patch.object(system_net_targets, "get_ip", return_value=["模拟目标"]),
            patch.object(
                send_service, "execute_send_report", side_effect=fake_send
            ) as runner,
        ):
            self.message.footer.send_button.click()
            self.assertTrue(self.command.footer.send_button.isEnabled())
            self.assertIn("可继续加入队列", self.command.footer.status.text())
            self.wait_for(lambda: self.window.thread is None)
            runner.assert_called_once()
            self.assertEqual(runner.call_args.args[0].command, "")
        self.assertTrue(self.message.footer.send_button.isEnabled())
        self.assertFalse(self.message.footer.cancel_button.isEnabled())
        self.assertIn("已发送 2 个报文", self.message.footer.status.text())
        self.assertEqual(self.window.logs.entries[-1].level, logs_data.LogLevel.INFO)

    def test_worker_reports_failed_targets(self):
        self.state.set_value("target", "192.168.1.10")
        self.message.editor.setPlainText("测试通知")

        def fake_send(options, report):
            return system_net_data.SendOutcome(
                sent=1,
                deliveries=(
                    system_net_data.Delivery(
                        "192.168.1.10",
                        1,
                        system_net_data.DeliveryState.REJECTED,
                        "端口未响应",
                    ),
                ),
            )

        with (
            patch.object(system_net_targets, "get_ip", return_value=["模拟目标"]),
            patch.object(send_service, "execute_send_report", side_effect=fake_send),
        ):
            self.message.footer.send_button.click()
            self.wait_for(lambda: self.window.thread is None)
        self.assertIn("失败 1 台", self.message.footer.status.text())
        self.assertEqual(self.window.logs.entries[-1].level, logs_data.LogLevel.WARNING)
        self.assertEqual(self.notify.call_args.args[0], "部分目标失败")

    def test_remote_requests_are_queued_while_task_runs(self):
        self.state.set_value("target", "192.168.1.10")
        self.message.editor.setPlainText("第一条")
        started = Event()
        release = Event()
        calls = []

        def fake_send(options, report):
            calls.append(options.message)
            if len(calls) == 1:
                started.set()
                release.wait(5)
            return system_net_data.SendOutcome(
                sent=1,
                deliveries=(
                    system_net_data.Delivery(
                        "模拟目标", 1, system_net_data.DeliveryState.DELIVERED
                    ),
                ),
            )

        with (
            patch.object(system_net_targets, "get_ip", return_value=["模拟目标"]),
            patch.object(send_service, "execute_send_report", side_effect=fake_send),
        ):
            self.window.start_send("message")
            self.assertTrue(started.wait(2))
            self.message.editor.setPlainText("第二条")
            self.assertTrue(self.message.footer.send_button.isEnabled())
            self.window.start_send("message")
            self.assertEqual(len(self.window._task_queue), 1)
            self.assertIn("已加入队列", self.message.footer.status.text())
            release.set()
            self.wait_for(
                lambda: (
                    self.window.thread is None
                    and not self.window._task_queue
                    and len(calls) == 2
                )
            )
        self.assertEqual(calls, ["第一条", "第二条"])

    def test_cancel_also_drops_queued_remote_requests(self):
        self.state.set_value("target", "192.168.1.10")
        self.message.editor.setPlainText("第一条")
        started = Event()
        release = Event()
        calls = []
        cancel_events = []

        def fake_send(options, report):
            calls.append(options.message)
            cancel_events.append(options.cancel_event)
            started.set()
            release.wait(5)
            return system_net_data.SendOutcome(
                sent=1,
                deliveries=(
                    system_net_data.Delivery(
                        "模拟目标", 1, system_net_data.DeliveryState.DELIVERED
                    ),
                ),
            )

        with (
            patch.object(system_net_targets, "get_ip", return_value=["模拟目标"]),
            patch.object(send_service, "execute_send_report", side_effect=fake_send),
        ):
            self.window.start_send("message")
            self.assertTrue(started.wait(2))
            self.message.editor.setPlainText("第二条")
            self.window.start_send("message")
            self.assertEqual(len(self.window._task_queue), 1)
            self.window.cancel_task()
            self.assertTrue(cancel_events[0].is_set())
            self.assertEqual(self.window._task_queue, [])
            release.set()
            self.wait_for(lambda: self.window.thread is None)
        self.assertEqual(calls, ["第一条"])

    def test_worker_failure_is_reported_and_logged(self):
        self.state.set_value("target", "192.168.1.10")
        self.command.editor.setPlainText("whoami")
        with (
            patch.object(system_net_targets, "get_ip", return_value=["模拟目标"]),
            patch.object(
                send_service, "execute_send_report", side_effect=OSError("模拟错误")
            ),
        ):
            self.window.start_send("command")
            self.wait_for(lambda: self.window.thread is None)
        self.assertIn("模拟错误", self.command.footer.status.text())
        self.assertEqual(self.window.logs.entries[-1].category, "远程命令")
        self.assertEqual(self.window.logs.entries[-1].level, logs_data.LogLevel.ERROR)
        self.assertIn("OSError", self.window.logs.entries[-1].details)
        self.assertTrue(self.command.footer.send_button.isEnabled())

    def test_device_action_can_be_cancelled_in_confirmation(self):
        self.state.set_value("target", "192.168.1.10")
        self.confirm.return_value = False
        with patch.object(system_net_targets, "get_ip", return_value=["模拟目标"]):
            self.window.start_send("device")
        self.assertIsNone(self.window.thread)
        self.confirm.assert_called_once()

    def test_log_search_filter_export_and_clear(self):
        store = self.window.logs
        store.clear()
        store.add("文本消息", "第一条记录")
        store.add("远程命令", "第二条记录", "错误")
        page = self.window.pages["logs"]
        page.search.setText("第二条")
        # 输入框带延迟筛选，测试里直接触发一次即时筛选。
        page.apply_filter()
        self.assertTrue(page.table.isRowHidden(0))
        self.assertFalse(page.table.isRowHidden(1))
        page.table.item(1, 0).setCheckState(Qt.Checked)
        self.assertEqual(len(page.export_text().splitlines()), 1)
        page.category.setCurrentIndex(2)
        self.assertTrue(page.table.isRowHidden(1))
        store.clear()
        self.assertEqual(page.table.rowCount(), 0)

    def test_header_select_all_checkbox_draws_inside_its_box(self):
        """表头全选框固定成方框后，indicator 仍要完整落在框内。"""
        self.window.show_page("logs")
        QTest.qWait(120)
        logs = self.window.pages["logs"]
        self.window.show_page("file")
        QTest.qWait(120)
        files = self.window.pages["file"]
        for page, expected in ((logs, 18), (files, 16)):
            box = page.select_all_checkbox
            option = QStyleOptionButton()
            option.initFrom(box)
            rect = box.style().subElementRect(QStyle.SE_CheckBoxIndicator, option, box)
            self.assertEqual(box.width(), expected)
            self.assertEqual(box.sizeHint().toTuple(), (expected, expected))
            self.assertGreaterEqual(rect.left(), 0)
            self.assertGreaterEqual(rect.top(), 0)
            self.assertLessEqual(rect.right(), box.width() - 1)
            self.assertLessEqual(rect.bottom(), box.height() - 1)

    def test_log_page_controls_are_visible_at_minimum_size(self):
        self.window.resize(960, 640)
        self.window.show()
        QTest.qWait(120)
        page = self.window.pages["logs"]
        self.window.show_page("logs")
        QTest.qWait(120)
        for button in (
            page.select_all_checkbox,
            page.export_button,
            page.delete_button,
            page.level_filter,
        ):
            self.assertTrue(button.isVisible(), button.objectName() or button.text())
        self.assertIs(
            page.select_all_checkbox.parentWidget(),
            page.table.horizontalHeader().viewport(),
        )
        self.assertFalse(hasattr(page, "select_all_button"))
        self.assertFalse(hasattr(page, "runtime_level"))
        self.assertGreaterEqual(page.table.columnWidth(1), 180)
        self.assertGreaterEqual(page.table.columnWidth(2), 100)
        self.window.show_page("settings")
        QTest.qWait(120)
        settings = self.window.pages["settings"]
        # 正常版本可以调低到 INFO，DEBUG 不在可选集合里。
        self.assertTrue(settings.log_level_box.isEnabled())
        self.assertEqual(
            [
                settings.log_level_box.itemText(index)
                for index in range(settings.log_level_box.count())
            ],
            ["INFO", "WARNING", "ERROR"],
        )

    def test_uncaught_exception_is_written_to_runtime_log(self):
        previous_stderr = sys.stderr
        previous_hooks = (sys.excepthook, threading.excepthook, sys.unraisablehook)
        sys.stderr = io.StringIO()
        startup.install_exception_logging(self.window.logs)
        try:
            try:
                raise RuntimeError("模拟未捕获异常")
            except RuntimeError:
                exception_type, exception, tb = sys.exc_info()
                sys.excepthook(exception_type, exception, tb)
        finally:
            sys.excepthook, threading.excepthook, sys.unraisablehook = previous_hooks
            sys.stderr = previous_stderr
        entry = self.window.logs.entries[-1]
        self.assertEqual(entry.level, logs_data.LogLevel.ERROR)
        self.assertIn("模拟未捕获异常", entry.message)
        self.assertIn("RuntimeError", entry.details)

    def test_log_level_filter_selection_and_selected_export(self):
        store = self.window.logs
        store.clear()
        store.debug("应用", "调试记录")
        store.info("文本消息", "普通记录")
        store.warning("远程命令", "警告记录")
        store.error("设备操作", "错误记录")
        page = self.window.pages["logs"]
        self.assertEqual(page.table.rowCount(), 3)
        self.assertFalse(page.select_all_checkbox.isChecked())
        self.assertFalse(page.export_button.isEnabled())
        self.assertFalse(page.delete_button.isEnabled())
        self.assertEqual(page.export_button.toolTip(), "导出选中日志")
        self.assertEqual(page.delete_button.toolTip(), "删除选中日志")
        # 只认文案不认序号：可选等级随构建变体变化，序号会跟着漂。
        page.level_filter.setCurrentIndex(page.level_filter.findText("WARNING"))
        self.assertTrue(page.table.isRowHidden(0))
        self.assertFalse(page.table.isRowHidden(1))
        self.assertTrue(page.table.isRowHidden(2))
        page.level_filter.setCurrentIndex(0)
        page.search.clear()
        self.assertEqual(page.selected_uids(), [])
        page.select_all_checkbox.click()
        self.assertTrue(page.select_all_checkbox.isChecked())
        self.assertEqual(len(page.selected_entries()), 3)
        self.assertTrue(page.export_button.isEnabled())
        self.assertTrue(page.delete_button.isEnabled())
        page.table.item(2, 0).setCheckState(Qt.Unchecked)
        self.assertFalse(page.select_all_checkbox.isChecked())
        self.assertEqual(len(page.selected_entries()), 2)
        exported = page.export_text(page.selected_entries())
        self.assertIn("普通记录", exported)
        self.assertIn("警告记录", exported)
        self.assertNotIn("错误记录", exported)
        page.select_all_checkbox.click()
        self.assertTrue(page.select_all_checkbox.isChecked())
        page.select_all_checkbox.click()
        self.assertFalse(page.select_all_checkbox.isChecked())
        self.assertEqual(page.selected_uids(), [])
        self.assertFalse(page.export_button.isEnabled())
        self.assertFalse(page.delete_button.isEnabled())

    def test_select_all_off_clears_rows_hidden_by_filter(self):
        store = self.window.logs
        store.clear()
        store.info("文本消息", "消息记录")
        store.error("远程命令", "命令记录")
        page = self.window.pages["logs"]
        page.category.setCurrentIndex(2)
        page.select_all_checkbox.click()
        self.assertEqual(len(page.selected_entries()), 1)
        page.category.setCurrentIndex(0)
        page.select_all_checkbox.click()
        self.assertEqual(len(page.selected_entries()), 2)
        page.select_all_checkbox.click()
        self.assertEqual(page.selected_uids(), [])

    def test_log_level_options_follow_build_variant(self):
        # 正常版本不提供 DEBUG，默认 INFO；用例为了验证等级过滤会独立指定等级。
        self.assertEqual(levels.MINIMUM_LEVEL, "INFO")
        self.assertEqual(
            [str(level) for level in logs_data.LOG_LEVELS], ["INFO", "WARNING", "ERROR"]
        )
        self.assertFalse(levels.allows("DEBUG"))
        self.assertTrue(levels.allows("INFO"))
        self.assertTrue(levels.allows("WARNING"))
        store = log_store.LogStore(minimum_level="WARNING")
        self.assertIsNone(store.info("应用", "被过滤"))
        self.assertIsNotNone(store.warning("应用", "保留警告"))
        store.set_level("DEBUG")
        # 正常版本里 DEBUG 不在可选集合内，请求按最低可选等级处理。
        self.assertEqual(store.minimum_level, logs_data.LogLevel.INFO)
        store.set_level("ERROR")
        self.assertEqual(store.minimum_level, logs_data.LogLevel.ERROR)

    def test_cancelled_file_selection_is_logged(self):
        store = self.window.logs
        store.clear()
        with patch.object(
            files_service.QFileDialog, "getOpenFileNames", return_value=("", "")
        ):
            self.window.choose_transfer_files()
        self.assertEqual(store.entries[-1].category, "文件传送")
        self.assertEqual(store.entries[-1].level, logs_data.LogLevel.INFO)
        self.assertEqual(store.entries[-1].message, "用户取消了文件选择")

    def test_background_worker_records_debug_trace(self):
        store = self.window.logs
        store.clear()
        store._minimum_level = logs_data.LogLevel.DEBUG
        try:
            worker = TaskWorker(lambda report=None: 42, logs=store, category="本机信息")
            worker.run()
        finally:
            store._minimum_level = logs_data.LogLevel.INFO
        messages = [entry.message for entry in store.entries]
        self.assertIn("后台任务开始执行", messages)
        self.assertIn("后台任务执行完成", messages)
        self.assertTrue(all(entry.category == "本机信息" for entry in store.entries))

    def test_device_alias_actions_are_logged(self):
        store = self.window.logs
        page = self.window.pages["aliases"]
        store.clear()
        page.name_input.setText("日志备注")
        for index, segment in enumerate(("192", "168", "1", "20")):
            page.address_input.segments[index].setText(segment)
        page.save_button.click()
        self.assertEqual(store.entries[-1].level, logs_data.LogLevel.INFO)
        self.assertEqual(store.entries[-1].message, "已添加备注「日志备注」")
        page.table.setCurrentCell(0, 0)
        with patch.object(gui_service.FluentDialog, "exec", return_value=1):
            page.delete_button.click()
        self.assertEqual(store.entries[-1].level, logs_data.LogLevel.INFO)
        self.assertEqual(store.entries[-1].message, "已删除备注「日志备注」")

    def test_delete_selected_logs_removes_rows_and_rewrites_file(self):
        store = self.window.logs
        store.clear()
        first = store.info("应用", "保留记录")
        removed = store.error("应用", "删除记录")
        log_path = store.log_path
        page = self.window.pages["logs"]
        row = page._row_by_uid[removed.uid]
        page.table.item(row, 0).setCheckState(Qt.Checked)
        self.window.delete_selected_logs([removed.uid])
        remaining_uids = [entry.uid for entry in store.entries]
        self.assertIn(first.uid, remaining_uids)
        self.assertNotIn(removed.uid, remaining_uids)
        text = log_path.read_text(encoding="utf-8")
        self.assertIn("保留记录", text)
        self.assertNotIn('"message":"删除记录"', text)

    def test_legacy_json_log_is_read_without_rewriting_on_new_write(self):
        with TemporaryDirectory() as directory:
            log_path = Path(directory) / "Runtime.log"
            legacy = {
                "time": "2026-01-02 03:04:05",
                "category": "应用",
                "level": "警告",
                "message": "旧格式记录",
            }
            log_path.write_text(
                json.dumps(legacy, ensure_ascii=False) + "\n", encoding="utf-8"
            )
            legacy_before = log_path.read_bytes()
            store = log_store.LogStore(log_directory=log_path.parent)
            try:
                legacy_entry = next(
                    entry for entry in store.entries if entry.message == "旧格式记录"
                )
                self.assertEqual(legacy_entry.level, logs_data.LogLevel.WARNING)
                store.info("应用", "新格式记录")
                text = store.log_path.read_text(encoding="utf-8")
                self.assertIn('"level":"INFO"', text)
                self.assertIn('"message":"新格式记录"', text)
                self.assertEqual(log_path.read_bytes(), legacy_before)
                store.close()
                reloaded = log_store.LogStore(log_directory=log_path.parent)
                try:
                    reloaded_legacy = next(
                        entry
                        for entry in reloaded.entries
                        if entry.message == "旧格式记录"
                    )
                    self.assertEqual(reloaded_legacy.level, logs_data.LogLevel.WARNING)
                finally:
                    reloaded.close()
            finally:
                store.close()

    def test_log_writer_reuses_pid_path_and_flushes_each_event(self):
        with TemporaryDirectory() as directory:
            store = log_store.LogStore(log_directory=Path(directory))
            try:
                log_path = store.log_path
                store.info("应用", "第一行")
                self.assertTrue(log_path.exists())
                store.info("应用", "第二行")
                self.assertEqual(store.log_path, log_path)
                text = log_path.read_text(encoding="utf-8")
                self.assertIn('"message":"第一行"', text)
                self.assertIn('"message":"第二行"', text)
            finally:
                store.close()
            self.assertIsNone(store.writer)

    def test_log_page_coalesces_scroll_requests_into_one(self):
        store = self.window.logs
        store.clear()
        page = self.window.pages["logs"]
        page._scroll_timer.stop()
        with patch.object(page.table, "scrollToBottom") as scroll:
            for index in range(30):
                store.info("应用", "滚动记录 %d" % index)
            # 定时器未触发前不会逐条滚动，一批追加只滚一次。
            self.assertEqual(scroll.call_count, 0)
            self.assertTrue(page._scroll_timer.isActive())
            self.application.processEvents()
            self.assertLessEqual(scroll.call_count, 1)

    def test_about_page_reuses_application_icon(self):
        about = self.show_about_page()
        pixmaps = [
            label.pixmap()
            for label in about.findChildren(QLabel)
            if not label.pixmap().isNull()
        ]
        self.assertTrue(pixmaps)
        ratio = about.devicePixelRatioF()
        expected = QApplication.windowIcon().pixmap(QSize(72, 72), ratio)
        self.assertEqual(pixmaps[0].toImage(), expected.toImage())
        self.assertAlmostEqual(pixmaps[0].devicePixelRatio(), ratio, places=2)

    def test_settings_show_close_behavior_above_log_level(self):
        self.window.show_page("settings")
        self.window.show()
        self.application.processEvents()
        settings_page = self.window.pages["settings"]
        self.assertFalse(hasattr(settings_page, "reset_button"))
        self.assertFalse(settings_page.findChildren(components.SectionCard))
        self.assertFalse(settings_page.findChildren(SettingCardGroup))
        groups = (
            settings_page.theme_group,
            settings_page.behavior_group,
            settings_page.hotkey_group,
            settings_page.advanced_group,
            settings_page.debug_group,
            settings_page.data_group,
        )
        self.assertEqual(
            [group.objectName() for group in groups],
            [
                "settingsThemeGroup",
                "settingsBehaviorGroup",
                "settingsHotkeyGroup",
                "settingsAdvancedGroup",
                "settingsDebugGroup",
                "settingsDataGroup",
            ],
        )
        self.assertEqual(
            [group.titleLabel.text() for group in groups],
            ["界面主题", "程序配置", "快捷键", "高级配置", "调试", "本地数据"],
        )
        for index, group in enumerate(groups):
            self.assertIsInstance(group, SettingsSection)
            self.assertEqual(
                group.layout().contentsMargins().top(),
                30 if index == 0 else 22,
                group.objectName(),
            )
            self.assertEqual(group.title_row.height(), 28)
            self.assertEqual(group.card_layout.spacing(), 4)
            self.assertEqual(group.titleLabel.font().pixelSize(), 17)
            self.assertEqual(group.titleLabel.height(), 24)
            self.assertEqual(int(group.titleLabel.font().weight()), 600)
            self.assertIn(
                theme.TEXT_FILL_COLORS["primary"][0].lower(),
                group.titleLabel.styleSheet().lower(),
            )
        theme_cards = (
            settings_page.theme_card,
            settings_page.material_card,
            settings_page.accent_card,
        )
        self.assertEqual(
            [card.titleLabel.text() for card in theme_cards],
            ["颜色模式", "窗口材质", "主题色"],
        )
        for card in theme_cards:
            self.assertIsInstance(card, ComboBoxSettingCard)
            self.assertEqual(card.borderRadius, theme.CONTROL_CORNER_RADIUS)
        self.assertEqual(
            [
                settings_page.close_card.titleLabel.text(),
                settings_page.log_card.titleLabel.text(),
            ],
            ["关闭时最小化到托盘", "运行日志等级"],
        )
        self.assertIsInstance(settings_page.close_card, SwitchSettingCard)
        self.assertIsInstance(settings_page.log_card, ComboBoxSettingCard)
        self.assertTrue(settings_page.close_behavior_switch.label.isHidden())
        self.assertEqual(settings_page.close_behavior_switch.label.text(), "")
        self.assertIsInstance(settings_page.fake_full_card, SettingCard)
        self.assertIsInstance(settings_page.show_hide_card, SettingCard)
        self.assertIsInstance(settings_page.uninstall_card, PushSettingCard)
        self.assertIsInstance(settings_page.clear_data_card, PushSettingCard)
        self.assertEqual(settings_page.data_group.objectName(), "settingsDataGroup")
        self.assertTrue(settings_page.clear_data_button.isVisibleTo(settings_page))
        self.assertTrue(settings_page.uninstall_button.isVisibleTo(settings_page))
        self.assertIsNot(settings_page.advanced_group, settings_page.debug_group)
        self.assertIsNone(settings_page.findChild(QWidget, "settingsOptionsPivot"))
        for key, title, _ in settings_page.ADVANCED_SWITCHES:
            label = settings_page.advanced_group.findChild(
                QLabel, "settingLabel_" + key
            )
            self.assertIsNotNone(label)
            self.assertEqual(label.text(), title)
            self.assertEqual(label.font().pixelSize(), 14)
            self.assertEqual(int(label.font().weight()), 400)
            self.assertIn(
                theme.TEXT_FILL_COLORS["primary"][0].lower(),
                label.styleSheet().lower(),
            )
            self.assertIsInstance(settings_page.advanced_cards[key], SwitchSettingCard)
        theme_label = settings_page.theme_card.titleLabel
        self.assertEqual(theme_label.text(), "颜色模式")
        self.assertIn(
            theme.TEXT_FILL_COLORS["primary"][0].lower(),
            theme_label.styleSheet().lower(),
        )
        description = settings_page.debug_group.findChild(
            QLabel, "settingDescription_kill_mode"
        )
        self.assertTrue(description.text())
        self.assertTrue(description.wordWrap())
        self.assertEqual(description.font().pixelSize(), 12)
        self.assertTrue(
            any(
                color.lower() in description.styleSheet().lower()
                for color in theme.TEXT_FILL_COLORS["secondary"]
            )
        )
        mac_description = settings_page.mac_override_description
        self.assertGreaterEqual(
            mac_description.height(),
            mac_description.heightForWidth(mac_description.width()),
        )
        self.assertFalse(hasattr(self.window.pages["about"], "clear_data_button"))

    def test_settings_cards_use_uniform_winui_height(self):
        self.window.show_page("settings")
        self.window.show()
        self.application.processEvents()
        QTest.qWait(20)
        settings_page = self.window.pages["settings"]
        cards = settings_page.findChildren(SettingCard)
        self.assertGreaterEqual(len(cards), 20)
        standard_heights = set()
        for card in cards:
            title = card.titleLabel.text()
            self.assertGreaterEqual(card.height(), 70, title)
            margins = card.hBoxLayout.contentsMargins()
            self.assertEqual(margins.top(), 16, title)
            self.assertEqual(margins.bottom(), 16, title)
            self.assertEqual(margins.left(), 16, title)
            self.assertEqual(margins.right(), 16, title)
            description = card.contentLabel
            if not description.text() or (
                description.heightForWidth(description.width())
                <= description.fontMetrics().height()
            ):
                standard_heights.add(card.height())
        # 无说明或单行说明的卡片统一为 70 像素（对齐 Windows 设置应用实测高度），
        # 多行说明只按实际行高增长，不再出现 50/70 两档。
        self.assertEqual(standard_heights, {70})
        # WinUI Gallery 设置页卡片间距 4 像素；标题行到首张卡片 10 像素，
        # 加上 28 像素标题行中 24 像素标题的底部 2 像素，标题文字到卡片共 12 像素。
        groups = (
            settings_page.theme_group,
            settings_page.behavior_group,
            settings_page.hotkey_group,
            settings_page.advanced_group,
            settings_page.debug_group,
            settings_page.data_group,
        )
        for group in groups:
            group_cards = [card for card in cards if card.parent() is group]
            self.assertTrue(group_cards, group.objectName())
            top = group_cards[0].mapTo(group, QPoint(0, 0)).y()
            heading_bottom = group.title_row.y() + group.title_row.height()
            self.assertEqual(top - heading_bottom, 10, group.objectName())
            label_bottom = group.titleLabel.mapTo(
                group, QPoint(0, group.titleLabel.height())
            ).y()
            self.assertEqual(top - label_bottom, 12, group.objectName())
            for previous, current in itertools.pairwise(group_cards):
                gap = current.mapTo(group, QPoint(0, 0)).y() - (
                    previous.mapTo(group, QPoint(0, 0)).y() + previous.height()
                )
                self.assertEqual(gap, 4, group.objectName())
        for previous, current in itertools.pairwise(groups):
            previous_cards = [card for card in cards if card.parent() is previous]
            previous_bottom = max(
                card.mapTo(settings_page, QPoint(0, card.height())).y()
                for card in previous_cards
            )
            current_top = current.titleLabel.mapTo(settings_page, QPoint(0, 0)).y()
            self.assertEqual(current_top - previous_bottom, 24, current.objectName())

    def test_settings_card_height_shrinks_when_description_shortens(self):
        self.window.show_page("settings")
        self.window.show()
        self.application.processEvents()
        settings_page = self.window.pages["settings"]
        settings_page.set_mac_override_status(
            True, "CC-28-AA-3A-0A-FD", "很长的网卡名称" * 20
        )
        self.application.processEvents()
        QTest.qWait(20)
        card = settings_page.mac_override_card
        description = settings_page.mac_override_description
        self.assertGreater(card.height(), 70)
        self.assertLessEqual(
            description.mapTo(card, description.rect().bottomLeft()).y(),
            card.height(),
        )
        settings_page.set_mac_override_status(True, "CC-28-AA-3A-0A-FD", "")
        self.application.processEvents()
        QTest.qWait(20)
        self.assertEqual(card.height(), 70)

    def test_about_group_headers_use_body_typography(self):
        about = self.window.pages["about"]
        for card in (
            about.project_card,
            about.repository_card,
            about.version_card,
            about.component_card,
            about.license_card,
        ):
            label = card.headerLabel
            self.assertEqual(label.font().pixelSize(), 14, card.title)
            self.assertEqual(int(label.font().weight()), 400, card.title)
            self.assertIn(
                theme.TEXT_FILL_COLORS["primary"][0].lower(),
                label.styleSheet().lower(),
                card.title,
            )

    def test_settings_and_about_text_tokens_follow_theme(self):
        self.window.show_page("settings")
        self.window.show()
        self.application.processEvents()
        settings_page = self.window.pages["settings"]
        about = self.window.pages["about"]
        primary = theme.TEXT_FILL_COLORS["primary"]
        secondary = theme.TEXT_FILL_COLORS["secondary"]
        primary_widgets = (
            settings_page.theme_group.titleLabel,
            settings_page.advanced_cards["auto_force_kill"].titleLabel,
            about.repository_card.headerLabel,
        )
        secondary_widgets = (
            settings_page.advanced_cards["auto_force_kill"].contentLabel,
            settings_page.mac_override_description,
        )
        for widget in primary_widgets:
            self.assertIn(primary[0].lower(), widget.styleSheet().lower())
        for widget in secondary_widgets:
            self.assertIn(secondary[0].lower(), widget.styleSheet().lower())
        setTheme(Theme.DARK)
        self.application.processEvents()
        for widget in primary_widgets:
            self.assertIn(primary[1].lower(), widget.styleSheet().lower())
        for widget in secondary_widgets:
            self.assertIn(secondary[1].lower(), widget.styleSheet().lower())
        setTheme(Theme.LIGHT)
        self.application.processEvents()

    def test_card_and_layer_fill_composite_to_expected_colors(self):
        """卡片压在内容层上，实色底浅色约 #F9F9F9、深色约 #333333。"""

        def composite(over_text, under):
            over = QColor(over_text)
            alpha = over.alphaF()
            return tuple(
                round(channel * alpha + under_channel * (1 - alpha))
                for channel, under_channel in (
                    (over.red(), under[0]),
                    (over.green(), under[1]),
                    (over.blue(), under[2]),
                )
            )

        specs = (
            (
                theme.CARD_FILL_LIGHT,
                theme.LAYER_FILL_LIGHT,
                theme.WINDOW_BACKGROUND_LIGHT,
                (249, 249, 249),
            ),
            (
                theme.CARD_FILL_DARK,
                theme.LAYER_FILL_DARK,
                theme.WINDOW_BACKGROUND_DARK,
                (51, 51, 51),
            ),
        )
        for card_text, layer_text, base_text, expected in specs:
            base = QColor(base_text)
            layer = composite(layer_text, (base.red(), base.green(), base.blue()))
            self.assertEqual(composite(card_text, layer), expected, card_text)

    def test_home_banner_and_link_card_tokens(self):
        """首页横幅使用暖色底色，链接卡沿用上游 Fluent Pro Gallery 配色。"""
        self.addCleanup(setTheme, Theme.LIGHT)
        argb = QColor.NameFormat.HexArgb
        rgb = QColor.NameFormat.HexRgb
        setTheme(Theme.LIGHT)
        self.assertEqual(theme.link_card_fill().name(argb).lower(), "#f2f9f9f9")
        self.assertEqual(theme.link_card_stroke().name(rgb).lower(), "#eaeaea")
        self.assertEqual(theme.banner_background().name(rgb).lower(), "#f7e7d6")
        setTheme(Theme.DARK)
        self.assertEqual(theme.link_card_fill().name(argb).lower(), "#f2272727")
        self.assertEqual(theme.link_card_stroke().name(rgb).lower(), "#2e2e2e")
        self.assertEqual(theme.banner_background().name(rgb).lower(), "#281711")

    def test_content_panel_uses_expected_fill_radius_and_stroke(self):
        """右侧内容层浅色 #F3F3F3、深色 LayerFillColorDefault，只圆左上角。"""
        stacked = self.window.stackedWidget
        self.assertIsInstance(stacked, components.ContentPanel)
        self.assertEqual(self.window.widgetLayout.count(), 1)
        self.assertIs(self.window.widgetLayout.itemAt(0).widget(), stacked)
        self.assertFalse(stacked.isAnimationEnabled())
        self.assertGreaterEqual(stacked.count(), 1)
        for index in range(stacked.count()):
            page = stacked.widget(index)
            # 页面本身透明，内容层背景由 ContentPanel 绘制。
            self.assertIs(
                page.property("isStackedTransparent"), True, page.objectName()
            )
        self.assertEqual(theme.LAYER_FILL_LIGHT, "#F3F3F3")
        self.assertEqual(theme.LAYER_FILL_LIGHT, theme.WINDOW_BACKGROUND_LIGHT)
        self.assertEqual(theme.LAYER_FILL_DARK, "#4C3A3A3A")
        panel = components.ContentPanel()
        self.addCleanup(panel.deleteLater)
        self.addCleanup(setTheme, Theme.LIGHT)

        def render(size, ratio=1.0):
            width, height = size
            panel.resize(width, height)
            image = QImage(
                round(width * ratio),
                round(height * ratio),
                QImage.Format.Format_ARGB32_Premultiplied,
            )
            if ratio != 1.0:
                image.setDevicePixelRatio(ratio)
            image.fill(Qt.GlobalColor.transparent)
            painter = QPainter(image)
            panel.render(
                painter, QPoint(), panel.rect(), QWidget.RenderFlag.DrawChildren
            )
            painter.end()
            return image

        for mode in (Theme.LIGHT, Theme.DARK):
            setTheme(mode)
            image = render((240, 160))
            # 左上角圆角外透明，圆角内是内容层填充。
            self.assertEqual(image.pixelColor(0, 3).alpha(), 0)
            fill = image.pixelColor(24, 24)
            expected = theme.layer_fill()
            self.assertEqual(fill.alpha(), expected.alpha())
            # 半透明预乘格式会有一档舍入差异，按 1 像素容差比较。
            for actual, channel in zip(
                (fill.red(), fill.green(), fill.blue()),
                (expected.red(), expected.green(), expected.blue()),
                strict=True,
            ):
                self.assertLessEqual(abs(actual - channel), 1)
            # 8 像素圆角：圆角内 (2,2) 半覆盖；半径为组件库默认 10 时该点在角外。
            inside = image.pixelColor(2, 2)
            self.assertGreater(inside.alpha(), 0)
            self.assertLess(inside.alpha(), fill.alpha())
            # 上、左边缘有 1 像素描边，颜色明显比填充暗；右、下边缘无描边。
            left = image.pixelColor(0, 80)
            top = image.pixelColor(80, 0)
            self.assertGreaterEqual(fill.red() - left.red(), 8)
            self.assertGreaterEqual(fill.red() - top.red(), 8)
            # 描边仅占 1 像素，紧邻的内侧像素保持填充。
            for inner in (image.pixelColor(1, 80), image.pixelColor(80, 1)):
                self.assertEqual(inner.alpha(), fill.alpha())
                self.assertLessEqual(abs(inner.red() - fill.red()), 1)
            for edge in (image.pixelColor(239, 80), image.pixelColor(80, 159)):
                self.assertEqual(edge.alpha(), fill.alpha())
                self.assertLessEqual(abs(edge.red() - fill.red()), 1)
            # 底边与右边保持直角，内容层填满角落。
            corner = image.pixelColor(239, 159)
            self.assertEqual(corner.alpha(), fill.alpha())
            self.assertLessEqual(abs(corner.red() - fill.red()), 1)
            if mode == Theme.DARK:
                self.assertLess(fill.red(), 100)

        # 分数缩放下右、下末列也铺满，不留半透明接缝。
        setTheme(Theme.LIGHT)
        scaled = render((241, 161), 1.5)
        expected = theme.layer_fill()
        for edge in (
            scaled.pixelColor(scaled.width() - 1, 80),
            scaled.pixelColor(80, scaled.height() - 1),
        ):
            self.assertEqual(edge.alpha(), expected.alpha())

    def test_mac_override_switch_is_last_debug_row_and_handles_result(self):
        settings_page = self.window.pages["settings"]
        self.assertIs(settings_page.debug_cards[-1], settings_page.mac_override_card)
        self.assertIsInstance(settings_page.mac_override_card, SwitchSettingCard)
        self.assertEqual(
            settings_page.mac_override_title.text(), "自动上报物理网卡 MAC"
        )
        self.assertFalse(settings_page.mac_override_switch.isChecked())

        enabled_status = {
            "supported": True,
            "enabled": True,
            "mac": "CC-28-AA-3A-0A-FD",
            "adapter": "以太网 / Realtek",
            "install_dir": "C:/Program Files (x86)/Mythware",
            "message": "",
        }
        disabled_status = {
            "supported": True,
            "enabled": False,
            "mac": "",
            "adapter": "",
            "install_dir": "",
            "message": "",
        }
        with (
            patch.object(
                gui.mac_override,
                "enable_override",
                return_value={"ok": False, "message": "需要管理员权限"},
            ),
            patch.object(gui.mac_override, "status", return_value=disabled_status),
        ):
            settings_page.mac_override_switch.setChecked(True)
        self.assertFalse(settings_page.mac_override_switch.isChecked())
        self.assertTrue(
            any("管理员" in str(call.args[1]) for call in self.notify.call_args_list)
        )

        with (
            patch.object(
                gui.mac_override,
                "enable_override",
                return_value={
                    "ok": True,
                    "mac": "CC-28-AA-3A-0A-FD",
                    "adapter": "以太网 / Realtek",
                    "install_dir": "C:/Program Files (x86)/Mythware",
                },
            ) as enable,
            patch.object(gui.mac_override, "status", return_value=enabled_status),
        ):
            settings_page.mac_override_switch.setChecked(True)
        enable.assert_called_once_with()
        self.assertTrue(settings_page.mac_override_switch.isChecked())
        self.assertIn(
            "CC-28-AA-3A-0A-FD", settings_page.mac_override_description.text()
        )

    def test_window_material_reflects_support_and_persists(self):
        settings_page = self.window.pages["settings"]
        self.assertEqual(settings_page.theme_group.objectName(), "settingsThemeGroup")
        self.assertIsInstance(settings_page.theme_group, SettingsSection)
        self.assertNotIsInstance(settings_page.theme_group, SettingCardGroup)
        self.assertEqual(
            settings_page.theme_card.borderRadius, theme.CONTROL_CORNER_RADIUS
        )
        self.assertEqual(
            settings_page.material_box.itemText(0),
            settings_data.WINDOW_MATERIAL_LABELS[settings_data.MATERIAL_MICA],
        )
        self.assertEqual(
            settings_page.material_box.itemData(0), settings_data.MATERIAL_MICA
        )
        self.assertEqual(
            self.window.window_material, settings_data.DEFAULT_WINDOW_MATERIAL
        )
        self.assertTrue(settings_page.material_box.isEnabled())
        settings_page.material_box.setCurrentIndex(
            settings_data.WINDOW_MATERIALS.index(settings_data.MATERIAL_SOLID)
        )
        self.assertEqual(self.window.window_material, settings_data.MATERIAL_SOLID)
        reloaded = settings_service.portable_settings(self.data_dir)
        self.assertEqual(
            settings_data.normalize_window_material(
                reloaded.value(settings_data.WINDOW_MATERIAL_SETTINGS_KEY)
            ),
            settings_data.MATERIAL_SOLID,
        )
        settings_page.material_box.setCurrentIndex(
            settings_data.WINDOW_MATERIALS.index(settings_data.MATERIAL_MICA)
        )
        self.assertEqual(self.window.window_material, settings_data.MATERIAL_MICA)

    def test_window_material_falls_back_to_solid_when_apply_fails(self):
        settings_page = self.window.pages["settings"]
        with (
            patch(
                "NeoJiYuTrainerUI.Gui.Window.Service.window_material_available",
                return_value=True,
            ),
            patch("NeoJiYuTrainerUI.Gui.Window.Service.apply_mica", return_value=False),
        ):
            self.window.set_window_material(settings_data.MATERIAL_MICA)
        self.assertEqual(self.window.window_material, settings_data.MATERIAL_SOLID)
        self.assertEqual(
            settings_page.material_box.currentData(), settings_data.MATERIAL_SOLID
        )
        reloaded = settings_service.portable_settings(self.data_dir)
        self.assertEqual(
            settings_data.normalize_window_material(
                reloaded.value(settings_data.WINDOW_MATERIAL_SETTINGS_KEY)
            ),
            settings_data.MATERIAL_SOLID,
        )

    def test_default_window_material_fallback_on_windows_10_is_quiet(self):
        from NeoJiYuTrainerUI.Gui.Window.Service import WindowService

        logs = Mock()
        settings = Mock()
        settings.value.return_value = None
        service = WindowService(SimpleNamespace(settings=settings, logs=logs))
        with patch.object(settings_data, "_windows_build", return_value=19045):
            material = service._load_window_material()
        self.assertEqual(material, settings_data.MATERIAL_SOLID)
        # 空配置在 Windows 10 上回退纯色是正常降级，不应写成“已保存材质”警告。
        logs.warning.assert_not_called()
        self.assertEqual(
            logs.debug.call_args.args[1], "当前系统不支持默认窗口材质，已回退纯色"
        )

    def test_saved_unsupported_window_material_still_warns(self):
        from NeoJiYuTrainerUI.Gui.Window.Service import WindowService

        logs = Mock()
        settings = Mock()

        def value(key, default=None):
            if key == settings_data.WINDOW_MATERIAL_SETTINGS_KEY:
                return settings_data.MATERIAL_MICA
            return default

        settings.value.side_effect = value
        service = WindowService(SimpleNamespace(settings=settings, logs=logs))
        with patch.object(settings_data, "_windows_build", return_value=19045):
            material = service._load_window_material()
        self.assertEqual(material, settings_data.MATERIAL_SOLID)
        logs.warning.assert_called_once()
        self.assertEqual(
            logs.warning.call_args.args[1], "当前系统不支持已保存的窗口材质，已回退纯色"
        )
        logs.debug.assert_not_called()

    def test_acrylic_is_unavailable_on_windows_10(self):
        for build, expected in (
            (17763, False),
            (19045, False),
            (22000, True),
            (22631, True),
        ):
            with (
                self.subTest(build=build),
                patch.object(settings_data, "_windows_build", return_value=build),
            ):
                self.assertEqual(settings_data.acrylic_available(), expected)
                self.assertEqual(
                    settings_data.window_material_available(
                        settings_data.MATERIAL_ACRYLIC
                    ),
                    expected,
                )

    def test_saved_acrylic_material_falls_back_on_windows_10(self):
        from NeoJiYuTrainerUI.Gui.Window.Service import WindowService

        logs = Mock()
        settings = Mock()

        def value(key, default=None):
            if key == settings_data.WINDOW_MATERIAL_SETTINGS_KEY:
                return settings_data.MATERIAL_ACRYLIC
            return default

        settings.value.side_effect = value
        service = WindowService(SimpleNamespace(settings=settings, logs=logs))
        with patch.object(settings_data, "_windows_build", return_value=19045):
            material = service._load_window_material()
        self.assertEqual(material, settings_data.MATERIAL_SOLID)
        logs.warning.assert_called_once()
        logs.debug.assert_not_called()

    def test_theme_accent_label_is_recognized_without_warning(self):
        from NeoJiYuTrainerUI.Gui.Window.Service import WindowService

        logs = Mock()
        settings = Mock()
        service = WindowService(SimpleNamespace(settings=settings, logs=logs))
        settings.value.return_value = settings_data.THEME_ACCENT_LABELS[
            settings_data.ACCENT_ORANGE
        ]
        self.assertEqual(service._load_theme_accent(), settings_data.ACCENT_ORANGE)
        logs.warning.assert_not_called()
        settings.value.return_value = "橙色"
        self.assertEqual(service._load_theme_accent(), settings_data.ACCENT_ORANGE)
        logs.warning.assert_not_called()
        settings.value.return_value = "紫色"
        self.assertEqual(
            service._load_theme_accent(), settings_data.DEFAULT_THEME_ACCENT
        )
        logs.warning.assert_called_once()

    def test_theme_accent_reflects_settings_and_persists(self):
        settings_page = self.window.pages["settings"]
        self.assertEqual(
            settings_page.accent_box.itemText(0),
            settings_data.THEME_ACCENT_LABELS[settings_data.ACCENT_SYSTEM],
        )
        self.assertEqual(
            settings_page.accent_box.itemText(1),
            settings_data.THEME_ACCENT_LABELS[settings_data.ACCENT_ORANGE],
        )
        self.assertEqual(
            settings_page.accent_box.itemData(1), settings_data.ACCENT_ORANGE
        )
        self.assertEqual(
            settings_page.accent_box.itemText(2),
            settings_data.THEME_ACCENT_LABELS[settings_data.ACCENT_BLUE],
        )
        self.assertEqual(
            settings_page.accent_box.itemData(2), settings_data.ACCENT_BLUE
        )
        self.assertEqual(self.window.theme_accent, settings_data.DEFAULT_THEME_ACCENT)
        self.assertEqual(self.window.theme_accent, settings_data.ACCENT_ORANGE)
        self.assertEqual(
            qconfig.themeColor.value.name(),
            theme.ACCENT_COLORS[settings_data.ACCENT_ORANGE],
        )

        settings_page.accent_box.setCurrentIndex(
            settings_data.THEME_ACCENTS.index(settings_data.ACCENT_BLUE)
        )
        self.assertEqual(self.window.theme_accent, settings_data.ACCENT_BLUE)
        self.assertEqual(
            qconfig.themeColor.value.name(),
            theme.ACCENT_COLORS[settings_data.ACCENT_BLUE],
        )
        reloaded = settings_service.portable_settings(self.data_dir)
        self.assertEqual(
            settings_data.normalize_theme_accent(
                reloaded.value(settings_data.THEME_ACCENT_SETTINGS_KEY)
            ),
            settings_data.ACCENT_BLUE,
        )

        settings_page.accent_box.setCurrentIndex(0)
        self.assertEqual(self.window.theme_accent, settings_data.ACCENT_SYSTEM)
        self.assertEqual(
            qconfig.themeColor.value.name(), theme.system_accent_color().name()
        )
        # 系统强调色随桌面变化，测试结束恢复到默认橙色，避免影响后续用例。
        settings_page.accent_box.setCurrentIndex(
            settings_data.THEME_ACCENTS.index(settings_data.ACCENT_ORANGE)
        )
        self.assertEqual(self.window.theme_accent, settings_data.ACCENT_ORANGE)
        self.assertEqual(
            qconfig.themeColor.value.name(),
            theme.ACCENT_COLORS[settings_data.ACCENT_ORANGE],
        )
        reloaded = settings_service.portable_settings(self.data_dir)
        self.assertEqual(
            settings_data.normalize_theme_accent(
                reloaded.value(settings_data.THEME_ACCENT_SETTINGS_KEY)
            ),
            settings_data.ACCENT_ORANGE,
        )
        self.assertEqual(
            settings_data.normalize_theme_accent("未知主题色"),
            settings_data.DEFAULT_THEME_ACCENT,
        )

    def test_tables_allow_dragging_column_widths(self):
        for key, column in (("aliases", 0), ("studentproc", 1), ("logs", 1)):
            self.window.show_page(key)
            QTest.qWait(60)
            table = self.window.pages[key].table
            header = table.horizontalHeader()
            self.assertIsInstance(header, page_widgets.ResizableHeader)
            self.assertEqual(
                header.sectionResizeMode(column), QHeaderView.ResizeMode.Interactive
            )
            viewport = header.viewport()
            before = table.columnWidth(column)
            # 按在边界内侧 5 像素也要能拖动，Qt 自带的 2 像素热区抓不到这里
            edge = header.sectionViewportPosition(column) + header.sectionSize(column)
            start = QPoint(edge - 5, viewport.height() // 2)
            hover = QMouseEvent(
                QEvent.Type.MouseMove,
                QPointF(start),
                QPointF(start),
                Qt.MouseButton.NoButton,
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
            )
            self.application.sendEvent(viewport, hover)
            self.assertEqual(viewport.cursor().shape(), Qt.CursorShape.SplitHCursor)
            QTest.mousePress(
                viewport,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
                start,
            )
            for step in range(1, 7):
                QTest.mouseMove(viewport, start + QPoint(step * 8, 0))
            QTest.mouseRelease(
                viewport,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
                start + QPoint(48, 0),
            )
            self.assertGreater(table.columnWidth(column), before)

    def test_surfaces_follow_winui_corner_radius(self):
        overlay = "border-radius: %dpx" % theme.OVERLAY_CORNER_RADIUS
        settings_page = self.window.pages["settings"]
        menu = settings_page.accent_box._createComboMenu()
        # 组件库把样式推迟到第一次绘制才落地，未绘制的菜单要从登记值里读。
        self.assertIn(overlay, components._current_qss(menu.view))
        self.assertNotIn(
            "MenuActionListWidget { border-radius: 9px",
            components._current_qss(menu.view),
        )

        tray_menu = self.window.tray_menu
        if tray_menu is not None:
            self.assertIn(overlay, components._current_qss(tray_menu.view))

        # 二级标题下的首页功能卡与设置卡用 4 像素；其余卡片与大容器保持 8 像素
        self.assertEqual(theme.CONTROL_CORNER_RADIUS, 4)
        self.assertEqual(theme.SURFACE_CORNER_RADIUS, 8)
        self.assertEqual(theme.OVERLAY_CORNER_RADIUS, 8)
        self.assertEqual(
            settings_page.clear_data_card.borderRadius, theme.CONTROL_CORNER_RADIUS
        )
        about = self.window.pages["about"]
        self.assertEqual(about.project_card.borderRadius, theme.SURFACE_CORNER_RADIUS)
        self.assertEqual(
            about.findChild(QWidget, "aboutHero").borderRadius,
            theme.SURFACE_CORNER_RADIUS,
        )
        home = self.window.pages["home"]
        self.assertEqual(
            home.shortcuts["release"].borderRadius, theme.SURFACE_CORNER_RADIUS
        )
        self.assertEqual(
            home.cards["studentproc"].borderRadius, theme.CONTROL_CORNER_RADIUS
        )
        # 设备备注页的表格铺满卡片，圆角跟卡片同值，避免里外两条弧线
        aliases_page = self.window.pages["aliases"]
        self.assertEqual(
            aliases_page.table_card.borderRadius, theme.SURFACE_CORNER_RADIUS
        )
        table_radius = aliases_page.table.styleSheet()
        self.assertIn("border-radius: 8px", table_radius)
        self.assertNotIn("border-radius: 4px", table_radius)
        self.assertNotEqual(theme.SURFACE_CORNER_RADIUS, theme.CONTROL_CORNER_RADIUS)

        # 悬停气泡按官方例外保持组件库的 4 像素，不参与覆盖
        button = components.tool_button(
            FluentIcon.DELETE, "清理", self.window, lambda: None
        )
        tooltip = button.findChildren(components.ToolTipFilter)[0]._createToolTip()
        self.assertNotIn(overlay, tooltip.styleSheet())
        self.assertIn("border-radius: 4px", tooltip.styleSheet())

    def test_legacy_blur_switch_maps_to_window_material(self):
        self.assertEqual(
            settings_data.normalize_window_material(None, True),
            settings_data.MATERIAL_MICA,
        )
        self.assertEqual(
            settings_data.normalize_window_material(None, False),
            settings_data.MATERIAL_SOLID,
        )
        self.assertEqual(
            settings_data.normalize_window_material("acrylic", None),
            settings_data.MATERIAL_ACRYLIC,
        )
        self.assertEqual(
            settings_data.normalize_window_material("unknown", None),
            settings_data.DEFAULT_WINDOW_MATERIAL,
        )

    @unittest.skipUnless(sys.platform == "win32", "仅 Windows 提供窗口材质")
    def test_window_effect_applies_material_to_window(self):
        self.assertTrue(window_effect.apply_acrylic(self.window, False))
        window_effect.apply_acrylic(self.window, True)
        self.assertTrue(window_effect.apply_mica(self.window, False))
        self.assertTrue(window_effect.apply_mica(self.window, True))
        window_effect.clear_material(self.window)
        self.assertEqual(window_effect.acrylic_color(False, 0x00), "F5F6F800")
        self.assertEqual(window_effect.acrylic_color(True, 0x00), "20202000")
        self.assertEqual(window_effect.acrylic_color(False, 0x10), "F5F6F810")

    def test_window_effect_ignores_objects_without_dwm(self):
        self.assertFalse(window_effect.apply_acrylic(None, False))
        self.assertFalse(window_effect.apply_mica(None, False))
        window_effect.clear_material(None)

    def test_default_window_size_matches_winui_blank_template_and_clamps(self):
        # WinUI 3 空白模板的默认主窗口尺寸约为 1024×768（4:3），比 16:9 更窄。
        self.assertEqual(
            (gui_data.WINDOW_DEFAULT_WIDTH, gui_data.WINDOW_DEFAULT_HEIGHT),
            (1024, 768),
        )
        screen = self.window.screen() or QApplication.primaryScreen()
        bounds = screen.availableGeometry()
        self.assertEqual(
            (self.window.width(), self.window.height()),
            (
                max(
                    gui_data.WINDOW_MIN_WIDTH,
                    min(gui_data.WINDOW_DEFAULT_WIDTH, bounds.width()),
                ),
                max(
                    gui_data.WINDOW_MIN_HEIGHT,
                    min(gui_data.WINDOW_DEFAULT_HEIGHT, bounds.height()),
                ),
            ),
        )

    def test_screen_geometry_signal_stops_after_window_closed(self):
        service = self.window._window_service
        service.watch_screen_geometry()
        screen = service._watched_screen
        self.assertIsNotNone(screen)
        self.window._navigation_closed = True
        with patch.object(service, "_clamp_to_screen") as clamp:
            screen.availableGeometryChanged.emit(screen.availableGeometry())
            screen.availableGeometryChanged.emit(screen.availableGeometry())
        clamp.assert_not_called()
        self.assertIsNone(service._watched_screen)

    def test_window_geometry_is_remembered_across_restarts(self):
        self.window.resize(960, 700)
        self.window.move(0, 20)
        self.window._quit_requested = True
        self.window.close()
        stored = settings_service.portable_settings(self.data_dir).value(
            settings_data.WINDOW_GEOMETRY_SETTINGS_KEY
        )
        self.assertIsNotNone(stored)
        window = gui.MainWindow(
            alias_store=gui.DeviceAliasStore(
                settings=settings_service.portable_settings(self.data_dir)
            ),
            data_dir=self.data_dir,
            enable_tray=False,
        )
        try:
            self.assertEqual(window.size(), QSize(960, 700))
            # Windows 真实窗口带不可见边框，不同 DPI/主题下偏移可达十几像素。
            self.assertLessEqual(abs(window.pos().x()), 16)
            self.assertLessEqual(abs(window.pos().y() - 20), 16)
        finally:
            window._quit_requested = True
            window.close()
            window.deleteLater()

    def test_window_geometry_restores_when_screen_width_differs(self):
        self.window.resize(960, 700)
        self.window.move(0, 20)
        self.window._quit_requested = True
        self.window.close()
        saved = settings_service.portable_settings(self.data_dir)
        raw = saved.value(settings_data.WINDOW_GEOMETRY_SETTINGS_KEY)
        data = bytearray(base64.b64decode(raw.encode("ascii"), validate=True))
        screen = self.window.screen() or QApplication.primaryScreen()
        data[46:50] = struct.pack(">i", max(1, screen.geometry().width() // 2))
        saved.set_value(
            settings_data.WINDOW_GEOMETRY_SETTINGS_KEY,
            base64.b64encode(bytes(data)).decode("ascii"),
        )
        saved.sync()
        window = gui.MainWindow(
            alias_store=gui.DeviceAliasStore(
                settings=settings_service.portable_settings(self.data_dir)
            ),
            data_dir=self.data_dir,
            enable_tray=False,
        )
        try:
            self.assertEqual(window.size(), QSize(960, 700))
            # Windows 真实窗口带不可见边框，不同 DPI/主题下偏移可达十几像素。
            self.assertLessEqual(abs(window.pos().x()), 16)
            self.assertLessEqual(abs(window.pos().y() - 20), 16)
        finally:
            window._quit_requested = True
            window.close()
            window.deleteLater()

    def test_close_behavior_switch_persists_and_defaults_to_tray(self):
        with patch.object(QSystemTrayIcon, "isSystemTrayAvailable", return_value=True):
            window = gui.MainWindow(
                alias_store=gui.DeviceAliasStore(
                    settings=settings_service.portable_settings(self.data_dir)
                ),
                data_dir=self.data_dir,
            )
            try:
                settings_page = window.pages["settings"]
                self.assertTrue(settings_page.close_behavior_switch.isChecked())
                self.assertEqual(
                    window.close_behavior, settings_data.CLOSE_BEHAVIOR_TRAY
                )
                settings_page.close_behavior_switch.setChecked(False)
                self.assertEqual(
                    window.close_behavior, settings_data.CLOSE_BEHAVIOR_QUIT
                )
            finally:
                window._quit_requested = True
                window.close()
                window.deleteLater()
        self.assertEqual(
            settings_service.portable_settings(self.data_dir).value(
                settings_data.CLOSE_BEHAVIOR_SETTINGS_KEY
            ),
            settings_data.CLOSE_BEHAVIOR_QUIT,
        )
        with patch.object(QSystemTrayIcon, "isSystemTrayAvailable", return_value=True):
            reloaded = gui.MainWindow(
                alias_store=gui.DeviceAliasStore(
                    settings=settings_service.portable_settings(self.data_dir)
                ),
                data_dir=self.data_dir,
                enable_tray=False,
            )
            try:
                self.assertEqual(
                    reloaded.close_behavior, settings_data.CLOSE_BEHAVIOR_QUIT
                )
                self.assertFalse(
                    reloaded.pages["settings"].close_behavior_switch.isChecked()
                )
            finally:
                reloaded._quit_requested = True
                reloaded.close()
                reloaded.deleteLater()

    def test_clear_data_requires_confirmation_and_removes_portable_folder(self):
        self.alias_store.add("教室 A", "192.168.1.10")
        self.window.logs.info("应用", "清除前日志")
        self.state.set_value("port", 8800)
        settings_page = self.window.pages["settings"]
        self.assertTrue(settings_page.clear_data_button.isEnabled())
        settings_page.clear_data_button.click()
        self.confirm.assert_called_once()
        self.assertFalse(self.data_dir.exists())
        self.assertEqual(self.alias_store.items(), [])
        self.assertEqual(self.state.values, self.state.DEFAULTS)
        messages = [entry.message for entry in self.window.logs.entries]
        self.assertNotIn("清除前日志", messages)
        self.assertIn("本地数据已清除", messages)
        self.assertIsNone(self.window.logs.log_path)

    def test_clear_data_logs_result_even_at_error_level(self):
        self.window.logs.set_level(logs_data.LogLevel.ERROR)
        self.window.pages["settings"].clear_data_button.click()
        messages = [entry.message for entry in self.window.logs.entries]
        self.assertIn("本地数据已清除", messages)

    def test_clear_data_cancel_keeps_folder(self):
        self.confirm.return_value = False
        self.alias_store.add("教室 A", "192.168.1.10")
        self.window.pages["settings"].clear_data_button.click()
        self.assertTrue(self.data_dir.exists())
        self.assertIsNotNone(self.alias_store.match("教室 A"))

    def test_clear_data_rejected_while_classroom_busy(self):
        self.confirm.reset_mock()
        with patch.object(self.window._classroom_service, "busy", return_value=True):
            self.window.clear_data()
        self.confirm.assert_not_called()
        self.assertTrue(self.data_dir.exists())
        self.assertTrue(
            any(
                "清除本地数据被拒绝" in entry.message
                for entry in self.window.logs.entries
            )
        )

    def test_clear_data_stops_active_guard_before_stopping_host(self):
        service = self.window._classroom_service
        session = SimpleNamespace(pid=9428, detach=Mock())
        service._guard = session
        service._guard_sessions = [session]
        host_state = []

        def stop_host():
            host_state.append(service.guard_active)

        with (
            patch.object(service, "stop_guard", wraps=service.stop_guard) as stop_guard,
            patch.object(service, "_stop_classroom_host", side_effect=stop_host),
            patch.object(gui.classroom_native, "detach"),
            patch.object(gui.classroom_native, "running", return_value=False),
        ):
            self.window.clear_data()
        stop_guard.assert_called_once_with(blocking=True)
        session.detach.assert_called_once()
        self.assertFalse(service.guard_active)
        self.assertEqual(host_state, [False])
        self.assertFalse(self.data_dir.exists())

    def test_save_text_reports_unencodable_content_without_raising(self):
        target = self.temp_root / "导出.txt"
        self.assertFalse(self.window._save_text(str(target), "孤立代理\ud800"))
        self.assertEqual(self.notify.call_args.args[0], "保存失败")
        self.assertTrue(
            any("保存文本失败" in entry.message for entry in self.window.logs.entries)
        )

    def test_jsonl_export_is_utf8_without_bom_and_keeps_lf(self):
        target = self.temp_root / "导出.jsonl"
        self.assertTrue(self.window._save_text(str(target), '{"v":1}\n'))
        encoded = target.read_bytes()
        self.assertFalse(encoded.startswith(b"\xef\xbb\xbf"))
        self.assertTrue(encoded.endswith(b"\n"))

    def test_hotkey_edit_width_fits_typical_longest_shortcut(self):
        settings_page = self.window.pages["settings"]
        for edit in (
            settings_page.fake_full_hotkey_edit,
            settings_page.show_hide_hotkey_edit,
        ):
            self.assertEqual(edit.width(), 152)
            self.assertEqual(edit.minimumWidth(), 152)
            self.assertEqual(edit.maximumWidth(), 152)

    def test_invalid_hotkey_restores_editor_without_saving(self):
        settings_page = self.window.pages["settings"]
        settings_page.show_hide_hotkey_edit.setText("Ctrl+")
        settings_page.show_hide_hotkey_edit.editingFinished.emit()
        self.assertEqual(
            settings_page.show_hide_hotkey_edit.text(),
            self.window.show_hide_hotkey,
        )
        self.assertTrue(
            any("快捷键格式无效" in entry.message for entry in self.window.logs.entries)
        )

    def test_hotkey_retry_is_ignored_after_window_closed(self):
        self.window._quit_finished = True
        with (
            patch.object(self.window._hotkeys, "unregister_all") as unregister_all,
            patch.object(self.window._hotkeys, "install") as install,
        ):
            self.window._register_hotkeys()
        unregister_all.assert_not_called()
        install.assert_not_called()

    def test_hotkey_host_poll_runs_only_while_hotkeys_exist(self):
        from NeoJiYuTrainerUI.Gui import Hotkey as hotkey_module
        from NeoJiYuTrainerUI.Gui.Hotkey import HotkeyManager

        manager = HotkeyManager()
        self.addCleanup(manager.shutdown)
        with (
            patch.object(hotkey_module, "host_available", return_value=True),
            patch.object(hotkey_module, "host_decode", return_value=(1, 65)),
            patch.object(hotkey_module, "host_register", return_value=True),
            patch.object(hotkey_module, "host_unregister"),
        ):
            manager.install()
            self.assertIsNone(manager._poll)
            self.assertTrue(manager.register("Ctrl+A", lambda: None))
            self.assertIsNotNone(manager._poll)
            self.assertTrue(manager._poll.isActive())
            manager.unregister_all()
            self.assertFalse(manager._poll.isActive())

    def test_show_hide_hotkey_hides_without_tray(self):
        self.window.show()
        self.assertTrue(self.window.isVisible())
        self.window._toggle_window_visibility()
        self.assertFalse(self.window.isVisible())
        self.window._toggle_window_visibility()
        self.assertTrue(self.window.isVisible())

    def test_hotkey_save_failure_rolls_back_memory_and_editor(self):
        settings_page = self.window.pages["settings"]
        previous = self.window.show_hide_hotkey
        with (
            patch.object(self.window.settings, "sync"),
            patch.object(self.window.settings, "status", return_value=5),
        ):
            self.window._set_hotkey("show_hide", "Ctrl+Alt+X")
        self.assertEqual(self.window.show_hide_hotkey, previous)
        self.assertEqual(settings_page.show_hide_hotkey_edit.text(), previous)
        self.assertTrue(
            any("快捷键保存失败" in entry.message for entry in self.window.logs.entries)
        )

    def test_user_self_protect_switch_starts_and_stops_watchdog(self):
        class FakeWatchdog:
            def __init__(self):
                self.starts = 0
                self.stops = 0

            def start(self):
                self.starts += 1
                return True

            def stop(self):
                self.stops += 1

        supervisor = FakeWatchdog()
        settings_page = self.window.pages["settings"]
        with (
            patch(
                "NeoJiYuTrainer.Start.Watchdog.WatchdogSupervisor",
                return_value=supervisor,
            ),
            patch.object(gui.classroom_native, "reload_settings", return_value=True),
            patch.object(self.window._classroom_service, "refresh_guard_policy"),
        ):
            settings_page.advancedRequested.emit("user_self_protect", True)
            self.assertEqual(supervisor.starts, 1)
            self.assertIs(self.window._watchdog, supervisor)
            settings_page.advancedRequested.emit("user_self_protect", False)
            self.assertEqual(supervisor.stops, 1)
            self.assertIsNone(self.window._watchdog)
        self.assertIn("user_self_protect", settings_page.advanced_switches)

    def test_theme_control_switches_to_dark(self):
        self.window.pages["settings"].theme_box.setCurrentIndex(1)
        self.assertEqual(qconfig.theme, Theme.DARK)

    def test_advanced_kill_mode_defaults_to_nt_and_persists(self):
        settings_page = self.window.pages["settings"]
        self.assertEqual(
            settings_page.kill_mode_box.currentIndex(),
            settings_data.KILL_MODES.index(settings_data.DEFAULT_KILL_MODE),
        )
        settings_page.kill_mode_box.setCurrentIndex(0)
        store = settings_service.portable_settings(self.data_dir)
        self.assertEqual(
            store.value(
                settings_data.KILL_MODE_SETTINGS_KEY,
                settings_data.DEFAULT_KILL_MODE,
            ),
            settings_data.KILL_MODE_TERMINATE,
        )

    def test_advanced_inject_mode_defaults_to_remote_thread_and_persists(self):
        settings_page = self.window.pages["settings"]
        self.assertEqual(
            settings_page.inject_mode_box.currentIndex(),
            settings_data.INJECT_MODES.index(settings_data.DEFAULT_INJECT_MODE),
        )
        settings_page.inject_mode_box.setCurrentIndex(1)
        store = settings_service.portable_settings(self.data_dir)
        self.assertEqual(
            store.value(
                settings_data.INJECT_MODE_SETTINGS_KEY,
                settings_data.DEFAULT_INJECT_MODE,
            ),
            settings_data.INJECT_MODES[1],
        )

    def test_auto_guard_defaults_to_on_and_waits_for_student(self):
        self.assertTrue(self.window.advanced["auto_guard"])
        self.assertTrue(self.window._auto_guard_timer.isActive())
        with (
            patch.object(gui, "student_pid", return_value=0),
            patch.object(self.window._classroom_service, "apply_guard") as apply_guard,
        ):
            self.window._auto_guard_tick()
        apply_guard.assert_not_called()
        self.assertTrue(self.window._auto_guard_timer.isActive())

    def test_auto_guard_starts_guard_when_student_is_running(self):
        self.window._auto_guard_timer.stop()
        # 窗口构造时可能已经启动过一拍探针；先等它真正结束再替换，
        # 否则这一拍会因 _auto_guard_probe 非空而直接返回，断言空跑。
        probe = self.window._auto_guard_probe
        if probe is not None:
            self.assertTrue(probe.wait(10000))
            self.application.processEvents()
        self.window._auto_guard_probe = None
        with (
            patch.object(gui, "student_pid", return_value=1234),
            patch.object(self.window._classroom_service, "apply_guard") as apply_guard,
        ):
            self.window._auto_guard_tick()
            # 进程枚举在常驻查询线程里跑，等结果回到主线程。
            self.wait_for(lambda: apply_guard.called)
        apply_guard.assert_called_once_with(classroom_data.DEFAULT_GUARD_FLAGS)
        self.assertFalse(self.window._auto_guard_timer.isActive())

    def test_student_probe_finished_does_not_depend_on_removed_exit_probe_state(self):
        self.window._student_probe_thread = None
        self.window._student_probe_queued = None
        self.window._quit_requested = False
        self.window._student_service._student_probe_finished()

    def test_auto_guard_restarts_timer_when_apply_guard_returns_false(self):
        self.window._auto_guard_retry_count = 0
        self.window._auto_guard_timer.stop()
        with patch.object(
            self.window._classroom_service, "apply_guard", return_value=False
        ) as apply_guard:
            self.window._auto_guard_probe_done(1234)
        apply_guard.assert_called_once_with(classroom_data.DEFAULT_GUARD_FLAGS)
        self.assertTrue(self.window._auto_guard_timer.isActive())
        self.assertEqual(self.window._auto_guard_failed_pid, 1234)

    def test_auto_guard_failed_keeps_timer_for_student_restart(self):
        self.window._auto_guard_pending_pid = 1234
        self.window._auto_guard_timer.stop()
        self.window._auto_guard_failed()
        self.assertTrue(self.window._auto_guard_timer.isActive())
        self.assertEqual(self.window._auto_guard_failed_pid, 1234)
        self.assertGreater(self.window._auto_guard_retry_at, time.monotonic())

    def test_auto_guard_waits_for_cooldown_on_same_pid(self):
        self.window._auto_guard_failed_pid = 1234
        self.window._auto_guard_retry_at = time.monotonic() + 60
        self.window._auto_guard_timer.start()
        with patch.object(self.window._classroom_service, "apply_guard") as apply_guard:
            self.window._auto_guard_probe_done(1234)
            apply_guard.assert_not_called()
            self.assertTrue(self.window._auto_guard_timer.isActive())
            self.window._auto_guard_retry_at = 0
            self.window._auto_guard_probe_done(1234)
        apply_guard.assert_called_once_with(classroom_data.DEFAULT_GUARD_FLAGS)
        self.assertFalse(self.window._auto_guard_timer.isActive())
        self.assertEqual(self.window._auto_guard_pending_pid, 1234)

    def test_auto_guard_new_pid_bypasses_old_pid_cooldown(self):
        self.window._auto_guard_failed_pid = 1234
        self.window._auto_guard_retry_at = time.monotonic() + 60
        with patch.object(self.window._classroom_service, "apply_guard") as apply_guard:
            self.window._auto_guard_probe_done(5678)
        apply_guard.assert_called_once_with(classroom_data.DEFAULT_GUARD_FLAGS)
        self.assertEqual(self.window._auto_guard_pending_pid, 5678)

    def test_auto_guard_succeeded_clears_failure_cooldown(self):
        self.window._auto_guard_pending_pid = 1234
        self.window._auto_guard_failed_pid = 1234
        self.window._auto_guard_retry_at = time.monotonic() + 60
        self.window._auto_guard_succeeded()
        self.assertEqual(self.window._auto_guard_pending_pid, 0)
        self.assertEqual(self.window._auto_guard_failed_pid, 0)
        self.assertEqual(self.window._auto_guard_retry_at, 0.0)

    def test_auto_guard_switch_off_stops_the_timer(self):
        from NeoJiYuTrainer.Features.Classroom import Native as classroom_native

        settings_page = self.window.pages["settings"]
        self.window._start_auto_guard()
        self.assertTrue(self.window._auto_guard_timer.isActive())
        with patch.object(
            classroom_native, "reload_settings", return_value=True
        ) as reload_settings:
            settings_page.advancedRequested.emit("auto_guard", False)
        reload_settings.assert_called_once_with()
        self.assertFalse(self.window.advanced["auto_guard"])
        self.assertFalse(self.window._auto_guard_timer.isActive())
        store = settings_service.portable_settings(self.data_dir)
        self.assertFalse(store.value(settings_data.AUTO_GUARD_SETTINGS_KEY, True))

    def test_student_page_choose_path_saves_executable(self):
        page = self.window.pages["studentproc"]
        chosen = "C:/Program Files/TopDomain/StudentMain.exe"
        with (
            patch.object(
                PySide6.QtWidgets.QFileDialog,
                "getOpenFileName",
                return_value=(chosen, ""),
            ),
            patch.object(student_service, "save_executable", return_value=True) as save,
            patch.object(self.window, "refresh_student_processes") as refresh,
        ):
            page.choosePathRequested.emit()
        save.assert_called_once_with(chosen)
        refresh.assert_called_once_with("poll")
        self.assertIn("已保存学生端位置", self.notify.call_args.args[0])

    def test_student_page_probe_reports_loopback_ports(self):
        page = self.window.pages["studentproc"]
        page.set_processes(
            [
                {
                    "pid": 17600,
                    "name": "StudentMain.exe",
                    "ports": [4705],
                    "path": "",
                    "genuine": True,
                }
            ]
        )
        with patch(
            "NeoJiYuTrainer.System.Windows.Ports.loopback_listen_ports",
            return_value={17600: [4705, 51767]},
        ) as probe:
            page.probePortsRequested.emit()
        probe.assert_called_once_with({17600})
        self.assertEqual(page.port_probe, {17600: [4705, 51767]})
        self.assertTrue(page.port_probe_checked)
        self.assertIn("回环监听端口", page.detail.text())
        self.assertIn("4705", page.detail.text())

    def test_student_page_probe_without_ports_warns(self):
        page = self.window.pages["studentproc"]
        page.set_processes(
            [
                {
                    "pid": 17600,
                    "name": "StudentMain.exe",
                    "ports": [4705],
                    "path": "",
                    "genuine": True,
                }
            ]
        )
        with patch(
            "NeoJiYuTrainer.System.Windows.Ports.loopback_listen_ports",
            return_value={},
        ):
            page.probePortsRequested.emit()
        self.assertIn("未检测到学生端在回环地址上的监听端口", page.detail.text())
        self.assertIn("没有查到", self.notify.call_args.args[1])

    def test_close_cancels_worker_before_destroying_window(self):
        self.window.show()
        self.state.set_value("target", "192.168.1.10")
        self.message.editor.setPlainText("测试通知")

        def cancellable_send(options, report):
            if not options.cancel_event.wait(2):
                raise RuntimeError("关闭窗口没有取消发送任务")
            raise RuntimeError("操作已取消")

        with (
            patch.object(system_net_targets, "get_ip", return_value=["模拟目标"]),
            patch.object(
                send_service, "execute_send_report", side_effect=cancellable_send
            ),
        ):
            self.window.start_send("message")
            self.window.close()
            self.wait_for(
                lambda: (
                    self.window.thread is None
                    and not self.window.isVisible()
                    and self.window._quit_finished
                )
            )
        self.assertTrue(self.window.close_after_task)
        self.assertTrue(
            any(entry.message == "操作已取消" for entry in self.window.logs.entries)
        )
        self.assertEqual(self.window.logs.entries[-1].message, "应用退出")

    def test_close_without_available_tray_exits_and_stops_listener(self):
        self.window.close_behavior = settings_data.CLOSE_BEHAVIOR_TRAY
        with patch.object(self.window.pages["shell"], "stop_listen") as stop:
            self.window.close()
            # 关闭可能因后台线程延后，等退出真正完成。
            self.wait_for(lambda: self.window._quit_finished)
        stop.assert_called_once_with()
        self.assertTrue(self.window._quit_finished)

    def test_close_hides_to_tray_when_tray_mode_is_enabled(self):
        with patch.object(QSystemTrayIcon, "isSystemTrayAvailable", return_value=True):
            window = gui.MainWindow(
                alias_store=gui.DeviceAliasStore(
                    settings=settings_service.portable_settings(self.data_dir)
                ),
                data_dir=self.data_dir,
                enable_tray=False,
            )
            try:
                window.show()
                window.tray_icon = TestTrayIcon(window)
                window.tray_menu = tray_service.SystemTrayMenu(parent=window)
                window.close_behavior = settings_data.CLOSE_BEHAVIOR_TRAY
                window.close()
                self.assertFalse(window.isVisible())
                self.assertIsNotNone(window.tray_icon)
                self.assertEqual(window.tray_icon.messages, [])
                self.assertEqual(
                    window.logs.entries[-1].message, "窗口已隐藏到系统托盘"
                )
            finally:
                window._quit_requested = True
                window.close()
                window.deleteLater()

    def test_first_close_save_failure_keeps_previous_behavior(self):
        pages = {"settings": SimpleNamespace(set_close_behavior=Mock())}
        dialog = SimpleNamespace(
            windowTitleLabel=SimpleNamespace(hide=lambda: None),
            cancelButton=SimpleNamespace(setText=lambda _text: None),
            exec=lambda: 1,
        )
        window = SimpleNamespace(
            _first_close_dialog_open=False,
            _dialog=lambda *_args: dialog,
            _save_first_close_prompt_shown=lambda: None,
            set_close_behavior=lambda _behavior: False,
            close_behavior=settings_data.CLOSE_BEHAVIOR_QUIT,
            pages=pages,
            logs=Mock(),
        )
        service = tray_service.TrayService(window)
        behavior = service._ask_first_close_behavior()
        self.assertEqual(behavior, settings_data.CLOSE_BEHAVIOR_QUIT)
        pages["settings"].set_close_behavior.assert_not_called()

    def test_first_close_can_minimize_to_tray_and_prompts_only_once(self):
        with patch.object(QSystemTrayIcon, "isSystemTrayAvailable", return_value=True):
            window = gui.MainWindow(
                alias_store=gui.DeviceAliasStore(
                    settings=settings_service.portable_settings(self.data_dir)
                ),
                data_dir=self.data_dir,
                enable_tray=False,
            )
            try:
                window.enable_tray = True
                window.show()
                window.tray_icon = TestTrayIcon(window)
                window.tray_menu = tray_service.SystemTrayMenu(parent=window)
                with patch.object(
                    gui_service.FluentDialog, "exec", return_value=1
                ) as execute:
                    window.close()
                execute.assert_called_once()
                self.assertFalse(window.isVisible())
                self.assertEqual(
                    window.close_behavior, settings_data.CLOSE_BEHAVIOR_TRAY
                )
                self.assertTrue(window.first_close_prompt_shown)
                self.assertTrue(
                    bool(
                        settings_service.portable_settings(self.data_dir).value(
                            settings_data.FIRST_CLOSE_PROMPT_SETTINGS_KEY, False
                        )
                    )
                )

                window.show()
                with patch.object(gui_service.FluentDialog, "exec") as second_prompt:
                    window.close()
                second_prompt.assert_not_called()
                self.assertFalse(window.isVisible())
                reloaded = gui.MainWindow(
                    alias_store=gui.DeviceAliasStore(
                        settings=settings_service.portable_settings(self.data_dir)
                    ),
                    data_dir=self.data_dir,
                    enable_tray=False,
                )
                try:
                    self.assertTrue(reloaded.first_close_prompt_shown)
                finally:
                    reloaded._quit_requested = True
                    reloaded.close()
                    reloaded.deleteLater()
            finally:
                window._quit_requested = True
                window.close()
                window.deleteLater()

    def test_first_close_can_choose_direct_exit(self):
        window = gui.MainWindow(
            alias_store=gui.DeviceAliasStore(
                settings=settings_service.portable_settings(self.data_dir)
            ),
            data_dir=self.data_dir,
            enable_tray=False,
        )
        try:
            window.enable_tray = True
            window.show()
            window.tray_icon = TestTrayIcon(window)
            window.tray_menu = tray_service.SystemTrayMenu(parent=window)
            with patch.object(
                gui_service.FluentDialog, "exec", return_value=0
            ) as execute:
                window.close()
                # 自动看护探针或课堂查询未结束时关闭会延后，等它真正完成。
                self.wait_for(lambda: window._quit_finished)
            execute.assert_called_once()
            self.assertFalse(window.isVisible())
            self.assertEqual(window.close_behavior, settings_data.CLOSE_BEHAVIOR_QUIT)
            self.assertTrue(window.first_close_prompt_shown)
            self.assertIsNone(window.tray_icon)
            self.assertTrue(
                bool(
                    settings_service.portable_settings(self.data_dir).value(
                        settings_data.FIRST_CLOSE_PROMPT_SETTINGS_KEY, False
                    )
                )
            )
        finally:
            window._quit_requested = True
            window.close()
            window.deleteLater()

    def test_close_quit_mode_exits_and_stops_tray(self):
        window = gui.MainWindow(
            alias_store=gui.DeviceAliasStore(
                settings=settings_service.portable_settings(self.data_dir)
            ),
            data_dir=self.data_dir,
            enable_tray=False,
        )
        try:
            window.show()
            tray = TestTrayIcon(window)
            window.tray_icon = tray
            window.tray_menu = tray_service.SystemTrayMenu(parent=window)
            window.set_close_behavior(settings_data.CLOSE_BEHAVIOR_QUIT)
            window.close()
            self.wait_for(lambda: window._quit_finished)
            self.assertFalse(window.isVisible())
            self.assertIsNone(window.tray_icon)
            self.assertEqual(window.logs.entries[-1].message, "应用退出")
        finally:
            window._quit_requested = True
            window.close()
            window.deleteLater()

    def test_close_restart_student_exit_action_restarts_after_classroom_stop(self):
        # qWait 空转时后台探针线程拿不到 GIL，先等它结束再走关闭事件。
        probe = self.window._auto_guard_probe
        if probe is not None:
            probe.wait(10000)
            self.application.processEvents()
        self.assertIsNone(self.window._auto_guard_probe)
        calls = []
        with (
            patch.object(self.window, "_student_controlled", return_value=True),
            patch.object(
                self.window, "_ask_student_exit_choice", return_value="restart"
            ),
            patch.object(
                self.window._student_service,
                "kill_before_exit",
                side_effect=lambda: calls.append("kill") or True,
            ),
            patch.object(
                self.window._classroom_service,
                "stop",
                side_effect=lambda: calls.append("stop_classroom") or True,
            ),
            patch.object(
                self.window._student_service,
                "start_before_exit",
                side_effect=lambda: calls.append("start") or True,
            ),
        ):
            self.window.close()
            self.wait_for(lambda: self.window._quit_finished)
        self.assertEqual(calls, ["kill", "stop_classroom", "start"])
        self.assertTrue(
            any("退出前重启极域" in entry.message for entry in self.window.logs.entries)
        )

    def test_start_before_exit_reports_success_and_failure(self):
        with (
            patch.object(
                student_service,
                "start_student_process",
                return_value=[
                    {
                        "path": "C:/x/StudentMain.exe",
                        "pid": 4321,
                        "success": True,
                        "confirmed": True,
                        "output": "已启动",
                    }
                ],
            ) as start,
        ):
            self.assertTrue(self.window._student_service.start_before_exit())
        start.assert_called_once_with(None)
        self.assertTrue(
            any(
                "退出前已重启学生端" in entry.message
                for entry in self.window.logs.entries
            )
        )
        with patch.object(
            student_service,
            "start_student_process",
            side_effect=RuntimeError("没有找到学生端安装位置"),
        ):
            self.assertFalse(self.window._student_service.start_before_exit())
        self.assertTrue(
            any(
                "退出前重启学生端失败" in entry.message
                for entry in self.window.logs.entries
            )
        )

    def test_cancel_student_exit_restores_window_and_quit_state(self):
        self.window.close_behavior = settings_data.CLOSE_BEHAVIOR_TRAY
        self.window.enable_tray = True
        tray = TestTrayIcon(self.window)
        self.window.tray_icon = tray
        self.window.hide()
        with (
            patch.object(self.window, "_student_controlled", return_value=True),
            patch.object(
                self.window, "_ask_student_exit_choice", return_value="cancel"
            ),
        ):
            self.window.quit_from_tray()
        # 用例直接 patch 了询问函数，需自行复位重入标记，避免清理被挡住。
        self.window._first_close_dialog_open = False
        self.assertFalse(self.window._quit_requested)
        self.assertTrue(self.window.isVisible())
        self.assertEqual(tray.hideCount, 0)
        self.window._studentproc_timer.stop()
        self.window.hide()

    def test_tray_menu_shows_window_and_quits(self):
        window = gui.MainWindow(
            alias_store=gui.DeviceAliasStore(
                settings=settings_service.portable_settings(self.data_dir)
            ),
            data_dir=self.data_dir,
            enable_tray=False,
        )
        try:
            tray = TestTrayIcon(window)
            window.tray_icon = tray
            window.tray_menu = tray_service.SystemTrayMenu(parent=window)
            window.hide()
            window.show_from_tray()
            self.assertTrue(window.isVisible())
            window.hide()
            window.quit_from_tray()
            self.assertFalse(window.isVisible())
        finally:
            window._quit_requested = True
            window.close()
            window.deleteLater()

    def test_tray_quit_requests_event_loop_exit_when_hidden(self):
        window = gui.MainWindow(
            alias_store=gui.DeviceAliasStore(
                settings=settings_service.portable_settings(self.data_dir)
            ),
            data_dir=self.data_dir,
            enable_tray=False,
        )
        try:
            requests = []
            window.quitRequested.connect(lambda: requests.append(True))
            window.show()
            window.tray_icon = TestTrayIcon(window)
            window.tray_menu = tray_service.SystemTrayMenu(parent=window)
            window.hide()
            window.quit_from_tray()
            self.wait_for(lambda: window._quit_finished)
            # 隐藏窗口上调用 close() 不会让 Qt 结束事件循环，退出必须由信号驱动。
            self.assertEqual(requests, [True])
            self.assertTrue(window._quit_finished)
            self.assertEqual(window.logs.entries[-1].message, "应用退出")
            # main() 在事件循环结束后还会再调一次，重复清理不应再写日志。
            window.quit_application()
            self.assertEqual(window.logs.entries[-1].message, "应用退出")
        finally:
            window._quit_requested = True
            window.close()
            window.deleteLater()

    def test_clearing_ipv4_target_resets_shared_state_and_count(self):
        targets = self.message.targets
        targets.target_input.setText("192.168.1.20")
        self.assertEqual(self.state.values["target"], "192.168.1.20")
        for edit in targets.target_input.segments:
            edit.clear()
        self.application.processEvents()
        self.assertEqual(targets.target_input.text(), "")
        self.assertEqual(self.state.values["target"], "")
        self.assertEqual(targets.target_count.text(), "0 个目标")
        self.assertFalse(any(edit.isError() for edit in targets.target_input.segments))
        shell = self.window.pages["shell"]
        self.assertEqual(shell.targets.target_input.text(), "")

    def test_file_page_busy_controls_and_empty_tree_visibility(self):
        page = self.window.pages["file"]
        self.assertTrue(page.tree.isHidden())
        source = self.temp_root / "忙碌测试.txt"
        source.write_text("内容", encoding="utf-8")
        page.set_file(source)
        self.application.processEvents()
        self.assertFalse(page.tree.isHidden())
        items = page._file_items()
        self.assertEqual(len(items), 1)
        items[0].setCheckState(0, Qt.Unchecked)
        page.set_busy(True, queueable=True)
        self.assertFalse(page.delete_button.isEnabled())
        self.assertFalse(page.footer.send_button.isEnabled())
        items[0].setCheckState(0, Qt.Checked)
        self.assertTrue(page.footer.send_button.isEnabled())
        self.assertFalse(page.delete_button.isEnabled())
        page.set_busy(False)
        self.assertTrue(page.delete_button.isEnabled())
        self.assertTrue(page.footer.send_button.isEnabled())
        page.select_all_checkbox.click()
        page.select_all_checkbox.click()
        for item in page._all_visible_items():
            item.setCheckState(0, Qt.Checked)
        page.remove_selected()
        self.assertTrue(page.tree.isHidden())

    def test_student_process_refresh_drops_stale_port_probe(self):
        page = self.window.pages["studentproc"]
        page.set_processes(
            [{"pid": 17600, "name": "StudentMain.exe", "ports": [4705], "path": ""}],
            port_owner=17600,
        )
        page.set_port_probe({17600: [4705]}, checked=True)
        self.assertIn("回环监听端口", page.detail.text())
        page.set_processes([], port_owner=0)
        self.assertNotIn("17600", page.detail.text())
        self.assertNotIn("回环监听端口", page.detail.text())

    def test_debug_page_fits_minimum_window_and_help_dialog_centers(self):
        self.window.resize(960, 640)
        self.window.show()
        self.window.show_page("debug")
        self.application.processEvents()
        page = self.window.pages["debug"]
        self.assertTrue(page.input.isVisible())
        self.assertGreaterEqual(
            page.input.mapTo(page, QPoint(0, 0)).y(),
            page.output.mapTo(page, QPoint(0, 0)).y() + page.output.height(),
        )
        for button in page.findChildren(PushButton):
            top_left = button.mapTo(page, QPoint(0, 0))
            self.assertGreaterEqual(top_left.x(), 0, button.text())
            self.assertLessEqual(
                top_left.x() + button.width(), page.width(), button.text()
            )
            self.assertGreaterEqual(button.width(), button.sizeHint().width())
        captured = {}

        def probe(dialog):
            captured["dialog"] = dialog
            captured["width"] = dialog.width()
            captured["height"] = dialog.height()
            captured["label_height"] = dialog.contentLabel.height()
            captured["needed"] = dialog.contentLabel.heightForWidth(
                dialog.contentLabel.width()
            )
            captured["pos"] = dialog.pos()
            return 0

        self.window.move(40, 40)
        self.application.processEvents()
        with patch.object(components.FluentDialog, "exec", probe):
            page.show_help()
        dialog = captured["dialog"]
        self.assertEqual(captured["width"], 620)
        self.assertGreaterEqual(captured["height"], 560)
        self.assertGreaterEqual(captured["label_height"], captured["needed"])
        expected = self.window.frameGeometry().center() - dialog.rect().center()
        bounds = dialog.screen().availableGeometry()
        expected.setX(
            min(
                max(expected.x(), bounds.left()),
                bounds.right() - dialog.width() + 1,
            )
        )
        expected.setY(
            min(
                max(expected.y(), bounds.top()),
                bounds.bottom() - dialog.height() + 1,
            )
        )
        self.assertEqual(captured["pos"], expected)

    def test_scan_result_view_logs_button_opens_logs_page(self):
        page = self.window.pages["scan"]
        with patch.object(self.window, "show_page") as show_page:
            page.footer.viewLogs.emit()
        show_page.assert_called_once_with("logs")

    def test_message_page_set_source_path_elides_and_shows_full_path(self):
        page = self.window.pages["message"]
        path = "C:/" + "很长的目录/" * 30 + "报表.txt"
        page.set_source_path(path)
        self.assertTrue(page.filename.isVisibleTo(page))
        self.assertEqual(page.filename.toolTip(), path)
        self.assertNotEqual(page.filename.text(), path)
        page.set_source_path("")
        self.assertTrue(page.filename.isHidden())
        self.assertEqual(page.filename.toolTip(), "")

    def test_dialog_long_command_content_wraps_within_height(self):
        service = gui.GuiService(self.window)
        long_plain = "很长的命令内容 " * 60
        dialog = service._dialog("确认", long_plain)
        try:
            dialog.show()
            self.application.processEvents()
            label = dialog.contentLabel
            self.assertEqual(dialog.width(), 520)
            self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))
            bottom = label.mapTo(dialog, QPoint(0, label.height())).y()
            top = dialog.buttonGroup.mapTo(dialog, QPoint(0, 0)).y()
            self.assertLessEqual(bottom, top)
        finally:
            dialog.deleteLater()
        unbroken = "A" * 400
        dialog = service._dialog("确认", unbroken)
        try:
            label = dialog.contentLabel
            self.assertLessEqual(label.minimumSizeHint().width(), label.width())
            self.assertGreaterEqual(label.heightForWidth(label.width()), 20)
        finally:
            dialog.deleteLater()

    def test_close_is_idempotent_after_quit_finished(self):
        self.window.show()
        self.window.quit_application()
        self.wait_for(lambda: self.window._quit_finished)
        exit_count = sum(
            1 for entry in self.window.logs.entries if entry.message == "应用退出"
        )
        self.window.close()
        self.application.processEvents()
        self.assertEqual(
            sum(1 for entry in self.window.logs.entries if entry.message == "应用退出"),
            exit_count,
        )

    def test_tray_disable_persists_close_behavior_and_reenable_restores_it(self):
        with patch.object(QSystemTrayIcon, "isSystemTrayAvailable", return_value=True):
            window = gui.MainWindow(
                alias_store=gui.DeviceAliasStore(
                    settings=settings_service.portable_settings(self.data_dir)
                ),
                data_dir=self.data_dir,
            )
            try:
                settings_page = window.pages["settings"]
                self.assertEqual(
                    window.close_behavior, settings_data.CLOSE_BEHAVIOR_TRAY
                )
                window._change_advanced_option("show_tray_icon", False)
                self.assertEqual(
                    window.close_behavior, settings_data.CLOSE_BEHAVIOR_QUIT
                )
                self.assertFalse(settings_page.close_behavior_switch.isChecked())
                self.assertEqual(
                    window.settings.value(settings_data.CLOSE_BEHAVIOR_SETTINGS_KEY),
                    settings_data.CLOSE_BEHAVIOR_QUIT,
                )
                window._change_advanced_option("show_tray_icon", True)
                self.assertEqual(
                    window.close_behavior, settings_data.CLOSE_BEHAVIOR_QUIT
                )
                self.assertFalse(settings_page.close_behavior_switch.isChecked())
                self.assertEqual(
                    window.settings.value(settings_data.CLOSE_BEHAVIOR_SETTINGS_KEY),
                    settings_data.CLOSE_BEHAVIOR_QUIT,
                )
            finally:
                window._quit_requested = True
                window.close()
                window.deleteLater()

    def test_clear_data_rebinds_crash_logging_and_relaunch(self):
        with (
            patch.object(gui.Crash, "close"),
            patch.object(gui.Crash, "install"),
            patch.object(gui.Crash, "rebind_exception_logging") as rebind,
        ):
            self.window.clear_data()
        rebind.assert_called()
        self.assertIs(rebind.call_args.args[0], self.window.logs)
        self.assertEqual(rebind.call_args.args[1], self.window.restart_after_crash)

    def test_rejected_debug_command_keeps_input_and_history(self):
        page = self.window.pages["debug"]
        page._clear_output()
        page._history.clear()
        page.input.setText("version")
        with patch.object(self.window._classroom_service, "busy", return_value=True):
            page._submit()
        self.application.processEvents()
        self.assertEqual(page.input.text(), "version")
        self.assertEqual(page._history, [])
        self.assertIn("课堂助手正在执行操作", page.output.toPlainText())
        page.record_command("version")
        self.assertEqual(page.input.text(), "")
        self.assertEqual(page._history, ["version"])


class UsageNoticeTests(unittest.TestCase):
    """校验启动时的使用须知：首次询问、逐字确认与记录持久化。"""

    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])
        startup.configure_application(cls.application)

    def setUp(self):
        self.temp_root = TEST_ROOT / self._testMethodName.replace("/", "_")
        shutil.rmtree(self.temp_root, ignore_errors=True)
        self.temp_root.mkdir(parents=True, exist_ok=True)
        self.addCleanup(lambda: shutil.rmtree(self.temp_root, ignore_errors=True))
        self.settings = settings_service.portable_settings(self.temp_root)

    def _answer_notice(self, answer):
        """模拟用户在对话框中逐字输入确认语句，返回对话框退出码。"""
        seen = {}

        def probe(dialog):
            field = dialog.findChild(LineEdit)
            seen["initially_enabled"] = dialog.yesButton.isEnabled()
            field.setText("我同意")
            seen["wrong_enabled"] = dialog.yesButton.isEnabled()
            field.setText(startup.USAGE_NOTICE_CONFIRM_PHRASE)
            seen["matched_enabled"] = dialog.yesButton.isEnabled()
            return answer

        with patch.object(startup.FluentDialog, "exec", probe):
            accepted = startup.confirm_usage_notice(self.settings)
        return accepted, seen

    def test_notice_requires_exact_confirmation_phrase(self):
        accepted, seen = self._answer_notice(1)
        self.assertTrue(accepted)
        # 初始不可点，输错不可点，逐字输入后才允许继续。
        self.assertFalse(seen["initially_enabled"])
        self.assertFalse(seen["wrong_enabled"])
        self.assertTrue(seen["matched_enabled"])
        self.assertIn("授权", startup.USAGE_NOTICE_TEXT)
        self.assertIn("恶意使用", startup.USAGE_NOTICE_TEXT)
        # 声明正文里不再保留“点击按钮即表示同意”的说明。
        self.assertNotIn("点击“同意并继续”", startup.USAGE_NOTICE_TEXT)

    def test_declining_keeps_the_notice_for_next_launch(self):
        accepted, _ = self._answer_notice(0)
        self.assertFalse(accepted)
        self.assertFalse(startup.usage_notice_accepted(self.settings))

    def test_accepting_is_recorded_in_settings_file(self):
        accepted, _ = self._answer_notice(1)
        self.assertTrue(accepted)
        self.assertTrue(startup.usage_notice_accepted(self.settings))
        reloaded = settings_service.portable_settings(self.temp_root)
        self.assertTrue(
            reloaded.value(settings_data.USAGE_NOTICE_ACCEPTED_SETTINGS_KEY, False)
        )

    def test_confirmation_phrase_shows_above_and_inside_the_field(self):
        captured = {}

        def probe(dialog):
            phrases = [
                label.text()
                for label in dialog.findChildren(CaptionLabel)
                if startup.USAGE_NOTICE_CONFIRM_PHRASE in label.text()
            ]
            captured["prompt"] = bool(phrases)
            captured["placeholder"] = dialog.findChild(LineEdit).placeholderText()
            return 0

        with patch.object(startup.FluentDialog, "exec", probe):
            startup.confirm_usage_notice(self.settings)
        self.assertTrue(captured["prompt"])
        self.assertEqual(captured["placeholder"], startup.USAGE_NOTICE_CONFIRM_PHRASE)

    def test_notice_content_is_copyable(self):
        captured = {}

        def probe(dialog):
            captured["copyable"] = bool(
                dialog.contentLabel.textInteractionFlags()
                & Qt.TextInteractionFlag.TextSelectableByMouse
            )
            return 0

        with patch.object(startup.FluentDialog, "exec", probe):
            startup.confirm_usage_notice(self.settings)
        self.assertTrue(captured["copyable"])

    def test_startup_stops_when_notice_is_declined(self):
        with (
            patch.object(startup, "QApplication"),
            patch.object(startup, "configure_application"),
            patch.object(startup, "SingleInstance") as instance_class,
            patch.object(startup, "usage_notice_accepted", return_value=False),
            patch.object(startup, "confirm_usage_notice", return_value=False) as notice,
            patch.object(startup, "MainWindow") as window_class,
            patch.object(startup, "Crash"),
        ):
            self.assertEqual(startup.main(), 0)
        notice.assert_called_once()
        window_class.assert_not_called()
        instance_class.return_value.close.assert_called_once_with()

    def test_startup_skips_notice_when_already_accepted(self):
        with (
            patch.object(startup, "QApplication"),
            patch.object(startup, "configure_application"),
            patch.object(startup, "SingleInstance"),
            patch.object(startup, "usage_notice_accepted", return_value=True),
            patch.object(startup, "confirm_usage_notice") as notice,
            patch.object(startup, "install_exception_logging"),
            patch.object(startup, "Crash"),
            patch.object(startup, "MainWindow") as window_class,
        ):
            startup.main()
        notice.assert_not_called()
        window_class.return_value.show.assert_called_once_with()

    def test_startup_opens_window_after_agreement(self):
        with (
            patch.object(startup, "QApplication"),
            patch.object(startup, "configure_application"),
            patch.object(startup, "SingleInstance"),
            patch.object(startup, "usage_notice_accepted", return_value=False),
            patch.object(startup, "confirm_usage_notice", return_value=True),
            patch.object(startup, "install_exception_logging"),
            patch.object(startup, "Crash"),
            patch.object(startup, "MainWindow") as window_class,
        ):
            startup.main()
        window_class.return_value.show.assert_called_once_with()

    def test_startup_crash_relaunch_skips_single_instance(self):
        with (
            patch.object(startup, "QApplication") as application_class,
            patch.object(startup, "configure_application"),
            patch.object(startup, "SingleInstance") as instance_class,
            patch.object(startup, "usage_notice_accepted", return_value=True),
            patch.object(startup, "install_exception_logging"),
            patch.object(startup, "Crash"),
            patch.object(startup, "MainWindow") as window_class,
            patch.object(startup, "create_splash", return_value=None),
        ):
            application_class.return_value.exec.return_value = 0
            self.assertEqual(startup.main(notice="crash", skip_single_instance=True), 0)
        instance_class.assert_called_once()
        instance_class.return_value.acquire_later.assert_called_once_with()
        window_class.return_value.show.assert_called_once_with()
        window_class.return_value._notify.assert_not_called()
        warning_call = window_class.return_value.logs.warning.call_args
        self.assertIsNotNone(warning_call)
        self.assertEqual(warning_call.kwargs["event"], "application.crash_restart")

    def test_startup_shows_splash_before_event_loop(self):
        with (
            patch.object(startup, "QApplication"),
            patch.object(startup, "configure_application"),
            patch.object(startup, "SingleInstance"),
            patch.object(startup, "usage_notice_accepted", return_value=True),
            patch.object(startup, "confirm_usage_notice", return_value=True),
            patch.object(startup, "install_exception_logging"),
            patch.object(startup, "Crash"),
            patch.object(startup, "MainWindow"),
            patch.object(startup, "create_splash") as create,
        ):
            startup.main()
        # 遮罩必须围绕主窗口创建并启动，否则界面会在搭建期间露出半成品。
        create.assert_called_once()
        create.return_value.start.assert_called_once_with()


class SplashScreenTests(unittest.TestCase):
    """校验启动遮罩：图标、文字、跟随尺寸与关闭时机。"""

    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])
        startup.configure_application(cls.application)

    def setUp(self):
        setTheme(Theme.LIGHT)
        self.parent = QWidget()
        self.parent.resize(1180, 780)
        self.parent.show()
        self.addCleanup(self.dispose_parent)

    def dispose_parent(self):
        """在本用例内完成父窗口销毁，不把待删除对象留给后续测试。"""
        self.parent.close()
        self.parent.deleteLater()
        QCoreApplication.sendPostedEvents(self.parent, QEvent.Type.DeferredDelete)

    def dispose_splash(self, screen):
        """先停止循环动画与计时器，再完成遮罩的延迟删除。"""
        screen.finish()
        self.assertFalse(screen.progress.isStarted())
        self.assertFalse(screen._timer.isActive())
        screen.deleteLater()
        QCoreApplication.sendPostedEvents(screen, QEvent.Type.DeferredDelete)

    def create(self, **kwargs):
        screen = splash.create_splash(self.parent, **kwargs)
        self.addCleanup(self.dispose_splash, screen)
        return screen

    def test_splash_uses_project_icon_and_hides_title_bar(self):
        screen = self.create()
        screen.start()
        self.application.processEvents()
        # 库自带的标题栏会露出最小化/最大化/关闭按钮，遮罩必须盖掉。
        self.assertFalse(screen.titleBar.isVisible())
        self.assertFalse(screen.icon().isNull())
        self.assertEqual(screen.iconSize(), splash.AppSplashScreen.ICON_SIZE)
        self.assertEqual(screen.title_label.text(), gui.APP_NAME)
        self.assertEqual(screen.version_label.text(), version_text())
        self.assertTrue(screen.isVisible())

    def test_splash_typography_matches_winui_ramp(self):
        screen = self.create()
        screen.start()
        self.application.processEvents()
        self.assertEqual(screen.title_label.font().pixelSize(), 28)
        self.assertIn(
            theme.TEXT_FILL_COLORS["primary"][0].lower(),
            screen.title_label.styleSheet().lower(),
        )
        for label in (screen.version_label, screen.status_label):
            self.assertEqual(label.font().pixelSize(), 12)
            self.assertIn(
                theme.TEXT_FILL_COLORS["secondary"][0].lower(),
                label.styleSheet().lower(),
            )

    def test_splash_follows_parent_size(self):
        screen = self.create()
        screen.start()
        self.application.processEvents()
        self.assertEqual(screen.size(), self.parent.size())
        self.parent.resize(980, 640)
        self.application.processEvents()
        self.assertEqual(screen.size(), self.parent.size())
        # 图标与文字都必须落在遮罩内，缩小时不能被裁到外面。
        for widget in (
            screen.iconWidget,
            screen.title_label,
            screen.version_label,
            screen.status_label,
            screen.progress,
        ):
            self.assertGreaterEqual(widget.geometry().top(), 0, widget.objectName())
            self.assertLessEqual(widget.geometry().bottom(), screen.height())

    def test_splash_finish_is_idempotent(self):
        screen = self.create(minimum_duration=10_000)
        screen.start()
        self.application.processEvents()
        self.assertFalse(screen.is_finished())
        screen.finish()
        self.assertTrue(screen.is_finished())
        self.assertFalse(screen.isVisible())
        # 再调一次不应抛异常，也不应重复关闭。
        screen.finish()
        self.assertTrue(screen.is_finished())

    def test_splash_closes_after_minimum_duration(self):
        screen = self.create(minimum_duration=10)
        screen.start()
        self.assertTrue(screen._timer.isActive())
        # 直接让定时器到期，等价于等满最短停留时间；真实等待要在事件循环里
        # 空转，进度条的循环动画与嵌套循环叠加会偶发崩在 Qt 内部。
        screen._timer.timeout.emit()
        self.assertTrue(screen.is_finished())
        self.assertFalse(screen.isVisible())

    def test_create_splash_ignores_non_widget(self):
        # 测试会把主窗口整体替换成替身，此时不应尝试创建遮罩。
        self.assertIsNone(splash.create_splash(object()))


class SingleInstanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault(
            "QT_QPA_PLATFORM", "windows" if sys.platform == "win32" else "offscreen"
        )
        cls.application = QApplication.instance() or QApplication([])

    def test_second_instance_notifies_primary(self):
        key = "NeoJiYuTrainer-test-%d" % id(self)
        primary = startup.SingleInstance(key)
        secondary = startup.SingleInstance(key)
        try:
            self.assertTrue(primary.acquire())
            activations = []
            primary.activationRequested.connect(lambda: activations.append(True))
            self.assertFalse(secondary.acquire())
            deadline = time.monotonic() + 3
            while not activations and time.monotonic() < deadline:
                QTest.qWait(10)
            self.assertEqual(activations, [True])
        finally:
            primary.close()
            secondary.close()
            # 普通 processEvents 不处理 DeferredDelete；在所属 GUI 线程
            # 销毁实例及其子服务，避免网络对象跨用例残留。
            primary.deleteLater()
            secondary.deleteLater()
            QCoreApplication.sendPostedEvents(primary, QEvent.Type.DeferredDelete)
            QCoreApplication.sendPostedEvents(secondary, QEvent.Type.DeferredDelete)
            self.application.processEvents()

    def test_elevated_secondary_warns_non_admin_primary(self):
        key = "NeoJiYuTrainer-test-elevated-%d" % id(self)
        primary = startup.SingleInstance(key)
        try:
            warnings = []
            primary.elevatedActivation.connect(lambda: warnings.append(True))

            class _Conn:
                def readAll(self):
                    return b"show:admin"

            with patch.object(startup.Privileges, "is_admin", return_value=False):
                primary._read_activation(_Conn())
            self.assertEqual(warnings, [True])
            self.assertTrue(primary.elevated_pending)

            with patch.object(startup.Privileges, "is_admin", return_value=True):
                primary._read_activation(_Conn())
            self.assertEqual(warnings, [True])
        finally:
            primary.deleteLater()
            QCoreApplication.sendPostedEvents(primary, QEvent.Type.DeferredDelete)
            self.application.processEvents()

    def test_acquire_does_not_remove_live_server_when_listen_fails(self):
        key = "NeoJiYuTrainer-test-live-%d" % id(self)
        instance = startup.SingleInstance(key)

        class _FailedServer:
            removeServer = Mock()

            class SocketOption:
                OtherAccessOption = 0

            def __init__(self, parent):
                self.parent = parent

            def setSocketOptions(self, option):
                pass

            def listen(self, name):
                return False

            def deleteLater(self):
                pass

        with (
            patch.object(startup, "QLocalServer", _FailedServer),
            patch.object(startup.QLocalServer, "removeServer") as remove,
            patch.object(instance, "notify_existing", side_effect=[False, True]),
        ):
            self.assertFalse(instance.acquire())
        self.assertTrue(instance.existing)
        self.assertFalse(instance.primary)
        remove.assert_not_called()

    def test_acquire_later_waits_for_live_instance_without_removing_server(self):
        key = "NeoJiYuTrainer-test-later-%d" % id(self)
        instance = startup.SingleInstance(key)

        class _FailedServer:
            removeServer = Mock()

            class SocketOption:
                OtherAccessOption = 0

            def __init__(self, parent):
                self.parent = parent

            def setSocketOptions(self, option):
                pass

            def listen(self, name):
                return False

            def deleteLater(self):
                pass

        with (
            patch.object(startup, "QLocalServer", _FailedServer),
            patch.object(startup.QLocalServer, "removeServer") as remove,
            patch.object(instance, "notify_existing", return_value=True),
        ):
            self.assertFalse(instance._listen())
        self.assertFalse(instance.primary)
        remove.assert_not_called()

    def test_single_instance_key_is_user_specific(self):
        key = startup.single_instance_key()
        self.assertIn(startup.SINGLE_INSTANCE_KEY, key)
        # Windows 上按登录会话隔离，SMAA 提权与未提权实例共用同一个键。
        if sys.platform == "win32":
            self.assertRegex(key, r"-s\d+$")


class TestTrayIcon(QSystemTrayIcon):
    """不依赖真实 Windows 通知区域的测试托盘图标。"""

    def __init__(self, parent):
        super().__init__(parent)
        self.messages = []
        self.hideCount = 0

    def show(self):
        pass

    def hide(self):
        self.hideCount += 1

    def showMessage(self, *args, **kwargs):
        self.messages.append((args, kwargs))


if __name__ == "__main__":
    unittest.main()
