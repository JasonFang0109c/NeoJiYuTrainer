"""启停本机极域学生端进程，需要管理员权限时按需提权。

模拟教师端和学生端同时跑在一台电脑上时，学生端会独占教师端地址的 4705
端口，把学生回包全部收走，所以需要能一键结束它；测试结束后又要能把它重新
拉起来恢复课堂管理。

定位与结束的思路参考 JiYuTrainer：

- 定位：手工指定或设置里记住的路径 → 运行中的真身进程（同目录带
  ``LibTDMaster.dll``）→ 卸载信息里的 ``DisplayIcon`` → 卸载信息里的
  ``InstallLocation`` → 极域服务（如 ``GATESRV.exe``）所在目录 → 常见
  安装目录。
- 识别：映像名带 ``student``，同目录有 ``LibTDMaster.dll`` 才认定为真身，
  其余同名进程只标记、不默认处理。
- 结束：先发 ``WM_CLOSE`` 请它自己退出，再按创建时间校验后强制结束；仍被
  拒绝时，如果用户已在设置页显式启用可选内核驱动，则通过驱动执行内核强杀；
  最后才通过 UAC 助手提权，并观察是否有守护服务把它重新拉起。

内核驱动是可选组件，只有用户显式安装并启动后才参与这条链路；未安装时行为
与纯用户态实现完全一致，不会为了结束学生端而自动加载驱动。
"""

import json
import os
import subprocess
import sys
import time
from contextlib import suppress
from pathlib import Path

from NeoJiYuTrainer.Features.Settings.Data import (
    DEFAULT_KILL_MODE,
    KILL_MODE_KERNEL,
    KILL_MODE_NT,
    KILL_MODE_SETTINGS_KEY,
    KILL_MODE_TERMINATE,
    normalize_kill_mode,
)
from NeoJiYuTrainer.Features.Settings.Service import portable_settings
from NeoJiYuTrainer.Features.Student.Data import (
    FORCED_TIMEOUT,
    GRACEFUL_TIMEOUT,
    GUARDIAN_MARKERS,
    POLL_INTERVAL,
    RESPAWN_WINDOW,
    START_TIMEOUT,
    STUDENT_DIRECTORIES,
    STUDENT_EXE_SETTINGS_KEY,
    STUDENT_EXECUTABLE_NAMES,
    STUDENT_HELPER_ARGUMENT,
    STUDENT_LIBRARY,
    STUDENT_NAME_MARKER,
    STUDENT_PORT,
    STUDENT_RESULT_ARGUMENT,
    normalize_executable_path,
    registry_paths,
)
from NeoJiYuTrainer.System.Windows.Command import run_windows_command
from NeoJiYuTrainer.System.Windows.DriverLoader import kernel_kill
from NeoJiYuTrainer.System.Windows.Ports import listening_ports
from NeoJiYuTrainer.System.Windows.Process import (
    close_main_windows,
    is_process_alive,
    list_processes,
    nt_terminate_process,
    process_creation_time,
    process_path,
    process_rows,
    terminate_process,
)

__all__ = [
    "STUDENT_HELPER_ARGUMENT",
    "find_student_executable",
    "find_student_processes",
    "run_student_helper",
    "save_executable",
    "start_student_process",
    "stop_student_processes",
    "student_status",
]


def _rows():
    """枚举进程名；直接枚举失败时退回 ``tasklist``，两条路都失败才报错。

    只取映像名，不读取每个进程的完整路径：调用方先按名字筛出候选，
    再对少数候选调用 :func:`process_path`，可以省掉大部分枚举开销。

    Raises:
        RuntimeError: 两种枚举方式都不可用。
    """
    try:
        return list_processes(include_path=False)
    except OSError, RuntimeError:
        pass
    try:
        process = run_windows_command(["tasklist", "/FO", "CSV", "/NH"])
    except (OSError, subprocess.SubprocessError) as error:
        raise RuntimeError("进程列表查询失败：%s" % error) from error
    if process.returncode:
        raise RuntimeError(process.stderr.strip() or "进程列表查询失败")
    return [
        {"pid": int(pid), "name": name, "path": ""}
        for name, pid in process_rows(process.stdout)
    ]


def _is_student_name(name):
    """映像名里带 ``student`` 的都算候选，极域各版本命名不同。"""
    return STUDENT_NAME_MARKER in str(name or "").casefold()


