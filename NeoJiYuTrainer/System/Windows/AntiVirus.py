"""杀软检测：命中已知安全软件时，本次运行不加载内核驱动。

来源项目的 ``CheckAntiVirusSoftware`` 在开跑前枚举进程名，发现 360、火绒这类
安全软件就把 ``appForceNoDriver`` 打开，本次运行只走用户态，并在界面上说明
原因。这里改成同样的进程名匹配，但结果只做建议：调用方自己决定要不要跳过
驱动，检测本身不发任何报文、也不改目标机器。
"""

import sys

from NeoJiYuTrainer.System.Windows.Process import list_processes

# 进程名（小写）到产品名的映射；同一产品的多个进程只报一次产品名。
KNOWN_PROCESSES = {
    "360tray.exe": "360 安全卫士",
    "360sd.exe": "360 杀毒",
    "360safe.exe": "360 安全卫士",
    "360rp.exe": "360 杀毒",
    "zhudongfangyu.exe": "360 安全卫士",
    "huorong.exe": "火绒安全",
    "hrsword.exe": "火绒安全",
    "usysdiag.exe": "火绒安全",
    "sysdiag.exe": "火绒安全",
    "qqpcmgr.exe": "腾讯电脑管家",
    "qqpctray.exe": "腾讯电脑管家",
    "kxetray.exe": "金山毒霸",
    "kxescore.exe": "金山毒霸",
    "avp.exe": "卡巴斯基",
    "msmpeng.exe": "Microsoft Defender",
    "avastui.exe": "Avast",
    "avgnt.exe": "Avira",
}

# 界面提示里最多点名几个产品，再多就只给数量，避免一行塞满。
MAX_NAMES = 3


def _process_names(processes=None):
    """取进程名列表；``processes`` 为 None 时才真正枚举系统进程。"""
    if processes is None:
        if sys.platform != "win32":
            return []
        processes = list_processes(include_path=False)
    names = []
    for item in processes:
        name = item.get("name") if isinstance(item, dict) else None
        if name:
            names.append(str(name).casefold())
    return names


def detect(processes=None):
    """返回命中的安全软件产品名，按进程出现顺序去重。

    Args:
        processes: 可选，``Process.list_processes`` 形态的列表（每项含
            ``name``）；不传时枚举当前系统的进程。

    Returns:
        list[str]: 产品名，例如 ``["360 安全卫士", "火绒安全"]``；没装返回空表，
        在非 Windows 平台上也返回空表。
    """
    found = []
    for name in _process_names(processes):
        product = KNOWN_PROCESSES.get(name)
        if product and product not in found:
            found.append(product)
    return found


def summary(products):
    """把产品名列表压成一句中文说明，供日志与界面提示使用。"""
    if not products:
        return ""
    shown = products[:MAX_NAMES]
    text = "、".join(shown)
    if len(products) > len(shown):
        text += " 等 %d 款" % len(products)
    return text


def driver_allowed(processes=None):
    """没有检测到安全软件时返回 ``True``，表示可以照常加载驱动。"""
    return not detect(processes)
