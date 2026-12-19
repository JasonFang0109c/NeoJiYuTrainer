# SPDX-License-Identifier: MIT
"""局域网扫描：展开地址段、通过 ARP 发现在线主机，并提供范围目标预扫描。"""

import threading

import NeoJiYuTrainer.System.Net.Local as net_local
import NeoJiYuTrainer.System.Net.Scanner as scanner
from NeoJiYuTrainer.Shared.Logs import Runtime as runtime
from NeoJiYuTrainer.System.Net.Targets import is_range_address


def default_range(target=None):
    """按本机出口地址给出默认扫描范围。

    Args:
        target: 远端目标地址；给了就选能到达它的那块网卡，多网卡机器不用手选。

    Returns:
        tuple: ``(起始地址, 结束地址)``，覆盖本机所在 ``/24`` 的可用主机。
    """
    prefix = net_local.detect_local_ip(target).rsplit(".", 1)[0]
    runtime.debug(
        "局域网扫描",
        "选择默认扫描范围",
        "目标：%s；网段：%s.0/24" % (target or "未指定", prefix),
    )
    return (
        "%s.%d" % (prefix, scanner.FIRST_OCTET),
        "%s.%d" % (prefix, scanner.LAST_OCTET),
    )


def complete_range(start=None, end=None, target=None):
    """只给一端时补成同一 /24 的另一端，两端都缺时用本机网段。"""
    if not start and not end:
        return default_range(target)
    if start and not end:
        return start, start.rsplit(".", 1)[0] + ".254"
    if end and not start:
        return end.rsplit(".", 1)[0] + ".1", end
    return start, end


def scan(start, end, progress=None, cancel=None, on_host=None):
    """扫描起止地址之间的主机。

    Args:
        start: 起始地址，例如 ``192.168.1.1``。
        end: 结束地址，必须与起始地址在同一 ``/24`` 内。
        progress: 可选回调，参数为 ``(已完成数量, 总数)``。
        cancel: 可选的 ``threading.Event``，置位后停止发起新请求。
        on_host: 可选回调，每发现一台在线主机立即以 ``{"ip", "mac"}`` 调用。

    Returns:
        dict: ``hosts`` 为 ``{"ip", "mac"}`` 列表，``total`` 为地址数量。

    Raises:
        ValueError: 起止地址格式不对或不在同一网段。
    """
    runtime.debug("局域网扫描", "开始扫描", "范围：%s - %s" % (start, end))
    progress_state = {"done": 0}
    progress_lock = threading.Lock()

    def track(done, total):
        # 原生库回退路径可能由多个线程并发回调，加锁保证完成数单调增大。
        with progress_lock:
            progress_state["done"] = max(progress_state["done"], int(done))
        if progress is not None:
            progress(done, total)

    if on_host is None:
        result = scanner.scan(start, end, progress=track, cancel=cancel)
    else:
        result = scanner.scan(
            start, end, progress=track, cancel=cancel, on_host=on_host
        )
    cancelled = bool(cancel is not None and cancel.is_set())
    result["completed"] = (
        progress_state["done"] if cancelled else int(result.get("total") or 0)
    )
    runtime.debug(
        "局域网扫描",
        "扫描结束",
        "地址：%d；完成：%d；在线：%d；取消：%s"
        % (
            result["total"],
            result["completed"],
            len(result["hosts"]),
            "是" if cancelled else "否",
        ),
    )
    return result


def resolve_online_targets(
    target, targets, emit=None, cancel=None, category="局域网扫描"
):
    """目标为地址范围时先用 ARP 扫描筛选在线主机。

    Args:
        target: 用户输入的目标文本，用于判断是否为范围。
        targets: 已展开的目标地址列表。
        emit: 可选进度回调，接收中文状态文本。
        cancel: 可选取消事件。
        category: 写运行日志时使用的功能分类。

    Returns:
        tuple[list[str], bool]: ``(实际目标地址列表, 是否执行了范围预扫描)``。
        非范围或仅单个地址时直接返回原列表与 False。

    Raises:
        RuntimeError: 操作被取消，或范围内没有响应 ARP 的在线主机。
    """
    raw_targets = list(targets)
    if len(raw_targets) <= 1 or not is_range_address(target):
        return raw_targets, False
    emit_message = emit or (lambda message: None)
    start, end = raw_targets[0], raw_targets[-1]
    total = len(raw_targets)
    runtime.info(
        category,
        "开始扫描目标范围",
        "范围：%s-%s；地址数：%d" % (start, end, total),
    )
    emit_message(
        "目标为地址范围，先扫描范围内在线主机：%s-%s（共 %d 个地址）"
        % (start, end, total)
    )
    last = {"done": 0}
    step = max(1, total // 16)
    progress_lock = threading.Lock()

    def progress(done, total_count):
        done = int(done)
        with progress_lock:
            should_emit = done == total_count or done - last["done"] >= step
            if should_emit:
                last["done"] = done
        if should_emit:
            emit_message("范围扫描进度：%d/%d" % (done, total_count))

    result = scan(start, end, progress=progress, cancel=cancel)
    if cancel is not None and cancel.is_set():
        raise RuntimeError("操作已取消")
    found = {str(item.get("ip")) for item in result.get("hosts") or []}
    alive = [host for host in raw_targets if host in found]
    runtime.info(
        category,
        "目标范围扫描完成",
        "范围：%s-%s；地址数：%d；在线：%d" % (start, end, total, len(alive)),
    )
    if not alive:
        runtime.warning(
            category, "目标范围内没有在线主机", "范围：%s-%s" % (start, end)
        )
        raise RuntimeError("目标范围内没有发现响应 ARP 的在线主机")
    emit_message("范围内发现 %d 台在线主机，只向这些主机发送" % len(alive))
    return alive, True


def cancel_event():
    """创建一个扫描取消标志，界面与命令行共用。"""
    return threading.Event()
