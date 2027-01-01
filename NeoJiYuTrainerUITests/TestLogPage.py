# SPDX-License-Identifier: GPL-3.0-or-later
"""日志页索引、分类筛选与快照读取的回归测试。"""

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

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from NeoJiYuTrainerUI.Features.Logs.Data import LogStore
from NeoJiYuTrainerUI.Features.Logs.Page import LogPage
from NeoJiYuTrainerUI.Features.Logs.Service import LogService


class LogPageTests(unittest.TestCase):
    """验证索引、分类筛选和快照读取保持一致。"""

    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self):
        network_guard = patch.object(
            socket, "socket", side_effect=AssertionError("禁止真实网络通信")
        )
        network_guard.start()
        self.addCleanup(network_guard.stop)
        self.store = LogStore(minimum_level="INFO")
        self.page = LogPage(self.store)
        self.addCleanup(self.dispose_page)

    def dispose_page(self):
        """释放页面与待执行的滚动定时器，避免影响其他界面用例。"""
        page = self.page
        page._scroll_timer.stop()
        for reader in tuple(page._reader_threads):
            reader.wait(5000)
        page.deleteLater()
        QCoreApplication.sendPostedEvents(page, QEvent.Type.DeferredDelete)
        self.store.close()

    def test_delete_first_or_middle_row_then_select_all(self):
        for removed_index in (0, 1):
            with self.subTest(removed_index=removed_index):
                self.store.clear()
                entries = [
                    self.store.info("应用", "记录 %d" % index) for index in range(4)
                ]
                removed = entries[removed_index]
                self.page.table.item(removed_index, 0).setCheckState(Qt.Checked)
                self.store.remove_entries([removed.uid])
                remaining = [entry for entry in entries if entry is not removed]
                self.assertEqual(self.page.selected_uids(), [])
                self.assertEqual(
                    self.page._row_by_uid,
                    {entry.uid: row for row, entry in enumerate(remaining)},
                )
                self.page.select_all_checkbox.click()
                self.assertEqual(self.page.selected_entries(), remaining)
                self.assertTrue(self.page.select_all_checkbox.isChecked())
                for row, entry in enumerate(remaining):
                    item = self.page.table.item(row, 0)
                    self.assertEqual(item.data(Qt.UserRole), entry.uid)
                    self.assertEqual(item.checkState(), Qt.Checked)
                self.page.select_all_checkbox.click()
                self.assertEqual(self.page.selected_uids(), [])
                self.assertTrue(
                    all(
                        self.page.table.item(row, 0).checkState() == Qt.Unchecked
                        for row in range(self.page.table.rowCount())
                    )
                )

    def test_select_all_after_deletion_respects_filter(self):
        removed = self.store.info("应用", "删除记录")
        first = self.store.info("文本消息", "保留消息一")
        hidden = self.store.info("应用", "隐藏记录")
        last = self.store.info("文本消息", "保留消息二")
        self.page.category.setCurrentIndex(self.page.category.findText("文本消息"))
        self.store.remove_entries([removed.uid])
        self.page.select_all_checkbox.click()
        self.assertEqual(self.page.selected_entries(), [first, last])
        for row, entry in enumerate((first, hidden, last)):
            item = self.page.table.item(row, 0)
            visible = entry.category == "文本消息"
            self.assertEqual(self.page.table.isRowHidden(row), not visible)
            self.assertEqual(item.checkState(), Qt.Checked if visible else Qt.Unchecked)
        self.page.category.setCurrentIndex(0)
        self.page.select_all_checkbox.click()
        self.assertEqual(self.page.selected_entries(), [first, hidden, last])
        self.page.select_all_checkbox.click()
        self.assertEqual(self.page.selected_uids(), [])
        self.assertTrue(
            all(
                self.page.table.item(row, 0).checkState() == Qt.Unchecked
                for row in range(self.page.table.rowCount())
            )
        )

    def test_batch_deletion_keeps_selection_when_new_row_is_appended(self):
        entries = [self.store.info("应用", "记录 %d" % index) for index in range(5)]
        self.page.select_all_checkbox.click()
        self.store.remove_entries([entries[0].uid, entries[2].uid])
        remaining = [entries[1], entries[3], entries[4]]
        self.assertEqual(self.page.selected_entries(), remaining)
        added = self.store.info("应用", "追加记录")
        self.assertFalse(self.page.select_all_checkbox.isChecked())
        self.page.select_all_checkbox.click()
        self.assertEqual(self.page.selected_entries(), [*remaining, added])
        self.page.table.item(0, 0).setCheckState(Qt.Unchecked)
        self.assertEqual(self.page.selected_entries(), [*remaining[1:], added])
        self.assertFalse(self.page.select_all_checkbox.isChecked())
        for row in range(1, self.page.table.rowCount()):
            self.assertEqual(self.page.table.item(row, 0).checkState(), Qt.Checked)

    def test_categories_include_history_and_preserve_active_filter(self):
        historical = self.store.info("反弹终端", "历史记录")
        old_page = self.page
        old_page._scroll_timer.stop()
        old_page.deleteLater()
        QCoreApplication.sendPostedEvents(old_page, QEvent.Type.DeferredDelete)
        self.page = LogPage(self.store)
        self.assertGreaterEqual(self.page.category.findText("反弹终端"), 0)
        self.page.category.setCurrentIndex(self.page.category.findText("反弹终端"))
        first = self.store.info("学生信息", "新分类记录一")
        count = self.page.category.count()
        second = self.store.info("学生信息", "新分类记录二")
        self.assertEqual(self.page.category.count(), count)
        self.assertEqual(self.page.category.currentText(), "反弹终端")
        self.assertEqual(self.page._visible_uids, {historical.uid})
        self.assertFalse(self.page.table.isRowHidden(0))
        self.assertTrue(self.page.table.isRowHidden(1))
        self.assertTrue(self.page.table.isRowHidden(2))
        self.page.category.setCurrentIndex(self.page.category.findText("学生信息"))
        self.assertEqual(self.page._visible_uids, {first.uid, second.uid})
        self.assertTrue(self.page.table.isRowHidden(0))
        self.assertFalse(self.page.table.isRowHidden(1))
        self.assertFalse(self.page.table.isRowHidden(2))

    def test_idle_trim_removes_evicted_rows_and_selection(self):
        for limit in (0, 1, 10):
            for hidden_new in (False, True):
                with self.subTest(limit=limit, hidden_new=hidden_new):
                    self.dispose_page()
                    self.store = LogStore(limit=limit, minimum_level="INFO")
                    self.page = LogPage(self.store)
                    for index in range(limit):
                        self.store.info("应用", "记录 %d" % index)
                    self.page.level_filter.setCurrentIndex(
                        self.page.level_filter.findText("INFO")
                    )
                    if limit:
                        self.page.table.item(0, 0).setCheckState(Qt.Checked)
                    if hidden_new:
                        self.store.warning("应用", "筛选外的新记录")
                    else:
                        self.store.info("应用", "新记录")
                    self.application.processEvents()
                    retained = self.store.snapshot_entries()
                    uids = [entry.uid for entry in retained]
                    self.assertEqual(self.page.table.rowCount(), limit)
                    self.assertEqual(self.page._uid_by_row, uids)
                    self.assertEqual(
                        self.page._row_by_uid,
                        {uid: row for row, uid in enumerate(uids)},
                    )
                    self.assertEqual(set(self.page._meta_by_uid), set(uids))
                    self.assertEqual(self.page._checked_uids, set())
                    self.assertEqual(self.page.selected_entries(), [])
                    self.assertFalse(self.page.export_button.isEnabled())
                    self.assertFalse(self.page.delete_button.isEnabled())
                    visible = {entry.uid for entry in retained if entry.level == "INFO"}
                    self.assertEqual(self.page._visible_uids, visible)
                    for row, uid in enumerate(uids):
                        self.assertEqual(
                            self.page.table.isRowHidden(row), uid not in visible
                        )

    def test_trim_preserves_surviving_selection_and_batches_row_removal(self):
        self.dispose_page()
        self.store = LogStore(limit=100, minimum_level="INFO")
        self.page = LogPage(self.store)
        entries = [self.store.info("应用", "记录 %d" % index) for index in range(100)]
        self.page.table.item(0, 0).setCheckState(Qt.Checked)
        self.page.table.item(99, 0).setCheckState(Qt.Checked)
        with patch.object(
            self.page, "_drop_rows", wraps=self.page._drop_rows
        ) as drop_rows:
            for index in range(10):
                self.store.info("应用", "追加记录 %d" % index)
            self.application.processEvents()
        drop_rows.assert_called_once_with(10)
        self.assertEqual(self.page.table.rowCount(), 100)
        self.assertEqual(
            self.page._uid_by_row,
            [entry.uid for entry in self.store.snapshot_entries()],
        )
        self.assertEqual(self.page.selected_entries(), [entries[-1]])
        self.assertEqual(self.page.table.item(89, 0).checkState(), Qt.Checked)
        self.page.select_all_checkbox.click()
        self.assertEqual(
            self.page.selected_entries(), list(self.store.snapshot_entries())
        )
        self.page.select_all_checkbox.click()
        self.assertEqual(self.page.selected_entries(), [])

    def test_delete_before_idle_trim_does_not_leave_evicted_rows(self):
        self.dispose_page()
        self.store = LogStore(limit=10, minimum_level="INFO")
        self.page = LogPage(self.store)
        for index in range(10):
            self.store.info("应用", "记录 %d" % index)
        self.page.table.item(0, 0).setCheckState(Qt.Checked)
        added = self.store.info("应用", "追加后立刻删除")
        self.store.remove_entries([added.uid])
        self.application.processEvents()
        self.assertEqual(
            self.page._uid_by_row,
            [entry.uid for entry in self.store.snapshot_entries()],
        )
        self.assertEqual(self.page.table.rowCount(), 9)
        self.assertEqual(self.page._checked_uids, set())
        self.assertFalse(self.page.export_button.isEnabled())
        self.assertFalse(self.page.delete_button.isEnabled())

    def test_filter_batches_selection_refresh_for_checked_rows(self):
        entries = [self.store.info("应用", "记录 %d" % index) for index in range(100)]
        self.page.select_all_checkbox.click()
        self.page.search.setText(entries[-1].message)
        with patch.object(
            self.page,
            "_refresh_selection_controls",
            wraps=self.page._refresh_selection_controls,
        ) as refresh:
            self.page.apply_filter()
        self.assertEqual(self.page.selected_entries(), [entries[-1]])
        self.assertEqual(refresh.call_count, 1)
        self.assertTrue(self.page.select_all_checkbox.isChecked())

    def test_export_dialog_cannot_overwrite_active_log(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "Runtime-42.jsonl"
            path.write_bytes(b"existing data")
            window = SimpleNamespace(
                logs=SimpleNamespace(log_directory=Path(directory)),
                pages={"logs": self.page},
                _notify=Mock(),
            )
            entries = [self.store.info("测试", "待导出记录")]
            with patch(
                "NeoJiYuTrainerUI.Features.Logs.Service.QFileDialog.getSaveFileName",
                return_value=(str(path), ""),
            ):
                LogService(window).export_selected_logs(entries)
            self.assertEqual(path.read_bytes(), b"existing data")
            self.assertEqual(window._notify.call_args.args[0], "导出失败")

    def test_selection_and_export_use_loaded_rows(self):
        entry = self.store.info("应用", "快照记录")
        self.page.select_all_checkbox.click()
        self.assertEqual(self.page.selected_entries(), [entry])
        self.assertEqual(self.page.selected_uids(), [entry.uid])
        self.assertIn("快照记录", self.page.export_text())
        exported = self.page.export_jsonl()
        self.assertIn('"source":"gui"', exported)
        self.assertTrue(exported.endswith("\n"))
        self.assertFalse(exported.encode("utf-8").startswith(b"\xef\xbb\xbf"))

    def test_all_sources_refresh_deduplicates_gui_and_searches_details(self):
        from NeoJiYuTrainer.Shared.Logs.Events import EventFactory

        own = self.store.info("应用", "当前 GUI 记录")
        host = EventFactory("host").create(
            "ERROR",
            "宿主",
            "宿主启动失败",
            "详情含错误码 1234",
            event="host.start.exception",
            attrs={"error_code": 1234},
        )
        fatal = EventFactory("fatal").create(
            "ERROR",
            "崩溃诊断",
            "Fatal Python error: access violation",
            "native stack marker",
            event="process.fatal",
        )
        self.store._log_directory = "."
        with patch(
            "NeoJiYuTrainerUI.Features.Logs.Page.Reader.recent_records",
            return_value=[own.record, host, fatal],
        ) as reader:
            self.page.source_filter.setCurrentIndex(
                self.page.source_filter.findData("all")
            )
            deadline = 5000
            while deadline > 0 and (
                self.page._reader_thread is not None or not self.page._external_loaded
            ):
                self.application.processEvents()
                QTest.qWait(5)
                deadline -= 5
            self.application.processEvents()
        reader.assert_called_once()
        self.assertEqual(
            sorted(entry.message for entry in self.page._entry_by_uid.values()),
            ["Fatal Python error: access violation", "宿主启动失败", "当前 GUI 记录"],
        )
        self.page.search.setText("错误码 1234")
        self.page.apply_filter()
        visible = [
            self.page._entry_by_uid[uid].message for uid in self.page._visible_uids
        ]
        self.assertEqual(visible, ["宿主启动失败"])

    def test_external_selection_exports_but_delete_is_read_only(self):
        from NeoJiYuTrainer.Shared.Logs.Events import EventFactory

        external = EventFactory("net").create(
            "WARNING", "网络", "连接失败", event="net.connect.failed"
        )
        self.page.source_filter.setCurrentIndex(self.page.source_filter.findData("all"))
        self.store.replace_external([external])
        self.page.select_all_checkbox.click()
        self.assertEqual(self.page.selected_entries()[0].source, "net")
        self.assertTrue(self.page.export_jsonl().startswith('{"v":1'))
        self.assertFalse(self.page.delete_button.isEnabled())
        emitted = []
        self.page.deleteSelectedRequested.connect(emitted.append)
        self.page._delete_selected()
        self.assertEqual(emitted, [])

    def test_flex_column_fills_remaining_width_without_extra_scroll(self):
        from NeoJiYuTrainerUI.Gui.Widgets.Page import LogTableWidget

        self.page.resize(1500, 800)
        self.page.show()
        self.application.processEvents()
        table = self.page.table
        self.assertEqual(
            table.horizontalHeaderItem(LogTableWidget.FLEX_COLUMN).text(), "功能"
        )
        fixed = sum(
            table.columnWidth(column) for column in LogTableWidget.FIXED_COLUMNS
        )
        self.assertEqual(
            table.columnWidth(LogTableWidget.FLEX_COLUMN),
            table.viewport().width() - fixed,
        )
        self.assertEqual(table.horizontalScrollBar().maximum(), 0)
        self.page.close()


if __name__ == "__main__":
    unittest.main()
