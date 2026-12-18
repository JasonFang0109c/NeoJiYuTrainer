// SPDX-License-Identifier: MIT
//! 宽字符串按单个分隔符拆分，语义与上游 `StringSplit.cpp` 完全一致。

/// 按 `delimiter` 拆分宽字符串。
///
/// 上游实现会忽略末尾分隔符后产生的空尾项，但保留中间空项；例如
/// `a::` 拆成 `["a", ""]`，`a:` 拆成 `["a"]`。
pub fn split_wide(input: &[u16], delimiter: u16) -> Vec<Vec<u16>> {
    let mut result = Vec::new();
    let find = |from: usize| -> Option<usize> {
        input[from..]
            .iter()
            .position(|&value| value == delimiter)
            .map(|offset| from + offset)
    };
    let mut start = 0usize;
    if let Some(mut position) = find(0) {
        loop {
            result.push(input[start..position].to_vec());
            start = position + 1;
            match find(start) {
                Some(next) => position = next,
                None => break,
            }
        }
    }
    if start != input.len() {
        result.push(input[start..].to_vec());
    }
    result
}
