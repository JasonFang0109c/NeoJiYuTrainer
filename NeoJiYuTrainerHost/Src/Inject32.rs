// SPDX-License-Identifier: MIT
//! 32 位注入器：由 x64 宿主启动，在与学生端相同的位数下执行 LoadLibraryW
//! 或 FreeLibrary。
//!
//! 用法：`NeoJiYuTrainerInject32.exe <pid> <dll>`
//!       `NeoJiYuTrainerInject32.exe --unload <pid> <模块名>`
//!       `NeoJiYuTrainerInject32.exe --call <pid> <dll> <模块名> <导出名>`
//!       `NeoJiYuTrainerInject32.exe --exit <pid> <exit_code>`

use std::ffi::c_void;
use std::mem::size_of;
use std::os::windows::ffi::{OsStrExt, OsStringExt};
use std::path::PathBuf;
use windows_sys::Win32::Foundation::{
    CloseHandle, GetLastError, INVALID_HANDLE_VALUE, WAIT_OBJECT_0,
};
use windows_sys::Win32::System::Diagnostics::ToolHelp::{
    CreateToolhelp32Snapshot, MODULEENTRY32W, Module32FirstW, Module32NextW,
    TH32CS_SNAPMODULE, TH32CS_SNAPMODULE32,
};
use windows_sys::Win32::System::LibraryLoader::{
    GetModuleFileNameW, GetModuleHandleW, GetProcAddress,
};
use windows_sys::Win32::System::Memory::{
    MEM_COMMIT, MEM_RELEASE, MEM_RESERVE, PAGE_READWRITE, VirtualAllocEx, VirtualFreeEx,
};
use windows_sys::Win32::System::Threading::{
    CreateRemoteThread, GetExitCodeThread, OpenProcess, PROCESS_CREATE_THREAD,
    PROCESS_QUERY_INFORMATION, PROCESS_VM_OPERATION, PROCESS_VM_READ, PROCESS_VM_WRITE,
    Sleep, WaitForSingleObject,
};

const MAX_PATH: usize = 260;
const IMAGE_SCN_MEM_EXECUTE: u32 = 0x2000_0000;

fn wide_trim(slice: &[u16]) -> &[u16] {
    let end = slice
        .iter()
        .position(|&value| value == 0)
        .unwrap_or(slice.len());
    &slice[..end]
}

fn to_wide_nul(text: &str) -> Vec<u16> {
    let mut value: Vec<u16> = text.encode_utf16().collect();
    value.push(0);
    value
}

fn wide_eq_ignore_ascii_case(left: &[u16], right: &[u16]) -> bool {
    let left = wide_trim(left);
    let right = wide_trim(right);
    left.len() == right.len()
        && left.iter().zip(right.iter()).all(|(&a, &b)| {
            (a < 128 && b < 128) && (a as u8).eq_ignore_ascii_case(&(b as u8))
        })
}

fn parse_pid(slice: &[u16]) -> Option<u32> {
    let value = wide_trim(slice);
    let mut index = 0usize;
    while index < value.len() && matches!(value[index], 0x09..=0x0D | 0x20) {
        index += 1;
    }
    let start = index;
    let mut result = 0u32;
    while index < value.len() {
        let ch = value[index];
        if !(b'0' as u16..=b'9' as u16).contains(&ch) {
            break;
        }
        result = result
            .saturating_mul(10)
            .saturating_add((ch - b'0' as u16) as u32);
        index += 1;
    }
    if index == start { None } else { Some(result) }
}

fn read_u16(data: &[u8], offset: usize) -> Option<u16> {
    let bytes = data.get(offset..offset + 2)?;
    Some(u16::from_le_bytes([bytes[0], bytes[1]]))
}

fn read_u32(data: &[u8], offset: usize) -> Option<u32> {
    let bytes = data.get(offset..offset + 4)?;
    Some(u32::from_le_bytes([bytes[0], bytes[1], bytes[2], bytes[3]]))
}

struct PeSection {
    virtual_address: u32,
    virtual_size: u32,
    raw_size: u32,
    raw_offset: u32,
    characteristics: u32,
}

