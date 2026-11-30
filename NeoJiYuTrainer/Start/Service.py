"""按调用参数选择命令行或图形界面生命周期。"""

import sys

from NeoJiYuTrainer.Start.Console import _show_cli_console

# 上游用 -r1/-r2/-r3 区分“是怎么重新起来的”，界面据此弹一次说明。
# 这三个参数只给图形界面用：出现时始终走 GUI，不进命令行解析。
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
        from NeoJiYuTrainer.Start.Gui import main as run_gui

        # 上游 -r1 是崩溃后重新拉起，旧实例可能还没退干净，跳过单实例判定。
        return run_gui(notice=notice, skip_single_instance=notice == "crash")
    if arguments:
        # 提权助手在后台执行，挂控制台没有意义还会闪窗。
        if arguments[0] != "--student-helper":
            _show_cli_console()
        from NeoJiYuTrainer.Start.Cli import main as run_cli

        return run_cli(arguments)
    from NeoJiYuTrainer.Start.Gui import main as run_gui

    return run_gui()
