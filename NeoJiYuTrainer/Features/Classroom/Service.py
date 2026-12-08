"""课堂助手业务层：识别课堂窗口、按设置批量修复并读取解锁密码。

本模块不依赖 Qt，界面服务与单元测试都直接调用这些函数。窗口的枚举与修复
全部由注入学生端进程的 ``NeoJiYuTrainerHooks.dll`` 完成（与上游做法一致），
桌面端只写开关、读快照，不直接调用 user32 改别人的窗口；没有启用课堂防护
时课堂窗口功能不可用。
"""

from NeoJiYuTrainer.Features.Classroom import Native
from NeoJiYuTrainer.Features.Classroom import Windows as windows
from NeoJiYuTrainer.Features.Classroom.Data import (
    DEFAULT_ALLOW_RUN,
    DEFAULT_ALLOW_TOP,
    DEFAULT_AUTO_REPAIR,
    DEFAULT_BAND_ALL_RUN,
    DEFAULT_GUARD_FLAGS,
    DEFAULT_HIDE_BLACK_SCREEN,
    DEFAULT_HIDE_CONTROL_WINDOW,
    DEFAULT_INCLUDE_FULLSCREEN,
    DEFAULT_INTERVAL,
    INTERVAL_RANGE,
    SETTINGS_ALLOW_RUN,
    SETTINGS_ALLOW_TOP,
    SETTINGS_AUTO_REPAIR,
    SETTINGS_BAND_ALL_RUN,
    SETTINGS_GUARD_FLAGS,
    SETTINGS_HIDE_BLACK_SCREEN,
    SETTINGS_HIDE_CONTROL_WINDOW,
    SETTINGS_HOST_INTERVAL,
    SETTINGS_INCLUDE_FULLSCREEN,
    SETTINGS_INTERVAL,
)
from NeoJiYuTrainer.Features.Settings.Service import advanced_options, portable_settings
from NeoJiYuTrainer.Features.Student.Service import (
    find_student_processes,
    is_operable_student,
)
from NeoJiYuTrainer.Shared.Logs import Runtime as runtime
from NeoJiYuTrainer.Shared.Resources import resource_path
from NeoJiYuTrainer.Shared.Settings import STATUS_NO_ERROR
from NeoJiYuTrainer.System.Windows import Guard as guard
from NeoJiYuTrainer.System.Windows import Process as process

_TRUE_VALUES = {"1", "true", "yes", "on"}


def _as_bool(value, default):
    """把设置文件里的布尔值（可能是字符串）转成 bool。"""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in _TRUE_VALUES
    return default


def _as_flags(value):
    """把设置里的防护位限制在已定义范围内。"""
    try:
        flags = int(value)
    except TypeError, ValueError:
        return DEFAULT_GUARD_FLAGS
    return flags & guard.GUARD_ALL


def _as_interval(value):
    """把轮询间隔夹到 1–10 秒，非法值回落到默认值。"""
    try:
        interval = int(value)
    except TypeError, ValueError:
        return DEFAULT_INTERVAL
    low, high = INTERVAL_RANGE
    return min(max(interval, low), high)


def _options_from_store(store):
    """从已加载的设置对象读出课堂助手全部选项。"""
    return {
        "auto_repair": _as_bool(
            store.value(SETTINGS_AUTO_REPAIR, DEFAULT_AUTO_REPAIR),
            DEFAULT_AUTO_REPAIR,
        ),
        "interval": _as_interval(store.value(SETTINGS_INTERVAL, DEFAULT_INTERVAL)),
        "allow_top": _as_bool(
            store.value(SETTINGS_ALLOW_TOP, DEFAULT_ALLOW_TOP), DEFAULT_ALLOW_TOP
        ),
        "include_fullscreen": _as_bool(
            store.value(SETTINGS_INCLUDE_FULLSCREEN, DEFAULT_INCLUDE_FULLSCREEN),
            DEFAULT_INCLUDE_FULLSCREEN,
        ),
        "hide_black_screen": _as_bool(
            store.value(SETTINGS_HIDE_BLACK_SCREEN, DEFAULT_HIDE_BLACK_SCREEN),
            DEFAULT_HIDE_BLACK_SCREEN,
        ),
        "guard_flags": _as_flags(
            store.value(SETTINGS_GUARD_FLAGS, DEFAULT_GUARD_FLAGS)
        ),
        "hide_control_window": _as_bool(
            store.value(SETTINGS_HIDE_CONTROL_WINDOW, DEFAULT_HIDE_CONTROL_WINDOW),
            DEFAULT_HIDE_CONTROL_WINDOW,
        ),
        "allow_run_operations": _as_bool(
            store.value(SETTINGS_ALLOW_RUN, DEFAULT_ALLOW_RUN), DEFAULT_ALLOW_RUN
        ),
        "band_all_run_operations": _as_bool(
            store.value(SETTINGS_BAND_ALL_RUN, DEFAULT_BAND_ALL_RUN),
            DEFAULT_BAND_ALL_RUN,
        ),
    }


