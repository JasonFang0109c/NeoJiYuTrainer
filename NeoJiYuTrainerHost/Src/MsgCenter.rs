// SPDX-License-Identifier: MIT
//! 注入端与宿主之间的消息认证、隐藏窗口消息和窗口快照名单。

use crate::string_hlp::to_wide_nul;
use parking_lot::Mutex;
use std::ffi::c_void;
use std::sync::OnceLock;
use std::sync::atomic::{AtomicPtr, Ordering};
use windows::Win32::Foundation::{CloseHandle, HANDLE, HWND, LPARAM, WPARAM};
use windows::Win32::System::DataExchange::COPYDATASTRUCT;
use windows::Win32::System::Memory::{
    FILE_MAP_READ, MapViewOfFile, OpenFileMappingW, UnmapViewOfFile,
};
use windows::Win32::UI::WindowsAndMessaging::{
    FindWindowW, GetWindowThreadProcessId, SMTO_ABORTIFHUNG, SMTO_NORMAL,
    SendMessageTimeoutW, WM_COPYDATA,
};
use windows::core::PCWSTR;

pub(crate) const K_GUARD_COPYDATA_MAGIC: usize = 0x4A475544;
const K_GUARD_AUTH_MAGIC: u32 = 0x3141554A;
const K_GUARD_AUTH_VERSION: u32 = 1;
pub(crate) const GUARD_STATUS_CLASS: &str = "JiyuGuardStatusWindow";
pub(crate) const GUARD_STATUS_TITLE: &str = "NeoJiYuTrainer Guard Window";
pub(crate) const GUARD_SENDER_CLASS: &str = "JiyuGuardSenderWindow";
pub(crate) const GUARD_SENDER_TITLE: &str = "NeoJiYuTrainer Guard Sender";

#[repr(C)]
#[derive(Clone, Copy)]
struct GuardAuthData {
    magic: u32,
    version: u32,
    token: [u8; 32],
}

struct AuthChannel {
    mapping: AtomicPtr<c_void>,
    data: AtomicPtr<GuardAuthData>,
    pid: u32,
}

impl AuthChannel {
    const fn empty() -> Self {
        Self {
            mapping: AtomicPtr::new(std::ptr::null_mut()),
            data: AtomicPtr::new(std::ptr::null_mut()),
            pid: 0,
        }
    }

    fn close(&mut self) {
        let data = self.data.load(Ordering::Relaxed);
        if !data.is_null() {
            // SAFETY: 视图由 MapViewOfFile 创建且尚未解除映射。
            unsafe {
                let _ = UnmapViewOfFile(view_address(data as *mut c_void));
            }
            self.data.store(std::ptr::null_mut(), Ordering::Relaxed);
        }
        let mapping = self.mapping.load(Ordering::Relaxed);
        if !mapping.is_null() {
            // SAFETY: mapping 由 OpenFileMappingW/CreateFileMappingW 返回。
            unsafe {
                let _ = CloseHandle(HANDLE(mapping));
            }
            self.mapping.store(std::ptr::null_mut(), Ordering::Relaxed);
        }
        self.pid = 0;
    }
}

impl Drop for AuthChannel {
    fn drop(&mut self) {
        self.close();
    }
}

fn view_address(
    ptr: *mut c_void,
) -> windows::Win32::System::Memory::MEMORY_MAPPED_VIEW_ADDRESS {
    windows::Win32::System::Memory::MEMORY_MAPPED_VIEW_ADDRESS { Value: ptr }
}

fn auth_channel() -> &'static Mutex<AuthChannel> {
    static AUTH: OnceLock<Mutex<AuthChannel>> = OnceLock::new();
    AUTH.get_or_init(|| Mutex::new(AuthChannel::empty()))
}

fn hex_digit(value: u16) -> Option<u8> {
    match value {
        0x30..=0x39 => Some((value - 0x30) as u8),
        0x61..=0x66 => Some((value - 0x61 + 10) as u8),
        0x41..=0x46 => Some((value - 0x41 + 10) as u8),
        _ => None,
    }
}