def _is_genuine(path):
    """判断路径是否位于真正的学生端目录：同目录必须有 ``LibTDMaster.dll``。"""
    if not path:
        return False
    with suppress(OSError):
        return (Path(path).parent / STUDENT_LIBRARY).is_file()
    return False


def _describe(row, ports):
    """把一条进程记录补成界面与命令行共用的结构。"""
    # 名字枚举不读路径，只对已筛出的候选补一次路径查询；tasklist 回退
    # 记录里的 path 是空串，也要在这里补上。
    path = row.get("path")
    if not path:
        path = process_path(row["pid"])
    return {
        "pid": row["pid"],
        "name": row.get("name") or STUDENT_EXECUTABLE_NAMES[0],
        "ports": sorted(ports.get(row["pid"], set())),
        "path": path,
        "genuine": _is_genuine(path),
        "creation": row.get("creation") or process_creation_time(row["pid"]),
    }


def _candidates(rows):
    """从进程快照里挑出学生端候选。

    只认映像名带 ``student`` 或名字正是已知主程序之一的进程。极域安装目录
    下还有 ``DispcapHelper.exe``、``GATESRV.exe`` 这类同目录程序，按“同目录
    有 LibTDMaster.dll”收下会把它们误当成学生端，结束它们并不能腾出 4705。
    """
    known = {name.casefold() for name in STUDENT_EXECUTABLE_NAMES}
    picked = []
    for row in rows:
        name = str(row.get("name") or "").casefold()
        if _is_student_name(name) or name in known:
            picked.append(row)
    return picked


def find_student_processes():
    """列出本机正在运行的学生端进程。

    Returns:
        list[dict]: 每项含 ``pid``、``name``、按端口号升序的 ``ports``、
        ``path``（读不到时为空字符串）、``genuine``（同目录有
        ``LibTDMaster.dll`` 时为 True）与 ``creation``（创建时间，用于校验
        进程号复用）。

    Raises:
        RuntimeError: 进程列表查询失败。
    """
    rows = _candidates(_rows())
    if not rows:
        return []
    ports = listening_ports([row["pid"] for row in rows])
    return [_describe(row, ports) for row in rows]


def is_operable_student(item):
    """判断一条进程记录是否是可以操作的学生端。

    真身（同目录有 ``LibTDMaster.dll``）或占用极域默认端口 4705 的进程才是
    学生端；只因为名字带 ``student`` 的冒牌进程不能阻止真身启动，也不参与
    自动切换。显式 ``--pid``/``--exe`` 仍然可以覆盖这个判断。
    """
    return bool(item.get("genuine") or STUDENT_PORT in item.get("ports", ()))


def operable_student_processes(processes=None):
    """返回当前真正可操作的学生端进程列表。"""
    rows = find_student_processes() if processes is None else processes
    return [item for item in rows if is_operable_student(item)]


def _saved_executable(data_dir=None):
    """读取设置里记住的学生端路径，读取失败时返回空字符串。"""
    with suppress(OSError, ValueError):
        return normalize_executable_path(
            portable_settings(data_dir).value(STUDENT_EXE_SETTINGS_KEY, "")
        )
    return ""


def save_executable(path):
    """把路径写进设置，下次启动直接复用。"""
    settings = portable_settings()
    settings.set_value(STUDENT_EXE_SETTINGS_KEY, str(path or ""))
    settings.sync()
    return settings.status() == 0


def student_status(exe_path=None, data_dir=None):
    """一次调用拿到页面需要的全部状态，避免界面分多次查询。

    进程快照、端口与记住的路径都在这里读，后台线程只需调一次。

    Args:
        exe_path: 手工路径；None 表示读设置里记住的路径。
        data_dir: 数据目录；None 表示默认数据目录。

    Returns:
        dict: ``processes`` 为进程列表；``exe_path`` 为记住的或从运行中
        进程取到的路径，都没有时为空字符串；``saved_path`` 为设置里记住
        的路径；``port`` 为极域默认端口；``port_owner`` 为占用该端口的
        学生端进程号（没有时为 0）。
    """
    processes = find_student_processes()
    saved = normalize_executable_path(
        exe_path if exe_path is not None else _saved_executable(data_dir)
    )
    owner = 0
    for item in processes:
        if STUDENT_PORT in item["ports"]:
            owner = item["pid"]
            break
    running_path = next(
        (
            item["path"]
            for item in processes
            if item["path"] and is_operable_student(item)
        ),
        "",
    )
    return {
        "processes": processes,
        "exe_path": saved or running_path,
        "saved_path": saved,
        "port": STUDENT_PORT,
        "port_owner": owner,
    }


