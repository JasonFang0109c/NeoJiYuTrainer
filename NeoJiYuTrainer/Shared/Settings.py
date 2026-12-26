# SPDX-License-Identifier: MIT
"""NeoJiYuTrainer.ini 的读写：上游 [JTSettings] 键名与本项目扩展分组。

业务键写进与上游同名的 ``[JTSettings]`` 段，使用说明确认写
``[JTArgeement]``，界面外观写 ``[Gui]``，设备备注写 ``[DeviceAliases]``。
文件按 UTF-16 带 BOM 保存，Win32 的 ``GetPrivateProfileString`` 才能正确
读取中文备注；读取时也兼容 UTF-8 与 GBK，方便手工编辑。
"""

import contextlib
import os
import shutil
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from NeoJiYuTrainer.Shared.Logs import Runtime as runtime

STATUS_NO_ERROR = 0
STATUS_ACCESS_ERROR = 1
STATUS_FORMAT_ERROR = 2

SECTION_SETTINGS = "JTSettings"
SECTION_AGREEMENT = "JTArgeement"
SECTION_GUI = "Gui"
SECTION_ALIASES = "DeviceAliases"
SECTION_ORDER = (
    SECTION_SETTINGS,
    SECTION_AGREEMENT,
    SECTION_GUI,
    SECTION_ALIASES,
)

GUARD_FLAGS_PATH = "core/classroom/guard_flags"
ALIASES_PATH = "core/device_aliases"

GUARD_KEYS = (
    "AllowMonitor",
    "AllowControl",
    "ProhibitCloseWindow",
    "ProhibitKillProcess",
)

# 同一个配置文件的多个实例共享一份内存数据：主窗口与设备备注各自持有
# SettingsStore，各写各的会把彼此刚写入的键整体覆盖掉。
_SHARED_STATE = {}


@dataclass(frozen=True)
class _KeySpec:
    """一个设置键在 INI 里的落点与值类型。"""

    section: str
    name: str
    kind: str


# 键路径保持仓库原有的 core/gui 分组，落盘时换成上游键名；调用方不必改。
KEY_SPECS = {
    "core/app/auto_force_kill": _KeySpec(SECTION_SETTINGS, "AutoForceKill", "bool"),
    "core/app/show_tray_icon": _KeySpec(SECTION_SETTINGS, "ShowTrayIcon", "bool"),
    "core/app/disable_watchdog": _KeySpec(
        SECTION_SETTINGS, "ForceDisableWatchDog", "bool"
    ),
    "core/app/auto_guard": _KeySpec(SECTION_SETTINGS, "AutoGuard", "bool"),
    "core/app/inject_master_helper": _KeySpec(
        SECTION_SETTINGS, "InjectMasterHelper", "bool"
    ),
    "core/app/inject_proc_helper": _KeySpec(
        SECTION_SETTINGS, "InjectProcHelper64", "bool"
    ),
    "core/app/inject_mode": _KeySpec(SECTION_SETTINGS, "InjectMode", "str"),
    "core/app/user_self_protect": _KeySpec(SECTION_SETTINGS, "UserSelfProtect", "bool"),
    "core/app/kill_mode": _KeySpec(SECTION_SETTINGS, "KillProcess", "str"),
    "core/app/log_level": _KeySpec(SECTION_SETTINGS, "LogLevel", "str"),
    "core/student/exe_path": _KeySpec(SECTION_SETTINGS, "StudentMainPath", "str"),
    "core/classroom/auto_repair": _KeySpec(SECTION_SETTINGS, "AutoRepair", "bool"),
    "core/classroom/interval": _KeySpec(SECTION_SETTINGS, "Interval", "int"),
    "core/classroom/host_interval": _KeySpec(SECTION_SETTINGS, "CKInterval", "int"),
    "core/classroom/allow_top": _KeySpec(SECTION_SETTINGS, "AllowGbTop", "bool"),
    "core/classroom/include_fullscreen": _KeySpec(
        SECTION_SETTINGS, "AutoIncludeFullWindow", "bool"
    ),
    "core/classroom/hide_control_window": _KeySpec(
        SECTION_SETTINGS, "DoNotShowVirusWindow", "bool"
    ),
    "core/classroom/allow_run_operations": _KeySpec(
        SECTION_SETTINGS, "AllowAllRunOp", "bool"
    ),
    "core/classroom/band_all_run_operations": _KeySpec(
        SECTION_SETTINGS, "BandAllRunOp", "bool"
    ),
    "gui/window/top_most": _KeySpec(SECTION_SETTINGS, "TopMost", "bool"),
    "gui/hotkey/show_hide": _KeySpec(SECTION_SETTINGS, "HotKeyShowHide", "str"),
    "gui/hotkey/fake_full": _KeySpec(SECTION_SETTINGS, "HotKeyFakeFull", "str"),
    "gui/notice/accepted": _KeySpec(SECTION_AGREEMENT, "NoticeAccepted", "bool"),
    "gui/theme/accent": _KeySpec(SECTION_GUI, "ThemeAccent", "str"),
    "gui/window/material": _KeySpec(SECTION_GUI, "WindowMaterial", "str"),
    "gui/window/mica_enabled": _KeySpec(SECTION_GUI, "MicaEnabled", "bool"),
    "gui/window/navigation_expanded": _KeySpec(
        SECTION_GUI, "NavigationExpanded", "bool"
    ),
    "gui/window/close_behavior": _KeySpec(SECTION_GUI, "CloseBehavior", "str"),
    "gui/window/first_close_prompt_shown": _KeySpec(
        SECTION_GUI, "FirstClosePromptShown", "bool"
    ),
    "gui/window/geometry": _KeySpec(SECTION_GUI, "Geometry", "str"),
}

