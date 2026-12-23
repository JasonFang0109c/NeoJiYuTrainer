// SPDX-License-Identifier: MIT
//! 无界面原生宿主的 C ABI 导出层。
//!
//! 导出名、参数顺序与上游课堂助手接口保持一致，供 Python 侧通过 ctypes 调用。

// x86 导出改用 export_name 恢复 __stdcall 修饰名，rustc 不再像 no_mangle 那样豁免蛇形命名。
#![cfg_attr(target_arch = "x86", allow(non_snake_case))]

#[path = "App.rs"]
mod app;
#[path = "AppPublic.rs"]
mod app_public;
#[path = "Logger.rs"]
mod logger;
#[path = "MsgCenter.rs"]
mod msg_center;
#[path = "NtHlp.rs"]
mod nt_hlp;
#[path = "PathHelper.rs"]
mod path_helper;
#[path = "PeHelper.rs"]
mod pe_helper;
#[path = "RegHlp.rs"]
mod reg_hlp;
#[path = "SettingHlp.rs"]
mod setting_hlp;
#[path = "StringHlp.rs"]
mod string_hlp;
#[path = "StringSplit.rs"]
mod string_split;
#[path = "SysHlp.rs"]
mod sys_hlp;
#[path = "TrainerWorker.rs"]
mod trainer_worker;

#[path = "GuardChannel.rs"]
mod guard_channel;
#[path = "GuardMessage.rs"]
mod guard_message;
#[path = "GuardPe.rs"]
mod guard_pe;
#[path = "GuardRemote.rs"]
mod guard_remote;
#[path = "PortsHlp.rs"]
mod ports_hlp;
#[path = "PrivilegeHlp.rs"]
mod privilege_hlp;
#[path = "ProcessHlp.rs"]
mod process_hlp;
#[path = "JiYuSystemApi.rs"]
mod system_api;
#[path = "SystemHlp.rs"]
mod system_hlp;

use crate::string_hlp::from_wide_ptr;
use std::ffi::c_void;
use std::os::raw::{c_int, c_long};

static VERSION: [u16; 4] = [b'1' as u16, b'.' as u16, b'0' as u16, 0];

fn classroom_running() -> c_int {
    if app::host_call_custom(14, 0, 0) != 0 {
        1
    } else {
        0
    }
}

fn ensure_started_with_init() {
    if !app::host_ready() {
        app::create_host();
        app::set_data_dir_value(None);
        app::start_host_worker();
        app::host_call_custom(1, 0, 0);
    }
}

/// 返回原生宿主版本号（UTF-16、NUL 结尾的静态字符串）。
///
/// # Safety
/// 返回静态只读指针，调用方不得写入或释放。
#[cfg_attr(target_arch = "x86", unsafe(export_name = "_JiyuTrainerVersion@0"))]
#[cfg_attr(not(target_arch = "x86"), unsafe(no_mangle))]
pub unsafe extern "system" fn JiyuTrainerVersion() -> *const u16 {
    VERSION.as_ptr()
}

/// 创建宿主并设置数据目录。
///
/// # Safety
/// `data_dir` 可为空，或指向以 NUL 结尾的 UTF-16 字符串。
#[cfg_attr(target_arch = "x86", unsafe(export_name = "_JiyuTrainerInit@4"))]
#[cfg_attr(not(target_arch = "x86"), unsafe(no_mangle))]
pub unsafe extern "system" fn JiyuTrainerInit(data_dir: *const u16) -> c_int {
    app::create_host();
    let dir = if data_dir.is_null() {
        None
    } else {
        // SAFETY: 调用方按契约提供以 NUL 结尾的宽字符串。
        Some(unsafe { from_wide_ptr(data_dir) })
    };
    app::set_data_dir_value(dir.as_deref());
    if app::is_initialized() { 1 } else { 0 }
}

/// 设置注入学生端使用的 Hook DLL 路径。
///
/// # Safety
/// `dll_path` 可为空，或指向以 NUL 结尾的 UTF-16 路径字符串。
#[cfg_attr(
    target_arch = "x86",
    unsafe(export_name = "_JiyuTrainerSetHookerPath@4")
)]
#[cfg_attr(not(target_arch = "x86"), unsafe(no_mangle))]
pub unsafe extern "system" fn JiyuTrainerSetHookerPath(dll_path: *const u16) {
    app::create_host();
    let path = if dll_path.is_null() {
        None
    } else {
        // SAFETY: 调用方按契约提供以 NUL 结尾的宽字符串。
        Some(unsafe { from_wide_ptr(dll_path) })
    };
    app::set_hooker_path_value(path.as_deref());
}

