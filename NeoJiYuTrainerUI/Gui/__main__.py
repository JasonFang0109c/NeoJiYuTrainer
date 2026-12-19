# SPDX-License-Identifier: GPL-3.0-or-later
"""允许通过 ``python -m NeoJiYuTrainerUI.Gui`` 与纯 GUI 构建启动图形界面。"""

import sys
from multiprocessing import freeze_support

from NeoJiYuTrainer.Start.StartupNotice import split_startup_notice


def main(argv=None):
    """解析重启启动提示并打开图形界面，忽略其它命令行参数。

    Args:
        argv: 参数列表，None 表示从 ``sys.argv`` 读取。

    Returns:
        int: 进程退出码。
    """
    arguments = list(sys.argv[1:] if argv is None else argv)
    notice, _remaining = split_startup_notice(arguments)
    from NeoJiYuTrainerUI.Gui.Application import main as run_gui

    return run_gui(notice=notice, skip_single_instance=notice == "crash")


if __name__ == "__main__":
    freeze_support()
    sys.exit(main())
