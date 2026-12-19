# SPDX-License-Identifier: MIT
"""学生端进程的命令行参数与交互输出。"""

import sys

from NeoJiYuTrainer.Features.Student.Service import (
    find_student_executable,
    find_student_processes,
    operable_student_processes,
    save_executable,
    start_student_process,
    stop_student_processes,
)
from NeoJiYuTrainer.Shared.Logs import Cli as cli_log
from NeoJiYuTrainer.System.Windows.Ports import loopback_listen_ports

CATEGORY = "课堂助手"


def register(commands, defaults):
    """注册功能子命令并沿用统一参数默认值。"""
    student = commands.add_parser(
        "student",
        aliases=("endstudent",),
        help="启停学生端：按当前状态启动或结束本机极域学生端",
        description="启停本机极域学生端。不带选项时按当前状态决定方向："
        "有学生端在运行就结束它、腾出被独占的 4705 端口；没有就启动它、"
        "恢复课堂管理。普通权限结束失败时会提示需要管理员权限或启用驱动。",
        epilog="示例：classroom student 按状态切换；"
        "classroom student --list 只查看；classroom student --path 查看安装位置；"
        "classroom student --start 强制启动。",
    )
    defaults = dict(defaults)
    defaults["endstudent"] = True
    student.set_defaults(**defaults)
    student.add_argument(
        "--list",
        action="store_true",
        help="只列出学生端进程与占用端口，不做任何改动",
    )
    student.add_argument(
        "--path",
        dest="student_path",
        action="store_true",
        help="只查找并打印学生端主程序位置，不做任何改动",
    )
    student.add_argument(
        "--start",
        dest="start_student",
        action="store_true",
        help="启动学生端，路径留空时按记住的路径与安装目录自动查找",
    )
    student.add_argument(
        "--exe",
        dest="student_exe",
        metavar="PATH",
        help="配合 --start：指定学生端主程序的完整路径",
    )
    student.add_argument(
        "--pid",
        type=int,
        action="append",
        metavar="PID",
        help="只结束指定进程号，可重复；不写则按当前状态切换或结束全部",
    )
    student.add_argument(
        "--no-guardian",
        dest="no_guardian",
        action="store_true",
        help="结束后不等待复查，直接返回（默认会等 2 秒确认有没有被守护服务拉起）",
    )
    student.add_argument(
        "--set-exe",
        dest="set_student_exe",
        metavar="PATH",
        help="只保存学生端主程序路径，不启动也不结束",
    )
    student.add_argument(
        "--ports",
        action="store_true",
        help="只打印学生端在 127.0.0.1 上监听的端口，不做任何改动",
    )


def _print_student_list(processes):
    """打印学生端进程列表，返回是否为空。"""
    if not processes:
        print("本机没有正在运行的学生端进程")
        return False
    for item in processes:
        ports = ", ".join(str(port) for port in item["ports"]) or "-"
        tail = ""
        if item.get("path") and not item.get("genuine"):
            tail = "  （目录里没有 LibTDMaster.dll，可能不是极域学生端）"
        print(
            "[*] PID %d  %s  端口 %s  路径 %s%s"
            % (
                item["pid"],
                item["name"],
                ports,
                item.get("path") or "不可读（需要管理员）",
                tail,
            )
        )
    return True


def _start_student(arguments):
    """启动学生端，返回退出码。"""
    log = cli_log.LOG
    results = start_student_process(arguments.student_exe)
    for item in results:
        print(("[+] " if item["success"] else "[-] ") + str(item.get("output", "")))
        if item["success"]:
            print("已启动学生端：%s" % item["path"])
            log.info("已启动学生端", CATEGORY, "程序：%s" % item["path"])
        if not item.get("confirmed", True):
            print("[-] 没有检测到学生端进程，可能被安全软件拦下，试试用管理员权限运行")
    failed = [item for item in results if not item["success"]]
    unconfirmed = [item for item in results if not item.get("confirmed", True)]
    if failed or unconfirmed:
        item = (failed or unconfirmed)[0]
        log.error(
            "启动学生端失败",
            CATEGORY,
            "程序：%s；原因：%s"
            % (
                item.get("path") or "未知",
                "；".join(
                    str(entry.get("output") or "启动失败")
                    for entry in (failed or unconfirmed)
                ),
            ),
        )
        return 1
    return 0


def _interactive_choice(question, default=True):
    """终端里询问是/否；非交互环境直接返回默认值，避免脚本被输入卡住。"""
    stream = sys.stdin
    if stream is None or not getattr(stream, "isatty", lambda: False)():
        return default
    try:
        answer = input(question + (" [Y/n] " if default else " [y/N] ")).strip().lower()
    except (EOFError, OSError) as error:
        cli_log.LOG.debug("交互输入读取失败，使用默认选项", CATEGORY, str(error))
        return default
    if not answer:
        return default
    return answer in ("y", "yes", "1", "true", "是")