/// 初始化宿主线程并执行一次课堂助手初始化。
///
/// # Safety
/// `data_dir` 与 `hooker` 可为空，非空时必须是以 NUL 结尾的 UTF-16 字符串。
#[cfg_attr(target_arch = "x86", unsafe(export_name = "_JiyuClassroomInit@8"))]
#[cfg_attr(not(target_arch = "x86"), unsafe(no_mangle))]
pub unsafe extern "system" fn JiyuClassroomInit(
    data_dir: *const u16,
    hooker: *const u16,
) -> c_int {
    app::create_host();
    if data_dir.is_null() {
        app::set_data_dir_value(None);
    } else {
        // SAFETY: 调用方按契约提供以 NUL 结尾的宽字符串。
        let dir = unsafe { from_wide_ptr(data_dir) };
        app::set_data_dir_value(Some(&dir));
    }
    if !hooker.is_null() {
        // SAFETY: 调用方按契约提供以 NUL 结尾的宽字符串。
        let path = unsafe { from_wide_ptr(hooker) };
        app::set_hooker_path_value(Some(&path));
    }
    app::start_host_worker();
    app::host_call_custom(1, 0, 0);
    if app::host_ready() { 1 } else { 0 }
}

/// 启动宿主并开启课堂助手定时器。
///
/// # Safety
/// 无指针参数；调用方应确保宿主句柄已通过 `JiyuClassroomInit` 或本函数创建。
#[cfg_attr(target_arch = "x86", unsafe(export_name = "_JiyuClassroomStart@0"))]
#[cfg_attr(not(target_arch = "x86"), unsafe(no_mangle))]
pub unsafe extern "system" fn JiyuClassroomStart() -> c_int {
    app::create_host();
    app::set_data_dir_value(None);
    app::start_host_worker();
    app::host_call_custom(1, 0, 0);
    app::host_call_custom(2, 0, 0);
    classroom_running()
}

/// 把目标学生端 PID 登记到宿主状态，供命令行卸载/调试命令定位目标。
///
/// # Safety
/// 无指针参数；调用方通过 C ABI 传递有效进程号。
#[cfg_attr(target_arch = "x86", unsafe(export_name = "_JiyuClassroomAttach@4"))]
#[cfg_attr(not(target_arch = "x86"), unsafe(no_mangle))]
pub unsafe extern "system" fn JiyuClassroomAttach(pid: u32) -> c_int {
    if !app::host_ready() {
        return 0;
    }
    let result = app::host_call_custom(18, pid as usize, 0);
    if result != 0 { 1 } else { 0 }
}

/// 清除宿主登记的受控目标。
///
/// # Safety
/// 无指针参数；只能在宿主就绪后调用，内部会检查就绪状态。
#[cfg_attr(target_arch = "x86", unsafe(export_name = "_JiyuClassroomDetach@0"))]
#[cfg_attr(not(target_arch = "x86"), unsafe(no_mangle))]
pub unsafe extern "system" fn JiyuClassroomDetach() {
    if app::host_ready() {
        app::host_call_custom(19, 0, 0);
    }
}

/// 把主程序路径与 INI 路径发送给注入端。
///
/// # Safety
/// 无指针参数；调用方应先确保宿主已经初始化。
#[cfg_attr(target_arch = "x86", unsafe(export_name = "_JiyuClassroomAnnounce@0"))]
#[cfg_attr(not(target_arch = "x86"), unsafe(no_mangle))]
pub unsafe extern "system" fn JiyuClassroomAnnounce() -> c_int {
    if !app::host_ready() {
        return 0;
    }
    let result = app::host_call_custom(17, 0, 0);
    if result != 0 { 1 } else { 0 }
}

/// 让宿主重新读取课堂助手设置。
///
/// # Safety
/// 无指针参数；调用方应先确保宿主已经初始化。
#[cfg_attr(
    target_arch = "x86",
    unsafe(export_name = "_JiyuClassroomReloadSettings@0")
)]
#[cfg_attr(not(target_arch = "x86"), unsafe(no_mangle))]
pub unsafe extern "system" fn JiyuClassroomReloadSettings() -> c_int {
    if !app::host_ready() {
        return 0;
    }
    let result = app::host_call_custom(20, 0, 0);
    if result != 0 { 1 } else { 0 }
}

