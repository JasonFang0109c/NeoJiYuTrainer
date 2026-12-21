// SPDX-License-Identifier: MIT
//! 远程进程、模块枚举与 32/64 位注入：Guard.py 的指针与句柄操作集中在这里。

use crate::guard_pe;
use crate::string_hlp::{from_wide_ptr, to_wide_nul};
use crate::system_hlp::path_from_wide;
use std::ffi::c_void;
use std::mem::size_of;
use std::path::Path;
use std::ptr;
use std::time::{Duration, Instant};
use windows_sys::Win32::Foundation::WAIT_FAILED;
use windows_sys::Win32::Foundation::WAIT_TIMEOUT;
use windows_sys::Win32::Foundation::{CloseHandle, GetLastError, HANDLE};
use windows_sys::Win32::Security::SECURITY_ATTRIBUTES;
use windows_sys::Win32::System::Diagnostics::Debug::{
    ReadProcessMemory, WriteProcessMemory,
};
use windows_sys::Win32::System::Diagnostics::ToolHelp::{
    CreateToolhelp32Snapshot, MODULEENTRY32W, Module32FirstW, Module32NextW,
    TH32CS_SNAPMODULE, TH32CS_SNAPMODULE32, TH32CS_SNAPTHREAD, THREADENTRY32,
    Thread32First, Thread32Next,
};
use windows_sys::Win32::System::LibraryLoader::{GetModuleHandleW, GetProcAddress};
use windows_sys::Win32::System::Memory::{
    MEM_COMMIT, MEM_RELEASE, MEM_RESERVE, PAGE_READWRITE, VirtualAllocEx, VirtualFreeEx,
};
use windows_sys::Win32::System::Threading::{
    CreateRemoteThread, GetExitCodeThread, IsWow64Process, LPTHREAD_START_ROUTINE,
    OpenProcess, OpenThread, PROCESS_CREATE_THREAD, PROCESS_QUERY_INFORMATION,
    PROCESS_QUERY_LIMITED_INFORMATION, PROCESS_VM_OPERATION, PROCESS_VM_READ,
    PROCESS_VM_WRITE, QueueUserAPC, Sleep, THREAD_ALL_ACCESS, THREAD_SET_CONTEXT,
    WaitForSingleObject,
};

const APC_POLL_MS: u32 = 150;
const APC_WAIT_MS: u64 = 5000;
const PROCESS_ACCESS: u32 = PROCESS_CREATE_THREAD
    | PROCESS_VM_OPERATION
    | PROCESS_VM_WRITE
    | PROCESS_VM_READ
    | PROCESS_QUERY_INFORMATION;
const MODULE_ACCESS: u32 = TH32CS_SNAPMODULE | TH32CS_SNAPMODULE32;
const THREAD_ACCESS: u32 = TH32CS_SNAPTHREAD;
/// 取消检查回调；返回非零表示用户请求取消。
pub type CancelCallback = Option<unsafe extern "system" fn() -> i32>;

/// 远程操作错误分类，由导出层映射为稳定状态码。
#[derive(Debug)]
pub enum RemoteError {
    Win32(u32),
    Cancelled,
    Timeout,
    LoadReturnedEmpty,
    NoThreads,
    ApcNotAccepted,
    ApcTimeout,
    ModuleSnapshot(u32),
    ModuleNotFound,
    NtCreateThreadFailed(i32),
    FileRead(u32),
    Pe(i32),
    InvalidArgument,
}

impl RemoteError {
    /// 转为 Python 侧约定的 `(status, error_code)`。
    pub fn status(&self) -> (i32, u32) {
        match self {
            Self::Win32(error) => (1, *error),
            Self::Cancelled => (2, 0),
            Self::Timeout => (3, 0),
            Self::LoadReturnedEmpty => (4, 0),
            Self::NoThreads => (5, 0),
            Self::ApcNotAccepted => (6, 0),
            Self::ApcTimeout => (7, 0),
            Self::ModuleSnapshot(error) => (8, *error),
            Self::ModuleNotFound => (9, 0),
            Self::InvalidArgument => (11, 0),
            Self::FileRead(error) => (12, *error),
            Self::Pe(code) => (14, *code as u32),
            Self::NtCreateThreadFailed(status) => (15, *status as u32),
        }
    }
}

/// 远程进程句柄与注入方式：0 远程线程/自动，1 原生线程，2 线程 APC。
pub struct RemoteProcess {
    pub pid: u32,
    pub process: HANDLE,
    pub inject_mode: i32,
}

impl Drop for RemoteProcess {
    fn drop(&mut self) {
        if !self.process.is_null() {
            // SAFETY: process 由 OpenProcess 打开，Drop 只关闭一次。
            unsafe {
                CloseHandle(self.process);
            }
        }
    }
}

/// 打开远程进程并返回不透明句柄。
///
/// # Safety
/// `out_error` 必须为空指针或可写 `u32` 指针。
pub unsafe fn open_remote_process(
    pid: u32,
    inject_mode: i32,
    out_error: *mut u32,
) -> *mut c_void {
    // SAFETY: OpenProcess 参数为 PID 与固定访问权限。
    let process = unsafe { OpenProcess(PROCESS_ACCESS, 0, pid) };
    if process.is_null() {
        // SAFETY: GetLastError 读取当前线程错误码。
        let error = unsafe { GetLastError() };
        if !out_error.is_null() {
            // SAFETY: 调用方保证 out_error 可写。
            unsafe {
                *out_error = error;
            }
        }
        return ptr::null_mut();
    }
    Box::into_raw(Box::new(RemoteProcess {
        pid,
        process,
        inject_mode,
    })) as *mut c_void
}