fn parse_sections(
    data: &[u8],
    sections: &mut Vec<PeSection>,
    optional_header: &mut usize,
) -> bool {
    let Some(pe_offset) = read_u32(data, 0x3C) else {
        return false;
    };
    let pe_offset = pe_offset as usize;
    if pe_offset + 24 > data.len() {
        return false;
    }
    let (Some(count), Some(optional_size)) = (
        read_u16(data, pe_offset + 6),
        read_u16(data, pe_offset + 20),
    ) else {
        return false;
    };
    *optional_header = pe_offset + 24;
    let table = *optional_header + optional_size as usize;
    if table + count as usize * 40 > data.len() {
        return false;
    }
    sections.clear();
    for index in 0..count as usize {
        let entry = table + index * 40;
        sections.push(PeSection {
            virtual_size: read_u32(data, entry + 8).unwrap_or(0),
            virtual_address: read_u32(data, entry + 12).unwrap_or(0),
            raw_size: read_u32(data, entry + 16).unwrap_or(0),
            raw_offset: read_u32(data, entry + 20).unwrap_or(0),
            characteristics: read_u32(data, entry + 36).unwrap_or(0),
        });
    }
    true
}

fn rva_to_offset(
    data: &[u8],
    sections: &[PeSection],
    rva: u32,
    offset: &mut usize,
    characteristics: Option<&mut u32>,
) -> bool {
    for section in sections {
        let span = section.virtual_size.max(section.raw_size);
        if rva < section.virtual_address || rva - section.virtual_address >= span {
            continue;
        }
        let file_offset =
            section.raw_offset as usize + (rva - section.virtual_address) as usize;
        if file_offset >= data.len() {
            return false;
        }
        *offset = file_offset;
        if let Some(value) = characteristics {
            *value = section.characteristics;
        }
        return true;
    }
    false
}

fn find_export_rva(data: &[u8], name: &str, rva: &mut u32) -> bool {
    let mut sections = Vec::new();
    let mut optional_header = 0usize;
    if !parse_sections(data, &mut sections, &mut optional_header) {
        return false;
    }
    let Some(magic) = read_u16(data, optional_header) else {
        return false;
    };
    let directory = optional_header + if magic == 0x20B { 112 } else { 96 };
    let Some(export_rva) = read_u32(data, directory) else {
        return false;
    };
    if export_rva == 0 {
        return false;
    }
    let mut export_offset = 0usize;
    if !rva_to_offset(data, &sections, export_rva, &mut export_offset, None) {
        return false;
    }
    let mut fields = [0u32; 5];
    for (index, field) in fields.iter_mut().enumerate() {
        let Some(value) = read_u32(data, export_offset + 20 + index * 4) else {
            return false;
        };
        *field = value;
    }
    let function_count = fields[0];
    let name_count = fields[1];
    let mut names_file = 0usize;
    let mut functions_file = 0usize;
    let mut ordinals_file = 0usize;
    if !rva_to_offset(data, &sections, fields[3], &mut names_file, None)
        || !rva_to_offset(data, &sections, fields[2], &mut functions_file, None)
        || !rva_to_offset(data, &sections, fields[4], &mut ordinals_file, None)
    {
        return false;
    }
    for index in 0..name_count as usize {
        let Some(item_rva) = read_u32(data, names_file + index * 4) else {
            return false;
        };
        let mut item_offset = 0usize;
        if !rva_to_offset(data, &sections, item_rva, &mut item_offset, None) {
            return false;
        }
        let limit = data.len() - item_offset;
        let bytes = &data[item_offset..];
        let length = bytes.iter().position(|&value| value == 0).unwrap_or(limit);
        if length == limit {
            continue;
        }
        let Ok(candidate) = std::str::from_utf8(&bytes[..length]) else {
            continue;
        };
        if candidate != name {
            continue;
        }
        let Some(ordinal) = read_u16(data, ordinals_file + index * 2) else {
            return false;
        };
        if ordinal as u32 >= function_count {
            return false;
        }
        let Some(function_rva) = read_u32(data, functions_file + ordinal as usize * 4)
        else {
            return false;
        };
        let mut characteristics = 0u32;
        let mut function_offset = 0usize;
        if !rva_to_offset(
            data,
            &sections,
            function_rva,
            &mut function_offset,
            Some(&mut characteristics),
        ) || characteristics & IMAGE_SCN_MEM_EXECUTE == 0
        {
            return false;
        }
        *rva = function_rva;
        return true;
    }
    false
}

