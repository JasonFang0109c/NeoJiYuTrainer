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


if __name__ == "__main__":
    unittest.main()
