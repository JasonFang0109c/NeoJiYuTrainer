// SPDX-License-Identifier: MIT
//! 课堂助手宿主核心：定位学生端、窗口修复、假全屏、注入与密码读取。

use crate::app;
use crate::app_public::{PART_HOOKER, PART_INI, WorkerCallbacks};
use crate::logger;
use crate::msg_center;
use crate::nt_hlp;
use crate::path_helper;
use crate::process_hlp;
use crate::reg_hlp;
use crate::string_hlp::{
    concat_wide, format_pointer, from_wide_buffer, to_wide, wide_contains,
    wide_eq_ignore_ascii_case, wide_eq_str, wide_to_string, wide_trim, wtoi, wtol,
};
use crate::string_split::split_wide;
use crate::sys_hlp;
use std::cell::{Ref, RefCell, RefMut};
use std::ffi::c_void;
use std::mem::size_of;
use std::sync::OnceLock;
use std::sync::atomic::{AtomicPtr, Ordering};
use windows_sys::Win32::Foundation::{
    CloseHandle, GetLastError, HANDLE, HWND, LPARAM, LRESULT, RECT, STATUS_INVALID_CID,
    STATUS_INVALID_HANDLE, WPARAM,
};
use windows_sys::Win32::System::Diagnostics::Debug::WriteProcessMemory;
use windows_sys::Win32::System::Diagnostics::ToolHelp::{
    CreateToolhelp32Snapshot, MODULEENTRY32W, Module32FirstW, Module32NextW,
    TH32CS_SNAPMODULE, TH32CS_SNAPMODULE32,
};
use windows_sys::Win32::System::LibraryLoader::{GetModuleHandleW, GetProcAddress};
use windows_sys::Win32::System::Memory::{
    MEM_COMMIT, MEM_RELEASE, PAGE_READWRITE, VirtualAllocEx, VirtualFreeEx,
};
use windows_sys::Win32::System::Registry::{
    HKEY, KEY_READ, KEY_WOW64_64KEY, REG_BINARY, RegCloseKey, RegDeleteTreeW,
    RegOpenKeyExW, RegQueryValueExW,
};
use windows_sys::Win32::System::Services::{
    CloseServiceHandle, ControlService, DeleteService, OpenSCManagerW, OpenServiceW,
    SC_MANAGER_CONNECT, SERVICE_CONTROL_STOP, SERVICE_QUERY_STATUS, SERVICE_STATUS,
    SERVICE_STOP,
};
use windows_sys::Win32::System::StationsAndDesktops::{
    CloseDesktop, EnumDesktopWindows, HDESK, OpenDesktopW,
};
use windows_sys::Win32::System::Threading::{
    CREATE_NO_WINDOW, CreateProcessW, CreateRemoteThread, GetCurrentThreadId,
    GetExitCodeProcess, GetExitCodeThread, IsWow64Process, OpenProcess, OpenThread,
    PROCESS_INFORMATION, PROCESS_QUERY_LIMITED_INFORMATION, STARTUPINFOW, Sleep,
    WaitForSingleObject,
};
use windows_sys::Win32::UI::Shell::PathRemoveFileSpecW;
use windows_sys::Win32::UI::WindowsAndMessaging::{
    CallNextHookEx, FindWindowExW, FindWindowW, GW_OWNER, GWL_EXSTYLE, GWL_STYLE,
    GetClassNameW, GetWindow, GetWindowLongW, GetWindowRect, GetWindowTextW,
    GetWindowThreadProcessId, HCBT_ACTIVATE, HWND_NOTOPMOST, HWND_TOPMOST, IDCANCEL,
    IDYES, IsWindowVisible, KillTimer, MB_ICONERROR, MB_ICONEXCLAMATION, MB_TOPMOST,
    MB_YESNOCANCEL, MSG, MSGBOXPARAMSW, MessageBoxIndirectW, MessageBoxW,
    MsgWaitForMultipleObjects, PM_NOREMOVE, PeekMessageW, QS_SENDMESSAGE, SM_CXSCREEN,
    SM_CYSCREEN, SW_HIDE, SWP_DRAWFRAME, SWP_NOACTIVATE, SWP_NOMOVE, SWP_NOSIZE,
    SWP_NOZORDER, SWP_SHOWWINDOW, SendMessageW, SetTimer, SetWindowLongW, SetWindowPos,
    SetWindowsHookExW, ShowWindow, UnhookWindowsHookEx, WH_CBT, WM_SIZE, WS_BORDER,
    WS_EX_APPWINDOW, WS_EX_NOACTIVATE, WS_EX_TOPMOST, WS_OVERLAPPEDWINDOW, WS_SYSMENU,
};

const TIMER_RESET_PID: usize = 40115;
const HELPER_RETRY_MS: u64 = 15_000;
const TIMER_CK: usize = 40116;
const TIMER_REJECT_UNLOAD: usize = 40117;
const INJECT_RETRY_LIMIT: u32 = 6;
const INJECT_RETRY_DELAY_MS: u64 = 2000;
const WAIT_OBJECT_0: u32 = 0;
const WAIT_TIMEOUT: u32 = 0x102;
const WAIT_FAILED: u32 = u32::MAX;
const MAX_PATH: usize = 260;

type ThreadStartRoutine = Option<unsafe extern "system" fn(*mut c_void) -> u32>;

static CURRENT_WORKER: AtomicPtr<TrainerWorker> = AtomicPtr::new(std::ptr::null_mut());
static HOOKER_MODULE_NAME: OnceLock<Vec<u16>> = OnceLock::new();

fn hooker_module_name(pid: u32) -> Vec<u16> {
    // 32 位目标实际由 Inject32 加载 GuardX86.dll；桌面端传进来的
    // PART_HOOKER 在 64 位 Python 下是 GuardX64.dll，卸载与日志必须按目标
    // 位数取名。
    if is_wow64_target(pid) {
        return to_wide("GuardX86.dll");
    }
    HOOKER_MODULE_NAME
        .get_or_init(|| {
            let full = app::part_path(PART_HOOKER);
            path_helper::get_file_name(&full)
        })
        .clone()
}

fn handle_from_wide_z(value: &[u16]) -> Vec<u16> {
    let mut result = wide_trim(value).to_vec();
    result.push(0);
    result
}

fn wait_with_sent_messages(handle: HANDLE, timeout: u32) -> u32 {
    // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
    let started =
        unsafe { windows_sys::Win32::System::SystemInformation::GetTickCount() };
    loop {
        // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
        let elapsed =
            unsafe { windows_sys::Win32::System::SystemInformation::GetTickCount() }
                .wrapping_sub(started);
        if elapsed >= timeout {
            return WAIT_TIMEOUT;
        }
        let slice = (timeout - elapsed).min(50);
        let handles = [handle];
        // SAFETY: handles 数组包含一个有效句柄，等待期间有效。
        let wait = unsafe {
            MsgWaitForMultipleObjects(1, handles.as_ptr(), 0, slice, QS_SENDMESSAGE)
        };
        if wait == WAIT_OBJECT_0 {
            return WAIT_OBJECT_0;
        }
        if wait == WAIT_FAILED {
            return WAIT_FAILED;
        }
        // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
        let mut message: MSG = unsafe { std::mem::zeroed() };
        // SAFETY: 消息结构可写，仅取出 sent message 驱动系统分发。
        unsafe {
            PeekMessageW(&mut message, std::ptr::null_mut(), 0, 0, PM_NOREMOVE);
        }
    }
}

fn directory_of(path: &[u16]) -> Vec<u16> {
    let value = wide_trim(path);
    match value
        .iter()
        .rposition(|&ch| ch == b'\\' as u16 || ch == b'/' as u16)
    {
        Some(index) => value[..index].to_vec(),
        None => Vec::new(),
    }
}

fn file_exists_wide(path: &[u16]) -> bool {
    let mut value = wide_trim(path).to_vec();
    if value.is_empty() {
        return false;
    }
    value.push(0);
    // SAFETY: value 为有效 NUL 结尾路径。
    unsafe {
        windows_sys::Win32::Storage::FileSystem::GetFileAttributesW(value.as_ptr())
            != u32::MAX
    }
}

fn join_wide(directory: &[u16], name: &str) -> Vec<u16> {
    let mut result = wide_trim(directory).to_vec();
    if !result.is_empty() && result.last() != Some(&(b'\\' as u16)) {
        result.push(b'\\' as u16);
    }
    result.extend(to_wide(name));
    result
}

fn run_inject32_process(pid: u32, hooker_path: &[u16]) -> bool {
    let directory = directory_of(hooker_path);
    if directory.is_empty() {
        logger::error("32 位注入失败：Hook DLL 路径无效");
        return false;
    }
    let helper = join_wide(&directory, "NeoJiYuTrainerInject32.exe");
    let dll = join_wide(&directory, "GuardX86.dll");
    if !file_exists_wide(&helper) || !file_exists_wide(&dll) {
        logger::error("32 位注入失败：缺少 NeoJiYuTrainerInject32.exe 或 GuardX86.dll");
        return false;
    }
    let helper_z = handle_from_wide_z(&helper);
    let mut command = to_wide(&format!(
        "\"{}\" {pid} \"{}\"",
        wide_to_string(&helper),
        wide_to_string(&dll)
    ));
    command.push(0);
    // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
    let mut startup: STARTUPINFOW = unsafe { std::mem::zeroed() };
    startup.cb = size_of::<STARTUPINFOW>() as u32;
    // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
    let mut process: PROCESS_INFORMATION = unsafe { std::mem::zeroed() };
    // SAFETY: 应用与命令行均为有效宽字符串，结构体指针可写。
    let created = unsafe {
        CreateProcessW(
            helper_z.as_ptr(),
            command.as_mut_ptr(),
            std::ptr::null(),
            std::ptr::null(),
            0,
            CREATE_NO_WINDOW,
            std::ptr::null(),
            std::ptr::null(),
            &startup,
            &mut process,
        )
    };
    if created == 0 {
        logger::error2(format!(
            "32 位注入失败：启动注入器错误 {}",
            // SAFETY: 读取当前线程最近一次 Win32 错误码，无内存安全前置条件。
            unsafe { GetLastError() }
        ));
        return false;
    }
    let waited = wait_with_sent_messages(process.hProcess, 30000);
    let mut exit_code = 1u32;
    if waited == WAIT_OBJECT_0 {
        // SAFETY: process.hProcess 为有效进程句柄。
        unsafe {
            GetExitCodeProcess(process.hProcess, &mut exit_code);
        }
    }
    // SAFETY: 两个句柄由 CreateProcessW 返回且尚未关闭。
    unsafe {
        CloseHandle(process.hThread);
        CloseHandle(process.hProcess);
    }
    if waited != WAIT_OBJECT_0 {
        logger::error("32 位注入器等待超时");
        return false;
    }
    if exit_code != 0 {
        logger::error(format!(
            "32 位注入器未能加载 GuardX86.dll：{}（退出码 {exit_code}）",
            describe_inject32_failure(exit_code)
        ));
        return false;
    }
    true
}

/// 在当前已加载防护模块的 64 位目标里远程调用指定导出。
fn call_guard_export_x64(
    pid: u32,
    dll_path: &[u16],
    module_name: &[u16],
    export_name: &str,
) -> bool {
    let base = find_remote_module_base(pid, module_name);
    if base == 0 {
        logger::error(format!(
            "调用防护导出失败：目标未加载 {}",
            wide_to_string(module_name)
        ));
        return false;
    }
    let Some(data) = crate::pe_helper::read_whole_file(dll_path) else {
        logger::error("调用防护导出失败：读取防护 DLL 失败");
        return false;
    };
    let Some(rva) = crate::pe_helper::export_rva(&data, export_name) else {
        logger::error(format!(
            "调用防护导出失败：防护 DLL 缺少 {export_name} 导出"
        ));
        return false;
    };
    let process = match nt_hlp::open_process_nt(pid) {
        Ok(handle) => handle,
        Err(status) => {
            logger::error2(format!(
                "调用防护导出失败：打开目标进程失败 0x{status:08X}"
            ));
            return false;
        }
    };
    let Some(start_addr) = base.checked_add(rva as usize) else {
        // SAFETY: process 句柄有效且尚未关闭。
        unsafe {
            CloseHandle(process);
        }
        return false;
    };
    let function: unsafe extern "system" fn(*mut c_void) -> u32 =
        // SAFETY: start_addr 是目标模块内解析出的导出函数入口，无参数调用。
        unsafe { std::mem::transmute(start_addr as *const c_void) };
    let mut thread_id = 0u32;
    // SAFETY: 进程句柄有效，函数地址位于目标模块，参数为空。
    let thread = unsafe {
        CreateRemoteThread(
            process,
            std::ptr::null(),
            0,
            Some(function),
            std::ptr::null_mut(),
            0,
            &mut thread_id,
        )
    };
    if thread.is_null() {
        // SAFETY: 读取当前线程最近一次 Win32 错误码，无内存安全前置条件。
        let error = unsafe { GetLastError() };
        logger::error2(format!("调用防护导出失败：CreateRemoteThread 错误 {error}"));
        // SAFETY: process 句柄有效且尚未关闭。
        unsafe {
            CloseHandle(process);
        }
        return false;
    }
    let waited = wait_with_sent_messages(thread, 30000);
    let mut exit_code = 0u32;
    if waited == WAIT_OBJECT_0 {
        // SAFETY: thread 是有效远程线程句柄。
        unsafe {
            GetExitCodeThread(thread, &mut exit_code);
        }
    }
    // SAFETY: 两个句柄由对应 API 返回且尚未关闭。
    unsafe {
        CloseHandle(thread);
        CloseHandle(process);
    }
    if waited != WAIT_OBJECT_0 {
        logger::error("调用防护导出失败：等待远程导出调用超时");
        return false;
    }
    if exit_code == 0 {
        logger::error(format!("调用防护导出失败：{export_name} 返回失败"));
        return false;
    }
    true
}

fn call_guard_install_x64(pid: u32, dll_path: &[u16], module_name: &[u16]) -> bool {
    call_guard_export_x64(pid, dll_path, module_name, "JiyuGuardInstall")
}