fn read_whole_file(path: &[u16]) -> Option<Vec<u8>> {
    let path_buf = PathBuf::from(std::ffi::OsString::from_wide(wide_trim(path)));
    let size = std::fs::metadata(&path_buf).ok()?.len();
    if size == 0 || size > 64 * 1024 * 1024 {
        return None;
    }
    let data = std::fs::read(&path_buf).ok()?;
    if data.len() as u64 != size {
        return None;
    }
    Some(data)
}

fn load_kernel32_name() -> Vec<u16> {
    to_wide_nul("kernel32.dll")
}

fn find_module_base(pid: u32, module_name: &[u16]) -> usize {
    let mut snapshot = INVALID_HANDLE_VALUE;
    for attempt in 0..5 {
        // SAFETY: 快照参数有效。
        snapshot = unsafe {
            CreateToolhelp32Snapshot(TH32CS_SNAPMODULE | TH32CS_SNAPMODULE32, pid)
        };
        if snapshot != INVALID_HANDLE_VALUE {
            break;
        }
        // SAFETY: GetLastError 读取当前线程错误码。
        let error = unsafe { GetLastError() };
        // 目标进程刚启动时模块表可能尚未就绪（ERROR_PARTIAL_COPY），短暂重试。
        if error != 299 || attempt == 4 {
            return 0;
        }
        // SAFETY: Sleep 只挂起当前线程。
        unsafe {
            Sleep(20);
        }
    }
    // SAFETY: 进程句柄、远程内存与模块信息来自命令行参数校验及 Win32 API 返回值。
    let mut entry: MODULEENTRY32W = unsafe { std::mem::zeroed() };
    entry.dwSize = size_of::<MODULEENTRY32W>() as u32;
    let mut base = 0usize;
    // SAFETY: 进程句柄、远程内存与模块信息来自命令行参数校验及 Win32 API 返回值。
    if unsafe { Module32FirstW(snapshot, &mut entry) } != 0 {
        loop {
            if wide_eq_ignore_ascii_case(&entry.szModule, module_name) {
                base = entry.modBaseAddr as usize;
                break;
            }
            // SAFETY: 进程句柄、远程内存与模块信息来自命令行参数校验及 Win32 API 返回值。
            if unsafe { Module32NextW(snapshot, &mut entry) } == 0 {
                break;
            }
        }
    }
    // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
    unsafe {
        CloseHandle(snapshot);
    }
    base
}

fn free_library_address(pid: u32) -> usize {
    let kernel32 = load_kernel32_name();
    let mut path = [0u16; MAX_PATH];
    // SAFETY: 进程句柄、远程内存与模块信息来自命令行参数校验及 Win32 API 返回值。
    let length = unsafe {
        GetModuleFileNameW(
            GetModuleHandleW(kernel32.as_ptr()),
            path.as_mut_ptr(),
            path.len() as u32,
        )
    };
    if length != 0 {
        let path_slice = wide_trim(&path[..length as usize]).to_vec();
        let mut rva = 0u32;
        if let Some(data) = read_whole_file(&path_slice)
            && find_export_rva(&data, "FreeLibrary", &mut rva)
        {
            let kernel32_name = to_wide_nul("kernel32.dll");
            let base = find_module_base(pid, &kernel32_name);
            if base != 0 {
                return base + rva as usize;
            }
        }
    }
    let name = b"FreeLibrary\0";
    // SAFETY: 进程句柄、远程内存与模块信息来自命令行参数校验及 Win32 API 返回值。
    unsafe { GetProcAddress(GetModuleHandleW(kernel32.as_ptr()), name.as_ptr()) }
        .map_or(0, |func| func as usize)
}