/// 停止课堂助手定时器并返回当前运行状态。
///
/// # Safety
/// 无指针参数；可在宿主线程未创建时调用。
#[cfg_attr(target_arch = "x86", unsafe(export_name = "_JiyuClassroomStop@0"))]
#[cfg_attr(not(target_arch = "x86"), unsafe(no_mangle))]
pub unsafe extern "system" fn JiyuClassroomStop() -> c_int {
    app::host_call_custom(3, 0, 0);
    classroom_running()
}

/// 查询课堂助手定时器是否在运行。
///
/// # Safety
/// 无指针参数；内部会检查宿主窗口是否有效。
#[cfg_attr(target_arch = "x86", unsafe(export_name = "_JiyuClassroomRunning@0"))]
#[cfg_attr(not(target_arch = "x86"), unsafe(no_mangle))]
pub unsafe extern "system" fn JiyuClassroomRunning() -> c_int {
    classroom_running()
}

/// 返回最近一次上报的学生端进程号。
///
/// # Safety
/// 无指针参数；返回缓存的进程号，不访问指针。
#[cfg_attr(
    target_arch = "x86",
    unsafe(export_name = "_JiyuClassroomStudentPid@0")
)]
#[cfg_attr(not(target_arch = "x86"), unsafe(no_mangle))]
pub unsafe extern "system" fn JiyuClassroomStudentPid() -> c_long {
    app::host_pid() as c_long
}

/// 查询宿主是否已经控制学生端。
///
/// # Safety
/// 无指针参数；读取宿主原子状态。
#[cfg_attr(
    target_arch = "x86",
    unsafe(export_name = "_JiyuClassroomControlled@0")
)]
#[cfg_attr(not(target_arch = "x86"), unsafe(no_mangle))]
pub unsafe extern "system" fn JiyuClassroomControlled() -> c_int {
    if app::controlled() { 1 } else { 0 }
}

/// 结束当前学生端进程；优先尝试远程防护退出，再走原生终止。
///
/// # Safety
/// 无指针参数；会向宿主线程投递结束请求。
#[cfg_attr(target_arch = "x86", unsafe(export_name = "_JiyuClassroomKill@0"))]
#[cfg_attr(not(target_arch = "x86"), unsafe(no_mangle))]
pub unsafe extern "system" fn JiyuClassroomKill() -> c_int {
    ensure_started_with_init();
    if app::host_call_custom(4, 0, 0) != 0 {
        1
    } else {
        0
    }
}

/// 重新启动学生端。
///
/// # Safety
/// 无指针参数；会向宿主线程投递启动请求。
#[cfg_attr(target_arch = "x86", unsafe(export_name = "_JiyuClassroomRerun@0"))]
#[cfg_attr(not(target_arch = "x86"), unsafe(no_mangle))]
pub unsafe extern "system" fn JiyuClassroomRerun() -> c_int {
    ensure_started_with_init();
    if app::host_call_custom(5, 0, 0) != 0 {
        1
    } else {
        0
    }
}

/// 翻转假全屏状态：1 表示已开启，2 表示已关闭，0 表示未锁屏/锁键无法开启。
///
/// # Safety
/// 无指针参数；会向宿主线程投递翻转请求。
#[cfg_attr(target_arch = "x86", unsafe(export_name = "_JiyuClassroomFakeFull@0"))]
#[cfg_attr(not(target_arch = "x86"), unsafe(no_mangle))]
pub unsafe extern "system" fn JiyuClassroomFakeFull() -> c_int {
    ensure_started_with_init();
    app::host_call_custom(7, 0, 0) as c_int
}

/// 把热键控制码解析为修饰键位图和虚拟键。
///
/// # Safety
/// `modifiers` 与 `key` 可为空，非空时必须指向可写 `u32` 变量。
#[cfg_attr(target_arch = "x86", unsafe(export_name = "_JiyuHotkeyToKeyCode@12"))]
#[cfg_attr(not(target_arch = "x86"), unsafe(no_mangle))]
pub unsafe extern "system" fn JiyuHotkeyToKeyCode(
    code: c_int,
    modifiers: *mut u32,
    key: *mut u32,
) -> c_int {
    let mut mode = 0u32;
    let mut vk = 0u32;
    // SAFETY: 两个局部变量都是可写的有效指针。
    if !unsafe { sys_hlp::hotkey_ctl_to_key_code(code, &mut mode, &mut vk) } {
        return 0;
    }
    // SAFETY: 调用方按契约在非空时提供可写 u32 缓冲区。
    unsafe {
        if !modifiers.is_null() {
            *modifiers = mode;
        }
        if !key.is_null() {
            *key = vk;
        }
    }
    1
}