def load_options(data_dir=None):
    """读取课堂助手设置。

    Args:
        data_dir: 数据目录，测试可指向临时目录；None 用默认数据目录。

    Returns:
        dict: ``auto_repair``、``interval``、``allow_top``、
        ``include_fullscreen`` 与 ``hide_black_screen``。
    """
    return _options_from_store(portable_settings(data_dir))


def save_option(key, value, data_dir=None):
    """写入一项课堂助手设置并立即落盘。

    Returns:
        dict: ``ok`` 是否保存成功，``message`` 为失败原因。
    """
    # 先把界面/命令行传进来的原始值夹到合法范围，INI 里才不会出现越界或
    # 非数字的 Interval；非法值按原有规则回落到默认。
    if key == SETTINGS_INTERVAL:
        value = _as_interval(value)
    elif key == SETTINGS_GUARD_FLAGS:
        value = _as_flags(value)
    store = portable_settings(data_dir)
    store.set_value(key, value)
    # 同一份设置对象内补齐宿主键并只落盘一次；此前这里会重新读盘两三次，
    # 还忽略了宿主键写入失败，界面会把失败报成成功。
    options = _options_from_store(store)
    ok = _write_host_values(store, options)
    Native.reload_settings()
    if key in (SETTINGS_INTERVAL, SETTINGS_AUTO_REPAIR):
        milliseconds = int(options["interval"]) * 1000 if options["auto_repair"] else 0
        Native.set_interval(milliseconds)
    return {
        "ok": ok,
        "message": store.message,
    }


def _write_host_values(store, options):
    """把宿主与注入端要读的关键项写进 store 并落盘。

    上游 TrainerWorker 与 Hook DLL 都读 ``JiYuTrainer.ini`` 的
    ``[JTSettings]``；本项目的主配置文件已经改成同名的 INI，这里只负责
    在保存课堂设置时把上游键补齐，并换算宿主要用的 ``CKInterval``。
    """
    interval = int(options["interval"]) * 1000 if options["auto_repair"] else 0
    values = (
        (SETTINGS_AUTO_REPAIR, options["auto_repair"]),
        (SETTINGS_INTERVAL, options["interval"]),
        (SETTINGS_INCLUDE_FULLSCREEN, options["include_fullscreen"]),
        (SETTINGS_ALLOW_TOP, options["allow_top"]),
        (SETTINGS_HIDE_BLACK_SCREEN, options["hide_black_screen"]),
        (SETTINGS_GUARD_FLAGS, options["guard_flags"]),
        (SETTINGS_HIDE_CONTROL_WINDOW, options["hide_control_window"]),
        (SETTINGS_ALLOW_RUN, options["allow_run_operations"]),
        (SETTINGS_BAND_ALL_RUN, options["band_all_run_operations"]),
        (SETTINGS_HOST_INTERVAL, interval),
    )
    for name, item in values:
        store.set_value(name, item)
    store.sync()
    if store.status() != STATUS_NO_ERROR:
        runtime.warning(
            "课堂助手",
            "写入宿主设置失败",
            "路径：%s；原因：%s" % (store.file_name(), store.message),
        )
        return False
    runtime.debug("课堂助手", "写入宿主设置成功", "路径：%s" % store.file_name())
    return True


def write_host_ini(data_dir=None):
    """把宿主与注入端要读的关键项补齐到设置文件。"""
    store = portable_settings(data_dir)
    return _write_host_values(store, _options_from_store(store))


