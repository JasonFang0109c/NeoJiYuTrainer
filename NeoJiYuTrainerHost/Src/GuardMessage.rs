// SPDX-License-Identifier: MIT
//! 防护状态窗口查找、发送方隐藏窗口与带认证令牌的 WM_COPYDATA 消息。

use crate::guard_channel;
use crate::logger;
use crate::string_hlp::{from_wide_ptr, to_wide_nul};
use parking_lot::Mutex;
use std::ffi::c_void;
use std::mem::size_of;
use std::ptr;
use std::sync::OnceLock;
use std::sync::atomic::{AtomicIsize, Ordering};
use std::time::{Duration, Instant};
use windows_sys::Win32::Foundation::{GetLastError, HWND, LPARAM, WPARAM};
use windows_sys::Win32::System::DataExchange::COPYDATASTRUCT;
use windows_sys::Win32::System::LibraryLoader::GetModuleHandleW;
use windows_sys::Win32::System::Threading::Sleep;
use windows_sys::Win32::UI::WindowsAndMessaging::{
    CreateWindowExW, DefWindowProcW, DispatchMessageW, FindWindowW, GetMessageW,
    GetWindowThreadProcessId, MSG, RegisterClassExW, SMTO_ABORTIFHUNG,
    SendMessageTimeoutW, TranslateMessage, WM_COPYDATA, WNDCLASSEXW, WS_POPUP,
};

const GUARD_WINDOW_CLASS: &str = "JiyuGuardStatusWindow";
const GUARD_WINDOW_TITLE: &str = "NeoJiYuTrainer Guard Window";
const PYTHON_SENDER_CLASS: &str = "NeoJiYuTrainerPythonSender";
const PYTHON_SENDER_TITLE: &str = "NeoJiYuTrainer Python Sender";
const COPYDATA_MAGIC: usize = 0x4A47_5544;
const ERROR_CLASS_ALREADY_EXISTS: u32 = 1410;

static SENDER_HWND: AtomicIsize = AtomicIsize::new(0);
static SENDER_LOCK: Mutex<()> = Mutex::new(());
static SENDER_STARTED: OnceLock<()> = OnceLock::new();

unsafe extern "system" fn sender_window_proc(
    hwnd: HWND,
    message: u32,
    wparam: WPARAM,
    lparam: LPARAM,
) -> isize {
    // SAFETY: 窗口过程参数由系统传入，交给默认处理。
    unsafe { DefWindowProcW(hwnd, message, wparam, lparam) }
}

fn run_sender_window() -> Result<HWND, u32> {
    let class_name = to_wide_nul(PYTHON_SENDER_CLASS);
    let window_title = to_wide_nul(PYTHON_SENDER_TITLE);
    // SAFETY: 空模块名返回当前进程模块句柄，可为空。
    let instance = unsafe { GetModuleHandleW(ptr::null()) };
    // SAFETY: WNDCLASSEXW 全零是合法初始值，随后填写需要的字段。
    let mut window_class: WNDCLASSEXW = unsafe { std::mem::zeroed() };
    window_class.cbSize = size_of::<WNDCLASSEXW>() as u32;
    window_class.lpfnWndProc = Some(sender_window_proc);
    window_class.hInstance = instance;
    window_class.lpszClassName = class_name.as_ptr();
    // SAFETY: 窗口类结构有效，类名字符串在调用期间有效。
    let atom = unsafe { RegisterClassExW(&window_class) };
    if atom == 0 {
        // SAFETY: GetLastError 读取当前线程错误码。
        let error = unsafe { GetLastError() };
        if error != ERROR_CLASS_ALREADY_EXISTS {
            return Err(error);
        }
    }
    // SAFETY: 类已注册，标题与类名有效，句柄参数为空。
    let hwnd = unsafe {
        CreateWindowExW(
            0,
            class_name.as_ptr(),
            window_title.as_ptr(),
            WS_POPUP,
            0,
            0,
            0,
            0,
            ptr::null_mut(),
            ptr::null_mut(),
            instance,
            ptr::null(),
        )
    };
    if hwnd.is_null() {
        // SAFETY: GetLastError 读取当前线程错误码。
        return Err(unsafe { GetLastError() });
    }
    SENDER_HWND.store(hwnd as usize as isize, Ordering::SeqCst);
    // SAFETY: MSG 全零是合法初始值，GetMessageW 会填充它。
    let mut message: MSG = unsafe { std::mem::zeroed() };
    // SAFETY: 消息循环只读取本线程队列，窗口句柄有效。
    while unsafe { GetMessageW(&mut message, ptr::null_mut(), 0, 0) } > 0 {
        // SAFETY: message 有效。
        unsafe {
            TranslateMessage(&message);
            DispatchMessageW(&message);
        }
    }
    Ok(hwnd)
}

