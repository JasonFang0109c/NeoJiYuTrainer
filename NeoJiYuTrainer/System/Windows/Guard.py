# SPDX-License-Identifier: MIT
"""课堂防护 DLL 的注入、卸载与策略下发。

所有 Win32 句柄、共享内存通道、远程进程与 PE 解析都通过 Rust 宿主完成；
本模块保留协议常量、注入方式规范、会话生命周期编排与既有中文错误语义。
"""

import contextlib
import os
import struct
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from NeoJiYuTrainer.Shared.Logs import Runtime as runtime
from NeoJiYuTrainer.Shared.Resources import resource_path
from NeoJiYuTrainer.System.Windows import Native

INJECT_AUTO = "Auto"
INJECT_REMOTE_THREAD = "RemoteThread"
INJECT_NT_CREATE_THREAD = "NtCreateThread"
INJECT_QUEUE_APC = "QueueUserAPC"
INJECT_MODE_AUTO = INJECT_AUTO
INJECT_MODE_REMOTE_THREAD = INJECT_REMOTE_THREAD
INJECT_MODE_NT_CREATE_THREAD = INJECT_NT_CREATE_THREAD
INJECT_MODE_QUEUE_APC = INJECT_QUEUE_APC
INJECT_MODES = (
    INJECT_AUTO,
    INJECT_REMOTE_THREAD,
    INJECT_NT_CREATE_THREAD,
    INJECT_QUEUE_APC,
)
INJECT_MODE_LABELS = {
    INJECT_AUTO: "自动（32 位用同位数注入器，64 位用远程线程，推荐）",
    INJECT_REMOTE_THREAD: "远程线程（CreateRemoteThread）",
    INJECT_NT_CREATE_THREAD: "原生线程（NtCreateThreadEx，绕开 kernel32 钩子）",
    INJECT_QUEUE_APC: "线程 APC（QueueUserAPC，不新建线程）",
}
DEFAULT_INJECT_MODE = INJECT_AUTO
INJECT32_HELPER_NAME = "NeoJiYuTrainerInject32.exe"
INJECT32_TIMEOUT_MS = 30000
CREATE_NO_WINDOW = 0x08000000
GUARD_WINDOW_CLASS = "JiyuGuardStatusWindow"
GUARD_WINDOW_TITLE = "NeoJiYuTrainer Guard Window"
PYTHON_SENDER_CLASS = "NeoJiYuTrainerPythonSender"
PYTHON_SENDER_TITLE = "NeoJiYuTrainer Python Sender"
REMOTE_TIMEOUT_MS = 15000
LIFECYCLE_TIMEOUT_MS = 30000
APC_POLL_MS = 150
APC_WAIT_MS = 5000

POLICY_MAGIC = 0x3150474A
POLICY_VERSION = 1
POLICY_SIZE = 16

GUARD_ANTI_MONITOR = 1 << 0
GUARD_ANTI_CONTROL = 1 << 1
GUARD_BLOCK_CLOSE = 1 << 2
GUARD_BLOCK_TERMINATE = 1 << 3
GUARD_ALL = (
    GUARD_ANTI_MONITOR | GUARD_ANTI_CONTROL | GUARD_BLOCK_CLOSE | GUARD_BLOCK_TERMINATE
)
GUARD_HOOK_TOTAL = 42

GUARD_EXT_FORCE_KILL = 1 << 0
GUARD_EXT_DO_NOT_SHOW_WINDOW = 1 << 1
GUARD_EXT_DISABLE_WATCHDOG = 1 << 2
GUARD_EXT_AUTO_FORCE_KILL = 1 << 3
GUARD_EXT_ALLOW_RUN = 1 << 4
GUARD_EXT_BAND_ALL_RUN = 1 << 5
GUARD_EXT_SELF_PROTECT = 1 << 6

HEARTBEAT_MAGIC = 0x3148474A
HEARTBEAT_VERSION = 1
HEARTBEAT_SIZE = 16
HEARTBEAT_INTERVAL_MS = 6666

REMOTE_MAGIC = 0x3152474A
REMOTE_VERSION = 2
REMOTE_SLOTS = 32
REMOTE_COMMAND_CHARS = 1024
REMOTE_PENDING = 1
REMOTE_ALLOW = 2
REMOTE_DENY = 3
FILE_MAP_ALL_ACCESS = 0x000F001F
REMOTE_HEADER_SIZE = 16
REMOTE_ENTRY_SIZE = 2068
REMOTE_SIZE = REMOTE_HEADER_SIZE + REMOTE_ENTRY_SIZE * REMOTE_SLOTS

