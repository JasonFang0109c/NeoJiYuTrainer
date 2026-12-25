// SPDX-License-Identifier: MIT
//! 常用 Win32 调用的安全封装。
//!
//! 把接收值类型句柄、窗口或安全切片、由系统校验有效性的 Win32 调用集中到
//! 这里，`unsafe` 只保留在单一实现处，调用方无需重复承担安全审计负担。

use windows::Win32::Foundation::{
    CloseHandle, HANDLE, HMODULE, HWND, LPARAM, LRESULT, RECT, WAIT_EVENT, WPARAM,
};
use windows::Win32::System::Diagnostics::ToolHelp::{
    CREATE_TOOLHELP_SNAPSHOT_FLAGS, CreateToolhelp32Snapshot,
};
use windows::Win32::System::LibraryLoader::{GetModuleFileNameW, GetModuleHandleW};
use windows::Win32::System::Memory::{MEMORY_MAPPED_VIEW_ADDRESS, UnmapViewOfFile};
use windows::Win32::System::Registry::{HKEY, RegCloseKey};
use windows::Win32::System::Services::{CloseServiceHandle, SC_HANDLE};
use windows::Win32::System::StationsAndDesktops::{CloseDesktop, HDESK};
use windows::Win32::System::SystemInformation::{GetTickCount, GetTickCount64};
use windows::Win32::System::Threading::{
    GetCurrentProcessId, GetExitCodeProcess, GetExitCodeThread, IsWow64Process,
    OpenProcess, OpenThread, PROCESS_ACCESS_RIGHTS, ResetEvent, SetEvent, Sleep,
    THREAD_ACCESS_RIGHTS, WaitForSingleObject,
};
use windows::Win32::UI::WindowsAndMessaging::{
    DefWindowProcW, GetClassNameW, GetWindowRect, GetWindowTextW,
    GetWindowThreadProcessId, IsWindow, IsWindowVisible,
};
use windows::core::{BOOL, Error, PCWSTR};

/// 把窗口消息交给默认窗口过程处理。
pub fn def_window_proc(
    window: HWND,
    message: u32,
    wparam: WPARAM,
    lparam: LPARAM,
) -> LRESULT {
    // SAFETY: 默认窗口过程只接收窗口句柄与消息参数，不访问调用方内存。
    unsafe { DefWindowProcW(window, message, wparam, lparam) }
}

/// 返回系统启动以来的毫秒数（32 位，会回绕）。
pub fn tick_count() -> u32 {
    // SAFETY: GetTickCount 无参数，只读取系统滴答计数。
    unsafe { GetTickCount() }
}

/// 返回系统启动以来的毫秒数（64 位）。
pub fn tick_count64() -> u64 {
    // SAFETY: GetTickCount64 无参数，只读取系统滴答计数。
    unsafe { GetTickCount64() }
}

/// 关闭调用方拥有的内核句柄并忽略失败。
///
/// 重复关闭或关闭后继续使用属于调用方的逻辑错误，系统会拒绝无效句柄，
/// 不会引发 Rust 内存不安全。
pub fn close_handle(handle: HANDLE) {
    // SAFETY: CloseHandle 接收任意 HANDLE 值，由内核校验句柄是否有效。
    let _ = unsafe { CloseHandle(handle) };
}

/// 等待内核对象进入有信号状态，返回等待结果。
pub fn wait_for_single_object(handle: HANDLE, timeout_ms: u32) -> WAIT_EVENT {
    // SAFETY: WaitForSingleObject 接收任意 HANDLE 值并返回等待状态。
    unsafe { WaitForSingleObject(handle, timeout_ms) }
}

/// 判断窗口句柄当前是否有效。
pub fn is_window(window: HWND) -> bool {
    // SAFETY: IsWindow 只校验窗口句柄，不访问调用方内存。
    unsafe { IsWindow(Some(window)).as_bool() }
}

/// 判断窗口当前是否可见。
pub fn is_window_visible(window: HWND) -> bool {
    // SAFETY: IsWindowVisible 只读取窗口状态，不访问调用方内存。
    unsafe { IsWindowVisible(window).as_bool() }
}

/// 读取窗口外接矩形并忽略失败。
pub fn window_rect(window: HWND, rect: &mut RECT) {
    // SAFETY: rect 是有效可写局部变量，窗口句柄由系统校验。
    let _ = unsafe { GetWindowRect(window, rect) };
}

/// 打开进程并返回句柄。
pub fn open_process(
    access: PROCESS_ACCESS_RIGHTS,
    inherit_handle: bool,
    pid: u32,
) -> Result<HANDLE, Error> {
    // SAFETY: 参数均为标量值，返回句柄所有权交给调用方。
    unsafe { OpenProcess(access, inherit_handle, pid) }
}

/// 打开线程并返回句柄。
pub fn open_thread(
    access: THREAD_ACCESS_RIGHTS,
    inherit_handle: bool,
    tid: u32,
) -> Result<HANDLE, Error> {
    // SAFETY: 参数均为标量值，返回句柄所有权交给调用方。
    unsafe { OpenThread(access, inherit_handle, tid) }
}