def _wait_gone(pid, timeout, creation=None):
    """在超时时间内轮询等待进程消失，返回是否已经不在。"""
    deadline = time.monotonic() + timeout
    while True:
        if not is_process_alive(pid, creation):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(POLL_INTERVAL)


def kill_mode():
    """读取「结束学生端方式」设置，读不到时用默认的原生调用。

    Returns:
        str: ``TerminateProcess``、``NtTerminateProcess`` 或 ``KernelMode``。
    """
    with suppress(OSError, ValueError):
        return normalize_kill_mode(
            portable_settings().value(KILL_MODE_SETTINGS_KEY, DEFAULT_KILL_MODE)
        )
    return DEFAULT_KILL_MODE


def _kernel_outcome(pid, creation, report, fallback=None):
    """按「内核驱动强杀」结束进程并回读结果。

    Args:
        pid: 目标进程号。
        creation: 进程创建时间，用于识别进程号被复用。
        report: 可选的进度回调。
        fallback: 驱动未安装时要退回去的结果；``None`` 表示这是用户选择的
            唯一方式，此时进程已经不在就按成功处理。

    Returns:
        dict: 与 ``terminate_process`` 同结构的结果，内核路径额外带
        ``kernel`` 标记。
    """
    if report:
        report("PID %d 改由内核驱动强制结束…" % pid)
    requested = kernel_kill(pid, creation=creation)
    gone = not is_process_alive(pid, creation)
    if not requested and fallback is not None:
        # 驱动没装或没启动：保持原来用户态的失败结果，让上层继续走提权。
        return fallback
    if not requested and gone:
        return {
            "pid": pid,
            "code": 0,
            "output": "进程已自行退出",
            "success": True,
            "forced": True,
            "gone": True,
        }
    if not requested:
        return {
            "pid": pid,
            "code": 1,
            "output": "内核驱动不可用，未发出强杀请求",
            "success": False,
            "forced": False,
            "gone": False,
        }
    return {
        "pid": pid,
        "code": 0 if gone else 1,
        "output": "已通过内核驱动强制结束"
        if gone
        else "内核驱动已请求结束，但进程仍在运行",
        "success": gone,
        "forced": True,
        "gone": gone,
        "kernel": True,
    }


def _native_kill_entry(entry):
    """优先走宿主里照搬上游的 Kill：受控时发 ss2:0，否则 NtTerminateProcess。

    只有宿主已经在跑、锁定的 PID 与目标一致、并且进程确实消失时才认为成功；
    否则返回 False，让调用方继续走本项目的三档回退。
    """
    from NeoJiYuTrainer.Features.Classroom import Native

    pid = int(entry["pid"])
    if not (Native.available() and Native.running()):
        return False
    if int(Native.locate()) != pid:
        return False
    try:
        if not Native.kill():
            return False
    except OSError:
        return False
    return _wait_gone(pid, 2.0, entry.get("creation"))


