# SPDX-License-Identifier: MIT
"""局域网扫描的命令行参数与交互输出。"""

import signal
import threading

from NeoJiYuTrainer.Features.Scan.Service import cancel_event, scan
from NeoJiYuTrainer.Features.Scan.Service import complete_range as complete_scan_range
from NeoJiYuTrainer.Features.Send.Cli import add_target
from NeoJiYuTrainer.Shared.Logs import Cli as cli_log

CATEGORY = "局域网扫描"
_PRINT_LOCK = threading.Lock()


def register(commands, defaults):
    """注册 ``remote scan`` 子命令。"""
    command = commands.add_parser(
        "scan",
        help="局域网扫描：列出同一网段里响应 ARP 的主机与物理地址",
        description="按地址段扫描局域网内存活的主机。判断依据是 ARP 应答，"
        "主机屏蔽 ICMP 或没开任何端口时同样能被发现，结果会打印物理地址。",
        epilog="示例：remote scan 扫本机所在网段；"
        "remote scan --start 192.168.1.1 --end 192.168.1.60 只扫一段。",
    )
    defaults = dict(defaults)
    defaults["scan_start"] = None
    defaults["scan_end"] = None
    command.set_defaults(**defaults)
    add_target(command, required=False)
    command.add_argument(
        "--start",
        dest="scan_start",
        metavar="IP",
        help="起始地址；不填则取本机出口地址所在网段的第一个可用地址",
    )
    command.add_argument(
        "--end",
        dest="scan_end",
        metavar="IP",
        help="结束地址；不填则取同一网段的最后一个可用地址",
    )


def _print_progress(done, total):
    """扫描过程中每 16 台打一行进度，避免刷屏。"""
    if done == total or done % 16 == 0:
        with _PRINT_LOCK:
            print("[*] 已扫描 %d/%d" % (done, total))
        cli_log.LOG.debug("扫描进度", CATEGORY, "%d/%d" % (done, total))


def _complete_range(start, end, target=None):
    """只给一端时补成同一 /24 的另一端，两端都缺时用本机网段。"""
    return complete_scan_range(start, end, target)


def run_scan_command(arguments):
    """执行扫描并打印结果。

    Returns:
        int: 0 表示扫描完成（哪怕一台都没扫到），1 表示参数有误。
    """
    log = cli_log.LOG
    start = getattr(arguments, "scan_start", None)
    end = getattr(arguments, "scan_end", None)
    start, end = _complete_range(start, end, getattr(arguments, "ip", None))
    print("扫描 %s - %s" % (start, end))
    cancel = cancel_event()
    previous = signal.getsignal(signal.SIGINT)

    def stop_scan(_signum, _frame):
        cancel.set()
        print("\n[*] 正在停止扫描…", flush=True)

    signal.signal(signal.SIGINT, stop_scan)
    try:
        result = scan(start, end, progress=_print_progress, cancel=cancel)
    except ValueError as error:
        print("[-] %s" % error)
        log.warning("扫描参数有误", CATEGORY, "原因：%s" % error)
        return 1
    finally:
        signal.signal(signal.SIGINT, previous)
    hosts = result["hosts"]
    for item in hosts:
        print("[+] %-15s %s" % (item["ip"], item["mac"]))
    if cancel.is_set():
        print(
            "已取消：已扫描 %d/%d 个地址，发现 %d 台在线主机"
            % (result.get("completed", 0), result["total"], len(hosts))
        )
        log.info(
            "已取消局域网扫描",
            CATEGORY,
            "范围：%s-%s；完成：%d/%d；在线：%d"
            % (start, end, result.get("completed", 0), result["total"], len(hosts)),
        )
        return 130
    print("共扫描 %d 个地址，发现 %d 台在线主机" % (result["total"], len(hosts)))
    log.info(
        "已扫描局域网",
        CATEGORY,
        "范围：%s-%s；地址数：%d；在线：%d" % (start, end, result["total"], len(hosts)),
    )
    return 0