/// 创建进程/模块/线程快照并返回句柄。
pub fn create_toolhelp32_snapshot(
    flags: CREATE_TOOLHELP_SNAPSHOT_FLAGS,
    pid: u32,
) -> Result<HANDLE, Error> {
    // SAFETY: 参数均为标量值，返回句柄所有权交给调用方。
    unsafe { CreateToolhelp32Snapshot(flags, pid) }
}

/// 挂起当前线程指定毫秒。
pub fn sleep_ms(milliseconds: u32) {
    // SAFETY: Sleep 只影响当前线程的调度，无内存安全前置条件。
    unsafe { Sleep(milliseconds) };
}

/// 返回当前进程 ID。
pub fn current_process_id() -> u32 {
    // SAFETY: GetCurrentProcessId 无参数，无内存安全前置条件。
    unsafe { GetCurrentProcessId() }
}

/// 把事件对象置为有信号状态并忽略失败。
pub fn set_event(handle: HANDLE) {
    // SAFETY: SetEvent 接收任意 HANDLE 值，由内核校验对象类型。
    let _ = unsafe { SetEvent(handle) };
}

/// 把事件对象重置为无信号状态并忽略失败。
pub fn reset_event(handle: HANDLE) {
    // SAFETY: ResetEvent 接收任意 HANDLE 值，由内核校验对象类型。
    let _ = unsafe { ResetEvent(handle) };
}

/// 关闭桌面句柄并忽略失败。
pub fn close_desktop(desktop: HDESK) {
    // SAFETY: CloseDesktop 接收任意 HDESK 值，由系统校验句柄是否有效。
    let _ = unsafe { CloseDesktop(desktop) };
}

/// 关闭服务管理器或服务句柄并忽略失败。
pub fn close_service_handle(handle: SC_HANDLE) {
    // SAFETY: CloseServiceHandle 接收任意 SC_HANDLE 值，由系统校验句柄。
    let _ = unsafe { CloseServiceHandle(handle) };
}

/// 关闭注册表项句柄并忽略失败。
pub fn reg_close_key(key: HKEY) {
    // SAFETY: RegCloseKey 接收任意 HKEY 值，由系统校验句柄是否有效。
    let _ = unsafe { RegCloseKey(key) };
}

/// 解除由映射 API 创建的视图并忽略失败。
pub fn unmap_view_of_file(view: MEMORY_MAPPED_VIEW_ADDRESS) {
    // SAFETY: 映射视图地址由 MapViewOfFile 返回，无效地址由系统返回错误。
    let _ = unsafe { UnmapViewOfFile(view) };
}

/// 读取当前进程或指定模块的文件路径，返回写入的宽字符数。
pub fn module_file_name(module: Option<HMODULE>, buffer: &mut [u16]) -> u32 {
    // SAFETY: buffer 是可写切片，API 最多写入 buffer 可容纳的宽字符数。
    unsafe { GetModuleFileNameW(module, buffer) }
}

/// 按名称获取已加载模块句柄；`None` 表示当前进程映像。
pub fn module_handle(name: Option<&str>) -> Result<HMODULE, Error> {
    let buffer: Vec<u16> = name
        .map(|text| text.encode_utf16().chain(std::iter::once(0)).collect())
        .unwrap_or_default();
    let name_ptr = if name.is_some() {
        PCWSTR(buffer.as_ptr())
    } else {
        PCWSTR::null()
    };
    // SAFETY: name_ptr 为空或指向以 NUL 结尾的宽字符串，仅在调用期间使用。
    unsafe { GetModuleHandleW(name_ptr) }
}

/// 读取窗口所属线程 ID 与进程 ID。
pub fn window_thread_process_id(window: HWND) -> (u32, u32) {
    let mut process_id = 0u32;
    // SAFETY: process_id 是有效可写局部变量，窗口句柄由系统校验。
    let thread_id = unsafe { GetWindowThreadProcessId(window, Some(&mut process_id)) };
    (thread_id, process_id)
}

/// 读取窗口类名，返回写入的宽字符数。
pub fn class_name(window: HWND, buffer: &mut [u16]) -> i32 {
    // SAFETY: buffer 是可写切片，API 最多写入 buffer 可容纳的宽字符数。
    unsafe { GetClassNameW(window, buffer) }
}

/// 读取窗口标题，返回写入的宽字符数。
pub fn window_text(window: HWND, buffer: &mut [u16]) -> i32 {
    // SAFETY: buffer 是可写切片，API 最多写入 buffer 可容纳的宽字符数。
    unsafe { GetWindowTextW(window, buffer) }
}

/// 判断进程是否为 WOW64（32 位）进程。
pub fn is_wow64_process(handle: HANDLE) -> Result<bool, Error> {
    let mut wow64 = BOOL(0);
    // SAFETY: wow64 是有效可写局部变量，进程句柄由内核校验。
    unsafe { IsWow64Process(handle, &mut wow64) }?;
    Ok(wow64.as_bool())
}

/// 读取线程退出码。
pub fn exit_code_thread(handle: HANDLE, code: &mut u32) -> Result<(), Error> {
    // SAFETY: code 是有效可写局部变量，线程句柄由内核校验。
    unsafe { GetExitCodeThread(handle, code) }
}

/// 读取进程退出码。
pub fn exit_code_process(handle: HANDLE, code: &mut u32) -> Result<(), Error> {
    // SAFETY: code 是有效可写局部变量，进程句柄由内核校验。
    unsafe { GetExitCodeProcess(handle, code) }
}
