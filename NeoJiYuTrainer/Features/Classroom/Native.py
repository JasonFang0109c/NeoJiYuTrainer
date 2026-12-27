# SPDX-License-Identifier: MIT
"""课堂助手的原生实现：直接调用 ``NeoJiYuTrainerHostX64.dll``。

上游 JiYuTrainer 把课堂助手写在 ``TrainerWorker.cpp`` 里，由主程序直接调用；本项目
主程序是 Python，所以对应的 Rust 实现 ``NeoJiYuTrainerHost/Src/TrainerWorker.rs``
被编进 ``NeoJiYuTrainerHostX64.dll``，这里只负责准备参数、切到 Windows 与转发结果。

DLL 缺失（例如没跑 ``NeoJiYuTrainerHost/Build.ps1``）时所有函数都返回空结果，
课堂窗口修复与假全屏不可用，界面会提示缺少原生组件。
"""

from __future__ import annotations

import ctypes
import sys
import threading
from pathlib import Path

from NeoJiYuTrainer.Shared.Logs import Runtime as runtime
from NeoJiYuTrainer.Shared.NativeLoader import LibraryProxy
from NeoJiYuTrainer.Shared.Resources import resource_path

__all__ = [
    "attach",
    "available",
    "close",
    "controlled",
    "detach",
    "host_bye",
    "init",
    "inject",
    "kill",
    "locate",
    "missing_message",
    "password",
    "reload_settings",
    "rerun",
    "running",
    "set_hooker_path",
    "set_log_level",
    "set_notify_callback",
    "set_student_path",
    "start",
    "stop",
    "toggle_fake_full",
    "unload_net_filter",
    "unload_virus",
    "version",
    "watch",
]

DLL_NAMES = {8: "NeoJiYuTrainerHostX64.dll", 4: "NeoJiYuTrainerHostX86.dll"}
PASSWORD_LENGTH = 256

_LIBRARY = None
_LOAD_FAILED = ""
_LOCK = threading.Lock()


def _dll_name() -> str:
    """按当前解释器的位数挑 DLL。"""
    return DLL_NAMES[8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 4]


def _declare(library) -> None:
    """声明导出函数的参数与返回值类型。"""
    library.JiyuTrainerVersion.restype = ctypes.c_wchar_p
    library.JiyuTrainerInit.argtypes = [ctypes.c_wchar_p]
    library.JiyuTrainerInit.restype = ctypes.c_int
    library.JiyuTrainerSetHookerPath.argtypes = [ctypes.c_wchar_p]
    library.JiyuTrainerSetHookerPath.restype = None

    for name in (
        "JiyuClassroomStart",
        "JiyuClassroomControlled",
        "JiyuClassroomHostBye",
        "JiyuClassroomInject",
        "JiyuClassroomAttach",
        "JiyuClassroomReloadSettings",
        "JiyuClassroomStop",
        "JiyuClassroomRunning",
        "JiyuClassroomKill",
        "JiyuClassroomRerun",
        "JiyuClassroomUnloadVirus",
        "JiyuClassroomUnloadNetFilter",
    ):
        getattr(library, name).argtypes = []
        getattr(library, name).restype = ctypes.c_int

    library.JiyuClassroomClose.argtypes = []
    library.JiyuClassroomClose.restype = None
    library.JiyuClassroomInit.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
    library.JiyuClassroomInit.restype = ctypes.c_int
    library.JiyuClassroomAttach.argtypes = [ctypes.c_ulong]
    library.JiyuClassroomAttach.restype = ctypes.c_int
    library.JiyuClassroomDetach.argtypes = []
    library.JiyuClassroomDetach.restype = None

    library.JiyuClassroomStudentPid.argtypes = []
    library.JiyuClassroomStudentPid.restype = ctypes.c_long
    library.JiyuClassroomFakeFull.argtypes = []
    library.JiyuClassroomFakeFull.restype = ctypes.c_int
    library.JiyuClassroomStudentPath.argtypes = [ctypes.c_wchar_p]
    library.JiyuClassroomStudentPath.restype = ctypes.c_int
    library.JiyuClassroomPassword.argtypes = [
        ctypes.c_int,
        ctypes.c_wchar_p,
        ctypes.c_int,
    ]
    library.JiyuClassroomPassword.restype = ctypes.c_int
    library.JiyuClassroomSetInterval.argtypes = [ctypes.c_int]
    library.JiyuClassroomSetInterval.restype = ctypes.c_int
    for name in ("JiyuClassroomWatch",):
        getattr(library, name).argtypes = []
        getattr(library, name).restype = ctypes.c_int
    library.JiyuClassroomSetNotifyCallback.argtypes = [ctypes.c_void_p]
    library.JiyuClassroomSetNotifyCallback.restype = ctypes.c_int
    # 新版 Host 支持统一日志门槛；旧版 DLL 没有这个可选导出。
    if hasattr(library, "JiyuClassroomHostSetLogLevel"):
        library.JiyuClassroomHostSetLogLevel.argtypes = [ctypes.c_int]
        library.JiyuClassroomHostSetLogLevel.restype = ctypes.c_int


