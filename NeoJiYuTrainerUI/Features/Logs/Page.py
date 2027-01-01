# SPDX-License-Identifier: GPL-3.0-or-later
"""运行日志页：筛选、勾选、导出与删除运行日志。"""

import json
import time

from PySide6.QtCore import QSignalBlocker, Qt, QThread, QTimer, Signal, Slot
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QTableWidgetItem
from qfluentwidgets import CaptionLabel, SearchLineEdit
from qfluentwidgets import FluentIcon as FIF

from NeoJiYuTrainer.Features.Logs.Data import LOG_CATEGORY_NAMES, LOG_LEVELS
from NeoJiYuTrainer.Shared.Logs import Reader
from NeoJiYuTrainer.Shared.Logs.Events import record_key
from NeoJiYuTrainerUI.Features.Logs.Data import SOURCE_LABELS, LogEntryView
from NeoJiYuTrainerUI.Gui.Theme import apply_text_color
from NeoJiYuTrainerUI.Gui.Widgets.Common import (
    FluentComboBox,
    SectionCard,
    page_heading,
    tool_button,
)
from NeoJiYuTrainerUI.Gui.Widgets.Page import (
    LogHeaderView,
    LogTableWidget,
    Page,
    table_widget,
)

_SOURCE_OPTIONS = [
    (SOURCE_LABELS[source], source)
    for source in ("gui", "cli", "host", "net", "guard", "fatal")
]
_SOURCE_OPTIONS.append(("全部来源", "all"))
_SOURCE_OPTIONS = tuple(_SOURCE_OPTIONS)


class _RecordReader(QThread):
    """在工作线程读取各来源文件，避免轮转备份拖慢 GUI。"""

    completed = Signal(object, str, int)

    def __init__(
        self, directory, source, limit, include_backups, generation, parent=None
    ):
        super().__init__(parent)
        self.directory = directory
        self.source = source
        self.limit = limit
        self.include_backups = include_backups
        self.generation = generation

    def run(self):
        try:
            records = Reader.recent_records(
                self.directory,
                source=self.source,
                limit=self.limit,
                include_backups=self.include_backups,
            )
        except Exception as error:
            self.completed.emit([], str(error), self.generation)
        else:
            self.completed.emit(records, "", self.generation)


