"""课堂助手的窗口通道。

窗口枚举、样式修复、假全屏与置顶全部由注入学生端进程的
``NeoJiYuTrainerHooks.dll`` 完成（源码见 ``NeoJiYuTrainerHooks/NeoJiYuTrainerHooks.cpp``，
与上游做法一致）。桌面端只负责建共享内存、写开关、读 DLL 写回的窗口快照，
本进程不再直接调用 user32 改别人的窗口。
"""

import ctypes
import sys
from ctypes import wintypes

KIND_BROADCAST = "broadcast"
KIND_BLACK = "black"
KIND_FULLSCREEN = "fullscreen"


def available():
    """当前系统能否使用课堂窗口功能。"""
    return sys.platform == "win32"


# ---------------------------------------------------------------------------
# 注入后的 DLL 通道
#
# 上游把窗口修复放在注入学生端的 NeoJiYuTrainerHooks.dll 里做，本目录的
# NeoJiYuTrainerHooks.cpp 是同一套逻辑的 C++ 实现。桌面端先在 Local 命名空间建
# 一块共享内存，DLL 注入后打开同名映射：桌面端写开关，DLL 写窗口快照。
# ---------------------------------------------------------------------------

WINDOW_CHANNEL_PREFIX = "Local\\JiyuGuardWindow_"

KIND_BY_VALUE = {
    0: "",
    1: KIND_BROADCAST,
    2: KIND_BLACK,
    3: KIND_FULLSCREEN,
}

WINDOW_RECORD_LIMIT = 32
WINDOW_TITLE_LENGTH = 128
WINDOW_HEADER_SIZE = 28


class _WindowHeader(ctypes.Structure):
    """共享区头，字段顺序与 NeoJiYuTrainerHooks.h 的 JiyuWindowHeader 一致。"""

    _fields_ = [
        ("allow_top", ctypes.c_long),
        ("hide_black", ctypes.c_long),
        ("topmost", ctypes.c_long),
        ("fake_full", ctypes.c_long),
        ("include_fullscreen", ctypes.c_long),
        ("count", ctypes.c_long),
        ("capacity", ctypes.c_long),
    ]


class _WindowRecord(ctypes.Structure):
    """单条窗口记录，字段顺序与 JiyuWindowRecord 一致。"""

    _fields_ = [
        ("hwnd", ctypes.c_ulonglong),
        ("title", ctypes.c_wchar * WINDOW_TITLE_LENGTH),
        ("kind", ctypes.c_int),
        ("visible", ctypes.c_int),
        ("fullscreen", ctypes.c_int),
        ("topmost", ctypes.c_int),
        ("sizable", ctypes.c_int),
    ]


WINDOW_RECORD_SIZE = ctypes.sizeof(_WindowRecord)
WINDOW_SHARED_SIZE = WINDOW_HEADER_SIZE + WINDOW_RECORD_LIMIT * WINDOW_RECORD_SIZE
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


def window_channel_name(pid):
    """返回某个进程的窗口共享内存名字。"""
    return WINDOW_CHANNEL_PREFIX + str(int(pid))