/// 释放远程进程句柄。
///
/// # Safety
/// `handle` 必须为空，或为 `open_remote_process` 返回且尚未关闭的句柄。
pub unsafe fn close_remote_process(handle: *mut c_void) {
    if handle.is_null() {
        return;
    }
    // SAFETY: 指针由 Box::into_raw 创建且只释放一次。
    unsafe {
        drop(Box::from_raw(handle as *mut RemoteProcess));
    }
}

fn read_wide_text(ptr: *const u16) -> String {
    if ptr.is_null() {
        return String::new();
    }
    // SAFETY: 调用方按契约传入 NUL 结尾宽字符串。
    let units = unsafe { from_wide_ptr(ptr) };
    String::from_utf16_lossy(&units)
}

fn wide_units_to_ascii(slice: &[u16]) -> String {
    let end = slice
        .iter()
        .position(|&value| value == 0)
        .unwrap_or(slice.len());
    String::from_utf16_lossy(&slice[..end])
}

fn process_name_from_path(path: &str) -> String {
    path.rsplit(['\\', '/']).next().unwrap_or(path).to_owned()
}

fn current_error() -> u32 {
    // SAFETY: GetLastError 读取当前线程错误码。
    unsafe { GetLastError() }
}

/// 枚举模块回调：模块名、基址、上下文。
pub type ModuleEnumCallback =
    Option<unsafe extern "system" fn(*const u16, u64, *mut c_void)>;

fn module_base_internal(pid: u32, name: &str) -> Result<u64, RemoteError> {
    let mut snapshot = ptr::null_mut();
    for attempt in 0..5 {
        // SAFETY: 快照参数固定，返回句柄在下方关闭。
        snapshot = unsafe { CreateToolhelp32Snapshot(MODULE_ACCESS, pid) };
        if snapshot as isize != -1 {
            break;
        }
        let error = current_error();
        // 目标进程刚启动时模块表可能尚未就绪（ERROR_PARTIAL_COPY），短暂重试。
        if error != 299 || attempt == 4 {
            return Err(RemoteError::ModuleSnapshot(error));
        }
        // SAFETY: Sleep 只挂起当前线程。
        unsafe {
            Sleep(20);
        }
    }
    // SAFETY: MODULEENTRY32W 全零是合法初始值，dwSize 随后填写。
    let mut entry: MODULEENTRY32W = unsafe { std::mem::zeroed() };
    entry.dwSize = size_of::<MODULEENTRY32W>() as u32;
    // SAFETY: snapshot 有效，entry 可写。
    let mut ok = unsafe { Module32FirstW(snapshot, &mut entry) } != 0;
    if !ok {
        let error = current_error();
        // SAFETY: snapshot 由 CreateToolhelp32Snapshot 打开。
        unsafe {
            CloseHandle(snapshot);
        }
        return Err(RemoteError::ModuleSnapshot(error));
    }
    let wanted = name.to_ascii_lowercase();
    let mut found: Option<u64> = None;
    while ok {
        if wide_units_to_ascii(&entry.szModule).eq_ignore_ascii_case(&wanted) {
            found = Some(entry.modBaseAddr as usize as u64);
            break;
        }
        // SAFETY: snapshot 与 entry 有效。
        ok = unsafe { Module32NextW(snapshot, &mut entry) } != 0;
    }
    // SAFETY: snapshot 由 CreateToolhelp32Snapshot 打开。
    unsafe {
        CloseHandle(snapshot);
    }
    found.ok_or(RemoteError::ModuleNotFound)
}

/// 枚举模块供 Python 侧 `_module_base`/`_module_at` 使用，返回 Win32 错误码。
///
/// # Safety
/// `callback` 可为空；`context` 原样传给回调。
pub unsafe fn enumerate_modules(
    pid: u32,
    callback: ModuleEnumCallback,
    context: *mut c_void,
) -> u32 {
    // SAFETY: 快照参数固定，返回句柄在下方关闭。
    let snapshot = unsafe { CreateToolhelp32Snapshot(MODULE_ACCESS, pid) };
    if snapshot as isize == -1 {
        return current_error();
    }
    // SAFETY: MODULEENTRY32W 全零是合法初始值，dwSize 随后填写。
    let mut entry: MODULEENTRY32W = unsafe { std::mem::zeroed() };
    entry.dwSize = size_of::<MODULEENTRY32W>() as u32;
    // SAFETY: snapshot 有效，entry 可写。
    let mut ok = unsafe { Module32FirstW(snapshot, &mut entry) } != 0;
    if !ok {
        let error = current_error();
        // SAFETY: snapshot 由 CreateToolhelp32Snapshot 打开。
        unsafe {
            CloseHandle(snapshot);
        }
        return error;
    }
    while ok {
        if let Some(call) = callback {
            let mut name = Vec::with_capacity(260);
            for &unit in &entry.szModule {
                name.push(unit);
                if unit == 0 {
                    break;
                }
            }
            if name.last() != Some(&0) {
                name.push(0);
            }
            // SAFETY: 回调与上下文由调用方保证，宽字符串在调用期间有效。
            unsafe {
                call(name.as_ptr(), entry.modBaseAddr as usize as u64, context);
            }
        }
        // SAFETY: snapshot 与 entry 有效。
        ok = unsafe { Module32NextW(snapshot, &mut entry) } != 0;
    }
    // SAFETY: snapshot 由 CreateToolhelp32Snapshot 打开。
    unsafe {
        CloseHandle(snapshot);
    }
    0
}