def _terminate(entry, report=None, allow_blast=True, allow_driver=True):
    """结束单个学生端进程：先请它自己退出，再强制结束。

    极域学生端没有窗口也不处理关闭消息，``taskkill`` 不加 ``/F`` 同样返回
    成功，但进程其实还在跑，所以每一步都要以“进程是否真的消失”为准。

    Args:
        entry: ``find_student_processes`` 返回的记录，用其中的进程号与创建时间。
        report: 可选的进度回调。

    Returns:
        dict: 执行结果，字段与 ``terminate_process`` 一致并带 ``pid``。
    """
    pid = entry["pid"]
    creation = entry.get("creation")
    # 课堂防护已启用时优先走宿主的上游结束链：受控状态发 ss2:0 让注入端
    # 自行 ExitProcess，否则 NtTerminateProcess，再失败才落到本项目回退。
    if allow_blast and _native_kill_entry(entry):
        return {
            "pid": pid,
            "code": 0,
            "output": "原生宿主已结束学生端",
            "success": True,
            "forced": True,
            "gone": True,
        }
    close_main_windows(pid)
    if _wait_gone(pid, GRACEFUL_TIMEOUT, creation):
        return {
            "pid": pid,
            "code": 0,
            "output": "进程已自行退出",
            "success": True,
            "forced": False,
            "gone": True,
        }
    if report:
        report("PID %d 未响应关闭请求，正在强制结束…" % pid)
    # 结束方式由设置页的「结束学生端方式」决定，与 JiYuTrainer 的三选一对应：
    # 温和的 TerminateProcess、原生 NtTerminateProcess、内核驱动强杀。
    # 后两种在失败时按阶梯继续往下走，保证结果尽力而为。
    mode = kill_mode()
    if mode == KILL_MODE_KERNEL:
        kernel_outcome = None
        if allow_driver:
            kernel_outcome = _kernel_outcome(pid, creation, report)
            kernel_outcome["pid"] = pid
            if kernel_outcome.get("success"):
                return kernel_outcome
        # 驱动缺失、被拦截或用户放弃时，继续走用户态尽力结束；与上游一致，
        # 先 NtTerminateProcess，再 TerminateProcess。
        outcome = nt_terminate_process(pid, creation, 1, FORCED_TIMEOUT)
        if not outcome.get("success"):
            outcome = terminate_process(pid, creation, FORCED_TIMEOUT)
        reason = (
            (kernel_outcome.get("output") or "驱动不可用")
            if kernel_outcome is not None
            else "用户取消驱动强杀"
        )
        if outcome.get("success"):
            outcome["output"] = "%s；已改用用户态结束" % reason
        else:
            outcome["output"] = "%s；用户态结束也失败：%s" % (
                reason,
                outcome.get("output") or "未知原因",
            )
        outcome["pid"] = pid
        return outcome
    if mode == KILL_MODE_NT:
        # 与上游 Kill 一致：先 NtTerminateProcess（会先提 SeDebugPrivilege
        # 再用全权限重开进程），失败后才退回 TerminateProcess/驱动。
        outcome = nt_terminate_process(pid, creation, 1, FORCED_TIMEOUT)
        if not outcome.get("success"):
            outcome = terminate_process(pid, creation, FORCED_TIMEOUT)
    else:
        outcome = terminate_process(pid, creation, FORCED_TIMEOUT)
    if not outcome.get("success") and mode != KILL_MODE_TERMINATE:
        if allow_driver:
            # 用户态两条路径都被拒绝时，若可选内核驱动已加载，再走一次内核强杀。
            outcome = _kernel_outcome(pid, creation, report, fallback=outcome)
        else:
            outcome["output"] = "%s；用户取消驱动强杀" % (
                outcome.get("output") or "结束失败"
            )
    outcome["pid"] = pid
    return outcome


def _respawned(known_pids):
    """找出结束后被守护服务重新拉起的进程，返回追加的结果项。"""
    extra = []
    for item in find_student_processes():
        if item["pid"] in known_pids:
            continue
        extra.append(
            {
                "pid": item["pid"],
                "code": 0,
                "output": "学生端被极域守护服务重新拉起（PID %d），"
                "需要先停止该服务再结束进程" % item["pid"],
                "success": False,
                "forced": False,
                "gone": False,
                "respawned": True,
            }
        )
    return extra


def kill_before_exit() -> bool:
    """退出前按当前设置结束本机学生端，不再询问，只写日志。

    对应上游“杀死极域退出”分支：直接复用正常结束流程（含提权与内核强杀），
    但只处理真身或占用 4705 端口的候选，避免误杀名字含 student 的无关进程。
    如果连提权都失败也不阻塞退出，返回 False 交给调用方记录。

    Returns:
        bool: 要处理的进程都已结束时为 True；没有可处理进程也算 True。
    """
    targets = operable_student_processes()
    if not targets:
        return True
    try:
        outcomes = stop_student_processes(
            [item["pid"] for item in targets], guardian=False
        )
    except OSError, RuntimeError, ValueError:
        return False
    return all(item.get("success") for item in outcomes)