/// 确保发送方隐藏窗口已创建，返回窗口句柄或 0。
///
/// # Safety
/// 无指针参数；内部在独立线程维护消息循环。
pub unsafe fn ensure_sender_window() -> isize {
    let existing = SENDER_HWND.load(Ordering::SeqCst);
    if existing != 0 {
        return existing;
    }
    let _guard = SENDER_LOCK.lock();
    let existing = SENDER_HWND.load(Ordering::SeqCst);
    if existing != 0 {
        return existing;
    }
    let _ = SENDER_STARTED.get_or_init(|| {
        let spawn = std::thread::Builder::new()
            .name("NeoJiYuTrainerGuardSender".to_owned())
            .spawn(|| {
                if let Err(error) = run_sender_window() {
                    logger::debug(format!("创建防护发送方窗口失败：error={error}"));
                }
            });
        if let Err(error) = spawn {
            logger::debug(format!("启动防护发送者线程失败：{error}"));
        }
    });
    drop(_guard);
    let deadline = Instant::now() + Duration::from_secs(5);
    while Instant::now() < deadline {
        let handle = SENDER_HWND.load(Ordering::SeqCst);
        if handle != 0 {
            return handle;
        }
        // SAFETY: Sleep 只挂起当前线程。
        unsafe {
            Sleep(10);
        }
    }
    SENDER_HWND.load(Ordering::SeqCst)
}

/// 查找注入端状态窗口，最多等待 `timeout_ms` 毫秒。
///
/// # Safety
/// 无指针参数。
pub unsafe fn find_guard_window(timeout_ms: u32) -> isize {
    let class_name = to_wide_nul(GUARD_WINDOW_CLASS);
    let window_title = to_wide_nul(GUARD_WINDOW_TITLE);
    let deadline = Instant::now() + Duration::from_millis(u64::from(timeout_ms));
    loop {
        // SAFETY: 类名与标题为有效 NUL 结尾宽字符串。
        let hwnd = unsafe { FindWindowW(class_name.as_ptr(), window_title.as_ptr()) };
        if !hwnd.is_null() {
            return hwnd as usize as isize;
        }
        if Instant::now() >= deadline {
            return 0;
        }
        // SAFETY: Sleep 只挂起当前线程。
        unsafe {
            Sleep(50);
        }
    }
}

fn wide_payload(token: &[u8; 32], text: &[u16]) -> Vec<u16> {
    let mut payload = Vec::with_capacity(64 + 1 + text.len() + 1);
    for byte in token {
        let high = byte >> 4;
        let low = byte & 0x0F;
        payload.push(u16::from(b"0123456789abcdef"[high as usize]));
        payload.push(u16::from(b"0123456789abcdef"[low as usize]));
    }
    payload.push(b':' as u16);
    let mut ended = false;
    for &unit in text {
        if unit == 0 {
            ended = true;
            break;
        }
        payload.push(unit);
    }
    if !ended {
        // 输入本身没有 NUL 时同样补一个结尾。
    }
    payload.push(0);
    payload
}

/// 向注入端状态窗口发送带令牌前缀的 `WM_COPYDATA` 消息。
///
/// # Safety
/// `text` 必须是 NUL 结尾宽字符串指针；`hwnd` 为窗口句柄值。
pub unsafe fn send_guard_message(hwnd: isize, text: *const u16) -> i32 {
    if hwnd == 0 || text.is_null() {
        return 0;
    }
    let window = hwnd as usize as HWND;
    let mut guard_pid = 0u32;
    // SAFETY: 窗口句柄来自调用方，输出 PID 可写。
    let _ = unsafe { GetWindowThreadProcessId(window, &mut guard_pid) };
    if guard_pid == 0 {
        logger::debug("发送宿主消息失败：目标窗口没有有效 PID");
        return 0;
    }
    let mut token = [0u8; 32];
    // SAFETY: token 缓冲区长度为 32，满足认证读取函数契约。
    if unsafe { guard_channel::guard_read_auth_token(guard_pid, token.as_mut_ptr()) }
        == 0
    {
        logger::debug(format!("发送宿主消息失败：认证通道不可用：PID={guard_pid}"));
        return 0;
    }
    // SAFETY: 调用方保证 text 为 NUL 结尾宽字符串。
    let text_units = unsafe { from_wide_ptr(text) };
    // SAFETY: 发送方窗口由内部线程创建，调用只读取其句柄。
    let sender = unsafe { ensure_sender_window() };
    if sender == 0 {
        logger::debug("发送宿主消息失败：发送方窗口不可用");
        return 0;
    }
    let payload = wide_payload(&token, &text_units);
    let mut copy_data = COPYDATASTRUCT {
        dwData: COPYDATA_MAGIC,
        cbData: (payload.len() * size_of::<u16>()) as u32,
        lpData: payload.as_ptr() as *mut c_void,
    };
    let mut result = 0usize;
    // SAFETY: copy_data 与 payload 在 SendMessageTimeoutW 期间有效。
    let sent = unsafe {
        SendMessageTimeoutW(
            window,
            WM_COPYDATA,
            sender as usize as WPARAM,
            &mut copy_data as *mut COPYDATASTRUCT as LPARAM,
            SMTO_ABORTIFHUNG,
            1000,
            &mut result,
        )
    };
    if sent == 0 || result == 0 {
        // SAFETY: GetLastError 读取当前线程错误码。
        let error = unsafe { GetLastError() };
        logger::warn(format!(
            "发送防护宿主消息失败：hwnd={hwnd} sent={sent} result={result} error={error}"
        ));
        0
    } else {
        1
    }
}
