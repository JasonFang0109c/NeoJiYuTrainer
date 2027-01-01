# SPDX-License-Identifier: GPL-3.0-or-later
"""启停学生端页：自动识别本机极域学生端，按状态启动或结束。"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QHBoxLayout, QTableWidgetItem
from qfluentwidgets import BodyLabel, CaptionLabel, PushButton, qconfig
from qfluentwidgets import FluentIcon as FIF

from NeoJiYuTrainer.Features.Student.Data import (
    STUDENT_PORT,
    process_snapshot_signature,
)
from NeoJiYuTrainerUI.Gui.Theme import (
    apply_text_color,
    apply_tone,
    refresh_tone,
    tone_color,
)
from NeoJiYuTrainerUI.Gui.Widgets.Common import SectionCard, page_heading, tool_button
from NeoJiYuTrainerUI.Gui.Widgets.Page import Page, table_widget

# 进程号、映像名、占用端口与程序路径：端口是被独占的关键信息，
# 路径用来判断这个 StudentMain.exe 是不是极域真身。
PROCESS_COLUMNS = ("进程号", "进程名", "占用端口", "程序路径")

# 同一个按钮的两个状态：标签、图标与提示都跟着变。
START_LABEL = "启动学生端"
START_ICON = FIF.PLAY
START_HINT = "本机没有学生端在运行，点一下启动它，恢复极域课堂管理"
STOP_LABEL = "结束学生端"
STOP_ICON = FIF.CANCEL_MEDIUM
STOP_HINT = "学生端正在运行，点一下结束它，腾出被它独占的 4705 端口"


class StudentProcessPage(Page):
    """展示本机学生端进程，按钮按运行状态在启动与结束之间切换。

    程序位置与进程列表全部自动识别：进入页面后周期性刷新，不需要填路径，
    也没有手动刷新入口。

    Attributes:
        processes: 当前列表里展示的进程记录，每项含 pid、name、ports、
            path、genuine 与 creation。
        port_owner: 占用 4705 的学生端进程号，0 表示没人占用。
    """

    toggleRequested = Signal()
    copyPortRequested = Signal()
    # 手动指定学生端主程序位置，对应上游“选择极域主进程位置”。
    choosePathRequested = Signal()
    # 只读检测：查学生端在回环地址上监听的 TCP 端口。
    probePortsRequested = Signal()
    # 双击某一行时把这一行的路径交给界面服务复制并写日志。
    rowPathRequested = Signal(str)

    def __init__(self, parent=None):
        super().__init__("studentproc", parent)
        self.processes = []
        self._busy = False
        self.port_owner = 0
        self.exe_path = ""
        self.port_probe = {}
        self.port_probe_checked = False
        # 首次查询即使结果为空也要写入页面，不能因为“和初始列表一样”而跳过。
        self.loaded = False
        page_heading(self.vbox, "启停学生端")

        # 状态卡片：一句话说明当前情况，下面是程序位置等补充信息。
        status_card = SectionCard(self, spacing=6)
        status_row = QHBoxLayout()
        status_row.setSpacing(10)
        self.status_icon = BodyLabel("", status_card)
        status_row.addWidget(self.status_icon)
        self.status = BodyLabel("正在读取学生端状态…", status_card)
        self._status_tone = "neutral"
        apply_tone(self.status_icon, self._status_tone)
        apply_tone(self.status, self._status_tone)
        qconfig.themeChanged.connect(self._refresh_theme_tones)
        self.status.setWordWrap(True)
        status_row.addWidget(self.status, 1)
        status_card.body.addLayout(status_row)
        self.detail = apply_text_color(CaptionLabel("", status_card), "secondary")
        self.detail.setWordWrap(True)
        self.detail.hide()
        status_card.body.addWidget(self.detail)
        self.vbox.addWidget(status_card)

        self.content_card = SectionCard(self)
        action_row = QHBoxLayout()
        action_row.setSpacing(8)
        self.port_label = apply_text_color(
            BodyLabel("目标端口 %d" % STUDENT_PORT, self.content_card), "primary"
        )
        self.port_label.setToolTip("学生端运行时独占该端口")
        action_row.addWidget(self.port_label)
        action_row.addWidget(
            tool_button(
                FIF.COPY,
                "复制 %d 端口" % STUDENT_PORT,
                self.content_card,
                lambda: self.copyPortRequested.emit(),
            )
        )
        action_row.addWidget(
            tool_button(
                FIF.FOLDER,
                "选择极域主进程位置",
                self.content_card,
                lambda: self.choosePathRequested.emit(),
            )
        )
        action_row.addWidget(
            tool_button(
                FIF.SEARCH,
                "检测学生端监听端口",
                self.content_card,
                lambda: self.probePortsRequested.emit(),
            )
        )
        action_row.addStretch()
        self.toggle_button = PushButton(START_ICON, START_LABEL, self.content_card)
        self.toggle_button.setMinimumHeight(34)
        self.toggle_button.setMinimumWidth(128)
        self.toggle_button.setToolTip(START_HINT)
        self.toggle_button.clicked.connect(lambda: self.toggleRequested.emit())
        action_row.addWidget(self.toggle_button)
        self.content_card.body.addLayout(action_row)

        self.table = table_widget(list(PROCESS_COLUMNS), self.content_card)
        self.table.setColumnWidth(0, 96)
        self.table.setColumnWidth(1, 170)
        self.table.setColumnWidth(2, 170)
        self.table.setToolTip("双击一行可以复制它的程序路径")
        self.table.cellDoubleClicked.connect(self._copy_row)
        self.content_card.body.addWidget(self.table, 1)
        self.vbox.addWidget(self.content_card, 1)

    # ---- 数据 -------------------------------------------------------------

    def is_running(self):
        """本机是否有学生端在运行，决定按钮当前表示启动还是结束。"""
        return bool(self.processes)

    # ---- 状态刷新 ---------------------------------------------------------

    def _update_toggle(self, busy=None):
        """按运行状态刷新按钮文案、图标与提示；不传时沿用当前忙状态。"""
        if busy is not None:
            self._busy = bool(busy)
        running = self.is_running()
        label = STOP_LABEL if running else START_LABEL
        self.toggle_button.setText(label)
        self.toggle_button.setIcon(STOP_ICON if running else START_ICON)
        self.toggle_button.setToolTip(STOP_HINT if running else START_HINT)
        self.toggle_button.setAccessibleName(label)
        self.toggle_button.setEnabled(not self._busy)

    def _set_status(self, text, tone="neutral", icon="", detail=""):
        """更新状态行；``detail`` 为空时隐藏第二行。

        Args:
            text: 状态说明文字。
            tone: 文字语气，取 ``ok``、``warning``、``error`` 或 ``neutral``。
            icon: 状态图标字符。
            detail: 第二行的补充说明。
        """
        self._status_tone = tone
        self.status_icon.setText(icon)
        apply_tone(self.status_icon, tone)
        self.status.setText(text)
        apply_tone(self.status, tone)
        if detail:
            self.detail.setText(detail)
            self.detail.show()
        else:
            self.detail.setText("")
            self.detail.hide()

    def _refresh_theme_tones(self):
        refresh_tone(self.status_icon)
        refresh_tone(self.status)
        for row in range(self.table.rowCount()):
            cell = self.table.item(row, 2)
            if cell is not None and cell.data(Qt.UserRole):
                cell.setForeground(tone_color("error"))

    def set_snapshot(self, snapshot):
        """按一次完整状态快照刷新页面。

        Args:
            snapshot: ``student_status`` 的返回值，含 ``processes``、
                ``exe_path``、``port`` 与 ``port_owner``。
        """
        snapshot = snapshot or {}
        return self.set_processes(
            snapshot.get("processes") or [],
            port_owner=snapshot.get("port_owner", 0),
            exe_path=snapshot.get("exe_path") or "",
        )

    def set_processes(self, processes, port_owner=None, exe_path=""):
        """填入进程列表，并让按钮切换到与状态相符的动作。

        Args:
            processes: 每项含 ``pid``、``name``、``ports`` 等字段的记录列表。
            port_owner: 占用 4705 的进程号；None 表示按列表自己判断。
            exe_path: 可执行文件路径，用于状态说明的第二行。
        """
        self.processes = list(processes or [])
        self.exe_path = exe_path or ""
        self.loaded = True
        if port_owner is None:
            port_owner = next(
                (
                    item["pid"]
                    for item in self.processes
                    if STUDENT_PORT in (item.get("ports") or [])
                ),
                0,
            )
        self.port_owner = int(port_owner or 0)
        # 轮询每 2 秒来一次，数据没变时不要整表重建；重建会丢掉滚动位置
        # 并触发一次全表重绘。
        signature = process_snapshot_signature(
            {
                "processes": self.processes,
                "port_owner": self.port_owner,
                "exe_path": self.exe_path,
            }
        )
        if getattr(self, "_process_signature", None) == signature:
            return False
        self._process_signature = signature
        # 进程签名变化说明当前展示的已是另一批进程，旧探测结果不再对应当前状态。
        self.port_probe = {}
        self.port_probe_checked = False
        self.table.setRowCount(len(self.processes))
        for row, item in enumerate(self.processes):
            ports = "、".join(str(port) for port in item.get("ports") or []) or "-"
            path = item.get("path") or "不可读（需要管理员权限）"
            if item.get("path") and not item.get("genuine"):
                path += "（同目录没有 LibTDMaster.dll）"
            values = (str(item.get("pid", "")), item.get("name", ""), ports, path)
            for column, value in enumerate(values):
                cell = QTableWidgetItem(value)
                cell.setToolTip(value)
                if column == 3:
                    # 显示文本会附加“不可读”或“LibTDMaster”说明，复制时要用原始路径。
                    cell.setData(Qt.UserRole, item.get("path") or "")
                if column == 2 and STUDENT_PORT in (item.get("ports") or []):
                    # 4705 被占用就是本页存在的理由，单独标出来；数据标记
                    # 供主题切换时重新取色。
                    cell.setForeground(tone_color("error"))
                    cell.setData(Qt.UserRole, True)
                self.table.setItem(row, column, cell)
            self.table.setRowHeight(row, 38)
        self._refresh_status()
        return True

    def _port_probe_summary(self):
        """把回环监听端口的检测结果拼成一行补充说明。"""
        if not self.port_probe_checked:
            return ""
        if not self.port_probe:
            return "。未检测到学生端在回环地址上的监听端口"
        parts = [
            "PID %d：%s" % (pid, "、".join(str(port) for port in ports))
            for pid, ports in sorted(self.port_probe.items())
            if ports
        ]
        if not parts:
            return "。未检测到学生端在回环地址上的监听端口"
        return "。回环监听端口 %s" % "；".join(parts)

    def set_port_probe(self, ports_by_pid, checked=False):
        """显示回环监听端口的检测结果。

        Args:
            ports_by_pid: ``{进程号: [端口]}``，空字典表示没有查到。
            checked: 是否已经做过一次检测；未检测时只显示提示。
        """
        self.port_probe = dict(ports_by_pid or {})
        self.port_probe_checked = bool(checked)
        self._refresh_status()

    def _refresh_status(self):
        """按进程、端口与路径三样事实写状态说明。"""
        count = len(self.processes)
        if not count:
            self._set_status(
                "本机没有正在运行的学生端进程，%d 端口已腾出" % STUDENT_PORT,
                "warning",
                "●",
                self._port_probe_summary(),
            )
        else:
            decoys = [
                item
                for item in self.processes
                if item.get("path") and not item.get("genuine")
            ]
            if self.port_owner:
                text = "学生端正在运行（PID %d），已独占 %d 端口" % (
                    self.port_owner,
                    STUDENT_PORT,
                )
                tone, icon = "ok", "●"
            else:
                text = "检测到 %d 个学生端进程，但都没有占用 %d" % (
                    count,
                    STUDENT_PORT,
                )
                tone, icon = "error", "!"
            detail = "共 %d 个学生端进程" % count
            if decoys:
                detail += (
                    "；其中 %d 个目录里没有 LibTDMaster.dll，可能不是极域学生端"
                    % len(decoys)
                )
            path = self.exe_path or next(
                (item.get("path") for item in self.processes if item.get("path")), ""
            )
            if path:
                detail += "。程序位置：%s" % path
            detail += self._port_probe_summary()
            self._set_status(text, tone, icon, detail)
        self._update_toggle()

    def set_busy(self, busy):
        """任务执行期间禁用按钮，避免重复触发。"""
        self._update_toggle(busy)

    # ---- 小动作 -----------------------------------------------------------

    def copy_text(self, text):
        """把文本复制到剪贴板，返回是否真的复制了。"""
        if not text:
            return False
        QGuiApplication.clipboard().setText(text)
        return True

    def _copy_row(self, row, _column):
        """双击进程行时把这一行的程序路径交给界面服务复制。"""
        item = self.table.item(row, 3)
        if item is not None:
            self.table.selectRow(row)
            # 路径不可读时也交给服务层给出统一提示，不能静默无响应。
            self.rowPathRequested.emit(str(item.data(Qt.UserRole) or ""))
