// SPDX-License-Identifier: MIT
//! 系统能力的 C ABI 导出：权限、进程、端口与驱动。
//!
//! 新导出统一使用无修饰的 C 符号名，Python 侧通过 ctypes 的 `WinDLL`
//! 调用；既有课堂助手导出仍保留 `_Name@N` 的兼容修饰。

#![allow(non_snake_case)]

use crate::driver_hlp;
use crate::guard_channel::{self, RemotePollCallback};
use crate::guard_message;
use crate::guard_pe;
use crate::guard_remote::{
    self, CancelCallback, ModuleEnumCallback, ThreadEnumCallback,
};
use crate::ports_hlp::{self, PortCallback};
use crate::privilege_hlp;
use crate::process_hlp::{self, ProcessEnumCallback, TerminateOutcome};
use crate::string_hlp::from_wide_ptr;
use crate::system_hlp::write_wide_units;
use std::ffi::c_void;
use std::os::raw::c_int;

/// 当前进程是否具备管理员权限，返回 1 或 0。
///
/// # Safety
/// 无指针参数。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuSystemIsAdmin() -> c_int {
    i32::from(privilege_hlp::is_admin())
}

/// 开启一个命名特权，返回 1 表示成功、0 表示失败。
///
/// # Safety
/// `name` 必须为空指针或指向 NUL 结尾的 UTF-16 字符串。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuSystemEnablePrivilege(name: *const u16) -> c_int {
    if name.is_null() {
        return 0;
    }
    // SAFETY: 调用方保证 name 为 NUL 结尾宽字符串。
    let units = unsafe { from_wide_ptr(name) };
    let text = String::from_utf16_lossy(&units);
    i32::from(privilege_hlp::enable_privilege_for_current(&text))
}

/// 读取进程完整映像路径，成功返回 1，失败返回 0。
///
/// # Safety
/// `out` 必须指向至少 `capacity` 个可写 `u16` 的缓冲区。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuProcessPath(
    pid: u32,
    out: *mut u16,
    capacity: c_int,
) -> c_int {
    // SAFETY: 输出缓冲区由调用方保证，辅助函数会判空与截断。
    unsafe { process_hlp::write_process_path(pid, out, capacity) }
}

/// 读取当前进程完整映像路径，成功返回 1，失败返回 0。
///
/// # Safety
/// `out` 必须指向至少 `capacity` 个可写 `u16` 的缓冲区。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuProcessCurrentImagePath(
    out: *mut u16,
    capacity: c_int,
) -> c_int {
    let path = process_hlp::current_image_path();
    if path.is_empty() {
        // SAFETY: 调用方保证输出缓冲区可写，辅助函数会判空与截断。
        unsafe {
            crate::system_hlp::write_wide_text(out, capacity, "");
        }
        return 0;
    }
    // SAFETY: 调用方保证输出缓冲区可写，辅助函数会判空与截断。
    let written = unsafe { write_wide_units(out, capacity, &path) };
    i32::from(written >= 0)
}

/// 读取进程创建时间，成功返回 1 并写出 FILETIME 整数，失败返回 0。
///
/// # Safety
/// `out_time` 必须为空指针或可写 `u64` 指针。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuProcessCreationTime(
    pid: u32,
    out_time: *mut u64,
) -> c_int {
    if out_time.is_null() {
        return 0;
    }
    match process_hlp::process_creation_time(pid) {
        Some(value) => {
            // SAFETY: 调用方保证 out_time 可写。
            unsafe {
                *out_time = value;
            }
            1
        }
        None => 0,
    }
}

/// 判断进程是否仍存活；`has_creation` 非零时同时比对创建时间。
///
/// # Safety
/// 无指针参数。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuProcessIsAlive(
    pid: u32,
    has_creation: c_int,
    creation: u64,
) -> c_int {
    let creation = if has_creation != 0 {
        Some(creation)
    } else {
        None
    };
    i32::from(process_hlp::is_process_alive(pid, creation))
}