fn inject(pid: u32, dll_path: &[u16]) -> i32 {
    let access = PROCESS_CREATE_THREAD
        | PROCESS_VM_OPERATION
        | PROCESS_VM_WRITE
        | PROCESS_VM_READ
        | PROCESS_QUERY_INFORMATION;
    // SAFETY: pid 由命令行提供，API 允许失败返回空句柄。
    let process = unsafe { OpenProcess(access, 0, pid) };
    if process.is_null() {
        return 10;
    }
    let mut path = wide_trim(dll_path).to_vec();
    path.push(0);
    let bytes = path.len() * size_of::<u16>();
    // SAFETY: 进程句柄、远程内存与模块信息来自命令行参数校验及 Win32 API 返回值。
    let remote = unsafe {
        VirtualAllocEx(
            process,
            std::ptr::null(),
            bytes,
            MEM_COMMIT | MEM_RESERVE,
            PAGE_READWRITE,
        )
    };
    if remote.is_null() {
        // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
        let error = unsafe { GetLastError() };
        // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
        unsafe {
            CloseHandle(process);
        }
        return 500 + (error & 0x7F) as i32;
    }
    // SAFETY: 进程句柄、远程内存与模块信息来自命令行参数校验及 Win32 API 返回值。
    if unsafe {
        windows_sys::Win32::System::Diagnostics::Debug::WriteProcessMemory(
            process,
            remote,
            path.as_ptr() as *const c_void,
            bytes,
            std::ptr::null_mut(),
        )
    } == 0
    {
        // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
        unsafe {
            VirtualFreeEx(process, remote, 0, MEM_RELEASE);
            CloseHandle(process);
        }
        return 12;
    }
    let kernel32 = load_kernel32_name();
    let load_name = b"LoadLibraryW\0";
    // SAFETY: 进程句柄、远程内存与模块信息来自命令行参数校验及 Win32 API 返回值。
    let load_proc = unsafe {
        GetProcAddress(GetModuleHandleW(kernel32.as_ptr()), load_name.as_ptr())
    };
    let start: Option<unsafe extern "system" fn(*mut c_void) -> u32> =
        // SAFETY: 进程句柄、远程内存与模块信息来自命令行参数校验及 Win32 API 返回值。
        unsafe { std::mem::transmute(load_proc) };
    let thread = if let Some(start) = start {
        // SAFETY: 进程句柄、远程内存与模块信息来自命令行参数校验及 Win32 API 返回值。
        unsafe {
            CreateRemoteThread(
                process,
                std::ptr::null(),
                0,
                Some(start),
                remote,
                0,
                std::ptr::null_mut(),
            )
        }
    } else {
        std::ptr::null_mut()
    };
    if thread.is_null() {
        // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
        let error = unsafe { GetLastError() };
        // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
        unsafe {
            VirtualFreeEx(process, remote, 0, MEM_RELEASE);
            CloseHandle(process);
        }
        return 300 + (error & 0x7F) as i32;
    }
    // SAFETY: 进程句柄、远程内存与模块信息来自命令行参数校验及 Win32 API 返回值。
    let waited = unsafe { WaitForSingleObject(thread, 30000) };
    let mut exit_code = 0u32;
    if waited == WAIT_OBJECT_0 {
        // SAFETY: 进程句柄、远程内存与模块信息来自命令行参数校验及 Win32 API 返回值。
        unsafe {
            GetExitCodeThread(thread, &mut exit_code);
            VirtualFreeEx(process, remote, 0, MEM_RELEASE);
        }
    }
    // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
    unsafe {
        CloseHandle(thread);
        CloseHandle(process);
    }
    if waited != WAIT_OBJECT_0 {
        return 15;
    }
    if exit_code != 0 { 0 } else { 17 }
}

