# SPDX-License-Identifier: GPL-3.0-or-later
"""LogService 的界面协调逻辑。"""

import threading

from PySide6.QtWidgets import QFileDialog

from NeoJiYuTrainer.Features.Classroom import Native as classroom_native
from NeoJiYuTrainer.Features.Logs.Data import LogLevel, normalize_log_level
from NeoJiYuTrainer.Features.Settings.Data import LOG_LEVEL_SETTINGS_KEY
from NeoJiYuTrainer.Shared.BuildInfo import version_text
from NeoJiYuTrainer.Shared.Logs.Files import save_export
from NeoJiYuTrainer.Shared.Settings import STATUS_NO_ERROR
from NeoJiYuTrainer.System.Net import Native as network_native
from NeoJiYuTrainerUI.Gui.Window.Data import APP_NAME


class LogService:
    """组织同一职责的界面操作，保留窗口作为 Qt 信号接收者。"""

    def __init__(self, window):
        self.window = window

    def _configure_file_logging(self):
        """启动时写入本次运行环境，便于从日志复现问题。"""
        window = self.window
        window.logs.add(
            "运行日志",
            "日志系统已初始化",
            LogLevel.INFO,
            "日志文件：%s；线程：%s；GUI 版本：%s %s"
            % (
                window.logs.log_path or "未启用",
                threading.current_thread().name,
                APP_NAME,
                version_text(),
            ),
        )

    def export_selected_logs(self, entries):
        """把选中的日志记录导出为文本或 JSONL。"""
        window = self.window
        filename, _ = QFileDialog.getSaveFileName(
            window,
            "导出选中日志",
            "运行日志-选中.txt",
            "可读文本 (*.txt);;JSON Lines (*.jsonl)",
        )
        if filename:
            page = window.pages["logs"]
            text = (
                page.export_jsonl(entries)
                if filename.lower().endswith(".jsonl")
                else page.export_text(entries)
            )
            try:
                save_export(window.logs.log_directory, filename, text)
            except (OSError, ValueError, RuntimeError) as error:
                window._notify("导出失败", str(error), "错误")
                return
            window._notify("导出成功", "已保存 %d 条日志" % len(entries), "成功")
        else:
            window.logs.info(
                "运行日志", "用户取消了日志导出", "待导出记录数：%d" % len(entries)
            )

    def delete_selected_logs(self, uids):
        """确认后删除选中日志，并同步重写日志文件。"""
        window = self.window
        if not uids:
            window.logs.warning("运行日志", "未勾选日志记录，无法删除")
            return
        if not window._confirm(
            "删除选中日志",
            "确定删除选中的 %d 条运行日志？此操作会同步更新日志文件。" % len(uids),
        ):
            window.logs.info(
                "运行日志", "用户取消了日志删除", "待删除记录数：%d" % len(uids)
            )
            return
        removed = window.logs.remove_entries(uids)
        if window.logs.storage_error:
            reason = window.logs.storage_error
            if removed:
                message = "已从界面删除 %d 条记录，但同步日志文件失败：%s" % (
                    len(removed),
                    reason,
                )
            else:
                message = "删除日志失败，界面记录未改动：%s" % reason
            window.logs.error(
                "运行日志",
                "删除选中日志失败" if not removed else "删除选中日志后同步文件失败",
                "删除记录数：%d；原因：%s" % (len(removed), reason),
            )
            window._notify("运行日志", message, "错误")
            return
        window.logs.info("运行日志", "已删除选中日志", "删除记录数：%d" % len(removed))

    def set_log_level(self, level):
        """切换运行日志等级，低于该等级的记录不再写入。"""
        window = self.window
        previous = window.logs.minimum_level
        normalized = normalize_log_level(level)
        window.settings.set_value(LOG_LEVEL_SETTINGS_KEY, str(normalized))
        window.settings.sync()
        if window.settings.status() != STATUS_NO_ERROR:
            # 先落盘再切换，写盘失败时恢复原阈值与下拉框，避免界面与实际不一致。
            window.settings.set_value(LOG_LEVEL_SETTINGS_KEY, str(previous))
            window.pages["settings"].set_log_level(str(previous))
            window.logs.error(
                "运行日志",
                "运行日志等级保存失败",
                "原等级：%s；目标等级：%s；原因：%s"
                % (previous, normalized, window.settings.message or "写入失败"),
            )
            return
        window.logs.set_level(normalized)
        level_code = {"DEBUG": 0, "INFO": 1, "WARNING": 2, "ERROR": 3}[str(normalized)]
        try:
            if not classroom_native.set_log_level(level_code):
                window.logs.warning(
                    "运行日志",
                    "宿主日志等级更新失败",
                    "当前等级：%s" % normalized,
                )
        except (AttributeError, OSError, RuntimeError) as error:
            window.logs.warning("运行日志", "宿主日志等级更新失败", str(error))
        try:
            if not network_native.set_log_level(level_code):
                window.logs.warning(
                    "运行日志",
                    "网络库日志等级更新失败",
                    "当前等级：%s" % normalized,
                )
        except (AttributeError, OSError, RuntimeError) as error:
            window.logs.warning("运行日志", "网络库日志等级更新失败", str(error))
        window.logs.info(
            "运行日志",
            "运行日志等级已调整",
            "原等级：%s；新等级：%s" % (previous, normalized),
        )
