// SPDX-License-Identifier: MIT
//! 防护状态窗口查找、发送方隐藏窗口与带认证令牌的 WM_COPYDATA 消息。

use crate::guard_channel;
use crate::logger;
use crate::string_hlp::{from_wide_ptr, to_wide_nul};
use parking_lot::Mutex;
use std::ffi::c_void;
use std::mem::size_of;
use std::sync::atomic::{AtomicBool, AtomicIsize, Ordering};
use std::time::{Duration, Instant};
use windows::Win32::Foundation::{GetLastError, HWND, LPARAM, LRESULT, WPARAM};
use windows::Win32::System::DataExchange::COPYDATASTRUCT;
use windows::Win32::System::LibraryLoader::GetModuleHandleW;
use windows::Win32::System::Threading::Sleep;
use windows::Win32::UI::WindowsAndMessaging::{
    CreateWindowExW, DefWindowProcW, DispatchMessageW, FindWindowW, GetMessageW,
    GetWindowThreadProcessId, MSG, RegisterClassExW, SMTO_ABORTIFHUNG,
    SendMessageTimeoutW, TranslateMessage, WINDOW_EX_STYLE, WM_COPYDATA, WNDCLASSEXW,
    WS_POPUP,
};
use windows::core::PCWSTR;

const PYTHON_SENDER_CLASS: &str = "NeoJiYuTrainerPythonSender";
const PYTHON_SENDER_TITLE: &str = "NeoJiYuTrainer Python Sender";
const ERROR_CLASS_ALREADY_EXISTS: u32 = 1410;

static SENDER_HWND: AtomicIsize = AtomicIsize::new(0);
static SENDER_LOCK: Mutex<()> = Mutex::new(());
static SENDER_STARTED: AtomicBool = AtomicBool::new(false);

unsafe extern "system" fn sender_window_proc(
    hwnd: HWND,
    message: u32,
    wparam: WPARAM,
    lparam: LPARAM,
) -> LRESULT {
    // SAFETY: 窗口过程参数由系统传入，交给默认处理。
    unsafe { DefWindowProcW(hwnd, message, wparam, lparam) }
}

fn run_sender_window() -> Result<HWND, u32> {
    let class_name = to_wide_nul(PYTHON_SENDER_CLASS);
    let window_title = to_wide_nul(PYTHON_SENDER_TITLE);
    // SAFETY: 空模块名返回当前进程模块句柄，失败时返回默认空句柄。
    let instance = unsafe { GetModuleHandleW(PCWSTR::null()) }.unwrap_or_default();
    // SAFETY: WNDCLASSEXW 全零是合法初始值，随后填写需要的字段。
    let mut window_class: WNDCLASSEXW = unsafe { std::mem::zeroed() };
    window_class.cbSize = size_of::<WNDCLASSEXW>() as u32;
    window_class.lpfnWndProc = Some(sender_window_proc);
    window_class.hInstance = instance.into();
    window_class.lpszClassName = PCWSTR(class_name.as_ptr());
    // SAFETY: 窗口类结构有效，类名字符串在调用期间有效。
    let atom = unsafe { RegisterClassExW(&window_class) };
    if atom == 0 {
        // SAFETY: GetLastError 读取当前线程错误码。
        let error = unsafe { GetLastError() }.0;
        if error != ERROR_CLASS_ALREADY_EXISTS {
            return Err(error);
        }
    }
    // SAFETY: 类已注册，标题与类名有效，句柄参数为空。
    let hwnd = match unsafe {
        CreateWindowExW(
            WINDOW_EX_STYLE(0),
            PCWSTR(class_name.as_ptr()),
            PCWSTR(window_title.as_ptr()),
            WS_POPUP,
            0,
            0,
            0,
            0,
            None,
            None,
            Some(instance.into()),
            None,
        )
    } {
        Ok(hwnd) => hwnd,
        Err(error) => return Err(crate::sys_hlp::error_code(&error)),
    };
    SENDER_HWND.store(hwnd.0 as usize as isize, Ordering::SeqCst);
    // SAFETY: MSG 全零是合法初始值，GetMessageW 会填充它。
    let mut message: MSG = unsafe { std::mem::zeroed() };
    // SAFETY: 消息循环只读取本线程队列，窗口句柄有效。
    while unsafe { GetMessageW(&mut message, None, 0, 0) }.0 > 0 {
        // SAFETY: message 有效。
        unsafe {
            let _ = TranslateMessage(&message);
            let _ = DispatchMessageW(&message);
        }
    }
    Ok(hwnd)
}

