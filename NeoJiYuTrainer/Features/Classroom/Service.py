"""课堂助手业务层：课堂防护、假全屏与解锁密码。

本模块不依赖 Qt，界面服务与单元测试都直接调用这些函数。窗口的枚举与修复
全部由常驻的 ``NeoJiYuTrainerHost`` 完成（与上游 TrainerWorker 一致），
不再经过注入端 DLL，也不依赖课堂防护是否启用。
"""

import sys
import threading
from contextlib import suppress

from NeoJiYuTrainer.Features.Classroom import Native, StartupHook
from NeoJiYuTrainer.Features.Classroom.Data import (
    DEFAULT_ALLOW_RUN,
    DEFAULT_ALLOW_TOP,
    DEFAULT_AUTO_REPAIR,
    DEFAULT_BAND_ALL_RUN,
    DEFAULT_GUARD_FLAGS,
    DEFAULT_HIDE_CONTROL_WINDOW,
    DEFAULT_INCLUDE_FULLSCREEN,
    DEFAULT_INTERVAL,
    INTERVAL_RANGE,
    SETTINGS_ALLOW_RUN,
    SETTINGS_ALLOW_TOP,
    SETTINGS_AUTO_REPAIR,
    SETTINGS_BAND_ALL_RUN,
    SETTINGS_GUARD_FLAGS,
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
_FALSE_VALUES = {"0", "false", "no", "off"}


def _as_bool(value, default):
    """把设置文件里的布尔值（可能是字符串）转成 bool。"""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        text = value.strip().lower()
        if text in _TRUE_VALUES:
            return True
        if text in _FALSE_VALUES:
            return False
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
        ``include_fullscreen`` 与 ``guard_flags`` 等课堂助手设置。
    """
    options = _options_from_store(portable_settings(data_dir))
    options["startup_hook"] = bool(advanced_options(data_dir).get("startup_hook"))
    return options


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
        # 自动修复关闭时把 CKInterval 写 0，宿主据此停掉窗口扫描定时器；
        # 只改间隔而不管开关会把“关闭”又变成默认的 3 秒。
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
        (SETTINGS_INCLUDE_FULLSCREEN, options["include_fullscreen"]),
        (SETTINGS_ALLOW_TOP, options["allow_top"]),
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


def set_startup_hook(enabled, data_dir=None):
    """启用或关闭学生端启动时自动加载防护。

    Returns:
        dict: ``ok``、``message`` 与保存后的 ``enabled``。
    """
    return StartupHook.set_enabled(bool(enabled), data_dir)


def ensure_startup_hook(data_dir=None):
    """程序启动时按设置修复或恢复自加载通道。"""
    return StartupHook.ensure(data_dir)


def sync_repair_interval(data_dir=None):
    """把「自动看护间隔」下推给宿主的 CKInterval 定时器。

    上游在 ``InitSettings`` 里读 ``CKInterval`` 后 ``SetTimer``；这里同时写
    宿主的 INI，再让它重读，保证窗口规则与界面开关一致。
    """
    write_host_ini(data_dir)
    options = load_options(data_dir)
    milliseconds = int(options["interval"]) * 1000 if options["auto_repair"] else 0
    Native.reload_settings()
    return Native.set_interval(milliseconds)


# 记住后不再作为学生端目标，对应上游 hkb:wtf 的拉黑；值为进程创建时间，
# 用来识别 PID 被新进程复用的情况。界面探针与后台动作会并发访问，需加锁。
_invalid_targets = {}
_invalid_lock = threading.Lock()


def _creation_time(row):
    """读取进程记录里的创建时间，缺失时返回 0。"""
    return int(row.get("creation") or 0)


def student_pid(processes=None):
    """返回学生端进程号；优先采用同目录带 ``LibTDMaster.dll`` 的真身。"""
    rows = find_student_processes() if processes is None else processes
    # 已经退出的 PID 不再保留；同一 PID 被新进程复用时也解除拉黑，避免
    # 新启动的学生端被旧目标的拉黑记录误跳过。
    current = {}
    for row in rows:
        pid = int(row.get("pid", 0))
        current.setdefault(pid, []).append(_creation_time(row))
    with _invalid_lock:
        for pid in list(_invalid_targets):
            if pid not in current:
                _invalid_targets.pop(pid, None)
                continue
            recorded = _invalid_targets[pid]
            # 记录为 0 表示拉黑时没读到创建时间；新进程创建时间已知时
            # 也解除，避免 PID 复用后永久跳过真正的新学生端。
            if current[pid] and all(
                creation and creation != recorded for creation in current[pid]
            ):
                _invalid_targets.pop(pid, None)
        blocked = set(_invalid_targets)
    rows = [
        row
        for row in rows
        if int(row.get("pid", 0)) not in blocked and is_operable_student(row)
    ]
    if not rows:
        return 0
    genuine = [row for row in rows if row.get("genuine")]
    return int((genuine or rows)[0]["pid"])


def toggle_fake_full(data_dir=None):
    """翻转假全屏；与上游 SwitchFakeFull 一样由宿主判断锁屏/锁键状态。"""
    if not Native.available():
        raise RuntimeError(Native.missing_message() or "课堂助手原生组件不可用")
    return {"enabled": bool(Native.toggle_fake_full())}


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
    # 显式爆破/强制卸载由 JiyuGuardBoom 导出直接触发，不再依赖策略位；
    # GUARD_EXT_AUTO_FORCE_KILL 保留给旧调用方，DLL 不再读取。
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


def _inject_targets(data_dir=None, student=None):
    """列出本轮要注入的进程号：学生端在前，可选的助手进程在后。"""
    targets = []
    pid = int(student or student_pid() or 0)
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
    # 目标列表不依赖注入结果，先算好；枚举失败时还没有任何会话，不会
    # 出现“界面报失败、学生端里却已经装了防护”的泄漏状态。
    targets = _inject_targets(data_dir, student=pid)
    session = guard.GuardSession(pid, str(_guard_dll(pid)), mode)
    # 注入后把主程序与 INI 路径送进目标进程，DLL 才能按 INI 读策略并把
    # 钩子失败日志落到数据目录；源码运行时 sys.executable 是 python.exe，
    # DLL 会改用 INI 所在目录作为白名单目录。
    ini_path = portable_settings(data_dir).file_name()
    try:
        session.start(masked, extend, main_exe=sys.executable, ini_path=ini_path)
    except guard.InvalidGuardTarget as error:
        creation = None
        with suppress(OSError, RuntimeError):
            creation = process.process_creation_time(pid)
        with _invalid_lock:
            _invalid_targets[pid] = int(creation or 0)
        raise RuntimeError(
            "进程 %d 不是极域主程序（StudentMain.exe/StudentMain64.exe），"
            "或同目录缺少 LibTDMaster.dll，已拉黑" % pid
        ) from error
    sessions = [session]
    skipped = []
    try:
        for target_pid, label in targets:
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
    except BaseException:
        for item in sessions:
            with suppress(Exception):
                item.stop()
        raise
    return {
        "pid": pid,
        "flags": masked,
        "extend": extend,
        "session": session,
        "sessions": sessions,
        "skipped": skipped,
        "inject_mode": session.inject_mode,
        "inject_path": session.inject_path,
        "status": session.status(),
    }


def _session_list(session):
    """把单个会话或会话列表统一成列表，顺手滤掉空值。"""
    if session is None:
        return []
    items = session if isinstance(session, (list, tuple)) else [session]
    return [item for item in items if item is not None]


def stop_guard(session):
    """卸载课堂防护钩子并释放本地会话。

    ``session`` 可以是单个会话，也可以是 ``start_guard`` 返回的会话列表。
    DLL 映射保留在目标进程中到学生端退出，避免卸载时仍有回调在飞。
    """
    for item in _session_list(session):
        item.stop()


def force_stop_guard(session):
    """强制卸载注入端：先爆破，再逐条卸载并释放本地会话。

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
    """返回已注入 Guard DLL 的状态，供 CLI 与界面输出。"""
    empty = {
        "pid": 0,
        "loaded": False,
        "heartbeat": None,
        "status": None,
        "hooked": 0,
        "failed": 0,
        "flags": 0,
        "reserved": 0,
        "policy_source": "",
    }
    target = int(pid or student_pid())
    if not target:
        return empty
    try:
        own_name = "GuardX86.dll" if guard.is_32bit(target) else "GuardX64.dll"
    except OSError, RuntimeError:
        # 进程刚退出或无法查询位数：按未加载处理，不能把 CLI 打崩。
        return empty
    loaded = False
    owned_base = guard.guard_module_base(target)
    if owned_base and guard._module_at(target, owned_base):
        loaded = True
    if not loaded:
        try:
            loaded = bool(guard._module_base(target, own_name))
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
    status = None
    if loaded:
        try:
            channel = guard.StatusChannel(target)
            try:
                status = channel.read()
            finally:
                channel.close()
        except OSError, RuntimeError:
            status = None
    result = {"pid": target, "loaded": loaded, "heartbeat": heartbeat, "status": status}
    if status is not None:
        result.update(
            {
                "hooked": status["hooked"],
                "failed": status["failed"],
                "flags": status["flags"],
                "reserved": status["reserved"],
                "policy_source": status["source_label"],
            }
        )
    return result