SETTINGS_COMMENTS = {
    ALIASES_PATH: ("设备备注：键是备注名，值是 IPv4 地址（支持末段范围与 /24）",),
    "core/student/exe_path": (
        "学生端主程序路径：卸载信息未命中时回退使用，留空表示自动查找",
    ),
    "core/classroom/auto_repair": (
        "课堂助手自动看护：true 时按间隔把课堂窗口恢复为窗口化",
    ),
    "core/classroom/interval": ("课堂助手自动看护间隔：1-10 秒",),
    "core/classroom/host_interval": (
        "给原生宿主的 CKInterval（毫秒）：自动看护关闭时写 0",
    ),
    "core/classroom/allow_top": ("课堂助手是否允许课堂窗口保持置顶",),
    "core/classroom/include_fullscreen": (
        "课堂助手是否把与屏幕同大的其它窗口一并修复",
    ),
    "core/app/auto_force_kill": (
        "高级配置：对应上游 AutoForceKill；true 时与主程序失联后自动重启并退出注入端，"
        "false 时弹三选一对话框",
    ),
    "core/app/show_tray_icon": ("高级配置：false 时不创建系统托盘图标",),
    "core/app/disable_watchdog": (
        "高级配置：true 时关掉课堂防护心跳，注入端不再定时与主程序对表",
    ),
    "core/app/auto_guard": (
        "启动后是否自动建立防护；关闭后宿主仍修窗口，只跳过自动注入",
    ),
    "core/app/inject_mode": (
        "病毒注入方式：RemoteThread、NtCreateThread 或 QueueUserAPC；"
        "只影响 Python 连接已注入防护后调用导出时的线程方式，宿主注入不受影响"
    ),
    "core/classroom/allow_run_operations": (
        "是否放行教师发起的运行操作（AllowAllRunOp）：true 时不再评估拦截策略",
    ),
    "core/classroom/band_all_run_operations": (
        "是否全局静默拒绝教师运行操作（BandAllRunOp）：true 时不弹确认框、直接拒绝",
    ),
    "core/classroom/hide_control_window": ("是否隐藏注入端的状态窗口",),
    "gui/hotkey/show_hide": ("快速显示/隐藏主窗口的全局热键，留空表示禁用",),
    "gui/hotkey/fake_full": ("切换假全屏的全局热键，留空表示禁用",),
    "gui/theme/accent": ("主题色：system 跟随系统、orange 默认橙色、blue 蓝色",),
    "gui/window/navigation_expanded": (
        "侧边栏是否保持展开：true 展开、false 收起为图标栏",
    ),
    "core/app/inject_master_helper": (
        "高级配置/调试：true 时命令行连接课堂防护会话会一并处理已加载防护的 "
        "MasterHelper.exe；要求目标同目录存在 LibTDMaster.dll，启用用户态自保护时宿主也会注入"
    ),
    "core/app/inject_proc_helper": (
        "高级配置/调试：true 时命令行连接课堂防护会话会一并处理已加载防护的 "
        "ProcHelper64.exe；校验与处理方式同上，启用用户态自保护时宿主也会注入"
    ),
    "core/app/user_self_protect": (
        "用户态自保护：在已注入的极域进程里拦截对本程序的结束操作，并由独立看门狗在异常退出后重启"
    ),
    "core/app/kill_mode": (
        "结束学生端方式：TerminateProcess 温和、NtTerminateProcess 原生调用"
    ),
    "gui/window/top_most": ("主窗口是否保持置顶",),
    "gui/notice/accepted": ("使用须知是否已经确认过：true 之后再次启动不再弹出",),
    "gui/window/close_behavior": ("关闭窗口行为：tray 保留在系统托盘，quit 直接退出",),
    "gui/window/first_close_prompt_shown": (
        "是否已经询问过首次关闭行为，true 之后不再提示",
    ),
    "gui/window/geometry": (
        "主窗口上次退出时的位置与大小（Qt 序列化结果转 base64），手改会导致恢复失败",
    ),
    "gui/window/material": ("窗口材质：mica 云母、acrylic 亚克力实时模糊、solid 纯色",),
    "gui/window/mica_enabled": (
        "旧版背景模糊开关，仅在没有 material 时用于换算材质，可删",
    ),
}

