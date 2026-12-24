// SPDX-License-Identifier: MIT
//! 注册表读取与清理：保留上游 64/32 位双路径读取与错误处理细节。

use crate::logger;
use crate::string_hlp::from_wide_ptr;
use crate::sys_hlp::is_64_bit_os;
use windows::Win32::Foundation::{
    ERROR_FILE_NOT_FOUND, ERROR_INVALID_PARAMETER, ERROR_PATH_NOT_FOUND, WIN32_ERROR,
};
use windows::Win32::System::Registry::{
    HKEY, HKEY_LOCAL_MACHINE, KEY_ALL_ACCESS, KEY_READ, KEY_WOW64_64KEY, REG_SZ,
    RegCloseKey, RegDeleteKeyExW, RegDeleteTreeW, RegOpenKeyExW, RegQueryValueExW,
};
use windows::core::PCWSTR;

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
    let mut hkey: HKEY = HKEY::default();
    // SAFETY: 路径与键名均为有效 NUL 结尾宽字符串，输出句柄指针有效。
    let opened = unsafe {
        RegOpenKeyExW(
            HKEY_LOCAL_MACHINE,
            PCWSTR(path_w.as_ptr()),
            None,
            KEY_READ | KEY_WOW64_64KEY,
            &mut hkey,
        )
    };
    if opened.0 != 0 {
        return Err(opened.0);
    }
    let mut data = vec![0u16; count];
    let mut value_type = REG_SZ;
    let mut bytes = (count * 2) as u32;
    // SAFETY: hkey 有效，缓冲区长度与字节数一致，类型指针有效。
    let queried = unsafe {
        RegQueryValueExW(
            hkey,
            PCWSTR(key_w.as_ptr()),
            None,
            Some(&mut value_type),
            Some(data.as_mut_ptr() as *mut u8),
            Some(&mut bytes),
        )
    };
    // SAFETY: hkey 来自 RegOpenKeyExW。
    unsafe {
        let _ = RegCloseKey(hkey);
    }
    if queried.0 != 0 {
        return Err(queried.0);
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

/// 递归删除注册表键（含子键与值）；键不存在视为成功。
///
/// # Safety
/// `subkey` 必须是 NUL 结尾宽字符串指针。
pub unsafe fn delete_registry_tree(subkey: *const u16) -> u32 {
    // SAFETY: 调用方按 C ABI 契约传入 NUL 结尾宽字符串。
    let units = unsafe { from_wide_ptr(subkey) };
    let subkey_text = String::from_utf16_lossy(&units);
    // 空路径或包含空段/相对段的路径可能落到 HKLM 根或意外位置，一律拒绝。
    if subkey_text.is_empty()
        || subkey_text
            .split('\\')
            .any(|part| part.is_empty() || part == "." || part == "..")
    {
        logger::warn("拒绝删除空的或非法的注册表子键路径");
        return ERROR_INVALID_PARAMETER.0;
    }
    let mut subkey_z: Vec<u16> = subkey_text.encode_utf16().collect();
    subkey_z.push(0);
    let mut key: HKEY = HKEY::default();
    // SAFETY: 注册表根键常量与 NUL 结尾子键路径有效，输出句柄可写。
    let opened = unsafe {
        RegOpenKeyExW(
            HKEY_LOCAL_MACHINE,
            PCWSTR(subkey_z.as_ptr()),
            None,
            KEY_ALL_ACCESS | KEY_WOW64_64KEY,
            &mut key,
        )
    };
    if opened == ERROR_FILE_NOT_FOUND || opened == ERROR_PATH_NOT_FOUND {
        return 0;
    }
    if opened.0 != 0 {
        return opened.0;
    }
    // SAFETY: 已打开的子键句柄有效，空子键名删除整棵子树。
    let tree_result = unsafe { RegDeleteTreeW(key, PCWSTR::null()) };
    // SAFETY: key 由 RegOpenKeyExW 打开。
    unsafe {
        let _ = RegCloseKey(key);
    }
    if tree_result != WIN32_ERROR(0)
        && tree_result != ERROR_FILE_NOT_FOUND
        && tree_result != ERROR_PATH_NOT_FOUND
    {
        return tree_result.0;
    }
    // SAFETY: 子树已清理，在 64 位视图中删除键本身。
    let key_result = unsafe {
        RegDeleteKeyExW(
            HKEY_LOCAL_MACHINE,
            PCWSTR(subkey_z.as_ptr()),
            KEY_WOW64_64KEY.0,
            None,
        )
    };
    if key_result == ERROR_FILE_NOT_FOUND || key_result == ERROR_PATH_NOT_FOUND {
        0
    } else {
        key_result.0
    }
}