/// 枚举线程回调：线程号、上下文。
pub type ThreadEnumCallback = Option<unsafe extern "system" fn(u32, *mut c_void)>;

/// 枚举指定进程的全部线程，返回 Win32 错误码（0 表示成功）。
///
/// # Safety
/// `callback` 可为空；`context` 原样传给回调。
pub unsafe fn enumerate_threads(
    pid: u32,
    callback: ThreadEnumCallback,
    context: *mut c_void,
) -> u32 {
    // SAFETY: 快照参数固定，返回句柄在下方关闭。
    let snapshot = unsafe { CreateToolhelp32Snapshot(THREAD_ACCESS, 0) };
    if snapshot as isize == -1 {
        return current_error();
    }
    // SAFETY: THREADENTRY32 全零是合法初始值，dwSize 随后填写。
    let mut entry: THREADENTRY32 = unsafe { std::mem::zeroed() };
    entry.dwSize = size_of::<THREADENTRY32>() as u32;
    // SAFETY: snapshot 有效，entry 可写。
    let mut ok = unsafe { Thread32First(snapshot, &mut entry) } != 0;
    if !ok {
        // SAFETY: snapshot 由 CreateToolhelp32Snapshot 打开。
        unsafe {
            CloseHandle(snapshot);
        }
        return 0;
    }
    while ok {
        if entry.th32OwnerProcessID == pid
            && let Some(call) = callback
        {
            // SAFETY: 回调与上下文由调用方保证。
            unsafe {
                call(entry.th32ThreadID, context);
            }
        }
        // SAFETY: snapshot 与 entry 有效。
        ok = unsafe { Thread32Next(snapshot, &mut entry) } != 0;
    }
    // SAFETY: snapshot 由 CreateToolhelp32Snapshot 打开。
    unsafe {
        CloseHandle(snapshot);
    }
    0
}

fn thread_ids_internal(pid: u32) -> Vec<u32> {
    let mut found = Vec::new();
    // SAFETY: 快照参数固定，返回句柄在下方关闭。
    let snapshot = unsafe { CreateToolhelp32Snapshot(THREAD_ACCESS, 0) };
    if snapshot as isize == -1 {
        return found;
    }
    // SAFETY: THREADENTRY32 全零是合法初始值，dwSize 随后填写。
    let mut entry: THREADENTRY32 = unsafe { std::mem::zeroed() };
    entry.dwSize = size_of::<THREADENTRY32>() as u32;
    // SAFETY: snapshot 有效，entry 可写。
    let mut ok = unsafe { Thread32First(snapshot, &mut entry) } != 0;
    while ok {
        if entry.th32OwnerProcessID == pid {
            found.push(entry.th32ThreadID);
        }
        // SAFETY: snapshot 与 entry 有效。
        ok = unsafe { Thread32Next(snapshot, &mut entry) } != 0;
    }
    // SAFETY: snapshot 由 CreateToolhelp32Snapshot 打开。
    unsafe {
        CloseHandle(snapshot);
    }
    found
}

fn is_wow64_internal(pid: u32) -> Result<bool, RemoteError> {
    // SAFETY: OpenProcess 使用固定查询权限。
    let process = unsafe { OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid) };
    if process.is_null() {
        return Err(RemoteError::Win32(current_error()));
    }
    let mut flag = 0i32;
    // SAFETY: process 有效，flag 为可写输出。
    let ok = unsafe { IsWow64Process(process, &mut flag) };
    // SAFETY: process 由 OpenProcess 打开。
    unsafe {
        CloseHandle(process);
    }
    if ok == 0 {
        return Err(RemoteError::Win32(current_error()));
    }
    Ok(flag != 0)
}

/// 判断目标进程是否为 WOW64（32 位）。
///
/// # Safety
/// `out_flag` 必须为空指针或可写 `i32` 指针；`out_error` 可为空指针。
pub unsafe fn wow64_flag(pid: u32, out_flag: *mut i32, out_error: *mut u32) -> i32 {
    match is_wow64_internal(pid) {
        Ok(flag) => {
            if !out_flag.is_null() {
                // SAFETY: 调用方保证 out_flag 可写。
                unsafe {
                    *out_flag = i32::from(flag);
                }
            }
            1
        }
        Err(error) => {
            let (_, code) = error.status();
            if !out_error.is_null() {
                // SAFETY: 调用方保证 out_error 可写。
                unsafe {
                    *out_error = code;
                }
            }
            0
        }
    }
}

