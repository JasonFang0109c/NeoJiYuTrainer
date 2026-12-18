# SPDX-License-Identifier: GPL-3.0-or-later
"""Qt 图标适配；资源根目录由共享路径模块决定。"""

from PySide6.QtGui import QIcon

from NeoJiYuTrainer.Shared.Resources import resource_path

_APP_ICON = None


def app_icon():
    """读取源码或打包目录中的项目图标；同一进程复用已解析的 QIcon。"""
    global _APP_ICON
    if _APP_ICON is None:
        _APP_ICON = QIcon(str(resource_path("Icons", "App.svg")))
    return _APP_ICON