pub(crate) fn build_auth_payload(token: &[u8; 32], text: &[u16]) -> Vec<u16> {
    const HEX: &[u8; 16] = b"0123456789abcdef";
    let mut payload = Vec::with_capacity(65 + text.len() + 1);
    for &byte in token {
        payload.push(HEX[(byte >> 4) as usize] as u16);
        payload.push(HEX[(byte & 0x0F) as usize] as u16);
    }
    payload.push(b':' as u16);
    payload.extend_from_slice(text);
    payload.push(0);
    payload
}

fn parse_auth_payload(raw: &[u16], token: &[u8; 32], payload: &mut Vec<u16>) -> bool {
    if raw.len() < 65 || raw[64] != b':' as u16 {
        return false;
    }
    let mut diff = 0u8;
    for index in 0..32 {
        let Some(high) = hex_digit(raw[index * 2]) else {
            return false;
        };
        let Some(low) = hex_digit(raw[index * 2 + 1]) else {
            return false;
        };
        diff |= ((high << 4) | low) ^ token[index];
    }
    if diff != 0 {
        return false;
    }
    *payload = raw[65..].to_vec();
    true
}

/// 打开目标进程由 Guard 创建的消息认证令牌共享内存并缓存。
pub fn ensure_guard_auth_channel(pid: u32) -> bool {
    if pid <= 4 {
        return false;
    }
    let mut auth = auth_channel().lock();
    let current_data = auth.data.load(Ordering::Relaxed);
    if !current_data.is_null() && auth.pid == pid {
        // SAFETY: data 是仍有效的只读映射视图。
        let data = unsafe { &*current_data };
        if data.magic == K_GUARD_AUTH_MAGIC && data.version == K_GUARD_AUTH_VERSION {
            return true;
        }
    }
    auth.close();
    let name = to_wide_nul(&format!("Local\\JiyuGuardAuth_{pid}"));
    // SAFETY: name 为有效 NUL 结尾字符串。
    let mapping = match unsafe {
        OpenFileMappingW(FILE_MAP_READ.0, false, PCWSTR(name.as_ptr()))
    } {
        Ok(mapping) => mapping,
        Err(_) => return false,
    };
    // SAFETY: mapping 有效，请求只读视图。
    let view = unsafe {
        MapViewOfFile(
            mapping,
            FILE_MAP_READ,
            0,
            0,
            std::mem::size_of::<GuardAuthData>(),
        )
    };
    let data = view.Value as *mut GuardAuthData;
    if data.is_null() {
        // SAFETY: mapping 有效。
        unsafe {
            let _ = CloseHandle(mapping);
        }
        return false;
    }
    // SAFETY: 视图大小足以容纳 GuardAuthData，且由 Guard 写入。
    let valid = unsafe {
        (*data).magic == K_GUARD_AUTH_MAGIC && (*data).version == K_GUARD_AUTH_VERSION
    };
    if !valid {
        // SAFETY: 视图由 MapViewOfFile 创建。
        unsafe {
            let _ = UnmapViewOfFile(view);
            let _ = CloseHandle(mapping);
        }
        return false;
    }
    auth.mapping.store(mapping.0, Ordering::Relaxed);
    auth.data.store(data, Ordering::Relaxed);
    auth.pid = pid;
    true
}

/// 校验带令牌前缀的消息，成功时把冒号后的载荷写入 `payload`。
pub fn validate_guard_auth_message(
    pid: u32,
    text: &[u16],
    payload: &mut Vec<u16>,
) -> bool {
    if !ensure_guard_auth_channel(pid) {
        return false;
    }
    let mut token = [0u8; 32];
    {
        let auth = auth_channel().lock();
        let current_data = auth.data.load(Ordering::Relaxed);
        if current_data.is_null() || auth.pid != pid {
            return false;
        }
        // SAFETY: auth.data 是有效映射视图，长度固定为 32 字节。
        let data = unsafe { &*current_data };
        token.copy_from_slice(&data.token);
    }
    parse_auth_payload(text, &token, payload)
}

/// 向注入端发送消息的结果：传输成功且注入端接受。
pub const VIRUS_SEND_OK: u8 = 1;
/// 消息已送达但注入端拒绝（例如来源校验未通过或处理函数返回失败）。
pub const VIRUS_SEND_REJECTED: u8 = 2;
/// 找不到窗口、认证失败或发送超时。
pub const VIRUS_SEND_FAILED: u8 = 0;