/// 通过 32 位注入器在已加载模块的目标进程里调用指定导出。
fn run_call_export32_process(
    pid: u32,
    dll_path: &[u16],
    module_name: &str,
    export_name: &str,
) -> bool {
    let directory = directory_of(dll_path);
    if directory.is_empty() {
        logger::error("32 位导出调用失败：防护 DLL 路径无效");
        return false;
    }
    let helper = join_wide(&directory, "NeoJiYuTrainerInject32.exe");
    let dll = join_wide(&directory, module_name);
    if !file_exists_wide(&helper) || !file_exists_wide(&dll) {
        logger::error(format!(
            "32 位导出调用失败：缺少 NeoJiYuTrainerInject32.exe 或 {module_name}"
        ));
        return false;
    }
    let helper_z = handle_from_wide_z(&helper);
    let mut command = to_wide(&format!(
        "\"{}\" --call {pid} \"{}\" \"{module_name}\" \"{export_name}\"",
        wide_to_string(&helper),
        wide_to_string(&dll)
    ));
    command.push(0);
    // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
    let mut startup: STARTUPINFOW = unsafe { std::mem::zeroed() };
    startup.cb = size_of::<STARTUPINFOW>() as u32;
    // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
    let mut process: PROCESS_INFORMATION = unsafe { std::mem::zeroed() };
    // SAFETY: 应用与命令行均为有效宽字符串，结构体指针可写。
    let created = unsafe {
        CreateProcessW(
            helper_z.as_ptr(),
            command.as_mut_ptr(),
            std::ptr::null(),
            std::ptr::null(),
            0,
            CREATE_NO_WINDOW,
            std::ptr::null(),
            std::ptr::null(),
            &startup,
            &mut process,
        )
    };
    if created == 0 {
        logger::error2(format!(
            "32 位导出调用失败：启动注入器错误 {}",
            // SAFETY: 读取当前线程最近一次 Win32 错误码，无内存安全前置条件。
            unsafe { GetLastError() }
        ));
        return false;
    }
    let waited = wait_with_sent_messages(process.hProcess, 30000);
    let mut exit_code = 1u32;
    if waited == WAIT_OBJECT_0 {
        // SAFETY: process.hProcess 为有效进程句柄。
        unsafe {
            GetExitCodeProcess(process.hProcess, &mut exit_code);
        }
    }
    // SAFETY: 两个句柄由 CreateProcessW 返回且尚未关闭。
    unsafe {
        CloseHandle(process.hThread);
        CloseHandle(process.hProcess);
    }
    if waited != WAIT_OBJECT_0 {
        logger::error("32 位导出调用等待超时");
        return false;
    }
    if exit_code != 0 {
        logger::error(format!(
            "32 位导出调用失败：{}（退出码 {exit_code}）",
            describe_inject32_failure(exit_code)
        ));
        return false;
    }
    true
}

/// 把 32 位注入器的退出码翻译成便于排查的原因。
fn describe_inject32_failure(code: u32) -> &'static str {
    match code {
        2 => "命令行参数无效",
        10 => "打开目标进程失败（权限不足或被安全软件拦截）",
        12 => "写入目标进程内存失败",
        15 => "等待远程 LoadLibraryW 超时",
        17 => "LoadLibraryW 返回空（目标自检拒绝或依赖缺失）",
        22 => "调用导出时打开目标进程失败",
        24 => "等待远程导出调用超时",
        25 => "FreeLibrary 返回失败",
        26 => "目标进程未加载防护模块或模块卸载失败",
        27 => "无法读取防护 DLL 或缺少导出表",
        28 => "防护 DLL 中找不到 JiyuGuardInstall 导出",
        29 => "JiyuGuardInstall 返回失败",
        200..=255 => "VirtualAllocEx 失败",
        300..=399 => "CreateRemoteThread 失败",
        400..=499 => "远程线程调用失败",
        _ => "未知错误",
    }
}

fn is_wow64_target(pid: u32) -> bool {
    // SAFETY: 参数均为有效值。
    let process = unsafe { OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid) };
    if process.is_null() {
        return false;
    }
    let mut wow64 = 0i32;
    // SAFETY: process 有效且 wow64 可写。
    unsafe {
        IsWow64Process(process, &mut wow64);
        CloseHandle(process);
    }
    wow64 != 0
}

fn run_unload32_process(pid: u32, module_name: &[u16]) -> bool {
    let directory = directory_of(&app::part_path(PART_HOOKER));
    if directory.is_empty() {
        logger::error("32 位卸载失败：Hook DLL 路径无效");
        return false;
    }
    let helper = join_wide(&directory, "NeoJiYuTrainerInject32.exe");
    if !file_exists_wide(&helper) {
        logger::error("32 位卸载失败：缺少 NeoJiYuTrainerInject32.exe");
        return false;
    }
    let helper_z = handle_from_wide_z(&helper);
    let mut command = to_wide(&format!(
        "\"{}\" --unload {pid} \"{}\"",
        wide_to_string(&helper),
        wide_to_string(module_name)
    ));
    command.push(0);
    // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
    let mut startup: STARTUPINFOW = unsafe { std::mem::zeroed() };
    startup.cb = size_of::<STARTUPINFOW>() as u32;
    // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
    let mut process: PROCESS_INFORMATION = unsafe { std::mem::zeroed() };
    // SAFETY: 应用与命令行均为有效宽字符串，结构体指针可写。
    let created = unsafe {
        CreateProcessW(
            helper_z.as_ptr(),
            command.as_mut_ptr(),
            std::ptr::null(),
            std::ptr::null(),
            0,
            CREATE_NO_WINDOW,
            std::ptr::null(),
            std::ptr::null(),
            &startup,
            &mut process,
        )
    };
    if created == 0 {
        logger::error2(format!(
            "32 位卸载失败：启动卸载器错误 {}",
            // SAFETY: 读取当前线程最近一次 Win32 错误码，无内存安全前置条件。
            unsafe { GetLastError() }
        ));
        return false;
    }
    // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
    let waited = unsafe { WaitForSingleObject(process.hProcess, 20000) };
    let mut exit_code = 1u32;
    if waited == WAIT_OBJECT_0 {
        // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
        unsafe {
            GetExitCodeProcess(process.hProcess, &mut exit_code);
        }
    }
    // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
    unsafe {
        CloseHandle(process.hThread);
        CloseHandle(process.hProcess);
    }
    if waited != WAIT_OBJECT_0 || exit_code != 0 {
        logger::error2(format!(
            "32 位卸载器未能释放 {}（退出码 {exit_code}）",
            wide_to_string(module_name)
        ));
        return false;
    }
    true
}

fn inject_dll(pid: u32, dll_path: &[u16]) -> bool {
    let remote_process = match nt_hlp::open_process_nt(pid) {
        Ok(handle) => handle,
        Err(status) => {
            logger::error2(format!("注入病毒失败！打开进程失败：0x{status:08X}"));
            return false;
        }
    };
    let dll_z = handle_from_wide_z(dll_path);
    let bytes = dll_z.len() * size_of::<u16>();
    // SAFETY: remote_process 是有效进程句柄；VirtualAllocEx 允许空地址。
    let remote = unsafe {
        VirtualAllocEx(
            remote_process,
            std::ptr::null(),
            bytes,
            MEM_COMMIT,
            PAGE_READWRITE,
        )
    };
    if remote.is_null() {
        logger::error2(format!(
            "注入失败：VirtualAllocEx 返回空，错误：{}",
            // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
            unsafe { GetLastError() }
        ));
        // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
        unsafe {
            CloseHandle(remote_process);
        }
        return false;
    }
    // SAFETY: remote 在目标进程中可写，dll_z 长度匹配。
    if unsafe {
        WriteProcessMemory(
            remote_process,
            remote,
            dll_z.as_ptr() as *const c_void,
            bytes,
            std::ptr::null_mut(),
        )
    } == 0
    {
        logger::error2(format!(
            "注入失败：WriteProcessMemory 错误：{}",
            // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
            unsafe { GetLastError() }
        ));
        // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
        unsafe {
            VirtualFreeEx(remote_process, remote, 0, MEM_RELEASE);
            CloseHandle(remote_process);
        }
        return false;
    }
    let kernel32 = to_wide_nul_simple("Kernel32");
    let load_library_name = b"LoadLibraryW\0";
    // SAFETY: 模块与函数名有效。
    let load_proc = unsafe {
        GetProcAddress(
            GetModuleHandleW(kernel32.as_ptr()),
            load_library_name.as_ptr(),
        )
    };
    // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
    let start: ThreadStartRoutine = unsafe { std::mem::transmute(load_proc) };
    let Some(start) = start else {
        logger::error2("注入线程失败! 错误：无法解析 LoadLibraryW");
        // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
        unsafe {
            VirtualFreeEx(remote_process, remote, 0, MEM_RELEASE);
            CloseHandle(remote_process);
        }
        return false;
    };
    let mut thread_id = 0u32;
    // SAFETY: 远程目标地址与函数指针对应。
    let remote_thread = unsafe {
        CreateRemoteThread(
            remote_process,
            std::ptr::null(),
            0,
            Some(start),
            remote,
            0,
            &mut thread_id,
        )
    };
    if remote_thread.is_null() {
        logger::error2(format!(
            "注入线程失败! 错误：CreateRemoteThread {}",
            // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
            unsafe { GetLastError() }
        ));
        // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
        unsafe {
            VirtualFreeEx(remote_process, remote, 0, MEM_RELEASE);
            CloseHandle(remote_process);
        }
        return false;
    }
    let wait_result = wait_with_sent_messages(remote_thread, 30000);
    let mut exit_code = 0u32;
    if wait_result == WAIT_OBJECT_0 {
        // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
        unsafe {
            GetExitCodeThread(remote_thread, &mut exit_code);
        }
    } else {
        logger::error("注入失败：等待远程 LoadLibraryW 超时");
    }
    if wait_result == WAIT_OBJECT_0 {
        // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
        unsafe {
            VirtualFreeEx(remote_process, remote, 0, MEM_RELEASE);
        }
    } else {
        logger::warn2("注入超时：保留远程路径缓冲区，避免释放后仍被读取");
    }
    // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
    unsafe {
        CloseHandle(remote_process);
        CloseHandle(remote_thread);
    }
    if wait_result != WAIT_OBJECT_0 {
        return false;
    }
    if exit_code == 0 {
        logger::error("注入失败：远程 LoadLibraryW 返回空");
        return false;
    }
    true
}

fn to_wide_nul_simple(text: &str) -> Vec<u16> {
    let mut value = to_wide(text);
    value.push(0);
    value
}

fn find_remote_module_base(pid: u32, module_name: &[u16]) -> usize {
    // SAFETY: 快照参数合法。
    let snapshot = unsafe {
        CreateToolhelp32Snapshot(TH32CS_SNAPMODULE | TH32CS_SNAPMODULE32, pid)
    };
    if snapshot == windows_sys::Win32::Foundation::INVALID_HANDLE_VALUE {
        return 0;
    }
    // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
    let mut entry: MODULEENTRY32W = unsafe { std::mem::zeroed() };
    entry.dwSize = size_of::<MODULEENTRY32W>() as u32;
    let mut result = 0usize;
    // SAFETY: snapshot 有效，entry 可写。
    if unsafe { Module32FirstW(snapshot, &mut entry) } != 0 {
        loop {
            if wide_eq_ignore_ascii_case(&entry.szModule, &wide_to_string(module_name))
            {
                result = entry.modBaseAddr as usize;
                break;
            }
            // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
            if unsafe { Module32NextW(snapshot, &mut entry) } == 0 {
                break;
            }
        }
    }
    // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
    unsafe {
        CloseHandle(snapshot);
    }
    result
}

fn find_guard_window_for_process(pid: u32) -> HWND {
    let class = to_wide_nul_simple("JiyuGuardStatusWindow");
    let title = to_wide_nul_simple("NeoJiYuTrainer Guard Window");
    // SAFETY: 字符串有效。
    let mut window = unsafe { FindWindowW(class.as_ptr(), title.as_ptr()) };
    while !window.is_null() {
        let mut owner = 0u32;
        // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
        unsafe {
            GetWindowThreadProcessId(window, &mut owner);
        }
        if owner == pid {
            return window;
        }
        // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
        window = unsafe {
            FindWindowExW(std::ptr::null_mut(), window, class.as_ptr(), title.as_ptr())
        };
    }
    std::ptr::null_mut()
}

fn tick_now() -> u64 {
    // SAFETY: GetTickCount64 无参数，只返回系统启动以来的毫秒数。
    unsafe { windows_sys::Win32::System::SystemInformation::GetTickCount64() }
}

fn read_guard_status_words(pid: u32) -> Option<[u32; 9]> {
    let mut error = 0u32;
    // SAFETY: error 可写；返回句柄在下方关闭，读取只访问映射内固定结构。
    let handle = unsafe { crate::guard_channel::guard_status_open(pid, &mut error) };
    if handle.is_null() {
        return None;
    }
    let mut words = [0u32; 9];
    // SAFETY: handle 有效，words 至少可写 9 个 u32。
    let valid = unsafe {
        crate::guard_channel::guard_status_read(
            handle,
            words.as_mut_ptr(),
            words.len() as i32,
        )
    };
    // SAFETY: handle 由 guard_status_open 返回且只关闭一次。
    unsafe {
        crate::guard_channel::guard_status_close(handle);
    }
    (valid == 1).then_some(words)
}

fn is_guard_status_present(pid: u32) -> bool {
    read_guard_status_words(pid).is_some()
}

fn is_guard_installed(pid: u32) -> bool {
    read_guard_status_words(pid).is_some_and(|words| words[7] & 0x8000_0000 == 0)
}

fn wait_for_guard_status(pid: u32) -> bool {
    for _ in 0..50 {
        if is_guard_installed(pid) {
            return true;
        }
        // SAFETY: 注入发生在宿主消息线程，短暂等待目标完成 DllMain。
        unsafe {
            Sleep(20);
        }
    }
    false
}

#[expect(
    clippy::too_many_arguments,
    reason = "参数对应策略共享内存的全部标志位，逐项传递便于核对位图"
)]
fn write_host_policy(
    mapping: HANDLE,
    allow_monitor: bool,
    allow_control: bool,
    prohibit_close: bool,
    prohibit_kill: bool,
    do_not_show_window: bool,
    allow_all_run: bool,
    band_all_run: bool,
    disable_watch_dog: bool,
    auto_force_kill: bool,
    self_protect: bool,
    self_protect_only: bool,
) -> bool {
    if mapping.is_null() {
        logger::error("写入课堂防护策略失败：共享内存映射句柄为空");
        return false;
    }
    // SAFETY: mapping 是有效的共享内存句柄。
    let view = unsafe {
        windows_sys::Win32::System::Memory::MapViewOfFile(
            mapping,
            windows_sys::Win32::System::Memory::FILE_MAP_WRITE,
            0,
            0,
            16,
        )
    };
    if view.Value.is_null() {
        // SAFETY: GetLastError 读取当前线程最后错误码。
        let error = unsafe { windows_sys::Win32::Foundation::GetLastError() };
        logger::error(format!("映射课堂防护策略共享内存失败：error={error}"));
        return false;
    }
    let mut flags = 0u32;
    if !allow_monitor {
        flags |= 1 << 0;
    }
    if !allow_control {
        flags |= 1 << 1;
    }
    if prohibit_close {
        flags |= 1 << 2;
    }
    if prohibit_kill {
        flags |= 1 << 3;
    }
    let mut reserved = 0u32;
    if do_not_show_window {
        reserved |= 1 << 1;
    }
    if disable_watch_dog {
        reserved |= 1 << 2;
    }
    if auto_force_kill {
        reserved |= 1 << 0;
    }
    if allow_all_run {
        reserved |= 1 << 4;
    }
    if band_all_run {
        reserved |= 1 << 5;
    }
    if self_protect {
        reserved |= 1 << 6;
    }
    if self_protect_only {
        reserved |= 1 << 7;
    }
    // SAFETY: 共享内存大小至少 16 字节，可写四个 DWORD。
    unsafe {
        let policy = view.Value as *mut u32;
        *policy = 0x3150474A;
        *policy.add(1) = 1;
        *policy.add(2) = flags;
        *policy.add(3) = reserved;
        windows_sys::Win32::System::Memory::UnmapViewOfFile(view);
    }
    true
}