/// 在宿主热键线程上注册全局热键。
///
/// # Safety
/// 无指针参数；参数需符合 Win32 `RegisterHotKey` 约定。
#[cfg_attr(target_arch = "x86", unsafe(export_name = "_JiyuHotkeyRegister@12"))]
#[cfg_attr(not(target_arch = "x86"), unsafe(no_mangle))]
pub unsafe extern "system" fn JiyuHotkeyRegister(
    id: c_int,
    modifiers: u32,
    key: u32,
) -> c_int {
    app::hotkey_register(id, modifiers, key)
}

/// 注销全局热键。
///
/// # Safety
/// 无指针参数；`id` 应为已注册的热键编号。
#[cfg_attr(target_arch = "x86", unsafe(export_name = "_JiyuHotkeyUnregister@4"))]
#[cfg_attr(not(target_arch = "x86"), unsafe(no_mangle))]
pub unsafe extern "system" fn JiyuHotkeyUnregister(id: c_int) -> c_int {
    app::hotkey_unregister(id)
}

/// 取出并清空已经触发的热键位图。
///
/// # Safety
/// 无指针参数；返回的位图由宿主原子变量维护。
#[cfg_attr(target_arch = "x86", unsafe(export_name = "_JiyuHotkeyTake@0"))]
#[cfg_attr(not(target_arch = "x86"), unsafe(no_mangle))]
pub unsafe extern "system" fn JiyuHotkeyTake() -> c_int {
    app::hotkey_take_mask()
}

/// 启动窗口扫描/修复与自动注入的看护流程。
///
/// # Safety
/// 无指针参数；内部按需创建宿主并启动线程。
#[cfg_attr(target_arch = "x86", unsafe(export_name = "_JiyuClassroomWatch@0"))]
#[cfg_attr(not(target_arch = "x86"), unsafe(no_mangle))]
pub unsafe extern "system" fn JiyuClassroomWatch() -> c_int {
    app::create_host();
    app::set_data_dir_value(None);
    app::start_host_worker();
    app::host_call_custom(1, 0, 0);
    app::host_call_custom(2, 0, 0);
    classroom_running()
}

/// 设置宿主向 Python 发出通知的回调函数指针。
///
/// # Safety
/// `callback` 可为空，非空时必须是符合 `__stdcall(const wchar_t*)` 签名的函数地址。
#[cfg_attr(
    target_arch = "x86",
    unsafe(export_name = "_JiyuClassroomSetNotifyCallback@4")
)]
#[cfg_attr(not(target_arch = "x86"), unsafe(no_mangle))]
pub unsafe extern "system" fn JiyuClassroomSetNotifyCallback(
    callback: *mut c_void,
) -> c_int {
    app::set_notify_callback(callback);
    1
}

/// 调整窗口扫描与状态查询间隔。
///
/// # Safety
/// 无指针参数；宿主未就绪时返回 0。
#[cfg_attr(
    target_arch = "x86",
    unsafe(export_name = "_JiyuClassroomSetInterval@4")
)]
#[cfg_attr(not(target_arch = "x86"), unsafe(no_mangle))]
pub unsafe extern "system" fn JiyuClassroomSetInterval(ms: c_int) -> c_int {
    if !app::host_ready() {
        return 0;
    }
    app::host_call_custom(15, 0, ms as isize) as c_int
}

/// 让宿主立即定位并注入当前学生端，作为课堂防护的唯一注入入口。
///
/// # Safety
/// 无指针参数；需先通过 `JiyuClassroomInit`/`JiyuClassroomWatch` 启动宿主。
#[cfg_attr(target_arch = "x86", unsafe(export_name = "_JiyuClassroomInject@0"))]
#[cfg_attr(not(target_arch = "x86"), unsafe(no_mangle))]
pub unsafe extern "system" fn JiyuClassroomInject() -> c_int {
    if !app::host_ready() {
        return 0;
    }
    if app::request_inject_sync() { 1 } else { 0 }
}

