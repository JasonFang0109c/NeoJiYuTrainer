// SPDX-License-Identifier: MIT
//! 进程枚举、路径、创建时间、结束与主窗口关闭。

use crate::logger;
use crate::privilege_hlp;
use crate::string_hlp::wide_trim;
use crate::system_hlp::{write_wide_text, write_wide_units};
use std::ffi::c_void;
use std::mem::size_of;
use windows::Wdk::System::Threading::{
    NtQueryInformationProcess, NtTerminateProcess, ProcessBreakOnTermination,
};
use windows::Win32::Foundation::{
    ERROR_ACCESS_DENIED, ERROR_INVALID_PARAMETER, ERROR_NOT_FOUND, FILETIME, HANDLE,
    HWND, LPARAM, NTSTATUS, WAIT_TIMEOUT, WPARAM,
};
use windows::Win32::Storage::FileSystem::SYNCHRONIZE;
use windows::Win32::System::Diagnostics::ToolHelp::{
    PROCESSENTRY32W, Process32FirstW, Process32NextW, TH32CS_SNAPPROCESS,
};
use windows::Win32::System::Threading::{
    GetProcessTimes, PROCESS_ACCESS_RIGHTS, PROCESS_NAME_FORMAT,
    PROCESS_QUERY_INFORMATION, PROCESS_QUERY_LIMITED_INFORMATION, PROCESS_TERMINATE,
    QueryFullProcessImageNameW, TerminateProcess,
};
use windows::Win32::UI::WindowsAndMessaging::{EnumWindows, PostMessageW, WM_CLOSE};
use windows::core::{BOOL, PWSTR};

const MAX_PATH_LONG: usize = 32768;
const PROCESS_FULL_ACCESS: PROCESS_ACCESS_RIGHTS = PROCESS_ACCESS_RIGHTS(0x1F0FFF);

/// 终止结果状态，供 Python 侧组装既有提示文本。
pub const TERMINATE_ALREADY_GONE: i32 = 0;
pub const TERMINATE_CALLED: i32 = 1;
pub const TERMINATE_OPEN_ACCESS_DENIED: i32 = 3;
pub const TERMINATE_OPEN_FAILED: i32 = 4;
pub const TERMINATE_CALL_FAILED: i32 = 5;
/// 目标被标记为关键系统进程，拒绝结束以避免蓝屏。
pub const TERMINATE_CRITICAL: i32 = 6;

/// 终止结果输出结构，字段与 Python 侧字典一一对应。
#[repr(C)]
#[derive(Clone, Copy, Default)]
pub struct TerminateOutcome {
    pub status: i32,
    pub error_code: i32,
    pub success: i32,
    pub forced: i32,
    pub gone: i32,
    pub elevatable: i32,
}

fn process_creation_time_from_handle(handle: HANDLE) -> windows::core::Result<u64> {
    let mut creation = FILETIME {
        dwLowDateTime: 0,
        dwHighDateTime: 0,
    };
    let mut exit = FILETIME {
        dwLowDateTime: 0,
        dwHighDateTime: 0,
    };
    let mut kernel = FILETIME {
        dwLowDateTime: 0,
        dwHighDateTime: 0,
    };
    let mut user = FILETIME {
        dwLowDateTime: 0,
        dwHighDateTime: 0,
    };
    // SAFETY: handle 有效，四个 FILETIME 输出指针可写。
    unsafe {
        GetProcessTimes(handle, &mut creation, &mut exit, &mut kernel, &mut user)
    }?;
    Ok(((creation.dwHighDateTime as u64) << 32) | creation.dwLowDateTime as u64)
}

fn process_handle_matches_creation(
    handle: HANDLE,
    expected: Option<u64>,
) -> windows::core::Result<bool> {
    match expected {
        Some(expected) => {
            process_creation_time_from_handle(handle).map(|value| value == expected)
        }
        None => Ok(true),
    }
}

fn already_gone() -> TerminateOutcome {
    TerminateOutcome {
        status: TERMINATE_ALREADY_GONE,
        error_code: 0,
        success: 1,
        forced: 0,
        gone: 1,
        elevatable: 0,
    }
}