def _configured_log_level_code(data_dir=None) -> int:
    """返回共享设置对应的原生等级代码；配置不可用时回落到 INFO。"""
    try:
        from NeoJiYuTrainer.Shared.Logs.Levels import configured_minimum_level

        return {"DEBUG": 0, "INFO": 1, "WARNING": 2, "ERROR": 3}[
            configured_minimum_level(data_dir)
        ]
    except (ImportError, KeyError, OSError, ValueError) as error:
        runtime.debug("课堂助手", "读取日志等级失败，使用 INFO", str(error))
        return 1


def set_log_level(level_code: int) -> bool:
    """设置已初始化宿主的 JSONL 日志等级（0 DEBUG 到 3 ERROR）。"""
    library = _load()
    if library is None or not hasattr(library, "JiyuClassroomHostSetLogLevel"):
        return False
    try:
        return bool(library.JiyuClassroomHostSetLogLevel(int(level_code)))
    except (TypeError, ValueError, OSError) as error:
        runtime.debug("课堂助手", "设置宿主日志等级失败", str(error))
        return False


def _apply_configured_log_level(library, data_dir=None) -> None:
    """在宿主初始化或设置重载后同步 Python 日志门槛。"""
    setter = getattr(library, "JiyuClassroomHostSetLogLevel", None)
    if setter is None:
        return
    level_code = _configured_log_level_code(data_dir)
    if not setter(level_code):
        runtime.debug("课堂助手", "宿主日志等级同步失败", str(level_code))


def _load():
    """懒加载 DLL；失败时记住原因并返回 None。"""
    global _LIBRARY, _LOAD_FAILED
    if _LIBRARY is not None:
        return _LIBRARY
    with _LOCK:
        if _LIBRARY is not None:
            return _LIBRARY
        if _LOAD_FAILED:
            return None
        if sys.platform != "win32":
            _LOAD_FAILED = "课堂助手只支持 Windows"
            runtime.warning("课堂助手", "原生课堂助手不可用", _LOAD_FAILED)
            return None
        name = _dll_name()
        path = resource_path("Native", name)
        try:
            library = LibraryProxy(ctypes.WinDLL(str(path)))
            _declare(library)
        except (OSError, AttributeError) as error:
            _LOAD_FAILED = "缺少原生课堂助手 %s：%s" % (name, error)
            runtime.error(
                "课堂助手",
                "加载原生课堂助手失败",
                "DLL：%s；路径：%s；原因：%s" % (name, path, error),
            )
            return None
        _LIBRARY = library
        runtime.debug(
            "课堂助手", "原生课堂助手已加载", "DLL：%s；路径：%s" % (name, path)
        )
        return _LIBRARY


def available() -> bool:
    """原生课堂助手是否可用。"""
    return _load() is not None


def missing_message() -> str:
    """原生实现不可用时给用户看的说明。"""
    if _load() is not None:
        return ""
    return (
        _LOAD_FAILED
        + "；请用 NeoJiYuTrainerHost/Build.ps1 重新构建，或从仓库的 Resources/Native 目录补齐"
    )


def version() -> str:
    """DLL 的版本字符串，不可用时为空串。

    仅测试/外部兼容：产品代码不调用；保留该包装，避免仓库外脚本 import
    时失效。
    """
    library = _load()
    if library is None:
        return ""
    return library.JiyuTrainerVersion()


def set_hooker_path(dll_path) -> None:
    """指定注入学生端用的 Hook DLL。"""
    library = _load()
    if library is None or not dll_path:
        return
    library.JiyuTrainerSetHookerPath(str(Path(dll_path)))


def start(data_dir=None, hooker=None) -> bool:
    """初始化并开始两秒一次的探测，期间自动定位并注入学生端。"""
    library = _load()
    if library is None:
        return False
    _apply_configured_log_level(library, data_dir)
    if data_dir:
        library.JiyuTrainerInit(str(Path(data_dir)))
    if hooker:
        library.JiyuTrainerSetHookerPath(str(Path(hooker)))
    return bool(library.JiyuClassroomStart())


def controlled() -> bool:
    """宿主是否已经控制学生端，对应上游 ``currentControlled``。"""
    library = _load()
    if library is None:
        return False
    return bool(library.JiyuClassroomControlled())


def attach(pid: int) -> bool:
    """把目标学生端 PID 登记给宿主，供命令行卸载/调试命令定位目标。"""
    library = _load()
    if library is None or int(pid) <= 0:
        return False
    return bool(library.JiyuClassroomAttach(int(pid)))


def detach() -> None:
    """清除宿主登记的受控状态。"""
    library = _load()
    if library is not None:
        library.JiyuClassroomDetach()


def reload_settings() -> bool:
    """让宿主重新读取 Data/NeoJiYuTrainer.ini 的课堂助手设置。"""
    library = _load()
    if library is None:
        return False
    result = bool(library.JiyuClassroomReloadSettings())
    if result:
        _apply_configured_log_level(library)
    return result


def stop() -> bool:
    """停止定时器；已经注入的 DLL 不会被卸载，与上游一致。"""
    library = _load()
    if library is None:
        return False
    return not library.JiyuClassroomStop()


