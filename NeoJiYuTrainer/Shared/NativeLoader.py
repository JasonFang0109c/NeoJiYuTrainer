"""加载带 ``__stdcall`` 导出的本地 DLL，兼容 x86 的修饰名。"""

from __future__ import annotations

import ctypes


class LibraryProxy:
    """按名字取 DLL 导出的包装。

    x86 的 ``__stdcall`` 导出在 PE 里是 ``_Name@总参数字节数``；Python 直接按
    无修饰名查找会失败。优先用原名，找不到时再逐个尝试常见字节数。x64 没有
    名字修饰，但保留同样的回退不会影响正常路径。
    """

    def __init__(self, library):
        self._library = library
        self._cache = {}

    def __getattr__(self, name):
        if name in self._cache:
            return self._cache[name]
        try:
            value = getattr(self._library, name)
        except AttributeError:
            value = self._decorated(name)
        self._cache[name] = value
        return value

    def _decorated(self, name):
        for total in range(0, 257, 4):
            for pattern in ("_%s@%d" % (name, total), "%s@%d" % (name, total)):
                try:
                    return getattr(self._library, pattern)
                except AttributeError:
                    continue
        raise AttributeError(name)


def load_library(path):
    """加载 Windows DLL 并返回带修饰名回退的代理。"""
    return LibraryProxy(ctypes.WinDLL(str(path)))