fn terminate_call_failed(error: windows::core::Error) -> TerminateOutcome {
    let error = crate::error_hlp::error_code(&error);
    let denied = error == ERROR_ACCESS_DENIED.0;
    TerminateOutcome {
        status: TERMINATE_CALL_FAILED,
        error_code: error as i32,
        success: 0,
        forced: 1,
        gone: 0,
        elevatable: i32::from(denied),
    }
}

fn check_termination_identity(
    handle: HANDLE,
    creation: Option<u64>,
) -> Result<(), TerminateOutcome> {
    // 必须验证实际用于终止的句柄，按 PID 重新查询可能命中不同进程。
    match process_handle_matches_creation(handle, creation) {
        Ok(true) => Ok(()),
        Ok(false) => Err(already_gone()),
        Err(error) => Err(terminate_call_failed(error)),
    }
}

fn read_process_path(pid: u32, buffer: &mut [u16]) -> Option<usize> {
    let handle = match open_process(pid, PROCESS_QUERY_LIMITED_INFORMATION) {
        Ok(handle) => handle,
        Err(error) => {
            let error = crate::error_hlp::error_code(&error);
            logger::debug(format!("打开进程读取路径失败：PID={pid} error={error}"));
            return None;
        }
    };
    let mut size = buffer.len() as u32;
    // SAFETY: handle 有效，buffer 与 size 在调用期间有效。
    let ok = unsafe {
        QueryFullProcessImageNameW(
            handle,
            PROCESS_NAME_FORMAT(0),
            PWSTR(buffer.as_mut_ptr()),
            &mut size,
        )
    };
    crate::win_hlp::close_handle(handle);
    if ok.is_err() || size == 0 {
        None
    } else {
        Some(size as usize)
    }
}

/// 读取进程完整映像路径；失败返回 `None`。
pub fn process_path(pid: u32) -> Option<Vec<u16>> {
    let mut buffer = vec![0u16; MAX_PATH_LONG];
    let length = read_process_path(pid, &mut buffer)?;
    Some(buffer[..length].to_vec())
}

fn open_process(
    pid: u32,
    access: PROCESS_ACCESS_RIGHTS,
) -> windows::core::Result<HANDLE> {
    crate::win_hlp::open_process(access, false, pid)
}

fn query_break_on_termination(handle: HANDLE) -> Option<bool> {
    let mut critical: u32 = 0;
    let mut returned = 0u32;
    // SAFETY: handle 有效，ProcessBreakOnTermination 需要 4 字节可写缓冲区，returned 可写。
    let status = unsafe {
        NtQueryInformationProcess(
            handle,
            ProcessBreakOnTermination,
            &mut critical as *mut u32 as *mut c_void,
            size_of::<u32>() as u32,
            &mut returned,
        )
    };
    if status.0 >= 0 {
        Some(critical != 0)
    } else {
        None
    }
}

fn process_image_name(pid: u32) -> Option<String> {
    let snapshot =
        match crate::win_hlp::create_toolhelp32_snapshot(TH32CS_SNAPPROCESS, 0) {
            Ok(handle) => handle,
            Err(_) => return None,
        };
    let mut entry = PROCESSENTRY32W {
        dwSize: size_of::<PROCESSENTRY32W>() as u32,
        ..Default::default()
    };
    // SAFETY: snapshot 有效，entry 可写。
    let mut ok = unsafe { Process32FirstW(snapshot, &mut entry) }.is_ok();
    let mut found = None;
    while ok {
        if entry.th32ProcessID == pid {
            let end = entry
                .szExeFile
                .iter()
                .position(|&value| value == 0)
                .unwrap_or(entry.szExeFile.len());
            found = Some(
                String::from_utf16_lossy(&entry.szExeFile[..end]).to_ascii_lowercase(),
            );
            break;
        }
        // SAFETY: snapshot 与 entry 有效，失败表示枚举结束。
        ok = unsafe { Process32NextW(snapshot, &mut entry) }.is_ok();
    }
    crate::win_hlp::close_handle(snapshot);
    found
}

fn is_critical_process_name(name: &str) -> bool {
    matches!(
        name,
        "system"
            | "registry"
            | "secure system"
            | "memory compression"
            | "csrss.exe"
            | "wininit.exe"
            | "smss.exe"
            | "services.exe"
            | "lsass.exe"
            | "lsaiso.exe"
            | "winlogon.exe"
    )
}