fn read_remote_bytes(
    process: &RemoteProcess,
    address: u64,
    length: usize,
) -> Result<Vec<u8>, RemoteError> {
    let capacity = length.max(1);
    let mut buffer = vec![0u8; capacity];
    let mut read = 0usize;
    // SAFETY: 进程句柄有效，地址来自调用方，缓冲区可写。
    let ok = unsafe {
        ReadProcessMemory(
            process.process,
            address as usize as *const c_void,
            buffer.as_mut_ptr() as *mut c_void,
            length,
            &mut read,
        )
    };
    if ok == 0 {
        return Err(RemoteError::Win32(current_error()));
    }
    buffer.truncate(read.min(length));
    Ok(buffer)
}

/// 读取远程进程内存，返回 1 表示成功。
///
/// # Safety
/// `handle` 必须有效；`out` 至少可写 `capacity` 字节。
pub unsafe fn remote_read_memory(
    handle: *mut c_void,
    address: u64,
    out: *mut u8,
    capacity: usize,
    out_read: *mut usize,
    out_error: *mut u32,
) -> i32 {
    if handle.is_null() || out.is_null() || capacity == 0 {
        if !out_error.is_null() {
            // SAFETY: 调用方保证 out_error 可写。
            unsafe {
                *out_error = 87;
            }
        }
        return 0;
    }
    // SAFETY: handle 来自 open_remote_process。
    let process = unsafe { &*(handle as *const RemoteProcess) };
    let mut read = 0usize;
    // SAFETY: process.process 有效，out 可写 capacity 字节。
    let ok = unsafe {
        ReadProcessMemory(
            process.process,
            address as usize as *const c_void,
            out as *mut c_void,
            capacity,
            &mut read,
        )
    };
    if ok == 0 {
        let error = current_error();
        if !out_error.is_null() {
            // SAFETY: 调用方保证 out_error 可写。
            unsafe {
                *out_error = error;
            }
        }
        return 0;
    }
    if !out_read.is_null() {
        // SAFETY: 调用方保证 out_read 可写。
        unsafe {
            *out_read = read;
        }
    }
    1
}

fn export_rva_remote(
    process: &RemoteProcess,
    module: u64,
    name: &str,
) -> Result<u32, RemoteError> {
    let header = read_remote_bytes(process, module, 0x1000)?;
    if header.len() < 0x40 || header.get(..2) != Some(b"MZ") {
        return Err(RemoteError::Pe(2));
    }
    let pe_offset =
        u32::from_le_bytes([header[0x3C], header[0x3D], header[0x3E], header[0x3F]])
            as usize;
    let optional = pe_offset.checked_add(24).ok_or(RemoteError::Pe(8))?;
    let size_offset = optional.checked_add(56).ok_or(RemoteError::Pe(8))?;
    let Some(size_bytes) = header.get(size_offset..size_offset + 4) else {
        return Err(RemoteError::Pe(8));
    };
    let size = u32::from_le_bytes([
        size_bytes[0],
        size_bytes[1],
        size_bytes[2],
        size_bytes[3],
    ]);
    if !(0x1000..=256 * 1024 * 1024).contains(&size) {
        return Err(RemoteError::Pe(13));
    }
    let image = read_remote_bytes(process, module, size as usize)?;
    guard_pe::export_rva(&image, name, true).map_err(RemoteError::Pe)
}

/// 读取目标模块映像的导出 RVA；返回 0 或状态码并写出错误码。
///
/// # Safety
/// `handle` 必须有效；`name` 为 NUL 结尾宽字符串；输出指针可空或可写。
pub unsafe fn remote_export_rva(
    handle: *mut c_void,
    module: u64,
    name: *const u16,
    out_rva: *mut u32,
    out_error: *mut u32,
) -> i32 {
    if handle.is_null() {
        return 11;
    }
    // SAFETY: handle 来自 open_remote_process。
    let process = unsafe { &*(handle as *const RemoteProcess) };
    let name_text = read_wide_text(name);
    match export_rva_remote(process, module, &name_text) {
        Ok(rva) => {
            if !out_rva.is_null() {
                // SAFETY: 调用方保证 out_rva 可写。
                unsafe {
                    *out_rva = rva;
                }
            }
            0
        }
        Err(error) => {
            let (status, code) = error.status();
            if !out_error.is_null() {
                // SAFETY: 调用方保证 out_error 可写。
                unsafe {
                    *out_error = code;
                }
            }
            status
        }
    }
}

fn wait_thread(
    thread: HANDLE,
    timeout_ms: u32,
    cancel: CancelCallback,
) -> Result<u32, RemoteError> {
    let deadline = Instant::now() + Duration::from_millis(u64::from(timeout_ms));
    let result;
    loop {
        // SAFETY: thread 是有效线程句柄。
        let current = unsafe { WaitForSingleObject(thread, 100) };
        if current != WAIT_TIMEOUT {
            result = current;
            break;
        }
        if let Some(callback) = cancel {
            // SAFETY: 回调由调用方提供，无参数且只读取消状态。
            if unsafe { callback() } != 0 {
                return Err(RemoteError::Cancelled);
            }
        }
        if Instant::now() >= deadline {
            return Err(RemoteError::Timeout);
        }
    }
    if result == WAIT_FAILED {
        return Err(RemoteError::Win32(current_error()));
    }
    let mut code = 0u32;
    // SAFETY: thread 有效，code 为可写输出。
    if unsafe { GetExitCodeThread(thread, &mut code) } == 0 {
        return Err(RemoteError::Win32(current_error()));
    }
    Ok(code)
}

