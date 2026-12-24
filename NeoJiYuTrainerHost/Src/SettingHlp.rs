// SPDX-License-Identifier: MIT
//! 项目 INI 设置读写：用 Win32 Profile API 保持与上游 `SettingHlp` 一致。

use crate::string_hlp::{from_wide_buffer, str_to_bool, to_wide_nul, wtoi};
use windows::Win32::System::WindowsProgramming::{
    GetPrivateProfileStringW, WritePrivateProfileStringW,
};
use windows::core::PCWSTR;

/// 绑定一个 INI 路径的设置访问器。
#[derive(Clone)]
pub struct SettingHlp {
    path: Vec<u16>,
}

impl SettingHlp {
    /// 用宽字符路径创建访问器；路径内部不保存结尾 NUL。
    pub fn new(path: &[u16]) -> Self {
        let mut value = path.to_vec();
        while value.last() == Some(&0) {
            value.pop();
        }
        Self { path: value }
    }

    fn path_nul(&self) -> Vec<u16> {
        let mut value = self.path.clone();
        value.push(0);
        value
    }

    /// 读取布尔值，未命中时返回 `default_value`。
    pub fn get_bool(&self, key: &str, default_value: bool, app_key: &str) -> bool {
        let key_w = to_wide_nul(key);
        let default_w = to_wide_nul(if default_value { "TRUE" } else { "FALSE" });
        let app_w = to_wide_nul(app_key);
        let path_w = self.path_nul();
        let mut buffer = [0u16; 16];
        // SAFETY: 所有字符串指针均指向有效 NUL 结尾缓冲区，输出缓冲区大小正确。
        unsafe {
            GetPrivateProfileStringW(
                PCWSTR(app_w.as_ptr()),
                PCWSTR(key_w.as_ptr()),
                PCWSTR(default_w.as_ptr()),
                Some(&mut buffer[..]),
                PCWSTR(path_w.as_ptr()),
            );
        }
        str_to_bool(&from_wide_buffer(&buffer))
    }

    /// 读取整数，未命中时返回 `default_value`。
    pub fn get_int(&self, key: &str, default_value: i32, app_key: &str) -> i32 {
        let key_w = to_wide_nul(key);
        let default_w = to_wide_nul(&default_value.to_string());
        let app_w = to_wide_nul(app_key);
        let path_w = self.path_nul();
        let mut buffer = [0u16; 32];
        // SAFETY: 所有字符串指针均指向有效 NUL 结尾缓冲区，输出缓冲区大小正确。
        unsafe {
            GetPrivateProfileStringW(
                PCWSTR(app_w.as_ptr()),
                PCWSTR(key_w.as_ptr()),
                PCWSTR(default_w.as_ptr()),
                Some(&mut buffer[..]),
                PCWSTR(path_w.as_ptr()),
            );
        }
        wtoi(&from_wide_buffer(&buffer))
    }

    /// 读取字符串，返回截断在 NUL 前的宽字符内容。
    pub fn get_str(
        &self,
        key: &str,
        default_value: &str,
        buffer_size: usize,
        app_key: &str,
    ) -> Vec<u16> {
        let key_w = to_wide_nul(key);
        let default_w = to_wide_nul(default_value);
        let app_w = to_wide_nul(app_key);
        let path_w = self.path_nul();
        let size = buffer_size.saturating_add(1).min(u32::MAX as usize);
        let mut buffer = vec![0u16; size];
        // SAFETY: 所有字符串指针均指向有效 NUL 结尾缓冲区，输出缓冲区大小正确。
        unsafe {
            GetPrivateProfileStringW(
                PCWSTR(app_w.as_ptr()),
                PCWSTR(key_w.as_ptr()),
                PCWSTR(default_w.as_ptr()),
                Some(&mut buffer[..]),
                PCWSTR(path_w.as_ptr()),
            );
        }
        from_wide_buffer(&buffer)
    }

    /// 写入布尔值。
    pub fn set_bool(&self, key: &str, value: bool, app_key: &str) -> bool {
        self.set_str(
            key,
            &to_wide_nul(if value { "TRUE" } else { "FALSE" }),
            app_key,
        )
    }

    /// 写入宽字符串值。
    pub fn set_str(&self, key: &str, value: &[u16], app_key: &str) -> bool {
        let key_w = to_wide_nul(key);
        let app_w = to_wide_nul(app_key);
        let path_w = self.path_nul();
        let mut value_w = value.to_vec();
        while value_w.last() == Some(&0) {
            value_w.pop();
        }
        value_w.push(0);
        // SAFETY: 所有指针均指向有效 NUL 结尾缓冲区。
        unsafe {
            WritePrivateProfileStringW(
                PCWSTR(app_w.as_ptr()),
                PCWSTR(key_w.as_ptr()),
                PCWSTR(value_w.as_ptr()),
                PCWSTR(path_w.as_ptr()),
            )
            .is_ok()
        }
    }
}
