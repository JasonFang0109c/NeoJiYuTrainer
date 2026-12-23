# SPDX-License-Identifier: MIT
"""桌面全局热键的 Win32 常量与文本解析。"""

from __future__ import annotations

import ctypes
from dataclasses import dataclass

from NeoJiYuTrainer.Shared.Logs import Runtime as runtime

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
WM_HOTKEY = 0x0312

_VK_NAMES = {
    "BACKSPACE": 0x08,
    "TAB": 0x09,
    "ENTER": 0x0D,
    "ESC": 0x1B,
    "SPACE": 0x20,
    "LEFT": 0x25,
    "UP": 0x26,
    "RIGHT": 0x27,
    "DOWN": 0x28,
    "HOME": 0x24,
    "END": 0x23,
    "PAGEUP": 0x21,
    "PAGEDOWN": 0x22,
    "INSERT": 0x2D,
    "DELETE": 0x2E,
}
for _index in range(1, 25):
    _VK_NAMES[f"F{_index}"] = 0x6F + _index
for _index in range(10):
    _VK_NAMES[str(_index)] = 0x30 + _index
for _index in range(26):
    _VK_NAMES[chr(ord("A") + _index)] = 0x41 + _index
_VK_LABELS = {value: name for name, value in _VK_NAMES.items()}


@dataclass(frozen=True)
class ParsedHotkey:
    """解析后的热键。"""

    modifiers: int
    virtual_key: int


# 上游 HotKeyCtlToKeyCode 认的是 Win32 热键控件的打包编码：高字节存
# HOTKEYF_* 修饰位，低字节存虚拟键码。
HOTKEYF_SHIFT = 0x01
HOTKEYF_CONTROL = 0x02
HOTKEYF_ALT = 0x04


def pack_code(modifiers: int, virtual_key: int) -> int:
    """把 ``MOD_*`` 修饰键与虚拟键码打包成上游认的 16 位编码。"""
    bits = 0
    if modifiers & MOD_SHIFT:
        bits |= HOTKEYF_SHIFT
    if modifiers & MOD_CONTROL:
        bits |= HOTKEYF_CONTROL
    if modifiers & MOD_ALT:
        bits |= HOTKEYF_ALT
    return (bits << 8) | (int(virtual_key) & 0xFF)


def parse_hotkey(text: str) -> ParsedHotkey | None:
    """把 ``Ctrl+Alt+H`` 解析为 Win32 修饰键与虚拟键。

    也接受上游 ``HotKeyShowHide`` 那种 16 位打包整数（例如 1604），方便直接
    读取旧版 ``JiYuTrainer.ini``。无法识别时返回 None，调用方应视为禁用，
    而不是抛出异常。
    """
    if not text or not text.strip():
        return None
    stripped = text.strip()
    if stripped.isascii() and stripped.isdigit():
        code = int(stripped)
        if not 0 < code <= 0xFFFF:
            return None
        bits = (code >> 8) & 0xFF
        virtual_key = code & 0xFF
        modifiers = 0
        if bits & HOTKEYF_SHIFT:
            modifiers |= MOD_SHIFT
        if bits & HOTKEYF_CONTROL:
            modifiers |= MOD_CONTROL
        if bits & HOTKEYF_ALT:
            modifiers |= MOD_ALT
        if virtual_key == 0:
            return None
        return ParsedHotkey(modifiers, virtual_key)
    modifiers = 0
    key_name = ""
    for token in text.replace(" ", "").split("+"):
        upper = token.upper()
        if upper in ("CTRL", "CONTROL"):
            modifiers |= MOD_CONTROL
        elif upper == "ALT":
            modifiers |= MOD_ALT
        elif upper == "SHIFT":
            modifiers |= MOD_SHIFT
        elif upper in ("WIN", "WINDOWS"):
            modifiers |= MOD_WIN
        elif upper:
            key_name = upper
    if key_name not in _VK_NAMES:
        return None
    return ParsedHotkey(modifiers, _VK_NAMES[key_name])