/// 向进程的全部顶层窗口发送 WM_CLOSE，返回窗口数量。
///
/// # Safety
/// 无指针参数。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuProcessCloseMainWindows(pid: u32) -> c_int {
    process_hlp::close_main_windows(pid) as c_int
}

/// 结束进程并写出结构化结果，返回 1 表示结果已写出。
///
/// `use_nt` 非零时走 `NtTerminateProcess` 路径，`timeout_ms` 为等待毫秒数。
///
/// # Safety
/// `out` 必须为空指针或指向可写 `TerminateOutcome` 内存。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuProcessTerminate(
    pid: u32,
    has_creation: c_int,
    creation: u64,
    timeout_ms: u32,
    exit_code: u32,
    use_nt: c_int,
    out: *mut TerminateOutcome,
) -> c_int {
    if out.is_null() {
        return 0;
    }
    let creation = if has_creation != 0 {
        Some(creation)
    } else {
        None
    };
    let result = process_hlp::terminate_process(
        pid,
        creation,
        timeout_ms,
        exit_code,
        use_nt != 0,
    );
    // SAFETY: 调用方保证 out 可写。
    unsafe {
        *out = result;
    }
    1
}

/// 枚举本机进程，返回 Win32 错误码（0 表示成功）。
///
/// # Safety
/// `callback` 可为空；`context` 原样传给回调。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuProcessEnumerate(
    include_path: c_int,
    callback: ProcessEnumCallback,
    context: *mut c_void,
) -> u32 {
    // SAFETY: 回调与上下文按契约传入，枚举内部负责句柄关闭。
    unsafe { process_hlp::enumerate_processes(include_path != 0, callback, context) }
}

/// 读取端口表并逐行回调，返回 Win32 错误码（0 表示成功）。
///
/// `kind`：0 为 UDP IPv4，1 为 TCP IPv4，2 为 TCP IPv6。
///
/// # Safety
/// `callback` 可为空；`context` 原样传给回调。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuPortsEnumerate(
    kind: c_int,
    callback: PortCallback,
    context: *mut c_void,
) -> u32 {
    // SAFETY: 回调与上下文按契约传入，表缓冲区在函数内部管理。
    unsafe { ports_hlp::enumerate_ports(kind, callback, context) }
}

/// 执行驱动服务动作并写出 sc.exe 风格输出，返回 Win32 错误码或 0。
///
/// # Safety
/// 三个输入均须为 NUL 结尾宽字符串指针，输出缓冲区至少可写 `capacity` 个 `u16`。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuDriverServiceRun(
    action: *const u16,
    service_name: *const u16,
    image_path: *const u16,
    out_message: *mut u16,
    message_capacity: c_int,
) -> u32 {
    // SAFETY: 参数由调用方按契约提供，内部负责判空与缓冲区截断。
    unsafe {
        driver_hlp::service_run(
            action,
            service_name,
            image_path,
            out_message,
            message_capacity,
        )
    }
}

/// 读取服务 ImagePath，成功返回 0，否则返回 Win32 错误码。
///
/// # Safety
/// `service_name` 为 NUL 结尾宽字符串，`out` 至少可写 `capacity` 个 `u16`。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuDriverReadImagePath(
    service_name: *const u16,
    out: *mut u16,
    capacity: c_int,
) -> u32 {
    // SAFETY: 参数由调用方按契约提供，内部负责句柄关闭与缓冲区截断。
    unsafe { driver_hlp::read_service_image_path(service_name, out, capacity) }
}

/// 递归删除 HKLM 下的注册表键，返回 Win32 错误码（键不存在视为 0）。
///
/// # Safety
/// `subkey` 必须是 NUL 结尾宽字符串指针。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuRegistryDeleteTree(subkey: *const u16) -> u32 {
    // SAFETY: 调用方保证 subkey 为有效宽字符串。
    unsafe { driver_hlp::delete_registry_tree(subkey) }
}