STATUS_MAGIC = 0x3153474A
STATUS_VERSION = 1
STATUS_SIZE = 36
# reserved 高位：注入端卸载不完整，钩子仍有残留。
STATUS_RESIDUAL_FLAG = 0x80000000
AUTH_MAGIC = 0x3141554A
AUTH_VERSION = 1
AUTH_SIZE = 40
MODULE_MAGIC = 0x314D474A
MODULE_VERSION = 1
MODULE_SIZE = 24
POLICY_SOURCE_NONE = 0
POLICY_SOURCE_SHARED = 1
POLICY_SOURCE_INI = 2
POLICY_SOURCE_LABELS = {
    POLICY_SOURCE_NONE: "默认",
    POLICY_SOURCE_SHARED: "共享内存",
    POLICY_SOURCE_INI: "INI",
}

_MODE_CODES = {
    INJECT_AUTO: 0,
    INJECT_REMOTE_THREAD: 0,
    INJECT_NT_CREATE_THREAD: 1,
    INJECT_QUEUE_APC: 2,
}


def _inject32_failure_reason(code):
    """把 32 位注入器退出码转成排查提示。"""
    if code == 2:
        return "命令行参数无效"
    if code == 10:
        return "打开目标进程失败（权限不足或被安全软件拦截）"
    if code == 12:
        return "写入目标进程内存失败"
    if code == 15:
        return "等待远程 LoadLibraryW 超时"
    if code == 17:
        return "LoadLibraryW 返回空（目标自检拒绝或依赖缺失）"
    if 200 <= code <= 299:
        return "VirtualAllocEx 失败"
    if 300 <= code <= 427:
        return "CreateRemoteThread 失败"
    return "未知错误"


def normalize_inject_mode(value):
    """把设置里的注入方式规范成 ``INJECT_MODES`` 之一（也接受显示名）。"""
    text = str(value or "").strip().casefold()
    for mode in INJECT_MODES:
        if text in (mode.casefold(), INJECT_MODE_LABELS[mode].casefold()):
            return mode
    return DEFAULT_INJECT_MODE


def supported():
    """当前平台是否支持课堂防护。"""
    return sys.platform == "win32"


def policy_name(pid):
    """按目标进程号生成策略共享内存名。"""
    return "Local\\JiyuGuardPolicy_%d" % int(pid)


def heartbeat_name(pid):
    """按目标进程号生成心跳共享内存名。"""
    return "Local\\JiyuGuardHeartbeat_%d" % int(pid)


def status_name(pid):
    """按目标进程号生成钩子/策略状态共享内存名。"""
    return "Local\\JiyuGuardStatus_%d" % int(pid)


def module_name(pid):
    """按目标进程号生成“本项目 DLL 已加载”身份标记名。"""
    return "Local\\JiyuGuardModule_%d" % int(pid)


def auth_name(pid):
    """按目标进程号生成消息来源令牌共享内存名。"""
    return "Local\\JiyuGuardAuth_%d" % int(pid)


def build_auth_payload(token, text):
    """按 DLL/宿主约定拼装带令牌前缀的文本载荷。"""
    return "%s:%s" % (bytes(token).hex(), str(text))


def _process_image_path():
    """返回当前进程映像的完整路径，读不到时返回空串。"""
    if not supported():
        return ""
    try:
        return Native.current_image_path()
    except OSError as error:
        runtime.debug("课堂防护", "读取当前进程映像路径失败", str(error))
        return ""


def _auth_executable_path(main_exe):
    """把发给注入端的主程序路径规范成实际进程映像路径。"""
    text = str(main_exe or "")
    if not text:
        return text
    image = _process_image_path()
    if not image:
        return text
    name = Path(text).name.casefold()
    image_name = Path(image).name.casefold()
    python_names = ("python.exe", "pythonw.exe")
    if name == image_name or (name in python_names and image_name in python_names):
        return image
    return text


class _AuthChannel:
    """保持目标进程认证令牌的读取入口。"""

    def __init__(self, pid):
        self.pid = int(pid)
        self.name = auth_name(pid)

    def token(self):
        """读取当前令牌；映射标识不是本项目协议时返回 ``None``。"""
        return Native.guard_read_auth_token(self.pid)


_AUTH_CHANNELS = {}
_AUTH_LOCK = threading.Lock()