def stop_student_processes(
    pids=None,
    report=None,
    guardian=True,
    allow_blast=True,
    allow_driver=True,
):
    """结束本机学生端进程；不指定进程号时结束全部学生端。

    普通权限下结束失败时不再自动拉起 UAC 助手，与上游一致：提示需要管理员
    权限或启用驱动，由用户自行提升程序权限。

    Args:
        pids: 进程号序列，None 表示自动查找学生端。
        report: 可选的进度回调，供后台任务把提示写到界面。
        guardian: 结束后是否在短窗口内复查是否被守护服务重新拉起。
        allow_blast: 是否允许宿主对受控 DLL 发 ``ss2:0`` 爆破结束；对应
            上游结束前的“是否使用注入端爆破”选择。
        allow_driver: 普通结束失败后是否允许内核驱动强杀；对应上游驱动
            强杀前的确认。

    Returns:
        list[dict]: 每个进程的执行结果，含 ``pid``、``code``、``output``、
        ``success``、``forced`` 与 ``gone``；被重新拉起的进程额外带
        ``respawned`` 且 ``success`` 为 False。

    Raises:
        RuntimeError: 找不到学生端。
        ValueError: 进程号不合法。
    """
    everything = find_student_processes()
    missing_results = []
    if pids is None:
        # 只默认结束真身或占用 4705 的进程；同名冒牌进程需要 --pid 显式指定。
        targets = operable_student_processes(everything)
        if not targets:
            raise RuntimeError("本机没有可结束的学生端真身进程")
    else:
        wanted = []
        for value in pids:
            if not str(value).strip().isdigit():
                raise ValueError("进程号必须是数字")
            wanted.append(int(str(value).strip()))
        by_pid = {item["pid"]: item for item in everything}
        targets = []
        for pid in wanted:
            if pid in by_pid:
                targets.append(by_pid[pid])
            elif is_process_alive(pid):
                raise RuntimeError("本机没有正在运行的学生端进程")
            else:
                # 显式指定的进程已经退出：按已结束成功处理，与上游 Kill
                # 对无效 PID 的语义一致。
                missing_results.append(
                    {
                        "pid": pid,
                        "code": 0,
                        "output": "进程已退出",
                        "success": True,
                        "forced": False,
                        "gone": True,
                    }
                )
    if not targets and not missing_results:
        raise RuntimeError("本机没有正在运行的学生端进程")
    if targets and report:
        report("正在结束 %d 个学生端进程…" % len(targets))
    # 结束前把真身进程的完整路径写进设置：进程消失后卸载信息/固定目录
    # 未必找得到（例如中文版本目录），下次“启动学生端”直接复用这个路径。
    for entry in targets:
        if entry.get("path") and entry.get("genuine"):
            with suppress(OSError, ValueError):
                save_executable(entry["path"])
    results = list(missing_results)
    for entry in targets:
        outcome = _terminate(entry, report, allow_blast, allow_driver)
        results.append(outcome)
        if not outcome["success"] and report:
            report("PID %d 结束失败：%s" % (entry["pid"], outcome["output"]))
    # 与上游一致：结束学生端不额外起 UAC 助手，普通权限下失败就明确
    # 提示需要管理员权限或启用驱动，由用户自行提升程序权限。
    pending = [item for item in results if not item.get("success")]
    if pending and sys.platform == "win32":
        for item in pending:
            item["output"] = "%s；需要管理员权限才能结束受保护的学生端" % (
                item.get("output") or "结束失败"
            )
        if report:
            report("有 %d 个学生端未能结束，需要管理员权限或启用驱动" % len(pending))
    # 以最终查询为准：目标进程消失就算成功，不管上面哪一步报了什么。
    alive = {item["pid"] for item in find_student_processes()}
    target_pids = {item["pid"] for item in targets}
    for item in results:
        item["gone"] = item["pid"] not in alive
        if item["gone"]:
            item["success"] = True
            item.setdefault("output", "已结束")
    remaining = target_pids & alive
    if remaining and report:
        report("仍有 %d 个学生端进程未被结束" % len(remaining))
    if guardian and not remaining:
        with suppress(OSError, RuntimeError):
            time.sleep(RESPAWN_WINDOW)
            # 以操作前的完整快照为基线，本就在运行的非目标进程不算重拉。
            results.extend(_respawned({item["pid"] for item in everything}))
    return results