/// 确保发送方隐藏窗口已创建，返回窗口句柄或 0。
///
/// 内部在独立线程维护消息循环。
pub fn ensure_sender_window() -> isize {
    let existing = SENDER_HWND.load(Ordering::SeqCst);
    if existing != 0 {
        return existing;
    }
    let ctor_guard = SENDER_LOCK.lock();
    let existing = SENDER_HWND.load(Ordering::SeqCst);
    if existing != 0 {
        return existing;
    }
    if !SENDER_STARTED.swap(true, Ordering::SeqCst) {
        let spawn = std::thread::Builder::new()
            .name("NeoJiYuTrainerGuardSender".to_owned())
            .spawn(|| {
                if let Err(error) = run_sender_window() {
                    logger::debug(format!("创建防护发送方窗口失败：error={error}"));
                }
                // 线程退出后清掉句柄与启动标记，下次调用可以重新尝试创建。
                SENDER_HWND.store(0, Ordering::SeqCst);
                SENDER_STARTED.store(false, Ordering::SeqCst);
            });
        if let Err(error) = spawn {
            logger::debug(format!("启动防护发送者线程失败：{error}"));
            SENDER_STARTED.store(false, Ordering::SeqCst);
        }
    }
    drop(ctor_guard);
    let deadline = Instant::now() + Duration::from_secs(5);
    while Instant::now() < deadline {
        let handle = SENDER_HWND.load(Ordering::SeqCst);
        if handle != 0 {
            return handle;
        }
        if !SENDER_STARTED.load(Ordering::SeqCst) {
            break;
        }
        // SAFETY: Sleep 只挂起当前线程。
        unsafe {
            Sleep(10);
        }
    }
    SENDER_HWND.load(Ordering::SeqCst)
}

/// 查找注入端状态窗口，最多等待 `timeout_ms` 毫秒。
pub fn find_guard_window(timeout_ms: u32) -> isize {
    let class_name = to_wide_nul(crate::msg_center::GUARD_STATUS_CLASS);
    let window_title = to_wide_nul(crate::msg_center::GUARD_STATUS_TITLE);
    let deadline = Instant::now() + Duration::from_millis(u64::from(timeout_ms));
    loop {
        // SAFETY: 类名与标题为有效 NUL 结尾宽字符串。
        let hwnd = unsafe {
            FindWindowW(PCWSTR(class_name.as_ptr()), PCWSTR(window_title.as_ptr()))
        };
        if let Ok(hwnd) = hwnd {
            return hwnd.0 as usize as isize;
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

/// 向注入端状态窗口发送带令牌前缀的 `WM_COPYDATA` 消息。
///
/// # Safety
/// `text` 必须是 NUL 结尾宽字符串指针；`hwnd` 为窗口句柄值。
pub unsafe fn send_guard_message(hwnd: isize, text: *const u16) -> i32 {
    if hwnd == 0 || text.is_null() {
        return 0;
    }
    let window = HWND(hwnd as usize as *mut c_void);
    let mut guard_pid = 0u32;
    // SAFETY: 窗口句柄来自调用方，输出 PID 可写。
    let _ = unsafe { GetWindowThreadProcessId(window, Some(&mut guard_pid)) };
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
    let sender = ensure_sender_window();
    if sender == 0 {
        logger::debug("发送宿主消息失败：发送方窗口不可用");
        return 0;
    }
    let payload = crate::msg_center::build_auth_payload(&token, &text_units);
    let mut copy_data = COPYDATASTRUCT {
        dwData: crate::msg_center::K_GUARD_COPYDATA_MAGIC,
        cbData: (payload.len() * size_of::<u16>()) as u32,
        lpData: payload.as_ptr() as *mut c_void,
    };
    let mut result = 0usize;
    // SAFETY: copy_data 与 payload 在 SendMessageTimeoutW 期间有效。
    let sent = unsafe {
        SendMessageTimeoutW(
            window,
            WM_COPYDATA,
            WPARAM(sender as usize),
            LPARAM(&mut copy_data as *mut COPYDATASTRUCT as isize),
            SMTO_ABORTIFHUNG,
            1000,
            Some(&mut result),
        )
    }
    .0;
    if sent == 0 || result == 0 {
        // SAFETY: GetLastError 读取当前线程错误码。
        let error = unsafe { GetLastError() }.0;
        logger::warn(format!(
            "发送防护宿主消息失败：hwnd={hwnd} sent={sent} result={result} error={error}"
        ));
        0
    } else {
        1
    }
}