class LogPage(Page):
    """展示运行日志，支持按关键字、功能与级别筛选。

    Attributes:
        store: 日志存储，页面通过信号与其保持同步。
    """

    exportSelectedRequested = Signal(object)
    deleteSelectedRequested = Signal(object)
    cancelRequested = Signal()
    readError = Signal(str)

    def __init__(self, store, parent=None):
        super().__init__("logs", parent)
        self.store = store
        # 行号与 uid 双向映射，配合缓存的可搜索文本，
        # 刷新统计时不必再逐个单元格取文本。
        self._row_by_uid = {}
        self._uid_by_row = []
        self._entry_by_uid = {}
        self._meta_by_uid = {}
        # 勾选与可见集合按 uid 记录，删除或淘汰行时不会错位。
        self._checked_uids = set()
        self._visible_uids = set()
        self._query = ""
        self._category = "全部功能"
        self._level = "全部级别"
        self._source = "gui"
        self._external_entries = []
        self._reader_thread = None
        self._reader_threads = []
        self._reader_generation = 0
        self._external_loaded = False
        # 回填历史日志时先挂起筛选，最后统一计算一次可见行。
        self._suspend_filter = False
        page_heading(self.vbox, "运行日志")
        toolbar = QHBoxLayout()
        self.search = SearchLineEdit(self)
        self.search.setPlaceholderText("搜索日志")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._on_query_changed)
        self.source_filter = FluentComboBox(self)
        for label, source in _SOURCE_OPTIONS:
            self.source_filter.addItem(label, userData=source)
        self.source_filter.currentIndexChanged.connect(self._source_changed)
        self.category = FluentComboBox(self)
        self.category.addItems(list(LOG_CATEGORY_NAMES))
        self.category.currentIndexChanged.connect(self.apply_filter)
        self.level_filter = FluentComboBox(self)
        self.level_filter.addItems(["全部级别"] + [str(level) for level in LOG_LEVELS])
        self.level_filter.currentIndexChanged.connect(self.apply_filter)
        self.include_backups = QCheckBox("包含备份", self)
        self.include_backups.setToolTip("读取轮转备份中的较早日志")
        self.include_backups.toggled.connect(self._include_backups_changed)
        self.refresh_button = tool_button(
            FIF.SYNC, "刷新其他来源日志", self, self.refresh_external
        )
        self.cancel_button = tool_button(
            FIF.CANCEL, "取消当前发送", self, self.cancelRequested.emit
        )
        self.cancel_button.setEnabled(False)
        self.export_button = tool_button(
            FIF.SAVE, "导出选中日志", self, self._export_selected
        )
        self.delete_button = tool_button(
            FIF.DELETE, "删除选中日志", self, self._delete_selected
        )
        toolbar.addWidget(self.search, 1)
        toolbar.addWidget(self.source_filter)
        toolbar.addWidget(self.category)
        toolbar.addWidget(self.level_filter)
        toolbar.addWidget(self.include_backups)
        toolbar.addWidget(self.refresh_button)
        for button in [self.cancel_button, self.export_button, self.delete_button]:
            toolbar.addWidget(button)

        self.content_card = SectionCard(self, spacing=10)
        self.content_card.body.addLayout(toolbar)
        self.table = table_widget(
            ["", "时间", "级别", "来源", "功能", "内容", "线程", "输出位置"],
            self.content_card,
            LogTableWidget,
            stretch_last=False,
        )
        # 行高统一由表头默认值控制，追加时不必逐行设置。
        self.table.verticalHeader().setDefaultSectionSize(38)
        self.table.setHorizontalHeader(LogHeaderView(Qt.Horizontal, self.table))
        header = self.table.horizontalHeader()
        self.select_all_checkbox = header.select_all_checkbox
        self.select_all_checkbox.toggled.connect(self._toggle_visible_rows)
        header.setMinimumSectionSize(40)
        # 初始宽度之后列宽可以拖动；功能列仍随窗口宽度自适应。
        for column, width in (
            (0, 42),
            (1, 190),
            (2, 112),
            (3, 116),
            (4, 96),
            (5, 220),
            (6, 145),
            (7, 165),
        ):
            self.table.setColumnWidth(column, width)
        self.table.itemChanged.connect(self._item_changed)
        self.table.horizontalScrollBar().valueChanged.connect(
            self._position_header_checkbox
        )
        self.content_card.body.addWidget(self.table, 1)
        self.count_label = apply_text_color(
            CaptionLabel("0 条记录", self.content_card), "secondary"
        )
        self.count_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.content_card.body.addWidget(self.count_label)
        self.vbox.addWidget(self.content_card, 1)
        store.added.connect(self._append_entry)
        store.removed.connect(self._remove_entries)
        store.cleared.connect(self._clear_entries)
        store.refreshed.connect(self._replace_external_entries)
        store.levelChanged.connect(self._level_changed)
        self._follow_latest = True
        self._scroll_timer = QTimer(self)
        self._scroll_timer.setSingleShot(True)
        self._scroll_timer.setInterval(0)
        self._scroll_timer.timeout.connect(self._scroll_to_latest)
        self.table.verticalScrollBar().valueChanged.connect(self._on_vertical_scroll)
        # 每敲一个字都扫全表会明显顿挫，停顿一下再筛更跟手。
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(150)
        self._filter_timer.timeout.connect(self.apply_filter)
        # 连续追加日志时勾选统计只刷新一次，不必每条都动控件。
        self._selection_timer = QTimer(self)
        self._selection_timer.setSingleShot(True)
        self._selection_timer.setInterval(0)
        self._selection_timer.timeout.connect(self._refresh_selection_controls)
        self._suspend_filter = True
        # 回填历史日志时先关闭重绘，整批插完再统一刷新一次。
        self.table.setUpdatesEnabled(False)
        try:
            history = self.store.snapshot_entries()
            # 一次分配行数再逐格填，比每条 insertRow 少 2000 次表模型增删。
            self.table.setRowCount(len(history))
            for row, entry in enumerate(history):
                self._append_entry(entry, row)
        finally:
            self.table.setUpdatesEnabled(True)
            self._suspend_filter = False
        self.apply_filter()
        self._position_header_checkbox()

    @Slot(object)
    def _append_entry(self, entry, row=None):
        if row is None and self._source not in ("gui", "all"):
            return
        if self.category.findText(entry.category) < 0:
            self.category.addItem(entry.category)
        self._trim_rows()
        if row is None:
            row = self.table.rowCount()
            self.table.blockSignals(True)
            try:
                self.table.insertRow(row)
            finally:
                self.table.blockSignals(False)
        self.table.blockSignals(True)
        try:
            checkbox = QTableWidgetItem()
            checkbox.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
            checkbox.setCheckState(Qt.Unchecked)
            checkbox.setData(Qt.UserRole, entry.uid)
            checkbox.setToolTip("选中这条日志")
            self.table.setItem(row, 0, checkbox)
            values = [
                entry.time,
                str(entry.level),
                SOURCE_LABELS.get(entry.source, entry.source),
                entry.category,
                entry.message,
                "%s (%d)" % (entry.thread_name, entry.thread_id),
                "%s:%d" % (entry.logger_name, entry.line_number),
            ]
            tooltip = entry.as_text()
            for column, value in enumerate(values, start=1):
                item = QTableWidgetItem(value.replace("\r", "").replace("\n", " "))
                item.setToolTip(tooltip)
                self.table.setItem(row, column, item)
        finally:
            self.table.blockSignals(False)
        self._row_by_uid[entry.uid] = row
        self._uid_by_row.append(entry.uid)
        self._entry_by_uid[entry.uid] = entry
        # 筛选字段预先算好，后续刷新只做字符串比较。
        self._meta_by_uid[entry.uid] = (
            entry.source,
            entry.category,
            str(entry.level),
            " ".join(
                [
                    *values,
                    entry.details,
                    entry.event,
                    json.dumps(entry.attrs, ensure_ascii=False, default=str),
                    json.dumps(entry.error, ensure_ascii=False, default=str),
                ]
            ).casefold(),
        )
        if self._suspend_filter:
            return
        matched = self._refresh_row(row, entry.uid)
        # 表里第一次出现可见行时，全选框与导出、删除按钮要从禁用变成可用；
        # 原来已经是全选时，多一条可见记录也该马上取消全选。这两种情况同步刷，
        # 其余追加只登记一次合并刷新。
        if matched and (
            not self.select_all_checkbox.isEnabled()
            or self.select_all_checkbox.isChecked()
        ):
            self._refresh_selection_controls()
        else:
            self._request_selection_update()
        if matched:
            self._request_scroll()

    def _request_scroll(self):
        """登记一次滚动请求，同一批追加里只真正滚动一次。"""
        if not self._scroll_timer.isActive():
            self._scroll_timer.start()

    @Slot(int)
    def _on_vertical_scroll(self, value):
        """记录用户是否停留在底部，上翻阅读时不再被新日志强行拉回。"""
        scrollbar = self.table.verticalScrollBar()
        self._follow_latest = value >= scrollbar.maximum() - 2

    def _scroll_to_latest(self):
        """滚到最后一条记录；用户上翻或页面不可见时保持当前位置。"""
        if self._follow_latest and self.isVisible():
            self.table.scrollToBottom()

    def showEvent(self, event):
        """切回日志页时，如果仍跟随末尾就定位到最新记录。"""
        super().showEvent(event)
        if self._follow_latest:
            self.table.scrollToBottom()
        needs_external = self._source != "gui" or self.include_backups.isChecked()
        if needs_external and not self._external_loaded and not self._reader_threads:
            self.refresh_external()

    @Slot(int)
    def _source_changed(self, _index):
        source = self.source_filter.currentData()
        self._source = str(source or "gui")
        self.apply_filter()
        self.refresh_external()

    @Slot(bool)
    def _include_backups_changed(self, _checked):
        self.refresh_external()

    def refresh_external(self):
        """异步刷新磁盘来源；GUI 实时记录仍由 LogStore 信号更新。"""
        directory = getattr(self.store, "log_directory", None)
        source = self._source
        include_backups = self.include_backups.isChecked()
        self._reader_generation += 1
        generation = self._reader_generation
        self._external_loaded = False
        if directory is None or (source == "gui" and not include_backups):
            self._replace_external_entries([])
            self._external_loaded = True
            return
        thread = _RecordReader(
            directory,
            source,
            self.store.entries.maxlen or 2000,
            include_backups,
            generation,
            self,
        )
        self._reader_thread = thread
        self._reader_threads.append(thread)
        thread.completed.connect(self._on_external_records)
        thread.finished.connect(lambda worker=thread: self._reader_finished(worker))
        thread.finished.connect(thread.deleteLater)
        self.refresh_button.setEnabled(False)
        thread.start()

    @Slot(object, str, int)
    def _on_external_records(self, records, error, generation):
        if generation != self._reader_generation:
            return
        if error:
            self._external_loaded = False
            self.readError.emit("日志读取失败：%s" % error)
            return
        self._external_loaded = True
        self.store.replace_external(records)

    def _reader_finished(self, worker):
        if worker in self._reader_threads:
            self._reader_threads.remove(worker)
        if self._reader_thread is worker:
            self._reader_thread = None
        self.refresh_button.setEnabled(not self._reader_threads)
        window = self.window()
        if (
            not self._reader_threads
            and getattr(window, "_quit_requested", False)
            and getattr(window, "close_after_task", False)
        ):
            QTimer.singleShot(0, window.close)

    def shutdown(self, timeout_ms=5000):
        """丢弃在途读取并等待读取线程退出；返回线程是否已全部结束。"""
        self._reader_generation += 1
        deadline = time.monotonic() + max(0, timeout_ms) / 1000.0
        for thread in tuple(self._reader_threads):
            if not thread.isRunning():
                continue
            remaining = max(0, int((deadline - time.monotonic()) * 1000))
            thread.wait(remaining)
        return not any(thread.isRunning() for thread in self._reader_threads)

    @Slot(object)
    def _replace_external_entries(self, records):
        """替换只读来源并保持统一的最近记录窗口。"""
        current = [
            entry
            for entry in self.store.snapshot_entries()
            if self._source == "all" or entry.source == self._source
        ]
        current_keys = {
            record_key(entry.record) for entry in current if entry.record is not None
        }
        new_external = []
        for record in records:
            if isinstance(record, LogEntryView):
                entry = record
                key = record_key(entry.record) if entry.record is not None else None
            else:
                key = record_key(record)
                entry = self.store.allocate_entry(record)
            if key is not None and key in current_keys:
                continue
            new_external.append(entry)
        combined = sorted(
            [*current, *new_external],
            key=lambda entry: (entry.time, entry.pid, entry.seq),
        )
        limit = self.store.entries.maxlen
        if limit:
            combined = combined[-limit:]
        store_keys = self.store.current_record_keys
        self._external_entries = [
            entry
            for entry in combined
            if entry.record is None or record_key(entry.record) not in store_keys
        ]
        self._rebuild_rows(combined)

    def _rebuild_rows(self, entries):
        self._suspend_filter = True
        self.table.setUpdatesEnabled(False)
        self.table.blockSignals(True)
        try:
            self.table.setRowCount(len(entries))
            self._row_by_uid.clear()
            self._uid_by_row.clear()
            self._entry_by_uid.clear()
            self._meta_by_uid.clear()
            self._checked_uids.clear()
            self._visible_uids.clear()
            for row, entry in enumerate(entries):
                self._append_entry(entry, row)
        finally:
            self.table.blockSignals(False)
            self.table.setUpdatesEnabled(True)
            self._suspend_filter = False
        self.apply_filter()
        self._position_header_checkbox()

    def _trim_rows(self, *, force=False):
        """追加期间按批裁剪，刷新统计时收敛到存储上限。

        每追加一条就删一行会让整表反复前移；批内暂留一成缓冲，
        合并刷新时必须裁掉余量，避免已淘汰记录仍显示为可勾选。
        """
        limit = self.store.entries.maxlen
        excess = self.table.rowCount() - limit
        if excess <= 0 or (not force and self.table.rowCount() <= limit * 1.1):
            return
        self._drop_rows(excess)

    def _drop_rows(self, count):
        """从头部删除若干行并同步行号映射，避免整表重建。"""
        count = min(count, len(self._uid_by_row))
        if count <= 0:
            return
        dropped = self._uid_by_row[:count]
        self.table.blockSignals(True)
        try:
            if not self.table.model().removeRows(0, count):
                for _ in range(count):
                    self.table.removeRow(0)
        finally:
            self.table.blockSignals(False)
        del self._uid_by_row[:count]
        for uid in dropped:
            self._row_by_uid.pop(uid, None)
            self._entry_by_uid.pop(uid, None)
            self._meta_by_uid.pop(uid, None)
            self._checked_uids.discard(uid)
            self._visible_uids.discard(uid)
        # 剩余记录整体前移，重编号只做一次。
        for index, uid in enumerate(self._uid_by_row):
            self._row_by_uid[uid] = index

    @Slot(str)
    def _on_query_changed(self, _text):
        """关键字变化后稍等再筛，避免逐字符扫全表。"""
        self._filter_timer.start()

    @Slot(str)
    def _level_changed(self, _level):
        self.apply_filter()

    def _matches(self, uid):
        """判断一条记录是否满足当前的关键字、功能与级别条件。"""
        source, category, level, text = self._meta_by_uid.get(uid, ("", "", "", ""))
        return (
            (self._source == "all" or source == self._source)
            and (self._category == "全部功能" or category == self._category)
            and (self._level == "全部级别" or level == self._level)
            and (not self._query or self._query in text)
        )

    def _refresh_row(self, row, uid):
        """按当前筛选条件更新一行的可见性，返回该行是否可见。"""
        matched = self._matches(uid)
        if matched:
            self._visible_uids.add(uid)
        else:
            self._visible_uids.discard(uid)
        self.table.setRowHidden(row, not matched)
        return matched

    def selected_entries(self):
        """按日志顺序返回勾选的记录。"""
        return [
            self._entry_by_uid[uid]
            for uid in self._uid_by_row
            if uid in self._checked_uids and uid in self._entry_by_uid
        ]

    def selected_uids(self):
        """按日志顺序返回勾选记录的 uid。"""
        return [entry.uid for entry in self.selected_entries()]

    def _request_selection_update(self):
        """登记一次勾选统计刷新，同一批追加里只刷新一次。"""
        if not self._selection_timer.isActive():
            self._selection_timer.start()

    def _refresh_selection_controls(self):
        self._selection_timer.stop()
        self._trim_rows(force=True)
        visible_count = len(self._visible_uids)
        selected_count = len(self._checked_uids)
        deletable_count = sum(
            1
            for uid in self._checked_uids
            if uid in self._entry_by_uid
            and self.store.is_deletable(self._entry_by_uid[uid])
        )
        all_checked = visible_count > 0 and self._visible_uids <= self._checked_uids
        with QSignalBlocker(self.select_all_checkbox):
            self.select_all_checkbox.setChecked(all_checked)
        self.select_all_checkbox.setEnabled(visible_count > 0)
        self.export_button.setEnabled(selected_count > 0)
        self.delete_button.setEnabled(deletable_count > 0)
        self.count_label.setText(
            "已筛选 %d / %d 条 | 日志等级 %s | 已选 %d 条"
            % (
                visible_count,
                self.table.rowCount(),
                str(self.store.minimum_level),
                selected_count,
            )
        )

    @Slot(bool)
    def _toggle_visible_rows(self, checked):
        state = Qt.Checked if checked else Qt.Unchecked
        targets = list(self._visible_uids) if checked else list(self._uid_by_row)
        self.table.setUpdatesEnabled(False)
        self.table.blockSignals(True)
        try:
            for uid in targets:
                row = self._row_by_uid.get(uid)
                if row is None:
                    continue
                item = self.table.item(row, 0)
                if item is not None:
                    item.setCheckState(state)
        finally:
            self.table.blockSignals(False)
            self.table.setUpdatesEnabled(True)
        if checked:
            self._checked_uids |= self._visible_uids
        else:
            self._checked_uids.clear()
        self._refresh_selection_controls()

    def _position_header_checkbox(self, *_):
        self.table.horizontalHeader().position_checkbox()

    def _item_changed(self, item):
        if item.column() != 0:
            return
        row = item.row()
        if 0 <= row < len(self._uid_by_row):
            uid = self._uid_by_row[row]
            if item.checkState() == Qt.Checked:
                self._checked_uids.add(uid)
            else:
                self._checked_uids.discard(uid)
        # 单次勾选要立刻反映到表头与按钮，不能等合并刷新。
        self._refresh_selection_controls()

    def _export_selected(self):
        entries = self.selected_entries()
        if entries:
            self.exportSelectedRequested.emit(entries)

    def _delete_selected(self):
        uids = [
            entry.uid
            for entry in self.selected_entries()
            if self.store.is_deletable(entry)
        ]
        if uids:
            self.deleteSelectedRequested.emit(uids)

    @Slot(object)
    def _remove_entries(self, removed):
        # 先处理追加留下的淘汰行，避免删除后行数下降掩盖裁剪余量。
        self._trim_rows(force=True)
        removed_uids = {entry.uid for entry in removed}
        self.table.blockSignals(True)
        try:
            for row in range(self.table.rowCount() - 1, -1, -1):
                if self._uid_by_row[row] in removed_uids:
                    self.table.removeRow(row)
                    del self._uid_by_row[row]
        finally:
            self.table.blockSignals(False)
        for uid in removed_uids:
            self._row_by_uid.pop(uid, None)
            self._entry_by_uid.pop(uid, None)
            self._meta_by_uid.pop(uid, None)
            self._checked_uids.discard(uid)
            self._visible_uids.discard(uid)
        # 删除行会让后续行前移，必须同步更新剩余记录的行号。
        self._row_by_uid = {uid: row for row, uid in enumerate(self._uid_by_row)}
        self._refresh_selection_controls()

    def _clear_entries(self):
        external = [] if self.store.clear_all_sources else self._external_entries
        self._replace_external_entries(external)

    def apply_filter(self, *_):
        """按关键字、功能与级别刷新可见行，最后同步勾选统计。"""
        self._query = self.search.text().casefold().strip()
        self._category = self.category.currentText()
        self._level = self.level_filter.currentText()
        table = self.table
        # 逐行 setRowHidden 会触发大量重排，先关闭更新再一次性刷新。
        table.setUpdatesEnabled(False)
        try:
            # 取消隐藏行的勾选只更新缓存，避免每行再次刷新统计控件。
            with QSignalBlocker(table):
                for row, uid in enumerate(self._uid_by_row):
                    matched = self._matches(uid)
                    if matched:
                        self._visible_uids.add(uid)
                    else:
                        self._visible_uids.discard(uid)
                        # 勾选只对当前可见记录有效，否则导出的条目在列表里看不到。
                        if uid in self._checked_uids:
                            self._checked_uids.discard(uid)
                            item = table.item(row, 0)
                            if item is not None:
                                item.setCheckState(Qt.Unchecked)
                    if table.isRowHidden(row) == matched:
                        table.setRowHidden(row, not matched)
        finally:
            table.setUpdatesEnabled(True)
        self._refresh_selection_controls()

    def export_text(self, entries=None):
        """把指定记录转成导出文本，None 表示导出当前勾选的记录。

        Args:
            entries: 待导出的日志记录列表。

        Returns:
            str: 可直接写入文件的文本。
        """
        if entries is None:
            entries = self.selected_entries()
        return "\n".join(entry.as_text() for entry in entries)

    def export_jsonl(self, entries=None):
        """导出所选的结构化日志，不带读取器的内部路径字段。"""
        if entries is None:
            entries = self.selected_entries()
        lines = []
        for entry in entries:
            record = {
                key: value
                for key, value in (entry.record or {}).items()
                if not key.startswith("_")
            }
            lines.append(json.dumps(record, ensure_ascii=False, separators=(",", ":")))
        return "\n".join(lines) + ("\n" if lines else "")