fn unload(pid: u32, module_name: &[u16]) -> i32 {
    let module_w = wide_trim(module_name).to_vec();
    let base = find_module_base(pid, &module_w);
    if base == 0 {
        return 0;
    }
    let access = PROCESS_CREATE_THREAD
        | PROCESS_QUERY_INFORMATION
        | PROCESS_VM_OPERATION
        | PROCESS_VM_WRITE
        | PROCESS_VM_READ;
    // SAFETY: 进程句柄、远程内存与模块信息来自命令行参数校验及 Win32 API 返回值。
    let process = unsafe { OpenProcess(access, 0, pid) };
    if process.is_null() {
        return 22;
    }
    let free_library = free_library_address(pid);
    let free_fn: Option<unsafe extern "system" fn(*mut c_void) -> u32> =
        // SAFETY: 进程句柄、远程内存与模块信息来自命令行参数校验及 Win32 API 返回值。
        unsafe { std::mem::transmute(free_library) };
    let thread = if let Some(start) = free_fn {
        // SAFETY: 进程句柄、远程内存与模块信息来自命令行参数校验及 Win32 API 返回值。
        unsafe {
            CreateRemoteThread(
                process,
                std::ptr::null(),
                0,
                Some(start),
                base as *mut c_void,
                0,
                std::ptr::null_mut(),
            )
        }
    } else {
        std::ptr::null_mut()
    };
    if thread.is_null() {
        // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
        let error = unsafe { GetLastError() };
        // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
        unsafe {
            CloseHandle(process);
        }
        return 700 + (error & 0x7F) as i32;
    }
    // SAFETY: 进程句柄、远程内存与模块信息来自命令行参数校验及 Win32 API 返回值。
    let waited = unsafe { WaitForSingleObject(thread, 30000) };
    let mut exit_code = 0u32;
    if waited == WAIT_OBJECT_0 {
        // SAFETY: 进程句柄、远程内存与模块信息来自命令行参数校验及 Win32 API 返回值。
        unsafe {
            GetExitCodeThread(thread, &mut exit_code);
        }
    }
    // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
    unsafe {
        CloseHandle(thread);
        CloseHandle(process);
    }
    if waited != WAIT_OBJECT_0 {
        return 24;
    }
    if exit_code == 0 {
        return 25;
    }
    for _ in 0..50 {
        if find_module_base(pid, &module_w) == 0 {
            return 0;
        }
        // SAFETY: 进程句柄、远程内存与模块信息来自命令行参数校验及 Win32 API 返回值。
        unsafe {
            Sleep(20);
        }
    }
    26
}

fn module_export_address(pid: u32, module_name: &str, export_name: &str) -> usize {
    let module_w = to_wide_nul(module_name);
    let base = find_module_base(pid, &module_w);
    if base == 0 {
        return 0;
    }
    // SAFETY: 当前 32 位进程已加载同位数模块，取自身模块文件路径解析导出。
    let handle = unsafe { GetModuleHandleW(module_w.as_ptr()) };
    if handle.is_null() {
        return 0;
    }
    let mut path = [0u16; MAX_PATH];
    // SAFETY: 路径缓冲区有效，长度参数匹配。
    let length =
        unsafe { GetModuleFileNameW(handle, path.as_mut_ptr(), path.len() as u32) };
    if length == 0 || length as usize >= path.len() {
        return 0;
    }
    let path_slice = wide_trim(&path[..length as usize]).to_vec();
    let Some(data) = read_whole_file(&path_slice) else {
        return 0;
    };
    let mut rva = 0u32;
    if !find_export_rva(&data, export_name, &mut rva) {
        return 0;
    }
    base + rva as usize
}

fn exit_process(pid: u32, exit_code: u32) -> i32 {
    let access = PROCESS_CREATE_THREAD
        | PROCESS_QUERY_INFORMATION
        | PROCESS_VM_OPERATION
        | PROCESS_VM_READ
        | PROCESS_VM_WRITE;
    // SAFETY: pid 由命令行提供，API 允许失败返回空句柄。
    let process = unsafe { OpenProcess(access, 0, pid) };
    if process.is_null() {
        return 30;
    }
    let mut address = module_export_address(pid, "ntdll.dll", "RtlExitUserProcess");
    if address == 0 {
        address = module_export_address(pid, "kernel32.dll", "ExitProcess");
    }
    if address == 0 {
        // SAFETY: 进程句柄由 OpenProcess 返回且尚未关闭。
        unsafe {
            CloseHandle(process);
        }
        return 31;
    }
    let start: Option<unsafe extern "system" fn(*mut c_void) -> u32> = Some(
        // SAFETY: address 是目标模块内导出的可执行函数入口，参数为退出码。
        unsafe {
            std::mem::transmute::<
                *const c_void,
                unsafe extern "system" fn(*mut c_void) -> u32,
            >(address as *const c_void)
        },
    );
    // SAFETY: 进程句柄与函数地址有效，参数为退出码。
    let thread = unsafe {
        CreateRemoteThread(
            process,
            std::ptr::null(),
            0,
            start,
            exit_code as usize as *mut c_void,
            0,
            std::ptr::null_mut(),
        )
    };
    if thread.is_null() {
        // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
        let error = unsafe { GetLastError() };
        // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
        unsafe {
            CloseHandle(process);
        }
        return 300 + (error & 0x7F) as i32;
    }
    // SAFETY: 线程与进程句柄有效且尚未关闭。
    unsafe {
        CloseHandle(thread);
        CloseHandle(process);
    }
    0
}