def ensure_auth_channel(pid):
    """打开目标进程认证共享内存并返回通道，尚未创建时返回 ``None``。"""
    if not supported():
        return None
    try:
        pid = int(pid)
    except TypeError, ValueError:
        runtime.debug("课堂防护", "认证通道 PID 无效", repr(pid))
        return None
    if pid <= 4:
        runtime.debug("课堂防护", "认证通道 PID 无效", str(pid))
        return None
    with _AUTH_LOCK:
        cached = _AUTH_CHANNELS.get(pid)
        if cached is not None:
            return cached
        channel = _AuthChannel(pid)
        if channel.token() is None:
            runtime.debug(
                "课堂防护",
                "打开认证通道失败（可能尚未创建）",
                "PID：%d" % pid,
            )
            return None
        _AUTH_CHANNELS[pid] = channel
        return channel


def guard_module_base(pid):
    """返回目标进程里本项目 DLL 的实际加载基址，没有时返回 0。"""
    if not supported():
        return 0
    return int(Native.guard_module_base(int(pid)))


def pack_policy(flags, extend=0):
    """把策略位与扩展位打包成 DLL 读取的 16 字节结构。"""
    return struct.pack(
        "<IIII", POLICY_MAGIC, POLICY_VERSION, int(flags), int(extend) & 0xFFFFFFFF
    )


def unpack_policy(data):
    """解析策略结构；长度或魔数不符时抛 ``ValueError``。"""
    if len(data) < POLICY_SIZE:
        raise ValueError("策略数据长度不足")
    magic, version, flags, _reserved = struct.unpack("<IIII", data[:POLICY_SIZE])
    if magic != POLICY_MAGIC or version != POLICY_VERSION:
        raise ValueError("策略数据标识无效")
    return flags


def _find_guard_window(timeout=0.0):
    """按类名与标题找注入端状态窗；最多等待 ``timeout`` 秒，没有时返回 0。"""
    if not supported():
        return 0
    return Native.guard_find_window(timeout)


def _sender_window():
    """确保发送方隐藏窗口已由后台线程创建并返回其句柄。"""
    if not supported():
        return 0
    return Native.guard_sender_window()


def _send_guard_message(hwnd, text):
    """向注入端状态窗发一条 ``hk:`` 文本，返回是否送达。"""
    if not hwnd:
        runtime.debug("课堂防护", "发送宿主消息失败", "状态窗口句柄为空")
        return False
    return bool(Native.guard_send_message(int(hwnd), str(text)))


class PolicyChannel:
    """保持命名共享内存存活，DLL 每次 Refresh 时重新读取。"""

    def __init__(self, pid):
        if not supported():
            raise RuntimeError("课堂防护只支持 Windows")
        self.name = policy_name(pid)
        self._handle = Native.guard_policy_open(int(pid))

    def update(self, flags, extend=0):
        """写入新的策略位与扩展位。"""
        if self._handle is not None and not Native.guard_policy_update(
            self._handle, int(flags), int(extend)
        ):
            raise RuntimeError("写入防护策略共享内存失败")

    def close(self):
        """释放视图与句柄；重复调用无副作用。"""
        handle, self._handle = self._handle, None
        if handle is not None:
            Native.guard_policy_close(handle)


@dataclass(frozen=True)
class RemoteCommandRequest:
    """一次待确认的远程命令。"""

    index: int
    process_id: int
    command: str
    generation: int = 0


class RemoteCommandChannel:
    """远程命令共享内存：轮询待确认命令并写回允许/拒绝。"""

    def __init__(self, pid):
        if not supported():
            raise RuntimeError("远程命令监控只支持 Windows")
        self.name = "Local\\JiyuGuardRemote_%d" % int(pid)
        self._handle = Native.guard_remote_open(int(pid))

    def poll(self):
        """返回当前所有待确认命令，不修改槽位状态。"""
        if self._handle is None:
            return []
        return [
            RemoteCommandRequest(index, pid, command, generation)
            for index, pid, command, generation in Native.guard_remote_poll(
                self._handle
            )
        ]

    def resolve(self, index, allow, generation=None):
        """写回单个槽位的决定；只处理仍处于待确认状态的槽位。"""
        if not 0 <= int(index) < REMOTE_SLOTS:
            raise ValueError("远程命令槽位越界")
        if self._handle is None:
            return False
        return Native.guard_remote_resolve(
            self._handle, int(index), bool(allow), generation
        )

    def deny_all(self):
        """拒绝所有仍在等待的命令，用于停止防护或退出。"""
        if self._handle is not None:
            Native.guard_remote_deny_all(self._handle)

    def close(self):
        """释放视图与句柄；重复调用无副作用。"""
        handle, self._handle = self._handle, None
        if handle is not None:
            Native.guard_remote_close(handle)


