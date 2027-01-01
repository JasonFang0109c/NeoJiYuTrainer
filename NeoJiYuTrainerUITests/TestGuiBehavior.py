# SPDX-License-Identifier: GPL-3.0-or-later
"""界面行为回归：主题语气色、调试延迟回调、日志轮转与任务清理。"""

import os
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault(
    "QT_QPA_PLATFORM", "windows" if sys.platform == "win32" else "offscreen"
)

from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt, Signal
from PySide6.QtGui import QFont, QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QLabel,
    QSizePolicy,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
    QTreeWidget,
    QTreeWidgetItem,
    QWidget,
)
from qfluentwidgets import CaptionLabel, InfoBar, Theme, setTheme

import NeoJiYuTrainer.Shared.Logs.Files as log_files
import NeoJiYuTrainerUI.Features.Debug.Service as debug_ui_service
import NeoJiYuTrainerUI.Gui.Application as startup
import NeoJiYuTrainerUI.Gui.Theme as theme
import NeoJiYuTrainerUI.Gui.Workers.Service as workers_service
from NeoJiYuTrainerUI.Features.Classroom.Page import (
    ClassroomGuardPage,
    ClassroomPasswordPage,
)
from NeoJiYuTrainerUI.Features.Classroom.Service import _guard_stop_task
from NeoJiYuTrainerUI.Features.Debug.Page import DebugPage
from NeoJiYuTrainerUI.Features.Logs.Data import LogStore
from NeoJiYuTrainerUI.Features.Logs.Page import LogPage
from NeoJiYuTrainerUI.Features.Names.Page import AliasPage
from NeoJiYuTrainerUI.Features.Scan.Page import ScanPage
from NeoJiYuTrainerUI.Gui.Service import GuiService
from NeoJiYuTrainerUI.Gui.Widgets.Common import (
    FluentComboBox,
    FluentDialog,
    TaskFooter,
)
from NeoJiYuTrainerUI.Gui.Widgets.Page import (
    BodyTableItemDelegate,
    CompactTreeItemDelegate,
    ResizableHeader,
    table_widget,
)


class _QtCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self):
        setTheme(Theme.LIGHT)
        guard = patch.object(
            socket, "socket", side_effect=AssertionError("禁止真实网络通信")
        )
        guard.start()
        self.addCleanup(guard.stop)
        self.addCleanup(setTheme, Theme.LIGHT)

    def dispose(self, widget):
        widget.hide()
        widget.deleteLater()
        QCoreApplication.sendPostedEvents(widget, QEvent.Type.DeferredDelete)

    def color_of(self, widget):
        style = widget.styleSheet()
        return style.split("color:", 1)[1].split(";", 1)[0].strip().lower()


class ThemeToneTests(_QtCase):
    def test_secondary_text_color_matches_winui_and_follows_theme(self):
        label = CaptionLabel("说明")
        self.addCleanup(self.dispose, label)
        theme.apply_text_color(label, "secondary")
        self.assertIn("color:#9e000000", label.styleSheet().lower().replace(" ", ""))
        self.assertEqual(theme.qss_color(theme.text_color("primary")), "#e4000000")
        setTheme(Theme.DARK)
        self.assertIn("color:#c5ffffff", label.styleSheet().lower().replace(" ", ""))
        self.assertEqual(
            theme.TONE_COLORS["neutral"], theme.TEXT_FILL_COLORS["secondary"]
        )

    def test_table_and_tree_delegates_use_body_font_and_primary_color(self):
        table = QTableWidget(1, 1)
        self.addCleanup(self.dispose, table)
        table.setItem(0, 0, QTableWidgetItem("x"))
        option = QStyleOptionViewItem()
        BodyTableItemDelegate(table).initStyleOption(option, table.model().index(0, 0))
        self.assertEqual(option.font.pixelSize(), theme.BODY_FONT_PIXELS)
        self.assertEqual(
            option.palette.color(QPalette.ColorRole.Text),
            theme.text_color("primary"),
        )

        tree = QTreeWidget()
        self.addCleanup(self.dispose, tree)
        tree.addTopLevelItem(QTreeWidgetItem(["x"]))
        option = QStyleOptionViewItem()
        CompactTreeItemDelegate(tree).initStyleOption(option, tree.model().index(0, 0))
        self.assertEqual(option.font.pixelSize(), theme.BODY_FONT_PIXELS)
        self.assertEqual(
            option.palette.color(QPalette.ColorRole.Text),
            theme.text_color("primary"),
        )

    def test_tone_helper_refreshes_when_theme_changes(self):
        label = QLabel()
        self.addCleanup(self.dispose, label)
        theme.apply_tone(label, "ok")
        self.assertEqual(self.color_of(label), theme.tone_color("ok").name().lower())
        setTheme(Theme.DARK)
        theme.refresh_tone(label)
        self.assertEqual(self.color_of(label), theme.tone_color("ok").name().lower())

    def test_pages_follow_theme_change(self):
        scan = ScanPage()
        self.addCleanup(self.dispose, scan)
        scan.set_hosts([{"ip": "10.0.0.1", "mac": "AA"}], total=1)

        class _AliasStore(QObject):
            changed = Signal()
            load_error = ""

            def items(self):
                return []

            def match(self, _target):
                return None

        names = AliasPage(SimpleNamespace(aliases=_AliasStore()))
        self.addCleanup(self.dispose, names)
        names._set_status("读取失败", error=True)
        guard = ClassroomGuardPage()
        self.addCleanup(self.dispose, guard)
        guard.set_guard_state(True, 5, 17600, "钩子 2/42")
        password = ClassroomPasswordPage()
        self.addCleanup(self.dispose, password)
        password.set_password({"password": "123", "source": "plain", "error": ""})
        widgets = [
            (scan.count_label, "ok"),
            (names.status, "error"),
            (guard.guard_status, "ok"),
            (password.password_label, "ok"),
        ]
        setTheme(Theme.DARK)
        for widget, tone in widgets:
            self.assertIn(
                theme.tone_color(tone).name().lower(),
                widget.styleSheet().lower(),
                widget.objectName(),
            )