fn call_export(
    pid: u32,
    dll_path: &[u16],
    module_name: &[u16],
    export_name: &str,
) -> i32 {
    let module_w = wide_trim(module_name).to_vec();
    let base = find_module_base(pid, &module_w);
    if base == 0 {
        return 26;
    }
    let Some(data) = read_whole_file(dll_path) else {
        return 27;
    };
    let mut rva = 0u32;
    if !find_export_rva(&data, export_name, &mut rva) {
        return 28;
    }
    let access = PROCESS_CREATE_THREAD | PROCESS_QUERY_INFORMATION;
    // SAFETY: pid 由命令行提供，API 允许失败返回空句柄。
    let process = unsafe { OpenProcess(access, 0, pid) };
    if process.is_null() {
        return 10;
    }
    let start_addr = base.wrapping_add(rva as usize);
    // SAFETY: start_addr 是目标模块内导出的可执行函数入口，参数为空。
    let start: Option<unsafe extern "system" fn(*mut c_void) -> u32> = Some(unsafe {
        std::mem::transmute::<
            *const c_void,
            unsafe extern "system" fn(*mut c_void) -> u32,
        >(start_addr as *const c_void)
    });
    // SAFETY: 进程句柄与函数地址均有效，远程线程无参数。
    let thread = unsafe {
        CreateRemoteThread(
            process,
            std::ptr::null(),
            0,
            start,
            std::ptr::null_mut(),
            0,
            std::ptr::null_mut(),
        )
    };
    if thread.is_null() {
        // SAFETY: 进程句柄由 OpenProcess 返回且尚未关闭。
        let error = unsafe { GetLastError() };
        // SAFETY: 进程句柄有效且尚未关闭。
        unsafe {
            CloseHandle(process);
        }
        return 300 + (error & 0x7F) as i32;
    }
    // SAFETY: 线程句柄由 CreateRemoteThread 返回且有效。
    let waited = unsafe { WaitForSingleObject(thread, 30000) };
    let mut exit_code = 0u32;
    if waited == WAIT_OBJECT_0 {
        // SAFETY: 线程句柄有效，输出变量可写。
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
        return 24;
    }
    if exit_code == 0 { 29 } else { 0 }
}

fn main() {
    let args: Vec<Vec<u16>> = std::env::args_os()
        .map(|arg| arg.as_os_str().encode_wide().collect())
        .collect();
    let code = if args.len() == 4
        && wide_trim(&args[1]) == u16_string("--exit").as_slice()
    {
        match (parse_pid(&args[2]), parse_pid(&args[3])) {
            (Some(pid), Some(exit_code)) if pid != 0 => exit_process(pid, exit_code),
            _ => 2,
        }
    } else if args.len() == 4
        && wide_trim(&args[1]) == u16_string("--unload").as_slice()
    {
        match parse_pid(&args[2]) {
            Some(pid) if pid != 0 => unload(pid, &args[3]),
            _ => 2,
        }
    } else if args.len() == 6 && wide_trim(&args[1]) == u16_string("--call").as_slice()
    {
        match parse_pid(&args[2]) {
            Some(pid) if pid != 0 => {
                let export = String::from_utf16_lossy(wide_trim(&args[5]));
                call_export(pid, &args[3], &args[4], &export)
            }
            _ => 2,
        }
    } else if args.len() == 3 {
        match parse_pid(&args[1]) {
            Some(pid) if pid != 0 => inject(pid, &args[2]),
            _ => 2,
        }
    } else {
        2
    };
    std::process::exit(code);
}

fn u16_string(text: &str) -> Vec<u16> {
    text.encode_utf16().collect()
}