_SECTION_CANONICAL = {name.casefold(): name for name in SECTION_ORDER}
_CANONICAL_KEYS = {}
for _spec in KEY_SPECS.values():
    _CANONICAL_KEYS.setdefault(_spec.section, {})[_spec.name.casefold()] = _spec.name
for _guard_key in (*GUARD_KEYS, "ShowTrayIcon", "DoNotShowTrayIcon"):
    _CANONICAL_KEYS.setdefault(SECTION_SETTINGS, {})[_guard_key.casefold()] = _guard_key
_COMMENT_KEYS = {(spec.section, spec.name): key for key, spec in KEY_SPECS.items()}

# 已移除的内核驱动配置键与旧结束模式值：解析时直接丢弃，下次保存不再写回。
_REMOVED_SETTINGS_KEYS = frozenset({"disabledriver", "selfprotect"})
_REMOVED_KILL_MODE_VALUES = frozenset({"kernelmode", "kernel"})

GUARD_COMMENTS = {
    "AllowMonitor": ("课堂防护：是否允许教师监视你的电脑（上游 AllowMonitor）",),
    "AllowControl": ("课堂防护：是否允许教师控制你的电脑（上游 AllowControl）",),
    "ProhibitCloseWindow": (
        "课堂防护：是否禁止极域关闭窗口（上游 ProhibitCloseWindow）",
    ),
    "ProhibitKillProcess": (
        "课堂防护：是否禁止极域结束进程（上游 ProhibitKillProcess）",
    ),
}


def _shared_state(path):
    """返回该配置文件在所有实例间共享的取值、未识别段与锁。"""
    return _SHARED_STATE.setdefault(
        str(path),
        {
            "values": {},
            "lock": threading.RLock(),
            "dirty": False,
            "dirty_keys": set(),
            "alias_dirty": {},
            "alias_removed": set(),
            "aliases_replace": False,
            "loaded": False,
            "mtime": None,
            "snapshot": None,
            "broken": None,
        },
    )


_FILE_ATTRIBUTE_HIDDEN = 0x2
_INVALID_FILE_ATTRIBUTES = 0xFFFFFFFF


def _hide_lock_file(path):
    """把设置锁文件标记为隐藏；设置属性失败时不影响加锁。"""
    import ctypes
    from ctypes import wintypes

    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        get_attributes = kernel32.GetFileAttributesW
        get_attributes.argtypes = [wintypes.LPCWSTR]
        get_attributes.restype = wintypes.DWORD
        set_attributes = kernel32.SetFileAttributesW
        set_attributes.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
        set_attributes.restype = wintypes.BOOL
        attributes = get_attributes(str(path))
        if attributes == _INVALID_FILE_ATTRIBUTES:
            return
        if attributes & _FILE_ATTRIBUTE_HIDDEN:
            return
        set_attributes(str(path), attributes | _FILE_ATTRIBUTE_HIDDEN)
    except AttributeError, OSError:
        return