def _module_base(pid, name):
    """从目标进程模块快照里取指定 DLL 的加载基址。"""
    rows = Native.guard_enumerate_modules(int(pid))
    wanted = str(name).lower()
    for module, base in rows:
        if str(module).lower() == wanted:
            return int(base)
    raise RuntimeError("目标进程未加载 %s" % name)


def _module_at(pid, base):
    """返回目标进程里基址等于 ``base`` 的模块名，找不到时返回空串。"""
    if not base:
        return ""
    try:
        rows = Native.guard_enumerate_modules(int(pid))
    except OSError:
        return ""
    for module, module_base in rows:
        if int(module_base) == int(base):
            return str(module)
    return ""


def is_32bit(pid):
    """返回目标进程是否为 32 位（WOW64）进程。"""
    return _is_wow64(pid)


def thread_ids(pid):
    """列出目标进程的全部线程号，供 ``QueueUserAPC`` 逐个投递。"""
    if not supported():
        return []
    return Native.guard_enumerate_threads(int(pid))


def _is_wow64(pid):
    """目标进程是否运行在 WOW64（32 位）下。"""
    return Native.guard_wow64(int(pid))


def export_rva(data, name):
    """从 PE 文件字节里查导出函数 RVA，供跨进程调用使用。"""
    return Native.guard_export_rva(bytes(data), str(name), mapped=False)


def export_rva_mapped(data, name):
    """从“已映射到内存”的 PE 映像里查导出 RVA。"""
    return Native.guard_export_rva(bytes(data), str(name), mapped=True)


def _kernel32_export_address(pid, name):
    """取目标进程中 kernel32 指定导出的绝对地址，兼容 32/64 位。"""
    base = _module_base(pid, "kernel32.dll")
    folder = "SysWOW64" if _is_wow64(pid) else "System32"
    windir = os.environ.get("SYSTEMROOT") or os.environ.get("WINDIR") or r"C:\Windows"
    path = Path(windir) / folder / "kernel32.dll"
    return base + export_rva(path.read_bytes(), name)


class RemoteProcess:
    """远程进程句柄包装；实际的进程打开、注入与导出调用都在 Rust 宿主。"""

    def __init__(self, pid, inject_mode=None):
        self.pid = int(pid)
        self.inject_mode = normalize_inject_mode(inject_mode)
        self.cancel_event = None
        self.timeout_ms = REMOTE_TIMEOUT_MS
        self.handle = Native.remote_process_open(
            self.pid, _MODE_CODES[self.inject_mode]
        )

    def close(self):
        """关闭进程句柄。"""
        handle, self.handle = getattr(self, "handle", None), None
        if handle:
            Native.remote_process_close(handle)

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.close()

    def _cancel_callable(self):
        cancel_event = self.cancel_event
        if cancel_event is None:
            return None
        return cancel_event.is_set

    def read_memory(self, address, size):
        """读取目标进程内存，失败时抛 ``OSError``。"""
        return Native.remote_process_read_memory(self.handle, int(address), int(size))

    def export_rva(self, module, name):
        """按目标进程里的真实模块取导出 RVA（不依赖磁盘文件版本）。"""
        return Native.remote_process_export_rva(self.handle, int(module), str(name))

    def load_library(self, dll_path):
        """在目标进程加载 DLL，返回模块基址。"""
        path = str(Path(dll_path).resolve())
        return Native.remote_process_load_library(
            self.handle,
            path,
            int(self.timeout_ms),
            self._cancel_callable(),
        )

    def call_export(self, module, dll_path, name):
        """按模块基址 + 导出 RVA 调用 DLL 导出函数。"""
        return Native.remote_process_call_export(
            self.handle,
            int(module),
            str(dll_path),
            str(name),
            int(self.timeout_ms),
            self._cancel_callable(),
        )

    def free_library(self, module):
        """让目标进程调用 ``FreeLibrary`` 释放指定模块。"""
        return bool(
            Native.remote_process_free_library(
                self.handle,
                int(module),
                int(self.timeout_ms),
                self._cancel_callable(),
            )
        )


class InvalidGuardTarget(RuntimeError):
    """目标进程不是极域主程序/助手进程，或同目录缺少 LibTDMaster.dll。"""


class HeartbeatChannel:
    """只读打开 DLL 创建的心跳共享内存，用来判断钩子是否还活着。"""

    def __init__(self, pid):
        if not supported():
            raise RuntimeError("课堂防护只支持 Windows")
        self.name = heartbeat_name(pid)
        self._handle = Native.guard_heartbeat_open(int(pid))

    def read(self):
        """返回 ``(counter, reserved)``；结构无效时返回 ``None``。"""
        if self._handle is None:
            return None
        result = Native.guard_heartbeat_read(self._handle)
        if result is None:
            runtime.debug("课堂防护", "心跳映射结构不匹配")
        return result

    def close(self):
        """释放视图与句柄；重复调用无副作用。"""
        handle, self._handle = self._handle, None
        if handle is not None:
            Native.guard_heartbeat_close(handle)