def running() -> bool:
    """定时器是否在跑。"""
    library = _load()
    if library is None:
        return False
    return bool(library.JiyuClassroomRunning())


def locate() -> int:
    """返回当前锁定的学生端进程号，未找到为 0。"""
    library = _load()
    if library is None:
        return 0
    return int(library.JiyuClassroomStudentPid())


def kill() -> bool:
    """结束学生端，走宿主的上游 NtTerminateProcess 路径，不弹提示框。"""
    library = _load()
    if library is None:
        return False
    return bool(library.JiyuClassroomKill())


def rerun() -> bool:
    """重新拉起学生端。

    仅测试/外部兼容：产品走 ``Student.Service.start_student_process``；
    保留该包装，避免仓库外脚本 import 时失效。
    """
    library = _load()
    if library is None:
        return False
    return bool(library.JiyuClassroomRerun())


def init(data_dir=None, hooker=None) -> bool:
    """初始化宿主线程但不启动扫描定时器，供命令行只做卸载/状态查询。"""
    library = _load()
    if library is None:
        return False
    data = str(Path(data_dir)) if data_dir else None
    hook = str(Path(hooker)) if hooker else None
    _apply_configured_log_level(library, data_dir)
    result = bool(library.JiyuClassroomInit(data, hook))
    return result


def host_bye() -> bool:
    """通知注入端解除宿主托管但保留防护钩子，供一次性命令行注入退出前调用。"""
    library = _load()
    if library is None:
        return False
    return bool(library.JiyuClassroomHostBye())


def watch(data_dir=None, hooker=None) -> bool:
    """启动上游窗口扫描；宿主会按位数自动注入 x64 或 32 位学生端。

    宿主启动后按 CKInterval 扫描并修复窗口，窗口功能因此不再依赖课堂
    防护页是否启用。
    """
    library = _load()
    if library is None:
        return False
    _apply_configured_log_level(library, data_dir)
    if data_dir:
        library.JiyuTrainerInit(str(Path(data_dir)))
    if hooker:
        library.JiyuTrainerSetHookerPath(str(Path(hooker)))
    return bool(library.JiyuClassroomWatch())


def inject() -> bool:
    """请求宿主立即定位并注入当前学生端；课堂防护唯一注入入口。

    需先通过 :func:`watch` 启动宿主。返回 ``True`` 表示宿主已确认防护自检
    通过；失败原因写在 ``Host.log``。
    """
    library = _load()
    if library is None:
        return False
    return bool(library.JiyuClassroomInject())


NOTIFY_CALLBACK = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)(
    None, ctypes.c_wchar_p
)


def set_notify_callback(callback) -> bool:
    """把宿主通知回调交给原生层；None 表示注销。"""
    library = _load()
    if library is None:
        return False
    address = ctypes.cast(callback, ctypes.c_void_p).value if callback else None
    return bool(library.JiyuClassroomSetNotifyCallback(address))


def set_interval(milliseconds: int) -> bool:
    """把自动重扫间隔下推给宿主，0 表示停掉定时重扫。"""
    library = _load()
    if library is None:
        return False
    return bool(library.JiyuClassroomSetInterval(max(0, int(milliseconds))))


def toggle_fake_full() -> int:
    """翻转假全屏，对应上游 ``SwitchFakeFull``；返回 1 开启、2 关闭、0 无法开启。"""
    library = _load()
    if library is None:
        return 0
    return int(library.JiyuClassroomFakeFull())


def set_student_path(full_path) -> bool:
    """手工指定学生端位置，对应上游 ``AppointStudentMainLocation``。

    仅测试/外部兼容：产品代码不调用；保留该包装，避免仓库外脚本 import
    时失效。
    """
    library = _load()
    if library is None or not full_path:
        return False
    return bool(library.JiyuClassroomStudentPath(str(Path(full_path))))


def unload_virus() -> bool:
    """强制卸载已经注入学生端的 Hook DLL。

    退出、分离防护与停止防护都会调用；返回 False 表示宿主没有确认
    卸载完成，调用方不应把界面显示成“已停止”。
    """
    library = _load()
    if library is None:
        return False
    return bool(library.JiyuClassroomUnloadVirus())


def unload_net_filter() -> bool:
    """停止并删除极域安装的 TDNetFilter 服务。"""
    library = _load()
    if library is None:
        return False
    return bool(library.JiyuClassroomUnloadNetFilter())


def password(force: bool = False) -> str:
    """读取解锁密码；``force`` 为真时按上游 Knock1 重新解密。

    Returns:
        密码文本；读不到或原生实现不可用时为空串。
    """
    library = _load()
    if library is None:
        return ""
    buffer = ctypes.create_unicode_buffer(PASSWORD_LENGTH)
    if not library.JiyuClassroomPassword(1 if force else 0, buffer, PASSWORD_LENGTH):
        return ""
    return buffer.value


def close() -> None:
    """结束宿主线程，退出前调用。"""
    library = _load()
    if library is not None:
        library.JiyuClassroomClose()
