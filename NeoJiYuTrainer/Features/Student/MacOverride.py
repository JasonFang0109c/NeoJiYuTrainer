# SPDX-License-Identifier: MIT
"""通过极域 VMTDMAC 覆盖项动态上报当前物理网卡 MAC。

极域旧版学生端会按 ``GetAdaptersInfo`` 枚举顺序选择第一块以太网/无线网卡的
MAC。Windows To Go 换电脑或本机装有 Hyper-V 虚拟网卡时，枚举到的可能不是实际
联网的物理网卡。极域支持从注册表读取 ``RegKeyVMTDMAC`` / ``RegValueVMTDMAC``
指定的 MAC 覆盖项；这里把覆盖项指向 ``HKLM\\SOFTWARE\\NeoJiYuMac``，并注册
开机 SYSTEM 计划任务，每次启动时把当前活动物理网卡的 MAC 写进去。

启用后修改的内容：

- 当前极域目录 ``TDUninst.dat`` 的 ``[Common]`` 段增加两行 VMTDMAC 覆盖键；
- ``HKLM\\SOFTWARE\\WOW6432Node\\NeoJiYuMac\\Mac``（32 位视图）保存当前 MAC；
- ``C:\\ProgramData\\NeoJiYuTrainer\\MacOverride\\Update-Mac.ps1`` 为开机更新脚本；
- 计划任务 ``NeoJiYuTrainer-MacOverride`` 在每次开机时以 SYSTEM 运行该脚本。

这些操作需要管理员权限；关闭时按记录恢复 ``TDUninst.dat`` 并删除任务、脚本和
注册表项。
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
from pathlib import Path

try:
    import winreg
except ImportError:  # pragma: no cover - 非 Windows 环境没有注册表
    winreg = None

from NeoJiYuTrainer.Features.Student.Service import find_student_executable
from NeoJiYuTrainer.System.Windows.Process.Command import run_windows_command
from NeoJiYuTrainer.System.Windows.Process.Privileges import is_admin

TASK_NAME = "NeoJiYuTrainer-MacOverride"
TDUNINST_NAME = "TDUninst.dat"
SCRIPT_NAME = "Update-Mac.ps1"
STATE_NAME = "state.json"
STATUS_NAME = "last.txt"

# 极域 TDUninst.dat 里的覆盖键；RegKeyVMTDMAC 必须以 hkey_local_machine 开头。
TD_OVERRIDE_KEY = "RegKeyVMTDMAC"
TD_OVERRIDE_VALUE = "RegValueVMTDMAC"
TD_REG_KEY_VALUE = "hkey_local_machine\\SOFTWARE\\NeoJiYuMac"
TD_REG_VALUE_NAME = "Mac"

# 32 位极域学生会从 WOW6432Node 读取，脚本和 Python 都按 32 位视图访问。
REGISTRY_SUBKEY = "SOFTWARE\\NeoJiYuMac"

PROGRAM_DATA_ROOT = (
    Path(os.environ.get("PROGRAMDATA") or r"C:\ProgramData")
    / "NeoJiYuTrainer"
    / "MacOverride"
)

# 只使用 ASCII 字符，避免 Windows PowerShell 5.1 按 ANSI 读取 UTF-8 脚本时乱码。
UPDATE_MAC_SCRIPT = r"""param([int]$WaitSeconds = 60)

$ErrorActionPreference = 'Stop'
$regKey = 'HKLM:\SOFTWARE\WOW6432Node\NeoJiYuMac'
$statusDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$statusFile = Join-Path $statusDir 'last.txt'

function Write-Status {
    param([string]$Mac, [string]$Adapter)
    try {
        $info = @{ mac = $Mac; adapter = $Adapter; time = (Get-Date).ToString('s') }
        $info | ConvertTo-Json -Compress | Set-Content -LiteralPath $statusFile -Encoding UTF8
    } catch {
    }
}