/// 打开 JiyuGuard 驱动设备，失败时写出 Win32 错误码并返回空指针。
///
/// # Safety
/// `out_error` 必须为空指针或可写 `u32` 指针；成功返回的句柄需交给
/// `JiyuDriverDeviceClose` 释放。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuDriverDeviceOpen(out_error: *mut u32) -> *mut c_void {
    // SAFETY: 调用方按契约提供 out_error。
    unsafe { driver_hlp::open_driver_device(out_error) }
}

/// 关闭并释放驱动设备句柄。
///
/// # Safety
/// `handle` 必须为空，或为 `JiyuDriverDeviceOpen` 返回且尚未关闭的句柄。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuDriverDeviceClose(handle: *mut c_void) {
    // SAFETY: 调用方保证 handle 来自 open 且只关闭一次。
    unsafe { driver_hlp::close_driver_device(handle) }
}

/// 对驱动设备执行 DeviceIoControl，返回 0 或 Win32 错误码。
///
/// # Safety
/// `handle` 必须有效；输入输出缓冲区与长度必须对应可访问内存。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuDriverDeviceIoctl(
    handle: *mut c_void,
    code: u32,
    input: *const u8,
    input_len: u32,
    output: *mut u8,
    output_len: u32,
    out_returned: *mut u32,
) -> u32 {
    // SAFETY: 句柄由 open 创建，缓冲区与长度由调用方保证。
    unsafe {
        driver_hlp::driver_ioctl(
            handle,
            code,
            input,
            input_len,
            output,
            output_len,
            out_returned,
        )
    }
}

fn read_export_name(name: *const u16) -> String {
    if name.is_null() {
        return String::new();
    }
    // SAFETY: 调用方保证 name 为 NUL 结尾宽字符串。
    let units = unsafe { from_wide_ptr(name) };
    String::from_utf16_lossy(&units)
}

/// 读取目标进程认证令牌；成功返回 1 并写出 32 字节。
///
/// # Safety
/// `out_token` 至少可写 `token_len` 字节，调用方保证长度不小于 32。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuGuardReadAuthToken(
    pid: u32,
    out_token: *mut u8,
    token_len: c_int,
) -> c_int {
    if out_token.is_null() || token_len < 32 {
        return 0;
    }
    // SAFETY: 输出缓冲区长度已检查，内部映射只在调用期间使用。
    unsafe { guard_channel::guard_read_auth_token(pid, out_token) }
}

/// 查找注入端状态窗口，最多等待 `timeout_ms` 毫秒，返回 HWND 数值。
///
/// # Safety
/// 无指针参数。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuGuardFindWindow(timeout_ms: u32) -> isize {
    // SAFETY: 内部只调用窗口查找 API。
    unsafe { guard_message::find_guard_window(timeout_ms) }
}

/// 返回发送方隐藏窗口句柄，首次调用会在后台线程创建。
///
/// # Safety
/// 无指针参数。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuGuardSenderWindow() -> isize {
    // SAFETY: 内部串行创建并维护窗口线程。
    unsafe { guard_message::ensure_sender_window() }
}

/// 向指定窗口发送带认证令牌的 `WM_COPYDATA` 文本，成功返回 1。
///
/// # Safety
/// `text` 必须为 NUL 结尾宽字符串；`hwnd` 为窗口句柄数值。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuGuardSendMessage(
    hwnd: isize,
    text: *const u16,
) -> c_int {
    // SAFETY: 调用方保证 text 为有效宽字符串。
    unsafe { guard_message::send_guard_message(hwnd, text) }
}

/// 创建策略共享内存通道，返回不透明句柄。
///
/// # Safety
/// `out_error` 可为空指针或可写 `u32` 指针；成功句柄需关闭。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuGuardPolicyOpen(
    pid: u32,
    out_error: *mut u32,
) -> *mut c_void {
    // SAFETY: 调用方按契约提供 out_error。
    unsafe { guard_channel::guard_policy_open(pid, out_error) }
}

