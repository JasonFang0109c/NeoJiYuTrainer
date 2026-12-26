# SPDX-License-Identifier: MIT
"""纯命令行构建入口：只加载命令行与核心业务，不导入 Qt 或界面项目。"""

import sys
from multiprocessing import freeze_support

from NeoJiYuTrainer.Shared.Resources import cleanup_native_cache
from NeoJiYuTrainer.Start.Cli import main as run_cli
from NeoJiYuTrainer.Start.Console import _show_cli_console
from NeoJiYuTrainer.Start.Parser import build_group_parser
from NeoJiYuTrainer.Start.StartupNotice import split_startup_notice


def main(argv=None):
    """执行纯命令行入口；没有参数时显示帮助并返回成功。

    Args:
        argv: 参数列表，None 表示从 ``sys.argv`` 读取。

    Returns:
        int: 进程退出码。
    """
    arguments = list(sys.argv[1:] if argv is None else argv)
    cleanup_native_cache()
    notice, arguments = split_startup_notice(arguments)
    _show_cli_console()
    if not arguments:
        # 注入端在失联/重启时会用 -r2/-r3 拉起宿主 EXE；纯 CLI 没有界面，
        # 收到单独启动提示时安静退出，避免 argparse 报错或在终端闪出错误。
        if notice is not None:
            return 0
        build_group_parser().print_help()
        return 0
    return run_cli(arguments)


if __name__ == "__main__":
    freeze_support()
    sys.exit(main())
