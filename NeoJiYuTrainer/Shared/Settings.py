"""NeoJiYuTrainer.ini 的读写：上游 [JTSettings] 键名与本项目扩展分组。

业务键写进与上游同名的 ``[JTSettings]`` 段，使用说明确认写
``[JTArgeement]``，界面外观写 ``[Gui]``，设备备注写 ``[DeviceAliases]``。
文件按 UTF-16 带 BOM 保存，Win32 的 ``GetPrivateProfileString`` 才能正确
读取中文备注；读取时也兼容 UTF-8 与 GBK，方便手工编辑。
"""

import contextlib
import copy
import os
import shutil
import threading
import time
from dataclasses import dataclass
from pathlib import Path

STATUS_NO_ERROR = 0
STATUS_ACCESS_ERROR = 1
STATUS_FORMAT_ERROR = 2

SECTION_SETTINGS = "JTSettings"
SECTION_AGREEMENT = "JTArgeement"
SECTION_GUI = "Gui"
SECTION_ALIASES = "DeviceAliases"
SECTION_FALLBACK = "NeoJiYuTrainer"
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
    "core/app/disable_driver": _KeySpec(SECTION_SETTINGS, "DisableDriver", "bool"),
    "core/app/self_protect": _KeySpec(SECTION_SETTINGS, "SelfProtect", "bool"),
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
    "core/classroom/hide_black_screen": _KeySpec(
        SECTION_SETTINGS, "HideBlackScreen", "bool"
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
        "学生端主程序路径：启动学生端时优先使用，留空表示自动查找",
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
    "core/classroom/hide_black_screen": ("课堂助手是否隐藏黑屏窗口",),
    "core/app/disable_driver": (
        "高级配置：true 时本次运行不加载内核驱动，内核强杀与自保护都失效",
    ),
    "core/app/self_protect": (
        "高级配置：true 时启动后让驱动保护本程序进程，防止被极域结束",
    ),
    "core/app/auto_force_kill": (
        "高级配置：对应上游 AutoForceKill；true 时与主程序失联后自动重启并退出注入端，"
        "false 时弹三选一对话框",
    ),
    "core/app/show_tray_icon": ("高级配置：false 时不创建系统托盘图标",),
    "core/app/disable_watchdog": (
        "高级配置：true 时关掉课堂防护心跳，注入端不再定时与主程序对表",
    ),
    "core/app/auto_guard": ("启动后是否每 2 秒检查一次学生端并自动启用课堂防护",),
    "core/app/inject_mode": (
        "病毒注入方式：RemoteThread、NtCreateThread 或 QueueUserAPC",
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
    "gui/theme/accent": ("主题色：system 跟随系统、blue 蓝色、orange 橙色",),
    "gui/window/navigation_expanded": (
        "侧边栏是否保持展开：true 展开、false 收起为图标栏",
    ),
    "core/app/inject_master_helper": (
        "高级配置：true 时课堂防护同时注入极域教师端辅助进程 MasterHelper.exe",
    ),
    "core/app/inject_proc_helper": (
        "高级配置：true 时课堂防护同时注入 ProcHelper64.exe",
    ),
    "core/app/kill_mode": (
        "结束学生端方式：TerminateProcess 温和、NtTerminateProcess 原生调用、"
        "KernelMode 内核强杀"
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
            "extra": {},
            "lock": threading.RLock(),
            "dirty": False,
            "loaded": False,
            "mtime": None,
        },
    )


def _coerce_bool(value, default):
    """把 INI 里的 TRUE/FALSE、1/0、on/off 归一成布尔值。"""
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    text = str(value).strip().casefold()
    if text in ("true", "1", "yes", "on"):
        return True
    if text in ("false", "0", "no", "off"):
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
    allow_monitor = _coerce_bool(values.get("AllowMonitor"), True)
    allow_control = _coerce_bool(values.get("AllowControl"), False)
    prohibit_close = _coerce_bool(values.get("ProhibitCloseWindow"), True)
    prohibit_kill = _coerce_bool(values.get("ProhibitKillProcess"), True)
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
        return "TRUE" if _coerce_bool(value, False) else "FALSE"
    if kind == "int":
        return str(_coerce_int(value, 0))
    if value is None:
        return ""
    return str(value).replace("\r", " ").replace("\n", " ")


def _encode_unknown(value):
    """未登记键按布尔/整数/字符串的原始类型写入扩展段。"""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, int):
        return str(value)
    return _encode_value("str", value)