@contextlib.contextmanager
def _process_lock(path):
    """跨进程串行化同一份 INI 的“读-改-写”。

    同一进程内的多个 SettingsStore 已经用共享 RLock 串行；GUI 与 CLI 是
    两个进程，需要再加一把文件锁，否则后保存的一方会整体覆盖前一方刚写入
    的键。锁文件放在配置旁边，默认带 Windows 隐藏属性，不参与 INI 内容。
    """
    if sys.platform != "win32":
        yield
        return
    import msvcrt

    lock_path = path.with_name(path.name + ".lock")
    with lock_path.open("a+b") as handle:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"\0")
            handle.flush()
        _hide_lock_file(lock_path)
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        try:
            yield
        finally:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


BOOL_TRUE_VALUES = ("true", "1", "yes", "on", "是")
BOOL_FALSE_VALUES = ("false", "0", "no", "off", "否")


def parse_bool(value, default=None):
    """把布尔、整数或 INI 文本归一到布尔值，无法识别时返回默认值。"""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if value is None:
        return default
    text = str(value).strip().casefold()
    if text in BOOL_TRUE_VALUES:
        return True
    if text in BOOL_FALSE_VALUES:
        return False
    return default


def _coerce_int(value, default):
    """把 INI 文本归一成整数，非法值退回默认值。"""
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    try:
        return int(str(value).strip())
    except TypeError, ValueError:
        return default


def _decode_guard(sections):
    """把上游四个防护开关换算成本项目的防护位。"""
    values = sections.get(SECTION_SETTINGS, {})
    allow_monitor = parse_bool(values.get("AllowMonitor"), True)
    allow_control = parse_bool(values.get("AllowControl"), False)
    prohibit_close = parse_bool(values.get("ProhibitCloseWindow"), True)
    prohibit_kill = parse_bool(values.get("ProhibitKillProcess"), True)
    flags = 0
    if not allow_monitor:
        flags |= 1
    if not allow_control:
        flags |= 2
    if prohibit_close:
        flags |= 4
    if prohibit_kill:
        flags |= 8
    return flags


def _encode_value(kind, value):
    """按值类型生成 INI 文本；换行会破坏行结构，统一压成空格。"""
    if kind == "bool":
        return "TRUE" if parse_bool(value, False) else "FALSE"
    if kind == "int":
        return str(_coerce_int(value, 0))
    if value is None:
        return ""
    return str(value).replace("\r", " ").replace("\n", " ")