class StatusChannel:
    """只读打开 DLL 写的钩子安装位图与生效策略。"""

    def __init__(self, pid):
        if not supported():
            raise RuntimeError("课堂防护状态只支持 Windows")
        self.name = status_name(pid)
        self._handle = Native.guard_status_open(int(pid))

    def read(self):
        """返回钩子位图与策略；结构无效时返回 ``None``。"""
        if self._handle is None:
            return None
        words = Native.guard_status_read(self._handle)
        if words is None or len(words) < 9:
            return None
        (
            magic,
            version,
            hooked_low,
            hooked_high,
            failed_low,
            failed_high,
            flags,
            reserved,
            source,
        ) = words
        if magic != STATUS_MAGIC or version != STATUS_VERSION:
            runtime.debug(
                "课堂防护",
                "状态映射结构不匹配",
                "魔数：0x%X；版本：%d" % (magic, version),
            )
            return None
        return {
            "hooked": int(hooked_low) | (int(hooked_high) << 32),
            "failed": int(failed_low) | (int(failed_high) << 32),
            "flags": int(flags),
            "reserved": int(reserved),
            "source": int(source),
            "source_label": POLICY_SOURCE_LABELS.get(int(source), "未知"),
            "installed": not (int(reserved) & STATUS_RESIDUAL_FLAG),
        }

    def close(self):
        """释放视图与句柄；重复调用无副作用。"""
        handle, self._handle = self._handle, None
        if handle is not None:
            Native.guard_status_close(handle)


