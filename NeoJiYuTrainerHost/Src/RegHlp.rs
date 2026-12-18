// SPDX-License-Identifier: MIT
//! 注册表字符串读取：保留上游 64/32 位双路径读取与错误处理细节。

use crate::sys_hlp::is_64_bit_os;
use windows_sys::Win32::System::Registry::{
    HKEY, HKEY_LOCAL_MACHINE, KEY_READ, KEY_WOW64_64KEY, REG_SZ, RegCloseKey,
    RegOpenKeyExW, RegQueryValueExW,
};

fn read_key_string(
    path: &[u16],
    key_name: &[u16],
    count: usize,
) -> Result<Vec<u16>, u32> {
    if count == 0 {
        return Err(87);
    }
    let mut path_w = path.to_vec();
    path_w.push(0);
    let mut key_w = key_name.to_vec();
    key_w.push(0);
    let mut hkey: HKEY = std::ptr::null_mut();
    // SAFETY: 路径与键名均为有效 NUL 结尾宽字符串，输出句柄指针有效。
    let opened = unsafe {
        RegOpenKeyExW(
            HKEY_LOCAL_MACHINE,
            path_w.as_ptr(),
            0,
            KEY_READ | KEY_WOW64_64KEY,
            &mut hkey,
        )
    };
    if opened != 0 {
        return Err(opened);
    }
    let mut data = vec![0u16; count];
    let mut value_type: u32 = REG_SZ;
    let mut bytes = (count * 2) as u32;
    // SAFETY: hkey 有效，缓冲区长度与字节数一致，类型指针有效。
    let queried = unsafe {
        RegQueryValueExW(
            hkey,
            key_w.as_ptr(),
            std::ptr::null(),
            &mut value_type,
            data.as_mut_ptr() as *mut u8,
            &mut bytes,
        )
    };
    // SAFETY: hkey 来自 RegOpenKeyExW。
    unsafe {
        RegCloseKey(hkey);
    }
    if queried != 0 {
        return Err(queried);
    }
    data[count - 1] = 0;
    Ok(crate::string_hlp::wide_trim(&data).to_vec())
}

/// 读取 HKLM 下指定键值：64 位系统读 `path64`，否则读 `path32`。
///
/// `path32` 与 `path64` 分别为 32 位系统与 64 位系统的注册表路径；`count`
/// 是缓冲区的最大宽字符数（含结尾 NUL），与上游 `MRegReadKeyString64And32`
/// 一致。失败时返回 Win32 错误码。
pub fn read_key_string_64_and_32(
    path32: &[u16],
    path64: &[u16],
    key_name: &[u16],
    count: usize,
) -> Result<Vec<u16>, u32> {
    let path = if is_64_bit_os() { path64 } else { path32 };
    read_key_string(path, key_name, count)
}