class ComponentTypographyTests(_QtCase):
    def test_fluent_dialog_matches_content_dialog_typography(self):
        dialog = FluentDialog("标题", "正文")
        self.addCleanup(self.dispose, dialog)
        dialog.show()
        self.application.processEvents()
        self.assertTrue(dialog.windowTitleLabel.isHidden())
        self.assertTrue(dialog.contentLabel.wordWrap())
        self.assertEqual(dialog.titleLabel.font().pixelSize(), 20)
        self.assertEqual(dialog.titleLabel.font().weight(), QFont.Weight.DemiBold)
        self.assertEqual(dialog.contentLabel.font().pixelSize(), theme.BODY_FONT_PIXELS)
        self.assertEqual(dialog.contentLabel.font().weight(), QFont.Weight.Normal)
        self.assertIn(
            "#e4000000", dialog.titleLabel.styleSheet().lower().replace(" ", "")
        )
        self.assertIn(
            "#e4000000", dialog.contentLabel.styleSheet().lower().replace(" ", "")
        )
        self.assertIn("#e4000000", dialog.cancelButton.styleSheet().lower())
        setTheme(Theme.DARK)
        self.application.processEvents()
        self.assertIn(
            "#ffffffff", dialog.titleLabel.styleSheet().lower().replace(" ", "")
        )
        self.assertIn(
            "#ffffffff", dialog.contentLabel.styleSheet().lower().replace(" ", "")
        )
        self.assertIn("#ffffffff", dialog.cancelButton.styleSheet().lower())

    def test_info_bar_title_and_content_match_winui_typography(self):
        window = QWidget()
        self.addCleanup(self.dispose, window)
        window.close_after_task = False
        window.resize(900, 600)
        window.show()
        GuiService(window)._notify("标题", "内容", "信息")
        self.application.processEvents()
        bars = window.findChildren(InfoBar)
        self.assertTrue(bars)
        bar = bars[-1]
        self.addCleanup(self.dispose, bar)
        self.assertEqual(bar.titleLabel.font().pixelSize(), theme.BODY_FONT_PIXELS)
        self.assertEqual(bar.titleLabel.font().weight(), QFont.Weight.DemiBold)
        self.assertEqual(bar.contentLabel.font().pixelSize(), theme.BODY_FONT_PIXELS)
        self.assertEqual(bar.contentLabel.font().weight(), QFont.Weight.Normal)
        self.assertIn("#e4000000", bar.titleLabel.styleSheet().lower().replace(" ", ""))
        self.assertIn(
            "#e4000000", bar.contentLabel.styleSheet().lower().replace(" ", "")
        )
        setTheme(Theme.DARK)
        self.application.processEvents()
        self.assertIn("#ffffffff", bar.titleLabel.styleSheet().lower().replace(" ", ""))
        self.assertIn(
            "#ffffffff", bar.contentLabel.styleSheet().lower().replace(" ", "")
        )

    def test_table_and_tree_headers_use_body_font_and_primary_color(self):
        table = table_widget(["目标", "备注名"], None)
        self.addCleanup(self.dispose, table)
        header = table.horizontalHeader()
        self.assertIsInstance(header, ResizableHeader)
        self.assertTrue(
            header.defaultAlignment() & Qt.AlignmentFlag.AlignLeft,
            "表头默认左对齐",
        )
        style = header.styleSheet().lower().replace(" ", "")
        self.assertIn("font:14px", style)
        self.assertIn("color:#e4000000", style)
        self.assertIn("padding-left:16px", style)
        setTheme(Theme.DARK)
        self.application.processEvents()
        style = header.styleSheet().lower().replace(" ", "")
        self.assertIn("font:14px", style)
        self.assertIn("color:#ffffffff", style)

    def test_debug_console_uses_monospace_input_and_theme_aware_output(self):
        page = DebugPage()
        self.addCleanup(self.dispose, page)
        page.show()
        self.application.processEvents()
        self.assertEqual(page.input.font().pixelSize(), theme.BODY_FONT_PIXELS)
        self.assertIn(page.input.font().families()[0], theme.MONOSPACE_FONT_FAMILIES)
        page._clear_output()
        page.append_output("info", "普通输出")
        page.append_output("warning", "警告输出")
        page.append_output("error", "错误输出")

        def output_colors():
            doc = page.output.document()
            colors = []
            for index in range(doc.blockCount()):
                block = doc.findBlockByNumber(index)
                iterator = block.begin()
                while iterator != block.end():
                    fragment = iterator.fragment()
                    if fragment.isValid() and fragment.text().strip():
                        colors.append(
                            fragment.charFormat().foreground().color().getRgb()
                        )
                        break
                    iterator += 1
            return colors

        expected_light = [
            theme.text_color("primary").getRgb(),
            theme.tone_color("warning").getRgb(),
            theme.tone_color("error").getRgb(),
        ]
        self.assertEqual(output_colors(), expected_light)
        setTheme(Theme.DARK)
        self.application.processEvents()
        expected_dark = [
            theme.text_color("primary").getRgb(),
            theme.tone_color("warning").getRgb(),
            theme.tone_color("error").getRgb(),
        ]
        self.assertEqual(output_colors(), expected_dark)
        self.assertNotEqual(expected_light[0], expected_dark[0])
        page.clear_button.click()
        self.assertEqual(page.output.toPlainText(), "")


class ComboBoxWidthTests(_QtCase):
    def test_width_fits_current_text_with_equal_margins(self):
        combo = FluentComboBox()
        self.addCleanup(self.dispose, combo)
        combo.addItems(["浅色", "跟随系统", "默认（橙色）"])
        combo.setCurrentIndex(0)
        short_width = combo.width()
        text_width = combo.fontMetrics().horizontalAdvance(combo.text())
        self.assertEqual(combo.width(), combo.sizeHint().width())
        self.assertEqual(combo.width(), max(64, text_width + 46))
        # 左边距 12，文字与右侧箭头间距也为 12。
        self.assertEqual(combo.width() - 34 - text_width, 12)
        combo.setCurrentIndex(1)
        self.assertGreater(combo.width(), short_width)
        self.assertEqual(combo.width(), combo.sizeHint().width())
        self.assertEqual(
            combo.width(), combo.fontMetrics().horizontalAdvance("跟随系统") + 46
        )
        combo.setCurrentIndex(0)
        self.assertEqual(combo.width(), short_width)
        combo.addItem("A")
        combo.setCurrentIndex(combo.count() - 1)
        self.assertEqual(combo.width(), 64)
        self.assertEqual(
            combo.sizePolicy().horizontalPolicy(), QSizePolicy.Policy.Fixed
        )
        qss = (combo.property("lightCustomQss") or "") + (
            combo.property("darkCustomQss") or ""
        )
        self.assertEqual(qss.count("padding: 5px 33px 6px 11px"), 2)