/// 写入策略位与扩展位，返回 1 或 0。
///
/// # Safety
/// `handle` 必须为有效策略通道句柄。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuGuardPolicyUpdate(
    handle: *mut c_void,
    flags: u32,
    extend: u32,
) -> c_int {
    // SAFETY: handle 来自 guard_policy_open。
    unsafe { guard_channel::guard_policy_update(handle, flags, extend) }
}

/// 关闭策略通道。
///
/// # Safety
/// `handle` 必须为空或为有效策略通道句柄。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuGuardPolicyClose(handle: *mut c_void) {
    // SAFETY: handle 来自 guard_policy_open 且只关闭一次。
    unsafe { guard_channel::guard_policy_close(handle) }
}

/// 创建远程命令共享内存通道，返回不透明句柄。
///
/// # Safety
/// `out_error` 可为空指针或可写 `u32` 指针；成功句柄需关闭。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuGuardRemoteOpen(
    pid: u32,
    out_error: *mut u32,
) -> *mut c_void {
    // SAFETY: 调用方按契约提供 out_error。
    unsafe { guard_channel::guard_remote_open(pid, out_error) }
}

/// 遍历待确认远程命令。
///
/// # Safety
/// `handle` 必须有效；`callback` 可为空。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuGuardRemotePoll(
    handle: *mut c_void,
    callback: RemotePollCallback,
    context: *mut c_void,
) {
    // SAFETY: handle 来自 guard_remote_open，回调参数由调用方保证。
    unsafe { guard_channel::guard_remote_poll(handle, callback, context) }
}

/// 写回单个远程命令槽位的决定；返回 1 表示已处理。
///
/// # Safety
/// `handle` 必须有效，且索引在槽位范围内。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuGuardRemoteResolve(
    handle: *mut c_void,
    index: u32,
    allow: c_int,
    has_generation: c_int,
    generation: u32,
) -> c_int {
    // SAFETY: handle 来自 guard_remote_open，索引由 Python 侧先校验。
    unsafe {
        guard_channel::guard_remote_resolve(
            handle,
            index,
            allow != 0,
            has_generation != 0,
            generation,
        )
    }
}

/// 拒绝全部待确认远程命令。
///
/// # Safety
/// `handle` 必须有效。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuGuardRemoteDenyAll(handle: *mut c_void) {
    // SAFETY: handle 来自 guard_remote_open。
    unsafe { guard_channel::guard_remote_deny_all(handle) }
}

/// 关闭远程命令通道。
///
/// # Safety
/// `handle` 必须为空或为有效远程命令通道句柄。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuGuardRemoteClose(handle: *mut c_void) {
    // SAFETY: handle 来自 guard_remote_open 且只关闭一次。
    unsafe { guard_channel::guard_remote_close(handle) }
}

/// 打开只读心跳共享内存，返回不透明句柄。
///
/// # Safety
/// `out_error` 可为空指针或可写 `u32` 指针。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuGuardHeartbeatOpen(
    pid: u32,
    out_error: *mut u32,
) -> *mut c_void {
    // SAFETY: 调用方按契约提供 out_error。
    unsafe { guard_channel::guard_heartbeat_open(pid, out_error) }
}

/// 读取心跳计数，返回 1 表示结构有效。
///
/// # Safety
/// `handle` 必须有效，输出指针可空或可写。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuGuardHeartbeatRead(
    handle: *mut c_void,
    out_counter: *mut i32,
    out_reserved: *mut u32,
) -> c_int {
    // SAFETY: handle 来自 guard_heartbeat_open。
    unsafe { guard_channel::guard_heartbeat_read(handle, out_counter, out_reserved) }
}

/// 关闭心跳通道。
///
/// # Safety
/// `handle` 必须为空或为有效心跳通道句柄。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuGuardHeartbeatClose(handle: *mut c_void) {
    // SAFETY: handle 来自 guard_heartbeat_open 且只关闭一次。
    unsafe { guard_channel::guard_heartbeat_close(handle) }
}

