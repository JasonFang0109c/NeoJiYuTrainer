# SPDX-License-Identifier: MIT
"""按调用参数选择命令行或图形界面生命周期。"""

import sys

from NeoJiYuTrainer.Start.Console import _show_cli_console

# 上游用 -r1/-r2/-r3 区分“是怎么重新起来的”，界面据此弹一次说明。
# 单独出现时只带启动提示走 GUI；仍带其它参数时会先剥离该标志，再按命令行解析。
STARTUP_NOTICE_ARGUMENTS = {
    "-r1": "crash",
    "-r2": "lost",
    "-r3": "restart",
}


def main(argv=None):
    """按是否带参数分发到命令行或图形界面入口。

    Args:
        argv: 参数列表，None 表示从 ``sys.argv`` 读取。

    Returns:
        int: 对应入口返回的退出码。
    """
    arguments = list(sys.argv[1:] if argv is None else argv)
    notice = None
    for argument in arguments:
        if argument in STARTUP_NOTICE_ARGUMENTS:
            notice = STARTUP_NOTICE_ARGUMENTS[argument]
            arguments = [item for item in arguments if item != argument]
            break
    if notice is not None and not arguments:
        # 界面入口位于 GPL-3.0 的 NeoJiYuTrainerUI 包内，只在打开 GUI 时延迟导入。
        from NeoJiYuTrainerUI.Gui.Application import main as run_gui

        # 上游 -r1 是崩溃后重新拉起，旧实例可能还没退干净，跳过单实例判定。
        return run_gui(notice=notice, skip_single_instance=notice == "crash")
    if arguments:
        _show_cli_console()
        from NeoJiYuTrainer.Start.Cli import main as run_cli

        return run_cli(arguments)
    from NeoJiYuTrainerUI.Gui.Application import main as run_gui

    return run_gui()