class UsageNoticeDataDirTests(_QtCase):
    def test_declining_notice_does_not_create_data_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            data_dir = Path(directory) / "Data"
            with (
                patch.object(startup, "portable_data_dir", return_value=data_dir),
                patch.object(startup, "QApplication"),
                patch.object(startup, "configure_application"),
                patch.object(startup, "SingleInstance") as instance,
                patch.object(startup, "usage_notice_accepted", return_value=False),
                patch.object(
                    startup, "confirm_usage_notice", return_value=False
                ) as notice,
                patch.object(startup, "migrate_legacy_logs") as migrate,
                patch.object(startup, "Crash") as crash,
                patch.object(startup, "MainWindow") as window,
            ):
                self.assertEqual(startup.main(), 0)
            notice.assert_called_once()
            migrate.assert_not_called()
            crash.install.assert_not_called()
            window.assert_not_called()
            instance.return_value.close.assert_called_once_with()
            self.assertFalse(data_dir.exists())


class _Signal:
    def __init__(self):
        self.slots = []

    def connect(self, slot, *_args):
        self.slots.append(slot)


class _DebugWorker:
    def __init__(self, *args, **kwargs):
        self.args = args
        self.completed = _Signal()
        self.failed = _Signal()
        self.finished = _Signal()
        self.started = False
        self.deleted = False
        self.running = True
        self.succeed_start = True

    def setObjectName(self, _name):
        pass

    def start(self):
        self.started = self.succeed_start
        self.running = self.succeed_start

    def isRunning(self):
        return self.running

    def isFinished(self):
        return False

    def deleteLater(self):
        self.deleted = True


class DebugGuiServiceTests(_QtCase):
    class _Page:
        def __init__(self):
            self.busy = []
            self.outputs = []

        def set_busy(self, value):
            self.busy.append(bool(value))

        def append_output(self, level, text):
            self.outputs.append((level, text))

    class _Classroom:
        def __init__(self):
            self.cleared = 0
            self.busy_value = False
            self.paused = 0
            self.resumed = 0

        def busy(self):
            return self.busy_value

        def debug_guard_sessions(self):
            return ()

        def debug_clear_guard(self):
            self.cleared += 1

        def pause_guard_monitoring(self):
            self.paused += 1

        def resume_guard_monitoring(self):
            self.resumed += 1

    class _Logs:
        def __init__(self):
            self.entries = []

        def info(self, category, message, details=""):
            self.entries.append(("info", message))

        def warning(self, category, message, details=""):
            self.entries.append(("warning", message))

        def error(self, category, message, details=""):
            self.entries.append(("error", message))

    class _Window(QObject):
        def __init__(self):
            super().__init__()
            self.logs = DebugGuiServiceTests._Logs()
            self.pages = {"debug": DebugGuiServiceTests._Page()}
            self._classroom_service = DebugGuiServiceTests._Classroom()
            self.data_dir = "D:/Data"
            self.refreshed = []
            self.hidden = 0
            self.quit = 0
            self.page_shown = []
            self.url_opened = []

        def _confirm(self, *_args):
            return True

        def refresh_student_processes(self, _source):
            self.refreshed.append(_source)

        def hide(self):
            self.hidden += 1

        def quit_application(self):
            self.quit += 1

        def show_page(self, path):
            self.page_shown.append(path)

    def test_context_callbacks_are_deferred_until_ui_invoked(self):
        window = self._Window()
        self.addCleanup(self.dispose, window)
        workers = []

        def factory(*args, **kwargs):
            worker = _DebugWorker(*args, **kwargs)
            workers.append(worker)
            return worker

        service = debug_ui_service.DebugGuiService(window)
        with patch.object(debug_ui_service, "TaskWorker", side_effect=factory):
            service.execute("ping")
        self.assertEqual(len(workers), 1)
        self.assertTrue(workers[0].started)
        context = workers[0].args[2] if hasattr(workers[0], "args") else None
        # TaskWorker 位置参数为 (function, line, context)；替身保存参数供检查。
        self.assertIsNotNone(context)
        deferred = []
        service.uiCall.connect(deferred.append, Qt.ConnectionType.DirectConnection)
        context.on_guard_stopped()
        context.open_page("settings")
        context.hide_window()
        context.quit_app()
        context.refresh_student()
        self.assertEqual(window._classroom_service.cleared, 0)
        self.assertEqual(window.hidden, 0)
        self.assertEqual(window.quit, 0)
        self.assertEqual(window.refreshed, [])
        self.assertEqual(window.page_shown, [])
        self.assertEqual(len(deferred), 5)
        for callback in deferred:
            callback()
        self.assertEqual(window._classroom_service.cleared, 1)
        self.assertEqual(window.hidden, 1)
        self.assertEqual(window.quit, 1)
        self.assertEqual(window.refreshed, ["debug"])
        self.assertEqual(window.page_shown, ["settings"])

    def test_worker_start_failure_restores_page(self):
        window = self._Window()
        self.addCleanup(self.dispose, window)
        worker = _DebugWorker()
        worker.succeed_start = False
        service = debug_ui_service.DebugGuiService(window)
        with patch.object(debug_ui_service, "TaskWorker", return_value=worker):
            service.execute("ping")
        self.assertFalse(worker.started)
        self.assertFalse(service.busy())
        self.assertEqual(window.pages["debug"].busy, [True, False])
        self.assertTrue(worker.deleted)
        self.assertTrue(
            any("未能创建" in text for _, text in window.pages["debug"].outputs)
        )

    def test_guard_command_pauses_and_resumes_monitoring(self):
        window = self._Window()
        self.addCleanup(self.dispose, window)
        worker = _DebugWorker()
        service = debug_ui_service.DebugGuiService(window)
        with patch.object(debug_ui_service, "TaskWorker", return_value=worker):
            service.execute("ss")
        self.assertEqual(window._classroom_service.paused, 1)
        self.assertEqual(window._classroom_service.resumed, 0)
        with patch.object(
            debug_ui_service.QTimer,
            "singleShot",
            side_effect=lambda _delay, callback: callback(),
        ):
            service._finished(worker)
        self.assertEqual(window._classroom_service.resumed, 1)

    def test_guard_command_start_failure_resumes_monitoring(self):
        window = self._Window()
        self.addCleanup(self.dispose, window)
        worker = _DebugWorker()
        worker.succeed_start = False
        service = debug_ui_service.DebugGuiService(window)
        with patch.object(debug_ui_service, "TaskWorker", return_value=worker):
            service.execute("ckend")
        self.assertEqual(window._classroom_service.paused, 1)
        self.assertEqual(window._classroom_service.resumed, 1)
        self.assertFalse(service.busy())

    def test_resume_monitoring_runs_during_followup_command(self):
        window = self._Window()
        self.addCleanup(self.dispose, window)
        worker = _DebugWorker()
        service = debug_ui_service.DebugGuiService(window)
        scheduled = []
        with (
            patch.object(debug_ui_service, "TaskWorker", return_value=worker),
            patch.object(
                debug_ui_service.QTimer,
                "singleShot",
                side_effect=lambda _delay, callback: scheduled.append(callback),
            ),
        ):
            service.execute("ss")
            service._finished(worker)
        service._worker = object()
        for callback in scheduled:
            callback()
        self.assertEqual(window._classroom_service.resumed, 1)

    def test_exit_command_quits_only_through_context_callback(self):
        window = self._Window()
        self.addCleanup(self.dispose, window)
        service = debug_ui_service.DebugGuiService(window)
        service._done("exit", {"ok": True, "message": "正在退出程序", "action": "exit"})
        self.assertEqual(window.quit, 0)
        self.assertIn(("info", "调试命令执行完成"), window.logs.entries)