/// 打开只读状态共享内存，返回不透明句柄。
///
/// # Safety
/// `out_error` 可为空指针或可写 `u32` 指针。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuGuardStatusOpen(
    pid: u32,
    out_error: *mut u32,
) -> *mut c_void {
    // SAFETY: 调用方按契约提供 out_error。
    unsafe { guard_channel::guard_status_open(pid, out_error) }
}

/// 读取状态结构，返回 1 表示有效。
///
/// # Safety
/// `handle` 必须有效；`out_words` 至少可写 `out_len` 个 u32。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuGuardStatusRead(
    handle: *mut c_void,
    out_words: *mut u32,
    out_len: c_int,
) -> c_int {
    // SAFETY: handle 来自 guard_status_open，输出缓冲区按契约提供。
    unsafe { guard_channel::guard_status_read(handle, out_words, out_len) }
}

/// 关闭状态通道。
///
/// # Safety
/// `handle` 必须为空或为有效状态通道句柄。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuGuardStatusClose(handle: *mut c_void) {
    // SAFETY: handle 来自 guard_status_open 且只关闭一次。
    unsafe { guard_channel::guard_status_close(handle) }
}

/// 读取模块身份共享内存中的加载基址，失败返回 0。
///
/// # Safety
/// 无指针参数。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuGuardModuleBase(pid: u32) -> u64 {
    // SAFETY: 内部只打开只读映射并在返回前关闭。
    unsafe { guard_channel::guard_module_base(pid) }
}

/// 枚举目标进程模块，返回 Win32 错误码（0 表示成功）。
///
/// # Safety
/// `callback` 可为空；`context` 原样传给回调。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuGuardEnumerateModules(
    pid: u32,
    callback: ModuleEnumCallback,
    context: *mut c_void,
) -> u32 {
    // SAFETY: 回调与上下文按契约传入。
    unsafe { guard_remote::enumerate_modules(pid, callback, context) }
}

/// 枚举目标进程线程，返回 Win32 错误码（0 表示成功）。
///
/// # Safety
/// `callback` 可为空；`context` 原样传给回调。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuGuardEnumerateThreads(
    pid: u32,
    callback: ThreadEnumCallback,
    context: *mut c_void,
) -> u32 {
    // SAFETY: 回调与上下文按契约传入。
    unsafe { guard_remote::enumerate_threads(pid, callback, context) }
}

/// 判断目标进程是否 WOW64，成功返回 1 并写出标志。
///
/// # Safety
/// 输出指针可空或可写。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuGuardIsWow64(
    pid: u32,
    out_flag: *mut i32,
    out_error: *mut u32,
) -> c_int {
    // SAFETY: 调用方提供输出指针，内部负责句柄关闭。
    unsafe { guard_remote::wow64_flag(pid, out_flag, out_error) }
}

/// 解析 PE 文件或已映射映像的导出 RVA，返回错误分类码。
///
/// # Safety
/// `data` 至少可读 `data_len` 字节；`name` 为 NUL 结尾宽字符串；
/// `out_rva` 必须可写。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuGuardExportRva(
    data: *const u8,
    data_len: usize,
    name: *const u16,
    mapped: c_int,
    out_rva: *mut u32,
) -> c_int {
    if data.is_null() || out_rva.is_null() {
        return 8;
    }
    // SAFETY: 调用方保证数据长度有效。
    let bytes = unsafe { std::slice::from_raw_parts(data, data_len) };
    let name_text = read_export_name(name);
    match guard_pe::export_rva(bytes, &name_text, mapped != 0) {
        Ok(rva) => {
            // SAFETY: 调用方保证 out_rva 可写。
            unsafe {
                *out_rva = rva;
            }
            0
        }
        Err(code) => code,
    }
}