def sync_repair_interval(data_dir=None):
    """把「自动看护间隔」下推给宿主的 CKInterval 定时器。

    上游在 ``InitSettings`` 里读 ``CKInterval`` 后 ``SetTimer``；这里同时写
    宿主的 INI，再让它重读，保证窗口规则与界面开关一致。
    """
    write_host_ini(data_dir)
    options = load_options(data_dir)
    milliseconds = int(options["interval"]) * 1000 if options["auto_repair"] else 0
    Native.reload_settings()
    return Native.set_interval(
        milliseconds
    )  # DLL 自检拒绝过的 PID：不是 StudentMain.exe 或同目录没有 LibTDMaster.dll。


# 记住后不再作为学生端目标，对应上游 hkb:wtf 的 PID 拉黑。
_invalid_targets = set()
_window_session = None


def student_pid(processes=None):
    """返回学生端进程号；优先采用同目录带 ``LibTDMaster.dll`` 的真身。"""
    rows = find_student_processes() if processes is None else processes
    # 已经退出的 PID 不再保留在拉黑表里，避免 PID 复用后误跳过新的学生端。
    _invalid_targets.intersection_update(int(row.get("pid", 0)) for row in rows)
    rows = [
        row
        for row in rows
        if int(row.get("pid", 0)) not in _invalid_targets and is_operable_student(row)
    ]
    if not rows:
        return 0
    genuine = [row for row in rows if row.get("genuine")]
    return int((genuine or rows)[0]["pid"])


def set_window_session(session):
    """登记当前注入的 Hook 会话，None 表示没有注入。

    Args:
        session: ``Guard.GuardSession``。界面在防护启动成功后登记，停止或
            退出时清空。
    """
    global _window_session
    _window_session = session


def window_session():
    """返回当前登记的会话，供界面与测试查询。"""
    return _window_session


def _session_for(pid, session=None):
    """挑出与 ``pid`` 匹配的会话；没有注入或进程不同时返回 None。"""
    active = _window_session if session is None else session
    if active is None:
        return None
    return active if int(getattr(active, "pid", 0)) == int(pid) else None


def _require_session(pid, session=None):
    """取与 ``pid`` 匹配的注入会话；没有则抛出可直接展示给用户的错误。"""
    if not pid:
        raise RuntimeError("没有找到学生端进程，课堂窗口功能需要学生端正在运行")
    active = _session_for(pid, session)
    if active is None:
        raise RuntimeError(
            "课堂窗口由注入学生端的 DLL 执行，请先在“课堂防护”里启用防护"
        )
    return active


def collect(pid, options, session=None):
    """按设置收集某进程的课堂窗口。

    只有 DLL 已经注入时才返回数据：枚举、判定与修复都在学生端进程内完成，
    未启用课堂防护时返回空列表。

    Args:
        pid: 学生端进程号。
        options: ``load_options`` 的返回值。
        session: 可选的注入会话，默认用界面上登记的那个。
    """
    active = _session_for(pid, session)
    if not pid or active is None:
        return []
    return windows.dll_snapshot(
        active,
        pid,
        options["allow_top"],
        options["hide_black_screen"],
        options["include_fullscreen"],
    )


def snapshot(data_dir=None):
    """一次拿到页面需要的全部状态。

    Returns:
        dict: ``supported`` 当前系统是否支持窗口操作，``injected`` 课堂防护
        是否已注入，``student_running`` 是否有学生端进程，``student_pid``
        选中的进程号，``windows`` 窗口列表，``options`` 当前设置。
    """
    options = load_options(data_dir)
    processes = find_student_processes()
    pid = student_pid(processes)
    active = _session_for(pid)
    return {
        "supported": windows.available(),
        "injected": active is not None,
        "student_running": bool(processes),
        "student_pid": pid,
        "windows": collect(pid, options, active),
        "options": options,
    }


def repair(data_dir=None, options=None, session=None):
    """立即修复所有需要处理的课堂窗口。

    由 DLL 在学生端进程内改样式，极域再也改不回去。

    Returns:
        dict: ``repaired`` 改动数量，``windows`` 修复后的窗口列表，
        ``student_pid`` 学生端进程号。
    """
    options = options if options is not None else load_options(data_dir)
    pid = student_pid()
    active = _require_session(pid, session)
    repaired = Native.repair_windows()
    if repaired < 0:
        repaired = windows.dll_repair(
            active,
            pid,
            options["allow_top"],
            options["hide_black_screen"],
            options["include_fullscreen"],
        )
    return {
        "repaired": repaired,
        "windows": collect(pid, options, active),
        "student_pid": pid,
    }


