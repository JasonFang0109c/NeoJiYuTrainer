// SPDX-License-Identifier: MIT
//! Win32 错误码还原：兼容 `windows` crate 对高位 Win32 错误码的截断。

use windows::Win32::Foundation::GetLastError;

/// 读取当前线程的原始 Win32 错误码。
pub fn last_error() -> u32 {
    // SAFETY: GetLastError 只读取当前线程错误码，无内存安全前置条件。
    unsafe { GetLastError().0 }
}

/// 把 `windows` crate 错误还原为原始 Win32 错误码。
///
/// `windows-result` 把 `GetLastError` 结果打包成 `HRESULT_FROM_WIN32`，对
/// `0x10000..=0x7FFFFFFF` 的 Win32 错误码只保留低 16 位；调用刚失败且线程
/// 最后错误未被其他 API 改写时，优先用 `GetLastError` 还原完整错误码。
pub fn error_code(error: &windows::core::Error) -> u32 {
    if let Some(win32) = windows::core::WIN32_ERROR::from_error(error) {
        let last = last_error();
        if last > 0xFFFF && (last & 0xFFFF) == win32.0 {
            return last;
        }
        return win32.0;
    }
    error.code().0 as u32
}

#[cfg(test)]
mod tests {
    use super::*;
    use windows::Win32::Foundation::{SetLastError, WIN32_ERROR};
    use windows::core::{Error, HRESULT};

    fn set_last(value: u32) {
        // SAFETY: SetLastError 只写当前线程的线程局部错误码。
        unsafe { SetLastError(WIN32_ERROR(value)) };
    }

    #[test]
    fn recovers_truncated_win32_error_from_last_error() {
        set_last(0x10005);
        let error = Error::from_thread();
        assert_eq!(error_code(&error), 0x10005);
    }

    #[test]
    fn keeps_low_win32_error() {
        set_last(299);
        let error = Error::from_thread();
        assert_eq!(error_code(&error), 299);
    }

    #[test]
    fn falls_back_to_low_word_when_last_error_changed() {
        set_last(0x10005);
        let error = Error::from_thread();
        set_last(5);
        assert_eq!(error_code(&error), 5);
    }

    #[test]
    fn preserves_non_win32_hresult() {
        let error = Error::from_hresult(HRESULT(0x80004005_u32 as i32));
        assert_eq!(error_code(&error), 0x80004005);
    }
}