fn remote_thread_call(
    process: &RemoteProcess,
    address: u64,
    parameter: *mut c_void,
    timeout_ms: u32,
    cancel: CancelCallback,
) -> Result<u32, RemoteError> {
    let start: LPTHREAD_START_ROUTINE = if address == 0 {
        None
    } else {
        // SAFETY: address 来自导出解析或调用方提供的有效函数地址。
        Some(unsafe {
            std::mem::transmute::<usize, unsafe extern "system" fn(*mut c_void) -> u32>(
                address as usize,
            )
        })
    };
    // SAFETY: process 有效，start 为解析出的函数地址，parameter 由调用方保证。
    let thread = unsafe {
        CreateRemoteThread(
            process.process,
            ptr::null::<SECURITY_ATTRIBUTES>(),
            0,
            start,
            parameter,
            0,
            ptr::null_mut(),
        )
    };
    if thread.is_null() {
        return Err(RemoteError::Win32(current_error()));
    }
    let result = wait_thread(thread, timeout_ms, cancel);
    // SAFETY: thread 由 CreateRemoteThread 打开。
    unsafe {
        CloseHandle(thread);
    }
    result
}

type NtCreateThreadExFn = unsafe extern "system" fn(
    *mut HANDLE,
    u32,
    *const c_void,
    HANDLE,
    *const c_void,
    *const c_void,
    u32,
    usize,
    usize,
    usize,
    *const c_void,
) -> i32;

fn native_thread_call(
    process: &RemoteProcess,
    address: u64,
    parameter: *mut c_void,
    timeout_ms: u32,
    cancel: CancelCallback,
) -> Result<u32, RemoteError> {
    let ntdll = to_wide_nul("ntdll.dll");
    // SAFETY: 名称有效，返回模块句柄可能为空。
    let module = unsafe { GetModuleHandleW(ntdll.as_ptr()) };
    if module.is_null() {
        return Err(RemoteError::Win32(current_error()));
    }
    let proc_name = b"NtCreateThreadEx\0";
    // SAFETY: 模块有效，过程名 NUL 结尾。
    let proc = unsafe { GetProcAddress(module, proc_name.as_ptr()) };
    let Some(raw) = proc else {
        return Err(RemoteError::Win32(127));
    };
    // SAFETY: raw 来自 ntdll 的 NtCreateThreadEx 导出，签名按系统调用约定转换。
    let function = unsafe {
        std::mem::transmute::<unsafe extern "system" fn() -> isize, NtCreateThreadExFn>(
            raw,
        )
    };
    let mut thread: HANDLE = ptr::null_mut();
    // SAFETY: 函数指针来自 ntdll，参数与原生线程创建调用对应。
    let status = unsafe {
        function(
            &mut thread,
            THREAD_ALL_ACCESS,
            ptr::null(),
            process.process,
            address as usize as *const c_void,
            parameter as *const c_void,
            0,
            0,
            0,
            0,
            ptr::null(),
        )
    };
    if status < 0 {
        return Err(RemoteError::NtCreateThreadFailed(status));
    }
    let result = wait_thread(thread, timeout_ms, cancel);
    // SAFETY: thread 由 NtCreateThreadEx 返回。
    unsafe {
        CloseHandle(thread);
    }
    result
}

fn call_thread(
    process: &RemoteProcess,
    address: u64,
    parameter: *mut c_void,
    timeout_ms: u32,
    cancel: CancelCallback,
) -> Result<u32, RemoteError> {
    if process.inject_mode == 0 {
        remote_thread_call(process, address, parameter, timeout_ms, cancel)
    } else {
        native_thread_call(process, address, parameter, timeout_ms, cancel)
    }
}

fn create_native_thread_raw(
    process: &RemoteProcess,
    address: u64,
    parameter: *mut c_void,
) -> Result<HANDLE, RemoteError> {
    let ntdll = to_wide_nul("ntdll.dll");
    // SAFETY: 名称有效，返回模块句柄可能为空。
    let module = unsafe { GetModuleHandleW(ntdll.as_ptr()) };
    if module.is_null() {
        return Err(RemoteError::Win32(current_error()));
    }
    let proc_name = b"NtCreateThreadEx\0";
    // SAFETY: 模块有效，过程名 NUL 结尾。
    let proc = unsafe { GetProcAddress(module, proc_name.as_ptr()) };
    let Some(raw) = proc else {
        return Err(RemoteError::Win32(127));
    };
    // SAFETY: raw 来自 ntdll 的 NtCreateThreadEx 导出，签名按系统调用约定转换。
    let function = unsafe {
        std::mem::transmute::<unsafe extern "system" fn() -> isize, NtCreateThreadExFn>(
            raw,
        )
    };
    let mut thread: HANDLE = ptr::null_mut();
    // SAFETY: 函数指针来自 ntdll，参数与原生线程创建调用对应。
    let status = unsafe {
        function(
            &mut thread,
            THREAD_ALL_ACCESS,
            ptr::null(),
            process.process,
            address as usize as *const c_void,
            parameter as *const c_void,
            0,
            0,
            0,
            0,
            ptr::null(),
        )
    };
    if status < 0 {
        return Err(RemoteError::NtCreateThreadFailed(status));
    }
    Ok(thread)
}