/// 通知注入端解除宿主托管但保留钩子，供一次性命令行注入退出前调用。
///
/// # Safety
/// 无指针参数；宿主未就绪时返回 0。
#[cfg_attr(target_arch = "x86", unsafe(export_name = "_JiyuClassroomHostBye@0"))]
#[cfg_attr(not(target_arch = "x86"), unsafe(no_mangle))]
pub unsafe extern "system" fn JiyuClassroomHostBye() -> c_int {
    if !app::host_ready() {
        return 0;
    }
    if app::host_call_custom(22, 0, 0) == 1 {
        1
    } else {
        0
    }
}

/// 手工指定学生端路径并写回配置。
///
/// # Safety
/// `full_path` 必须是有效的以 NUL 结尾的 UTF-16 路径字符串。
#[cfg_attr(
    target_arch = "x86",
    unsafe(export_name = "_JiyuClassroomStudentPath@4")
)]
#[cfg_attr(not(target_arch = "x86"), unsafe(no_mangle))]
pub unsafe extern "system" fn JiyuClassroomStudentPath(full_path: *const u16) -> c_int {
    let result = app::host_call_custom(10, 0, full_path as isize);
    if result != 0 { 1 } else { 0 }
}

/// 解除当前学生端里的防护钩子（保留 DLL 映射）。
///
/// # Safety
/// 无指针参数；会向宿主线程投递卸载请求。
#[cfg_attr(
    target_arch = "x86",
    unsafe(export_name = "_JiyuClassroomUnloadVirus@0")
)]
#[cfg_attr(not(target_arch = "x86"), unsafe(no_mangle))]
pub unsafe extern "system" fn JiyuClassroomUnloadVirus() -> c_int {
    if app::request_unload_virus() { 1 } else { 0 }
}

/// 停止并删除极域安装的 `TDNetFilter` 服务。
///
/// # Safety
/// 无指针参数；内部会按需创建宿主并投递卸载请求。
#[cfg_attr(
    target_arch = "x86",
    unsafe(export_name = "_JiyuClassroomUnloadNetFilter@0")
)]
#[cfg_attr(not(target_arch = "x86"), unsafe(no_mangle))]
pub unsafe extern "system" fn JiyuClassroomUnloadNetFilter() -> c_int {
    ensure_started_with_init();
    if app::host_call_custom(12, 0, 0) != 0 {
        1
    } else {
        0
    }
}

/// 读取解锁密码；`force` 非零时按 Knock1 重新解密。
///
/// # Safety
/// `buffer` 必须指向至少 `capacity` 个可写 `u16` 的缓冲区，且不能为空。
#[cfg_attr(target_arch = "x86", unsafe(export_name = "_JiyuClassroomPassword@12"))]
#[cfg_attr(not(target_arch = "x86"), unsafe(no_mangle))]
pub unsafe extern "system" fn JiyuClassroomPassword(
    force: c_int,
    buffer: *mut u16,
    capacity: c_int,
) -> c_int {
    if buffer.is_null() || capacity <= 0 {
        return 0;
    }
    // SAFETY: 调用方保证缓冲区至少可写第一个宽字符。
    unsafe {
        *buffer = 0;
    }
    ensure_started_with_init();
    if app::host_call_custom(9, usize::from(force != 0), 0) == 0 {
        return 0;
    }
    let password = app::host_password();
    let max_chars = capacity as usize - 1;
    let copy_len = password.len().min(max_chars);
    // SAFETY: buffer 可写 capacity 个宽字符，copy_len 不超过 capacity - 1。
    unsafe {
        std::ptr::copy_nonoverlapping(password.as_ptr(), buffer, copy_len);
        *buffer.add(copy_len) = 0;
    }
    1
}

/// 停止宿主线程并释放宿主全局对象。
///
/// # Safety
/// 无指针参数；应在进程退出前调用，调用后需要重新 `JiyuClassroomInit` 才能再使用。
#[cfg_attr(target_arch = "x86", unsafe(export_name = "_JiyuClassroomClose@0"))]
#[cfg_attr(not(target_arch = "x86"), unsafe(no_mangle))]
pub unsafe extern "system" fn JiyuClassroomClose() {
    if !app::stop_host_worker() {
        return;
    }
    app::destroy_host();
}
