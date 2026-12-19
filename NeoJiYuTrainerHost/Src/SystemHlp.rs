// SPDX-License-Identifier: MIT
//! 新系统接口的共用辅助：宽字符串缓冲区、路径转换与状态填充。

use std::ffi::OsString;
use std::os::windows::ffi::OsStringExt;
use std::path::PathBuf;

/// 把文本写入调用方提供的 UTF-16 缓冲区，返回写入的字符数（不含 NUL）。
///
/// 缓冲区为空或容量非正时返回 -1；内容按容量截断并始终补 NUL。
///
/// # Safety
/// `out` 必须指向至少 `capacity` 个可写 `u16` 的缓冲区。
pub unsafe fn write_wide_text(out: *mut u16, capacity: i32, text: &str) -> i32 {
    if out.is_null() || capacity <= 0 {
        return -1;
    }
    let limit = capacity as usize - 1;
    let units: Vec<u16> = text.encode_utf16().take(limit).collect();
    let written = units.len();
    // SAFETY: 调用方保证缓冲区可写，已按容量截断并在下一行补结尾 NUL。
    unsafe {
        std::ptr::copy_nonoverlapping(units.as_ptr(), out, written);
        *out.add(written) = 0;
    }
    written as i32
}

/// 把原始 UTF-16 单元写入缓冲区，返回写入的字符数（不含 NUL）。
///
/// 会自动去掉输入中的 NUL 并截断到容量范围内。
///
/// # Safety
/// `out` 必须指向至少 `capacity` 个可写 `u16` 的缓冲区。
pub unsafe fn write_wide_units(out: *mut u16, capacity: i32, units: &[u16]) -> i32 {
    if out.is_null() || capacity <= 0 {
        return -1;
    }
    let limit = capacity as usize - 1;
    let mut written = 0usize;
    while written < limit && written < units.len() {
        let value = units[written];
        if value == 0 {
            break;
        }
        // SAFETY: 下标在容量范围内，缓冲区由调用方提供。
        unsafe {
            *out.add(written) = value;
        }
        written += 1;
    }
    // SAFETY: written 不超过 capacity - 1，结尾位置可写。
    unsafe {
        *out.add(written) = 0;
    }
    written as i32
}

/// 将宽字符路径转为 `PathBuf`，去掉第一个 NUL 及其后内容。
pub fn path_from_wide(slice: &[u16]) -> PathBuf {
    let end = slice
        .iter()
        .position(|&value| value == 0)
        .unwrap_or(slice.len());
    PathBuf::from(OsString::from_wide(&slice[..end]))
}
