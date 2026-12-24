// SPDX-License-Identifier: MIT
//! Windows 宽字符串与格式辅助：只保留宿主实际使用的转换与比较。

/// 把 UTF-8 文本转成不以 NUL 结尾的 UTF-16 序列。
pub fn to_wide(text: &str) -> Vec<u16> {
    text.encode_utf16().collect()
}

/// 把 UTF-8 文本转成以 NUL 结尾的 UTF-16 序列，供 Win32 API 使用。
pub fn to_wide_nul(text: &str) -> Vec<u16> {
    let mut value = to_wide(text);
    value.push(0);
    value
}

/// 截取宽字符串在第一个 NUL 之前的内容。
pub fn wide_trim(slice: &[u16]) -> &[u16] {
    let end = slice
        .iter()
        .position(|&value| value == 0)
        .unwrap_or(slice.len());
    &slice[..end]
}

/// 读取以 NUL 结尾的宽字符串指针，返回不含结尾 NUL 的副本。
///
/// # Safety
/// `ptr` 必须为空指针，或指向调用期间有效且以 NUL 结尾的 UTF-16 缓冲区。
pub unsafe fn from_wide_ptr(ptr: *const u16) -> Vec<u16> {
    if ptr.is_null() {
        return Vec::new();
    }
    let mut length = 0usize;
    // SAFETY: 调用方保证指针有效，循环在第一个 NUL 处停止。
    unsafe {
        while *ptr.add(length) != 0 {
            length += 1;
        }
        std::slice::from_raw_parts(ptr, length).to_vec()
    }
}

/// 从定长缓冲区读取宽字符串，遇到第一个 NUL 截断。
pub fn from_wide_buffer(buffer: &[u16]) -> Vec<u16> {
    wide_trim(buffer).to_vec()
}

/// 把不含 NUL 的宽字符串转换为可读文本。
pub fn wide_to_string(slice: &[u16]) -> String {
    String::from_utf16_lossy(wide_trim(slice))
}

/// 比较宽字符串与 UTF-8 文本是否相等。
pub fn wide_eq_str(slice: &[u16], text: &str) -> bool {
    let value = wide_trim(slice);
    value.iter().copied().eq(text.encode_utf16())
}

/// 判断宽字符串是否以指定 UTF-8 前缀开头。
pub fn wide_starts_with(slice: &[u16], prefix: &str) -> bool {
    let value = wide_trim(slice);
    for (index, unit) in prefix.encode_utf16().enumerate() {
        if index >= value.len() || value[index] != unit {
            return false;
        }
    }
    true
}

/// 判断宽字符串是否包含指定 UTF-8 子串。
pub fn wide_contains(slice: &[u16], needle: &str) -> bool {
    wide_find(slice, needle).is_some()
}

/// 查找宽字符串中子串的起始位置。
pub fn wide_find(slice: &[u16], needle: &str) -> Option<usize> {
    let value = wide_trim(slice);
    let width = needle.chars().map(char::len_utf16).sum::<usize>();
    if width == 0 {
        return Some(0);
    }
    if value.len() < width {
        return None;
    }
    (0..=value.len() - width).find(|&start| {
        value[start..start + width]
            .iter()
            .copied()
            .eq(needle.encode_utf16())
    })
}

/// 按上游 `StringHlp::StrToBoolW` 的取值集合判断布尔文本。
///
/// 额外接受 Python 设置层支持的 yes/on 写法，保证手工改写的 INI 在宿主、
/// 注入端与界面读到的布尔值一致。
pub fn str_to_bool(value: &[u16]) -> bool {
    [
        "1", "true", "TRUE", "True", "yes", "YES", "Yes", "on", "ON", "On", "是",
    ]
    .iter()
    .any(|candidate| wide_eq_str(value, candidate))
}

fn parse_signed_prefix(slice: &[u16]) -> i64 {
    let value = wide_trim(slice);
    let mut index = 0usize;
    while index < value.len() && matches!(value[index], 0x09..=0x0D | 0x20) {
        index += 1;
    }
    let mut negative = false;
    if index < value.len()
        && (value[index] == b'+' as u16 || value[index] == b'-' as u16)
    {
        negative = value[index] == b'-' as u16;
        index += 1;
    }
    let mut result = 0i64;
    let mut digits = 0usize;
    while index < value.len() {
        let digit = value[index];
        if !(b'0' as u16..=b'9' as u16).contains(&digit) {
            break;
        }
        result = result
            .saturating_mul(10)
            .saturating_add((digit - b'0' as u16) as i64);
        digits += 1;
        index += 1;
    }
    if digits == 0 {
        return 0;
    }
    if negative { -result } else { result }
}

/// 模拟 CRT `_wtoi`：跳过前导空白，解析可选符号与十进制整数前缀。
pub fn wtoi(slice: &[u16]) -> i32 {
    parse_signed_prefix(slice) as i32
}

/// 模拟 CRT `_wtol` 在 Windows 上的 32 位结果。
pub fn wtol(slice: &[u16]) -> u32 {
    parse_signed_prefix(slice) as i32 as u32
}

/// 按 MSVC `%p` 的无前缀定宽大写十六进制格式输出指针。
pub fn format_pointer(ptr: *mut core::ffi::c_void) -> String {
    let width = usize::BITS as usize / 4;
    format!("{:0width$X}", ptr as usize, width = width)
}

/// 拼接 UTF-8 前缀与宽字符串后缀。
pub fn concat_wide(prefix: &str, suffix: &[u16]) -> Vec<u16> {
    let mut result = to_wide(prefix);
    result.extend_from_slice(wide_trim(suffix));
    result
}

/// ASCII 大小写不敏感地比较宽字符串与 UTF-8 文本。
pub fn wide_eq_ignore_ascii_case(slice: &[u16], text: &str) -> bool {
    let value = wide_trim(slice);
    value.len() == text.len()
        && value.iter().zip(text.bytes()).all(|(&left, right)| {
            if left >= 128 {
                return false;
            }
            (left as u8).eq_ignore_ascii_case(&right)
        })
}