#[expect(
    clippy::too_many_arguments,
    reason = "参数对应策略共享内存的全部标志位，逐项传递便于核对位图"
)]
fn create_host_policy(
    pid: u32,
    allow_monitor: bool,
    allow_control: bool,
    prohibit_close: bool,
    prohibit_kill: bool,
    do_not_show_window: bool,
    allow_all_run: bool,
    band_all_run: bool,
    disable_watch_dog: bool,
    auto_force_kill: bool,
    self_protect: bool,
    self_protect_only: bool,
) -> HANDLE {
    let name = format!("Local\\JiyuGuardPolicy_{pid}");
    let mapping = crate::guard_channel::create_medium_mapping_handle(&name, 16);
    if mapping.is_null() {
        // SAFETY: GetLastError 读取当前线程最后错误码。
        let error = unsafe { windows_sys::Win32::Foundation::GetLastError() };
        logger::error(format!(
            "创建课堂防护策略共享内存失败：pid={pid} error={error}"
        ));
        return std::ptr::null_mut();
    }
    if !write_host_policy(
        mapping,
        allow_monitor,
        allow_control,
        prohibit_close,
        prohibit_kill,
        do_not_show_window,
        allow_all_run,
        band_all_run,
        disable_watch_dog,
        auto_force_kill,
        self_protect,
        self_protect_only,
    ) {
        logger::warn(format!("初始化课堂防护策略共享内存失败：pid={pid}"));
    }
    mapping
}

fn un_decrypt_jiyu_knock(data: &mut [u8], output: &mut [u16; 34]) -> bool {
    if data.len() < 8 {
        return false;
    }
    let word_count = data.len() / 4;
    for index in 0..word_count {
        let offset = index * 4;
        let value = u32::from_le_bytes([
            data[offset],
            data[offset + 1],
            data[offset + 2],
            data[offset + 3],
        ]) ^ 0x5043_4C45;
        data[offset..offset + 4].copy_from_slice(&value.to_le_bytes());
    }
    for index in 0..word_count {
        let offset = index * 4;
        let value = u32::from_le_bytes([
            data[offset],
            data[offset + 1],
            data[offset + 2],
            data[offset + 3],
        ]) ^ 0x454C_4350;
        data[offset..offset + 4].copy_from_slice(&value.to_le_bytes());
    }
    let start = data[0] as usize;
    if start >= data.len() {
        return false;
    }
    let mut source = start;
    let mut words = [0u16; 32];
    for slot in &mut words {
        if source + 1 >= data.len() {
            break;
        }
        let word = u16::from_le_bytes([data[source], data[source + 1]]);
        *slot = word;
        source += 2;
        if word == 0 {
            break;
        }
    }
    output[..32].copy_from_slice(&words);
    output[32] = 0;
    true
}

struct ProcessEntry {
    pid: u32,
    image: Vec<u16>,
}

fn parse_process_entries(words: &[u64]) -> Vec<ProcessEntry> {
    let total_bytes = std::mem::size_of_val(words);
    if total_bytes
        < size_of::<
            windows_sys::Win32::System::WindowsProgramming::SYSTEM_PROCESS_INFORMATION,
        >()
    {
        return Vec::new();
    }
    let mut entries = Vec::new();
    let base = words.as_ptr() as *const u8;
    let mut offset = 0usize;
    loop {
        if offset + size_of::<windows_sys::Win32::System::WindowsProgramming::SYSTEM_PROCESS_INFORMATION>() > total_bytes {
            break;
        }
        // SAFETY: offset 已检查在快照范围内，缓冲区对齐满足结构体要求。
        let entry = unsafe {
            &*(base.add(offset)
                as *const windows_sys::Win32::System::WindowsProgramming::SYSTEM_PROCESS_INFORMATION)
        };
        let pid = entry.UniqueProcessId as usize as u32;
        let image = if entry.ImageName.Buffer.is_null() || entry.ImageName.Length == 0 {
            Vec::new()
        } else {
            let chars = entry.ImageName.Length as usize / 2;
            // SAFETY: UNICODE_STRING.Buffer 指向快照内该进程名的宽字符。
            let slice =
                unsafe { std::slice::from_raw_parts(entry.ImageName.Buffer, chars) };
            wide_trim(slice).to_vec()
        };
        entries.push(ProcessEntry { pid, image });
        let next = entry.NextEntryOffset as usize;
        if next == 0 {
            break;
        }
        offset = offset.saturating_add(next);
        if offset >= total_bytes {
            break;
        }
    }
    entries
}

fn helper_process_pids(words: &[u64]) -> Vec<u32> {
    let mut result = Vec::new();
    for entry in parse_process_entries(words) {
        if entry.pid <= 4 {
            continue;
        }
        if (wide_eq_ignore_ascii_case(&entry.image, "MasterHelper.exe")
            || wide_eq_ignore_ascii_case(&entry.image, "ProcHelper64.exe"))
            && !result.contains(&entry.pid)
        {
            result.push(entry.pid);
        }
    }
    result
}

struct HelperGuard {
    pid: u32,
    policy_mapping: HANDLE,
}

/// 卸载指定助手进程里的自保护防护；进程已退出或未加载状态区视为已清理。
fn uninstall_helper_guard(pid: u32) -> bool {
    if !process_hlp::is_process_alive(pid, None) || !is_guard_status_present(pid) {
        return true;
    }
    let hooker = app::part_path(PART_HOOKER);
    let module_name = hooker_module_name(pid);
    let uninstalled = if is_wow64_target(pid) {
        let dll = join_wide(&directory_of(&hooker), "GuardX86.dll");
        run_call_export32_process(pid, &dll, "GuardX86.dll", "JiyuGuardUninstall")
    } else {
        call_guard_export_x64(pid, &hooker, &module_name, "JiyuGuardUninstall")
    };
    if uninstalled {
        logger::text(format!("用户态自保护已从助手进程 [{pid}] 卸载"));
    } else {
        logger::warn(format!("用户态自保护从助手进程 [{pid}] 卸载失败"));
    }
    uninstalled
}

struct WorkerState {
    h_wnd_main: HWND,
    h_desktop: HDESK,
    h_msg_box_hook: windows_sys::Win32::UI::WindowsAndMessaging::HHOOK,
    running: bool,
    virus_installed: bool,
    policy_mapping: HANDLE,
    helper_guards: Vec<HelperGuard>,
    helper_failed: Vec<(u32, u64)>,
    helper_cleanup_done: bool,
    user_self_protect: bool,
    student_main_pid: u32,
    rejected_pid: u32,
    injecting: bool,
    auto_inject_pending: bool,
    inject_failures: u32,
    inject_retry_at: u64,
    student_main_path: Vec<u16>,
    student_main_file_located: bool,
    student_main_file_located_by_process: bool,
    student_main_controlled: bool,
    student_main_running_lock: bool,
    top_domain_password: Vec<u16>,
    incorrect_pids: Vec<u32>,
    allow_gb_top: bool,
    auto_guard: bool,
    auto_include_full_window: bool,
    allow_monitor: bool,
    allow_control: bool,
    prohibit_close_window: bool,
    prohibit_kill_process: bool,
    do_not_show_virus_window: bool,
    allow_all_run_op: bool,
    band_all_run_op: bool,
    force_disable_watch_dog: bool,
    auto_force_kill: bool,
    ck_interval: i32,
    screen_width: i32,
    screen_height: i32,
    gb_full_manual: bool,
    next_loop_get_ck_stat: bool,
    fake_full: bool,
    first_black_screen_window: bool,
    last_resolve_window_count: i32,
    fake_broadcast_full: bool,
    fake_black_screen_full: bool,
    current_broadcast_wnd: HWND,
    current_black_screen_wnd: HWND,
    system_processes: Vec<u64>,
}

impl WorkerState {
    fn new(
        h_wnd_main: HWND,
        hook: windows_sys::Win32::UI::WindowsAndMessaging::HHOOK,
    ) -> Self {
        Self {
            h_wnd_main,
            h_desktop: std::ptr::null_mut(),
            h_msg_box_hook: hook,
            running: false,
            virus_installed: false,
            policy_mapping: std::ptr::null_mut(),
            helper_guards: Vec::new(),
            helper_failed: Vec::new(),
            helper_cleanup_done: false,
            user_self_protect: false,
            student_main_pid: 0,
            rejected_pid: 0,
            injecting: false,
            auto_inject_pending: false,
            inject_failures: 0,
            inject_retry_at: 0,
            student_main_path: Vec::new(),
            student_main_file_located: false,
            student_main_file_located_by_process: false,
            student_main_controlled: false,
            student_main_running_lock: false,
            top_domain_password: Vec::new(),
            incorrect_pids: Vec::new(),
            allow_gb_top: false,
            auto_guard: true,
            auto_include_full_window: false,
            allow_monitor: true,
            allow_control: false,
            prohibit_close_window: true,
            prohibit_kill_process: true,
            do_not_show_virus_window: true,
            allow_all_run_op: false,
            band_all_run_op: true,
            force_disable_watch_dog: false,
            auto_force_kill: false,
            ck_interval: 3100,
            screen_width: 0,
            screen_height: 0,
            gb_full_manual: false,
            next_loop_get_ck_stat: false,
            fake_full: false,
            first_black_screen_window: false,
            last_resolve_window_count: 0,
            fake_broadcast_full: false,
            fake_black_screen_full: false,
            current_broadcast_wnd: std::ptr::null_mut(),
            current_black_screen_wnd: std::ptr::null_mut(),
            system_processes: Vec::new(),
        }
    }
}

/// 课堂助手核心状态机；只在宿主消息线程上执行所有可变操作。
pub struct TrainerWorker {
    state: RefCell<WorkerState>,
    callbacks: Box<dyn WorkerCallbacks>,
}

impl TrainerWorker {
    /// 创建核心状态并安装线程级 CBT 钩子。
    pub fn new(callbacks: Box<dyn WorkerCallbacks>) -> Self {
        let main_hwnd = callbacks.main_hwnd();
        // SAFETY: 当前线程有效，回调为模块内静态函数。
        let hook = unsafe {
            SetWindowsHookExW(
                WH_CBT,
                Some(cbt_proc),
                std::ptr::null_mut(),
                GetCurrentThreadId(),
            )
        };
        Self {
            state: RefCell::new(WorkerState::new(main_hwnd, hook)),
            callbacks,
        }
    }

    /// 记录当前宿主线程使用的实例指针，供定时器与钩子回调访问。
    pub fn install_current(ptr: *mut TrainerWorker) {
        CURRENT_WORKER.store(ptr, Ordering::SeqCst);
    }