class LogBehaviorTests(_QtCase):
    def setUp(self):
        super().setUp()
        Path("Build").mkdir(exist_ok=True)
        self._temp = tempfile.TemporaryDirectory(dir="Build")
        self.addCleanup(self._temp.cleanup)
        self.log_directory = Path(self._temp.name)

    def test_rotation_checked_on_first_open(self):
        old = LogStore(log_directory=self.log_directory, minimum_level="INFO")
        old.info("应用", "旧记录内容足够长用于超过阈值")
        log_path = old.log_path
        old.close()
        size = log_path.stat().st_size
        with patch.object(log_files, "LOG_MAX_BYTES", max(1, size - 1)):
            store = LogStore(log_directory=self.log_directory, minimum_level="INFO")
            self.addCleanup(store.close)
            store.info("应用", "新记录")
        backup = log_path.with_name("%s-old1.jsonl" % log_path.stem)
        self.assertTrue(backup.is_file())
        self.assertIn('"message":"旧记录', backup.read_text(encoding="utf-8"))
        current = store.log_path.read_text(encoding="utf-8")
        self.assertIn('"message":"新记录"', current)
        self.assertNotIn("旧记录", current)

    def test_successful_remove_clears_stale_storage_error(self):
        store = LogStore(log_directory=self.log_directory, minimum_level="INFO")
        self.addCleanup(store.close)
        entry = store.info("应用", "删除我")
        store.storage_error = "旧读取错误"
        with patch.object(store.writer, "remove", return_value=1):
            removed = store.remove_entries([entry.uid])
        self.assertEqual(removed, [entry])
        self.assertEqual(store.storage_error, "")

    def test_header_checkbox_repositions_on_column_resize(self):
        store = LogStore(log_directory=self.log_directory, minimum_level="INFO")
        self.addCleanup(store.close)
        page = LogPage(store)
        self.addCleanup(self._dispose_page, page)
        page.resize(900, 500)
        page.show()
        self.application.processEvents()
        header = page.table.horizontalHeader()
        checkbox = header.select_all_checkbox
        before = checkbox.x()
        header.resizeSection(0, 80)
        self.application.processEvents()
        expected = (
            header.sectionViewportPosition(0)
            + (header.sectionSize(0) - header.CHECKBOX_SIZE) // 2
        )
        self.assertEqual(checkbox.x(), expected)
        self.assertNotEqual(checkbox.x(), before)

    def test_appending_does_not_pull_user_back_when_scrolled_up(self):
        store = LogStore(log_directory=self.log_directory, minimum_level="INFO")
        self.addCleanup(store.close)
        for index in range(60):
            store.info("应用", "记录 %d" % index)
        page = LogPage(store)
        self.addCleanup(self._dispose_page, page)
        page.resize(900, 260)
        page.show()
        self.application.processEvents()
        scrollbar = page.table.verticalScrollBar()
        self.assertGreater(scrollbar.maximum(), 0)
        scrollbar.setValue(0)
        self.application.processEvents()
        self.assertFalse(page._follow_latest)
        store.info("应用", "新追加记录")
        self.application.processEvents()
        self.assertEqual(scrollbar.value(), 0)

    def _dispose_page(self, page):
        page._scroll_timer.stop()
        page._filter_timer.stop()
        page._selection_timer.stop()
        for reader in tuple(page._reader_threads):
            reader.wait(5000)
        self.dispose(page)

    def test_external_read_error_uses_separate_signal_and_keeps_storage_error(self):
        store = LogStore(log_directory=self.log_directory, minimum_level="INFO")
        self.addCleanup(store.close)
        page = LogPage(store)
        self.addCleanup(self._dispose_page, page)
        errors = []
        page.readError.connect(errors.append)
        store.storage_error = "磁盘写入失败"
        page._reader_generation = 3
        page._on_external_records([], "读取失败", 3)
        self.assertEqual(errors, ["日志读取失败：读取失败"])
        self.assertEqual(store.storage_error, "磁盘写入失败")
        page._on_external_records([], "", 3)
        self.assertEqual(errors, ["日志读取失败：读取失败"])
        self.assertEqual(store.storage_error, "磁盘写入失败")

    def test_clear_persist_keeps_read_only_backup_rows(self):
        old = LogStore(log_directory=self.log_directory, minimum_level="INFO")
        old.info("应用", "备份记录内容足够长用于超过阈值")
        path = old.log_path
        old.close()
        size = path.stat().st_size
        with patch.object(log_files, "LOG_MAX_BYTES", max(1, size - 1)):
            store = LogStore(log_directory=self.log_directory, minimum_level="INFO")
            self.addCleanup(store.close)
            store.info("应用", "当前记录")
        page = LogPage(store)
        self.addCleanup(self._dispose_page, page)
        page.include_backups.setChecked(True)
        deadline = 3000
        while deadline > 0 and (page._reader_threads or not page._external_loaded):
            self.application.processEvents()
            QTest.qWait(5)
            deadline -= 5
        self.application.processEvents()
        messages = [
            page.table.item(row, 5).text()
            for row in range(page.table.rowCount())
            if not page.table.isRowHidden(row)
        ]
        self.assertTrue(any("备份记录" in text for text in messages), messages)
        store.clear(persist=True)
        self.application.processEvents()
        messages = [
            page.table.item(row, 5).text() for row in range(page.table.rowCount())
        ]
        self.assertTrue(any("备份记录" in text for text in messages), messages)
        store.clear(persist=False)
        self.application.processEvents()
        self.assertEqual(page.table.rowCount(), 0)

    def test_log_path_restore_resynchronizes_page_uids(self):
        store = LogStore(log_directory=self.log_directory, minimum_level="INFO")
        self.addCleanup(store.close)
        page = LogPage(store)
        self.addCleanup(self._dispose_page, page)
        store.info("应用", "恢复前记录")
        original = store.log_path
        store.log_path = None
        store.log_path = original
        self.application.processEvents()
        self.assertEqual(
            page._uid_by_row,
            [entry.uid for entry in store.snapshot_entries()],
        )
        uid = page._uid_by_row[0]
        self.assertTrue(store.remove_entries([uid]))
        self.application.processEvents()
        self.assertEqual(page.table.rowCount(), 0)

    def test_remove_failure_keeps_rows_and_reports_unchanged(self):
        from NeoJiYuTrainer.Features.Logs import Data as logs_data
        from NeoJiYuTrainerUI.Features.Logs.Service import LogService

        store = LogStore(log_directory=self.log_directory, minimum_level="INFO")
        self.addCleanup(store.close)
        entry = store.info("应用", "保留记录")
        page = LogPage(store)
        self.addCleanup(self._dispose_page, page)
        window = SimpleNamespace(
            logs=store,
            pages={"logs": page},
            _confirm=Mock(return_value=True),
            _notify=Mock(),
        )
        with patch.object(store.writer, "remove", return_value=0):
            LogService(window).delete_selected_logs([entry.uid])
        messages = [
            page.table.item(row, 5).text() for row in range(page.table.rowCount())
        ]
        self.assertIn("保留记录", messages)
        self.assertIn("界面记录未改动", window._notify.call_args.args[1])
        self.assertNotIn("已从界面删除", window._notify.call_args.args[1])
        self.assertEqual(store.snapshot_entries()[0].message, "保留记录")
        self.assertEqual(store.entries[-1].level, logs_data.LogLevel.ERROR)

    def test_entry_text_uses_local_time_while_jsonl_keeps_utc(self):
        from NeoJiYuTrainer.Shared.Logs.Events import EventFactory
        from NeoJiYuTrainerUI.Features.Logs.Data import entry_from_record

        record = EventFactory("net").create(
            "INFO", "网络", "连接成功", event="net.connected"
        )
        entry = entry_from_record(record, 1)
        self.assertTrue(entry.as_text().startswith(entry.time))
        if record.get("ts") and record["ts"] != entry.time:
            self.assertNotIn(record["ts"], entry.as_text())

    def test_non_gui_source_ignores_live_gui_entries(self):
        from NeoJiYuTrainer.Shared.Logs.Events import EventFactory

        store = LogStore(minimum_level="INFO")
        self.addCleanup(store.close)
        page = LogPage(store)
        self.addCleanup(self._dispose_page, page)
        page.source_filter.setCurrentIndex(page.source_filter.findData("cli"))
        external = EventFactory("cli").create(
            "INFO", "命令行", "命令行记录", event="cli.run"
        )
        store.replace_external([external])
        self.assertEqual(page.table.rowCount(), 1)
        store.info("应用", "实时 GUI 记录")
        self.assertEqual(page.table.rowCount(), 1)
        self.assertEqual(page.table.item(0, 5).text(), "命令行记录")
        self.assertEqual(page.table.item(0, 3).text(), "命令行")
        page.source_filter.setCurrentIndex(page.source_filter.findData("gui"))
        self.assertEqual(page.table.rowCount(), 1)
        self.assertEqual(page.table.item(0, 5).text(), "实时 GUI 记录")


