# SPDX-License-Identifier: GPL-3.0-or-later
"""局域网扫描页的界面测试：范围输入、结果表格与目标回填。"""

import os
import sys
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault(
    "QT_QPA_PLATFORM", "windows" if sys.platform == "win32" else "offscreen"
)

from PySide6.QtCore import QCoreApplication, QEvent, QObject
from PySide6.QtWidgets import QApplication

from NeoJiYuTrainerUI.Features.Scan.Page import ScanPage
from NeoJiYuTrainerUI.Features.Scan.Service import ScanService
from NeoJiYuTrainerUI.Gui import Theme as theme


class _FakeWindow(QObject):
    """只提供扫描服务用到的窗口成员，避免真的装配整个主窗口。"""

    def __init__(self):
        super().__init__()
        self.connection_state = MagicMock()
        self.connection_state.values = {"target": "10.0.0.5"}
        self.logs = MagicMock()
        self._notify = MagicMock()


class ScanPageTests(unittest.TestCase):
    """验证页面只负责收集范围与展示结果，扫描本身交给后台线程。"""

    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self):
        self.page = ScanPage()
        self.addCleanup(self.dispose_page)

    def dispose_page(self):
        self.page.deleteLater()
        QCoreApplication.sendPostedEvents(self.page, QEvent.Type.DeferredDelete)

    def test_route_name_matches_navigation(self):
        self.assertEqual(self.page.objectName(), "scan")

    def test_range_round_trip(self):
        self.page.set_range("10.0.0.1", "10.0.0.9")
        self.assertEqual(self.page.range_values(), ("10.0.0.1", "10.0.0.9"))

    def test_initial_count_uses_neutral_text_color(self):
        self.assertIn(
            theme.qss_color(theme.tone_color("neutral")),
            self.page.count_label.styleSheet().lower(),
        )

    def test_results_fill_table_and_count(self):
        self.page.set_hosts(
            [
                {"ip": "10.0.0.1", "mac": "AA-BB-CC-DD-EE-FF"},
                {"ip": "10.0.0.2", "mac": "11-22-33-44-55-66"},
            ],
            total=9,
        )
        self.assertEqual(self.page.table.rowCount(), 2)
        self.assertEqual(self.page.table.item(1, 0).text(), "10.0.0.2")
        self.assertIn("发现 2 台在线", self.page.count_label.text())
        self.assertIn("扫描 9 个地址", self.page.count_label.text())
        self.assertEqual(len(self.page.hosts()), 2)

    def test_selection_enables_target_button_and_emits(self):
        self.page.set_hosts([{"ip": "10.0.0.7", "mac": "AA-BB-CC-DD-EE-FF"}], total=1)
        self.assertFalse(self.page.use_button.isEnabled())
        emitted = []
        self.page.targetRequested.connect(emitted.append)
        self.page.table.selectRow(0)
        self.assertTrue(self.page.use_button.isEnabled())
        self.assertEqual(self.page.selected_host(), "10.0.0.7")
        self.page.use_button.click()
        self.assertEqual(emitted, ["10.0.0.7"])

    def test_double_click_emits_target(self):
        self.page.set_hosts([{"ip": "10.0.0.8", "mac": "AA-BB-CC-DD-EE-FF"}], total=1)
        emitted = []
        self.page.targetRequested.connect(emitted.append)
        self.page._emit_target(self.page.table.item(0, 0))
        self.assertEqual(emitted, ["10.0.0.8"])

    def test_add_host_streams_rows_sorted_and_deduplicated(self):
        self.page.reset_progress()
        self.page.add_host({"ip": "10.0.0.9", "mac": "AA-BB-CC-DD-EE-09"})
        self.assertEqual(self.page.table.rowCount(), 1)
        self.assertIn("发现 1 台在线", self.page.count_label.text())
        self.page.add_host({"ip": "10.0.0.2", "mac": "AA-BB-CC-DD-EE-02"})
        self.page.add_host({"ip": "10.0.0.9", "mac": "AA-BB-CC-DD-EE-09"})
        self.assertEqual(self.page.table.rowCount(), 2)
        self.assertEqual(self.page.table.item(0, 0).text(), "10.0.0.2")
        self.assertEqual(self.page.table.item(1, 0).text(), "10.0.0.9")
        self.assertIn("发现 2 台在线", self.page.count_label.text())

    def test_busy_state_keeps_target_button_disabled_after_selection(self):
        self.page.set_hosts([{"ip": "10.0.0.7", "mac": "AA"}], total=1)
        self.page.set_busy(True, cancellable=True)
        self.page.table.selectRow(0)
        self.assertFalse(self.page.use_button.isEnabled())

    def test_scan_request_carries_range(self):
        self.page.set_range("10.0.0.1", "10.0.0.3")
        emitted = []
        self.page.scanRequested.connect(lambda a, b: emitted.append((a, b)))
        self.page.footer.send_button.click()
        self.assertEqual(emitted, [("10.0.0.1", "10.0.0.3")])

    def test_busy_locks_range_input(self):
        self.page.set_busy(True, cancellable=True)
        self.assertFalse(self.page.start_edit.isEnabled())
        self.assertFalse(self.page.end_edit.isEnabled())
        self.assertTrue(self.page.footer.cancel_button.isEnabled())
        self.page.set_busy(False)
        self.assertTrue(self.page.start_edit.isEnabled())


