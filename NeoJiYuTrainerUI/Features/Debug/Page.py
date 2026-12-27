# SPDX-License-Identifier: GPL-3.0-or-later
"""调试页：复刻上游调试控制台的输出区、命令输入与命令帮助。"""

import html
import time

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import QGridLayout, QHBoxLayout
from qfluentwidgets import FluentIcon as FIF
from qfluentwidgets import (
    LineEdit,
    PushButton,
    TextEdit,
    qconfig,
)

from NeoJiYuTrainer.Features.Debug.Data import HELP_WARNING
from NeoJiYuTrainer.Features.Debug.Service import help_text
from NeoJiYuTrainerUI.Gui.Theme import (
    MONOSPACE_FONT_FAMILIES,
    monospace_font,
    qss_color,
    text_color,
    tone_color,
)
from NeoJiYuTrainerUI.Gui.Widgets.Common import (
    FluentDialog,
    SectionCard,
    card_heading,
    page_heading,
)
from NeoJiYuTrainerUI.Gui.Widgets.Page import Page

OUTPUT_MIN_HEIGHT = 260
HELP_DIALOG_WIDTH = 620
HELP_DIALOG_HEIGHT = 560

QUICK_BUTTONS = (
    ("ss", "爆破注入端", FIF.BROOM),
    ("uj", "强制卸载注入端", FIF.REMOVE),
    ("ckend", "分离本程序与极域", FIF.CUT),
    ("unload-netfilter", "解除网络控制", FIF.DELETE),
    ("fuljydrv", "卸载极域保护驱动", FIF.REMOVE),
    ("crash", "写入合成异常日志测试记录", FIF.SAVE),
    ("rerunst", "启动学生端", FIF.PLAY),
    ("killst", "结束学生端", FIF.POWER_BUTTON),
    ("jypasswd", "读取极域密码", FIF.FINGERPRINT),
)


