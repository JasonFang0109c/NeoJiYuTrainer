# SPDX-License-Identifier: GPL-3.0-or-later
"""局域网扫描页：按地址段扫出在线主机与物理地址。"""

from PySide6.QtCore import QSignalBlocker, Signal, Slot
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QSizePolicy,
    QTableWidgetItem,
)
from qfluentwidgets import BodyLabel, CaptionLabel, LineEdit, PushButton, qconfig
from qfluentwidgets import FluentIcon as FIF

from NeoJiYuTrainerUI.Gui.Theme import apply_text_color, apply_tone, refresh_tone
from NeoJiYuTrainerUI.Gui.Widgets.Common import (
    SectionCard,
    card_heading,
    page_heading,
    task_footer_card,
)
from NeoJiYuTrainerUI.Gui.Widgets.Page import Page, table_widget


class ScanPage(Page):
    """填写扫描范围，列表显示响应 ARP 的主机。

    扫描结果只用于查看与挑选目标：双击一行，或选中后点“设为当前目标”，
    就能把那个地址填进“目标地址”，接着去其它页面发消息、重启或传文件。
    """

    scanRequested = Signal(str, str)
    cancelRequested = Signal()
    targetRequested = Signal(str)
    localRangeRequested = Signal()

    def __init__(self, parent=None):
        super().__init__("scan", parent)
        page_heading(self.vbox, "局域网扫描")

        self.range_card = SectionCard(self)
        self.range_card.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.vbox.addWidget(self.range_card)
        card_heading(
            self.range_card,
            "扫描范围",
            "即使设备未响应常规探测，也可能被发现；每次只能扫描一个网段。",
            self.range_card,
        )
        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(
            apply_text_color(BodyLabel("起始地址", self.range_card), "primary")
        )
        self.start_edit = LineEdit(self.range_card)
        self.start_edit.setPlaceholderText("192.168.1.1")
        self.start_edit.setClearButtonEnabled(True)
        self.start_edit.setMinimumWidth(160)
        row.addWidget(self.start_edit)
        row.addWidget(
            apply_text_color(BodyLabel("结束地址", self.range_card), "primary")
        )
        self.end_edit = LineEdit(self.range_card)
        self.end_edit.setPlaceholderText("192.168.1.254")
        self.end_edit.setClearButtonEnabled(True)
        self.end_edit.setMinimumWidth(160)
        row.addWidget(self.end_edit)
        self.local_button = PushButton("本机网段", self.range_card)
        self.local_button.setIcon(FIF.HOME)
        self.local_button.clicked.connect(
            lambda checked=False: self.localRangeRequested.emit()
        )
        row.addWidget(self.local_button)
        row.addStretch()
        self.range_card.body.addLayout(row)

        self.content_card = SectionCard(self, spacing=10)
        self.vbox.addWidget(self.content_card, 1)
        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        title_row.addWidget(
            apply_text_color(BodyLabel("在线主机", self.content_card), "primary")
        )
        self.count_label = CaptionLabel("尚未扫描", self.content_card)
        self._count_tone = "neutral"
        apply_tone(self.count_label, self._count_tone)
        qconfig.themeChanged.connect(self._refresh_theme_tones)
        title_row.addWidget(self.count_label)
        title_row.addStretch()
        self.use_button = PushButton("设为当前目标", self.content_card)
        self.use_button.setIcon(FIF.SEND)
        self.use_button.setEnabled(False)
        self.use_button.clicked.connect(lambda checked=False: self._emit_selected())
        title_row.addWidget(self.use_button)
        self.content_card.body.addLayout(title_row)

        self._host_keys = set()
        self._busy = False
        self.table = table_widget(["IP 地址", "MAC 地址"], self.content_card)
        self.table.verticalHeader().setDefaultSectionSize(36)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setColumnWidth(0, 300)
        self.table.setColumnWidth(1, 260)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        self.table.itemDoubleClicked.connect(self._emit_target)
        self.content_card.body.addWidget(self.table, 1)

        self.footer_card, self.footer = task_footer_card(self, "开始扫描", FIF.SEARCH)
        self.vbox.addWidget(self.footer_card)
        self.footer.requested.connect(lambda: self._emit_scan())
        self.footer.cancelled.connect(lambda: self.cancelRequested.emit())

    # ---- 输入与结果 -------------------------------------------------------

    def range_values(self):
        """返回输入框里的起止地址，空串表示交给调用方补默认值。"""
        return self.start_edit.text().strip(), self.end_edit.text().strip()

    def set_range(self, start, end):
        """把起止地址填进输入框，供“本机网段”回填。"""
        self.start_edit.setText(start)
        self.end_edit.setText(end)

    def hosts(self):
        """返回表格里当前显示的扫描结果。"""
        result = []
        for row in range(self.table.rowCount()):
            ip_item = self.table.item(row, 0)
            mac_item = self.table.item(row, 1)
            if ip_item is None:
                continue
            result.append(
                {
                    "ip": ip_item.text(),
                    "mac": mac_item.text() if mac_item is not None else "",
                }
            )
        return result

    @staticmethod
    def _ip_sort_key(ip):
        """把地址转成可比较的四段数字，保证实时插入的行也按地址排序。"""
        parts = str(ip).split(".")
        if len(parts) == 4 and all(part.isdigit() for part in parts):
            return tuple(int(part) for part in parts)
        return (999, 999, 999, 999)

    def add_host(self, host):
        """实时追加一条扫描发现的主机，按地址插入到对应行。

        扫描线程每发现一台在线主机就发射信号，经队列连接在界面线程调用本方法；
        重复回调直接忽略。
        """
        ip = str(host.get("ip") or "").strip()
        if not ip or ip in self._host_keys:
            return
        mac = str(host.get("mac") or "")
        key = self._ip_sort_key(ip)
        row = 0
        while row < self.table.rowCount():
            item = self.table.item(row, 0)
            if item is not None and self._ip_sort_key(item.text()) > key:
                break
            row += 1
        self.table.setUpdatesEnabled(False)
        try:
            self.table.insertRow(row)
            self.table.setItem(row, 0, QTableWidgetItem(ip))
            self.table.setItem(row, 1, QTableWidgetItem(mac))
        finally:
            self.table.setUpdatesEnabled(True)
        self._host_keys.add(ip)
        count = self.table.rowCount()
        self.count_label.setText("发现 %d 台在线" % count)
        self._count_tone = "ok"
        apply_tone(self.count_label, self._count_tone)

    def set_hosts(self, hosts, total=0, completed=None):
        """用扫描结果重建列表，并更新数量提示。

        Args:
            hosts: ``{"ip", "mac"}`` 列表。
            total: 本次扫描的地址数量；为 0 时只显示在线台数。
            completed: 实际完成的地址数；取消时小于 total，None 表示全部完成。
        """
        self._host_keys = {str(item["ip"]) for item in hosts}
        self.table.setUpdatesEnabled(False)
        try:
            self.table.setRowCount(len(hosts))
            for row, item in enumerate(hosts):
                self.table.setItem(row, 0, QTableWidgetItem(item["ip"]))
                self.table.setItem(row, 1, QTableWidgetItem(item.get("mac", "")))
        finally:
            self.table.setUpdatesEnabled(True)
        with QSignalBlocker(self.table.selectionModel()):
            self.table.clearSelection()
        self._on_selection_changed()
        parts = ["发现 %d 台在线" % len(hosts)]
        if total:
            scanned = total if completed is None else max(0, min(int(completed), total))
            if scanned < total:
                parts.append("扫描 %d/%d 个地址" % (scanned, total))
            else:
                parts.append("扫描 %d 个地址" % total)
        self.count_label.setText("、".join(parts))
        self._count_tone = "ok" if hosts else "neutral"
        apply_tone(self.count_label, self._count_tone)

    def _refresh_theme_tones(self):
        refresh_tone(self.count_label)

    def selected_host(self):
        """返回当前选中行的 IP；没有选中时返回空串。"""
        model = self.table.selectionModel()
        rows = model.selectedRows() if model is not None else []
        if not rows:
            return ""
        item = self.table.item(rows[0].row(), 0)
        return item.text() if item is not None else ""

    # ---- 状态与信号 -------------------------------------------------------

    def set_busy(self, busy, cancellable=False, queueable=False):
        """扫描期间锁住范围输入，并按需放开取消按钮。"""
        self._busy = bool(busy)
        self.start_edit.setEnabled(not busy)
        self.end_edit.setEnabled(not busy)
        self.local_button.setEnabled(not busy)
        self.use_button.setEnabled(not busy and bool(self.selected_host()))
        self.footer.set_busy(busy, cancellable, queueable)

    def reset_progress(self):
        """开始新一轮扫描前清掉上一轮的状态文字与结果。"""
        self.footer.set_status("")
        self.count_label.setText("正在扫描…")
        self._count_tone = "neutral"
        apply_tone(self.count_label, self._count_tone)
        self._host_keys.clear()
        self.table.setRowCount(0)
        self.use_button.setEnabled(False)

    def set_status(self, text):
        """把进度文字写到任务底栏。"""
        self.footer.set_status(text)

    def set_scan_failed(self):
        """扫描失败时把结果计数切换为错误语义色。"""
        self.count_label.setText("扫描失败")
        self._count_tone = "error"
        apply_tone(self.count_label, self._count_tone)

    @Slot()
    def _emit_scan(self):
        start, end = self.range_values()
        self.scanRequested.emit(start, end)

    @Slot()
    def _on_selection_changed(self):
        self.use_button.setEnabled(bool(self.selected_host()) and not self._busy)

    @Slot()
    def _emit_selected(self):
        host = self.selected_host()
        if host:
            self.targetRequested.emit(host)

    @Slot(QTableWidgetItem)
    def _emit_target(self, item):
        """双击任意单元格，把该行的地址送给“目标地址”。"""
        ip_item = self.table.item(item.row(), 0)
        if ip_item is not None:
            self.targetRequested.emit(ip_item.text())