def _read_text(path):
    """按 BOM 或常见编码读取 INI；都无法解码时抛出 ValueError。"""
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig")
    for encoding in ("utf-8", "mbcs", "gbk"):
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
            current = stripped[1:-1].strip()
            sections.setdefault(current, {})
            saw_section = True
            continue
        if current is None or "=" not in line:
            continue
        name, _, value = line.partition("=")
        sections[current][name.strip()] = value.strip()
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
                    self._state["extra"].clear()
                    self._state["loaded"] = False
                    self._state["mtime"] = None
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
            try:
                sections = _parse_ini(_read_text(self.path))
            except ValueError as error:
                self._status = STATUS_FORMAT_ERROR
                self.message = "配置文件读取失败：%s" % error
                self._remember_broken_file()
                return
            except OSError as error:
                self._status = STATUS_ACCESS_ERROR
                self.message = "配置文件读取失败：%s" % error
                self._remember_broken_file()
                return
            values.clear()
            self._state["extra"].clear()
            self._state["extra"].update(copy.deepcopy(sections))
            for key, spec in KEY_SPECS.items():
                raw = sections.get(spec.section, {}).get(spec.name)
                if raw is not None:
                    values[key] = raw
            guard_section = sections.get(SECTION_SETTINGS, {})
            if any(name in guard_section for name in GUARD_KEYS):
                values[GUARD_FLAGS_PATH] = _decode_guard(sections)
            aliases = sections.get(SECTION_ALIASES)
            if aliases is not None:
                values[ALIASES_PATH] = dict(aliases)
            self._state["loaded"] = True
            self._state["mtime"] = mtime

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
                return _coerce_bool(raw, default)
            if spec.kind == "int":
                return _coerce_int(raw, default)
            return str(raw)

    def set_value(self, key, value):
        """写入一个配置值；布尔、整数、字符串与备注字典都按原类型保存。"""
        with self._lock:
            key = str(key)
            if key == ALIASES_PATH:
                self._data[key] = dict(value or {})
            else:
                self._data[key] = value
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
            for name, value in sections[section_name].items():
                for note in self._comments_for(section_name, name):
                    lines.append("; %s" % note)
                lines.append("%s=%s" % (name, value))
        return "\r\n".join(lines) + "\r\n"

    @staticmethod
    def _comments_for(section_name, name):
        """返回某个 INI 键上方的注释行。"""
        if section_name == SECTION_ALIASES:
            return SETTINGS_COMMENTS.get(ALIASES_PATH, ())
        if section_name == SECTION_SETTINGS and name in GUARD_COMMENTS:
            return GUARD_COMMENTS[name]
        for key, spec in KEY_SPECS.items():
            if spec.section == section_name and spec.name == name:
                return SETTINGS_COMMENTS.get(key, ())
        return ()

    def sync(self):
        """把内存中的配置写回文件，失败时只更新状态与原因。"""
        with self._lock:
            if self._load_failed and self._backup_path is None:
                self._status = STATUS_ACCESS_ERROR
                self.message = (
                    "配置文件读取失败且无法备份原文，已拒绝覆盖：%s" % self.path
                )
                return
            self.message = ""
            self._status = STATUS_NO_ERROR
            sections = copy.deepcopy(self._state["extra"])
            for key, value in list(self._data.items()):
                if key == ALIASES_PATH:
                    if isinstance(value, dict):
                        sections[SECTION_ALIASES] = {
                            str(name): _encode_value("str", address)
                            for name, address in value.items()
                        }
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
                    section = sections.setdefault(SECTION_FALLBACK, {})
                    section[key.replace("/", ".")] = _encode_unknown(value)
                    continue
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
            finally:
                if temp_path is not None:
                    with contextlib.suppress(OSError):
                        temp_path.unlink(missing_ok=True)
            self.exists = self.path.exists()
            if self._status == STATUS_NO_ERROR:
                self._state["dirty"] = False
                self._state["loaded"] = True
                with contextlib.suppress(OSError):
                    self._state["mtime"] = self.path.stat().st_mtime_ns