fn start_remote_exit(
    process: &RemoteProcess,
    address: u64,
    exit_code: u32,
) -> Result<(), RemoteError> {
    let parameter = exit_code as usize as *mut c_void;
    match process.inject_mode {
        2 => {
            let targets = thread_ids_internal(process.pid);
            if targets.is_empty() {
                return Err(RemoteError::NoThreads);
            }
            // PAPCFUNC 接收一个 usize 参数；退出码按参数传递。
            let apc: unsafe extern "system" fn(usize) =
                // SAFETY: address 是合法函数地址，与 PAPCFUNC 调用约定一致。
                unsafe { std::mem::transmute::<usize, unsafe extern "system" fn(usize)>(address as usize) };
            let mut queued = 0usize;
            for tid in targets {
                // SAFETY: tid 来自线程快照，只请求设置上下文权限。
                let thread = unsafe { OpenThread(THREAD_SET_CONTEXT, 0, tid) };
                if thread.is_null() {
                    continue;
                }
                // SAFETY: thread 有效，apc 函数地址与参数由调用方提供。
                let ok = unsafe { QueueUserAPC(Some(apc), thread, exit_code as usize) };
                if ok != 0 {
                    queued += 1;
                }
                // SAFETY: thread 由 OpenThread 打开。
                unsafe {
                    CloseHandle(thread);
                }
            }
            if queued == 0 {
                return Err(RemoteError::ApcNotAccepted);
            }
            Ok(())
        }
        1 => {
            let thread = create_native_thread_raw(process, address, parameter)?;
            // SAFETY: thread 由 NtCreateThreadEx 返回。
            unsafe {
                CloseHandle(thread);
            }
            Ok(())
        }
        _ => {
            let start: LPTHREAD_START_ROUTINE = if address == 0 {
                None
            } else {
                // SAFETY: address 来自导出解析，签名与远程线程入口一致。
                Some(unsafe {
                    std::mem::transmute::<
                        usize,
                        unsafe extern "system" fn(*mut c_void) -> u32,
                    >(address as usize)
                })
            };
            // SAFETY: process 有效，start 为解析出的函数地址，parameter 为退出码。
            let thread = unsafe {
                CreateRemoteThread(
                    process.process,
                    ptr::null::<SECURITY_ATTRIBUTES>(),
                    0,
                    start,
                    parameter,
                    0,
                    ptr::null_mut(),
                )
            };
            if thread.is_null() {
                return Err(RemoteError::Win32(current_error()));
            }
            // SAFETY: thread 由 CreateRemoteThread 返回。
            unsafe {
                CloseHandle(thread);
            }
            Ok(())
        }
    }
}

fn module_export_address(
    pid: u32,
    module: &str,
    name: &str,
) -> Result<u64, RemoteError> {
    let base = module_base_internal(pid, module)?;
    let wow64 = is_wow64_internal(pid)?;
    let folder = if wow64 { "SysWOW64" } else { "System32" };
    let windir = std::env::var("SYSTEMROOT")
        .or_else(|_| std::env::var("WINDIR"))
        .unwrap_or_else(|_| "C:\\Windows".to_owned());
    let path = Path::new(&windir).join(folder).join(module);
    // SAFETY: 路径来自系统目录变量，文件读取失败按原始错误码返回。
    let data = std::fs::read(path).map_err(|error| {
        RemoteError::FileRead(error.raw_os_error().unwrap_or(1) as u32)
    })?;
    let rva = guard_pe::export_rva(&data, name, false).map_err(RemoteError::Pe)?;
    base.checked_add(u64::from(rva))
        .ok_or(RemoteError::InvalidArgument)
}

/// 让目标进程通过远程线程或 APC 自行退出（注入退出兜底）。
///
/// # Safety
/// `out_error` 可为空指针或可写 `u32` 指针。
pub unsafe fn exit_remote_process(
    pid: u32,
    inject_mode: i32,
    exit_code: u32,
    out_error: *mut u32,
) -> i32 {
    if pid <= 4 {
        if !out_error.is_null() {
            // SAFETY: 调用方保证 out_error 可写。
            unsafe {
                *out_error = 87;
            }
        }
        return 11;
    }
    // SAFETY: OpenProcess 参数为 PID 与固定访问权限。
    let process_handle = unsafe { OpenProcess(PROCESS_ACCESS, 0, pid) };
    if process_handle.is_null() {
        let error = current_error();
        if !out_error.is_null() {
            // SAFETY: 调用方保证 out_error 可写。
            unsafe {
                *out_error = error;
            }
        }
        return 1;
    }
    let process = RemoteProcess {
        pid,
        process: process_handle,
        inject_mode,
    };
    let address = module_export_address(pid, "ntdll.dll", "RtlExitUserProcess")
        .or_else(|_| module_export_address(pid, "kernel32.dll", "ExitProcess"));
    let result = match address {
        Ok(value) => start_remote_exit(&process, value, exit_code),
        Err(error) => Err(error),
    };
    match result {
        Ok(()) => 0,
        Err(error) => {
            let (status, code) = error.status();
            if !out_error.is_null() {
                // SAFETY: 调用方保证 out_error 可写。
                unsafe {
                    *out_error = code;
                }
            }
            status
        }
    }
}

