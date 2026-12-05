"""调试页的界面协调：构造上下文、执行命令并回写输出。"""

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices

from NeoJiYuTrainer.Features.Debug import Service as debug
from NeoJiYuTrainer.Features.Debug.Data import COMMAND_BY_NAME, DANGEROUS_COMMANDS

CATEGORY = "调试"


class DebugGuiService:
    """把调试命令接到当前窗口的页面、防护会话与驱动状态。"""

    def __init__(self, window):
        self.window = window

    def execute(self, line, quick=False):
        """执行一条命令；快捷按钮触发的危险命令先二次确认。"""
        window = self.window
        page = window.pages["debug"]
        name = str(line or "").strip().split(maxsplit=1)
        name = name[0].casefold() if name else ""
        if quick and name in DANGEROUS_COMMANDS:
            command = COMMAND_BY_NAME.get(name)
            title = command.help if command is not None else name
            if not window._confirm(
                "调试操作",
                "即将执行调试命令：%s\n该命令可能存在危险，确定继续吗？" % title,
                "执行",
            ):
                return
        context = debug.DebugContext(
            data_dir=window.data_dir,
            guard_sessions=tuple(window._classroom_service.debug_guard_sessions()),
            on_guard_stopped=window._classroom_service.debug_clear_guard,
            open_page=window.show_page,
            open_url=lambda url: QDesktopServices.openUrl(QUrl(url)),
            hide_window=window.hide,
            quit_app=window.quit_application,
            refresh_student=lambda: window.refresh_student_processes("debug"),
            refresh_driver=window._debug_driver_changed,
        )
        result = debug.run_command(line, context)
        page.append_output("info" if result.get("ok") else "error", result["message"])
        if result.get("ok"):
            window.logs.info(CATEGORY, "调试命令执行完成", line)
        else:
            window.logs.warning(CATEGORY, "调试命令执行失败", line)
        if result.get("action") == "exit":
            window.quit_application()