class ScanServiceTests(unittest.TestCase):
    """服务层只搬运数据：范围推算、目标回填与进度文字。"""

    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = _FakeWindow()
        self.service = ScanService(self.window)
        self.page = ScanPage()
        self.addCleanup(self.dispose)

    def dispose(self):
        self.page.deleteLater()
        QCoreApplication.sendPostedEvents(self.page, QEvent.Type.DeferredDelete)

    def test_attach_fills_local_range(self):
        with patch(
            "NeoJiYuTrainerUI.Features.Scan.Service.scan_service.default_range",
            return_value=("10.0.0.1", "10.0.0.254"),
        ):
            self.service.attach(self.page)
        self.assertEqual(self.page.range_values(), ("10.0.0.1", "10.0.0.254"))

    def test_use_as_target_writes_shared_state(self):
        self.service.page = self.page
        self.service.use_as_target("10.0.0.9")
        self.window.connection_state.set_value.assert_called_once_with(
            "target", "10.0.0.9"
        )

    def test_invalid_range_is_rejected_without_worker(self):
        self.service.page = self.page
        self.service.start_scan("10.0.0.1", "10.0.1.9")
        self.assertIsNone(self.service._worker)
        self.window._notify.assert_called_once()

    def test_scan_failed_marks_count_with_error_tone(self):
        self.service.page = self.page
        self.service._scan_failed("网络异常")
        self.assertEqual(self.page.count_label.text(), "扫描失败")
        self.assertIn(
            theme.tone_color("error").name().lower(),
            self.page.count_label.styleSheet().lower(),
        )
        self.assertEqual(self.page.footer.status.text(), "扫描失败：网络异常")

    def test_stream_signal_updates_page_immediately(self):
        with patch(
            "NeoJiYuTrainerUI.Features.Scan.Service.scan_service.default_range",
            return_value=("10.0.0.1", "10.0.0.254"),
        ):
            self.service.attach(self.page)
        self.service.hostFound.emit({"ip": "10.0.0.3", "mac": "AA-BB-CC-DD-EE-FF"})
        QCoreApplication.processEvents()
        self.assertEqual(self.page.table.rowCount(), 1)
        self.assertEqual(self.page.table.item(0, 0).text(), "10.0.0.3")

    def test_scan_task_reports_each_host_as_it_is_found(self):
        from NeoJiYuTrainerUI.Features.Scan.Service import _scan_task

        events = []
        reports = []

        def fake_scan(start, end, progress=None, cancel=None, on_host=None):
            on_host({"ip": "10.0.0.3", "mac": "AA-BB-CC-DD-EE-FF"})
            progress(2, 2)
            return {
                "hosts": [{"ip": "10.0.0.3", "mac": "AA-BB-CC-DD-EE-FF"}],
                "total": 2,
            }

        with patch(
            "NeoJiYuTrainerUI.Features.Scan.Service.scan_service.scan",
            side_effect=fake_scan,
        ) as scan:
            result = _scan_task(
                "10.0.0.1",
                "10.0.0.2",
                reports.append,
                on_host=events.append,
            )
        self.assertEqual(events, [{"ip": "10.0.0.3", "mac": "AA-BB-CC-DD-EE-FF"}])
        self.assertEqual(result["total"], 2)
        self.assertEqual(scan.call_args.kwargs["on_host"], events.append)
        self.assertEqual(reports, ["已扫描 2/2"])

    def test_start_scan_shows_host_before_worker_finishes(self):
        import NeoJiYuTrainer.Features.Scan.Service as core_scan

        release = threading.Event()

        def fake_scan(start, end, progress=None, cancel=None, on_host=None):
            on_host({"ip": "10.0.0.8", "mac": "AA-BB-CC-DD-EE-88"})
            release.wait(2)
            return {
                "hosts": [{"ip": "10.0.0.8", "mac": "AA-BB-CC-DD-EE-88"}],
                "total": 1,
            }

        with (
            patch(
                "NeoJiYuTrainerUI.Features.Scan.Service.scan_service.default_range",
                return_value=("10.0.0.1", "10.0.0.254"),
            ),
            patch.object(core_scan, "scan", side_effect=fake_scan),
        ):
            self.service.attach(self.page)
            try:
                self.service.start_scan("10.0.0.1", "10.0.0.2")
                deadline = time.monotonic() + 2
                while self.page.table.rowCount() == 0 and time.monotonic() < deadline:
                    QCoreApplication.processEvents()
                    time.sleep(0.005)
                self.assertEqual(self.page.table.rowCount(), 1)
                self.assertIsNotNone(self.service._worker)
                self.assertTrue(self.service._worker.isRunning())
            finally:
                release.set()
                deadline = time.monotonic() + 3
                while self.service._worker is not None and time.monotonic() < deadline:
                    QCoreApplication.processEvents()
                    time.sleep(0.005)
        self.assertIsNone(self.service._worker)
        self.assertEqual(self.page.table.item(0, 0).text(), "10.0.0.8")

    def test_scan_done_fills_table(self):
        self.service.page = self.page
        self.service._scan_done(
            {"hosts": [{"ip": "10.0.0.3", "mac": "AA-BB-CC-DD-EE-FF"}], "total": 4}
        )
        self.assertEqual(self.page.table.rowCount(), 1)
        self.assertIn("扫描 4 个地址", self.page.count_label.text())


if __name__ == "__main__":
    unittest.main()