    fn state(&self) -> Ref<'_, WorkerState> {
        self.state.borrow()
    }

    fn state_mut(&self) -> RefMut<'_, WorkerState> {
        self.state.borrow_mut()
    }

    fn set_controlled(&self, value: bool) {
        let mut state = self.state_mut();
        state.student_main_controlled = value;
        app::set_controlled_flag(value);
    }

    fn send_message_to_virus_result(&self, text: &[u16]) -> u8 {
        let hwnd = self.state().h_wnd_main;
        msg_center::send_to_virus_result(text, hwnd)
    }

    fn send_message_to_virus(&self, text: &[u16]) -> bool {
        self.send_message_to_virus_result(text) == msg_center::VIRUS_SEND_OK
    }

    fn update_student_main_info(&self) {
        let pid = self.state().student_main_pid;
        self.callbacks.on_update_student_pid(pid);
    }

    fn add_filtered_pid(&self, pid: u32) {
        self.state_mut().incorrect_pids.push(pid);
    }

    fn is_pid_filtered(&self, pid: u32) -> bool {
        self.state().incorrect_pids.contains(&pid)
    }

    fn clear_filtered_pid(&self) {
        let entries = {
            let state = self.state();
            if state.system_processes.is_empty() {
                return;
            }
            parse_process_entries(&state.system_processes)
        };
        let mut state = self.state_mut();
        state
            .incorrect_pids
            .retain(|pid| entries.iter().any(|entry| entry.pid == *pid));
    }

    fn process_entries(&self) -> Vec<ProcessEntry> {
        let state = self.state();
        parse_process_entries(&state.system_processes)
    }

    /// 初始化：打开默认桌面、定位学生端、刷新屏幕尺寸并读取设置。
    pub fn init(&self) {
        let need_desktop = self.state().h_desktop.is_null();
        if need_desktop {
            let name = to_wide_nul_simple("Default");
            // SAFETY: 桌面名称有效，权限常量合法。
            let desktop = unsafe {
                OpenDesktopW(
                    name.as_ptr(),
                    0,
                    0,
                    windows_sys::Win32::System::StationsAndDesktops::DESKTOP_ENUMERATE,
                )
            };
            self.state_mut().h_desktop = desktop;
        }
        self.update_screen_size();
        if self.locate_student_main_location() {
            let path = {
                let state = self.state();
                wide_to_string(&state.student_main_path)
            };
            logger::text(format!("已定位极域电子教室位置： {path}"));
        } else {
            logger::warn("无法定位极域电子教室位置");
        }
        self.update_student_main_info();
        self.init_settings();
    }

    fn update_screen_size(&self) {
        // SAFETY: GetSystemMetrics 无指针参数。
        let width = unsafe {
            windows_sys::Win32::UI::WindowsAndMessaging::GetSystemMetrics(SM_CXSCREEN)
        };
        // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
        let height = unsafe {
            windows_sys::Win32::UI::WindowsAndMessaging::GetSystemMetrics(SM_CYSCREEN)
        };
        let mut state = self.state_mut();
        state.screen_width = width;
        state.screen_height = height;
    }

    /// 重新读取 INI 中的课堂助手设置并刷新策略共享内存与定时器。
    pub fn init_settings(&self) {
        let auto_include = app::get_setting_bool("AutoIncludeFullWindow", true);
        let ck_interval = app::get_setting_int("CKInterval", 3100);
        let allow_gb_top = app::get_setting_bool("AllowGbTop", false);
        let allow_monitor = app::get_setting_bool("AllowMonitor", true);
        let allow_control = app::get_setting_bool("AllowControl", false);
        let prohibit_close = app::get_setting_bool("ProhibitCloseWindow", true);
        let prohibit_kill = app::get_setting_bool("ProhibitKillProcess", true);
        let do_not_show = app::get_setting_bool("DoNotShowVirusWindow", true);
        let allow_all_run = app::get_setting_bool("AllowAllRunOp", false);
        let band_all_run = app::get_setting_bool("BandAllRunOp", true);
        let force_disable = app::get_setting_bool("ForceDisableWatchDog", false);
        let auto_force_kill = app::get_setting_bool("AutoForceKill", false);
        let user_self_protect = app::get_setting_bool("UserSelfProtect", false);
        let previous_auto_guard = self.state().auto_guard;
        let auto_guard = app::get_setting_bool("AutoGuard", true);
        let pid = self.state().student_main_pid;
        let mut ck = ck_interval;
        if ck != 0 && !(1000..=10000).contains(&ck) {
            ck = 3000;
        }
        let (running, hwnd) = {
            let mut state = self.state_mut();
            state.auto_include_full_window = auto_include;
            state.ck_interval = ck;
            state.allow_gb_top = allow_gb_top;
            state.allow_monitor = allow_monitor;
            state.allow_control = allow_control;
            state.prohibit_close_window = prohibit_close;
            state.prohibit_kill_process = prohibit_kill;
            state.do_not_show_virus_window = do_not_show;
            state.allow_all_run_op = allow_all_run;
            state.band_all_run_op = band_all_run;
            state.force_disable_watch_dog = force_disable;
            state.auto_force_kill = auto_force_kill;
            state.user_self_protect = user_self_protect;
            state.auto_guard = auto_guard;
            if !previous_auto_guard && auto_guard && pid > 4 {
                state.auto_inject_pending = true;
            }
            (state.running, state.h_wnd_main)
        };
        if running && !hwnd.is_null() {
            // SAFETY: hwnd 有效，计时器回调为模块内静态函数。
            unsafe {
                KillTimer(hwnd, TIMER_CK);
                if ck > 0 {
                    SetTimer(hwnd, TIMER_CK, ck as u32, Some(timer_proc));
                }
            }
        }
        self.refresh_host_policy();
        self.sync_helper_guards();
        let (controlled, installed) = {
            let state = self.state();
            (state.student_main_controlled, state.virus_installed)
        };
        if controlled || installed {
            self.send_message_to_virus(&to_wide("hk:reset"));
        }
    }

    fn refresh_host_policy(&self) {
        let (mapping, settings) = {
            let state = self.state();
            (
                state.policy_mapping,
                (
                    state.allow_monitor,
                    state.allow_control,
                    state.prohibit_close_window,
                    state.prohibit_kill_process,
                    state.do_not_show_virus_window,
                    state.allow_all_run_op,
                    state.band_all_run_op,
                    state.force_disable_watch_dog,
                    state.auto_force_kill,
                    state.user_self_protect,
                ),
            )
        };
        if mapping.is_null() {
            logger::debug("跳过刷新课堂防护策略：尚未创建共享内存");
            return;
        }
        if write_host_policy(
            mapping, settings.0, settings.1, settings.2, settings.3, settings.4,
            settings.5, settings.6, settings.7, settings.8, settings.9, false,
        ) {
            logger::info("已按当前设置重写课堂防护策略共享内存");
        } else {
            logger::error("重写课堂防护策略共享内存失败");
        }
    }

    /// 启动定时器并更新运行标记。
    pub fn start(&self) {
        let (started, ck, hwnd) = {
            let mut state = self.state_mut();
            if state.running {
                return;
            }
            state.running = true;
            (true, state.ck_interval, state.h_wnd_main)
        };
        if started && !hwnd.is_null() {
            // SAFETY: hwnd 有效，计时器回调为模块内静态函数。
            unsafe {
                if ck > 0 {
                    SetTimer(hwnd, TIMER_CK, ck as u32, Some(timer_proc));
                }
                SetTimer(hwnd, TIMER_RESET_PID, 2000, Some(timer_proc));
            }
        }
    }

    /// 停止定时器。
    pub fn stop(&self) {
        if self.state().running {
            self.stop_internal();
        }
    }

    fn stop_internal(&self) {
        let (was_running, hwnd) = {
            let state = self.state();
            (state.running, state.h_wnd_main)
        };
        if was_running {
            self.state_mut().running = false;
            if !hwnd.is_null() {
                // SAFETY: hwnd 有效。
                unsafe {
                    KillTimer(hwnd, TIMER_RESET_PID);
                    KillTimer(hwnd, TIMER_CK);
                }
            }
        }
    }

    /// 定时器是否正在运行。
    pub fn running(&self) -> bool {
        self.state().running
    }

    /// 当前受控目标的进程号。
    pub fn student_main_pid(&self) -> u32 {
        self.state().student_main_pid
    }

    /// 是否处于注入消息泵等待阶段。
    pub fn is_injecting(&self) -> bool {
        self.state().injecting
    }

    /// 设置重新扫描间隔并调整定时器。
    pub fn set_check_interval(&self, ms: i32) {
        let ms = ms.clamp(0, 60000);
        let (running, hwnd) = {
            let mut state = self.state_mut();
            state.ck_interval = ms;
            (state.running, state.h_wnd_main)
        };
        if !hwnd.is_null() && running {
            // SAFETY: hwnd 有效。
            unsafe {
                KillTimer(hwnd, TIMER_CK);
                if ms > 0 {
                    SetTimer(hwnd, TIMER_CK, ms as u32, Some(timer_proc));
                }
            }
        }
    }

    /// 登记目标学生端 PID（命令行卸载等路径），并清掉该 PID 的拒绝状态。
    pub fn attach_injected_student(&self, pid: u32) {
        if pid <= 4 {
            return;
        }
        if !msg_center::ensure_guard_auth_channel(pid) {
            logger::warn("打开防护消息认证通道失败，将按令牌校验回报");
        }
        let hwnd;
        let cleared_reject;
        {
            let mut state = self.state_mut();
            state.student_main_pid = pid;
            state.student_main_controlled = true;
            state.virus_installed = true;
            state.auto_inject_pending = false;
            state.next_loop_get_ck_stat = true;
            // 早期注入可能因学生端尚未加载 LibTDMaster.dll 被自检拒绝并回报
            // hkb:wtf；随后桌面端重试成功后要撤销该 PID 的过滤与待卸载标记。
            state.incorrect_pids.retain(|&value| value != pid);
            cleared_reject = state.rejected_pid == pid;
            if cleared_reject {
                state.rejected_pid = 0;
            }
            hwnd = state.h_wnd_main;
        }
        if cleared_reject && !hwnd.is_null() {
            // SAFETY: hwnd 有效，取消该 PID 尚未触发的拒绝卸载定时器。
            unsafe {
                KillTimer(hwnd, TIMER_REJECT_UNLOAD);
            }
        }
        app::set_controlled_flag(true);
        self.update_student_main_info();
    }

    /// 清除宿主记录的受控状态。
    pub fn detach_injected_student(&self) {
        {
            let mut state = self.state_mut();
            state.student_main_controlled = false;
            state.virus_installed = false;
            state.next_loop_get_ck_stat = false;
            state.auto_inject_pending = false;
        }
        app::set_controlled_flag(false);
    }

    /// 重新读取设置。
    pub fn reload_settings(&self) {
        self.init_settings();
    }

    /// 处理注入端通过 WM_COPYDATA 发来的已鉴权文本。
    pub fn handle_message_from_virus(&self, payload: &[u16]) {
        let parts = split_wide(payload, b':' as u16);
        if parts.len() < 2 {
            return;
        }
        if wide_eq_str(&parts[0], "hkb") {
            if wide_eq_str(&parts[1], "succ") {
                {
                    let mut state = self.state_mut();
                    state.inject_failures = 0;
                    state.inject_retry_at = 0;
                    if state.student_main_pid > 4 {
                        state.virus_installed = true;
                    }
                }
                self.set_controlled(true);
                logger::info("Receive ctl success message ");
                let hwnd = self.state().h_wnd_main;
                let message = to_wide(&format!("hs:{}", format_pointer(hwnd)));
                self.send_message_to_virus(&message);
            } else if wide_eq_str(&parts[1], "immck") {
                logger::info("Receive  immck message ");
                self.run_ck();
            } else if wide_eq_str(&parts[1], "jyk") {
                if parts.len() >= 3 {
                    let locked = wide_eq_str(&parts[2], "1");
                    self.state_mut().student_main_running_lock = locked;
                }
            } else if wide_eq_str(&parts[1], "algbtop") {
                logger::info("Receive allow gbTop message ");
                self.state_mut().allow_gb_top = true;
                self.callbacks.on_allow_gb_top();
            } else if wide_eq_str(&parts[1], "gbmfull") {
                self.state_mut().gb_full_manual = true;
                self.manual_full(true);
            } else if wide_eq_str(&parts[1], "gbmnofull") {
                if self.state().fake_full {
                    self.fake_full(false);
                }
                self.state_mut().gb_full_manual = false;
                self.manual_full(false);
            } else if wide_eq_str(&parts[1], "gbuntop") {
                self.manual_top(false);
            } else if wide_eq_str(&parts[1], "gbtop") {
                self.manual_top(true);
            } else if wide_eq_str(&parts[1], "wtf") {
                if parts.len() < 3 {
                    logger::warn2("hkb:wtf 消息缺少 PID，已忽略");
                    return;
                }
                let pid = wtol(&parts[2]);
                if pid == 0 || pid == 4 {
                    logger::warn2(format!(
                        "hkb:wtf 消息的 PID 无效：{}",
                        wide_to_string(&parts[2])
                    ));
                    return;
                }
                let now = tick_now();
                let current = self.state().student_main_pid == pid;
                if current {
                    // 刚启动的学生端可能尚未加载 LibTDMaster.dll，自检会
                    // 暂时拒绝；不要永久拉黑当前 PID，卸载残留模块后重试。
                    self.note_inject_failure(pid, now);
                    {
                        let mut state = self.state_mut();
                        state.rejected_pid = pid;
                        state.student_main_controlled = false;
                        state.virus_installed = false;
                        state.auto_inject_pending = false;
                    }
                } else {
                    self.add_filtered_pid(pid);
                    self.state_mut().rejected_pid = pid;
                }
                app::set_controlled_flag(false);
                let hwnd = self.state().h_wnd_main;
                if !hwnd.is_null() {
                    // SAFETY: hwnd 有效，定时器回调为模块内静态函数。
                    unsafe {
                        SetTimer(hwnd, TIMER_REJECT_UNLOAD, 600, Some(timer_proc));
                    }
                }
                logger::text(format!(
                    "StudentMain.exe [{pid}] 自检未通过，卸载残留模块后稍后重试"
                ));
                self.update_student_main_info();
            } else if wide_eq_str(&parts[1], "quit") {
                {
                    let mut state = self.state_mut();
                    state.student_main_controlled = false;
                    state.virus_installed = false;
                    state.auto_inject_pending = false;
                    state.inject_failures = 0;
                    state.inject_retry_at = 0;
                }
                app::set_controlled_flag(false);
            }
        } else if wide_eq_str(&parts[0], "ukt") {
            let unlocked = parts.len() >= 2 && wide_eq_str(&parts[1], "succ");
            let message = to_wide(if unlocked {
                "unlock_ok"
            } else {
                "unlock_failed"
            });
            self.callbacks.on_simple_message(&message);
        } else if wide_eq_str(&parts[0], "wcd") {
            let value = wtoi(&parts[1]);
            if value % 20 == 0 {
                logger::info(format!("Receive watch dog message {value} "));
            }
        } else if wide_eq_str(&parts[0], "vback") {
            let mut text = parts[1].clone();
            if parts.len() > 2 {
                for part in &parts[2..] {
                    text.push(b':' as u16);
                    text.extend_from_slice(part);
                }
            }
            logger::text(format!("Receive virus echo : {}", wide_to_string(&text)));
        }
    }

    fn wait_student_process_gone(&self, pid: u32, timeout_ms: u32) -> bool {
        let attempts = timeout_ms.div_ceil(50).max(1);
        for _ in 0..attempts {
            if !process_hlp::is_process_alive(pid, None) {
                return true;
            }
            // SAFETY: Sleep 只挂起当前线程。
            unsafe {
                Sleep(50);
            }
        }
        !process_hlp::is_process_alive(pid, None)
    }

    fn clear_student_target_state(&self) {
        {
            let mut state = self.state_mut();
            state.student_main_pid = 0;
            state.student_main_controlled = false;
            state.virus_installed = false;
            state.auto_inject_pending = false;
        }
        app::set_controlled_flag(false);
        self.update_student_main_info();
    }

    /// 结束学生端；非自动模式会弹出确认框，失败后由上层继续尝试用户态结束。
    pub fn kill(&self, auto_work: bool) -> bool {
        let pid = self.student_main_pid();
        if pid <= 4 {
            logger::error("未找到极域主进程");
            return false;
        }
        let controlled = self.state().student_main_controlled;
        if controlled {
            let mut use_virus = auto_work;
            if !use_virus {
                let hwnd = self.state().h_wnd_main;
                let caption = to_wide_nul_simple("JiYuTrainer - 提示");
                let text = to_wide_nul_simple("您是否希望使用病毒进行爆破？");
                // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
                let mut params: MSGBOXPARAMSW = unsafe { std::mem::zeroed() };
                params.cbSize = size_of::<MSGBOXPARAMSW>() as u32;
                params.hwndOwner = hwnd;
                params.lpszText = text.as_ptr();
                params.lpszCaption = caption.as_ptr();
                params.dwStyle = MB_ICONEXCLAMATION | MB_TOPMOST | MB_YESNOCANCEL;
                // SAFETY: 参数结构体有效。
                let result = unsafe { MessageBoxIndirectW(&params) };
                if result == IDCANCEL {
                    return false;
                } else if result == IDYES {
                    use_virus = true;
                }
            }
            if use_virus {
                let _ = self.send_message_to_virus(&to_wide("ss2:0"));
                // 注入端处理 ss2:0 时会直接 ExitProcess，同步消息可能因为目标
                // 正在退出而返回失败；以进程是否真正消失为准，避免再调用
                // NtTerminateProcess 产生 STATUS_PROCESS_IS_TERMINATING 误报。
                if self.wait_student_process_gone(pid, 2000) {
                    self.clear_student_target_state();
                    return true;
                }
            }
        }
        let current_pid = self.state().student_main_pid;
        let process = match nt_hlp::open_process_nt(current_pid) {
            Ok(handle) => handle,
            Err(status) => {
                if status == STATUS_INVALID_CID || status == STATUS_INVALID_HANDLE {
                    self.clear_student_target_state();
                    return true;
                }
                logger::error(format!("打开进程错误：0x{status:08X}，请手动结束"));
                return false;
            }
        };
        let status = nt_hlp::terminate_process_nt(0, process);
        if nt_hlp::nt_success(status) {
            self.clear_student_target_state();
            // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
            unsafe {
                CloseHandle(process);
            }
            return true;
        }
        if status == nt_hlp::STATUS_PROCESS_IS_TERMINATING {
            let _ = self.wait_student_process_gone(current_pid, 2000);
            self.clear_student_target_state();
            // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
            unsafe {
                CloseHandle(process);
            }
            return true;
        }
        if status == windows_sys::Win32::Foundation::STATUS_ACCESS_DENIED {
            let current_pid = self.student_main_pid();
            logger::warn(format!(
                "用户态结束学生端失败（PID {current_pid}），需要管理员权限或更高权限"
            ));
            // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
            unsafe {
                CloseHandle(process);
            }
            return false;
        }
        if status != STATUS_INVALID_CID && status != STATUS_INVALID_HANDLE {
            logger::error(format!("结束进程错误：0x{status:08X}，请手动结束"));
            if !auto_work {
                let hwnd = self.state().h_wnd_main;
                let text = to_wide_nul_simple(
                    "无法结束极域电子教室，您需要使用其他工具手动结束",
                );
                let caption = to_wide_nul_simple("JiYuTrainer - 错误");
                // SAFETY: 字符串与窗口句柄有效。
                unsafe {
                    MessageBoxW(hwnd, text.as_ptr(), caption.as_ptr(), MB_ICONERROR);
                    CloseHandle(process);
                }
            } else {
                // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
                unsafe {
                    CloseHandle(process);
                }
            }
            return false;
        }
        self.clear_student_target_state();
        // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
        unsafe {
            CloseHandle(process);
        }
        true
    }

    /// 重新运行学生端。
    pub fn rerun(&self, auto_work: bool) -> bool {
        let (located, path) = {
            let state = self.state();
            (
                state.student_main_file_located,
                state.student_main_path.clone(),
            )
        };
        if !located {
            logger::warn("未找到极域电子教室");
            if !auto_work {
                self.callbacks.on_simple_message(&to_wide(
                    "<h5>我们无法在此计算机上找到极域电子教室，您需要手动启动</h5>",
                ));
            }
            return false;
        }
        sys_hlp::run_application(&path, None)
    }

    /// 对应上游 `RunOperation(TrainerWorkerOp1)`：把主程序路径与 INI 路径发给注入端。
    pub fn announce_host_paths(&self) {
        let full_path = app::full_path();
        let message = concat_wide("hk:path:", &full_path);
        let mut sent = false;
        let mut rejected = false;
        for _ in 0..100 {
            let result = self.send_message_to_virus_result(&message);
            if result == msg_center::VIRUS_SEND_OK {
                sent = true;
                break;
            }
            if result == msg_center::VIRUS_SEND_REJECTED {
                rejected = true;
                break;
            }
            // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
            unsafe {
                Sleep(10);
            }
        }
        if sent {
            let ini = app::part_path(PART_INI);
            let message = concat_wide("hk:inipath:", &ini);
            self.send_message_to_virus(&message);
        } else if rejected {
            logger::error("注入端拒绝主程序路径消息，日志目录未送达");
        } else {
            logger::warn("注入端状态窗未就绪，日志目录未送达");
        }
    }

    /// 通知注入端解除宿主托管但保留防护钩子，供一次性命令行注入使用。
    pub fn notify_guard_host_bye(&self) -> bool {
        self.send_message_to_virus(&to_wide("hk:hostbye"))
    }

    /// 读取解锁密码；`force` 为真时跳过普通注册表值直接按 Knock1 解密。
    pub fn run_password(&self, force: bool) -> Option<Vec<u16>> {
        if !self.read_top_domain_password(force) {
            return None;
        }
        Some(self.state().top_domain_password.clone())
    }

    fn read_top_domain_password(&self, force_knock: bool) -> bool {
        self.state_mut().top_domain_password.clear();
        // 普通注册表读取路径
        if !force_knock {
            let path32 =
                to_wide("SOFTWARE\\TopDomain\\e-Learning Class Standard\\1.00");
            let path64 = to_wide(
                "SOFTWARE\\Wow6432Node\\TopDomain\\e-Learning Class Standard\\1.00",
            );
            let key = to_wide("UninstallPasswd");
            match reg_hlp::read_key_string_64_and_32(&path32, &path64, &key, 32) {
                Ok(data) => {
                    if !wide_eq_str(&data, "Passwd[123456]") {
                        let password = if data.len() > 6 {
                            data[6..].to_vec()
                        } else {
                            Vec::new()
                        };
                        self.state_mut().top_domain_password = password;
                        return true;
                    }
                }
                Err(code) => {
                    logger::warn2(format!(
                        "MRegReadKeyString64And32 Failed : {} ({code})",
                        sys_hlp::convert_error_code_to_string(code)
                    ));
                }
            }
        }
        // READ_EX: 解析 Student\Knock1 后按算法解密
        let path = if sys_hlp::is_64_bit_os() {
            to_wide("SOFTWARE\\Wow6432Node\\TopDomain\\e-Learning Class\\Student")
        } else {
            to_wide("SOFTWARE\\TopDomain\\e-Learning Class\\Student")
        };
        let mut path_w = path;
        path_w.push(0);
        let key_name = to_wide_nul_simple("Knock1");
        let mut hkey: HKEY = std::ptr::null_mut();
        // SAFETY: 路径与键名为有效宽字符串，输出句柄可写。
        let opened = unsafe {
            RegOpenKeyExW(
                windows_sys::Win32::System::Registry::HKEY_LOCAL_MACHINE,
                path_w.as_ptr(),
                0,
                KEY_WOW64_64KEY | KEY_READ,
                &mut hkey,
            )
        };
        if opened == 0 {
            let mut data = [0u8; 120];
            let mut value_type = REG_BINARY;
            let mut cb_data = data.len() as u32;
            // SAFETY: hkey 有效，缓冲区与长度匹配。
            let queried = unsafe {
                RegQueryValueExW(
                    hkey,
                    key_name.as_ptr(),
                    std::ptr::null(),
                    &mut value_type,
                    data.as_mut_ptr(),
                    &mut cb_data,
                )
            };
            if queried == 0 {
                // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
                unsafe {
                    RegCloseKey(hkey);
                }
                let length = (cb_data as usize).min(data.len());
                let mut output = [0u16; 34];
                if un_decrypt_jiyu_knock(&mut data[..length], &mut output) {
                    let password = wide_trim(&output).to_vec();
                    self.state_mut().top_domain_password = password;
                    return true;
                }
                logger::warn2("UnDecryptJiyuKnock failed !");
                return false;
            }
            logger::warn2(format!("RegQueryValueEx Failed : {queried}"));
            // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
            unsafe {
                RegCloseKey(hkey);
            }
        } else {
            logger::warn2(format!("RegOpenKeyEx Failed : {opened}"));
        }
        false
    }

    /// 手工指定学生端路径并写回 INI。
    pub fn appoint_student_main_location(&self, full_path: &[u16]) -> bool {
        let file_name = path_helper::get_file_name(full_path);
        if !wide_eq_str(&file_name, "StudentMain.exe")
            && !wide_eq_str(&file_name, "StudentMain64.exe")
        {
            return false;
        }
        if path_helper::exists(full_path) {
            {
                let mut state = self.state_mut();
                state.student_main_path = full_path.to_vec();
                state.student_main_file_located = true;
                state.student_main_file_located_by_process = false;
            }
            app::set_setting_str("StudentMainPath", full_path);
            logger::text(format!(
                "成功手动定位极域电子教室位置： {}",
                wide_to_string(full_path)
            ));
            self.update_student_main_info();
            return true;
        }
        false
    }

    fn locate_student_main_location(&self) -> bool {
        let path32 = to_wide(
            "SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\e-Learning Class V6.0",
        );
        let path64 = to_wide(
            "SOFTWARE\\Wow6432Node\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\e-Learning Class V6.0",
        );
        let key = to_wide("DisplayIcon");
        match reg_hlp::read_key_string_64_and_32(&path32, &path64, &key, MAX_PATH) {
            Ok(data) => {
                if path_helper::exists(&data) {
                    let mut state = self.state_mut();
                    state.student_main_path = data;
                    state.student_main_file_located = true;
                    return true;
                }
                logger::text(format!(
                    "读取注册表 [DisplayIcon] 获得了一个无效的极域电子教室路径 : {}",
                    wide_to_string(&data)
                ));
            }
            Err(code) => {
                logger::warn2(format!(
                    "MRegReadKeyString64And32 Failed : {} ({code})",
                    sys_hlp::convert_error_code_to_string(code)
                ));
            }
        }
        let appoint = app::get_setting_str("StudentMainPath", "", MAX_PATH);
        if !appoint.is_empty() && path_helper::exists(&appoint) {
            let file_name = path_helper::get_file_name(&appoint);
            if wide_eq_str(&file_name, "StudentMain.exe")
                || wide_eq_str(&file_name, "StudentMain64.exe")
            {
                let mut state = self.state_mut();
                state.student_main_path = appoint;
                state.student_main_file_located = true;
                return true;
            }
        }
        let candidates = [
            "c:\\Program Files\\Mythware\\极域课堂管理系统软件V6.0 2016 豪华版\\StudentMain.exe",
            "C:\\Program Files\\Mythware\\e-Learning Class\\StudentMain.exe",
            "C:\\Program Files (x86)\\Mythware\\极域课堂管理系统软件V6.0 2016 豪华版\\StudentMain.exe",
            "C:\\Program Files (x86)\\Mythware\\e - Learning Class\\StudentMain.exe",
            "C:\\e-Learning Class\\StudentMain.exe",
            "c:\\极域课堂管理系统软件V6.0 2016 豪华版\\StudentMain.exe",
        ];
        for candidate in candidates {
            let wide = to_wide(candidate);
            if path_helper::exists(&wide) {
                let mut state = self.state_mut();
                state.student_main_path = wide;
                state.student_main_file_located = true;
                state.student_main_file_located_by_process = false;
                return true;
            }
        }
        false
    }

    fn locate_student_main(&self, out_first_pid: &mut u32) -> bool {
        let entries = self.process_entries();
        if entries.is_empty() {
            return false;
        }
        for entry in entries {
            if !wide_eq_str(&entry.image, "StudentMain.exe")
                && !wide_eq_str(&entry.image, "StudentMain64.exe")
            {
                continue;
            }
            if self.is_pid_filtered(entry.pid) {
                continue;
            }
            if let Ok(process) = nt_hlp::open_process_nt(entry.pid) {
                let mut buffer = [0u16; MAX_PATH];
                if nt_hlp::get_process_full_path_ex(process, &mut buffer) {
                    let exe_path = from_wide_buffer(&buffer);
                    let mut dir_buffer = buffer;
                    // SAFETY: dir_buffer 是有效可写缓冲区，包含完整路径。
                    unsafe {
                        PathRemoveFileSpecW(dir_buffer.as_mut_ptr());
                    }
                    let dir = from_wide_buffer(&dir_buffer);
                    let dll_path = join_wide(&dir, "LibTDMaster.dll");
                    if !path_helper::exists(&dll_path) {
                        self.add_filtered_pid(entry.pid);
                        logger::text(format!("奇怪的 StudentMain.exe [{}]", entry.pid));
                        // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
                        unsafe {
                            CloseHandle(process);
                        }
                        continue;
                    }
                    if !self.state().student_main_file_located {
                        logger::text(format!(
                            "通过进程 StudentMain.exe [{}] 定位到位置： {}",
                            entry.pid,
                            wide_to_string(&exe_path)
                        ));
                        {
                            let mut state = self.state_mut();
                            state.student_main_path = exe_path.clone();
                            state.student_main_file_located = true;
                            state.student_main_file_located_by_process = true;
                        }
                        app::set_setting_str("StudentMainPath", &exe_path);
                    }
                }
                // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
                unsafe {
                    CloseHandle(process);
                }
            }
            *out_first_pid = entry.pid;
            self.clear_filtered_pid();
            return true;
        }
        self.clear_filtered_pid();
        false
    }

    fn flush_process(&self) -> bool {
        self.state_mut().system_processes.clear();
        let mut size = 0u32;
        // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
        let mut status = unsafe {
            nt_hlp::query_system_process_information(std::ptr::null_mut(), 0, &mut size)
        };
        for _ in 0..3 {
            if status != windows_sys::Win32::Foundation::STATUS_INFO_LENGTH_MISMATCH
                || size == 0
            {
                if !nt_hlp::nt_success(status) {
                    logger::error2(format!(
                        "NtQuerySystemInformation failed ! 0x{status:08X}"
                    ));
                }
                return nt_hlp::nt_success(status);
            }
            let buffer_size = size.saturating_add(64 * 1024);
            let mut words = vec![0u64; (buffer_size as usize).div_ceil(8)];
            let mut returned = 0u32;
            // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
            let query_status = unsafe {
                nt_hlp::query_system_process_information(
                    words.as_mut_ptr() as *mut c_void,
                    buffer_size,
                    &mut returned,
                )
            };
            if nt_hlp::nt_success(query_status) {
                self.state_mut().system_processes = words;
                return true;
            }
            if query_status
                != windows_sys::Win32::Foundation::STATUS_INFO_LENGTH_MISMATCH
            {
                logger::error2(format!(
                    "NtQuerySystemInformation failed ! 0x{query_status:08X}"
                ));
                return false;
            }
            status = query_status;
            size = returned;
        }
        logger::error("NtQuerySystemInformation 连续长度不足，跳过本轮扫描");
        false
    }

    fn run_reset_pid(&self) {
        if !self.flush_process() {
            return;
        }
        let need_stat = {
            let mut state = self.state_mut();
            if state.next_loop_get_ck_stat {
                state.next_loop_get_ck_stat = false;
                true
            } else {
                false
            }
        };
        if need_stat {
            self.send_message_to_virus(&to_wide("hk:ckstat"));
        }
        let mut new_pid = 0u32;
        if self.locate_student_main(&mut new_pid) {
            let now = tick_now();
            let (old_pid, auto_pending, installed_tracked) = {
                let state = self.state();
                (
                    state.student_main_pid,
                    state.auto_inject_pending,
                    state.virus_installed,
                )
            };
            let pid_changed = old_pid != new_pid;
            if pid_changed {
                {
                    let mut state = self.state_mut();
                    state.student_main_pid = new_pid;
                    state.student_main_controlled = false;
                    state.virus_installed = false;
                    state.auto_inject_pending = false;
                    state.inject_failures = 0;
                    state.inject_retry_at = 0;
                }
                app::set_controlled_flag(false);
            }
            let has_guard = is_guard_installed(new_pid);
            let retry_due = self.inject_retry_due(new_pid, now);
            let should_attempt = pid_changed || auto_pending || retry_due;
            if should_attempt || (pid_changed && has_guard) {
                let auto_guard = self.state().auto_guard;
                if has_guard {
                    // 目标里已经有本项目防护模块（上一次宿主异常退出残留或
                    // 刚刚由其他入口注入），直接接管而不是再次 LoadLibrary。
                    {
                        let mut state = self.state_mut();
                        state.virus_installed = true;
                        state.student_main_controlled = true;
                        state.auto_inject_pending = false;
                        state.inject_failures = 0;
                        state.inject_retry_at = 0;
                        state.next_loop_get_ck_stat = true;
                    }
                    app::set_controlled_flag(true);
                    let newly_adopted = pid_changed || !installed_tracked;
                    if newly_adopted {
                        self.announce_host_paths();
                        logger::text(format!(
                            "检测到 StudentMain.exe [{new_pid}] 已加载防护模块，直接接管"
                        ));
                        self.callbacks.on_simple_message(&to_wide(&format!(
                            "inject_ok:{new_pid}"
                        )));
                    }
                } else if !auto_guard && !auto_pending {
                    if pid_changed {
                        logger::text(format!(
                            "自动注入已关闭，跳过 StudentMain.exe [{new_pid}]"
                        ));
                    }
                    self.state_mut().auto_inject_pending = false;
                } else {
                    self.state_mut().auto_inject_pending = false;
                    self.state_mut().injecting = true;
                    let injected = self.install_virus();
                    let current_pid = self.state().student_main_pid;
                    self.state_mut().injecting = false;
                    if injected && current_pid == new_pid {
                        {
                            let mut state = self.state_mut();
                            state.virus_installed = true;
                            state.next_loop_get_ck_stat = true;
                            state.inject_failures = 0;
                            state.inject_retry_at = 0;
                        }
                        logger::text(format!(
                            "向 StudentMain.exe [{new_pid}] 注入DLL成功"
                        ));
                        self.callbacks.on_simple_message(&to_wide(&format!(
                            "inject_ok:{new_pid}"
                        )));
                    } else if current_pid == new_pid {
                        logger::error(format!(
                            "向 StudentMain.exe [{new_pid}] 注入DLL失败"
                        ));
                        self.note_inject_failure(new_pid, now);
                        self.callbacks.on_simple_message(&to_wide(&format!(
                            "inject_failed:{new_pid}"
                        )));
                        if self.state().inject_failures == INJECT_RETRY_LIMIT {
                            logger::error(format!(
                                "向 StudentMain.exe [{new_pid}] 自动注入已重试 {INJECT_RETRY_LIMIT} 次仍失败，等待手动重试或学生端重启"
                            ));
                        }
                    } else {
                        logger::warn2(format!(
                            "StudentMain.exe [{new_pid}] 的自检拒绝了防护注入"
                        ));
                    }
                    if self.state().student_main_pid == new_pid {
                        logger::text(format!("已锁定 StudentMain.exe [{new_pid}]"));
                    }
                }
                self.update_student_main_info();
            }
        } else if self.state().student_main_pid != 0 {
            {
                let mut state = self.state_mut();
                state.student_main_pid = 0;
                state.student_main_controlled = false;
                state.virus_installed = false;
                state.auto_inject_pending = false;
                state.inject_failures = 0;
                state.inject_retry_at = 0;
            }
            app::set_controlled_flag(false);
            logger::text("极域主进程 StudentMain.exe 已退出");
            self.update_student_main_info();
        }
        self.sync_helper_guards();
    }

    /// 宿主关闭前卸载所有由自保护自动注入的助手防护。
    pub fn shutdown_helper_guards(&self) {
        let guards: Vec<HelperGuard> = {
            let mut state = self.state_mut();
            std::mem::take(&mut state.helper_guards)
        };
        for entry in guards {
            let _ = uninstall_helper_guard(entry.pid);
            // SAFETY: policy_mapping 由 create_host_policy 返回且只关闭一次。
            unsafe {
                CloseHandle(entry.policy_mapping);
            }
        }
        self.state_mut().helper_failed.clear();
    }

    fn sync_helper_guards(&self) {
        let (enabled, all_pids, pids, cleanup_needed) = {
            let state = self.state();
            let all_pids = helper_process_pids(&state.system_processes);
            let enabled = state.user_self_protect;
            let pids = if enabled {
                all_pids.clone()
            } else {
                Vec::new()
            };
            let cleanup_needed = !enabled
                && !state.helper_cleanup_done
                && !state.system_processes.is_empty();
            (enabled, all_pids, pids, cleanup_needed)
        };
        let tracked: Vec<u32> = self
            .state()
            .helper_guards
            .iter()
            .map(|item| item.pid)
            .collect();
        for pid in tracked {
            if enabled && pids.contains(&pid) {
                continue;
            }
            let removed = {
                let mut state = self.state_mut();
                let index = state.helper_guards.iter().position(|item| item.pid == pid);
                index.map(|value| state.helper_guards.remove(value))
            };
            let Some(entry) = removed else {
                continue;
            };
            let _ = uninstall_helper_guard(pid);
            // SAFETY: policy_mapping 由 create_host_policy 返回且只关闭一次。
            unsafe {
                CloseHandle(entry.policy_mapping);
            }
        }
        let now = tick_now();
        {
            let mut state = self.state_mut();
            state
                .helper_failed
                .retain(|&(pid, retry_at)| pids.contains(&pid) && now < retry_at);
        }
        if !enabled {
            if cleanup_needed {
                // 上一次宿主异常退出可能在助手进程里留下仅自保护的防护副本；
                // 自保护已关闭时清掉这些残留（只认带仅自保护策略位的副本）。
                let mut cleaned = true;
                for pid in all_pids {
                    if let Some(words) = read_guard_status_words(pid)
                        && words[7] & (1 << 7) != 0
                    {
                        cleaned &= uninstall_helper_guard(pid);
                    }
                }
                self.state_mut().helper_cleanup_done = cleaned;
            }
            return;
        }
        self.state_mut().helper_cleanup_done = true;
        for pid in pids {
            let already_tracked = self
                .state()
                .helper_guards
                .iter()
                .any(|item| item.pid == pid);
            if already_tracked
                || self
                    .state()
                    .helper_failed
                    .iter()
                    .any(|&(failed_pid, _)| failed_pid == pid)
            {
                continue;
            }
            let settings = {
                let state = self.state();
                (
                    state.allow_monitor,
                    state.allow_control,
                    state.prohibit_close_window,
                    state.prohibit_kill_process,
                    state.do_not_show_virus_window,
                    state.allow_all_run_op,
                    state.band_all_run_op,
                    state.force_disable_watch_dog,
                    state.auto_force_kill,
                    state.user_self_protect,
                )
            };
            let mapping = create_host_policy(
                pid, settings.0, settings.1, settings.2, settings.3, settings.4,
                settings.5, settings.6, settings.7, settings.8, settings.9, true,
            );
            if mapping.is_null() {
                self.state_mut()
                    .helper_failed
                    .push((pid, now + HELPER_RETRY_MS));
                continue;
            }
            let hooker = app::part_path(PART_HOOKER);
            let loaded = if is_wow64_target(pid) {
                let dll = join_wide(&directory_of(&hooker), "GuardX86.dll");
                let module_name = to_wide("GuardX86.dll");
                if find_remote_module_base(pid, &module_name) != 0 {
                    run_call_export32_process(
                        pid,
                        &dll,
                        "GuardX86.dll",
                        "JiyuGuardInstall",
                    )
                } else {
                    run_inject32_process(pid, &hooker)
                }
            } else {
                let module_name = hooker_module_name(pid);
                if find_remote_module_base(pid, &module_name) != 0 {
                    call_guard_install_x64(pid, &hooker, &module_name)
                } else {
                    inject_dll(pid, &hooker)
                }
            };
            if loaded && wait_for_guard_status(pid) {
                self.state_mut().helper_guards.push(HelperGuard {
                    pid,
                    policy_mapping: mapping,
                });
                logger::text(format!("用户态自保护已注入助手进程 [{pid}]"));
            } else {
                // SAFETY: mapping 由 create_host_policy 返回且只关闭一次。
                unsafe {
                    CloseHandle(mapping);
                }
                self.state_mut()
                    .helper_failed
                    .push((pid, now + HELPER_RETRY_MS));
                logger::warn(format!("用户态自保护注入助手进程 [{pid}] 失败"));
            }
        }
    }

    /// 手动触发一次宿主注入；课堂防护的唯一注入入口。
    pub fn request_inject(&self) -> bool {
        if self.state().injecting {
            logger::warn("宿主正在注入课堂防护，忽略重复请求");
            return false;
        }
        if !self.flush_process() {
            return false;
        }
        let mut new_pid = 0u32;
        if !self.locate_student_main(&mut new_pid) {
            logger::error("启用课堂防护失败：未找到学生端进程 StudentMain.exe");
            return false;
        }
        let old_pid = self.state().student_main_pid;
        let pid_changed = old_pid != new_pid;
        if pid_changed {
            {
                let mut state = self.state_mut();
                state.student_main_pid = new_pid;
                state.student_main_controlled = false;
                state.virus_installed = false;
                state.auto_inject_pending = false;
                state.inject_failures = 0;
                state.inject_retry_at = 0;
            }
            app::set_controlled_flag(false);
        } else {
            self.state_mut().auto_inject_pending = false;
        }
        if is_guard_installed(new_pid) {
            {
                let mut state = self.state_mut();
                state.virus_installed = true;
                state.student_main_controlled = true;
                state.auto_inject_pending = false;
                state.inject_failures = 0;
                state.inject_retry_at = 0;
                state.next_loop_get_ck_stat = true;
            }
            app::set_controlled_flag(true);
            self.announce_host_paths();
            self.callbacks
                .on_simple_message(&to_wide(&format!("inject_ok:{new_pid}")));
            self.update_student_main_info();
            return true;
        }
        self.state_mut().injecting = true;
        let injected = self.install_virus();
        let current_pid = self.state().student_main_pid;
        self.state_mut().injecting = false;
        if injected && current_pid == new_pid {
            {
                let mut state = self.state_mut();
                state.virus_installed = true;
                state.next_loop_get_ck_stat = true;
                state.inject_failures = 0;
                state.inject_retry_at = 0;
            }
            logger::text(format!("向 StudentMain.exe [{new_pid}] 注入DLL成功"));
            self.callbacks
                .on_simple_message(&to_wide(&format!("inject_ok:{new_pid}")));
            self.update_student_main_info();
            true
        } else {
            if current_pid == new_pid {
                let now = tick_now();
                self.note_inject_failure(new_pid, now);
                logger::error(format!("向 StudentMain.exe [{new_pid}] 注入DLL失败"));
                self.callbacks
                    .on_simple_message(&to_wide(&format!("inject_failed:{new_pid}")));
            }
            self.update_student_main_info();
            false
        }
    }

    fn install_virus(&self) -> bool {
        let (pid, settings) = {
            let state = self.state();
            (
                state.student_main_pid,
                (
                    state.allow_monitor,
                    state.allow_control,
                    state.prohibit_close_window,
                    state.prohibit_kill_process,
                    state.do_not_show_virus_window,
                    state.allow_all_run_op,
                    state.band_all_run_op,
                    state.force_disable_watch_dog,
                    state.auto_force_kill,
                    state.user_self_protect,
                ),
            )
        };
        let old_mapping = {
            let mut state = self.state_mut();
            std::mem::replace(&mut state.policy_mapping, std::ptr::null_mut())
        };
        if !old_mapping.is_null() {
            // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
            unsafe {
                CloseHandle(old_mapping);
            }
        }
        let mapping = create_host_policy(
            pid, settings.0, settings.1, settings.2, settings.3, settings.4,
            settings.5, settings.6, settings.7, settings.8, settings.9, false,
        );
        self.state_mut().policy_mapping = mapping;
        let hooker = app::part_path(PART_HOOKER);
        // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
        let probe = unsafe { OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid) };
        let mut wow64 = false;
        if !probe.is_null() {
            let mut value = 0i32;
            // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
            unsafe {
                IsWow64Process(probe, &mut value);
                CloseHandle(probe);
            }
            wow64 = value != 0;
        }
        // 停止防护后模块映射仍保留在学生端，再次 LoadLibrary 不会重新执行
        // DllMain；必须识别已加载模块并远程调用 JiyuGuardInstall。
        let loaded = if wow64 {
            let dll = join_wide(&directory_of(&hooker), "GuardX86.dll");
            let module_name = to_wide("GuardX86.dll");
            if find_remote_module_base(pid, &module_name) != 0 {
                logger::text(
                    "目标已加载 GuardX86.dll，调用 JiyuGuardInstall 重新安装钩子",
                );
                run_call_export32_process(pid, &dll, "GuardX86.dll", "JiyuGuardInstall")
            } else {
                run_inject32_process(pid, &hooker)
            }
        } else {
            let module_name = path_helper::get_file_name(&hooker);
            if find_remote_module_base(pid, &module_name) != 0 {
                logger::text(format!(
                    "目标已加载 {}，调用 JiyuGuardInstall 重新安装钩子",
                    wide_to_string(&module_name)
                ));
                call_guard_install_x64(pid, &hooker, &module_name)
            } else {
                inject_dll(pid, &hooker)
            }
        };
        self.finish_injection_check(pid, loaded)
    }

    fn finish_injection_check(&self, pid: u32, loaded: bool) -> bool {
        if !loaded {
            return false;
        }
        if !wait_for_guard_status(pid) {
            logger::error(format!(
                "注入 StudentMain.exe [{pid}] 后自检未通过，稍后卸载残留模块并重试"
            ));
            {
                let mut state = self.state_mut();
                state.rejected_pid = pid;
            }
            let hwnd = self.state().h_wnd_main;
            if !hwnd.is_null() {
                // SAFETY: hwnd 有效，定时器回调为模块内静态函数。
                unsafe {
                    SetTimer(hwnd, TIMER_REJECT_UNLOAD, 600, Some(timer_proc));
                }
            }
            return false;
        }
        self.announce_host_paths();
        true
    }

    fn note_inject_failure(&self, pid: u32, now: u64) {
        let mut state = self.state_mut();
        if state.student_main_pid != pid {
            return;
        }
        if state.inject_retry_at == 0 || now >= state.inject_retry_at {
            state.inject_failures = state.inject_failures.saturating_add(1);
        }
        state.inject_retry_at = now.saturating_add(INJECT_RETRY_DELAY_MS);
    }

    fn inject_retry_due(&self, pid: u32, now: u64) -> bool {
        let state = self.state();
        state.student_main_pid == pid
            && !state.virus_installed
            && !state.student_main_controlled
            && state.inject_failures > 0
            && state.inject_failures <= INJECT_RETRY_LIMIT
            && now >= state.inject_retry_at
    }

    fn request_virus_uninstall(
        &self,
        pid: u32,
        module_name: &[u16],
        rejected: bool,
    ) -> bool {
        if rejected {
            if pid == self.state().student_main_pid {
                {
                    let mut state = self.state_mut();
                    state.student_main_controlled = false;
                    state.virus_installed = false;
                }
                app::set_controlled_flag(false);
            }
            return true;
        }
        let window = find_guard_window_for_process(pid);
        if window.is_null() {
            if is_guard_status_present(pid) {
                logger::error("注入端状态窗缺失但防护状态区仍在，保留 DLL");
                return false;
            }
            if pid == self.state().student_main_pid {
                {
                    let mut state = self.state_mut();
                    state.student_main_controlled = false;
                    state.virus_installed = false;
                }
                app::set_controlled_flag(false);
            }
            return true;
        }
        // SAFETY: window 有效；第二参数传空只读取返回的状态窗线程号。
        let guard_thread_id =
            unsafe { GetWindowThreadProcessId(window, std::ptr::null_mut()) };
        let guard_thread = if guard_thread_id != 0 {
            // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
            unsafe { OpenThread(0x0010_0000u32, 0, guard_thread_id) }
        } else {
            std::ptr::null_mut()
        };
        if guard_thread.is_null() {
            logger::error("无法打开注入端状态窗线程，保留 DLL");
            return false;
        }
        let done = crate::guard_channel::create_medium_event(&format!(
            "Local\\JiyuGuardUnloadDone_{pid}"
        ));
        if done.is_null() {
            // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
            unsafe {
                CloseHandle(guard_thread);
            }
            logger::error("创建卸载确认事件失败");
            return false;
        }
        // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
        unsafe {
            windows_sys::Win32::System::Threading::ResetEvent(done);
        }
        let send_result = self.send_message_to_virus_result(&to_wide("hk:ckend"));
        if send_result != msg_center::VIRUS_SEND_OK {
            if send_result == msg_center::VIRUS_SEND_REJECTED {
                // 注入端明确拒绝卸载命令，说明状态窗线程仍在运行且没有执行
                // 卸载，不再等 3 秒兜底，避免退出流程被系统判定为无响应。
                // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
                unsafe {
                    CloseHandle(guard_thread);
                    CloseHandle(done);
                }
                logger::error("注入端拒绝卸载请求，保留 DLL");
                return false;
            }
            // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
            let exited =
                unsafe { WaitForSingleObject(guard_thread, 3000) == WAIT_OBJECT_0 };
            // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
            unsafe {
                CloseHandle(guard_thread);
                CloseHandle(done);
            }
            if exited {
                if is_guard_status_present(pid)
                    || !find_guard_window_for_process(pid).is_null()
                {
                    logger::error("注入端未确认卸载且仍有残留，保留 DLL 等待重试");
                    return false;
                }
                if pid == self.state().student_main_pid {
                    {
                        let mut state = self.state_mut();
                        state.student_main_controlled = false;
                        state.virus_installed = false;
                    }
                    app::set_controlled_flag(false);
                }
                return true;
            }
            logger::error("向注入端发送卸载请求失败，状态窗线程未退出，保留 DLL");
            return false;
        }
        // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
        let waited = unsafe { WaitForSingleObject(done, 20000) };
        // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
        unsafe {
            CloseHandle(done);
        }
        if waited != WAIT_OBJECT_0 {
            // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
            unsafe {
                CloseHandle(guard_thread);
            }
            logger::error("注入端未确认卸载完成，保留 DLL 以免在加载锁下强卸");
            return false;
        }
        for _ in 0..50 {
            if !find_guard_window_for_process(pid).is_null() {
                // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
                unsafe {
                    Sleep(20);
                }
            } else {
                break;
            }
        }
        // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
        let exited =
            unsafe { WaitForSingleObject(guard_thread, 3000) == WAIT_OBJECT_0 };
        // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
        unsafe {
            CloseHandle(guard_thread);
        }
        if is_guard_status_present(pid) || !find_guard_window_for_process(pid).is_null()
        {
            logger::error(
                "注入端卸载不完整：防护状态区或状态窗仍在，保留 DLL 等待重试",
            );
            return false;
        }
        if !exited {
            logger::error("注入端状态窗线程未退出，保留 DLL");
            return false;
        }
        if pid == self.state().student_main_pid {
            {
                let mut state = self.state_mut();
                state.student_main_controlled = false;
                state.virus_installed = false;
            }
            app::set_controlled_flag(false);
        }
        let _ = module_name;
        true
    }

    fn uninject_dll(&self, pid: u32, module_name: &[u16], rejected: bool) -> bool {
        if !self.request_virus_uninstall(pid, module_name, rejected) {
            return false;
        }
        if !rejected {
            logger::text(format!(
                "已撤掉防护钩子，保留 {} 映射到进程退出",
                wide_to_string(module_name)
            ));
            return true;
        }
        if is_wow64_target(pid) {
            return run_unload32_process(pid, &to_wide("GuardX86.dll"));
        }
        let process = match nt_hlp::open_process_nt(pid) {
            Ok(handle) => handle,
            Err(status) => {
                if status == STATUS_INVALID_CID || status == STATUS_INVALID_HANDLE {
                    if pid == self.state().student_main_pid {
                        {
                            let mut state = self.state_mut();
                            state.student_main_pid = 0;
                            state.student_main_controlled = false;
                            state.virus_installed = false;
                        }
                        app::set_controlled_flag(false);
                    }
                    return true;
                }
                logger::error2(format!("卸载病毒失败！打开进程失败：0x{status:08X}"));
                return false;
            }
        };
        let module_z = handle_from_wide_z(module_name);
        let bytes = module_z.len() * size_of::<u16>();
        // SAFETY: 句柄有效，地址参数为空。
        let remote = unsafe {
            VirtualAllocEx(process, std::ptr::null(), bytes, MEM_COMMIT, PAGE_READWRITE)
        };
        if remote.is_null() {
            logger::error2(format!(
                "卸载病毒失败：VirtualAllocEx 错误：{}",
                // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
                unsafe { GetLastError() }
            ));
            // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
            unsafe {
                CloseHandle(process);
            }
            return false;
        }
        // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
        if unsafe {
            WriteProcessMemory(
                process,
                remote,
                module_z.as_ptr() as *const c_void,
                bytes,
                std::ptr::null_mut(),
            )
        } == 0
        {
            logger::error2(format!(
                "卸载病毒失败：WriteProcessMemory 错误：{}",
                // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
                unsafe { GetLastError() }
            ));
            // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
            unsafe {
                VirtualFreeEx(process, remote, 0, MEM_RELEASE);
                CloseHandle(process);
            }
            return false;
        }
        let kernel32 = to_wide_nul_simple("Kernel32");
        let get_module_name = b"GetModuleHandleW\0";
        // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
        let proc = unsafe {
            GetProcAddress(
                GetModuleHandleW(kernel32.as_ptr()),
                get_module_name.as_ptr(),
            )
        };
        let start: Option<unsafe extern "system" fn(*mut c_void) -> u32> =
            // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
            unsafe { std::mem::transmute(proc) };
        let mut thread_id = 0u32;
        let thread = if let Some(start) = start {
            // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
            unsafe {
                CreateRemoteThread(
                    process,
                    std::ptr::null(),
                    0,
                    Some(start),
                    remote,
                    0,
                    &mut thread_id,
                )
            }
        } else {
            std::ptr::null_mut()
        };
        if thread.is_null() {
            logger::error2(format!(
                "卸载病毒失败！创建远程线程失败：{}",
                // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
                unsafe { GetLastError() }
            ));
            // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
            unsafe {
                VirtualFreeEx(process, remote, 0, MEM_RELEASE);
                CloseHandle(process);
            }
            return false;
        }
        // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
        if unsafe { WaitForSingleObject(thread, 5000) } != WAIT_OBJECT_0 {
            logger::error2("卸载病毒失败：GetModuleHandle 超时");
            // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
            unsafe {
                CloseHandle(thread);
            }
            logger::warn2("卸载超时：保留远程路径缓冲区，避免释放后仍被读取");
            // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
            unsafe {
                CloseHandle(process);
            }
            return false;
        }
        let mut exit_code = 0u32;
        // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
        unsafe {
            GetExitCodeThread(thread, &mut exit_code);
        }
        let mut remote_handle = exit_code as usize;
        let snapshot_base = find_remote_module_base(pid, module_name);
        if snapshot_base != 0 {
            remote_handle = snapshot_base;
        }
        // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
        unsafe {
            VirtualFreeEx(process, remote, 0, MEM_RELEASE);
            CloseHandle(thread);
        }
        if remote_handle == 0 {
            logger::text(format!(
                "模块已不在目标进程中：{}",
                wide_to_string(module_name)
            ));
            if pid == self.state().student_main_pid {
                {
                    let mut state = self.state_mut();
                    state.student_main_controlled = false;
                    state.virus_installed = false;
                }
                app::set_controlled_flag(false);
            }
            // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
            unsafe {
                CloseHandle(process);
            }
            return true;
        }
        let free_name = b"FreeLibrary\0";
        // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
        let free_proc = unsafe {
            GetProcAddress(GetModuleHandleW(kernel32.as_ptr()), free_name.as_ptr())
        };
        let free_start: Option<unsafe extern "system" fn(*mut c_void) -> u32> =
            // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
            unsafe { std::mem::transmute(free_proc) };
        let thread = if let Some(start) = free_start {
            // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
            unsafe {
                CreateRemoteThread(
                    process,
                    std::ptr::null(),
                    0,
                    Some(start),
                    remote_handle as *mut c_void,
                    0,
                    &mut thread_id,
                )
            }
        } else {
            std::ptr::null_mut()
        };
        if thread.is_null() {
            logger::error2(format!(
                "卸载病毒失败！创建远程线程失败：{}",
                // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
                unsafe { GetLastError() }
            ));
            // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
            unsafe {
                CloseHandle(process);
            }
            return false;
        }
        // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
        let free_wait = unsafe { WaitForSingleObject(thread, 5000) };
        if free_wait != WAIT_OBJECT_0 {
            logger::error2("卸载病毒失败：FreeLibrary 超时");
            // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
            unsafe {
                CloseHandle(thread);
                CloseHandle(process);
            }
            return false;
        }
        // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
        unsafe {
            CloseHandle(thread);
            CloseHandle(process);
        }
        true
    }

    /// 定时器触发的被拒绝注入模块卸载。
    pub fn unload_rejected_virus(&self) {
        let pid = {
            let mut state = self.state_mut();
            std::mem::replace(&mut state.rejected_pid, 0)
        };
        if pid == 0 {
            return;
        }
        logger::text(format!("卸载被拒绝目标中的防护 DLL：PID {pid}"));
        let module = hooker_module_name(pid);
        if !self.uninject_dll(pid, &module, true) {
            logger::error(format!("卸载被拒绝目标中的防护 DLL 失败：PID {pid}"));
        }
    }

    /// 强制卸载当前受控学生端的 Hook DLL。
    pub fn unload_all_virus(&self) -> bool {
        let pid = self.student_main_pid();
        if pid <= 4 {
            // 学生端已退出或宿主还没锁定目标：没有可卸载的注入端实体，
            // 直接按已清理返回，避免退出流程把“没有学生端”误报成卸载失败。
            let controlled = {
                let state = self.state();
                state.student_main_controlled || state.virus_installed
            };
            if controlled {
                logger::error("当前没有有效的学生端 PID，保留 DLL 等待学生端重新出现");
                return false;
            }
            app::set_controlled_flag(false);
            return true;
        }
        let mut unloaded = false;
        if pid > 4 {
            // 已确认卸载且没有残留状态区、状态窗时才直接成功返回：退出阶段
            // 会先主动卸载一次，宿主关闭前还会再请求一次；部分失败时状态区
            // 仍在，必须允许再次尝试清理。
            let (controlled, installed) = {
                let state = self.state();
                (state.student_main_controlled, state.virus_installed)
            };
            if !controlled
                && !installed
                && !is_guard_status_present(pid)
                && find_guard_window_for_process(pid).is_null()
            {
                return true;
            }
            let module = hooker_module_name(pid);
            if self.uninject_dll(pid, &module, false) {
                unloaded = true;
                logger::text("已强制卸载 StudentMain 病毒");
            }
        }
        unloaded
    }

    /// 停止并删除极域网络过滤服务 `TDNetFilter`。
    pub fn unload_net_filter_driver(&self) -> bool {
        // SAFETY: 服务管理器名称与参数为空，请求最小连接权限。
        let manager = unsafe {
            OpenSCManagerW(std::ptr::null(), std::ptr::null(), SC_MANAGER_CONNECT)
        };
        if manager.is_null() {
            logger::error(format!(
                "解除网络控制失败：打开服务管理器错误 {}",
                // SAFETY: 读取当前线程最近一次 Win32 错误码，无内存安全前置条件。
                unsafe { GetLastError() }
            ));
            return false;
        }
        let service_name = to_wide_nul_simple("TDNetFilter");
        // SAFETY: 管理器有效，服务名有效。
        let service = unsafe {
            OpenServiceW(
                manager,
                service_name.as_ptr(),
                SERVICE_STOP | SERVICE_QUERY_STATUS | 0x0001_0000u32,
            )
        };
        let mut deleted = false;
        let mut stopped = false;
        if !service.is_null() {
            // SAFETY: 读取当前线程最近一次 Win32 错误码，无内存安全前置条件。
            let mut status: SERVICE_STATUS = unsafe { std::mem::zeroed() };
            // SAFETY: 读取当前线程最近一次 Win32 错误码，无内存安全前置条件。
            stopped =
                unsafe { ControlService(service, SERVICE_CONTROL_STOP, &mut status) }
                    != 0;
            if !stopped {
                // SAFETY: 读取当前线程最近一次 Win32 错误码，无内存安全前置条件。
                let error = unsafe { GetLastError() };
                if error == 1062 {
                    stopped = true;
                } else {
                    logger::error(format!("停止 TDNetFilter 服务失败：错误 {error}"));
                }
            }
            // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
            deleted = unsafe { DeleteService(service) } != 0;
            // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
            unsafe {
                CloseServiceHandle(service);
            }
        }
        // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
        unsafe {
            CloseServiceHandle(manager);
        }
        let key =
            to_wide_nul_simple("SYSTEM\\CurrentControlSet\\Services\\TDNetFilter");
        // SAFETY: 常量根键与子键有效。
        let key_deleted = unsafe {
            RegDeleteTreeW(
                windows_sys::Win32::System::Registry::HKEY_LOCAL_MACHINE,
                key.as_ptr(),
            )
        };
        if key_deleted != 0 && !deleted {
            logger::error("删除 TDNetFilter 服务与注册表键均未成功");
        }
        if !stopped {
            logger::error("TDNetFilter 已标记删除但未能停止，请重启后确认");
            return false;
        }
        logger::text(if deleted {
            "已停止并删除 TDNetFilter 服务"
        } else {
            "已停止 TDNetFilter 服务，服务项仍保留"
        });
        true
    }

    /// 翻转假全屏状态，仅极域锁屏/锁键时才允许从关到开。
    pub fn switch_fake_full(&self) -> bool {
        let (fake_full, locked) = {
            let state = self.state();
            (state.fake_full, state.student_main_running_lock)
        };
        if fake_full {
            self.state_mut().fake_full = false;
            self.send_message_to_virus(&to_wide("hk:fkfull:false"));
            self.fake_full(false);
        } else if locked {
            self.state_mut().fake_full = true;
            self.send_message_to_virus(&to_wide("hk:fkfull:true"));
            self.fake_full(true);
        }
        self.state().fake_full
    }

    fn fake_full(&self, fk: bool) {
        let (broadcast, black, width, height) = {
            let state = self.state();
            (
                state.current_broadcast_wnd,
                state.current_black_screen_wnd,
                state.screen_width,
                state.screen_height,
            )
        };
        if !broadcast.is_null() {
            if fk {
                // SAFETY: 窗口句柄有效，样式常量合法。
                unsafe {
                    SetWindowLongW(
                        broadcast,
                        GWL_EXSTYLE,
                        GetWindowLongW(broadcast, GWL_EXSTYLE) | (WS_EX_TOPMOST as i32),
                    );
                    SetWindowLongW(
                        broadcast,
                        GWL_STYLE,
                        GetWindowLongW(broadcast, GWL_STYLE)
                            ^ ((WS_BORDER | WS_OVERLAPPEDWINDOW) as i32),
                    );
                    SetWindowPos(
                        broadcast,
                        HWND_TOPMOST,
                        0,
                        0,
                        width,
                        height,
                        SWP_SHOWWINDOW,
                    );
                    SendMessageW(
                        broadcast,
                        WM_SIZE,
                        0,
                        make_wparam(width, height) as LPARAM,
                    );
                }
                self.state_mut().fake_broadcast_full = true;
                logger::text("调整广播窗口假装全屏状态");
            } else {
                self.state_mut().fake_broadcast_full = false;
                self.fix_window(broadcast, &to_wide("屏幕广播"));
                let w = (width as f64 * (3.0 / 4.0)) as i32;
                let h = (height as f64 * (4.0 / 5.0)) as i32;
                // SAFETY: 窗口句柄有效。
                unsafe {
                    SetWindowPos(
                        broadcast,
                        std::ptr::null_mut(),
                        (width - w) / 2,
                        (height - h) / 2,
                        w,
                        h,
                        SWP_NOZORDER | SWP_SHOWWINDOW,
                    );
                }
                logger::text("取消广播窗口假装全屏状态");
            }
        }
        if !black.is_null() {
            if fk {
                // SAFETY: 窗口句柄有效。
                unsafe {
                    SetWindowLongW(
                        black,
                        GWL_EXSTYLE,
                        GetWindowLongW(black, GWL_EXSTYLE) | (WS_EX_TOPMOST as i32),
                    );
                    SetWindowLongW(
                        black,
                        GWL_STYLE,
                        GetWindowLongW(black, GWL_STYLE)
                            ^ ((WS_BORDER | WS_OVERLAPPEDWINDOW) as i32),
                    );
                    SetWindowPos(
                        black,
                        HWND_TOPMOST,
                        0,
                        0,
                        width,
                        height,
                        SWP_SHOWWINDOW,
                    );
                    SendMessageW(
                        black,
                        WM_SIZE,
                        0,
                        make_wparam(width, height) as LPARAM,
                    );
                }
                self.state_mut().fake_black_screen_full = true;
                logger::text("调整黑屏窗口假装全屏状态");
            } else {
                self.state_mut().fake_black_screen_full = false;
                self.fix_window(black, &to_wide("BlackScreen Window"));
                logger::text("取消黑屏窗口假装全屏状态");
            }
        }
        if !fk {
            let (broadcast_now, black_now) = {
                let state = self.state();
                (state.current_broadcast_wnd, state.current_black_screen_wnd)
            };
            if broadcast_now.is_null() && black_now.is_null() {
                let (fake_broadcast, fake_black) = {
                    let state = self.state();
                    (state.fake_broadcast_full, state.fake_black_screen_full)
                };
                if fake_black || fake_broadcast {
                    let mut state = self.state_mut();
                    state.fake_broadcast_full = false;
                    state.fake_black_screen_full = false;
                }
            }
        }
    }

    fn manual_full(&self, fk: bool) {
        logger::text(format!(
            "receive ManualFull {}",
            if fk { "true" } else { "false" }
        ));
        let (broadcast, width, height) = {
            let state = self.state();
            (
                state.current_broadcast_wnd,
                state.screen_width,
                state.screen_height,
            )
        };
        if broadcast.is_null() {
            return;
        }
        if fk {
            // SAFETY: 窗口句柄有效。
            unsafe {
                SetWindowLongW(
                    broadcast,
                    GWL_EXSTYLE,
                    GetWindowLongW(broadcast, GWL_EXSTYLE) | (WS_EX_TOPMOST as i32),
                );
                SetWindowLongW(
                    broadcast,
                    GWL_STYLE,
                    (GetWindowLongW(broadcast, GWL_STYLE)
                        ^ ((WS_BORDER | WS_OVERLAPPEDWINDOW) as i32))
                        | (WS_SYSMENU as i32),
                );
                SetWindowPos(
                    broadcast,
                    HWND_TOPMOST,
                    0,
                    0,
                    width,
                    height,
                    SWP_SHOWWINDOW,
                );
                SendMessageW(
                    broadcast,
                    WM_SIZE,
                    0,
                    make_wparam(width, height) as LPARAM,
                );
            }
        } else {
            self.fix_window(broadcast, &to_wide("屏幕广播"));
            let w = (width as f64 * (3.0 / 4.0)) as i32;
            let h = (height as f64 * (4.0 / 5.0)) as i32;
            // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
            unsafe {
                SetWindowPos(
                    broadcast,
                    std::ptr::null_mut(),
                    (width - w) / 2,
                    (height - h) / 2,
                    w,
                    h,
                    SWP_NOZORDER | SWP_SHOWWINDOW,
                );
            }
        }
    }

    fn manual_top(&self, fk: bool) {
        logger::text(format!(
            "receive ManualTop {}",
            if fk { "true" } else { "false" }
        ));
        let broadcast = self.state().current_broadcast_wnd;
        if broadcast.is_null() {
            return;
        }
        if fk {
            // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
            unsafe {
                SetWindowLongW(
                    broadcast,
                    GWL_EXSTYLE,
                    GetWindowLongW(broadcast, GWL_EXSTYLE) | (WS_EX_TOPMOST as i32),
                );
                SetWindowPos(
                    broadcast,
                    HWND_TOPMOST,
                    0,
                    0,
                    0,
                    0,
                    SWP_SHOWWINDOW | SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
                );
            }
        } else {
            // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
            unsafe {
                SetWindowLongW(
                    broadcast,
                    GWL_EXSTYLE,
                    GetWindowLongW(broadcast, GWL_EXSTYLE) ^ (WS_EX_TOPMOST as i32),
                );
                SetWindowPos(
                    broadcast,
                    HWND_NOTOPMOST,
                    0,
                    0,
                    0,
                    0,
                    SWP_SHOWWINDOW | SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
                );
            }
        }
    }

    fn check_is_jiyu_window(&self, hwnd: HWND) -> bool {
        let expected_pid = self.state().student_main_pid;
        if expected_pid == 0 {
            return false;
        }
        let mut pid = 0u32;
        // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
        unsafe {
            GetWindowThreadProcessId(hwnd, &mut pid);
        }
        pid == expected_pid
    }

    fn check_window_text_is_gb(text: &[u16]) -> bool {
        wide_contains(text, "广播")
            || wide_contains(text, "演示")
            || wide_contains(text, "共享")
            || wide_eq_str(text, "屏幕演播室窗口")
    }

    fn check_is_target_window(&self, text: &[u16], hwnd: HWND) -> bool {
        let mut target = false;
        if wide_eq_str(text, "BlackScreen Window") {
            target = true;
            let first = {
                let mut state = self.state_mut();
                if !state.first_black_screen_window {
                    state.first_black_screen_window = true;
                    true
                } else {
                    false
                }
            };
            if first {
                self.callbacks.on_resolve_black_screen();
            }
            let mut state = self.state_mut();
            state.current_black_screen_wnd = hwnd;
            if state.fake_black_screen_full {
                return false;
            }
        } else if Self::check_window_text_is_gb(text) {
            target = true;
            let mut state = self.state_mut();
            state.current_broadcast_wnd = hwnd;
            if state.fake_broadcast_full {
                return false;
            }
        }
        target
    }

    fn fix_window(&self, hwnd: HWND, text: &[u16]) {
        self.state_mut().last_resolve_window_count += 1;
        // SAFETY: hwnd 为窗口枚举得到的有效窗口。
        let mut old_long = unsafe { GetWindowLongW(hwnd, GWL_EXSTYLE) };
        if wide_eq_str(text, "BlackScreen Window") {
            // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
            old_long = unsafe { GetWindowLongW(hwnd, GWL_EXSTYLE) };
            // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
            unsafe {
                SetWindowLongW(
                    hwnd,
                    GWL_EXSTYLE,
                    (old_long ^ (WS_EX_APPWINDOW as i32)) | (WS_EX_NOACTIVATE as i32),
                );
                SetWindowPos(
                    hwnd,
                    std::ptr::null_mut(),
                    20,
                    20,
                    90,
                    150,
                    SWP_NOZORDER | SWP_DRAWFRAME | SWP_NOACTIVATE,
                );
                ShowWindow(hwnd, SW_HIDE);
            }
        }
        let (allow_gb_top, gb_full_manual, auto_include) = {
            let state = self.state();
            (
                state.allow_gb_top,
                state.gb_full_manual,
                state.auto_include_full_window,
            )
        };
        if Self::check_window_text_is_gb(text) {
            if !allow_gb_top
                && (old_long & WS_EX_TOPMOST as i32) == WS_EX_TOPMOST as i32
            {
                // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
                unsafe {
                    SetWindowLongW(
                        hwnd,
                        GWL_EXSTYLE,
                        old_long ^ (WS_EX_TOPMOST as i32),
                    );
                    SetWindowPos(
                        hwnd,
                        HWND_NOTOPMOST,
                        0,
                        0,
                        0,
                        0,
                        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
                    );
                }
            }
            if !gb_full_manual {
                // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
                unsafe {
                    SetWindowLongW(
                        hwnd,
                        GWL_STYLE,
                        GetWindowLongW(hwnd, GWL_STYLE)
                            | ((WS_BORDER | WS_OVERLAPPEDWINDOW) as i32),
                    );
                }
            }
        } else if auto_include {
            if (old_long & WS_EX_TOPMOST as i32) == WS_EX_TOPMOST as i32 {
                // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
                unsafe {
                    SetWindowLongW(
                        hwnd,
                        GWL_EXSTYLE,
                        old_long ^ (WS_EX_TOPMOST as i32),
                    );
                    SetWindowPos(
                        hwnd,
                        HWND_NOTOPMOST,
                        0,
                        0,
                        0,
                        0,
                        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
                    );
                }
            }
            // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
            unsafe {
                SetWindowLongW(
                    hwnd,
                    GWL_STYLE,
                    GetWindowLongW(hwnd, GWL_STYLE)
                        | ((WS_BORDER | WS_OVERLAPPEDWINDOW) as i32),
                );
            }
        }
        // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
        unsafe {
            SetWindowPos(
                hwnd,
                std::ptr::null_mut(),
                0,
                0,
                0,
                0,
                SWP_NOZORDER | SWP_NOSIZE | SWP_NOMOVE | SWP_DRAWFRAME | SWP_NOACTIVATE,
            );
        }
    }

    fn run_ck(&self) -> bool {
        {
            let mut state = self.state_mut();
            state.last_resolve_window_count = 0;
            state.first_black_screen_window = false;
        }
        let desktop = self.state().h_desktop;
        // SAFETY: desktop 可能为空，EnumDesktopWindows 对空句柄返回失败。
        unsafe {
            EnumDesktopWindows(
                desktop,
                Some(enum_windows_proc),
                self as *const TrainerWorker as LPARAM,
            );
        }
        let hwnd = self.state().h_wnd_main;
        msg_center::send_hwnd_list(hwnd);
        self.state().last_resolve_window_count > 0
    }
}