class GuardSession:
    """一次课堂防护注入的生命周期：策略共享内存 + DLL 加载/卸载。"""

    def __init__(self, pid, dll_path, inject_mode=None, role="student"):
        self.pid = int(pid)
        self.dll_path = str(dll_path)
        self.inject_mode = normalize_inject_mode(inject_mode)
        self.role = str(role or "student")
        self.channel = None
        self.remote = None
        self.process = None
        self.module = 0
        self.heartbeat = None
        self.status_channel = None
        self.inject_path = ""
        self.uninstall_confirmed = False

    def _loaded_module(self):
        """找进程里已有的本项目防护模块，避免重复加载第二个副本。"""
        owned_base = guard_module_base(self.pid)
        if owned_base:
            name = _module_at(self.pid, owned_base)
            if name:
                return name, owned_base
        own = Path(self.dll_path).name
        with contextlib.suppress(OSError, RuntimeError):
            base = _module_base(self.pid, own)
            if base:
                return own, base
        return None

    def _call_lifecycle(self, name):
        """调用安装/卸载导出，并临时放宽远程线程超时。"""
        process = self.process
        previous = getattr(process, "timeout_ms", REMOTE_TIMEOUT_MS)
        if process is not None:
            process.timeout_ms = LIFECYCLE_TIMEOUT_MS
        try:
            return process.call_export(self.module, self.dll_path, name)
        finally:
            if process is not None:
                process.timeout_ms = previous

    def attach(self, role="student"):
        """连接到已经注入的 Guard DLL，不重新加载模块。"""
        self.role = str(role or self.role or "student")
        self.process = RemoteProcess(self.pid, self.inject_mode)
        existing = self._loaded_module()
        if existing is None:
            self.process.close()
            self.process = None
            raise RuntimeError("目标进程中未加载课堂防护模块")
        self.module = existing[1]
        self.inject_path = "Attach:" + existing[0]
        with contextlib.suppress(OSError, RuntimeError):
            self.heartbeat = HeartbeatChannel(self.pid)
        with contextlib.suppress(OSError, RuntimeError):
            self.remote = RemoteCommandChannel(self.pid)
        with contextlib.suppress(OSError, RuntimeError):
            self.status_channel = StatusChannel(self.pid)
        if self.channel is None:
            with contextlib.suppress(OSError, RuntimeError):
                self.channel = PolicyChannel(self.pid)
        return self

    def _load_with_inject32(self):
        """32 位目标交给同位数注入器加载防护 DLL，失败时抛出带原因的错误。"""
        helper = resource_path("Native", INJECT32_HELPER_NAME)
        if not helper.is_file():
            raise RuntimeError("缺少 32 位注入器：%s" % helper)
        runtime.info("课堂防护", "使用 32 位注入器加载防护 DLL", "PID：%d" % self.pid)
        try:
            completed = subprocess.run(
                [str(helper), str(self.pid), str(self.dll_path)],
                creationflags=CREATE_NO_WINDOW,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=INJECT32_TIMEOUT_MS / 1000.0,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            raise RuntimeError("32 位注入器等待超时") from error
        except OSError as error:
            raise RuntimeError("无法启动 32 位注入器：%s" % error) from error
        if completed.returncode != 0:
            raise RuntimeError(
                "32 位注入器加载防护 DLL 失败：%s（退出码 %d）"
                % (_inject32_failure_reason(completed.returncode), completed.returncode)
            )
        try:
            return _module_base(self.pid, Path(self.dll_path).name)
        except (OSError, RuntimeError) as error:
            raise RuntimeError("32 位注入器已执行但目标中找不到防护模块") from error

    def _wait_for_student_ready(self, timeout=8.0):
        """等待真实学生端加载 ``LibTDMaster.dll`` 后再重试安装。"""
        if self.role != "student":
            return False
        deadline = time.monotonic() + timeout
        while True:
            try:
                if _module_base(self.pid, "LibTDMaster.dll"):
                    return True
            except (OSError, RuntimeError) as error:
                runtime.debug(
                    "课堂防护",
                    "等待 LibTDMaster.dll 加载时查询失败",
                    "PID：%d；原因：%s" % (self.pid, error),
                )
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.15)

    def _release_loaded_module(self, module, module_name):
        """注入后安装失败时释放刚加载的模块，避免在目标进程中留下残留。"""
        if not module or sys.platform != "win32":
            return
        name = str(module_name)
        if name.casefold().endswith("x86.dll"):
            helper = resource_path("Native", INJECT32_HELPER_NAME)
            if not helper.is_file():
                runtime.warning(
                    "课堂防护", "释放残留模块失败", "缺少 32 位注入器：%s" % helper
                )
                return
            try:
                subprocess.run(
                    [str(helper), "--unload", str(self.pid), name],
                    creationflags=CREATE_NO_WINDOW,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=20.0,
                    check=False,
                )
            except (OSError, subprocess.TimeoutExpired) as error:
                runtime.warning(
                    "课堂防护",
                    "释放 32 位残留模块失败",
                    "PID：%d；模块：%s；原因：%s" % (self.pid, name, error),
                )
            return
        try:
            process = RemoteProcess(self.pid, self.inject_mode)
            try:
                if not process.free_library(module):
                    runtime.warning(
                        "课堂防护",
                        "释放残留模块失败",
                        "PID：%d；模块：%s；基址：0x%X" % (self.pid, name, module),
                    )
            finally:
                process.close()
        except Exception as error:
            runtime.warning(
                "课堂防护",
                "释放残留模块异常",
                "PID：%d；模块：%s；原因：%s" % (self.pid, name, error),
            )

    def send_paths(self, main_exe=None, ini_path=None):
        """把主程序与 INI 路径送给注入端，DLL 据此读 INI 并写日志。"""
        if sys.platform != "win32":
            return False
        hwnd = _find_guard_window(1.5)
        if not hwnd:
            runtime.debug(
                "课堂防护", "发送路径信息失败", "PID：%d；未找到状态窗口" % self.pid
            )
            return False
        sent = False
        if main_exe:
            auth_main = _auth_executable_path(main_exe)
            sent = _send_guard_message(hwnd, "hk:path:%s" % auth_main) or sent
        if ini_path:
            sent = _send_guard_message(hwnd, "hk:inipath:%s" % ini_path) or sent
        return sent

    def status(self):
        """读一次钩子/策略状态；DLL 没建状态区时返回 ``None``。"""
        if self.status_channel is None:
            try:
                self.status_channel = StatusChannel(self.pid)
            except (OSError, RuntimeError) as error:
                runtime.debug(
                    "课堂防护",
                    "打开状态映射失败",
                    "PID：%d；原因：%s" % (self.pid, error),
                )
                return None
        return self.status_channel.read()

    def unlock_keyboard(self):
        """请注入端调用 LibTDMaster 解锁键盘；请求发出返回 ``True``。"""
        if sys.platform != "win32":
            return False
        hwnd = _find_guard_window(1.0)
        if not hwnd:
            runtime.debug(
                "课堂防护", "请求解锁键鼠失败", "PID：%d；未找到状态窗口" % self.pid
            )
            return False
        return _send_guard_message(hwnd, "ukt")

    def start(self, flags, extend=0, main_exe=None, ini_path=None):
        """创建策略、注入 DLL 并安装钩子；任一步失败都回滚。"""
        self.channel = PolicyChannel(self.pid)
        runtime.info(
            "课堂防护",
            "开始注入防护 DLL",
            "PID：%d；方式：%s；DLL：%s；策略位：%d；扩展位：%d"
            % (self.pid, self.inject_mode, Path(self.dll_path).name, flags, extend),
        )
        loaded_here = False
        loaded_name = Path(self.dll_path).name
        try:
            self.channel.update(flags, extend)
            try:
                self.remote = RemoteCommandChannel(self.pid)
            except (OSError, RuntimeError) as error:
                runtime.debug(
                    "课堂防护",
                    "打开远程命令通道失败",
                    "PID：%d；原因：%s" % (self.pid, error),
                )
            self.process = RemoteProcess(self.pid, self.inject_mode)
            self.inject_path = self.inject_mode
            existing = self._loaded_module()
            if existing is not None:
                self.module = existing[1]
                self.inject_path = "Attach:" + existing[0]
            else:
                if (
                    self.inject_mode == INJECT_AUTO
                    and loaded_name.casefold() == "guardx86.dll"
                ):
                    self.module = self._load_with_inject32()
                    self.inject_path = "Inject32"
                else:
                    self.module = self.process.load_library(self.dll_path)
                    if self.inject_mode == INJECT_AUTO:
                        self.inject_path = "RemoteThread"
                loaded_here = True
            result = self._call_lifecycle("JiyuGuardInstall")
            if (
                result == 0xFFFFFFFE
                and self.role == "student"
                and self._wait_for_student_ready()
            ):
                result = self._call_lifecycle("JiyuGuardInstall")
            if result != 1:
                if result == 0xFFFFFFFE:
                    raise InvalidGuardTarget(
                        "目标进程不是极域学生端（缺少 LibTDMaster.dll）"
                    )
                raise RuntimeError("课堂防护 DLL 安装钩子失败")
            try:
                self.heartbeat = HeartbeatChannel(self.pid)
            except (OSError, RuntimeError) as error:
                runtime.debug(
                    "课堂防护",
                    "打开心跳映射失败",
                    "PID：%d；原因：%s" % (self.pid, error),
                )
            try:
                self.status_channel = StatusChannel(self.pid)
            except (OSError, RuntimeError) as error:
                runtime.debug(
                    "课堂防护",
                    "打开状态映射失败",
                    "PID：%d；原因：%s" % (self.pid, error),
                )
            if main_exe or ini_path:
                self.send_paths(main_exe, ini_path)
                self.process.call_export(self.module, self.dll_path, "JiyuGuardRefresh")
        except Exception:
            module = self.module
            try:
                self.stop()
            finally:
                if loaded_here and module and self.uninstall_confirmed:
                    self._release_loaded_module(module, loaded_name)
                elif loaded_here and module:
                    runtime.warning(
                        "课堂防护",
                        "安装失败后未能确认撤除钩子，保留模块映射",
                        "PID：%d；模块基址：0x%X" % (self.pid, module),
                    )
            raise
        status = self.status()
        runtime.info(
            "课堂防护",
            "防护 DLL 已安装",
            "PID：%d；模块基址：0x%X；注入路径：%s；心跳：%s；钩子失败位：0x%X；策略来源：%s"
            % (
                self.pid,
                self.module,
                self.inject_path,
                "可用" if self.heartbeat else "不可用",
                status.get("failed", 0) if status else 0,
                status.get("source_label", "未知") if status else "未知",
            ),
        )
        return self

    def update(self, flags, extend=0):
        """更新策略位与扩展位，并让 DLL 立即重读。"""
        if not self.module:
            raise RuntimeError("课堂防护尚未启用")
        if self.process is None:
            self.process = RemoteProcess(self.pid, self.inject_mode)
        if self.channel is None:
            try:
                self.channel = PolicyChannel(self.pid)
            except OSError as error:
                raise RuntimeError("无法打开课堂防护策略区：%s" % error) from error
        if self.remote is None:
            try:
                self.remote = RemoteCommandChannel(self.pid)
            except (OSError, RuntimeError) as error:
                runtime.debug(
                    "课堂防护",
                    "打开远程命令通道失败",
                    "PID：%d；原因：%s" % (self.pid, error),
                )
        self.channel.update(flags, extend)
        self.process.call_export(self.module, self.dll_path, "JiyuGuardRefresh")
        runtime.debug(
            "课堂防护",
            "防护策略已更新",
            "PID：%d；策略位：%d；扩展位：%d" % (self.pid, flags, extend),
        )

    def heartbeat_state(self):
        """读一次心跳；DLL 没建心跳或结构不符时返回 ``None``。"""
        if self.heartbeat is None:
            return None
        return self.heartbeat.read()

    def _set_cancel_event(self, cancel_event):
        """把取消事件交给远程调用；None 表示不取消。"""
        if self.process is not None:
            self.process.cancel_event = cancel_event

    def boom(self, cancel_event=None):
        """让注入的 DLL 走失联自杀路径（模拟与桌面端失去联系）。"""
        self._set_cancel_event(cancel_event)
        if self.role == "helper":
            return False
        if cancel_event is not None and cancel_event.is_set():
            return False
        if self.process is None or not self.module:
            return False
        return bool(
            self.process.call_export(self.module, self.dll_path, "JiyuGuardBoom")
        )

    def force_stop(self, cancel_event=None):
        """强制停止：先让 DLL 自杀退出，再撤钩子并关闭本地句柄与共享内存。"""
        self._set_cancel_event(cancel_event)
        cancelled = cancel_event is not None and cancel_event.is_set()
        boomed = False
        if not cancelled and self.role != "helper":
            try:
                boomed = self.boom(cancel_event)
            except Exception as error:
                runtime.warning(
                    "课堂防护",
                    "爆破注入端异常",
                    "PID：%d；原因：%s" % (self.pid, error),
                )
        try:
            self.stop(cancel_event)
        except Exception as error:
            runtime.warning(
                "课堂防护", "强制停止防护异常", "PID：%d；原因：%s" % (self.pid, error)
            )
        return boomed

    def poll_remote(self):
        """返回待确认的远程命令列表。"""
        if self.remote is None:
            return []
        return self.remote.poll()

    def resolve_remote(self, index, allow, generation=None):
        """写回一条远程命令的允许/拒绝决定。"""
        if self.remote is None:
            return False
        return self.remote.resolve(index, allow, generation)

    def detach(self):
        """关闭本会话打开的句柄，但不卸载目标进程里的 DLL。"""
        if self.channel is not None:
            self.channel.close()
            self.channel = None
        if self.heartbeat is not None:
            self.heartbeat.close()
            self.heartbeat = None
        if self.status_channel is not None:
            self.status_channel.close()
            self.status_channel = None
        if self.remote is not None:
            self.remote.close()
            self.remote = None
        if self.process is not None:
            self.process.close()
            self.process = None
        self.module = 0
        runtime.info("课堂防护", "已释放防护会话（未卸载 DLL）", "PID：%d" % self.pid)

    def stop(self, cancel_event=None):
        """卸载钩子与共享内存；模块映射保留到目标进程退出，可重复调用。"""
        self._set_cancel_event(cancel_event)
        cancelled = cancel_event is not None and cancel_event.is_set()
        if self.heartbeat is not None:
            self.heartbeat.close()
            self.heartbeat = None
        if self.status_channel is not None:
            self.status_channel.close()
            self.status_channel = None
        if self.remote is not None:
            try:
                self.remote.deny_all()
            except Exception as error:
                runtime.debug(
                    "课堂防护",
                    "拒绝待确认远程命令失败",
                    "PID：%d；原因：%s" % (self.pid, error),
                )
        self.uninstall_confirmed = False
        uninstalled = False
        had_module = False
        if not cancelled and self.process is not None and self.module:
            had_module = True
            try:
                uninstalled = bool(self._call_lifecycle("JiyuGuardUninstall"))
            except Exception as error:
                runtime.warning(
                    "课堂防护",
                    "卸载防护钩子异常",
                    "PID：%d；原因：%s" % (self.pid, error),
                )
            self.uninstall_confirmed = uninstalled
            if not uninstalled:
                runtime.warning(
                    "课堂防护",
                    "注入端线程未能全部退出，保留 DLL",
                    "PID：%d" % self.pid,
                )
            else:
                runtime.debug(
                    "课堂防护",
                    "钩子已卸载，模块映射保留",
                    "PID：%d" % self.pid,
                )
            self.module = 0
        if self.process is not None:
            self.process.close()
            self.process = None
        if self.remote is not None:
            self.remote.close()
            self.remote = None
        if self.channel is not None:
            self.channel.close()
            self.channel = None
        if uninstalled:
            runtime.info("课堂防护", "防护已停止", "PID：%d" % self.pid)
        elif cancelled:
            runtime.info("课堂防护", "防护卸载请求已取消", "PID：%d" % self.pid)
        elif had_module:
            runtime.warning(
                "课堂防护", "防护未完全停止", "PID：%d；模块映射保留" % self.pid
            )
        else:
            runtime.debug("课堂防护", "防护会话已释放", "PID：%d" % self.pid)

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.stop()