def _stop_student(pids, guardian=True):
    """结束学生端，返回退出码；交互终端里按上游先确认爆破与驱动。"""
    log = cli_log.LOG
    allow_blast = True
    allow_driver = True
    if getattr(sys.stdin, "isatty", lambda: False)():
        from NeoJiYuTrainer.Features.Classroom import Service as classroom
        from NeoJiYuTrainer.System.Windows.DriverLoader import driver_ready

        if classroom.guard_status().get("loaded"):
            allow_blast = _interactive_choice(
                "课堂防护已经接管学生端，是否使用注入端爆破结束？", True
            )
        if driver_ready():
            allow_driver = _interactive_choice(
                "普通结束被拒绝时，是否允许使用内核驱动强杀？", False
            )
    results = stop_student_processes(
        pids,
        guardian=guardian,
        allow_blast=allow_blast,
        allow_driver=allow_driver,
    )
    for item in results:
        if item.get("respawned"):
            log.warning(
                "学生端被守护服务重新拉起", CATEGORY, str(item.get("output") or "")
            )
            print("[-] %s" % item["output"])
            continue
        stage = "强制" if item.get("forced") else "正常"
        print(
            ("[+] " if item["success"] else "[-] ") + "%s：%s" % (stage, item["output"])
        )
    failed = [item for item in results if not item["success"]]
    if failed:
        log.error(
            "结束学生端失败",
            CATEGORY,
            "失败进程：%s"
            % "；".join(
                "PID %s：%s" % (item.get("pid"), item.get("output") or "结束失败")
                for item in failed
            ),
        )
        return 1
    print("已结束 %d 个学生端进程" % len(results))
    log.info("已结束学生端进程", CATEGORY, "共 %d 个" % len(results))
    return 0


def run_student_command(arguments):
    """列出、查找、启动或结束本机学生端。

    与界面上的单按钮一致：什么都不指定时按当前状态决定方向——有进程就结束，
    没有就启动。``--list`` 只列进程，``--path`` 只查位置，``--start`` 强制启动，
    ``--pid`` 只结束指定进程。

    Args:
        arguments: 解析后的参数。

    Returns:
        int: 0 表示成功，1 表示有进程未能启动、结束或没有找到安装位置。
    """
    log = cli_log.LOG
    set_exe = getattr(arguments, "set_student_exe", None)
    ports = getattr(arguments, "ports", False)
    view_flags = [
        bool(arguments.list),
        bool(getattr(arguments, "student_path", False)),
        bool(ports),
    ]
    if sum(view_flags) > 1:
        log.warning("学生端参数错误", CATEGORY, "--list/--path/--ports 同时使用")
        print("[-] --list、--path、--ports 只能选择一个")
        return 2
    if arguments.start_student and arguments.pid:
        log.warning("学生端参数错误", CATEGORY, "--start 与 --pid 同时使用")
        print("[-] --start 不能与 --pid 同时使用")
        return 2
    view = any(view_flags)
    change = bool(arguments.start_student or arguments.pid)
    if view and change:
        log.warning(
            "学生端参数错误",
            CATEGORY,
            "--list/--path/--ports 与 --start/--pid 同时使用",
        )
        print("[-] --list/--path/--ports 不能与 --start/--pid 同时使用")
        return 2
    if set_exe and (view or change or arguments.no_guardian):
        log.warning("学生端参数错误", CATEGORY, "--set-exe 与其它选项同时使用")
        print("[-] --set-exe 只能单独使用")
        return 2
    if arguments.student_exe and not arguments.start_student:
        log.warning("学生端参数错误", CATEGORY, "--exe 未与 --start 一起使用")
        print("[-] --exe 必须与 --start 一起使用")
        return 2
    if arguments.no_guardian and (
        arguments.start_student
        or arguments.list
        or getattr(arguments, "student_path", False)
        or ports
        or bool(set_exe)
    ):
        log.warning("学生端参数错误", CATEGORY, "--no-guardian 与其它选项同时使用")
        print("[-] --no-guardian 只用于结束学生端")
        return 2
    if set_exe:
        if save_executable(set_exe):
            log.info("已保存学生端路径", CATEGORY, str(set_exe))
            print("已保存学生端路径：%s" % set_exe)
            return 0
        log.error("保存学生端路径失败", CATEGORY, str(set_exe))
        print("[-] 保存学生端路径失败")
        return 1
    if ports:
        processes = find_student_processes()
        if not processes:
            log.debug("查询学生端回环端口", CATEGORY, "未发现学生端进程")
            print("本机没有正在运行的学生端进程")
            return 0
        mapping = loopback_listen_ports([item["pid"] for item in processes])
        for item in processes:
            values = mapping.get(int(item["pid"]), [])
            print(
                "PID %d  %s"
                % (
                    item["pid"],
                    ", ".join(str(port) for port in values) or "没有回环监听",
                )
            )
        log.info(
            "查询学生端回环端口",
            CATEGORY,
            "进程数：%d；监听进程数：%d" % (len(processes), len(mapping)),
        )
        return 0
    if arguments.list:
        processes = find_student_processes()
        _print_student_list(processes)
        log.info("已列出学生端进程", CATEGORY, "共 %d 个" % len(processes))
        return 0
    if getattr(arguments, "student_path", False):
        try:
            print(find_student_executable())
        except RuntimeError as error:
            print("[-] %s" % error)
            log.warning("未找到学生端安装位置", CATEGORY, "原因：%s" % error)
            return 1
        return 0
    guardian = not getattr(arguments, "no_guardian", False)
    if arguments.start_student:
        print("启动学生端：%s" % (arguments.student_exe or "自动查找安装位置"))
        return _start_student(arguments)
    if arguments.pid:
        print("结束指定的 %d 个学生端进程" % len(arguments.pid))
        return _stop_student(arguments.pid, guardian)
    # 只有按当前状态决定方向时才需要枚举进程，其余分支不必重复查询。
    processes = operable_student_processes()
    if processes:
        print("检测到 %d 个学生端进程，按当前状态执行结束" % len(processes))
        _print_student_list(processes)
        return _stop_student(None, guardian)
    print("本机没有学生端进程，按当前状态执行启动")
    return _start_student(arguments)
