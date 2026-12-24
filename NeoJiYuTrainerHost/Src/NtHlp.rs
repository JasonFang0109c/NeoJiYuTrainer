// SPDX-License-Identifier: MIT
//! NT 原生接口封装：进程打开/结束与进程镜像路径读取。

use crate::logger;
use std::ffi::c_void;
use windows::Wdk::Foundation::{NtClose, OBJECT_ATTRIBUTES};
use windows::Wdk::System::SystemInformation::{
    NtQuerySystemInformation, SYSTEM_INFORMATION_CLASS, SystemProcessInformation,
};
use windows::Wdk::System::Threading::{
    NtOpenProcess, NtQueryInformationProcess, NtTerminateProcess, PROCESSINFOCLASS,
    ProcessImageFileNameWin32,
};
use windows::Win32::Foundation::{
    HANDLE, NTSTATUS, STATUS_ACCESS_DENIED, STATUS_BUFFER_OVERFLOW,
    STATUS_BUFFER_TOO_SMALL, STATUS_INFO_LENGTH_MISMATCH, STATUS_UNSUCCESSFUL,
    UNICODE_STRING,
};
use windows::Win32::System::Threading::PROCESS_ALL_ACCESS;
use windows::Win32::System::WindowsProgramming::CLIENT_ID;

/// 目标进程已经处于退出过程；结束请求视为已达成目的，不当作错误。
pub const STATUS_PROCESS_IS_TERMINATING: NTSTATUS = NTSTATUS(0xC000_010A_u32 as i32);

/// Windows 约定：非负 NTSTATUS 表示成功。
pub fn nt_success(status: NTSTATUS) -> bool {
    status.0 >= 0
}

fn handle_from_id(id: u32) -> HANDLE {
    HANDLE(id as usize as *mut c_void)
}

/// 用 `NtOpenProcess` 打开目标进程，保留上游对 PID 0/4 的拒绝与全权限请求。
pub fn open_process_nt(pid: u32) -> Result<HANDLE, NTSTATUS> {
    if pid == 0 || pid == 4 {
        return Err(STATUS_ACCESS_DENIED);
    }
    // SAFETY: 进程句柄与输入参数由调用方 # Safety 契约或判空保证有效。
    let mut attributes: OBJECT_ATTRIBUTES = unsafe { std::mem::zeroed() };
    attributes.Length = std::mem::size_of::<OBJECT_ATTRIBUTES>() as u32;
    let client_id = CLIENT_ID {
        UniqueProcess: handle_from_id(pid),
        UniqueThread: HANDLE::default(),
    };
    let mut handle: HANDLE = HANDLE::default();
    // SAFETY: 属性与客户端 ID 在调用期间有效，输出句柄指针可写。
    let status = unsafe {
        NtOpenProcess(
            &mut handle,
            PROCESS_ALL_ACCESS.0,
            &attributes,
            Some(&client_id),
        )
    };
    if nt_success(status) {
        Ok(handle)
    } else {
        Err(status)
    }
}

/// 结束目标进程；传入 `handle` 时直接使用，否则按 PID 新开进程。
pub fn terminate_process_nt(pid: u32, handle: HANDLE) -> NTSTATUS {
    if !handle.is_invalid() {
        // SAFETY: 句柄由调用方提供且有效。
        let status = unsafe { NtTerminateProcess(Some(handle), NTSTATUS(0)) };
        if !nt_success(status) && status != STATUS_PROCESS_IS_TERMINATING {
            logger::error(format!(
                "TerminateProcess failed NTSTATUS : 0x{:08X}",
                status.0
            ));
        }
        return status;
    }
    if pid == 0 || pid == 4 {
        return STATUS_ACCESS_DENIED;
    }
    let process = match open_process_nt(pid) {
        Ok(value) => value,
        Err(status) => return status,
    };
    // SAFETY: process 是 open_process_nt 返回的有效句柄。
    let status = unsafe { NtTerminateProcess(Some(process), NTSTATUS(0)) };
    if !process.is_invalid() {
        // SAFETY: 使用 NtClose 关闭刚打开的句柄。
        unsafe {
            let _ = NtClose(process);
        }
    }
    if !nt_success(status) && status != STATUS_PROCESS_IS_TERMINATING {
        logger::error(format!(
            "TerminateProcess failed : (PID : {pid}) NTSTATUS : 0x{:08X}",
            status.0
        ));
    }
    status
}

fn query_process_variable_size(
    handle: HANDLE,
    class: PROCESSINFOCLASS,
) -> Result<Vec<u8>, NTSTATUS> {
    let mut return_length = 0u32;
    // SAFETY: 首次查询只获取所需长度，空缓冲区由 NtQueryInformationProcess 接受。
    let status = unsafe {
        NtQueryInformationProcess(
            handle,
            class,
            std::ptr::null_mut(),
            0,
            &mut return_length,
        )
    };
    if status != STATUS_BUFFER_OVERFLOW
        && status != STATUS_BUFFER_TOO_SMALL
        && status != STATUS_INFO_LENGTH_MISMATCH
    {
        return Err(status);
    }
    if return_length == 0 {
        return Err(STATUS_UNSUCCESSFUL);
    }
    let mut buffer = vec![0u8; return_length as usize];
    let mut length = return_length;
    // SAFETY: buffer 按返回长度分配，输出长度指针有效。
    let status = unsafe {
        NtQueryInformationProcess(
            handle,
            class,
            buffer.as_mut_ptr() as *mut c_void,
            length,
            &mut length,
        )
    };
    if nt_success(status) {
        Ok(buffer)
    } else {
        Err(status)
    }
}

/// 读取目标进程的 Win32 完整镜像路径，语义与上游 `MGetProcessFullPathEx` 一致。
pub fn get_process_full_path_ex(handle: HANDLE, output: &mut [u16]) -> bool {
    if handle.is_invalid() || output.is_empty() {
        return false;
    }
    let buffer = match query_process_variable_size(handle, ProcessImageFileNameWin32) {
        Ok(value) => value,
        Err(_) => return false,
    };
    if buffer.len() < std::mem::size_of::<UNICODE_STRING>() {
        return false;
    }
    // SAFETY: buffer 前 16 字节为 NtQueryInformationProcess 写出的 UNICODE_STRING。
    let name: UNICODE_STRING =
        // SAFETY: 进程句柄与输入参数由调用方 # Safety 契约或判空保证有效。
        unsafe { std::ptr::read_unaligned(buffer.as_ptr() as *const UNICODE_STRING) };
    let mut chars = name.Length as usize / 2;
    if chars >= output.len() {
        chars = output.len() - 1;
    }
    if chars > 0 && !name.Buffer.is_null() {
        // SAFETY: Buffer 指向缓冲区内的 UTF-16 字符，长度由 Length 限定。
        let source = unsafe { std::slice::from_raw_parts(name.Buffer.0, chars) };
        output[..chars].copy_from_slice(source);
    } else {
        chars = 0;
    }
    output[chars] = 0;
    true
}

/// 查询系统进程快照，供进程枚举使用。
///
/// # Safety
/// `buffer` 必须为空的，或指向至少 `length` 字节的可写缓冲区；
/// `return_length` 必须为有效可写指针。
pub unsafe fn query_system_process_information(
    buffer: *mut c_void,
    length: u32,
    return_length: *mut u32,
) -> NTSTATUS {
    let class: SYSTEM_INFORMATION_CLASS = SystemProcessInformation;
    // SAFETY: 参数由调用方按上述契约提供。
    unsafe { NtQuerySystemInformation(class, buffer, length, return_length) }
}