$deadline = (Get-Date).AddSeconds([Math]::Max(1, $WaitSeconds))
$adapter = $null
while ((Get-Date) -lt $deadline) {
    $physical = @(Get-NetAdapter -Physical -ErrorAction SilentlyContinue |
        Where-Object { $_.Status -eq 'Up' -and $_.MacAddress })
    if ($physical.Count -gt 0) {
        $physicalIndexes = @($physical | ForEach-Object { $_.InterfaceIndex })
        $route = Get-NetRoute -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue |
            Where-Object { $physicalIndexes -contains $_.InterfaceIndex } |
            Sort-Object { $_.RouteMetric + $_.InterfaceMetric } |
            Select-Object -First 1
        if ($route) {
            $adapter = $physical |
                Where-Object { $_.InterfaceIndex -eq $route.InterfaceIndex } |
                Select-Object -First 1
        }
        if (-not $adapter) {
            $adapter = $physical | Where-Object { $_.MediaType -eq '802.3' } | Select-Object -First 1
        }
        if (-not $adapter) {
            $adapter = $physical | Select-Object -First 1
        }
        if ($adapter) { break }
    }
    Start-Sleep -Milliseconds 500
}

if (-not $adapter) {
    Write-Status '' ''
    exit 1
}

$mac = ($adapter.MacAddress -replace '[-:]', '').ToUpperInvariant()
if ($mac -notmatch '^[0-9A-F]{12}$') {
    Write-Status '' ''
    exit 2
}

