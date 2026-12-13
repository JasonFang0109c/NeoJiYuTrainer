"""学生端启动时自动加载防护：把 GuardX86.dll 安装为极域的 LibTDAjust.dll。

对应上游 JiYuTrainerHooks 的“替换桩”机制：极域学生端启动时会加载自己目录
下的 LibTDAjust.dll，本项目把 GuardX86.dll 复制成该文件、把原组件改名为
LibTDAjust.dll.bak.dll，学生端下次启动就带着防护起来，不依赖桌面端先运行。
写入发生在极域安装目录，属于仓库外的改动，所以默认关闭、按需启用，并提供
完整的卸载恢复与哈希校验。
"""

from __future__ import annotations

import configparser
import hashlib
import struct
import sys
from contextlib import suppress
from pathlib import Path

from NeoJiYuTrainer.Features.Settings.Data import STARTUP_HOOK_SETTINGS_KEY
from NeoJiYuTrainer.Features.Settings.Service import (
    advanced_options,
    portable_settings,
    save_advanced_option,
)
from NeoJiYuTrainer.Features.Student.Service import find_student_processes
from NeoJiYuTrainer.Shared.Logs import Runtime as runtime
from NeoJiYuTrainer.Shared.Resources import resource_path

STUB_NAME = "LibTDAjust.dll"
BACKUP_NAME = "LibTDAjust.dll.bak.dll"
SIDECAR_NAME = "NeoJiYuTrainerGuard.ini"
SIDECAR_SECTION = "Guard"
GUARD_DLL_NAME = "GuardX86.dll"
PE_MACHINE_X86 = 0x14C


def _sha256(path):
    """返回文件的 SHA-256 十六进制摘要；读不到时返回空串。"""
    try:
        digest = hashlib.sha256()
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return ""


def _guard_dll():
    """返回随包的 32 位课堂防护 DLL。"""
    return resource_path("Native", GUARD_DLL_NAME)


def _pe_machine(path):
    """读取 PE 文件的 Machine 字段；不是有效 PE 时返回 0。"""
    try:
        with open(path, "rb") as handle:
            header = handle.read(0x40)
    except OSError:
        return 0
    if len(header) < 0x40 or header[:2] != b"MZ":
        return 0
    offset = struct.unpack_from("<I", header, 0x3C)[0]
    try:
        with open(path, "rb") as handle:
            handle.seek(offset)
            signature = handle.read(6)
    except OSError:
        return 0
    if len(signature) < 6 or signature[:4] != b"PE\0\0":
        return 0
    return struct.unpack_from("<H", signature, 4)[0]


def _student_executable(data_dir=None, student_exe=None):
    """定位要安装到的学生端 EXE；优先使用调用方给出的路径。"""
    if student_exe:
        return Path(student_exe)
    from NeoJiYuTrainer.Features.Student.Service import student_status

    status = student_status()
    path = status.get("exe_path") or status.get("saved_path") or ""
    return Path(path) if path else None


def _read_sidecar(path):
    """读取侧车 INI；文件不存在或格式错误时返回空字典。"""
    try:
        text = path.read_text(encoding="utf-16")
    except OSError, UnicodeError:
        return {}
    parser = configparser.ConfigParser()
    # 保留键名大小写，便于和 DLL 的 GetPrivateProfileStringW 对照。
    parser.optionxform = str
    try:
        parser.read_string(text)
    except configparser.Error:
        return {}
    if not parser.has_section(SIDECAR_SECTION):
        return {}
    return dict(parser.items(SIDECAR_SECTION))


