// SPDX-License-Identifier: MIT
//! 系统辅助：打开文件、格式化系统错误、系统位数与热键解析。

use crate::string_hlp::to_wide_nul;
use std::sync::OnceLock;
use windows::Win32::Foundation::{HLOCAL, LocalFree};
use windows::Win32::System::Diagnostics::Debug::FormatMessageW;
use windows::Win32::System::SystemInformation::{
    GetNativeSystemInfo, PROCESSOR_ARCHITECTURE_AMD64, PROCESSOR_ARCHITECTURE_IA64,
    SYSTEM_INFO,
};
use windows::Win32::UI::Input::KeyboardAndMouse::{MOD_ALT, MOD_CONTROL, MOD_SHIFT};
use windows::Win32::UI::Shell::ShellExecuteW;
use windows::Win32::UI::WindowsAndMessaging::SW_NORMAL;
use windows::core::{PCWSTR, PWSTR};

static ARCHITECTURE: OnceLock<bool> = OnceLock::new();

/// 把 `windows` crate 的错误还原为原始 Win32 错误码，供日志与状态码分类。
pub fn error_code(error: &windows::core::Error) -> u32 {
    windows::core::WIN32_ERROR::from_error(error)
        .map_or(error.code().0 as u32, |code| code.0)
}

/// 用系统默认程序打开文件或可执行程序。
pub fn run_application(path: &[u16], arguments: Option<&[u16]>) -> bool {
    if path.is_empty() {
        return false;
    }
    let mut path_z = path.to_vec();
    path_z.push(0);
    let operation = to_wide_nul("open");
    let mut args_z = arguments.map(|value| {
        let mut result = value.to_vec();
        result.push(0);
        result
    });
    let args_ptr = args_z
        .as_mut()
        .map_or(std::ptr::null(), |value| value.as_ptr());
    // SAFETY: 路径、操作与参数均为有效的 NUL 结尾宽字符串。
    let result = unsafe {
        ShellExecuteW(
            None,
            PCWSTR(operation.as_ptr()),
            PCWSTR(path_z.as_ptr()),
            PCWSTR(args_ptr),
            PCWSTR::null(),
            SW_NORMAL,
        )
    };
    result.0 as isize > 32
}

/// 把 Win32 错误码格式化为去除了尾部换行的系统文本。
pub fn convert_error_code_to_string(code: u32) -> String {
    let mut buffer: *mut u16 = std::ptr::null_mut();
    // SAFETY: 按 FORMAT_MESSAGE_ALLOCATE_BUFFER 约定传入指针地址，由系统分配缓冲区。
    let length = unsafe {
        FormatMessageW(
            windows::Win32::System::Diagnostics::Debug::FORMAT_MESSAGE_ALLOCATE_BUFFER
                | windows::Win32::System::Diagnostics::Debug::FORMAT_MESSAGE_FROM_SYSTEM
                | windows::Win32::System::Diagnostics::Debug::FORMAT_MESSAGE_IGNORE_INSERTS,
            None,
            code,
            0,
            PWSTR(&mut buffer as *mut *mut u16 as *mut u16),
            0,
            None,
        )
    };
    if length == 0 || buffer.is_null() {
        return format!("错误码 {code}");
    }
    // SAFETY: FormatMessageW 成功时返回 length 个宽字符的有效缓冲区。
    let text = unsafe {
        String::from_utf16_lossy(std::slice::from_raw_parts(buffer, length as usize))
    };
    // SAFETY: buffer 来自 FormatMessageW 的 LocalAlloc 分配，必须用 LocalFree 释放。
    unsafe {
        let _ = LocalFree(Some(HLOCAL(buffer as *mut core::ffi::c_void)));
    }
    text.trim_end_matches(['\r', '\n']).to_string()
}

/// 当前操作系统是否为 64 位；结果在进程内缓存一次。
pub fn is_64_bit_os() -> bool {
    *ARCHITECTURE.get_or_init(|| {
        // SAFETY: Win32 API 参数来自当前有效缓冲区或原始错误码契约。
        let mut info: SYSTEM_INFO = unsafe { std::mem::zeroed() };
        // SAFETY: info 是有效的 SYSTEM_INFO 输出缓冲区；读取联合体字段也在块内。
        let architecture = unsafe {
            GetNativeSystemInfo(&mut info);
            info.Anonymous.Anonymous.wProcessorArchitecture
        };
        architecture == PROCESSOR_ARCHITECTURE_AMD64
            || architecture == PROCESSOR_ARCHITECTURE_IA64
    })
}

const HOTKEYF_SHIFT: u32 = 0x01;
const HOTKEYF_CONTROL: u32 = 0x02;
const HOTKEYF_ALT: u32 = 0x04;

/// 把上游打包的热键控制码解析为修饰键与虚拟键。
///
/// 输入整数低字节是虚拟键，次低字节是 `HOTKEYF_*` 位；修饰键结果按位或入
/// 调用方传入的 `*out_modifiers`，虚拟键写入 `*out_vk`，与上游一致。
///
/// # Safety
/// `out_modifiers` 与 `out_vk` 必须为可写的有效指针。
pub unsafe fn hotkey_ctl_to_key_code(
    code: i32,
    out_modifiers: *mut u32,
    out_vk: *mut u32,
) -> bool {
    if out_modifiers.is_null() || out_vk.is_null() {
        return false;
    }
    let low = code as u32 & 0xFFFF;
    let mode = (low >> 8) as u8;
    let mut modifiers = 0u32;
    if (mode as u32 & HOTKEYF_ALT) == HOTKEYF_ALT {
        modifiers |= MOD_ALT.0;
    }
    if (mode as u32 & HOTKEYF_CONTROL) == HOTKEYF_CONTROL {
        modifiers |= MOD_CONTROL.0;
    }
    if (mode as u32 & HOTKEYF_SHIFT) == HOTKEYF_SHIFT {
        modifiers |= MOD_SHIFT.0;
    }
    // SAFETY: 调用方按 # Safety 保证两个输出指针有效。
    unsafe {
        *out_modifiers |= modifiers;
        *out_vk = low & 0xFF;
    }
    true
}