fn apc_thread_call(
    pid: u32,
    address: u64,
    parameter: *mut c_void,
    module_name: &str,
    timeout_ms: u32,
    cancel: CancelCallback,
) -> Result<u32, RemoteError> {
    let targets = thread_ids_internal(pid);
    if targets.is_empty() {
        return Err(RemoteError::NoThreads);
    }
    // PAPCFUNC 接收一个 usize 参数；地址由导出解析得到。
    let apc: unsafe extern "system" fn(usize) =
        // SAFETY: address 是合法函数地址，与 PAPCFUNC 调用约定一致。
        unsafe { std::mem::transmute::<usize, unsafe extern "system" fn(usize)>(address as usize) };
    let mut queued = 0usize;
    for tid in targets {
        // SAFETY: tid 来自线程快照，只请求设置上下文权限。
        let thread = unsafe { OpenThread(THREAD_SET_CONTEXT, 0, tid) };
        if thread.is_null() {
            continue;
        }
        // SAFETY: thread 有效，apc 函数地址与参数由调用方提供。
        let ok = unsafe { QueueUserAPC(Some(apc), thread, parameter as usize) };
        if ok != 0 {
            queued += 1;
        }
        // SAFETY: thread 由 OpenThread 打开。
        unsafe {
            CloseHandle(thread);
        }
    }
    if queued == 0 {
        return Err(RemoteError::ApcNotAccepted);
    }
    let wait_limit = u64::from(timeout_ms).clamp(u64::from(APC_POLL_MS), APC_WAIT_MS);
    let mut waited = 0u64;
    while waited < wait_limit {
        if let Some(callback) = cancel {
            // SAFETY: 回调由调用方提供，只读取取消状态。
            if unsafe { callback() } != 0 {
                return Err(RemoteError::Cancelled);
            }
        }
        // SAFETY: Sleep 只挂起当前线程。
        unsafe {
            windows_sys::Win32::System::Threading::Sleep(APC_POLL_MS);
        }
        waited += u64::from(APC_POLL_MS);
        if module_base_internal(pid, module_name).is_ok() {
            return Ok(1);
        }
    }
    Err(RemoteError::ApcTimeout)
}

fn kernel32_export_address(pid: u32, name: &str) -> Result<u64, RemoteError> {
    let base = module_base_internal(pid, "kernel32.dll")?;
    let wow64 = is_wow64_internal(pid)?;
    let folder = if wow64 { "SysWOW64" } else { "System32" };
    let windir = std::env::var("SYSTEMROOT")
        .or_else(|_| std::env::var("WINDIR"))
        .unwrap_or_else(|_| "C:\\Windows".to_owned());
    let path = Path::new(&windir).join(folder).join("kernel32.dll");
    // SAFETY: 路径来自系统目录变量，文件读取失败按原始错误码返回。
    let data = std::fs::read(path).map_err(|error| {
        RemoteError::FileRead(error.raw_os_error().unwrap_or(1) as u32)
    })?;
    let rva = guard_pe::export_rva(&data, name, false).map_err(RemoteError::Pe)?;
    base.checked_add(u64::from(rva))
        .ok_or(RemoteError::InvalidArgument)
}

/// 在目标进程加载 DLL，成功写出模块基址。
///
/// # Safety
/// `handle` 必须有效；`dll_path` 为 NUL 结尾宽字符串；输出指针可空或可写。
pub unsafe fn remote_load_library(
    handle: *mut c_void,
    dll_path: *const u16,
    timeout_ms: u32,
    cancel: CancelCallback,
    out_base: *mut u64,
    out_error: *mut u32,
) -> i32 {
    if handle.is_null() {
        return 11;
    }
    // SAFETY: handle 来自 open_remote_process。
    let process = unsafe { &*(handle as *const RemoteProcess) };
    let path_text = read_wide_text(dll_path);
    if path_text.trim().is_empty() {
        if !out_error.is_null() {
            // SAFETY: 调用方保证 out_error 可写。
            unsafe {
                *out_error = 87;
            }
        }
        return 11;
    }
    let module_name = process_name_from_path(&path_text);
    // SAFETY: 调用方按契约传入宽路径，构造带 NUL 的宽字符序列。
    let path_units = unsafe { from_wide_ptr(dll_path) };
    let mut path_z = path_units.clone();
    path_z.push(0);
    let bytes_len = path_z.len() * size_of::<u16>();
    // SAFETY: process.process 有效，内存分配参数固定。
    let address = unsafe {
        VirtualAllocEx(
            process.process,
            ptr::null(),
            bytes_len,
            MEM_COMMIT | MEM_RESERVE,
            PAGE_READWRITE,
        )
    };
    if address.is_null() {
        let error = current_error();
        if !out_error.is_null() {
            // SAFETY: 调用方保证 out_error 可写。
            unsafe {
                *out_error = error;
            }
        }
        return 1;
    }
    let mut completed = false;
    let result: Result<u64, RemoteError> = (|| {
        let mut written = 0usize;
        // SAFETY: address 为刚分配的远程内存，path_z 在调用期间有效。
        let ok = unsafe {
            WriteProcessMemory(
                process.process,
                address as *const c_void,
                path_z.as_ptr() as *const c_void,
                bytes_len,
                &mut written,
            )
        };
        if ok == 0 {
            return Err(RemoteError::Win32(current_error()));
        }
        let load_address = kernel32_export_address(process.pid, "LoadLibraryW")?;
        if process.inject_mode == 2 {
            apc_thread_call(
                process.pid,
                load_address,
                address,
                &module_name,
                timeout_ms,
                cancel,
            )?;
        } else {
            let code = call_thread(process, load_address, address, timeout_ms, cancel)?;
            if code == 0 {
                return Err(RemoteError::LoadReturnedEmpty);
            }
        }
        completed = true;
        module_base_internal(process.pid, &module_name)
    })();
    if completed {
        // SAFETY: 远程缓冲区由本函数分配，仅释放一次；超时/取消路径保留
        // 缓冲区，避免仍在排队的 APC 稍后读取已释放内存。
        unsafe {
            VirtualFreeEx(process.process, address, 0, MEM_RELEASE);
        }
    }
    match result {
        Ok(base) => {
            if !out_base.is_null() {
                // SAFETY: 调用方保证 out_base 可写。
                unsafe {
                    *out_base = base;
                }
            }
            0
        }
        Err(error) => {
            let (status, code) = error.status();
            if !out_error.is_null() {
                // SAFETY: 调用方保证 out_error 可写。
                unsafe {
                    *out_error = code;
                }
            }
            status
        }
    }
}