class WindowChannel:
    """桌面端这一侧的窗口共享内存：写开关，读 DLL 刷新的窗口快照。"""

    def __init__(self, pid):
        if not available():
            raise OSError("课堂助手只支持 Windows")
        self.pid = int(pid)
        self.name = window_channel_name(self.pid)
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateFileMappingW.restype = wintypes.HANDLE
        kernel32.CreateFileMappingW.argtypes = (
            wintypes.HANDLE,
            wintypes.LPVOID,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.LPCWSTR,
        )
        self.handle = kernel32.CreateFileMappingW(
            INVALID_HANDLE_VALUE,
            None,
            0x04,  # PAGE_READWRITE
            0,
            WINDOW_SHARED_SIZE,
            self.name,
        )
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        kernel32.MapViewOfFile.restype = wintypes.LPVOID
        kernel32.MapViewOfFile.argtypes = (
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.c_size_t,
        )
        self.view = kernel32.MapViewOfFile(
            self.handle, 0x02 | 0x04, 0, 0, WINDOW_SHARED_SIZE
        )  # FILE_MAP_WRITE | FILE_MAP_READ
        if not self.view:
            error = ctypes.get_last_error()
            kernel32.CloseHandle(self.handle)
            self.handle = None
            self.view = None
            raise ctypes.WinError(error)
        self.header = ctypes.cast(
            ctypes.c_void_p(int(self.view)), ctypes.POINTER(_WindowHeader)
        ).contents
        self.header.capacity = WINDOW_RECORD_LIMIT

    def set_options(self, allow_top, hide_black, include_fullscreen):
        """写入修复窗口时用的三个开关。"""
        self.header.allow_top = 1 if allow_top else 0
        self.header.hide_black = 1 if hide_black else 0
        self.header.include_fullscreen = 1 if include_fullscreen else 0

    def set_topmost(self, enabled):
        """写入手动置顶的目标状态。"""
        self.header.topmost = 1 if enabled else 0

    def set_fake_full(self, enabled):
        """写入假全屏的目标状态。"""
        self.header.fake_full = 1 if enabled else 0

    def records(self):
        """读回 DLL 最近一次刷新的窗口列表，一条记录对应一个窗口。"""
        count = int(self.header.count)
        count = max(0, min(count, WINDOW_RECORD_LIMIT))
        base = int(self.view) + WINDOW_HEADER_SIZE
        items = []
        for index in range(count):
            record = _WindowRecord.from_buffer_copy(
                ctypes.string_at(base + index * WINDOW_RECORD_SIZE, WINDOW_RECORD_SIZE)
            )
            items.append(
                {
                    "hwnd": int(record.hwnd),
                    "title": record.title,
                    "kind": KIND_BY_VALUE.get(int(record.kind), ""),
                    "pid": self.pid,
                    "visible": bool(record.visible),
                    "fullscreen": bool(record.fullscreen),
                    "topmost": bool(record.topmost),
                    "sizable": bool(record.sizable),
                }
            )
        return items

    def close(self):
        """释放视图与句柄；重复调用无副作用。"""
        kernel32 = ctypes.windll.kernel32
        kernel32.UnmapViewOfFile.argtypes = (wintypes.LPVOID,)
        kernel32.UnmapViewOfFile.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel32.CloseHandle.restype = wintypes.BOOL
        if getattr(self, "view", None):
            kernel32.UnmapViewOfFile(ctypes.c_void_p(int(self.view)))
            self.view = None
            self.header = None
        if getattr(self, "handle", None):
            kernel32.CloseHandle(self.handle)
            self.handle = None


def call_export(session, name):
    """调用注入 DLL 的窗口导出，返回它报告的窗口数量。"""
    return int(session.process.call_export(session.module, session.dll_path, name))


def dll_snapshot(session, pid, allow_top, hide_black, include_fullscreen=True):
    """让 DLL 重新枚举窗口后读回快照。"""
    channel = WindowChannel(pid)
    try:
        channel.set_options(allow_top, hide_black, include_fullscreen)
        call_export(session, "JiyuWindowRefresh")
        return channel.records()
    finally:
        channel.close()


def dll_repair(session, pid, allow_top, hide_black, include_fullscreen=True):
    """由 DLL 修复全部课堂窗口，返回改动数量。"""
    channel = WindowChannel(pid)
    try:
        channel.set_options(allow_top, hide_black, include_fullscreen)
        return call_export(session, "JiyuWindowRepair")
    finally:
        channel.close()


def dll_set_topmost(
    session, pid, enabled, allow_top, hide_black, include_fullscreen=True
):
    """由 DLL 批量设置置顶，返回处理的窗口数量。"""
    channel = WindowChannel(pid)
    try:
        channel.set_options(allow_top, hide_black, include_fullscreen)
        channel.set_topmost(enabled)
        return call_export(session, "JiyuWindowSetTopmost")
    finally:
        channel.close()


def dll_set_fake_full(
    session, pid, enabled, allow_top, hide_black, include_fullscreen=True
):
    """由 DLL 开关假全屏，返回处理的窗口数量。"""
    channel = WindowChannel(pid)
    try:
        channel.set_options(allow_top, hide_black, include_fullscreen)
        channel.set_fake_full(enabled)
        return call_export(session, "JiyuWindowSetFakeFull")
    finally:
        channel.close()
