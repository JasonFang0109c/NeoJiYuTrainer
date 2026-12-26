# SPDX-License-Identifier: GPL-3.0-or-later
"""FileService 的界面协调逻辑。"""

import traceback
from threading import Event

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QFileDialog

import NeoJiYuTrainer.Features.Files.Service as files_service
import NeoJiYuTrainer.System.Net.Targets as system_net_targets
from NeoJiYuTrainerUI.Gui.Window.Data import CATEGORIES
from NeoJiYuTrainerUI.Gui.Workers.Tasks import TaskWorker


def _collect_transfer_task(paths, report=None):
    """后台展开文件/文件夹，避免大目录在 GUI 线程同步遍历磁盘。"""
    return files_service.collect_transfer_items(paths)


class FileService:
    """组织同一职责的界面操作，保留窗口作为 Qt 信号接收者。"""

    def __init__(self, window):
        self.window = window
        self._add_worker = None

    def choose_transfer_files(self):
        """选择单个或多个文件加入待传送列表。"""
        window = self.window
        filenames, _ = QFileDialog.getOpenFileNames(
            window, "选择要传送的文件", "", "所有文件 (*)"
        )
        if not filenames:
            window.logs.info(CATEGORIES["file"], "用户取消了文件选择")
            return
        window._add_transfer_paths(filenames)

    def choose_transfer_folder(self):
        """选择文件夹，整个目录会按原结构传送到目标桌面。"""
        window = self.window
        directory = QFileDialog.getExistingDirectory(window, "选择要传送的文件夹")
        if not directory:
            window.logs.info(CATEGORIES["file"], "用户取消了文件夹选择")
            return
        window._add_transfer_paths([directory])

    def _add_transfer_paths(self, paths):
        """在后台展开路径，完成后回到主线程并入列表。"""
        window = self.window
        if self._add_worker is not None:
            window.logs.warning(
                CATEGORIES["file"],
                "上一次目录展开尚未完成，本次选择被忽略",
                "路径数：%d" % len(list(paths)),
            )
            return
        paths = list(paths)
        worker = TaskWorker(
            _collect_transfer_task,
            paths,
            logs=window.logs,
            category=CATEGORIES["file"],
        )
        worker.setObjectName("file-add-worker")
        worker.completed.connect(
            lambda entries, paths=paths: self._add_paths_done(paths, entries)
        )
        worker.failed.connect(
            lambda message, details: self._add_paths_failed(message, details)
        )
        worker.finished.connect(lambda w=worker: self._add_paths_finished(w))
        self._add_worker = worker
        worker.start()
        if not (worker.isRunning() or worker.isFinished()):
            self._add_worker = None
            window.logs.error(
                CATEGORIES["file"],
                "启动目录展开线程失败",
                "路径数：%d；QThread::start 未能创建线程" % len(paths),
            )
            window._notify("无法添加文件", "后台线程未能创建", "错误")
            worker.deleteLater()

    def _add_paths_finished(self, worker):
        """释放展开线程；下一次选择文件可以继续。"""
        if self._add_worker is worker:
            self._add_worker = None
        worker.deleteLater()
        # 关闭流程曾因目录展开未结束被推迟，线程停止后重新触发关闭。
        if getattr(self.window, "_quit_requested", False):
            QTimer.singleShot(0, self.window.close)

    def shutdown(self, timeout_ms=5000):
        """等待目录展开线程结束；返回是否已经安全退出。

        线程刚返回时 finished 槽可能仍在队列里，必须由它清掉引用并重新
        触发关闭，因此只要 ``_add_worker`` 仍非空就返回 False。
        """
        worker = self._add_worker
        if worker is None:
            return True
        if worker.isRunning():
            worker.wait(timeout_ms)
        return False

    def _add_paths_failed(self, message, details):
        """展开失败时写日志并提示，与同步版本文案一致。"""
        window = self.window
        if window._quit_requested:
            return
        window.logs.error(CATEGORIES["file"], "无法添加待传送文件", details or message)
        window._notify("无法添加文件", message, "错误")

    def _add_paths_done(self, paths, entries):
        """后台展开完成：并入列表并按同步版本的规则提示结果。"""
        window = self.window
        if window._quit_requested:
            return
        page = window.pages["file"]
        try:
            count, size = page.add_entries(entries)
        except ValueError as error:
            window.logs.error(CATEGORIES["file"], "无法添加待传送文件", str(error))
            window._notify("无法添加文件", str(error), "错误")
            return
        if not count:
            window.logs.info(
                CATEGORIES["file"],
                "所选文件已在待传送列表中",
                "路径：%s" % "；".join(map(str, paths)),
            )
            window._notify("未添加文件", "所选文件已在待传送列表中", "信息")
            return
        page.footer.set_status(
            "已添加 %d 个文件（%s）" % (count, files_service.format_size(size))
        )
        window.logs.info(
            CATEGORIES["file"],
            "已添加 %d 个待传送文件（%s）" % (count, files_service.format_size(size)),
            "路径：%s；总字节数：%d" % ("；".join(map(str, paths)), size),
        )

    def delete_transfer_files(self):
        """从待传送列表移除选中项，不删除源文件。"""
        window = self.window
        page = window.pages["file"]
        selected = page.selected_entries()
        if not selected:
            window.logs.warning(CATEGORIES["file"], "未勾选待传送条目，无法删除")
            return
        if not window._confirm(
            "删除待传送文件",
            "确定从待传送列表中移除选中的 %d 项（文件或文件夹）？源文件不会被删除。"
            % len(selected),
            "删除",
        ):
            window.logs.info(
                CATEGORIES["file"],
                "用户取消了待传送文件删除",
                "选中项：%d" % len(selected),
            )
            return
        removed = page.remove_selected()
        window.logs.info(
            CATEGORIES["file"],
            "已从待传送列表移除 %d 个文件" % len(removed),
            "条目：%s" % "；".join(relative for _, relative, _ in removed),
        )

    def start_file_transfer(self):
        """校验待传送条目与目标后，把传送任务加入队列。"""
        window = self.window
        page = window.pages["file"]
        selected = page.selected_items()
        if not page.has_files():
            window._validation_error("file", "请先选择要传送的文件")
            return
        if not selected:
            window._validation_error("file", "请勾选要传送的文件或文件夹")
            return
        target = window.connection_state.resolve_target().strip()
        try:
            hosts = system_net_targets.get_ip(target)
        except (OSError, ValueError) as error:
            page.targets.target_input.setError(True)
            window._validation_error("file", str(error))
            return
        try:
            entries = files_service.normalize_transfer_items(selected)
            source = files_service.validate_file_transfer(
                target, window.connection_state.values["port"], str(entries[0][0])
            )
        except (OSError, ValueError) as error:
            window._validation_error("file", str(error))
            return
        total_size = sum(size for _, _, size in entries)
        # 单个文件显示名字，多个文件只报数量，避免对话框被长路径撑开。
        file_label = source.name if len(entries) == 1 else "%d 个文件" % len(entries)
        range_hint = (
            "（范围将先扫描在线主机，只向在线主机传送）" if len(hosts) > 1 else ""
        )
        if not window._confirm(
            "确认传送文件",
            "目标：%s\n目标数量：%d%s\n文件：%s\n大小：%s\n目标保存位置：当前用户桌面"
            % (
                target,
                len(hosts),
                range_hint,
                file_label,
                files_service.format_size(total_size),
            ),
        ):
            window.logs.info(
                CATEGORIES["file"],
                "用户取消了文件传送确认",
                "目标：%s；文件：%s" % (target, file_label),
            )
            return
        cancel_event = Event()
        window.logs.info(
            CATEGORIES["file"],
            "开始传送：%s → %s（%d 个目标）" % (file_label, target, len(hosts)),
            "文件：%s；文件数：%d；总字节数：%d；目标数：%d；端口：%d；"
            "单目标下载超时：120 秒；范围预扫描：%s"
            % (
                file_label,
                len(entries),
                total_size,
                len(hosts),
                window.connection_state.values["port"],
                "是" if len(hosts) > 1 else "否",
            ),
        )
        window.logs.debug(
            CATEGORIES["file"],
            "待传送文件清单",
            "；".join(
                "%s (%d 字节)" % (relative, size) for _, relative, size in entries
            ),
        )
        window._begin_task(
            "file",
            TaskWorker(
                files_service.transfer_file,
                target,
                window.connection_state.values["port"],
                str(entries[0][0]),
                None,
                120,
                cancel_event=cancel_event,
                items=[(str(path), relative) for path, relative, _ in entries],
            ),
            window._file_finished,
            window._file_failed,
        )

    def _file_finished(self, result):
        window = self.window
        page = window.pages["file"]
        try:
            label_value = result["name"]
            size = int(result["size"])
            target = result["target"]
            file_count = int(result.get("file_count") or 1)
        except (KeyError, TypeError, ValueError) as error:
            details = traceback.format_exc()
            window.logs.error(
                CATEGORIES["file"],
                "文件传送结果格式无效",
                "%s\n%s" % (error, details.rstrip()),
            )
            self._file_failed("文件传送结果格式无效：%s" % error, details)
            return
        page.set_progress(100)
        targets = result.get("targets") or [target]
        label = label_value if file_count == 1 else "%d 个文件" % file_count
        if len(targets) == 1:
            message = "文件已传送到目标桌面：%s（%s）" % (
                label,
                files_service.format_size(size),
            )
        else:
            message = "文件已传送到 %d 个目标桌面：%s（%s）" % (
                len(targets),
                label,
                files_service.format_size(size),
            )
        page.footer.set_result(message, "ok")
        window.logs.info(
            CATEGORIES["file"],
            message,
            "目标：%s；目标数量：%d；文件：%s；文件数：%d；字节数：%s"
            % (target, len(targets), label, file_count, size),
        )
        window._notify("文件传送完成", message, "成功")

    def _file_failed(self, message, details=""):
        window = self.window
        page = window.pages["file"]
        page.reset_progress()
        cancelled = message == "操作已取消" or message.startswith("管理员授权已取消")
        page.footer.set_result(message, "neutral" if cancelled else "error")
        window._report_failure(
            CATEGORIES["file"], message, details, ("传送已取消", "文件传送失败")
        )