class DebugPage(Page):
    """调试控制台：输出区、命令输入、帮助与迁移过来的快捷按钮。"""

    commandRequested = Signal(str)
    quickCommandRequested = Signal(str)

    def __init__(self, parent=None):
        super().__init__("debug", parent)
        page_heading(self.vbox, "调试")
        self._history = []
        self._history_index = None
        self._output_entries = []
        self._build_console()
        self._build_quick_actions()
        self.vbox.addStretch(1)
        qconfig.themeChanged.connect(self._refresh_output_colors)
        self.append_output("info", "调试控制台已就绪；输入 help 查看全部命令。")

    def _build_console(self):
        """构造“程序输出和调试命令”卡片。"""
        card = SectionCard(self, spacing=12, margins=(18, 12, 18, 12))
        card.setObjectName("debugConsoleCard")
        card_heading(
            card,
            "程序输出和调试命令",
            "可输入命令查看状态或执行维护操作。手输危险命令会直接执行，请先核对。",
            card,
        )
        self.output = TextEdit(card)
        self.output.setObjectName("debugOutput")
        self.output.setReadOnly(True)
        self.output.setMinimumHeight(OUTPUT_MIN_HEIGHT)
        self.output.setFont(monospace_font())
        card.body.addWidget(self.output)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.input = LineEdit(card)
        self.input.setFont(monospace_font())
        self.input.setPlaceholderText(
            "输入调试命令，例如 killst、ss、findps StudentMain.exe"
        )
        self.input.returnPressed.connect(self._submit)
        self.input.installEventFilter(self)
        row.addWidget(self.input, 1)
        self.execute_button = PushButton(FIF.PLAY, "执行", card)
        self.execute_button.clicked.connect(self._submit)
        row.addWidget(self.execute_button)
        self.help_button = PushButton(FIF.QUESTION, "调试命令", card)
        self.help_button.clicked.connect(self.show_help)
        row.addWidget(self.help_button)
        self.clear_button = PushButton(FIF.BROOM, "清空输出", card)
        self.clear_button.clicked.connect(self._clear_output)
        row.addWidget(self.clear_button)
        card.body.addLayout(row)
        self.vbox.addWidget(card)

    def _build_quick_actions(self):
        """把原来课堂防护页的应急操作迁移到调试页。"""
        card = SectionCard(self, spacing=12, margins=(18, 12, 18, 12))
        card.setObjectName("debugActionsCard")
        card_heading(
            card,
            "调试操作",
            "提供常用的课堂助手操作；危险操作会再次确认。",
            card,
        )
        row = QGridLayout()
        row.setSpacing(8)
        for index, (command, text, icon) in enumerate(QUICK_BUTTONS):
            button = PushButton(icon, text, card)
            button.setMinimumHeight(34)
            button.clicked.connect(
                lambda checked=False, key=command: self.quickCommandRequested.emit(key)
            )
            row.addWidget(button, index // 4, index % 4)
        row.setColumnStretch(4, 1)
        card.body.addLayout(row)
        self.vbox.addWidget(card)

    def _submit(self):
        """把输入框里的命令发出去，并记入上下键历史。"""
        text = self.input.text().strip()
        if not text:
            return
        self._history.append(text)
        self._history_index = None
        self.input.clear()
        self.commandRequested.emit(text)

    def eventFilter(self, watched, event):
        """输入框里用上下键翻阅历史命令。"""
        if watched is self.input and event.type() == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Up and self._history:
                if self._history_index is None:
                    self._history_index = len(self._history) - 1
                else:
                    self._history_index = max(0, self._history_index - 1)
                self.input.setText(self._history[self._history_index])
                return True
            if event.key() == Qt.Key.Key_Down and self._history:
                if self._history_index is not None:
                    self._history_index += 1
                    if self._history_index >= len(self._history):
                        self._history_index = None
                        self.input.clear()
                    else:
                        self.input.setText(self._history[self._history_index])
                return True
        return super().eventFilter(watched, event)

    def append_output(self, level, message):
        """按时间戳、级别与语义色追加一行命令输出。"""
        stamp = time.strftime("%H:%M:%S")
        message = str(message)
        self._output_entries.append((level, message, stamp))
        self.output.append(self._format_output(level, message, stamp))

    @staticmethod
    def _format_output(level, message, stamp):
        """把一条输出渲染成带主题语义色的富文本片段。"""
        tag = {"error": "E", "warning": "W"}.get(level, "I")
        color = (
            tone_color(level)
            if level in ("warning", "error")
            else text_color("primary")
        )
        text = html.escape(message).replace("\n", "<br>")
        return '<span style="color:%s">[%s] [%s] %s</span>' % (
            qss_color(color),
            stamp,
            tag,
            text,
        )

    def _refresh_output_colors(self, *_theme):
        """主题切换后按当前语义色重绘已有输出。"""
        if not self._output_entries:
            return
        scroll = self.output.verticalScrollBar().value()
        self.output.clear()
        for level, message, stamp in self._output_entries:
            self.output.append(self._format_output(level, message, stamp))
        self.output.verticalScrollBar().setValue(scroll)

    def _clear_output(self):
        """清空控制台和用于主题刷新的输出记录。"""
        self._output_entries.clear()
        self.output.clear()

    def show_help(self):
        """弹出与上游相同排版的调试命令帮助。"""
        dialog = FluentDialog("调试命令", "", self)
        dialog.setFixedSize(HELP_DIALOG_WIDTH, HELP_DIALOG_HEIGHT)
        warning = html.escape(HELP_WARNING)
        body = html.escape(help_text().split("\n", 2)[2])
        dialog.contentLabel.setTextFormat(Qt.TextFormat.RichText)
        mono = ", ".join(
            ["'%s'" % name for name in MONOSPACE_FONT_FAMILIES] + ["monospace"]
        )
        dialog.contentLabel.setText(
            '<p style="color:%s">%s</p><pre style="font-family:%s">%s</pre>'
            % (qss_color(tone_color("error")), warning, mono, body)
        )
        dialog.yesButton.setText("知道了")
        dialog.cancelButton.hide()
        dialog.exec()

    def set_busy(self, busy):
        """命令执行期间禁用输入，避免连续触发。"""
        for widget in (self.input, self.execute_button):
            widget.setEnabled(not busy)
        for button in self.findChildren(PushButton):
            if button is not self.help_button:
                button.setEnabled(not busy)