/// 调用目标模块导出函数，写出线程退出码。
///
/// # Safety
/// `handle` 必须有效；`dll_path` 与 `name` 为 NUL 结尾宽字符串；输出指针可空或可写。
#[expect(
    clippy::too_many_arguments,
    reason = "远程导出调用的参数与 C ABI 逐项对应"
)]
pub unsafe fn remote_call_export(
    handle: *mut c_void,
    module: u64,
    dll_path: *const u16,
    name: *const u16,
    timeout_ms: u32,
    cancel: CancelCallback,
    out_result: *mut u32,
    out_error: *mut u32,
) -> i32 {
    if handle.is_null() {
        return 11;
    }
    // SAFETY: handle 来自 open_remote_process。
    let process = unsafe { &*(handle as *const RemoteProcess) };
    let name_text = read_wide_text(name);
    let rva = match export_rva_remote(process, module, &name_text) {
        Ok(value) => value,
        Err(_) => {
            let path = {
                // SAFETY: 调用方按契约传入 NUL 结尾宽路径。
                let units = unsafe { from_wide_ptr(dll_path) };
                path_from_wide(&units)
            };
            // 读取磁盘文件失败时保留原始错误码，便于排查。
            let data = std::fs::read(path).map_err(|error| {
                RemoteError::FileRead(error.raw_os_error().unwrap_or(1) as u32)
            });
            let data = match data {
                Ok(value) => value,
                Err(error) => {
                    let (status, code) = error.status();
                    if !out_error.is_null() {
                        // SAFETY: 调用方保证 out_error 可写。
                        unsafe {
                            *out_error = code;
                        }
                    }
                    return status;
                }
            };
            match guard_pe::export_rva(&data, &name_text, false) {
                Ok(value) => value,
                Err(code) => {
                    if !out_error.is_null() {
                        // SAFETY: 调用方保证 out_error 可写。
                        unsafe {
                            *out_error = code as u32;
                        }
                    }
                    return 14;
                }
            }
        }
    };
    let Some(address) = module.checked_add(u64::from(rva)) else {
        return 11;
    };
    match call_thread(process, address, ptr::null_mut(), timeout_ms, cancel) {
        Ok(code) => {
            if !out_result.is_null() {
                // SAFETY: 调用方保证 out_result 可写。
                unsafe {
                    *out_result = code;
                }
            }
            0
        }
        Err(error) => {
            let (status, code) = error.status();
            if !out_error.is_null() {
                // SAFETY: 调用方保证 out_error 可写。
                unsafe {
                    *out_error = code;
                }
            }
            status
        }
    }
}

/// 让目标进程调用 FreeLibrary，写出退出码。
///
/// # Safety
/// `handle` 必须有效；输出指针可空或可写。
pub unsafe fn remote_free_library(
    handle: *mut c_void,
    module: u64,
    timeout_ms: u32,
    cancel: CancelCallback,
    out_result: *mut u32,
    out_error: *mut u32,
) -> i32 {
    if handle.is_null() {
        return 11;
    }
    // SAFETY: handle 来自 open_remote_process。
    let process = unsafe { &*(handle as *const RemoteProcess) };
    let address = match kernel32_export_address(process.pid, "FreeLibrary") {
        Ok(value) => value,
        Err(error) => {
            let (status, code) = error.status();
            if !out_error.is_null() {
                // SAFETY: 调用方保证 out_error 可写。
                unsafe {
                    *out_error = code;
                }
            }
            return status;
        }
    };
    match call_thread(
        process,
        address,
        module as usize as *mut c_void,
        timeout_ms,
        cancel,
    ) {
        Ok(code) => {
            if !out_result.is_null() {
                // SAFETY: 调用方保证 out_result 可写。
                unsafe {
                    *out_result = code;
                }
            }
            0
        }
        Err(error) => {
            let (status, code) = error.status();
            if !out_error.is_null() {
                // SAFETY: 调用方保证 out_error 可写。
                unsafe {
                    *out_error = code;
                }
            }
            status
        }
    }
}