class ClassroomBehaviorTests(_QtCase):
    def test_action_failure_restores_guard_monitoring(self):
        from NeoJiYuTrainerUI.Features.Classroom.Service import ClassroomService

        class Timer:
            def __init__(self):
                self.starts = 0
                self.stops = 0

            def start(self):
                self.starts += 1

            def stop(self):
                self.stops += 1

        service = object.__new__(ClassroomService)
        service._quit = False
        service.page = SimpleNamespace(set_busy=Mock())
        service.window = SimpleNamespace(
            logs=Mock(),
            _notify=Mock(),
            advanced={"disable_watchdog": False},
        )
        service.options = {"allow_run_operations": False}
        service._guard = SimpleNamespace(pid=17600, heartbeat_state=lambda: (1, 0))
        service._remote_timer = Timer()
        service._heartbeat_timer = Timer()
        service._guard_pid_timer = Timer()
        service._heartbeat_last = None
        service._heartbeat_seen = 0.0
        service._action_failed("停止失败", "详情")
        self.assertEqual(service._guard_pid_timer.starts, 1)
        self.assertEqual(service._remote_timer.starts, 1)
        self.assertEqual(service._heartbeat_timer.starts, 1)

    def test_stop_task_falls_back_to_session_stop_without_host(self):
        stopped = []

        class Session:
            def stop(self, cancel_event=None):
                stopped.append(cancel_event)
                return True

            def detach(self):
                pass

        session = Session()
        with (
            patch(
                "NeoJiYuTrainerUI.Features.Classroom.Service.classroom.Native.available",
                return_value=True,
            ),
            patch(
                "NeoJiYuTrainerUI.Features.Classroom.Service.classroom.Native.running",
                return_value=False,
            ),
            patch(
                "NeoJiYuTrainerUI.Features.Classroom.Service.classroom.Native.unload_virus"
            ) as unload,
        ):
            result = _guard_stop_task([session])
        self.assertTrue(result["guard_stopped"])
        self.assertEqual(stopped, [None])
        unload.assert_not_called()

    def test_debug_command_blocks_classroom_actions(self):
        from NeoJiYuTrainerUI.Features.Classroom.Service import ClassroomService

        service = object.__new__(ClassroomService)
        service._quit = False
        service._action = None
        service._password_probe = None
        service._guard = None
        service._guard_sessions = []
        service.options = {}
        service.page = SimpleNamespace(
            set_busy=Mock(), set_guard_state=Mock(), set_action_status=Mock()
        )
        service.window = SimpleNamespace(
            logs=Mock(),
            _notify=Mock(),
            advanced={},
            data_dir="D:/Data",
            _debug_service=SimpleNamespace(busy=lambda: True),
        )
        self.assertFalse(service.apply_guard(5))
        service._guard = SimpleNamespace(pid=1)
        self.assertFalse(service._run_action(Mock()))
        service.read_password()
        service.stop_guard()
        self.assertIsNone(service._action)
        self.assertIsNone(service._password_probe)
        self.assertTrue(service._guard is not None)
        self.assertTrue(service.window._notify.called)

    def test_password_probe_blocks_classroom_actions(self):
        from NeoJiYuTrainerUI.Features.Classroom.Service import ClassroomService

        service = object.__new__(ClassroomService)
        service._quit = False
        service._action = None
        service._password_probe = object()
        service._guard = SimpleNamespace(pid=2)
        service._guard_sessions = [service._guard]
        service.options = {"guard_flags": 3}
        service.page = SimpleNamespace(
            set_busy=Mock(), set_guard_state=Mock(), set_action_status=Mock()
        )
        service.window = SimpleNamespace(
            logs=Mock(), _notify=Mock(), advanced={}, data_dir="D:/Data"
        )
        self.assertFalse(service._run_action(Mock()))
        self.assertFalse(service.apply_guard(5))
        service.stop_guard()
        self.assertTrue(service.window._notify.called)

    def test_failed_action_start_clears_guard_cancel(self):
        from NeoJiYuTrainerUI.Features.Classroom.Service import ClassroomService

        class Worker:
            def __init__(self):
                self.progress = _Signal()
                self.completed = _Signal()
                self.failed = _Signal()
                self.finished = _Signal()
                self.deleted = False

            def setObjectName(self, _name):
                pass

            def start(self):
                pass

            def isRunning(self):
                return False

            def isFinished(self):
                return False

            def deleteLater(self):
                self.deleted = True

        service = object.__new__(ClassroomService)
        service._quit = False
        service._action = None
        service._password_probe = None
        service._guard_cancel = object()
        service.page = SimpleNamespace(set_busy=Mock())
        service.window = SimpleNamespace(
            logs=Mock(), _notify=Mock(), advanced={}, data_dir="D:/Data"
        )
        worker = Worker()
        self.assertFalse(service._run_action(worker, cancellable=True))
        self.assertIsNone(service._guard_cancel)
        self.assertEqual(
            [call.args for call in service.page.set_busy.call_args_list],
            [(True, True), (False,)],
        )
        self.assertTrue(worker.deleted)

    def test_gui_service_failure_uses_cancelled_tone_and_elapsed_details(self):
        service = GuiService(SimpleNamespace())
        log = Mock()
        footer = Mock()
        window = SimpleNamespace(
            active_kind="message",
            active_started_at=0.0,
            logs=log,
            pages={"message": SimpleNamespace(footer=footer)},
            _notify=Mock(),
        )
        service.window = window
        window._report_failure = service._report_failure
        service._send_failed("管理员授权已取消", "详情")
        footer.set_result.assert_called_once_with("管理员授权已取消", "neutral")
        self.assertEqual(window._notify.call_args.args[2], "信息")
        self.assertTrue(log.info.called)
        service._local_failed("操作已取消")
        footer.set_status.assert_called_once_with("操作已取消", "neutral")

    def test_action_failed_and_guard_failed_render_guard_state(self):
        from NeoJiYuTrainerUI.Features.Classroom.Service import ClassroomService

        def make_service(guard):
            service = object.__new__(ClassroomService)
            service._quit = False
            service.page = SimpleNamespace(
                set_busy=Mock(),
                set_guard_state=Mock(),
                set_action_status=Mock(),
            )
            service.window = SimpleNamespace(
                logs=Mock(), _notify=Mock(), advanced={}, data_dir="D:/Data"
            )
            service.options = {"guard_flags": 7}
            service._guard = guard
            service._guard_pid_timer = Mock()
            service._sync_remote_timer = Mock()
            return service

        service = make_service(SimpleNamespace(pid=17600))
        service._action_failed("停止失败", "详情")
        service.page.set_guard_state.assert_called_once_with(True, 7)
        service = make_service(None)
        service._guard_failed("注入失败", "详情")
        service.page.set_guard_state.assert_called_once_with(False)

    def test_log_level_save_failure_rolls_back_through_public_setter(self):
        from NeoJiYuTrainerUI.Features.Logs.Service import LogService

        settings_page = SimpleNamespace(set_log_level=Mock())
        window = SimpleNamespace(
            logs=Mock(minimum_level="INFO"),
            settings=Mock(message="磁盘错误"),
            pages={"settings": settings_page},
        )
        window.settings.status.return_value = 1
        LogService(window).set_log_level("DEBUG")
        settings_page.set_log_level.assert_called_once_with("INFO")
        self.assertTrue(window.logs.error.called)
        window.logs.set_level.assert_not_called()