impl Drop for TrainerWorker {
    fn drop(&mut self) {
        let state = self.state.get_mut();
        if !state.h_desktop.is_null() {
            // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
            unsafe {
                CloseDesktop(state.h_desktop);
            }
            state.h_desktop = std::ptr::null_mut();
        }
        if !state.h_msg_box_hook.is_null() {
            // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
            unsafe {
                UnhookWindowsHookEx(state.h_msg_box_hook);
            }
            state.h_msg_box_hook = std::ptr::null_mut();
        }
        if !state.policy_mapping.is_null() {
            // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
            unsafe {
                CloseHandle(state.policy_mapping);
            }
            state.policy_mapping = std::ptr::null_mut();
        }
        for helper in state.helper_guards.drain(..) {
            // SAFETY: 句柄由 create_host_policy 返回且只关闭一次。
            unsafe {
                CloseHandle(helper.policy_mapping);
            }
        }
        if state.running {
            state.running = false;
            if !state.h_wnd_main.is_null() {
                // SAFETY: 时间/系统信息结构体为栈上有效可写局部变量。
                unsafe {
                    KillTimer(state.h_wnd_main, TIMER_RESET_PID);
                    KillTimer(state.h_wnd_main, TIMER_CK);
                }
            }
        }
        state.system_processes.clear();
        CURRENT_WORKER
            .compare_exchange(
                self as *const TrainerWorker as *mut TrainerWorker,
                std::ptr::null_mut(),
                Ordering::SeqCst,
                Ordering::SeqCst,
            )
            .ok();
    }
}