def _read_text(path):
    """按 BOM 或常见编码读取 INI；都无法解码时抛出 ValueError。"""
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig")
    # 先严格尝试 GBK：非中文系统的 mbcs（cp1252 等）几乎能解码任意字节，
    # 放在前面会把 GBK 中文配置解成乱码且永远走不到 gbk 分支。
    for encoding in ("utf-8", "gbk", "mbcs"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError, LookupError:
            continue
    raise ValueError("配置文件编码无法识别")


def _parse_ini(text):
    """解析 INI 文本，忽略注释与空行，返回段到键值的映射。"""
    sections = {}
    current = None
    saw_section = False
    content = False
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith((";", "#")):
            continue
        content = True
        if stripped.startswith("[") and stripped.endswith("]"):
            raw_section = stripped[1:-1].strip()
            # Win32 的 GetPrivateProfileStringW 对段名和键名不区分大小写；
            # 这里把已知名称规范化，手改的小写配置才能被界面/命令行读回，
            # 保存时也不会再生成一份重复的段或键。
            current = _SECTION_CANONICAL.get(raw_section.casefold(), raw_section)
            sections.setdefault(current, {})
            saw_section = True
            continue
        if current is None or "=" not in line:
            continue
        name, _, value = line.partition("=")
        key = name.strip()
        folded = key.casefold()
        if current == SECTION_SETTINGS:
            if folded in _REMOVED_SETTINGS_KEYS:
                continue
            if (
                folded == "killprocess"
                and value.strip().casefold() in _REMOVED_KILL_MODE_VALUES
            ):
                continue
        canonical = _CANONICAL_KEYS.get(current, {}).get(folded)
        sections[current][canonical or key] = value.strip()
    if content and not saw_section:
        raise ValueError("配置文件缺少 INI 段")
    return sections


class SettingsStore:
    """把 INI 配置读进内存，按键路径读取，保存时整体重写文件。

    Attributes:
        message: 最近一次读写失败的原因，成功时为空字符串。
    """

    def __init__(self, path):
        self.path = Path(path).resolve()
        self.message = ""
        self._status = STATUS_NO_ERROR
        self._load_failed = False
        self._backup_path = None
        self.exists = False
        self._state = _shared_state(self.path)
        self._lock = self._state["lock"]
        self._data = self._state["values"]
        self.load()

    def _shared(self):
        """返回该配置文件在所有实例间共享的取值字典。"""
        return self._state["values"]

    def file_name(self):
        """返回配置文件路径，供日志说明写入位置。"""
        return str(self.path)

    def status(self):
        """返回最近一次读写的状态码，``STATUS_NO_ERROR`` 表示成功。"""
        return self._status

    def load(self):
        """读取配置文件；文件缺失时按空配置处理，格式错误时只记录原因。

        同一文件的多个实例共享内存数据：磁盘没变时不重读，有未保存的修改
        时也不重读，避免轮询用的新实例把界面刚改的值清掉。
        """
        with self._lock:
            self.exists = self.path.exists()
            self.message = ""
            self._status = STATUS_NO_ERROR
            self._load_failed = False
            self._backup_path = None
            values = self._shared()
            if not self.exists:
                if not self._state["dirty"]:
                    values.clear()
                    self._state["dirty_keys"].clear()
                    self._state["alias_dirty"].clear()
                    self._state["alias_removed"].clear()
                    self._state["aliases_replace"] = False
                    self._state["loaded"] = False
                    self._state["mtime"] = None
                    self._state["snapshot"] = None
                    self._state["broken"] = None
                return
            try:
                mtime = self.path.stat().st_mtime_ns
            except OSError:
                mtime = None
            if self._state["dirty"]:
                return
            if (
                self._state["loaded"]
                and mtime is not None
                and self._state.get("mtime") == mtime
            ):
                return
            broken = self._state.get("broken")
            if broken is not None and mtime is not None and broken["mtime"] == mtime:
                # 同一份损坏文件只备份和告警一次；轮询新建的实例直接复用结果。
                self._restore_broken_state(broken)
                return
            try:
                sections = _parse_ini(_read_text(self.path))
            except ValueError as error:
                self._status = STATUS_FORMAT_ERROR
                self.message = "配置文件读取失败：%s" % error
                self._remember_broken_file()
                runtime.warning(
                    "设置",
                    "配置文件格式错误",
                    "%s；文件：%s" % (self.message, self.path),
                )
                self._store_broken_state(mtime)
                return
            except OSError as error:
                self._status = STATUS_ACCESS_ERROR
                self.message = "配置文件读取失败：%s" % error
                self._remember_broken_file()
                runtime.warning(
                    "设置",
                    "配置文件读取失败",
                    "%s；文件：%s" % (self.message, self.path),
                )
                self._store_broken_state(mtime)
                return
            self._state["broken"] = None
            values.clear()
            for key, spec in KEY_SPECS.items():
                raw = sections.get(spec.section, {}).get(spec.name)
                if raw is not None:
                    values[key] = raw
            guard_section = sections.get(SECTION_SETTINGS, {})
            if any(name in guard_section for name in GUARD_KEYS):
                values[GUARD_FLAGS_PATH] = _decode_guard(sections)
            # 托盘键兼容上游 DoNotShowTrayIcon（取反语义），同时继续读取
            # 本项目旧 ShowTrayIcon。
            if "ShowTrayIcon" in guard_section:
                values["core/app/show_tray_icon"] = guard_section["ShowTrayIcon"]
            elif "DoNotShowTrayIcon" in guard_section:
                values["core/app/show_tray_icon"] = not parse_bool(
                    guard_section["DoNotShowTrayIcon"], False
                )
            aliases = sections.get(SECTION_ALIASES)
            if aliases is not None:
                values[ALIASES_PATH] = dict(aliases)
            self._state["loaded"] = True
            self._state["mtime"] = mtime
            self._state["dirty_keys"].clear()
            self._state["alias_dirty"].clear()
            self._state["alias_removed"].clear()
            self._state["aliases_replace"] = False
            self._state["snapshot"] = None

    def _remember_broken_file(self):
        """读取失败时备份原文件；备份失败则拒绝后续保存，避免覆盖用户数据。"""
        if not self.path.is_file():
            return
        self._load_failed = True
        backup = self.path.with_name(self.path.name + ".bad")
        try:
            shutil.copyfile(self.path, backup)
        except OSError as error:
            self.message += "；原文备份失败：%s" % error
            return
        self._backup_path = backup
        self.message += "；原文已备份到 %s" % backup

    def _store_broken_state(self, mtime):
        """记住损坏文件的状态，同一文件再次加载时不再重复备份与告警。"""
        self._state["broken"] = {
            "mtime": mtime,
            "status": self._status,
            "message": self.message,
            "load_failed": self._load_failed,
            "backup_path": self._backup_path,
        }

    def _restore_broken_state(self, broken):
        """恢复到此前记录的损坏状态，供新实例直接返回。"""
        self._status = broken["status"]
        self.message = broken["message"]
        self._load_failed = broken["load_failed"]
        self._backup_path = broken["backup_path"]

    def value(self, key, default=None):
        """按 ``a/b/c`` 形式的键路径取值，缺失时返回默认值。"""
        with self._lock:
            key = str(key)
            raw = self._data.get(key)
            if key == ALIASES_PATH:
                return default if raw is None else dict(raw)
            if key == GUARD_FLAGS_PATH:
                return default if raw is None else _coerce_int(raw, default)
            spec = KEY_SPECS.get(key)
            if raw is None:
                return default
            if spec is None:
                return raw
            if spec.kind == "bool":
                return parse_bool(raw, default)
            if spec.kind == "int":
                return _coerce_int(raw, default)
            return str(raw)

    def _begin_change(self):
        """首次修改前保存快照，写盘失败时回滚内存与脏标记。"""
        if self._state["snapshot"] is not None:
            return
        values = self._state["values"]
        self._state["snapshot"] = (
            {
                key: dict(value) if isinstance(value, dict) else value
                for key, value in values.items()
            },
            set(self._state["dirty_keys"]),
            dict(self._state["alias_dirty"]),
            set(self._state["alias_removed"]),
            bool(self._state["aliases_replace"]),
            bool(self._state["dirty"]),
        )

    def _rollback_pending(self):
        """写盘失败后把内存与脏标记恢复到本次修改前的状态。"""
        snapshot = self._state.get("snapshot")
        if snapshot is None:
            return
        (
            values,
            dirty_keys,
            alias_dirty,
            alias_removed,
            aliases_replace,
            dirty,
        ) = snapshot
        self._state["values"].clear()
        self._state["values"].update(values)
        self._state["dirty_keys"].clear()
        self._state["dirty_keys"].update(dirty_keys)
        self._state["alias_dirty"].clear()
        self._state["alias_dirty"].update(alias_dirty)
        self._state["alias_removed"].clear()
        self._state["alias_removed"].update(alias_removed)
        self._state["aliases_replace"] = aliases_replace
        self._state["dirty"] = dirty
        self._state["snapshot"] = None
        self._state["loaded"] = False
        self._state["mtime"] = None

    def set_value(self, key, value):
        """写入一个配置值；布尔、整数、字符串与备注字典都按原类型保存。"""
        with self._lock:
            key = str(key)
            if key not in KEY_SPECS and key not in (ALIASES_PATH, GUARD_FLAGS_PATH):
                raise ValueError("未知的设置键：%s" % key)
            self._begin_change()
            if key == ALIASES_PATH:
                previous = set(self._data.get(key) or {})
                aliases = dict(value or {})
                self._data[key] = aliases
                # 整表替换入口：保留给测试/外部兼容；逐条修改走
                # set_alias/delete_alias，才能与其他进程按名字合并。
                self._state["aliases_replace"] = True
                self._state["alias_dirty"].clear()
                self._state["alias_removed"].update(
                    {name.casefold() for name in previous}
                )
            else:
                self._data[key] = value
            self._state["dirty_keys"].add(key)
            self._state["dirty"] = True

    def set_alias(self, name, address):
        """写入一条备注，只标记这个名字，保存时按名字合并。"""
        with self._lock:
            self._begin_change()
            name = str(name)
            aliases = {
                key: value
                for key, value in (self._data.get(ALIASES_PATH) or {}).items()
                if key.casefold() != name.casefold()
            }
            aliases[name] = str(address)
            self._data[ALIASES_PATH] = aliases
            self._state["alias_dirty"][name.casefold()] = (name, str(address))
            self._state["alias_removed"].discard(name.casefold())
            self._state["dirty_keys"].add(ALIASES_PATH)
            self._state["dirty"] = True

    def delete_alias(self, name):
        """删除一条备注，只标记这个名字的墓碑。"""
        with self._lock:
            self._begin_change()
            name = str(name)
            aliases = {
                key: value
                for key, value in (self._data.get(ALIASES_PATH) or {}).items()
                if key.casefold() != name.casefold()
            }
            self._data[ALIASES_PATH] = aliases
            self._state["alias_dirty"].pop(name.casefold(), None)
            self._state["alias_removed"].add(name.casefold())
            self._state["dirty_keys"].add(ALIASES_PATH)
            self._state["dirty"] = True

    def _render(self, sections):
        """把段与键写成带注释的 INI 文本。"""
        ordered = [name for name in SECTION_ORDER if sections.get(name)]
        ordered.extend(
            name for name in sections if name not in ordered and sections[name]
        )
        lines = [
            "; NeoJiYuTrainer 配置文件（INI）",
            "; [JTSettings] 使用上游 JiYuTrainer 的键名；[Gui]/[DeviceAliases] 为本项目扩展。",
        ]
        for section_name in ordered:
            lines.append("")
            lines.append("[%s]" % section_name)
            if section_name == SECTION_ALIASES:
                for note in SETTINGS_COMMENTS.get(ALIASES_PATH, ()):
                    lines.append("; %s" % note)
            for name, value in sections[section_name].items():
                if section_name != SECTION_ALIASES:
                    for note in self._comments_for(section_name, name):
                        lines.append("; %s" % note)
                lines.append("%s=%s" % (name, value))
        return "\r\n".join(lines) + "\r\n"

    @staticmethod
    def _comments_for(section_name, name):
        """返回某个 INI 键上方的注释行。"""
        if section_name == SECTION_ALIASES:
            return ()
        if section_name == SECTION_SETTINGS and name in GUARD_COMMENTS:
            return GUARD_COMMENTS[name]
        if section_name == SECTION_SETTINGS and name == "DoNotShowTrayIcon":
            return ("高级配置：上游 ShowTrayIcon 的反义键，TRUE 时不创建系统托盘图标",)
        key = _COMMENT_KEYS.get((section_name, name))
        return SETTINGS_COMMENTS.get(key, ()) if key is not None else ()

    def _disk_sections(self):
        """读取此刻磁盘上的 INI 段；失败时记录状态并返回 None。

        合并保存必须基于磁盘最新内容，不能复用实例启动时的快照，否则另一个
        进程刚写入的键会被覆盖。
        """
        if self._load_failed:
            # 启动时已把损坏原文备份；后续保存允许用新内容覆盖坏文件。
            return {}
        if not self.path.is_file():
            return {}
        try:
            mtime = self.path.stat().st_mtime_ns
        except OSError:
            mtime = None
        try:
            return _parse_ini(_read_text(self.path))
        except ValueError as error:
            self._status = STATUS_FORMAT_ERROR
            self.message = "配置文件读取失败：%s" % error
            self._remember_broken_file()
            runtime.warning(
                "设置", "配置文件格式错误", "%s；文件：%s" % (self.message, self.path)
            )
            self._store_broken_state(mtime)
            return None
        except OSError as error:
            self._status = STATUS_ACCESS_ERROR
            self.message = "配置文件读取失败：%s" % error
            self._remember_broken_file()
            runtime.warning(
                "设置", "配置文件读取失败", "%s；文件：%s" % (self.message, self.path)
            )
            self._store_broken_state(mtime)
            return None

    def sync(self):
        """把内存中改动过的键合并写回文件，失败时只更新状态与原因。

        保存前在跨进程锁内重读磁盘，只写入 ``set_value`` 标记过的键；备注
        按名字合并，并只删除本进程明确移除的名字。这样 GUI 与 CLI 同时
        运行时不会互相覆盖整份配置。
        """
        with self._lock:
            if self._load_failed and self._backup_path is None:
                self._status = STATUS_ACCESS_ERROR
                self.message = (
                    "配置文件读取失败且无法备份原文，已拒绝覆盖：%s" % self.path
                )
                runtime.error("设置", "拒绝覆盖损坏的配置文件", self.message)
                self._rollback_pending()
                return
            self.message = ""
            self._status = STATUS_NO_ERROR
            dirty_keys = set(self._state["dirty_keys"])
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with _process_lock(self.path):
                    self._sync_locked(dirty_keys)
            except OSError as error:
                # 例如目录只允许修改已有 INI、不允许创建 .lock 文件，或锁被
                # 占用重试耗尽；按契约只更新状态与原因，不把异常抛给调用方。
                self._status = STATUS_ACCESS_ERROR
                self.message = "配置文件保存失败：%s" % error
                runtime.error(
                    "设置",
                    "配置文件保存失败",
                    "%s；文件：%s" % (self.message, self.path),
                )
                self._rollback_pending()

    def _sync_locked(self, dirty_keys):
        """在进程锁内合并并写回磁盘；调用方持有实例锁与文件锁。"""
        sections = self._disk_sections()
        if sections is None:
            self._rollback_pending()
            return
        if not dirty_keys:
            self._state["dirty"] = False
            self._state["snapshot"] = None
            if self._load_failed:
                self.exists = self.path.exists()
                return
            # 没有待保存改动时按磁盘最新内容刷新缓存，否则另一个进程改过
            # 文件后这里会保留旧值并刷新 mtime，同进程新实例也读到旧值。
            self._state["loaded"] = False
            self._state["mtime"] = None
            self._state["broken"] = None
            self.load()
            return
        for key in dirty_keys:
            value = self._data.get(key)
            if key == ALIASES_PATH:
                if self._state["aliases_replace"]:
                    disk_aliases = {
                        str(name): _encode_value("str", address)
                        for name, address in (value or {}).items()
                    }
                else:
                    disk_aliases = sections.get(SECTION_ALIASES, {})
                    removed = set(self._state["alias_removed"])
                    for name in [
                        name for name in disk_aliases if name.casefold() in removed
                    ]:
                        del disk_aliases[name]
                    for name, address in self._state["alias_dirty"].values():
                        for existing in [
                            current
                            for current in disk_aliases
                            if current.casefold() == name.casefold()
                        ]:
                            del disk_aliases[existing]
                        disk_aliases[name] = _encode_value("str", address)
                sections[SECTION_ALIASES] = disk_aliases
                continue
            if key == "core/app/show_tray_icon":
                section = sections.setdefault(SECTION_SETTINGS, {})
                section.pop("ShowTrayIcon", None)
                section["DoNotShowTrayIcon"] = (
                    "TRUE" if not parse_bool(value, True) else "FALSE"
                )
                continue
            if key == GUARD_FLAGS_PATH:
                flags = _coerce_int(value, 0)
                section = sections.setdefault(SECTION_SETTINGS, {})
                section["AllowMonitor"] = "FALSE" if flags & 1 else "TRUE"
                section["AllowControl"] = "FALSE" if flags & 2 else "TRUE"
                section["ProhibitCloseWindow"] = "TRUE" if flags & 4 else "FALSE"
                section["ProhibitKillProcess"] = "TRUE" if flags & 8 else "FALSE"
                continue
            spec = KEY_SPECS.get(key)
            if spec is None:
                raise ValueError("未知的设置键：%s" % key)
            sections.setdefault(spec.section, {})[spec.name] = _encode_value(
                spec.kind, value
            )
        temp_path = None
        try:
            text = self._render(sections)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp_path = self.path.with_name(self.path.name + ".tmp")
            temp_path.write_bytes(text.encode("utf-16"))
            for attempt in range(3):
                try:
                    os.replace(temp_path, self.path)
                    break
                except PermissionError:
                    if attempt == 2:
                        raise
                    time.sleep(0.05)
        except (OSError, UnicodeEncodeError) as error:
            self._status = STATUS_ACCESS_ERROR
            self.message = "配置文件保存失败：%s" % error
            runtime.error(
                "设置", "配置文件写入失败", "%s；文件：%s" % (self.message, self.path)
            )
        finally:
            if temp_path is not None:
                with contextlib.suppress(OSError):
                    temp_path.unlink(missing_ok=True)
        self.exists = self.path.exists()
        if self._status == STATUS_NO_ERROR:
            self._state["dirty"] = False
            self._state["dirty_keys"].clear()
            self._state["alias_dirty"].clear()
            self._state["alias_removed"].clear()
            self._state["aliases_replace"] = False
            self._state["snapshot"] = None
            # 合并后的备注可能来自另一个进程，必须重新读盘回填内存，
            # 否则同一实例的 value() 会一直看到旧值。
            self._state["loaded"] = False
            self._state["mtime"] = None
            self._state["broken"] = None
            self.load()
        else:
            self._rollback_pending()
