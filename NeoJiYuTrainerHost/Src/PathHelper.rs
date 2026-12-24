// SPDX-License-Identifier: MIT
//! 路径辅助：只保留定位学生端所需的取文件名与存在性判断。

use crate::string_hlp::wide_trim;
use windows::Win32::UI::Shell::PathFileExistsW;
use windows::core::PCWSTR;

/// 取路径中最后一个 `\`、`/` 或 `:` 之后的部分。
pub fn get_file_name(path: &[u16]) -> Vec<u16> {
    let value = wide_trim(path);
    let separator = value
        .iter()
        .rposition(|&ch| ch == b'\\' as u16 || ch == b'/' as u16 || ch == b':' as u16);
    match separator {
        Some(index) => value[index + 1..].to_vec(),
        None => value.to_vec(),
    }
}

/// 判断路径是否存在；空路径直接视为不存在。
pub fn exists(path: &[u16]) -> bool {
    let value = wide_trim(path);
    if value.is_empty() {
        return false;
    }
    let mut terminated = value.to_vec();
    terminated.push(0);
    // SAFETY: terminated 是有效的 NUL 结尾宽字符串。
    unsafe { PathFileExistsW(PCWSTR(terminated.as_ptr())).is_ok() }
}