def auto_tick(data_dir=None, include_windows=False):
    """自动看护的一次轮询，关闭看护或没有注入时直接返回。

    Args:
        data_dir: 数据目录。
        include_windows: 是否顺带采集窗口快照。界面自动看护只需要累计修复数，
            默认不采集，避免每 3 秒在目标进程创建一次远程线程。

    Returns:
        dict: ``repaired`` 改动数量，``enabled`` 看护是否开启；显式要求时
        额外带 ``windows`` 与 ``student_pid``。
    """
    options = load_options(data_dir)
    if not options["auto_repair"]:
        return {"repaired": 0, "enabled": False}
    pid = student_pid()
    active = _session_for(pid)
    if active is None:
        return {"repaired": 0, "enabled": True}
    # 重扫由宿主按 CKInterval 自己跑，这里只把累计数取走给界面。
    repaired = Native.take_window_count()
    result = {"repaired": repaired, "enabled": True}
    if include_windows:
        result["windows"] = collect(pid, options, active)
        result["student_pid"] = pid
    return result


def toggle_fake_full(enabled, data_dir=None):
    """开关假全屏。

    上游只在极域已经锁屏/锁键时才允许进入假全屏；宿主没有启动时退回
    注入端直接铺满，保留没有宿主时的可用性。

    Args:
        enabled: True 把广播窗口铺满并置顶，False 还原成居中窗口。

    Returns:
        dict: ``enabled`` 目标状态，``windows`` 操作后的窗口列表。
    """
    options = load_options(data_dir)
    pid = student_pid()
    active = _require_session(pid)
    if Native.available() and Native.running():
        actual = Native.fake_full(enabled)
        if enabled and not actual:
            raise RuntimeError("极域尚未锁屏/锁键，按上游规则不能开启假全屏")
    else:
        windows.dll_set_fake_full(
            active,
            pid,
            enabled,
            options["allow_top"],
            options["hide_black_screen"],
            options["include_fullscreen"],
        )
    return {
        "enabled": bool(enabled),
        "windows": collect(pid, options, active),
        "student_pid": pid,
    }


def set_topmost(enabled, data_dir=None):
    """批量设置广播窗口置顶。"""
    options = load_options(data_dir)
    pid = student_pid()
    active = _require_session(pid)
    if Native.available() and Native.running():
        actual = Native.topmost(enabled)
        if enabled and not actual:
            raise RuntimeError("没有可置顶的广播窗口，请先刷新课堂窗口")
    else:
        windows.dll_set_topmost(
            active,
            pid,
            enabled,
            options["allow_top"],
            options["hide_black_screen"],
            options["include_fullscreen"],
        )
    return {
        "topmost": bool(enabled),
        "windows": collect(pid, options, active),
    }


def uninstall_net_filter():
    """停止并删除极域安装的 TDNetFilter 网络过滤驱动。

    走 ``NeoJiYuTrainerHostX64.dll`` 里照搬自上游的
    ``TrainerWorkerInternal::UnLoadNetFilterDriver``；宿主没起来时返回提示，
    不再保留本进程的服务控制实现。

    Returns:
        dict: ``ok`` 是否成功，``message`` 给界面显示的说明。
    """
    if not Native.available():
        return {
            "ok": False,
            "message": Native.missing_message() or "课堂助手原生组件不可用",
        }
    if Native.unload_net_filter():
        return {"ok": True, "message": "已停止并删除 TDNetFilter 服务"}
    return {
        "ok": False,
        "message": "没有找到可卸载的 TDNetFilter，或当前权限不足；详情见宿主提示",
    }


def read_password(force=False):
    """读取极域解锁密码，完全走上游的 ``ReadTopDomanPassword``。

    Args:
        force: 为真时跳过明文，直接按 Knock1 解密，对应上游界面的
            “强制 Knock 解密”。

    Returns:
        dict: ``password`` 明文（读不到为空串）、``source`` 为 ``plain``
        或 ``knock``、``error`` 失败原因。
    """
    if not Native.available():
        return {
            "password": "",
            "source": "knock" if force else "auto",
            "error": Native.missing_message(),
        }
    text = Native.password(bool(force))
    if text:
        return {
            "password": text,
            "source": "knock" if force else "auto",
            "error": "",
        }
    return {
        "password": "",
        "source": "knock" if force else "auto",
        "error": "没有读到解锁密码",
    }


