# SPDX-License-Identifier: MIT
"""解读 ``-r1``/``-r2``/``-r3`` 重新拉起启动标志。"""

# 上游用 -r1/-r2/-r3 区分“是怎么重新起来的”，界面据此弹一次说明。
# 单独出现时只带启动提示走 GUI；仍带其它参数时会先剥离该标志，再按命令行解析。
STARTUP_NOTICE_ARGUMENTS = {
    "-r1": "crash",
    "-r2": "lost",
    "-r3": "restart",
}


def split_startup_notice(arguments):
    """剥离第一个启动提示参数，返回提示类型与剩余参数。

    Args:
        arguments: 原始命令行参数列表。

    Returns:
        tuple[str | None, list[str]]: 启动提示类型（无则 None）与去掉该标志后的参数副本。
    """
    remaining = list(arguments)
    notice = None
    for argument in remaining:
        if argument in STARTUP_NOTICE_ARGUMENTS:
            notice = STARTUP_NOTICE_ARGUMENTS[argument]
            remaining = [item for item in remaining if item != argument]
            break
    return notice, remaining