/// 打开远程进程句柄，返回不透明句柄或空指针。
///
/// # Safety
/// `out_error` 可为空指针或可写 `u32` 指针。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuGuardRemoteProcessOpen(
    pid: u32,
    inject_mode: c_int,
    out_error: *mut u32,
) -> *mut c_void {
    // SAFETY: 调用方按契约提供 out_error。
    unsafe { guard_remote::open_remote_process(pid, inject_mode, out_error) }
}

/// 关闭远程进程句柄。
///
/// # Safety
/// `handle` 必须为空或为 open 返回且尚未关闭的句柄。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuGuardRemoteProcessClose(handle: *mut c_void) {
    // SAFETY: handle 来自 open_remote_process 且只关闭一次。
    unsafe { guard_remote::close_remote_process(handle) }
}

/// 读取远程进程内存，返回 1 表示成功。
///
/// # Safety
/// `handle` 必须有效；`out` 至少可写 `capacity` 字节。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuGuardRemoteProcessReadMemory(
    handle: *mut c_void,
    address: u64,
    out: *mut u8,
    capacity: usize,
    out_read: *mut usize,
    out_error: *mut u32,
) -> c_int {
    // SAFETY: handle 来自 open_remote_process，缓冲区按契约提供。
    unsafe {
        guard_remote::remote_read_memory(
            handle, address, out, capacity, out_read, out_error,
        )
    }
}

/// 读取目标模块映像的导出 RVA，返回状态码。
///
/// # Safety
/// `handle` 必须有效；`name` 为 NUL 结尾宽字符串。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuGuardRemoteProcessExportRva(
    handle: *mut c_void,
    module: u64,
    name: *const u16,
    out_rva: *mut u32,
    out_error: *mut u32,
) -> c_int {
    // SAFETY: handle 来自 open_remote_process。
    unsafe { guard_remote::remote_export_rva(handle, module, name, out_rva, out_error) }
}

/// 在目标进程加载 DLL，返回状态码并写出模块基址。
///
/// # Safety
/// `handle` 必须有效；`dll_path` 为 NUL 结尾宽字符串；输出指针可空或可写。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuGuardRemoteProcessLoadLibrary(
    handle: *mut c_void,
    dll_path: *const u16,
    timeout_ms: u32,
    cancel: CancelCallback,
    out_base: *mut u64,
    out_error: *mut u32,
) -> c_int {
    // SAFETY: handle 来自 open_remote_process，路径由调用方保证。
    unsafe {
        guard_remote::remote_load_library(
            handle, dll_path, timeout_ms, cancel, out_base, out_error,
        )
    }
}

/// 调用目标模块导出函数，返回状态码并写出退出码。
///
/// # Safety
/// `handle` 必须有效；路径与导出名为 NUL 结尾宽字符串。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuGuardRemoteProcessCallExport(
    handle: *mut c_void,
    module: u64,
    dll_path: *const u16,
    name: *const u16,
    timeout_ms: u32,
    cancel: CancelCallback,
    out_result: *mut u32,
    out_error: *mut u32,
) -> c_int {
    // SAFETY: 参数由调用方按契约提供，内部负责资源释放。
    unsafe {
        guard_remote::remote_call_export(
            handle, module, dll_path, name, timeout_ms, cancel, out_result, out_error,
        )
    }
}

/// 让目标进程调用 FreeLibrary，返回状态码并写出退出码。
///
/// # Safety
/// `handle` 必须有效；输出指针可空或可写。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuGuardRemoteProcessFreeLibrary(
    handle: *mut c_void,
    module: u64,
    timeout_ms: u32,
    cancel: CancelCallback,
    out_result: *mut u32,
    out_error: *mut u32,
) -> c_int {
    // SAFETY: handle 来自 open_remote_process，参数由调用方保证。
    unsafe {
        guard_remote::remote_free_library(
            handle, module, timeout_ms, cancel, out_result, out_error,
        )
    }
}