def _write_sidecar(path, ini_path, main_exe, installed_hash):
    """写入 DLL 与卸载器共用的侧车 INI。"""
    parser = configparser.ConfigParser()
    parser.optionxform = str
    parser[SIDECAR_SECTION] = {
        "IniPath": str(ini_path),
        "MainExe": str(main_exe),
        "InstalledHash": str(installed_hash),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-16") as handle:
        parser.write(handle)


def _running_students():
    """返回正在运行的学生端进程；查询失败按“没有运行”处理。"""
    try:
        return find_student_processes()
    except OSError, RuntimeError:
        return []


def _directory_state(directory):
    """汇总目录内桩文件、备份与侧车的状态。"""
    stub = directory / STUB_NAME
    backup = directory / BACKUP_NAME
    sidecar = directory / SIDECAR_NAME
    source_hash = _sha256(_guard_dll())
    return {
        "stub": stub,
        "backup": backup,
        "sidecar": sidecar,
        "source_hash": source_hash,
        "stub_hash": _sha256(stub) if stub.exists() else "",
        "backup_hash": _sha256(backup) if backup.exists() else "",
        "installed": bool(source_hash)
        and stub.exists()
        and _sha256(stub) == source_hash,
    }


def status(data_dir=None, student_exe=None):
    """返回自加载通道的当前状态。

    Returns:
        dict: ``ok``、``installed``、``student_dir``、``message`` 等字段。
    """
    exe = _student_executable(data_dir, student_exe)
    if exe is None:
        return {"ok": False, "installed": False, "message": "没有找到学生端程序"}
    state = _directory_state(exe.parent)
    return {
        "ok": True,
        "installed": state["installed"],
        "student_dir": str(exe.parent),
        "stub": str(state["stub"]),
        "backup": str(state["backup"]) if state["backup"].exists() else "",
        "message": "",
    }


def install(data_dir=None, student_exe=None, check_running=True):
    """把 GuardX86.dll 安装成学生端的 LibTDAjust.dll。

    Args:
        data_dir: 数据目录，用于读写高级配置与侧车里的 INI 路径。
        student_exe: 直接指定学生端 EXE，测试与手工指定时使用。
        check_running: 为真时拒绝在极域运行期间替换文件（文件被占用）。

    Returns:
        dict: ``ok`` 是否成功、``message`` 给界面显示的说明。
    """
    if check_running and _running_students():
        return {"ok": False, "message": "请先结束极域学生端，再启用启动时自动加载"}
    exe = _student_executable(data_dir, student_exe)
    if exe is None or not exe.is_file():
        return {"ok": False, "message": "没有找到学生端程序，先启动或指定学生端路径"}
    if _pe_machine(exe) != PE_MACHINE_X86:
        return {"ok": False, "message": "启动时自动加载目前只支持 32 位学生端"}
    source = _guard_dll()
    source_hash = _sha256(source)
    if not source.is_file() or not source_hash:
        return {"ok": False, "message": "缺少课堂防护 DLL：%s" % source}

    directory = exe.parent
    state = _directory_state(directory)
    stub = state["stub"]
    backup = state["backup"]
    sidecar = state["sidecar"]
    if stub.exists() and state["stub_hash"] != source_hash:
        if backup.exists() and state["stub_hash"] != state["backup_hash"]:
            return {
                "ok": False,
                "message": "极域目录里的 LibTDAjust.dll 已被其他程序修改，未覆盖",
            }
        if not backup.exists():
            try:
                stub.rename(backup)
            except OSError as error:
                return {"ok": False, "message": "备份原组件失败：%s" % error}
    try:
        directory.mkdir(parents=True, exist_ok=True)
        with open(source, "rb") as reader, open(stub, "wb") as writer:
            writer.write(reader.read())
    except OSError as error:
        return {"ok": False, "message": "写入极域目录失败：%s" % error}
    if _sha256(stub) != source_hash:
        return {"ok": False, "message": "写入后的 DLL 校验失败，请重试"}
    ini_path = portable_settings(data_dir).file_name()
    try:
        _write_sidecar(sidecar, ini_path, sys.executable, source_hash)
    except OSError as error:
        return {"ok": False, "message": "写入侧车配置失败：%s" % error}
    runtime.info(
        "课堂助手",
        "已启用学生端启动时自动加载防护",
        "学生端目录：%s；备份：%s" % (directory, backup if backup.exists() else "无"),
    )
    return {
        "ok": True,
        "message": "已安装到 %s，学生端下次启动时自动加载" % stub,
    }


def restore(data_dir=None, student_exe=None):
    """恢复极域原始的 LibTDAjust.dll 并删除侧车配置。

    Returns:
        dict: ``ok`` 是否成功、``message`` 说明。
    """
    exe = _student_executable(data_dir, student_exe)
    if exe is None:
        return {"ok": False, "message": "没有找到学生端程序"}
    state = _directory_state(exe.parent)
    stub = state["stub"]
    backup = state["backup"]
    sidecar = state["sidecar"]
    if stub.exists():
        if state["stub_hash"] != state["source_hash"]:
            return {
                "ok": False,
                "message": "极域目录里的 LibTDAjust.dll 不是本项目安装的，未删除",
            }
        try:
            stub.unlink()
        except OSError as error:
            return {"ok": False, "message": "删除桩文件失败：%s" % error}
    if backup.exists():
        try:
            backup.rename(stub)
        except OSError as error:
            return {"ok": False, "message": "恢复原组件失败：%s" % error}
    if sidecar.exists():
        with suppress(OSError):
            sidecar.unlink()
    runtime.info("课堂助手", "已关闭学生端启动时自动加载防护", "目录：%s" % exe.parent)
    return {"ok": True, "message": "已恢复极域原始组件"}


def set_enabled(enabled, data_dir=None, student_exe=None, check_running=True):
    """启用或关闭自加载通道，并同步保存 ``StartupHook`` 设置。

    Returns:
        dict: ``ok``、``message`` 与 ``enabled``（保存后的状态）。
    """
    if enabled:
        result = install(data_dir, student_exe, check_running)
        if not result["ok"]:
            return result
        save_advanced_option(STARTUP_HOOK_SETTINGS_KEY, True, data_dir)
        return {"ok": True, "message": result["message"], "enabled": True}
    result = restore(data_dir, student_exe)
    if not result["ok"]:
        return result
    save_advanced_option(STARTUP_HOOK_SETTINGS_KEY, False, data_dir)
    return {"ok": True, "message": result["message"], "enabled": False}


def ensure(data_dir=None):
    """程序启动时按设置修复/恢复自加载通道；失败只写日志，不阻断启动。"""
    try:
        enabled = bool(advanced_options(data_dir).get("startup_hook"))
        state = status(data_dir)
        if not state.get("ok"):
            # 没启用时找不到学生端属于正常情况，不要每次启动都写警告。
            if enabled:
                return state
            return {"ok": True, "message": "无需调整", "installed": False}
        if enabled and not state["installed"]:
            result = install(data_dir)
            if not result["ok"]:
                runtime.warning(
                    "课堂助手", "启动时自动加载防护修复失败", result["message"]
                )
            return result
        if not enabled and state["installed"]:
            result = restore(data_dir)
            if not result["ok"]:
                runtime.warning(
                    "课堂助手", "启动时自动加载防护恢复失败", result["message"]
                )
            return result
        return {"ok": True, "message": "无需调整", "installed": state["installed"]}
    except Exception as error:
        runtime.warning("课堂助手", "检查启动时自动加载防护失败", str(error))
        return {"ok": False, "message": str(error)}