/// 判断目标是否为关键系统进程（ProcessBreakOnTermination）。
///
/// 查询成功时按系统标记判断；查询失败时只按关键系统进程名单保守判断，
/// 其余进程交给后续打开/结束路径（权限不足会返回拒绝访问，而不是误报关键进程）。
pub fn process_is_critical(pid: u32) -> bool {
    if pid <= 4 {
        return true;
    }
    for access in [PROCESS_QUERY_LIMITED_INFORMATION, PROCESS_QUERY_INFORMATION] {
        let Ok(handle) = open_process(pid, access) else {
            continue;
        };
        let result = query_break_on_termination(handle);
        crate::win_hlp::close_handle(handle);
        if let Some(value) = result {
            return value;
        }
    }
    process_image_name(pid).is_some_and(|name| is_critical_process_name(&name))
}

/// 读取进程创建时间（FILETIME 整数）。
pub fn process_creation_time(pid: u32) -> Option<u64> {
    let handle = match open_process(pid, PROCESS_QUERY_LIMITED_INFORMATION) {
        Ok(handle) => handle,
        Err(error) => {
            let error = crate::error_hlp::error_code(&error);
            logger::debug(format!("打开进程读取创建时间失败：PID={pid} error={error}"));
            return None;
        }
    };
    let creation = process_creation_time_from_handle(handle);
    crate::win_hlp::close_handle(handle);
    creation.ok()
}

/// 判断进程是否仍存活，可按创建时间排除 PID 复用。
pub fn is_process_alive(pid: u32, creation: Option<u64>) -> bool {
    let handle = match open_process(pid, PROCESS_ACCESS_RIGHTS(SYNCHRONIZE.0)) {
        Ok(handle) => handle,
        Err(error) => {
            let error = crate::error_hlp::error_code(&error);
            return error != ERROR_INVALID_PARAMETER.0 && error != ERROR_NOT_FOUND.0;
        }
    };
    let waited = crate::win_hlp::wait_for_single_object(handle, 0);
    crate::win_hlp::close_handle(handle);
    if waited != WAIT_TIMEOUT {
        return false;
    }
    match creation {
        None => true,
        Some(expected) => match process_creation_time(pid) {
            Some(current) => current == expected,
            None => true,
        },
    }
}

struct WindowCloseContext {
    pid: u32,
    count: usize,
}

unsafe extern "system" fn close_window_callback(hwnd: HWND, lparam: LPARAM) -> BOOL {
    // SAFETY: lparam 来自本模块传入的有效上下文指针。
    let context = unsafe { &mut *(lparam.0 as *mut WindowCloseContext) };
    let (_, owner) = crate::win_hlp::window_thread_process_id(hwnd);
    if owner == context.pid {
        // SAFETY: hwnd 有效，发送 WM_CLOSE 不需要额外缓冲区。
        unsafe {
            let _ = PostMessageW(Some(hwnd), WM_CLOSE, WPARAM(0), LPARAM(0));
        }
        context.count += 1;
    }
    BOOL(1)
}

/// 向指定进程的全部顶层窗口发送 WM_CLOSE，返回窗口数量。
pub fn close_main_windows(pid: u32) -> usize {
    let mut context = WindowCloseContext { pid, count: 0 };
    // SAFETY: 回调只在本次调用期间执行，上下文在栈上有效。
    unsafe {
        let _ = EnumWindows(
            Some(close_window_callback),
            LPARAM(&mut context as *mut WindowCloseContext as isize),
        );
    }
    context.count
}

/// 进程枚举回调：PID、映像名、路径指针均在回调期间有效。
pub type ProcessEnumCallback =
    Option<unsafe extern "system" fn(u32, *const u16, *const u16, *mut c_void)>;