New-Item -Path $regKey -Force | Out-Null
New-ItemProperty -Path $regKey -Name 'Mac' -Value $mac -PropertyType String -Force | Out-Null
Write-Status $mac ($adapter.Name + ' / ' + $adapter.InterfaceDescription)
exit 0
"""


def _quote_command(command):
    """把命令输出压成一行可读错误信息。"""
    text = (command or "").strip()
    return text.splitlines()[-1] if text else "未知错误"


def _work_dir():
    """返回功能使用的 ProgramData 工作目录。"""
    return Path(PROGRAM_DATA_ROOT)


def _state_path():
    return _work_dir() / STATE_NAME


def _script_path():
    return _work_dir() / SCRIPT_NAME


def _status_path():
    return _work_dir() / STATUS_NAME


def _format_mac(raw):
    """把 12 位十六进制 MAC 格式化为 XX-XX-XX-XX-XX-XX。"""
    text = str(raw or "").strip().upper()
    if len(text) != 12 or any(ch not in "0123456789ABCDEF" for ch in text):
        return ""
    return "-".join(text[index : index + 2] for index in range(0, 12, 2))


def _normalize_mac(raw):
    """把 XX:XX / XX-XX / 12 位十六进制 MAC 归一成 12 位大写字符串。"""
    text = str(raw or "").strip().replace("-", "").replace(":", "").upper()
    if len(text) != 12 or any(ch not in "0123456789ABCDEF" for ch in text):
        return ""
    return text


def _read_registry_mac():
    """读取 32 位视图下保存的 MAC；键或值不存在时返回空字符串。"""
    if winreg is None:
        return ""
    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            REGISTRY_SUBKEY,
            0,
            winreg.KEY_READ | winreg.KEY_WOW64_32KEY,
        ) as key:
            value, _kind = winreg.QueryValueEx(key, TD_REG_VALUE_NAME)
    except OSError:
        return ""
    return _normalize_mac(value)


def _delete_registry_mac():
    """删除 32 位视图下的 MAC 值和对应的空键。"""
    if winreg is None:
        return
    with (
        contextlib.suppress(OSError),
        winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            REGISTRY_SUBKEY,
            0,
            winreg.KEY_SET_VALUE | winreg.KEY_WOW64_32KEY,
        ) as key,
    ):
        winreg.DeleteValue(key, TD_REG_VALUE_NAME)
    try:
        winreg.DeleteKeyEx(
            winreg.HKEY_LOCAL_MACHINE,
            REGISTRY_SUBKEY,
            winreg.KEY_WOW64_32KEY,
            0,
        )
    except AttributeError, OSError:
        with contextlib.suppress(OSError):
            winreg.DeleteKey(winreg.HKEY_LOCAL_MACHINE, REGISTRY_SUBKEY)


def _read_file_text(path, encoding):
    """按指定编码读取文件，失败时抛出 RuntimeError。"""
    try:
        return Path(path).read_bytes().decode(encoding)
    except (OSError, UnicodeError) as error:
        raise RuntimeError("读取 %s 失败：%s" % (Path(path).name, error)) from error


def _read_tduninst(path):
    """读取 UTF-16 的 TDUninst.dat 文本。"""
    return _read_file_text(path, "utf-16")


def _write_tduninst(path, text):
    """把 TDUninst.dat 按 UTF-16（带 BOM）写回。"""
    Path(path).write_bytes(text.encode("utf-16"))


def _common_bounds(lines):
    """返回 ``[Common]`` 在行列表里的起止位置，找不到时返回 ``(None, None)``。"""
    start = None
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            if start is not None:
                return start, index
            if stripped[1:-1].strip().casefold() == "common":
                start = index
    if start is None:
        return None, None
    return start, len(lines)


def _key_value(line):
    """解析 INI 单行键值，不是 ``key=value`` 时返回 ``(None, None)``。"""
    content = line.rstrip("\r\n")
    if "=" not in content:
        return None, None
    key, value = content.split("=", 1)
    return key.strip(), value.strip()


def _read_override_values(text):
    """读取 ``[Common]`` 里的两个 VMTDMAC 覆盖值，缺失项返回 None。"""
    lines = text.splitlines(keepends=True)
    start, end = _common_bounds(lines)
    if start is None:
        return None, None
    wanted = {
        TD_OVERRIDE_KEY.casefold(): "key",
        TD_OVERRIDE_VALUE.casefold(): "value",
    }
    found = {"key": None, "value": None}
    for line in lines[start + 1 : end]:
        key, value = _key_value(line)
        if key is None:
            continue
        slot = wanted.get(key.casefold())
        if slot is not None:
            found[slot] = value
    return found["key"], found["value"]


def _has_our_override(text):
    """判断 TDUninst.dat 是否已经包含本功能的覆盖配置。"""
    reg_key, reg_value = _read_override_values(text)
    return reg_key == TD_REG_KEY_VALUE and reg_value == TD_REG_VALUE_NAME


def _has_foreign_override(text):
    """判断是否已有其他 VMTDMAC 配置，避免覆盖用户自定义设置。"""
    reg_key, reg_value = _read_override_values(text)
    if reg_key is None and reg_value is None:
        return False
    return not (reg_key == TD_REG_KEY_VALUE and reg_value == TD_REG_VALUE_NAME)


def _set_common_values(text, values):
    """在 ``[Common]`` 段设置指定键值，保留其他内容与换行风格。

    Args:
        text: TDUninst.dat 原文。
        values: ``{键名: 值或 None}``；值为 None 表示删除该键。

    Returns:
        str: 修改后的文本。

    Raises:
        RuntimeError: 文件缺少 ``[Common]`` 段。
    """
    lines = text.splitlines(keepends=True)
    start, end = _common_bounds(lines)
    if start is None:
        raise RuntimeError("极域配置文件缺少 [Common] 段")
    eol = "\r\n" if "\r\n" in text else "\n"
    wanted = {key.casefold(): (key, value) for key, value in values.items()}
    seen = set()
    kept = []
    for index, line in enumerate(lines):
        if start < index < end:
            key, _old = _key_value(line)
            name = key.casefold() if key is not None else None
            if name in wanted:
                if name in seen:
                    continue
                seen.add(name)
                original_key, value = wanted[name]
                if value is None:
                    continue
                ending = line[len(line.rstrip("\r\n")) :] or eol
                kept.append("%s=%s%s" % (original_key, value, ending))
                continue
        kept.append(line)
    # 缺失项插在 [Common] 标题行之后，保持原有其他行顺序。
    header_index = None
    for index, line in enumerate(kept):
        stripped = line.strip()
        if (
            stripped.startswith("[")
            and stripped.endswith("]")
            and stripped[1:-1].strip().casefold() == "common"
        ):
            header_index = index
            break
    if header_index is None:
        raise RuntimeError("极域配置文件缺少 [Common] 段")
    additions = [
        "%s=%s%s" % (key, value, eol)
        for name, (key, value) in wanted.items()
        if name not in seen and value is not None
    ]
    if additions:
        header = kept[header_index]
        if not header.endswith(("\n", "\r")):
            kept[header_index] = header + eol
        kept[header_index + 1 : header_index + 1] = additions
    return "".join(kept)


def _load_state():
    """读取启用状态记录，文件缺失或损坏时返回 None。"""
    path = _state_path()
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    if not isinstance(data, dict):
        return None
    install_dir = data.get("install_dir")
    if not isinstance(install_dir, str) or not install_dir.strip():
        return None
    return data


def _save_state(install_dir, original_key, original_value):
    """保存恢复 TDUninst.dat 所需的信息。"""
    directory = _work_dir()
    directory.mkdir(parents=True, exist_ok=True)
    state = {
        "install_dir": str(install_dir),
        "original_key": original_key,
        "original_value": original_value,
    }
    _state_path().write_text(
        json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def _read_last_status():
    """读取开机脚本写下的最近一次网卡选择结果。"""
    path = _status_path()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except OSError, ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _run_script(script_path, wait_seconds=8):
    """运行一次 MAC 更新脚本，返回 ``(是否成功, 错误信息)``。"""
    try:
        process = run_windows_command(
            [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(script_path),
                "-WaitSeconds",
                str(int(wait_seconds)),
            ]
        )
    except (OSError, subprocess.SubprocessError) as error:
        return False, "运行开机更新脚本失败：%s" % error
    if process.returncode != 0:
        return False, "未检测到可用的物理网卡（脚本退出码 %d）" % process.returncode
    return True, ""


def _register_task(script_path):
    """注册或更新开机 SYSTEM 计划任务，返回 ``(是否成功, 错误信息)``。"""
    action = (
        'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%s"' % script_path
    )
    try:
        process = run_windows_command(
            [
                "schtasks.exe",
                "/Create",
                "/F",
                "/SC",
                "ONSTART",
                "/RU",
                "SYSTEM",
                "/TN",
                TASK_NAME,
                "/TR",
                action,
            ]
        )
    except (OSError, subprocess.SubprocessError) as error:
        return False, "注册开机任务失败：%s" % error
    if process.returncode != 0:
        detail = process.stderr.strip() or process.stdout.strip()
        return False, "注册开机任务失败：%s" % _quote_command(detail)
    return True, ""


def _delete_task():
    """删除开机计划任务；任务不存在或删除失败时静默忽略。"""
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        run_windows_command(["schtasks.exe", "/Delete", "/TN", TASK_NAME, "/F"])


def _locate_install_dir():
    """定位当前极域学生端安装目录，失败时抛出 RuntimeError。"""
    executable = find_student_executable()
    install_dir = Path(executable).resolve().parent
    if not (install_dir / TDUNINST_NAME).is_file():
        raise RuntimeError("极域目录中未找到 %s" % TDUNINST_NAME)
    return install_dir


def status():
    """读取当前自动上报 MAC 功能的状态。

    Returns:
        dict: ``supported`` 是否支持、``enabled`` 是否已启用、``mac`` 当前写入的
        MAC 格式化文本、``adapter`` 最近一次选中的网卡、``install_dir`` 极域目录
        与 ``message`` 状态说明。
    """
    result = {
        "supported": sys.platform == "win32",
        "enabled": False,
        "mac": "",
        "adapter": "",
        "install_dir": "",
        "message": "",
    }
    if not result["supported"]:
        return result
    state = _load_state()
    if state is None:
        return result
    install_dir = state.get("install_dir", "")
    result["install_dir"] = install_dir
    tduninst = Path(install_dir) / TDUNINST_NAME
    if not tduninst.is_file():
        result["message"] = "极域配置文件不存在"
        return result
    try:
        text = _read_tduninst(tduninst)
    except RuntimeError as error:
        result["message"] = str(error)
        return result
    if not _has_our_override(text):
        result["message"] = "极域配置未启用"
        return result
    result["enabled"] = True
    result["mac"] = _format_mac(_read_registry_mac())
    info = _read_last_status()
    result["adapter"] = str(info.get("adapter") or "")
    return result


def enable_override():
    """启用自动上报当前物理网卡 MAC。

    Returns:
        dict: ``ok`` 是否成功、``message`` 说明，以及成功时的 ``mac``、
        ``adapter`` 和 ``install_dir``。
    """
    if sys.platform != "win32":
        return {"ok": False, "message": "仅支持 Windows 系统"}
    if not is_admin():
        return {
            "ok": False,
            "message": "需要管理员权限：请先从托盘退出本程序，再以管理员身份重新运行",
        }
    try:
        install_dir = _locate_install_dir()
    except RuntimeError as error:
        return {"ok": False, "message": str(error)}
    tduninst = install_dir / TDUNINST_NAME
    try:
        text = _read_tduninst(tduninst)
    except RuntimeError as error:
        return {"ok": False, "message": str(error)}
    if _has_foreign_override(text):
        return {
            "ok": False,
            "message": "极域已存在其他 VMTDMAC 覆盖配置，未修改",
        }
    previous_state = _load_state()
    if previous_state and _has_our_override(text):
        original_key = previous_state.get("original_key")
        original_value = previous_state.get("original_value")
    else:
        original_key, original_value = _read_override_values(text)
        if original_key == TD_REG_KEY_VALUE and original_value == TD_REG_VALUE_NAME:
            original_key, original_value = None, None

    script_path = _script_path()
    try:
        script_path.parent.mkdir(parents=True, exist_ok=True)
        script_path.write_text(UPDATE_MAC_SCRIPT, encoding="utf-8")
    except OSError as error:
        return {"ok": False, "message": "写入开机脚本失败：%s" % error}

    ok, error = _run_script(script_path, wait_seconds=8)
    if not ok:
        return {"ok": False, "message": error}
    mac = _read_registry_mac()
    if not mac:
        return {"ok": False, "message": "未写入有效的物理网卡 MAC"}

    ok, error = _register_task(script_path)
    if not ok:
        _delete_registry_mac()
        return {"ok": False, "message": error}

    try:
        _write_tduninst(
            tduninst,
            _set_common_values(
                text,
                {
                    TD_OVERRIDE_KEY: TD_REG_KEY_VALUE,
                    TD_OVERRIDE_VALUE: TD_REG_VALUE_NAME,
                },
            ),
        )
    except (OSError, RuntimeError) as error:
        _delete_task()
        _delete_registry_mac()
        return {"ok": False, "message": "写入极域配置失败：%s" % error}

    try:
        _save_state(install_dir, original_key, original_value)
    except OSError as error:
        # 状态记录失败时无法可靠关闭，撤销刚写入的极域配置。
        with contextlib.suppress(OSError, RuntimeError):
            _write_tduninst(
                tduninst,
                _set_common_values(
                    text,
                    {
                        TD_OVERRIDE_KEY: original_key,
                        TD_OVERRIDE_VALUE: original_value,
                    },
                ),
            )
        _delete_task()
        _delete_registry_mac()
        return {"ok": False, "message": "保存配置状态失败：%s" % error}

    info = _read_last_status()
    return {
        "ok": True,
        "message": "已启用自动上报物理网卡 MAC",
        "mac": _format_mac(mac),
        "adapter": str(info.get("adapter") or ""),
        "install_dir": str(install_dir),
    }


def disable_override():
    """关闭自动上报 MAC，并清理任务、脚本、注册表与极域覆盖配置。

    Returns:
        dict: ``ok`` 与 ``message``。
    """
    if sys.platform != "win32":
        return {"ok": False, "message": "仅支持 Windows 系统"}
    if not is_admin():
        return {
            "ok": False,
            "message": "需要管理员权限：请先从托盘退出本程序，再以管理员身份重新运行",
        }
    state = _load_state()
    _delete_task()
    _delete_registry_mac()
    if state is not None:
        install_dir = Path(str(state.get("install_dir") or ""))
        tduninst = install_dir / TDUNINST_NAME
        if tduninst.is_file():
            try:
                text = _read_tduninst(tduninst)
                if _has_our_override(text):
                    original_key = state.get("original_key")
                    original_value = state.get("original_value")
                    updated = _set_common_values(
                        text,
                        {
                            TD_OVERRIDE_KEY: original_key,
                            TD_OVERRIDE_VALUE: original_value,
                        },
                    )
                    _write_tduninst(tduninst, updated)
            except (OSError, RuntimeError) as error:
                return {"ok": False, "message": "恢复极域配置失败：%s" % error}
    try:
        if _work_dir().is_dir():
            for item in _work_dir().iterdir():
                if item.is_file():
                    item.unlink()
            _work_dir().rmdir()
    except OSError:
        pass
    return {"ok": True, "message": "已关闭自动上报物理网卡 MAC"}