def _registry_list(command):
    """执行一段 PowerShell 并返回非空输出行，失败时返回空列表。"""
    try:
        process = run_windows_command(["powershell", "-NoProfile", "-Command", command])
    except OSError, RuntimeError, subprocess.SubprocessError:
        return []
    if process.returncode:
        return []
    return [line.strip() for line in process.stdout.splitlines() if line.strip()]


def _clean_icon(value):
    """卸载信息里的 ``DisplayIcon`` 常带引号和图标序号，这里还原成纯路径。"""
    text = str(value or "").strip().strip('"')
    if text.endswith(",0"):
        text = text[:-2]
    return text.strip().strip('"')


def _uninstall_icon():
    """读卸载信息里的 ``DisplayIcon``，找不到时返回空列表。"""
    quoted = ",".join("'%s'" % item for item in registry_paths()["exact"])
    command = (
        "Get-ItemProperty -Path %s -ErrorAction SilentlyContinue | "
        "ForEach-Object { $_.DisplayIcon }" % quoted
    )
    return [_clean_icon(line) for line in _registry_list(command)]


def _registered_directories():
    """从卸载信息里找学生端安装目录，找不到时返回空列表。"""
    quoted = ",".join("'%s'" % item for item in registry_paths()["wildcard"])
    command = (
        "Get-ItemProperty -Path %s -ErrorAction SilentlyContinue | "
        "Where-Object { $_.DisplayName -match "
        "'Student|e-Learning|Mythware|TopDomain|极域' } | "
        "ForEach-Object { $_.InstallLocation } | Where-Object { $_ }" % quoted
    )
    return _registry_list(command)


def _mythware_directories():
    """枚举各固定磁盘上 Mythware 安装根目录下的版本目录。

    极域不同年份/发行版会把 StudentMain.exe 放在
    ``Program Files (x86)\\Mythware\\<中文版本名>`` 里，版本名无法穷举；
    直接扫描一层子目录比继续往固定列表里堆中文名可靠。也覆盖装在非
    系统盘（例如 ``E:\\Mythware``）的情况。
    """
    roots = []
    for variable in ("ProgramFiles", "ProgramFiles(x86)"):
        base = os.environ.get(variable)
        if base:
            roots.append(Path(base) / "Mythware")
    if sys.platform == "win32":
        import ctypes

        mask = ctypes.windll.kernel32.GetLogicalDrives()
        for index, letter in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZ"):
            if not mask & (1 << index):
                continue
            drive = Path(letter + ":\\")
            if ctypes.windll.kernel32.GetDriveTypeW(str(drive)) != 3:
                continue
            roots.extend(
                (
                    drive / "Mythware",
                    drive / "Program Files" / "Mythware",
                    drive / "Program Files (x86)" / "Mythware",
                )
            )
    directories = []
    seen = set()
    for root in roots:
        with suppress(OSError):
            for child in root.iterdir():
                if child.is_dir() and str(child).casefold() not in seen:
                    seen.add(str(child).casefold())
                    directories.append(str(child))
    return directories


def _service_directories():
    """从极域相关服务的可执行路径推出安装目录。

    服务端组件（如 ``GATESRV.exe``）和学生端装在同一目录，注册表里查不到时
    用这条线索最可靠；有些机器把学生端装在非系统盘的自定义目录。
    """
    pattern = "|".join(GUARDIAN_MARKERS)
    script = (
        "Get-CimInstance Win32_Service | "
        "Where-Object { $_.PathName -match '%s' } | "
        "ForEach-Object { $_.PathName }" % pattern
    )
    directories = []
    for text in _registry_list(script):
        # PathName 带参数时整段被引号括起，路径本身也可能含空格：
        # 先取第一对引号里的完整路径，没有引号时才按空白截到命令之前。
        if text.startswith('"'):
            end = text.find('"', 1)
            candidate = text[1:end] if end > 0 else text.strip('"')
        else:
            candidate = text.split()[0]
        parent = str(Path(candidate.strip('"')).parent)
        if parent not in directories:
            directories.append(parent)
    return directories


def _executable_in(directory):
    """在一个目录里按已知文件名找主程序，找不到返回 None。"""
    for name in STUDENT_EXECUTABLE_NAMES:
        candidate = Path(directory) / name
        if candidate.is_file():
            # 目录可能来自注册表之类的来源，统一返回绝对路径。
            return str(candidate.resolve())
    return None