/// 枚举本机进程，返回 Win32 错误码（0 表示成功）。
///
/// # Safety
/// `callback` 可为空；`context` 原样传给回调，生命周期由调用方保证。
pub unsafe fn enumerate_processes(
    include_path: bool,
    callback: ProcessEnumCallback,
    context: *mut c_void,
) -> u32 {
    let snapshot =
        match crate::win_hlp::create_toolhelp32_snapshot(TH32CS_SNAPPROCESS, 0) {
            Ok(handle) => handle,
            Err(error) => return crate::error_hlp::error_code(&error),
        };
    let mut entry = PROCESSENTRY32W {
        dwSize: size_of::<PROCESSENTRY32W>() as u32,
        ..Default::default()
    };
    // SAFETY: snapshot 有效，entry 可写且大小已填。
    let first = unsafe { Process32FirstW(snapshot, &mut entry) };
    let mut path_buf = vec![0u16; if include_path { MAX_PATH_LONG + 1 } else { 1 }];
    if let Err(error) = first {
        let error = crate::error_hlp::error_code(&error);
        crate::win_hlp::close_handle(snapshot);
        return error;
    }
    loop {
        let pid = entry.th32ProcessID;
        if pid > 0 {
            let mut name = wide_trim(&entry.szExeFile).to_vec();
            name.push(0);
            if include_path {
                if let Some(length) =
                    read_process_path(pid, &mut path_buf[..MAX_PATH_LONG])
                {
                    path_buf[length] = 0;
                } else {
                    path_buf[0] = 0;
                }
            } else {
                path_buf[0] = 0;
            }
            if let Some(call) = callback {
                // SAFETY: 回调与上下文由调用方保证有效，宽字符串在调用期间有效。
                unsafe {
                    call(pid, name.as_ptr(), path_buf.as_ptr(), context);
                }
            }
        }
        // SAFETY: snapshot 与 entry 有效，失败表示枚举结束。
        let next = unsafe { Process32NextW(snapshot, &mut entry) }.is_ok();
        if !next {
            break;
        }
    }
    crate::win_hlp::close_handle(snapshot);
    0
}

fn terminate_ordinary(
    pid: u32,
    creation: Option<u64>,
    timeout_ms: u32,
) -> TerminateOutcome {
    if !is_process_alive(pid, creation) {
        return already_gone();
    }
    if process_is_critical(pid) {
        return TerminateOutcome {
            status: TERMINATE_CRITICAL,
            error_code: 0,
            success: 0,
            forced: 0,
            gone: 0,
            elevatable: 0,
        };
    }
    let _ = privilege_hlp::enable_privilege_for_current("SeDebugPrivilege");
    let access = PROCESS_ACCESS_RIGHTS(
        PROCESS_TERMINATE.0 | SYNCHRONIZE.0 | PROCESS_QUERY_LIMITED_INFORMATION.0,
    );
    let handle = match open_process(pid, access) {
        Ok(handle) => handle,
        Err(error) => {
            let error = crate::error_hlp::error_code(&error);
            if error == ERROR_INVALID_PARAMETER.0 || error == ERROR_NOT_FOUND.0 {
                return already_gone();
            }
            let denied = error == ERROR_ACCESS_DENIED.0;
            return TerminateOutcome {
                status: if denied {
                    TERMINATE_OPEN_ACCESS_DENIED
                } else {
                    TERMINATE_OPEN_FAILED
                },
                error_code: error as i32,
                success: 0,
                forced: 1,
                gone: 0,
                elevatable: i32::from(denied),
            };
        }
    };
    if let Err(outcome) = check_termination_identity(handle, creation) {
        crate::win_hlp::close_handle(handle);
        return outcome;
    }
    // SAFETY: handle 有效且有终止权限，退出码固定为 1。
    let killed = unsafe { TerminateProcess(handle, 1) };
    if let Err(error) = killed {
        crate::win_hlp::close_handle(handle);
        return terminate_call_failed(error);
    }
    let _ = crate::win_hlp::wait_for_single_object(handle, timeout_ms);
    crate::win_hlp::close_handle(handle);
    let gone = !is_process_alive(pid, creation);
    logger::debug(format!("TerminateProcess 已调用：PID={pid} 已退出={gone}"));
    TerminateOutcome {
        status: TERMINATE_CALLED,
        error_code: 0,
        success: i32::from(gone),
        forced: 1,
        gone: i32::from(gone),
        elevatable: 0,
    }
}