def format_hotkey(text):
    """把热键文本或上游数字编码规范成 ``Ctrl+Alt+H`` 形式。

    无法识别的值原样返回（去掉首尾空白），空值返回空串。
    """
    raw = str(text or "").strip()
    parsed = parse_hotkey(raw)
    if parsed is None:
        return raw
    label = _VK_LABELS.get(parsed.virtual_key)
    if label is None:
        return raw
    parts = []
    if parsed.modifiers & MOD_CONTROL:
        parts.append("Ctrl")
    if parsed.modifiers & MOD_ALT:
        parts.append("Alt")
    if parsed.modifiers & MOD_SHIFT:
        parts.append("Shift")
    if parsed.modifiers & MOD_WIN:
        parts.append("Win")
    parts.append(label)
    return "+".join(parts)


# 宿主层：热键编码与注册都交给 NeoJiYuTrainerHost，与上游同一套实现。
_HOST_NAMES = {8: "NeoJiYuTrainerHostX64.dll", 4: "NeoJiYuTrainerHostX86.dll"}
_HOST_LIBRARY = None
_HOST_FAILED = False


def _host_library():
    global _HOST_LIBRARY, _HOST_FAILED
    if _HOST_LIBRARY is not None or _HOST_FAILED:
        return _HOST_LIBRARY
    name = _HOST_NAMES.get(ctypes.sizeof(ctypes.c_void_p))
    if name is None:
        _HOST_FAILED = True
        return None
    from NeoJiYuTrainer.Shared.NativeLoader import LibraryProxy
    from NeoJiYuTrainer.Shared.Resources import resource_path

    try:
        library = LibraryProxy(ctypes.WinDLL(str(resource_path("Native", name))))
        library.JiyuHotkeyToKeyCode.argtypes = [
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_uint),
            ctypes.POINTER(ctypes.c_uint),
        ]
        library.JiyuHotkeyToKeyCode.restype = ctypes.c_int
        library.JiyuHotkeyRegister.argtypes = [
            ctypes.c_int,
            ctypes.c_uint,
            ctypes.c_uint,
        ]
        library.JiyuHotkeyRegister.restype = ctypes.c_int
        library.JiyuHotkeyUnregister.argtypes = [ctypes.c_int]
        library.JiyuHotkeyUnregister.restype = ctypes.c_int
        library.JiyuHotkeyTake.argtypes = []
        library.JiyuHotkeyTake.restype = ctypes.c_int
    except (OSError, AttributeError) as error:
        # 旧 DLL 或没有 x86 修饰名时退回 user32 热键，不阻止界面启动。
        _HOST_FAILED = True
        runtime.warning("热键", "加载宿主热键接口失败，回退 user32 注册", str(error))
        return None
    _HOST_LIBRARY = library
    return library


def host_available() -> bool:
    """宿主 DLL 是否可用。"""
    return _host_library() is not None


def host_decode(code: int) -> tuple[int, int] | None:
    """按上游 HotKeyCtlToKeyCode 解码打包值，返回（修饰键, 虚拟键）。"""
    library = _host_library()
    if library is None:
        return None
    modifiers = ctypes.c_uint()
    key = ctypes.c_uint()
    if not library.JiyuHotkeyToKeyCode(
        int(code), ctypes.byref(modifiers), ctypes.byref(key)
    ):
        return None
    return int(modifiers.value), int(key.value)


def host_register(hotkey_id: int, modifiers: int, key: int) -> bool:
    """在宿主的消息窗口上注册全局热键。"""
    library = _host_library()
    if library is None:
        return False
    return bool(library.JiyuHotkeyRegister(int(hotkey_id), int(modifiers), int(key)))


def host_unregister(hotkey_id: int) -> None:
    """注销宿主上的热键。"""
    library = _host_library()
    if library is not None:
        library.JiyuHotkeyUnregister(int(hotkey_id))


def host_take() -> int:
    """取走并清空宿主记录的热键位掩码。"""
    library = _host_library()
    if library is None:
        return 0
    return int(library.JiyuHotkeyTake())