def _student_executable_from_path(value):
    """把 ``DisplayIcon`` 之类的候选路径换成可执行文件路径，失败返回空串。"""
    if not value:
        return ""
    candidate = Path(_clean_icon(value))
    if not candidate.is_file():
        return ""
    if candidate.name.casefold() not in {
        name.casefold() for name in STUDENT_EXECUTABLE_NAMES
    }:
        return ""
    return str(candidate.resolve())


def find_student_executable(explicit=None):
    """定位本机学生端主程序。

    顺序以上游 JiYuTrainer 为准：手动指定 → 卸载信息 ``DisplayIcon`` →
    设置里记住的路径 → 正在运行的真身 → 上游固定的常见目录 → 本项目补充的
    注册目录、服务目录与更多常见目录。记住的路径不存在时继续向后找，不再
    直接返回一个失效路径。

    Args:
        explicit: 手动指定的路径，None 表示按上面的顺序自动查找。

    Returns:
        str: 可执行文件的完整路径。

    Raises:
        RuntimeError: 没有找到安装位置。
    """
    if explicit:
        target = Path(str(explicit)).expanduser()
        if target.is_file():
            return str(target.resolve())
        raise RuntimeError("指定的学生端程序不存在：%s" % target)
    # 上游 LocateStudentMainLocation 先读卸载信息的 DisplayIcon。
    for value in _uninstall_icon():
        found = _student_executable_from_path(value)
        if found:
            return found
    saved = _saved_executable()
    if saved and Path(saved).is_file():
        return str(Path(saved).resolve())
    running = [
        item["path"]
        for item in find_student_processes()
        if item.get("path") and is_operable_student(item)
    ]
    for path in running:
        if _is_genuine(path):
            return path
    # 上游固定的 6 个常见目录；``STUDENT_DIRECTORIES`` 还包含本项目补充项。
    for directory in STUDENT_DIRECTORIES:
        found = _executable_in(directory)
        if found:
            return found
    for directory in _mythware_directories():
        found = _executable_in(directory)
        if found:
            return found
    for directory in _registered_directories():
        found = _executable_in(directory)
        if found:
            return found
    for directory in _service_directories():
        found = _executable_in(directory)
        if found:
            return found
    for path in running:
        if Path(path).is_file():
            return path
    raise RuntimeError(
        "没有找到学生端安装位置，可以在页面里选择或输入 StudentMain.exe 的完整路径"
    )


def _shell_execute(path):
    """调用 ``ShellExecuteW`` 打开程序，返回 ``HINSTANCE`` 转换后的错误值。

    学生端依赖正常的工作目录与启动方式，``ShellExecute`` 与在资源管理器里
    双击一致，也避免当前进程退出时把它一起带走。

    Returns:
        int: 大于 32 表示成功；0 到 32 是 ``ShellExecuteW`` 的错误码。
    """
    import ctypes
    from ctypes import wintypes

    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    shell32.ShellExecuteW.argtypes = [
        wintypes.HWND,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        ctypes.c_int,
    ]
    shell32.ShellExecuteW.restype = ctypes.c_void_p
    value = shell32.ShellExecuteW(
        None, "open", str(path), None, str(Path(path).parent), 1
    )
    return int(value or 0)


def _spawn(exe_path):
    """以独立进程启动学生端，返回启动结果。"""
    if sys.platform == "win32":
        error = _shell_execute(exe_path)
        # ShellExecuteW 的返回值大于 32 才表示成功，0~32 是错误码。
        if int(error or 0) > 32:
            return {
                "path": str(exe_path),
                "pid": 0,
                "code": 0,
                "output": "已请求启动",
                "success": True,
                "forced": False,
            }
        return {
            "path": str(exe_path),
            "pid": 0,
            "code": error,
            "output": "启动失败（ShellExecute 错误码 %d）" % error,
            "success": False,
            "forced": False,
        }
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
        subprocess, "CREATE_NEW_PROCESS_GROUP", 0
    )
    try:
        process = subprocess.Popen(
            [str(exe_path)],
            cwd=str(Path(exe_path).parent),
            creationflags=flags,
            close_fds=True,
        )
    except OSError as error:
        return {
            "path": str(exe_path),
            "pid": 0,
            "code": 1,
            "output": str(error),
            "success": False,
            "forced": False,
        }
    return {
        "path": str(exe_path),
        "pid": process.pid,
        "code": 0,
        "output": "已启动",
        "success": True,
        "forced": False,
    }