fn terminate_nt(
    pid: u32,
    creation: Option<u64>,
    timeout_ms: u32,
    exit_code: u32,
) -> TerminateOutcome {
    if !is_process_alive(pid, creation) {
        return already_gone();
    }
    if process_is_critical(pid) {
        return TerminateOutcome {
            status: TERMINATE_CRITICAL,
            error_code: 0,
            success: 0,
            forced: 0,
            gone: 0,
            elevatable: 0,
        };
    }
    let _ = privilege_hlp::enable_privilege_for_current("SeDebugPrivilege");
    let mut error = ERROR_ACCESS_DENIED.0 as i32;
    let mut last_status = 0i32;
    let mut succeeded = false;
    let terminate_access = if creation.is_some() {
        PROCESS_ACCESS_RIGHTS(PROCESS_TERMINATE.0 | PROCESS_QUERY_LIMITED_INFORMATION.0)
    } else {
        PROCESS_TERMINATE
    };
    for access in [terminate_access, PROCESS_FULL_ACCESS] {
        let access = PROCESS_ACCESS_RIGHTS(access.0 | SYNCHRONIZE.0);
        let handle = match open_process(pid, access) {
            Ok(handle) => handle,
            Err(err) => {
                error = crate::error_hlp::error_code(&err) as i32;
                continue;
            }
        };
        if let Err(outcome) = check_termination_identity(handle, creation) {
            crate::win_hlp::close_handle(handle);
            return outcome;
        }
        // SAFETY: handle 有效，调用原生终止例程。
        let status =
            unsafe { NtTerminateProcess(Some(handle), NTSTATUS(exit_code as i32)) };
        last_status = status.0;
        error = if status.0 >= 0 { 0 } else { status.0 };
        let _ = crate::win_hlp::wait_for_single_object(handle, timeout_ms);
        crate::win_hlp::close_handle(handle);
        if status.0 >= 0 {
            succeeded = true;
            break;
        }
    }
    let gone = !is_process_alive(pid, creation);
    logger::debug(format!(
        "NtTerminateProcess 调用结束：PID={pid} 成功={succeeded} 状态=0x{last_status:08X} 已退出={gone}"
    ));
    if gone {
        return TerminateOutcome {
            status: TERMINATE_CALLED,
            error_code: 0,
            success: 1,
            forced: 1,
            gone: 1,
            elevatable: 0,
        };
    }
    let denied = error == ERROR_ACCESS_DENIED.0 as i32;
    TerminateOutcome {
        status: TERMINATE_CALL_FAILED,
        error_code: error,
        success: 0,
        forced: 1,
        gone: 0,
        elevatable: i32::from(denied),
    }
}

/// 结束进程；`use_nt` 非零时走 `NtTerminateProcess` 权限阶梯。
pub fn terminate_process(
    pid: u32,
    creation: Option<u64>,
    timeout_ms: u32,
    exit_code: u32,
    use_nt: bool,
) -> TerminateOutcome {
    if use_nt {
        terminate_nt(pid, creation, timeout_ms, exit_code)
    } else {
        terminate_ordinary(pid, creation, timeout_ms)
    }
}

/// 读取当前进程映像路径。
pub fn current_image_path() -> Vec<u16> {
    let mut buffer = vec![0u16; MAX_PATH_LONG];
    let length = crate::win_hlp::module_file_name(None, &mut buffer);
    if length == 0 || length as usize >= buffer.len() {
        return Vec::new();
    }
    buffer.truncate(length as usize);
    buffer
}

/// 供系统 API 导出层使用：写出路径并返回是否成功。
///
/// # Safety
/// `out` 必须指向至少 `capacity` 个可写 `u16`。
pub unsafe fn write_process_path(pid: u32, out: *mut u16, capacity: i32) -> i32 {
    match process_path(pid) {
        Some(value) => {
            // SAFETY: 调用方保证输出缓冲区可写，辅助函数会截断并补 NUL。
            let written = unsafe { write_wide_units(out, capacity, &value) };
            if written >= 0 { 1 } else { 0 }
        }
        None => {
            // SAFETY: 失败时也要写出可安全读取的空字符串。
            unsafe {
                write_wide_text(out, capacity, "");
            }
            0
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn process_handle_creation_check_uses_the_open_process_identity() {
        let handle = open_process(
            crate::win_hlp::current_process_id(),
            PROCESS_QUERY_LIMITED_INFORMATION,
        )
        .expect("打开当前进程句柄");
        let creation = process_creation_time_from_handle(handle).expect("读取创建时间");

        assert!(process_handle_matches_creation(handle, Some(creation)).unwrap());
        assert!(!process_handle_matches_creation(handle, Some(creation + 1)).unwrap());
        assert!(process_handle_matches_creation(handle, None).unwrap());

        crate::win_hlp::close_handle(handle);
    }
}