fn make_wparam(low: i32, high: i32) -> usize {
    ((low as u16) as usize) | (((high as u16) as usize) << 16)
}

unsafe extern "system" fn enum_windows_proc(hwnd: HWND, lparam: LPARAM) -> i32 {
    // SAFETY: lparam 是 run_ck 传入的有效 TrainerWorker 指针。
    let worker = unsafe { &*(lparam as *const TrainerWorker) };
    // SAFETY: Windows 提供的窗口句柄有效。
    unsafe {
        if IsWindowVisible(hwnd) != 0 && worker.check_is_jiyu_window(hwnd) {
            let mut class = [0u16; 64];
            let class_len = GetClassNameW(hwnd, class.as_mut_ptr(), class.len() as i32);
            if class_len > 0
                && wide_eq_str(&class[..class_len as usize], "JiyuGuardStatusWindow")
            {
                return 1;
            }
            let mut text = [0u16; 50];
            let text_len = GetWindowTextW(hwnd, text.as_mut_ptr(), text.len() as i32);
            let text = if text_len > 0 {
                from_wide_buffer(&text[..text_len as usize])
            } else {
                Vec::new()
            };
            let mut rect: RECT = std::mem::zeroed();
            GetWindowRect(hwnd, &mut rect);
            if worker.check_is_target_window(&text, hwnd) {
                msg_center::append_illegal_window(hwnd);
                worker.fix_window(hwnd, &text);
            } else {
                let (auto_include, width, height) = {
                    let state = worker.state();
                    (
                        state.auto_include_full_window,
                        state.screen_width,
                        state.screen_height,
                    )
                };
                if auto_include
                    && rect.left == 0
                    && rect.top == 0
                    && rect.right == width
                    && rect.bottom == height
                {
                    msg_center::append_illegal_window(hwnd);
                    worker.fix_window(hwnd, &text);
                }
            }
        }
    }
    1
}