def _wait_for_start(before, timeout=START_TIMEOUT):
    """等待学生端进程出现，返回新出现的真身记录，超时返回空字典。

    只认同目录带 ``LibTDMaster.dll`` 或占用 4705 且不在操作前列表里的
    进程，避免把本来就在运行的同名进程当成启动结果。

    Args:
        before: 操作开始前的进程记录列表。
        timeout: 等待秒数。

    Returns:
        dict: 新出现的进程记录，超时为空字典。
    """
    known = {item["pid"] for item in before}
    deadline = time.monotonic() + timeout
    while True:
        for item in find_student_processes():
            if item["pid"] in known:
                continue
            if item["genuine"] or STUDENT_PORT in item["ports"]:
                return item
        if time.monotonic() >= deadline:
            return {}
        time.sleep(POLL_INTERVAL)


def start_student_process(exe_path=None, report=None, remember=True):
    """启动本机学生端，并确认进程真的起来了。

    Args:
        exe_path: 学生端主程序路径，None 表示自动查找。
        report: 可选的进度回调，供后台任务把提示写到界面。
        remember: 是否把用到的路径写进设置，下次直接复用。

    Returns:
        list[dict]: 启动结果，含 ``path``、``pid``、``code``、``output``、
        ``success`` 与 ``confirmed``。

    Raises:
        RuntimeError: 找不到学生端、已经有实例在跑或 ShellExecute 启动失败。
    """
    before = operable_student_processes()
    if before:
        raise RuntimeError("本机已经有学生端在运行，先结束再启动")
    resolved = find_student_executable(exe_path)
    if report:
        report("正在启动学生端：%s" % resolved)
    # 与上游 Rerun 一致：用 ShellExecute("open") 交给系统启动，是否弹 UAC
    # 由学生端自身的清单决定；不在启动前额外起提权助手。
    results = [_spawn(resolved)]
    started = _wait_for_start(before)
    for item in results:
        item["confirmed"] = bool(started)
        item.setdefault("path", resolved)
        if started:
            item["pid"] = started["pid"]
            item["output"] = "已启动，进程号 %d" % started["pid"]
            item["success"] = True
        elif item.get("success"):
            # 进程已经拉起但列表还没看到，按启动成功但未确认处理。
            item["output"] = "已请求启动，但没有检测到学生端进程"
    ok = any(item.get("success") for item in results)
    if remember and ok:
        save_executable(resolved)
    if report:
        if started:
            report("学生端已启动，进程号 %d" % started["pid"])
        elif not ok:
            report("启动失败，请查看运行日志")
    return results


def run_student_helper(arguments):
    """在提权后的助手进程里启动或结束学生端，并把结果写成 JSON 回传给主进程。

    Args:
        arguments: 形如 ``[目标, 结果文件路径]``，目标是逗号分隔的进程号或
            ``start=程序路径``；也兼容 ``[目标, STUDENT_RESULT_ARGUMENT,
            结果文件路径]`` 的三参数写法。

    Returns:
        int: 0 表示全部成功，1 表示有进程失败，2 表示参数不合法。
    """
    if len(arguments) == 3 and arguments[1] == STUDENT_RESULT_ARGUMENT:
        target, result_path = arguments[0], arguments[2]
    elif len(arguments) == 2 and arguments[1] != STUDENT_RESULT_ARGUMENT:
        target, result_path = arguments
    else:
        return 2
    if target.startswith("start="):
        results = [_spawn(target[len("start=") :])]
    else:
        try:
            wanted = [int(value) for value in target.split(",") if value.strip()]
        except ValueError:
            return 2
        if not wanted:
            return 2
        # 逐个结束而不是把整个 target 当成一个进程号：助手只拿到进程号，
        # 按进程号重新取一次进程记录，拿不到创建时间就按进程号直接结束。
        results = []
        for pid in wanted:
            entry = {"pid": pid, "creation": process_creation_time(pid)}
            results.append(_terminate(entry))
    try:
        Path(result_path).write_text(
            json.dumps({"results": results}, ensure_ascii=False), encoding="utf-8"
        )
    except OSError:
        return 1
    return 0 if all(item.get("success") for item in results) else 1
