"""课堂助手的内置帮助窗口。"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QPushButton, QTextBrowser, QVBoxLayout

HELP_HTML = """
<h2>课堂窗口</h2>
<p>老师全屏广播时，程序会自动把广播窗口恢复成可移动、可缩放的窗口。
广播窗口被铺满时按 <b>Esc</b> 可以退出全屏；在窗口上点右键，可以切换
“广播窗口全屏”“广播窗口置顶”或关闭广播窗口。</p>

<h2>课堂防护</h2>
<p>“课堂防护”用于拦截极域对你电脑的监视、控制、关闭窗口和结束进程。
在“课堂防护”页按需要勾选后点“启用防护”。启用期间关闭窗口会保留防护；
需要完全退出时点“停止防护”。</p>

<h2>常见问题</h2>
<p>如果右键菜单没有出现，请先在“课堂防护”页启用防护；窗口自动修复本身
不依赖防护，关闭防护后仍会继续工作。</p>
"""


class HelpDialog(QDialog):
    """与上游帮助窗口对应的内置说明窗口。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("NeoJiYuTrainer 帮助")
        self.resize(560, 560)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        layout = QVBoxLayout(self)
        browser = QTextBrowser(self)
        browser.setOpenExternalLinks(True)
        browser.setHtml(HELP_HTML)
        layout.addWidget(browser, 1)
        close_button = QPushButton("关闭", self)
        close_button.clicked.connect(self.close)
        layout.addWidget(close_button, 0, Qt.AlignRight)