class TaskFooterStatusTests(_QtCase):
    def test_temporary_status_preserves_persistent_result(self):
        footer = TaskFooter("发送")
        self.addCleanup(self.dispose, footer)
        footer.set_result("上一次完成")
        footer.set_temporary_status("其他任务正在执行")
        self.assertEqual(footer.status.text(), "上一次完成")
        self.assertFalse(footer.log_button.isHidden())
        footer.set_temporary_status("")
        self.assertEqual(footer.status.text(), "上一次完成")
        self.assertFalse(footer.log_button.isHidden())

    def test_status_tones_follow_theme(self):
        footer = TaskFooter("发送")
        self.addCleanup(self.dispose, footer)
        footer.set_result("失败", "error")
        self.assertIn(
            theme.qss_color(theme.tone_color("error")),
            footer.status.styleSheet().lower(),
        )
        footer.set_status("等待", "warning")
        self.assertIn(
            theme.qss_color(theme.tone_color("warning")),
            footer.status.styleSheet().lower(),
        )
        setTheme(Theme.DARK)
        self.application.processEvents()
        self.assertIn(
            theme.qss_color(theme.tone_color("warning")),
            footer.status.styleSheet().lower(),
        )


class ClassroomOptionTests(_QtCase):
    def test_set_option_syncs_remote_timer_without_duplicate_reload(self):
        from NeoJiYuTrainer.Features.Classroom.Data import (
            SETTINGS_ALLOW_RUN,
            SETTINGS_GUARD_FLAGS,
        )
        from NeoJiYuTrainerUI.Features.Classroom.Service import ClassroomService

        class Timer:
            def __init__(self):
                self.starts = 0
                self.stops = 0

            def start(self):
                self.starts += 1

            def stop(self):
                self.stops += 1

        class Page:
            def __init__(self):
                self.guard_states = []
                self.options = []

            def set_guard_state(self, *args):
                self.guard_states.append(args)

            def set_options(self, options):
                self.options.append(dict(options))

        service = object.__new__(ClassroomService)
        service._quit = False
        service.page = Page()
        service.window = SimpleNamespace(
            data_dir="D:/Data",
            logs=Mock(),
            _notify=Mock(),
            advanced={"disable_watchdog": False},
        )
        service.options = {"guard_flags": 7, "allow_run_operations": False}
        service._guard = SimpleNamespace(pid=17600, heartbeat_state=lambda: (1, 0))
        service._remote_timer = Timer()
        service._heartbeat_timer = Timer()
        service._guard_pid_timer = Timer()
        service._remote_allow_all = True
        service._heartbeat_last = None
        service._heartbeat_seen = 0.0
        with (
            patch(
                "NeoJiYuTrainerUI.Features.Classroom.Service.classroom.save_option",
                return_value={"ok": True, "message": ""},
            ) as save_option,
            patch(
                "NeoJiYuTrainerUI.Features.Classroom.Service.classroom.Native.reload_settings",
                return_value=True,
            ) as reload_settings,
        ):
            service.set_option(SETTINGS_ALLOW_RUN, True)
            self.assertTrue(service.options["allow_run_operations"])
            self.assertEqual(service._remote_timer.stops, 1)
            self.assertEqual(service._heartbeat_timer.starts, 1)
            service.set_option(SETTINGS_GUARD_FLAGS, 5)
            # classroom.save_option 自己会通知宿主重读，界面不再重复推送。
            reload_settings.assert_not_called()
        self.assertEqual(
            save_option.call_args.args, (SETTINGS_GUARD_FLAGS, 5, "D:/Data")
        )
        self.assertEqual(service.page.guard_states[-1], (True, 5))
        self.assertEqual(service.options["guard_flags"], 5)

    def test_set_option_skipped_while_action_running(self):
        from NeoJiYuTrainer.Features.Classroom.Data import SETTINGS_GUARD_FLAGS
        from NeoJiYuTrainerUI.Features.Classroom.Service import ClassroomService

        page = SimpleNamespace(guard_states=[])

        def set_guard_state(*args):
            page.guard_states.append(args)

        page.set_guard_state = set_guard_state
        service = object.__new__(ClassroomService)
        service._quit = False
        service.page = page
        service.window = SimpleNamespace(
            data_dir="D:/Data", logs=Mock(), _notify=Mock()
        )
        service.options = {"guard_flags": 7}
        service._guard = SimpleNamespace(pid=17600)
        service._action = SimpleNamespace(objectName=lambda: "classroom-guard")
        service._sync_remote_timer = Mock()
        with patch(
            "NeoJiYuTrainerUI.Features.Classroom.Service.classroom.save_option",
            return_value={"ok": True, "message": ""},
        ):
            service.set_option(SETTINGS_GUARD_FLAGS, 5)
        service._sync_remote_timer.assert_not_called()
        self.assertEqual(page.guard_states, [])
        self.assertEqual(service.options["guard_flags"], 5)

    def test_apply_guard_existing_session_does_not_duplicate_reload(self):
        from NeoJiYuTrainer.Features.Classroom.Data import SETTINGS_GUARD_FLAGS
        from NeoJiYuTrainerUI.Features.Classroom.Service import ClassroomService

        class Page:
            def __init__(self):
                self.guard_states = []

            def set_guard_state(self, *args):
                self.guard_states.append(args)

        service = object.__new__(ClassroomService)
        service._quit = False
        service.page = Page()
        service.window = SimpleNamespace(
            data_dir="D:/Data", logs=Mock(), _notify=Mock(), advanced={}
        )
        service.options = {"guard_flags": 7}
        service._guard = SimpleNamespace(pid=17600)
        service._sync_remote_timer = Mock()
        service._push_guard_policy = Mock()
        with (
            patch(
                "NeoJiYuTrainerUI.Features.Classroom.Service.classroom.save_option",
                return_value={"ok": True, "message": ""},
            ) as save_option,
            patch(
                "NeoJiYuTrainerUI.Features.Classroom.Service.classroom.Native.reload_settings",
                return_value=True,
            ) as reload_settings,
        ):
            self.assertTrue(service.apply_guard(5))
            save_option.assert_called_once_with(SETTINGS_GUARD_FLAGS, 5, "D:/Data")
            service._sync_remote_timer.assert_called_once_with()
            service._push_guard_policy.assert_not_called()
            reload_settings.assert_not_called()
        self.assertEqual(service.options["guard_flags"], 5)
        self.assertEqual(service.page.guard_states, [(True, 5)])


