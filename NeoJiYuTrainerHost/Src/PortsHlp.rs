// SPDX-License-Identifier: MIT
//! Windows 端口表读取：GetExtendedUdpTable / GetExtendedTcpTable。

use windows::Win32::NetworkManagement::IpHelper::{
    GetExtendedTcpTable, GetExtendedUdpTable, TCP_TABLE_OWNER_PID_ALL,
    UDP_TABLE_OWNER_PID,
};

const AF_INET: u32 = 2;
const AF_INET6: u32 = 23;
const ERROR_INSUFFICIENT_BUFFER: u32 = 122;
const ERROR_NO_ERROR: u32 = 0;
const MAX_ATTEMPTS: usize = 3;
const UDP_ROW_SIZE: usize = 12;
const TCP4_ROW_SIZE: usize = 24;
const TCP6_ROW_SIZE: usize = 56;

/// 端口表枚举行回调：端口、进程号、原始本地地址与 TCP 状态。
pub type PortCallback =
    Option<unsafe extern "system" fn(u16, u32, u32, u32, *mut std::ffi::c_void)>;

fn port_of(raw: u32) -> u16 {
    (((raw & 0xFF) << 8) | ((raw >> 8) & 0xFF)) as u16
}

fn read_u32(data: &[u8], offset: usize) -> Option<u32> {
    let slice = data.get(offset..offset + 4)?;
    Some(u32::from_le_bytes([slice[0], slice[1], slice[2], slice[3]]))
}

fn read_table(
    call: impl Fn(*mut std::ffi::c_void, *mut u32) -> u32,
) -> Result<Vec<u8>, u32> {
    let mut size: u32 = 0;
    let initial = call(std::ptr::null_mut(), &mut size);
    if size == 0 {
        if initial != ERROR_NO_ERROR && initial != ERROR_INSUFFICIENT_BUFFER {
            return Err(initial);
        }
        return Ok(Vec::new());
    }
    if initial != ERROR_NO_ERROR && initial != ERROR_INSUFFICIENT_BUFFER {
        return Err(initial);
    }
    for _ in 0..MAX_ATTEMPTS {
        let mut buffer = vec![0u8; size as usize];
        let result = call(buffer.as_mut_ptr() as *mut std::ffi::c_void, &mut size);
        if result == ERROR_NO_ERROR {
            return Ok(buffer);
        }
        if result != ERROR_INSUFFICIENT_BUFFER {
            return Err(result);
        }
    }
    Err(ERROR_INSUFFICIENT_BUFFER)
}

/// 读取端口表并逐行调用回调，返回 Win32 错误码（0 表示成功）。
///
/// `kind`：0 为 UDP IPv4，1 为 TCP IPv4 全部状态，2 为 TCP IPv6 全部状态。
///
/// # Safety
/// `callback` 可为空；`context` 原样传给回调。
pub unsafe fn enumerate_ports(
    kind: i32,
    callback: PortCallback,
    context: *mut std::ffi::c_void,
) -> u32 {
    let (buffer, row_size, is_udp, is_v6) = match kind {
        0 => match read_table(|buffer, size| {
            // SAFETY: buffer 与 size 由调用方按 IpHelper 契约提供。
            unsafe {
                GetExtendedUdpTable(
                    Some(buffer),
                    size,
                    false,
                    AF_INET,
                    UDP_TABLE_OWNER_PID,
                    0,
                )
            }
        }) {
            Ok(data) => (data, UDP_ROW_SIZE, true, false),
            Err(error) => return error,
        },
        1 => match read_table(|buffer, size| {
            // SAFETY: buffer 与 size 由调用方按 IpHelper 契约提供。
            unsafe {
                GetExtendedTcpTable(
                    Some(buffer),
                    size,
                    false,
                    AF_INET,
                    TCP_TABLE_OWNER_PID_ALL,
                    0,
                )
            }
        }) {
            Ok(data) => (data, TCP4_ROW_SIZE, false, false),
            Err(error) => return error,
        },
        2 => match read_table(|buffer, size| {
            // SAFETY: buffer 与 size 由调用方按 IpHelper 契约提供。
            unsafe {
                GetExtendedTcpTable(
                    Some(buffer),
                    size,
                    false,
                    AF_INET6,
                    TCP_TABLE_OWNER_PID_ALL,
                    0,
                )
            }
        }) {
            Ok(data) => (data, TCP6_ROW_SIZE, false, true),
            Err(error) => return error,
        },
        _ => return 87,
    };
    if buffer.len() < 4 {
        return 0;
    }
    let Some(count) = read_u32(&buffer, 0) else {
        return 0;
    };
    let base = 4usize;
    let mut index = 0usize;
    while index < count as usize {
        let Some(offset) = base.checked_add(index.saturating_mul(row_size)) else {
            break;
        };
        if offset + row_size > buffer.len() {
            break;
        }
        let (port, pid, local_addr, state) = if is_udp {
            let local_port = read_u32(&buffer, offset + 4).unwrap_or(0);
            let owning_pid = read_u32(&buffer, offset + 8).unwrap_or(0);
            let local = read_u32(&buffer, offset).unwrap_or(0);
            (port_of(local_port), owning_pid, local, 0)
        } else if is_v6 {
            let local_port = read_u32(&buffer, offset + 20).unwrap_or(0);
            let state = read_u32(&buffer, offset + 48).unwrap_or(0);
            let owning_pid = read_u32(&buffer, offset + 52).unwrap_or(0);
            (port_of(local_port), owning_pid, 0, state)
        } else {
            let state = read_u32(&buffer, offset).unwrap_or(0);
            let local = read_u32(&buffer, offset + 4).unwrap_or(0);
            let local_port = read_u32(&buffer, offset + 8).unwrap_or(0);
            let owning_pid = read_u32(&buffer, offset + 20).unwrap_or(0);
            (port_of(local_port), owning_pid, local, state)
        };
        if let Some(call) = callback {
            // SAFETY: 回调由调用方提供，参数均为本次栈上值。
            unsafe {
                call(port, pid, local_addr, state, context);
            }
        }
        index += 1;
    }
    0
}
