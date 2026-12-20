# SPDX-License-Identifier: MIT
"""JiyuGuard 可选内核驱动的用户态接口。

服务控制、注册表清理与设备 IOCTL 已交由 Rust 宿主实现；这里保留路径
约定、安装/卸载编排、权限提示与 Windows Driver Policy 查询。
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import struct
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from NeoJiYuTrainer.Shared.Logs import Runtime as runtime
from NeoJiYuTrainer.Shared.Paths import portable_data_dir
from NeoJiYuTrainer.Shared.Resources import resource_path
from NeoJiYuTrainer.System.Windows import Native
from NeoJiYuTrainer.System.Windows.Process.Privileges import is_admin
from NeoJiYuTrainer.System.Windows.Process.Process import (
    is_process_alive,
    process_creation_time,
)

DEVICE_PATH = r"\\.\JiyuGuard"
SERVICE_NAME = "JiyuGuardDriver"
# 与 IoCtl.h 的 JIYU_GUARD_DRIVER_VERSION 保持一致；KILL 请求从 v2 起携带
# 进程创建时间，防止 PID 复用时误杀。
DRIVER_PROTOCOL_VERSION = 2
FILE_DEVICE_UNKNOWN = 0x22
METHOD_BUFFERED = 0
FILE_ANY_ACCESS = 0
GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
FILE_SHARE_READ = 0x00000001
FILE_SHARE_WRITE = 0x00000002
OPEN_EXISTING = 3
ERROR_SERVICE_ALREADY_RUNNING = 1056
ERROR_SERVICE_DOES_NOT_EXIST = 1060
ERROR_SERVICE_MARKED_FOR_DELETE = 1072
SERVICE_KEY = rf"SYSTEM\CurrentControlSet\Services\{SERVICE_NAME}"
DRIVER_STORE_DIR = "Driver"
# Windows Driver Policy（26H2 起内置）的审核与强制策略 GUID。来源：
# Microsoft Support《The Windows Driver Policy》，用 CiTool -lp -json 查询。
DRIVER_POLICY_AUDIT = "784c4414-79f4-4c32-a6a5-f0fb42a51d0d"
DRIVER_POLICY_ENFORCE = "8f9cb695-5d48-48d6-a329-7202b44607e3"


def ctl_code(function: int) -> int:
    """按 Windows CTL_CODE 规则生成控制码。"""
    return (
        (FILE_DEVICE_UNKNOWN << 16)
        | (FILE_ANY_ACCESS << 14)
        | (function << 2)
        | METHOD_BUFFERED
    )


IOCTL_PROTECT = ctl_code(0x800)
IOCTL_UNPROTECT = ctl_code(0x801)
IOCTL_KILL = ctl_code(0x802)
IOCTL_STATUS = ctl_code(0x803)
IOCTL_CLEAR = ctl_code(0x804)


def legacy_service_key(service_name: str) -> str:
    """返回某个内核服务的 LEGACY 枚举注册表键路径。"""
    return rf"SYSTEM\CurrentControlSet\Enum\Root\LEGACY_{service_name.upper()}"


def _delete_registry_tree(current: str) -> None:
    """递归删除一个注册表键（含子键与全部值）。"""
    error = Native.delete_registry_tree(current)
    if error in (0, 2, 3):
        return
    raise OSError(error, "删除注册表键失败：%s" % current)


def force_delete_service_key(service_name: str) -> None:
    """递归删除指定服务的注册表键（含子键与全部值）。"""
    path = rf"SYSTEM\CurrentControlSet\Services\{service_name}"
    try:
        _delete_registry_tree(path)
    except OSError as error:
        raise OSError(f"清理驱动服务注册表失败：{error}") from error
    try:
        _delete_registry_tree(legacy_service_key(service_name))
    except OSError as error:
        runtime.debug("驱动", "删除 LEGACY 服务键失败", str(error))


@dataclass(frozen=True)
class DriverStatus:
    """驱动运行状态。"""

    version: int
    protected_count: int
    callback_active: bool
    monitor_active: bool = False


def default_driver_path() -> Path:
    """返回随程序分发的驱动文件路径。"""
    return resource_path("Native", "Driver", "JiYuGuardDriver.sys")


def installed_driver_dir() -> Path:
    """返回驱动安装副本的固定目录（EXE 同级 ``Data/Driver``）。"""
    return portable_data_dir() / DRIVER_STORE_DIR


def installed_driver_path(sys_path: Path | None = None) -> Path:
    """返回驱动安装副本的路径，文件名与随包文件保持一致。"""
    name = Path(sys_path).name if sys_path else "JiYuGuardDriver.sys"
    return installed_driver_dir() / name


def _same_file_path(left, right) -> bool:
    """判断两个路径是否指向同一个文件（Windows 下大小写不敏感）。"""
    return os.path.normcase(os.path.abspath(str(left))) == os.path.normcase(
        os.path.abspath(str(right))
    )


def available(sys_path: Path | None = None) -> bool:
    """判断当前平台与驱动文件是否可用。"""
    return sys.platform == "win32" and Path(sys_path or default_driver_path()).is_file()


def driver_ready() -> bool:
    """驱动服务是否已经安装并运行，可直接接收强杀 IOCTL。"""
    if not available():
        return False
    try:
        return DriverSession().service_state() == "running"
    except OSError as error:
        runtime.debug("驱动", "查询驱动服务状态失败", str(error))
        return False


def windows_driver_policy():
    """读取 Windows Driver Policy 的状态。

    Returns:
        str: ``enforced``、``audit``、``absent`` 或 ``unknown``；``unknown``
        表示查询命令不可用或输出无法解析。
    """
    if sys.platform != "win32":
        return "unknown"
    try:
        completed = subprocess.run(
            ["CiTool.exe", "-lp", "-json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError) as error:
        runtime.debug("驱动", "查询 Windows Driver Policy 失败", str(error))
        return "unknown"
    if completed.returncode != 0:
        runtime.debug(
            "驱动",
            "CiTool 查询策略返回非零",
            "退出码：%d；输出：%s"
            % (
                completed.returncode,
                (completed.stderr or completed.stdout or "").strip()[:200],
            ),
        )
        return "unknown"
    try:
        payload = json.loads((completed.stdout or "").lstrip("\ufeff"))
    except ValueError as error:
        runtime.debug("驱动", "解析 Windows Driver Policy 输出失败", str(error))
        return "unknown"
    policies = payload.get("Policies") if isinstance(payload, dict) else None
    if not isinstance(policies, list):
        return "unknown"
    states = {}
    for policy in policies:
        if not isinstance(policy, dict):
            continue
        identifier = str(policy.get("PolicyID", "")).strip("{}").lower()
        enforced = bool(policy.get("IsEnforced"))
        authorized = policy.get("IsAuthorized", True)
        states[identifier] = enforced and bool(authorized)
    if states.get(DRIVER_POLICY_ENFORCE):
        return "enforced"
    if states.get(DRIVER_POLICY_AUDIT):
        return "audit"
    return "absent"


def driver_policy_note():
    """返回驱动策略状态对应的中文提示，没有风险时返回空串。"""
    state = windows_driver_policy()
    if state == "enforced":
        return (
            "Windows 驱动策略处于强制模式：未通过 WHCP 签名的驱动会被阻止加载，"
            "自签名测试驱动需要关闭该策略或改用正式签名。"
        )
    if state == "audit":
        return (
            "Windows 驱动策略处于审核模式：自签名测试驱动暂时可用，"
            "系统满足 250 小时与 3 次重启后会转为强制模式。"
        )
    return ""


class DriverSession:
    """安装、打开并控制 JiyuGuard 驱动。"""

    def __init__(
        self, sys_path: Path | None = None, install_path: Path | None = None
    ) -> None:
        self.sys_path = Path(sys_path or default_driver_path())
        self.install_path = (
            Path(install_path)
            if install_path is not None
            else installed_driver_path(self.sys_path)
        )
        self.handle: int | None = None

    @staticmethod
    def _run_sc(*args: str) -> tuple[int, str]:
        code, output = Native.driver_service_command(*args)
        runtime.debug(
            "驱动",
            "执行驱动服务接口",
            "参数：%s；退出码：%d；输出：%s"
            % (" ".join(str(arg) for arg in args), code, output.strip()[:500]),
        )
        return code, output

    def service_state(self) -> str:
        """返回 stopped/running/absent 之一。"""
        code, output = self._run_sc("query", SERVICE_NAME)
        if code != 0:
            if str(ERROR_SERVICE_DOES_NOT_EXIST) not in output and "1060" not in output:
                runtime.debug(
                    "驱动",
                    "查询驱动服务状态返回非零，按未安装处理",
                    "退出码：%d；输出：%s" % (code, output.strip()[:200]),
                )
            return "absent"
        text = output.upper()
        # 宿主对 STOP_PENDING/START_PENDING 返回 “STATE : N NOT_RUNNING”，
        # 不能只搜索 RUNNING 子串，否则停止中会被误判成运行中。
        if "STATE : 4" in text or ("RUNNING" in text and "NOT_RUNNING" not in text):
            return "running"
        return "stopped"

    @staticmethod
    def _force_delete_service_key() -> None:
        """递归删除服务注册表键，用于清理被标记删除的残留服务。"""
        force_delete_service_key(SERVICE_NAME)

    def _create_service(self, image_path: Path) -> None:
        """创建内核服务；遇到「标记删除」残留时清理后重试一次。"""
        # 宿主通过 CreateServiceW 直接创建服务，路径不能带引号；引号会被原样
        # 写进 ImagePath，StartService 会报 123（文件名语法不正确）。
        args = (
            "create",
            SERVICE_NAME,
            "binPath=",
            str(image_path),
            "type=",
            "kernel",
            "start=",
            "demand",
        )
        code, output = self._run_sc(*args)
        if code == 0:
            return
        if str(ERROR_SERVICE_MARKED_FOR_DELETE) in output:
            self._force_delete_service_key()
            code, output = self._run_sc(*args)
            if code == 0:
                return
        if str(1073) in output:
            return
        raise OSError(f"创建驱动服务失败：{output.strip()}")

    def _ensure_driver_file(self) -> Path:
        """把随包 SYS 复制到 ``Data/Driver`` 的固定位置，返回该路径。"""
        if not self.sys_path.is_file():
            raise OSError(f"驱动文件不存在：{self.sys_path}")
        target = self.install_path
        if _same_file_path(self.sys_path, target):
            return target
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            unchanged = (
                target.is_file()
                and target.stat().st_size == self.sys_path.stat().st_size
                and target.read_bytes() == self.sys_path.read_bytes()
            )
        except OSError as error:
            runtime.debug(
                "驱动",
                "比较驱动安装副本失败，将重新复制",
                "目标：%s；原因：%s" % (target, error),
            )
            unchanged = False
        if not unchanged:
            runtime.info(
                "驱动",
                "复制驱动到安装副本",
                "来源：%s；目标：%s" % (self.sys_path, target),
            )
            shutil.copyfile(self.sys_path, target)
        return target

    def _remove_driver_file(self) -> None:
        """删除安装副本；文件被占用或目录不空时只记日志。"""
        try:
            self.install_path.unlink()
        except FileNotFoundError:
            pass
        except OSError as error:
            runtime.warning(
                "驱动",
                "删除驱动安装副本失败",
                "文件：%s；原因：%s" % (self.install_path, error),
            )
            return
        with contextlib.suppress(OSError):
            self.install_path.parent.rmdir()

    def _service_image_path(self) -> str | None:
        """读取服务注册表里的 ImagePath，读不到时返回 None。"""
        try:
            value = Native.driver_image_path(SERVICE_NAME)
        except OSError as error:
            runtime.debug("驱动", "读取服务 ImagePath 失败", str(error))
            return None
        if value is None:
            runtime.debug("驱动", "读取服务 ImagePath 失败", "服务键不存在或无权读取")
            return None
        text = str(value).strip()
        if text.startswith('"') and text.endswith('"'):
            text = text[1:-1]
        return os.path.expandvars(text)

    def _stop_service(self) -> None:
        """停止服务；服务不存在或已停止时静默继续。"""
        code, output = self._run_sc("stop", SERVICE_NAME)
        if code != 0 and not any(
            str(value) in output for value in (ERROR_SERVICE_DOES_NOT_EXIST, 1062)
        ):
            runtime.warning("驱动", "停止驱动服务失败", output.strip())

    def _delete_service(self) -> None:
        """删除服务；服务不存在或已被标记删除时静默继续。"""
        code, output = self._run_sc("delete", SERVICE_NAME)
        if code != 0 and str(ERROR_SERVICE_DOES_NOT_EXIST) not in output:
            runtime.warning("驱动", "删除驱动服务失败", output.strip())

    def _driver_file_differs(self) -> bool:
        """安装副本与随包 SYS 内容是否不同（副本不存在视为不同）。"""
        try:
            return (
                not self.install_path.is_file()
                or self.install_path.stat().st_size != self.sys_path.stat().st_size
                or self.install_path.read_bytes() != self.sys_path.read_bytes()
            )
        except OSError:
            return True

    def install(self) -> None:
        """安装并启动内核服务。"""
        if not is_admin():
            message = "需要管理员权限才能安装驱动，请右键以管理员身份运行本程序后重试"
            runtime.warning("驱动", "驱动服务未安装", message)
            raise OSError(message)
        state = self.service_state()
        current = self._service_image_path() if state != "absent" else None
        stale_path = current is not None and not _same_file_path(
            current, self.install_path
        )
        changed = self._driver_file_differs()
        if state != "absent" and (stale_path or (changed and state == "running")):
            runtime.info(
                "驱动",
                "驱动文件或服务路径已变化，重建服务",
                "旧路径：%s" % current,
            )
            self._stop_service()
            self._delete_service()
            self._force_delete_service_key()
            state = "absent"
        target = self._ensure_driver_file()
        runtime.info("驱动", "安装并启动驱动服务", "文件：%s" % target)
        if state == "absent":
            self._create_service(target)
        code, output = self._run_sc("start", SERVICE_NAME)
        if code != 0 and str(ERROR_SERVICE_ALREADY_RUNNING) not in output:
            note = driver_policy_note()
            message = "启动驱动服务失败：%s" % output.strip()
            if not is_admin():
                message += "；需要管理员权限，请右键以管理员身份运行本程序后重试"
            if note:
                message += "（%s）" % note
            runtime.error("驱动", "驱动服务启动失败", message)
            raise OSError(message)
        runtime.info("驱动", "驱动服务已启动")

    def uninstall(self) -> None:
        """停止并删除内核服务，最后删除 ``Data/Driver`` 下的安装副本。"""
        runtime.info("驱动", "停止并卸载驱动服务")
        self._stop_service()
        code, output = self._run_sc("delete", SERVICE_NAME)
        if code != 0 and str(ERROR_SERVICE_DOES_NOT_EXIST) not in output:
            if str(ERROR_SERVICE_MARKED_FOR_DELETE) in output:
                self._force_delete_service_key()
                self._remove_driver_file()
                return
            raise OSError(f"删除驱动服务失败：{output.strip()}")
        self._force_delete_service_key()
        self._remove_driver_file()
        runtime.info("驱动", "驱动服务已卸载")

    def _open(self) -> int:
        return int(Native.driver_open())

    def open(self) -> None:
        """打开设备句柄。"""
        if self.handle is None:
            self.handle = self._open()

    def close(self) -> None:
        """关闭设备句柄。"""
        if self.handle is not None:
            handle, self.handle = self.handle, None
            Native.driver_close(handle)

    def _ioctl(self, code: int, payload: bytes, out_size: int = 0) -> bytes:
        if self.handle is None:
            self.open()
        return Native.driver_ioctl(self.handle, code, payload, out_size)

    def protect(self, pid: int) -> None:
        """保护指定进程，阻止其它进程结束它。"""
        self._ioctl(IOCTL_PROTECT, struct.pack("<I", int(pid)))

    def unprotect(self, pid: int) -> None:
        """移除进程保护。"""
        self._ioctl(IOCTL_UNPROTECT, struct.pack("<I", int(pid)))

    def kill(self, pid: int, exit_code: int = 1, creation: int | None = None) -> None:
        """从内核直接结束指定进程。"""
        self._ioctl(
            IOCTL_KILL,
            struct.pack("<IIQ", int(pid), int(exit_code), int(creation or 0)),
        )

    def status(self) -> DriverStatus:
        """读取驱动状态；协议版本不一致时提示重新安装驱动。"""
        data = self._ioctl(IOCTL_STATUS, b"", 16)
        version, count, active, flags = struct.unpack("<IIII", data)
        if version != DRIVER_PROTOCOL_VERSION:
            raise OSError(
                "驱动协议版本不匹配：驱动 %d，程序需要 %d；请停止并重新安装驱动"
                % (version, DRIVER_PROTOCOL_VERSION)
            )
        return DriverStatus(version, count, bool(active), bool(flags & 1))

    def clear(self) -> None:
        """移除本进程的保护（驱动只允许调用者清理自己的表项）。"""
        self._ioctl(IOCTL_CLEAR, b"")


def kernel_kill(pid: int, exit_code: int = 1, creation: int | None = None) -> bool:
    """通过已加载的 JiyuGuard 驱动结束进程。"""
    if creation is None:
        creation = process_creation_time(pid)
    if creation is None:
        if not is_process_alive(pid):
            return True
        runtime.warning(
            "驱动",
            "无法读取进程创建时间，拒绝内核强杀",
            "PID：%s" % pid,
        )
        return False
    session = DriverSession()
    try:
        session.open()
        session.kill(int(pid), int(exit_code), creation)
    except OSError as error:
        gone = not is_process_alive(pid, creation)
        runtime.debug(
            "驱动",
            "内核强杀请求失败",
            "PID：%s；已退出：%s；原因：%s" % (pid, gone, error),
        )
        return gone
    finally:
        session.close()
    deadline = time.monotonic() + 1.0
    while is_process_alive(pid, creation):
        if time.monotonic() >= deadline:
            runtime.warning("驱动", "内核强杀请求已发出但进程仍在运行", "PID：%s" % pid)
            return False
        time.sleep(0.05)
    runtime.debug("驱动", "内核强杀确认进程已退出", "PID：%s" % pid)
    return True