class TaskServiceFailureTests(_QtCase):
    class _Footer:
        def __init__(self):
            self.statuses = []

        def set_status(self, text):
            self.statuses.append(text)

        def finish_status(self):
            self.statuses.append("finished")

    class _Page:
        def __init__(self):
            self.footer = TaskServiceFailureTests._Footer()

        def set_busy(self, *args):
            pass

        def reset_progress(self):
            pass

    class _Worker:
        def __init__(self):
            self.progress = _Signal()
            self.completed = _Signal()
            self.failed = _Signal()
            self.finished = _Signal()
            self.deleted = False

        def setParent(self, _parent):
            pass

        def start(self):
            pass

        def isRunning(self):
            return False

        def isFinished(self):
            return False

        def deleteLater(self):
            self.deleted = True

    def test_failed_worker_start_clears_state_in_safe_order(self):
        busy_calls = []

        class Window:
            def __init__(self):
                self.thread = None
                self.worker = None
                self.active_kind = ""
                self.active_cancel = None
                self.active_started_at = 0
                self.logs = Mock()
                self.network_pages = []
                self.pages = {
                    "file": TaskServiceFailureTests._Page(),
                    "settings": SimpleNamespace(clear_data_button=Mock()),
                    "logs": SimpleNamespace(cancel_button=Mock()),
                    "scan": TaskServiceFailureTests._Page(),
                }
                self.notifications = []

            def _set_busy(self, busy):
                busy_calls.append((busy, self.active_kind))

            def _notify(self, *args):
                self.notifications.append(args)

            def _task_progress(self, *_args):
                pass

            def _thread_finished(self, *_args):
                pass

        window = Window()
        service = workers_service.TaskService(window)
        worker = self._Worker()
        service._begin_task("file", worker, lambda *_: None, lambda *_: None)
        self.assertEqual(window.thread, None)
        self.assertEqual(window.worker, None)
        self.assertEqual(window.active_kind, "")
        self.assertIn((False, "file"), busy_calls)
        self.assertTrue(worker.deleted)
        self.assertTrue(window.notifications)

    def test_file_progress_aggregates_multiple_targets(self):
        records = []

        class Page:
            def set_progress(self, percent, label=None):
                records.append((percent, label))

        window = SimpleNamespace(pages={"file": Page()})
        service = workers_service.TaskService(window)
        service._update_file_progress("目标 2/2（192.168.1.2）正在下载文件：50%")
        service._update_file_progress("目标 1/2（192.168.1.1）正在下载文件：100%")
        self.assertEqual(records[0], (25, "目标 2/2（192.168.1.2）：50%"))
        self.assertEqual(records[1], (75, "目标 1/2（192.168.1.1）：100%"))
        service._update_file_progress("目标正在下载文件：100%")
        self.assertEqual(records[-1], (100, None))

    def test_failed_start_reschedules_existing_queue(self):
        window = SimpleNamespace(
            thread=None,
            active_kind="",
            active_cancel=None,
            active_started_at=None,
            close_after_task=False,
            _task_queue=[("file", object(), None, None)],
            _task_dispatch_timer=Mock(),
            logs=Mock(),
            network_pages=[],
            pages={
                "file": SimpleNamespace(
                    reset_progress=Mock(), set_busy=Mock(), footer=Mock()
                ),
                "settings": SimpleNamespace(clear_data_button=Mock()),
                "logs": SimpleNamespace(cancel_button=Mock()),
            },
            _set_busy=Mock(),
            _notify=Mock(),
            _task_progress=Mock(),
            _thread_finished=Mock(),
        )

        class _FailingWorker:
            def setParent(self, _parent):
                pass

            def start(self):
                pass

            def isRunning(self):
                return False

            def isFinished(self):
                return False

            def deleteLater(self):
                pass

        service = workers_service.TaskService(window)
        # _begin_task 需要连接信号，改用最简单的信号替身。
        worker = _FailingWorker()
        for name in ("progress", "completed", "failed", "finished"):
            setattr(worker, name, _Signal())
        service._begin_task("file", worker, lambda *_: None, lambda *_: None)
        window._task_dispatch_timer.start.assert_called_once_with(0)
        self.assertEqual(window.active_kind, "")
        self.assertIsNone(window.thread)

    def test_claim_task_rejects_when_only_queue_exists(self):
        window = SimpleNamespace(
            thread=None,
            active_kind="",
            _task_queue=[("file", object(), None, None)],
            logs=Mock(),
        )
        self.assertFalse(
            workers_service.TaskService(window)._claim_task("课堂助手", "启停学生端")
        )

    def test_cancel_task_only_updates_queued_pages(self):
        footers = {
            key: SimpleNamespace(
                set_status=Mock(),
                cancel_button=Mock(),
            )
            for key in ("file", "message", "command")
        }
        pages = {key: SimpleNamespace(footer=footer) for key, footer in footers.items()}
        window = SimpleNamespace(
            active_kind="message",
            active_cancel=None,
            active_started_at=None,
            _task_queue=[("file", object(), None, None)],
            pages=pages,
            task_pages=[],
            logs=Mock(),
        )
        workers_service.TaskService(window).cancel_task()
        footers["file"].set_status.assert_called_once_with("排队任务已取消")
        footers["command"].set_status.assert_not_called()
        footers["message"].set_status.assert_not_called()


if __name__ == "__main__":
    unittest.main()