def _guard_dll(pid):
    """按学生端位数选择课堂防护 DLL，并确认资源存在。"""
    name = "GuardX86.dll" if guard.is_32bit(pid) else "GuardX64.dll"
    path = resource_path("Native", name)
    if not path.is_file():
        raise RuntimeError(f"缺少课堂防护组件：{name}")
    return path


# 上游会把同一个钩子 DLL 也注入这两个进程：MasterHelper 是极域的教师端助手，
# ProcHelper64 是它的 64 位辅助进程，两者都会转发关机、结束进程一类的命令。
MASTER_HELPER_NAME = "MasterHelper.exe"
PROC_HELPER_NAME = "ProcHelper64.exe"


def _helper_pids(names):
    """按映像名找注入目标，返回 ``(pid, 映像名)``；失败时返回空列表。"""
    try:
        rows = process.list_processes(include_path=False)
    except OSError:
        return []
    wanted = {name.casefold() for name in names}
    seen = []
    for row in rows:
        name = str(row.get("name") or "")
        if name.casefold() in wanted:
            pid = int(row["pid"])
            if pid > 0 and all(item[0] != pid for item in seen):
                seen.append((pid, name))
    return seen


def guard_extend(data_dir=None):
    """把设置里与钩子策略相关的开关折算成策略扩展位。

    与上游对齐：``AutoForceKill`` 打开时才让注入端在失联后自动重启主程序
    并退出，默认关闭时弹三选一对话框；``ForceDisableWatchDog`` 只停心跳。
    """
    advanced = advanced_options(data_dir)
    extend = 0
    # 上游 AutoForceKill：失联自动 -r2 并自杀，默认关闭。
    if advanced.get("auto_force_kill"):
        extend |= guard.GUARD_EXT_FORCE_KILL
    # 显式爆破（guard --boom、强制卸载）不依赖用户开关，始终允许注入端自杀。
    extend |= guard.GUARD_EXT_AUTO_FORCE_KILL
    if advanced.get("disable_watchdog"):
        extend |= guard.GUARD_EXT_DISABLE_WATCHDOG
    options = load_options(data_dir)
    if options.get("hide_control_window", DEFAULT_HIDE_CONTROL_WINDOW):
        extend |= guard.GUARD_EXT_DO_NOT_SHOW_WINDOW
    if options.get("allow_run_operations", DEFAULT_ALLOW_RUN):
        extend |= guard.GUARD_EXT_ALLOW_RUN
    if options.get("band_all_run_operations", DEFAULT_BAND_ALL_RUN):
        extend |= guard.GUARD_EXT_BAND_ALL_RUN
    return extend


def _inject_targets(data_dir=None):
    """列出本轮要注入的进程号：学生端在前，可选的助手进程在后。"""
    targets = []
    pid = student_pid()
    if pid:
        targets.append((pid, "学生端"))
    options = advanced_options(data_dir)
    names = []
    if options.get("inject_master_helper"):
        names.append(MASTER_HELPER_NAME)
    if options.get("inject_proc_helper"):
        names.append(PROC_HELPER_NAME)
    if names:
        for helper_pid, helper_name in _helper_pids(names):
            if helper_pid not in [item[0] for item in targets]:
                targets.append((helper_pid, helper_name))
    return targets


def start_guard(flags, data_dir=None):
    """向学生端（以及可选的助手进程）注入课堂防护 DLL。

    Args:
        flags: ``GUARD_ITEMS`` 中各项按位或出的防护位。
        data_dir: 数据目录；用来读高级配置里的注入开关与看门狗设置。

    Returns:
        dict: ``pid`` 学生端进程号、``flags`` 防护位、``extend`` 扩展位、
        ``session`` 学生端会话（供停止时使用）、``sessions`` 全部会话与
        ``inject_mode`` 实际使用的注入方式。
        助手进程注入失败只降级为不注入，不影响学生端那条会话。
    """
    if not guard.supported():
        raise RuntimeError("当前系统不支持课堂防护")
    pid = student_pid()
    if not pid:
        raise RuntimeError("学生端未运行，无法启用课堂防护")
    masked = int(flags) & guard.GUARD_ALL
    extend = guard_extend(data_dir)
    mode = advanced_options(data_dir).get("inject_mode")
    session = guard.GuardSession(pid, str(_guard_dll(pid)), mode)
    try:
        session.start(masked, extend)
    except guard.InvalidGuardTarget as error:
        _invalid_targets.add(pid)
        raise RuntimeError(
            "进程 %d 不是极域主程序（StudentMain.exe/StudentMain64.exe），"
            "或同目录缺少 LibTDMaster.dll，已拉黑" % pid
        ) from error
    sessions = [session]
    skipped = []
    for target_pid, label in _inject_targets(data_dir):
        if target_pid == pid:
            continue
        try:
            extra = guard.GuardSession(
                target_pid, str(_guard_dll(target_pid)), mode, role="helper"
            )
            extra.start(masked, extend)
        except Exception as error:
            skipped.append("%s（进程 %d）：%s" % (label, target_pid, error))
            continue
        sessions.append(extra)
    return {
        "pid": pid,
        "flags": masked,
        "extend": extend,
        "session": session,
        "sessions": sessions,
        "skipped": skipped,
        "inject_mode": session.inject_mode,
    }


