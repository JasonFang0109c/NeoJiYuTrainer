# SPDX-License-Identifier: MIT
"""启动时请求上游同样的三项特权。

上游 ``App.cpp`` 在进入主循环前调用 ``EnableDebugPrivilege``、
``EnableShutdownPrivilege`` 与 ``EnableLoadDriverPrivilege``；普通权限启动时
这些调用会失败，但不影响界面和纯用户态功能，所以这里只返回每项是否成功，
由启动层写日志，不弹窗、不阻止启动。
"""

import sys
from functools import lru_cache

from NeoJiYuTrainer.Shared.Logs import Runtime as runtime
from NeoJiYuTrainer.System.Windows import Native

__all__ = ["enable_startup_privileges", "is_admin"]

STARTUP_PRIVILEGES = (
    "SeDebugPrivilege",
    "SeShutdownPrivilege",
    "SeLoadDriverPrivilege",
)


@lru_cache(maxsize=1)
def is_admin():
    """判断当前进程是否具备管理员权限，结果在同一次启动内缓存。"""
    if sys.platform != "win32":
        return False
    try:
        return bool(Native.is_admin())
    except OSError as error:
        runtime.debug("应用", "检测管理员权限失败", str(error))
        return False


def enable_startup_privileges(names=STARTUP_PRIVILEGES):
    """尝试启用启动特权。

    Args:
        names: 要启用的特权名，默认与上游一致。

    Returns:
        dict[str, bool]: 每个特权是否启用成功；非 Windows 返回空字典。
    """
    if sys.platform != "win32":
        return {}
    try:
        return {name: bool(Native.enable_privilege(name)) for name in names}
    except OSError as error:
        runtime.debug("应用", "启用启动特权失败", str(error))
        return dict.fromkeys(names, False)
