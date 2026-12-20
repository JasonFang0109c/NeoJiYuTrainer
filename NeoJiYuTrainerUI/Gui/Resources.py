# SPDX-License-Identifier: GPL-3.0-or-later
"""Qt 图标适配；资源根目录由共享路径模块决定，图标按尺寸从 PNG 组装。"""

from PySide6.QtCore import QSize
from PySide6.QtGui import QIcon

from NeoJiYuTrainer.Shared.Resources import resource_path

# 覆盖 Windows 11 标题栏/系统托盘、任务栏与开始屏幕的常见缩放尺寸；
# 128px 供启动遮罩，512px 供 128px 在 400% 缩放下的物理像素；
# 1024px 只供 README 展示，不随 EXE 打包。
ICON_SIZES = (
    16,
    20,
    24,
    30,
    32,
    36,
    40,
    48,
    60,
    64,
    72,
    80,
    96,
    128,
    256,
    512,
)

_APP_ICON = None


def app_icon():
    """读取源码或打包目录中的项目图标；同一进程复用已解析的 QIcon。"""
    global _APP_ICON
    if _APP_ICON is None:
        icon = QIcon()
        for size in ICON_SIZES:
            icon.addFile(
                str(resource_path("Icons", f"App-{size}.png")), QSize(size, size)
            )
        _APP_ICON = icon
    return _APP_ICON