def _session_list(session):
    """把单个会话或会话列表统一成列表，顺手滤掉空值。"""
    if session is None:
        return []
    items = session if isinstance(session, (list, tuple)) else [session]
    return [item for item in items if item is not None]


def stop_guard(session):
    """卸载课堂防护并释放目标进程中的 DLL。

    ``session`` 可以是单个会话，也可以是 ``start_guard`` 返回的会话列表。
    """
    for item in _session_list(session):
        item.stop()


def boom_guard(session):
    """通知注入的 DLL 走失联自杀路径。

    对应来源项目调试台的“病毒端强制爆破”：DLL 收到通知后按同样的失联流程
    退出，用于验证防护在没有桌面端时会不会自己收尾。这里只发通知，不卸载。

    Args:
        session: ``start_guard`` 返回的会话或会话列表。

    Returns:
        int: 成功通知到的会话数。
    """
    count = 0
    for item in _session_list(session):
        if item.boom():
            count += 1
    return count


def force_stop_guard(session):
    """强制卸载注入端：先爆破，再逐条卸载并释放 DLL。

    与 :func:`stop_guard` 的区别是不抛异常：目标进程卡死或 DLL 拒绝卸载时
    继续处理其余会话，最后仍然把本地句柄清干净，对应来源项目调试台的
    “爆破并强制卸载全部注入”。

    Args:
        session: ``start_guard`` 返回的会话或会话列表。

    Returns:
        dict: ``boomed`` 爆破成功数、``stopped`` 处理的会话数。
    """
    boomed = 0
    sessions = _session_list(session)
    for item in sessions:
        if item.force_stop():
            boomed += 1
    return {"boomed": boomed, "stopped": len(sessions)}


def attach_guard(pid=None, data_dir=None):
    """连接到已经注入的 Guard DLL，供 CLI 停止/爆破/查询。"""
    target = int(pid or student_pid())
    if not target:
        raise RuntimeError("没有找到学生端进程")
    session = guard.GuardSession(target, str(_guard_dll(target)))
    session.attach()
    return session


def attach_guard_sessions(data_dir=None):
    """连接学生端与已注入助手的全部会话，供 CLI 停止/爆破使用。

    目标按当前注入设置枚举；没有加载 Guard DLL 的目标会跳过，不报错。
    """
    sessions = []
    for target, label in _inject_targets(data_dir):
        role = "student" if label == "学生端" else "helper"
        try:
            session = guard.GuardSession(target, str(_guard_dll(target)), role=role)
            session.attach(role=role)
        except OSError, RuntimeError, ValueError:
            continue
        sessions.append(session)
    return sessions


def stop_guard_pid(pid=None, data_dir=None):
    """停止并卸载指定学生端里已经注入的 Guard DLL。"""
    session = attach_guard(pid, data_dir)
    session.stop()
    return int(session.pid)


def guard_status(pid=None):
    """返回已注入 Guard DLL 的状态，供 CLI 输出。"""
    target = int(pid or student_pid())
    if not target:
        return {"pid": 0, "loaded": False, "heartbeat": None}
    name = "GuardX86.dll" if guard.is_32bit(target) else "GuardX64.dll"
    try:
        loaded = bool(guard._module_base(target, name))
    except OSError, RuntimeError:
        loaded = False
    heartbeat = None
    if loaded:
        try:
            channel = guard.HeartbeatChannel(target)
            try:
                heartbeat = channel.read()
            finally:
                channel.close()
        except OSError, RuntimeError:
            heartbeat = None
    return {"pid": target, "loaded": loaded, "heartbeat": heartbeat}