unsafe extern "system" fn timer_proc(
    hwnd: HWND,
    _message: u32,
    timer_id: usize,
    _time: u32,
) {
    let worker = CURRENT_WORKER.load(Ordering::SeqCst);
    if worker.is_null() {
        return;
    }
    // SAFETY: CURRENT_WORKER 在宿主线程上保持有效，直到宿主线程退出。
    let worker = unsafe { &*worker };
    if timer_id == TIMER_RESET_PID {
        worker.run_reset_pid();
    } else if timer_id == TIMER_CK {
        worker.run_ck();
    } else if timer_id == TIMER_REJECT_UNLOAD {
        // SAFETY: 时间/系统信息结构体为栈上有效可写局部变量。
        unsafe {
            KillTimer(hwnd, TIMER_REJECT_UNLOAD);
        }
        worker.unload_rejected_virus();
    }
}

unsafe extern "system" fn cbt_proc(
    n_code: i32,
    wparam: WPARAM,
    lparam: LPARAM,
) -> LRESULT {
    let worker = CURRENT_WORKER.load(Ordering::SeqCst);
    if worker.is_null() {
        // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
        return unsafe { CallNextHookEx(std::ptr::null_mut(), n_code, wparam, lparam) };
    }
    // SAFETY: CURRENT_WORKER 在宿主线程有效。
    let worker = unsafe { &*worker };
    let hook = worker.state().h_msg_box_hook;
    if n_code < 0 {
        // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
        return unsafe { CallNextHookEx(hook, n_code, wparam, lparam) };
    }
    if n_code == HCBT_ACTIVATE as i32 {
        let window = wparam as HWND;
        // SAFETY: 钩子回调的 HWND 有效。
        let owner = unsafe { GetWindow(window, GW_OWNER) };
        let main_hwnd = worker.state().h_wnd_main;
        if !owner.is_null() && owner == main_hwnd {
            // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
            let mut rect: RECT = unsafe { std::mem::zeroed() };
            // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
            let mut parent_rect: RECT = unsafe { std::mem::zeroed() };
            // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
            unsafe {
                GetWindowRect(window, &mut rect);
                GetWindowRect(owner, &mut parent_rect);
                let left = ((parent_rect.right - parent_rect.left)
                    - (rect.right - rect.left))
                    / 2
                    + parent_rect.left;
                let top = ((parent_rect.bottom - parent_rect.top)
                    - (rect.bottom - rect.top))
                    / 2
                    + parent_rect.top;
                SetWindowPos(
                    window,
                    std::ptr::null_mut(),
                    left,
                    top,
                    0,
                    0,
                    SWP_NOSIZE | SWP_NOZORDER,
                );
            }
            return 0;
        }
    }
    // SAFETY: 参数、句柄与缓冲区来自上层判空、系统 API 返回值或已校验契约。
    unsafe { CallNextHookEx(hook, n_code, wparam, lparam) }
}