/// 向注入端状态窗口发送带认证令牌的 `WM_COPYDATA`，返回结果分类。
pub fn send_to_virus_result(text: &[u16], form: HWND) -> u8 {
    let receive_window = {
        let class = to_wide_nul(GUARD_STATUS_CLASS);
        let title = to_wide_nul(GUARD_STATUS_TITLE);
        // SAFETY: 类名与标题均为有效 NUL 结尾字符串。
        match unsafe { FindWindowW(PCWSTR(class.as_ptr()), PCWSTR(title.as_ptr())) } {
            Ok(window) => window,
            Err(_) => return VIRUS_SEND_FAILED,
        }
    };
    let mut guard_pid = 0u32;
    // SAFETY: receive_window 是刚找到的有效窗口句柄。
    if unsafe { GetWindowThreadProcessId(receive_window, Some(&mut guard_pid)) } == 0
        || guard_pid == 0
        || !ensure_guard_auth_channel(guard_pid)
    {
        return VIRUS_SEND_FAILED;
    }
    let token = {
        let auth = auth_channel().lock();
        let current_data = auth.data.load(Ordering::Relaxed);
        if current_data.is_null() || auth.pid != guard_pid {
            return VIRUS_SEND_FAILED;
        }
        // SAFETY: auth.data 是有效映射视图。
        unsafe { (*current_data).token }
    };
    let payload = build_auth_payload(&token, text);
    let mut copy_data = COPYDATASTRUCT {
        dwData: K_GUARD_COPYDATA_MAGIC,
        cbData: (payload.len() * std::mem::size_of::<u16>()) as u32,
        lpData: payload.as_ptr() as *mut c_void,
    };
    let mut result: usize = 0;
    // 卸载请求会在注入端同步撤钩子、停线程并等待远程命令线程退出，
    // 不能沿用上游对轻量消息的 500ms 超时，否则会误判清理失败。
    let timeout = if crate::string_hlp::wide_eq_str(text, "hk:ckend") {
        15000
    } else {
        500
    };
    // SAFETY: copy_data 与 payload 在 SendMessageTimeoutW 期间保持有效。
    let sent = unsafe {
        SendMessageTimeoutW(
            receive_window,
            WM_COPYDATA,
            WPARAM(form.0 as usize),
            LPARAM(&mut copy_data as *mut COPYDATASTRUCT as isize),
            SMTO_ABORTIFHUNG | SMTO_NORMAL,
            timeout,
            Some(&mut result),
        )
    }
    .0;
    if sent == 0 {
        VIRUS_SEND_FAILED
    } else if result != 0 {
        VIRUS_SEND_OK
    } else {
        VIRUS_SEND_REJECTED
    }
}

/// 向注入端状态窗口发送带认证令牌的 `WM_COPYDATA`。
pub fn send_to_virus(text: &[u16], form: HWND) -> bool {
    send_to_virus_result(text, form) == VIRUS_SEND_OK
}

static ILLEGAL_WINDOWS: Mutex<Vec<usize>> = Mutex::new(Vec::new());

/// 把窗口加入下一次 `RunCk` 后要同步给注入端的名单。
pub fn append_illegal_window(window: HWND) {
    let mut windows = ILLEGAL_WINDOWS.lock();
    if !windows.contains(&(window.0 as usize)) {
        windows.push(window.0 as usize);
    }
}

/// 把名单中的窗口逐个以 `hw:<十六进制>` 发给注入端并清空名单。
pub fn send_hwnd_list(from_window: HWND) {
    let windows: Vec<usize> = {
        let mut guard = ILLEGAL_WINDOWS.lock();
        std::mem::take(&mut *guard)
    };
    for raw in windows {
        let window = HWND(raw as *mut c_void);
        let value = crate::string_hlp::format_pointer(window.0);
        let message = crate::string_hlp::to_wide(&format!("hw:{value}"));
        // send_to_virus 需要非 NUL 结尾的文本，payload 会自行补 NUL。
        send_to_virus(&message, from_window);
    }
}

/// 关闭认证共享内存映射并清空非法窗口名单。
pub fn cleanup() {
    auth_channel().lock().close();
    ILLEGAL_WINDOWS.lock().clear();
}
