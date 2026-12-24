// SPDX-License-Identifier: MIT
//! 无界面宿主：创建隐藏消息窗口、热键线程、通知回调与全局宿主状态。

use crate::app_public::{PART_HOOKER, PART_INI, PART_LOG, PART_MAIN, WorkerCallbacks};
use crate::logger;
use crate::msg_center;
use crate::setting_hlp::SettingHlp;
use crate::string_hlp::{
    from_wide_ptr, to_wide, to_wide_nul, wide_eq_str, wide_starts_with, wide_to_string,
};
use crate::trainer_worker::TrainerWorker;
use parking_lot::Mutex;
use std::ffi::c_void;
use std::mem::size_of;
use std::sync::OnceLock;
use std::sync::atomic::{AtomicBool, AtomicPtr, AtomicU32, AtomicUsize, Ordering};
use windows::Win32::Foundation::{
    CloseHandle, ERROR_ALREADY_EXISTS, GetLastError, HANDLE, HWND, LPARAM, LRESULT,
    WAIT_OBJECT_0, WPARAM,
};
use windows::Win32::System::DataExchange::COPYDATASTRUCT;
use windows::Win32::System::LibraryLoader::{GetModuleFileNameW, GetModuleHandleW};
use windows::Win32::System::Threading::{
    CreateEventW, CreateThread, GetCurrentProcessId, SetEvent, Sleep,
    THREAD_CREATION_FLAGS, WaitForSingleObject,
};
use windows::Win32::UI::Input::KeyboardAndMouse::{
    HOT_KEY_MODIFIERS, RegisterHotKey, UnregisterHotKey,
};
use windows::Win32::UI::WindowsAndMessaging::{
    CreateWindowExW, DefWindowProcW, DispatchMessageW, GetClassNameW, GetMessageW,
    GetWindowTextW, GetWindowThreadProcessId, HWND_MESSAGE, IsWindow, MSG,
    PostMessageW, PostQuitMessage, RegisterClassExW, SMTO_ABORTIFHUNG, SMTO_NORMAL,
    SendMessageTimeoutW, SendMessageW, TranslateMessage, WINDOW_EX_STYLE, WINDOW_STYLE,
    WM_APP, WM_COPYDATA, WM_DISPLAYCHANGE, WM_HOTKEY, WNDCLASSEXW, WS_OVERLAPPED,
};
use windows::core::PCWSTR;

const MAX_PATH: usize = 260;

struct AppState {
    full_path: Vec<u16>,
    full_dir: Vec<u16>,
    part_ini: Vec<u16>,
    part_log: Vec<u16>,
    part_hooker: Vec<u16>,
    hooker_explicit: bool,
    settings: SettingHlp,
}

impl AppState {
    fn new() -> Self {
        let mut module = [0u16; MAX_PATH];
        // SAFETY: module 是栈上 MAX_PATH 长度可写缓冲区，空句柄表示当前模块。
        let length = unsafe { GetModuleFileNameW(None, &mut module) };
        let full_path = if length == 0 {
            logger::error("读取宿主程序路径失败（GetModuleFileNameW 返回 0）");
            Vec::new()
        } else {
            crate::string_hlp::from_wide_buffer(&module[..length as usize])
        };
        // 运行数据统一放在主程序所在目录的 Data 下；未显式初始化数据目录时
        // 也以它为默认值，避免把 INI 或日志写到 EXE 根目录。
        let executable_dir = match full_path.iter().rposition(|&ch| ch == b'\\' as u16)
        {
            Some(index) => full_path[..index].to_vec(),
            None => Vec::new(),
        };
        let full_dir = if executable_dir.is_empty() {
            Vec::new()
        } else {
            join_path(&executable_dir, "Data")
        };
        let mut state = Self {
            full_path,
            full_dir,
            part_ini: Vec::new(),
            part_log: Vec::new(),
            part_hooker: Vec::new(),
            hooker_explicit: false,
            settings: SettingHlp::new(&[]),
        };
        state.refresh_paths();
        state
    }

    fn refresh_paths(&mut self) {
        self.part_ini = join_path(&self.full_dir, "NeoJiYuTrainer.ini");
        self.part_log = join_path(&self.full_dir, "Log\\Host.log");
        // 数据目录可能在设置 hooker 之后再次刷新；显式传入的注入 DLL
        // 路径必须保留，否则宿主会去 Data 目录找不存在的注入组件。
        if !self.hooker_explicit {
            self.part_hooker = join_path(&self.full_dir, "NeoJiYuTrainerHooks.dll");
        }
    }

    fn set_data_dir(&mut self, dir: Option<&[u16]>) {
        if let Some(value) = dir
            && !value.is_empty()
        {
            self.full_dir = value.to_vec();
        }
        self.refresh_paths();
        let log_dir = join_path(&self.full_dir, "Log");
        let mut log_dir_z = log_dir.clone();
        log_dir_z.push(0);
        // SAFETY: 日志目录宽字符串有效。
        let created = unsafe {
            windows::Win32::Storage::FileSystem::CreateDirectoryW(
                PCWSTR(log_dir_z.as_ptr()),
                None,
            )
        };
        if let Err(error) = created {
            let error = crate::sys_hlp::error_code(&error);
            if error != ERROR_ALREADY_EXISTS.0 {
                logger::warn(format!(
                    "创建日志目录失败：目录={} error={error}",
                    wide_to_string(&log_dir)
                ));
            }
        }
        self.settings = SettingHlp::new(&self.part_ini);
        let log_path = self.part_log.clone();
        if logger::set_output_file(&log_path) {
            logger::info(format!("原生日志已启用：{}", wide_to_string(&log_path)));
        } else {
            logger::error(format!("原生日志打开失败：{}", wide_to_string(&log_path)));
        }
    }

    fn set_hooker_path(&mut self, path: Option<&[u16]>) {
        if let Some(value) = path
            && !value.is_empty()
        {
            self.part_hooker = value.to_vec();
            self.hooker_explicit = true;
        }
    }

    fn part_path(&self, part: i32) -> Vec<u16> {
        match part {
            PART_INI => self.part_ini.clone(),
            PART_LOG => self.part_log.clone(),
            PART_HOOKER => self.part_hooker.clone(),
            PART_MAIN => self.full_path.clone(),
            _ => self.full_path.clone(),
        }
    }
}

fn join_path(dir: &[u16], name: &str) -> Vec<u16> {
    let mut path = dir.to_vec();
    if !path.is_empty() && path.last() != Some(&(b'\\' as u16)) {
        path.push(b'\\' as u16);
    }
    path.extend(to_wide(name));
    path
}

fn app_state() -> &'static Mutex<Option<AppState>> {
    static APP: OnceLock<Mutex<Option<AppState>>> = OnceLock::new();
    APP.get_or_init(|| Mutex::new(None))
}

/// 创建宿主全局状态与日志器；重复调用保持已有状态。
pub fn create_host() {
    let mut guard = app_state().lock();
    if guard.is_some() {
        return;
    }
    logger::initialize();
    *guard = Some(AppState::new());
}

/// 销毁宿主全局状态与日志器。
pub fn destroy_host() {
    *app_state().lock() = None;
    HOST_CONTROLLED.store(false, Ordering::SeqCst);
    HOST_PID.store(0, Ordering::SeqCst);
    HOST_PASSWORD.lock().clear();
    logger::shutdown();
    msg_center::cleanup();
}

/// 宿主是否已经创建。
pub fn is_initialized() -> bool {
    app_state().lock().is_some()
}

fn with_app<R>(action: impl FnOnce(&mut AppState) -> R) -> Option<R> {
    app_state().lock().as_mut().map(action)
}

/// 返回当前程序完整路径。
pub fn full_path() -> Vec<u16> {
    with_app(|app| app.full_path.clone()).unwrap_or_default()
}

/// 返回指定部件路径。
pub fn part_path(part: i32) -> Vec<u16> {
    with_app(|app| app.part_path(part)).unwrap_or_default()
}

/// 设置数据目录并刷新配置对象与日志文件。
pub fn set_data_dir_value(dir: Option<&[u16]>) {
    if !is_initialized() {
        create_host();
    }
    let owned = dir.map(|value| value.to_vec());
    with_app(|app| app.set_data_dir(owned.as_deref()));
}

/// 设置注入端 DLL 路径。
pub fn set_hooker_path_value(path: Option<&[u16]>) {
    if !is_initialized() {
        create_host();
    }
    let owned = path.map(|value| value.to_vec());
    with_app(|app| app.set_hooker_path(owned.as_deref()));
}

/// 读取布尔设置。
pub fn get_setting_bool(key: &str, default_value: bool) -> bool {
    with_app(|app| app.settings.get_bool(key, default_value, "JTSettings"))
        .unwrap_or(default_value)
}

/// 读取整数设置。
pub fn get_setting_int(key: &str, default_value: i32) -> i32 {
    with_app(|app| app.settings.get_int(key, default_value, "JTSettings"))
        .unwrap_or(default_value)
}

/// 读取字符串设置。
pub fn get_setting_str(key: &str, default_value: &str, buffer_size: usize) -> Vec<u16> {
    with_app(|app| {
        app.settings
            .get_str(key, default_value, buffer_size, "JTSettings")
    })
    .unwrap_or_default()
}

/// 写入布尔设置。
pub fn set_setting_bool(key: &str, value: bool) -> bool {
    with_app(|app| app.settings.set_bool(key, value, "JTSettings")).unwrap_or(false)
}

/// 写入字符串设置。
pub fn set_setting_str(key: &str, value: &[u16]) -> bool {
    with_app(|app| app.settings.set_str(key, value, "JTSettings")).unwrap_or(false)
}

static HOST_WINDOW: AtomicPtr<c_void> = AtomicPtr::new(std::ptr::null_mut());
static HOST_WORKER: AtomicPtr<TrainerWorker> = AtomicPtr::new(std::ptr::null_mut());
static HOST_PID: AtomicU32 = AtomicU32::new(0);
static HOST_CONTROLLED: AtomicBool = AtomicBool::new(false);
static HOST_PASSWORD: Mutex<Vec<u16>> = Mutex::new(Vec::new());
static HOST_THREAD: AtomicUsize = AtomicUsize::new(0);
static HOST_READY_EVENT: AtomicUsize = AtomicUsize::new(0);
static HOST_NOTIFY_CALLBACK: AtomicPtr<c_void> = AtomicPtr::new(std::ptr::null_mut());
static HOTKEY_WINDOW: AtomicPtr<c_void> = AtomicPtr::new(std::ptr::null_mut());
static HOTKEY_READY_EVENT: AtomicUsize = AtomicUsize::new(0);
static HOTKEY_MASK: AtomicU32 = AtomicU32::new(0);

fn host_window() -> HWND {
    HWND(HOST_WINDOW.load(Ordering::SeqCst))
}

fn worker_ptr() -> *mut TrainerWorker {
    HOST_WORKER.load(Ordering::SeqCst)
}

fn with_worker<R>(default: R, action: impl FnOnce(&TrainerWorker) -> R) -> R {
    let pointer = worker_ptr();
    if pointer.is_null() {
        return default;
    }
    // SAFETY: 宿主线程持有该实例，只有宿主消息线程会执行可变操作。
    let worker = unsafe { &*pointer };
    action(worker)
}

pub fn set_controlled_flag(value: bool) {
    HOST_CONTROLLED.store(value, Ordering::SeqCst);
}

pub fn controlled() -> bool {
    HOST_CONTROLLED.load(Ordering::SeqCst)
}

pub fn host_pid() -> u32 {
    HOST_PID.load(Ordering::SeqCst)
}

pub fn host_password() -> Vec<u16> {
    HOST_PASSWORD.lock().clone()
}

pub fn host_ready() -> bool {
    let window = host_window();
    // SAFETY: IsWindow 接受任意窗口句柄值并返回是否有效，不访问句柄指向的内存。
    !window.is_invalid()
        && unsafe { IsWindow(Some(window)).as_bool() }
        && !worker_ptr().is_null()
}

pub fn host_call(message: u32, wparam: WPARAM, lparam: LPARAM) -> LRESULT {
    let window = host_window();
    // SAFETY: 窗口句柄可能为空或已失效，IsWindow 只判断有效性。
    if window.is_invalid() || !unsafe { IsWindow(Some(window)).as_bool() } {
        return LRESULT(0);
    }
    // SAFETY: 窗口句柄有效，消息在线程间同步投递。
    unsafe { SendMessageW(window, message, Some(wparam), Some(lparam)) }
}

pub fn host_call_custom(offset: u32, wparam: WPARAM, lparam: LPARAM) -> LRESULT {
    host_call(WM_APP + offset, wparam, lparam)
}

pub fn set_notify_callback(callback: *mut c_void) {
    HOST_NOTIFY_CALLBACK.store(callback, Ordering::SeqCst);
}

fn notify_host(text: &[u16]) {
    let callback = HOST_NOTIFY_CALLBACK.load(Ordering::SeqCst);
    if callback.is_null() {
        return;
    }
    let mut buffer = text.to_vec();
    buffer.push(0);
    // SAFETY: 回调指针由 Python 侧按 __stdcall(const wchar_t*) 契约提供，缓冲区有效。
    let function: unsafe extern "system" fn(*const u16) =
        // SAFETY: callback 非空由上方判空保证，签名与回调契约一致。
        unsafe { std::mem::transmute(callback) };
    // SAFETY: 同上。
    unsafe {
        function(buffer.as_ptr());
    }
}

struct HostCallbacks;

impl WorkerCallbacks for HostCallbacks {
    fn main_hwnd(&self) -> HWND {
        host_window()
    }

    fn on_update_student_pid(&self, pid: u32) {
        HOST_PID.store(pid, Ordering::SeqCst);
    }

    fn on_allow_gb_top(&self) {
        set_setting_bool("AllowGbTop", true);
        notify_host(&to_wide("allow_top"));
    }

    fn on_resolve_black_screen(&self) {
        notify_host(&to_wide("black"));
    }

    fn on_simple_message(&self, text: &[u16]) {
        notify_host(text);
    }
}

fn is_known_guard_message(payload: &[u16], expected_pid: u32) -> bool {
    if wide_starts_with(payload, "hkb:") {
        if wide_starts_with(payload, "hkb:wtf:") {
            let value = &payload[8..];
            let text = wide_to_string(value);
            let trimmed = text.trim_start_matches(|ch: char| ch.is_ascii_whitespace());
            if trimmed.is_empty() || !trimmed.chars().all(|ch| ch.is_ascii_digit()) {
                return false;
            }
            return trimmed.parse::<u32>().ok() == Some(expected_pid);
        }
        return true;
    }
    wide_eq_str(payload, "ukt")
        || wide_starts_with(payload, "ukt:")
        || wide_starts_with(payload, "wcd:")
        || wide_starts_with(payload, "vback:")
}

fn is_guard_sender_window(expected_pid: u32, sender: HWND) -> bool {
    // SAFETY: sender 可能为空或已失效，IsWindow 只判断有效性。
    if sender.is_invalid() || !unsafe { IsWindow(Some(sender)).as_bool() } {
        return false;
    }
    let mut owner = 0u32;
    // SAFETY: sender 有效。
    unsafe {
        let _ = GetWindowThreadProcessId(sender, Some(&mut owner));
    }
    // SAFETY: GetCurrentProcessId 无参数，读取当前进程 ID。
    if owner != expected_pid || owner == unsafe { GetCurrentProcessId() } {
        return false;
    }
    let mut class = [0u16; 128];
    let mut title = [0u16; 128];
    // SAFETY: sender 有效，缓冲区大小正确。
    let (class_len, title_len) = unsafe {
        (
            GetClassNameW(sender, &mut class),
            GetWindowTextW(sender, &mut title),
        )
    };
    if class_len == 0 || title_len == 0 {
        return false;
    }
    let class = crate::string_hlp::from_wide_buffer(&class[..class_len as usize]);
    let title = crate::string_hlp::from_wide_buffer(&title[..title_len as usize]);
    let status_window = wide_eq_str(&class, crate::msg_center::GUARD_STATUS_CLASS)
        && wide_eq_str(&title, crate::msg_center::GUARD_STATUS_TITLE);
    let sender_window = wide_eq_str(&class, crate::msg_center::GUARD_SENDER_CLASS)
        && wide_eq_str(&title, crate::msg_center::GUARD_SENDER_TITLE);
    status_window || sender_window
}

unsafe extern "system" fn host_wnd_proc(
    hwnd: HWND,
    message: u32,
    wparam: WPARAM,
    lparam: LPARAM,
) -> LRESULT {
    let worker_pointer = worker_ptr();
    if !worker_pointer.is_null() {
        // SAFETY: 宿主线程持有该实例，直到消息循环结束才销毁。
        let worker = unsafe { &*worker_pointer };
        if worker.is_injecting()
            && (WM_APP + 1..=WM_APP + 20).contains(&message)
            && message != WM_APP + 9
            && message != WM_APP + 13
            && message != WM_APP + 14
        {
            if message == WM_APP + 10 {
                return LRESULT(0);
            }
            if message == WM_APP + 11 {
                // 卸载请求在注入进行中返回 2，调用方稍后重试；直接排队会被
                // 紧随其后的退出消息截断，导致钩子留在目标进程。
                return LRESULT(2);
            }
            // SAFETY: 同一窗口消息参数原样延后投递。
            unsafe {
                let _ = PostMessageW(Some(hwnd), message, wparam, lparam);
            }
            return LRESULT(0);
        }
    }
    match message {
        message if message == WM_APP + 1 => {
            with_worker((), |worker| worker.init());
            LRESULT(1)
        }
        message if message == WM_APP + 2 => {
            with_worker((), |worker| worker.start());
            LRESULT(1)
        }
        message if message == WM_APP + 3 => {
            with_worker((), |worker| worker.stop());
            LRESULT(1)
        }
        message if message == WM_APP + 4 => with_worker(LRESULT(0), |worker| {
            if worker.kill() {
                LRESULT(1)
            } else {
                LRESULT(0)
            }
        }),
        message if message == WM_APP + 5 => with_worker(LRESULT(0), |worker| {
            if worker.rerun() {
                LRESULT(1)
            } else {
                LRESULT(0)
            }
        }),
        message if message == WM_APP + 7 => with_worker(LRESULT(0), |worker| {
            LRESULT(worker.switch_fake_full() as isize)
        }),
        message if message == WM_APP + 9 => {
            let force = wparam.0 != 0;
            if let Some(mut password) =
                with_worker(None, |worker| worker.run_password(force))
            {
                if password.len() > 511 {
                    password.truncate(511);
                }
                *HOST_PASSWORD.lock() = password;
                LRESULT(1)
            } else {
                LRESULT(0)
            }
        }
        message if message == WM_APP + 10 => {
            let pointer = lparam.0 as *const u16;
            if pointer.is_null() {
                return LRESULT(0);
            }
            // SAFETY: 调用方传入以 NUL 结尾的宽字符串指针。
            let path = unsafe { from_wide_ptr(pointer) };
            with_worker(LRESULT(0), |worker| {
                if worker.appoint_student_main_location(&path) {
                    LRESULT(1)
                } else {
                    LRESULT(0)
                }
            })
        }
        message if message == WM_APP + 11 => with_worker(LRESULT(0), |worker| {
            if worker.unload_all_virus() {
                LRESULT(1)
            } else {
                LRESULT(0)
            }
        }),
        message if message == WM_APP + 12 => with_worker(LRESULT(0), |worker| {
            if worker.unload_net_filter_driver() {
                LRESULT(1)
            } else {
                LRESULT(0)
            }
        }),
        message if message == WM_APP + 13 => {
            // SAFETY: 结束当前宿主消息循环。
            unsafe { PostQuitMessage(0) };
            LRESULT(1)
        }
        message if message == WM_APP + 14 => with_worker(LRESULT(0), |worker| {
            if worker.running() {
                LRESULT(1)
            } else {
                LRESULT(0)
            }
        }),
        message if message == WM_APP + 15 => {
            with_worker((), |worker| worker.set_check_interval(lparam.0 as i32));
            LRESULT(1)
        }
        message if message == WM_APP + 17 => {
            with_worker((), |worker| worker.announce_host_paths());
            LRESULT(1)
        }
        message if message == WM_APP + 18 => {
            with_worker((), |worker| worker.attach_injected_student(wparam.0 as u32));
            LRESULT(1)
        }
        message if message == WM_APP + 19 => {
            with_worker((), |worker| worker.detach_injected_student());
            LRESULT(1)
        }
        message if message == WM_APP + 20 => {
            with_worker((), |worker| worker.reload_settings());
            LRESULT(1)
        }
        message if message == WM_APP + 21 => with_worker(LRESULT(0), |worker| {
            if worker.is_injecting() {
                LRESULT(2)
            } else if worker.request_inject() {
                LRESULT(1)
            } else {
                LRESULT(0)
            }
        }),
        message if message == WM_APP + 22 => with_worker(LRESULT(0), |worker| {
            if worker.notify_guard_host_bye() {
                LRESULT(1)
            } else {
                LRESULT(0)
            }
        }),
        message if message == WM_APP + 23 => {
            with_worker((), |worker| worker.shutdown_helper_guards());
            LRESULT(1)
        }
        WM_DISPLAYCHANGE => {
            with_worker((), |worker| worker.update_screen_size());
            LRESULT(0)
        }
        WM_COPYDATA => {
            // SAFETY: lParam 按 WM_COPYDATA 约定指向 COPYDATASTRUCT。
            let data = lparam.0 as *const COPYDATASTRUCT;
            if !data.is_null() {
                // SAFETY: COPYDATASTRUCT 在消息处理期间有效。
                let data = unsafe { &*data };
                let expected_pid =
                    with_worker(0u32, |worker| worker.student_main_pid());
                if data.dwData == crate::msg_center::K_GUARD_COPYDATA_MAGIC
                    && !data.lpData.is_null()
                    && data.cbData as usize >= size_of::<u16>()
                    && data.cbData as usize <= 4096 * size_of::<u16>()
                    && expected_pid > 4
                    && !worker_ptr().is_null()
                {
                    let count = data.cbData as usize / size_of::<u16>();
                    // SAFETY: cbData 限制在 4096 个宽字符内，lpData 在消息处理期间有效。
                    let raw_slice =
                        // SAFETY: data.lpData 非空且 cbData 限制在 4096 个宽字符内，消息处理期间有效。
                        unsafe { std::slice::from_raw_parts(data.lpData as *const u16, count) };
                    let raw = crate::string_hlp::from_wide_buffer(raw_slice);
                    let mut payload = Vec::new();
                    if msg_center::validate_guard_auth_message(
                        expected_pid,
                        &raw,
                        &mut payload,
                    ) {
                        let sender = HWND(wparam.0 as *mut c_void);
                        if is_known_guard_message(&payload, expected_pid)
                            && is_guard_sender_window(expected_pid, sender)
                        {
                            with_worker((), |worker| {
                                worker.handle_message_from_virus(&payload)
                            });
                        }
                    }
                }
            }
            LRESULT(1)
        }
        // SAFETY: 窗口过程收到的消息参数由系统传入，转交默认窗口过程。
        _ => unsafe { DefWindowProcW(hwnd, message, wparam, lparam) },
    }
}

unsafe extern "system" fn host_thread(_param: *mut c_void) -> u32 {
    let class_name = to_wide_nul("NeoJiYuTrainerHostWindow");
    let title = to_wide_nul("NeoJiYuTrainer Main Window");
    // SAFETY: 空模块名返回当前进程模块句柄，API 允许失败返回默认空句柄。
    let instance = unsafe { GetModuleHandleW(PCWSTR::null()) }.unwrap_or_default();
    // SAFETY: WNDCLASSEXW 全零是合法初始值，字段随后逐项填写。
    let mut window_class: WNDCLASSEXW = unsafe { std::mem::zeroed() };
    window_class.cbSize = size_of::<WNDCLASSEXW>() as u32;
    window_class.lpfnWndProc = Some(host_wnd_proc);
    window_class.hInstance = instance.into();
    window_class.lpszClassName = PCWSTR(class_name.as_ptr());
    // SAFETY: 类结构、类名与标题均有效。
    let registered = unsafe { RegisterClassExW(&window_class) };
    if registered == 0 {
        // SAFETY: GetLastError 读取当前线程最后错误码。
        let error = unsafe { GetLastError() }.0;
        logger::error(format!("注册宿主窗口类失败：error={error}"));
    }
    // SAFETY: 类名与标题为有效宽字符串，窗口过程与实例句柄已注册。
    let window = match unsafe {
        CreateWindowExW(
            WINDOW_EX_STYLE(0),
            PCWSTR(class_name.as_ptr()),
            PCWSTR(title.as_ptr()),
            WS_OVERLAPPED,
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
        Ok(window) => window,
        Err(error) => {
            let error = crate::sys_hlp::error_code(&error);
            logger::error(format!("创建宿主窗口失败：error={error}"));
            HWND::default()
        }
    };
    HOST_WINDOW.store(window.0, Ordering::SeqCst);
    let worker = Box::new(TrainerWorker::new(Box::new(HostCallbacks)));
    let worker = Box::into_raw(worker);
    TrainerWorker::install_current(worker);
    HOST_WORKER.store(worker, Ordering::SeqCst);
    let ready_event = HANDLE(HOST_READY_EVENT.load(Ordering::SeqCst) as *mut c_void);
    if !ready_event.is_invalid() {
        // SAFETY: 就绪事件有效。
        unsafe {
            let _ = SetEvent(ready_event);
        }
    }
    // SAFETY: MSG 全零可初始化，由 GetMessageW 写入。
    let mut message: MSG = unsafe { std::mem::zeroed() };
    loop {
        // SAFETY: 标准线程消息循环。
        let result = unsafe { GetMessageW(&mut message, None, 0, 0) };
        if result.0 <= 0 {
            if result.0 < 0 {
                // SAFETY: GetLastError 读取当前线程最后错误码。
                let error = unsafe { GetLastError() }.0;
                logger::error(format!("宿主消息循环 GetMessageW 失败：error={error}"));
            }
            break;
        }
        // SAFETY: message 由 GetMessageW 填充。
        unsafe {
            let _ = TranslateMessage(&message);
            let _ = DispatchMessageW(&message);
        }
    }
    let pointer = HOST_WORKER.swap(std::ptr::null_mut(), Ordering::SeqCst);
    if !pointer.is_null() {
        // SAFETY: Host worker 由 host_thread 通过 Box::into_raw 独占创建。
        unsafe {
            drop(Box::from_raw(pointer));
        }
    }
    HOST_WINDOW.store(std::ptr::null_mut(), Ordering::SeqCst);
    0
}

/// 启动隐藏宿主线程；窗口已存在且有效时直接返回。
pub fn start_host_worker() {
    let window = host_window();
    // SAFETY: IsWindow 接受任意句柄值并返回是否有效。
    if !window.is_invalid() && unsafe { IsWindow(Some(window)).as_bool() } {
        return;
    }
    let thread = HANDLE(HOST_THREAD.load(Ordering::SeqCst) as *mut c_void);
    if !thread.is_invalid()
        // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
        && unsafe { WaitForSingleObject(thread, 0) == WAIT_OBJECT_0 }
    {
        // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
        unsafe {
            let _ = CloseHandle(thread);
        }
        HOST_THREAD.store(0, Ordering::SeqCst);
    }
    // SAFETY: IsWindow 接受任意句柄值并返回是否有效。
    if !window.is_invalid() && !unsafe { IsWindow(Some(window)).as_bool() } {
        HOST_WINDOW.store(std::ptr::null_mut(), Ordering::SeqCst);
        HOST_WORKER.store(std::ptr::null_mut(), Ordering::SeqCst);
    }
    // SAFETY: 创建手动复位事件，名称与继承参数为空。
    let ready = match unsafe { CreateEventW(None, true, false, PCWSTR::null()) } {
        Ok(ready) => ready,
        Err(error) => {
            let error = crate::sys_hlp::error_code(&error);
            logger::error(format!("创建宿主就绪事件失败：error={error}"));
            HANDLE::default()
        }
    };
    HOST_READY_EVENT.store(ready.0 as usize, Ordering::SeqCst);
    // SAFETY: 线程入口与参数有效；句柄在创建后由全局槽保存。
    let thread = unsafe {
        CreateThread(
            None,
            0,
            Some(host_thread),
            None,
            THREAD_CREATION_FLAGS(0),
            None,
        )
    };
    match thread {
        Err(error) => {
            let error = crate::sys_hlp::error_code(&error);
            logger::error(format!("创建宿主线程失败：error={error}"));
        }
        Ok(thread) => {
            if !ready.is_invalid() {
                // SAFETY: ready 为 CreateEventW 返回的事件句柄且非空。
                let waited = unsafe { WaitForSingleObject(ready, 5000) };
                if waited != WAIT_OBJECT_0 {
                    logger::warn("等待宿主窗口就绪超时（5000 毫秒）");
                }
            }
            HOST_THREAD.store(thread.0 as usize, Ordering::SeqCst);
        }
    }
    if !ready.is_invalid() {
        // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
        unsafe {
            let _ = CloseHandle(ready);
        }
    }
    HOST_READY_EVENT.store(0, Ordering::SeqCst);
}

/// 请求宿主卸载当前受控学生端的防护 DLL；宿主正在注入时短暂等待后重试。
pub fn request_unload_virus() -> bool {
    let window = host_window();
    // SAFETY: IsWindow 接受任意句柄值并返回是否有效。
    if window.is_invalid() || !unsafe { IsWindow(Some(window)).as_bool() } {
        return false;
    }
    for _ in 0..650 {
        let mut result = 0usize;
        // SAFETY: 窗口有效，消息参数为空，result 可写。
        let sent = unsafe {
            SendMessageTimeoutW(
                window,
                WM_APP + 11,
                WPARAM(0),
                LPARAM(0),
                SMTO_ABORTIFHUNG | SMTO_NORMAL,
                25000,
                Some(&mut result),
            )
        }
        .0;
        if sent == 0 {
            // SAFETY: 读取窗口是否仍在；销毁说明宿主线程已退出。
            return unsafe { !IsWindow(Some(window)).as_bool() };
        }
        if result == 2 {
            // 注入尚未结束，等消息泵空出后重试，避免先发退出消息丢掉卸载。
            // SAFETY: Sleep 只挂起当前调用线程。
            unsafe {
                Sleep(100);
            }
            continue;
        }
        return result == 1;
    }
    false
}

/// 请求宿主立即注入；正在注入时短暂等待再重试，直到拿到最终结果或超时。
pub fn request_inject_sync() -> bool {
    for _ in 0..300 {
        if !host_ready() {
            return false;
        }
        let result = host_call_custom(21, WPARAM(0), LPARAM(0)).0;
        if result == 2 {
            // SAFETY: Sleep 只挂起当前调用线程。
            unsafe {
                Sleep(100);
            }
            continue;
        }
        return result == 1;
    }
    false
}

/// 停止宿主线程并等待退出，超时保留线程与宿主对象。
pub fn stop_host_worker() -> bool {
    let window = host_window();
    // SAFETY: IsWindow 接受任意句柄值并返回是否有效。
    if !window.is_invalid() && unsafe { IsWindow(Some(window)).as_bool() } {
        let _ = request_unload_virus();
        let mut result = 0usize;
        // SAFETY: 窗口有效，先卸载自保护注入的助手防护，再退出消息循环。
        unsafe {
            let _ = SendMessageTimeoutW(
                window,
                WM_APP + 23,
                WPARAM(0),
                LPARAM(0),
                SMTO_ABORTIFHUNG | SMTO_NORMAL,
                5000,
                Some(&mut result),
            );
        }
        // SAFETY: 窗口有效，退出消息只触发宿主消息循环结束。
        unsafe {
            let _ = SendMessageTimeoutW(
                window,
                WM_APP + 13,
                WPARAM(0),
                LPARAM(0),
                SMTO_ABORTIFHUNG | SMTO_NORMAL,
                5000,
                Some(&mut result),
            );
        }
    }
    let thread = HANDLE(HOST_THREAD.load(Ordering::SeqCst) as *mut c_void);
    if !thread.is_invalid() {
        // SAFETY: thread 为宿主线程句柄且非空。
        let waited = unsafe { WaitForSingleObject(thread, 60000) };
        if waited != WAIT_OBJECT_0 {
            return false;
        }
        // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
        unsafe {
            let _ = CloseHandle(thread);
        }
        HOST_THREAD.store(0, Ordering::SeqCst);
    }
    true
}

unsafe extern "system" fn hotkey_wnd_proc(
    hwnd: HWND,
    message: u32,
    wparam: WPARAM,
    lparam: LPARAM,
) -> LRESULT {
    if message == WM_HOTKEY {
        let bit = 1u32 << ((wparam.0 as i32 & 0x0F) as u32);
        HOTKEY_MASK.fetch_or(bit, Ordering::SeqCst);
        return LRESULT(0);
    }
    if message == WM_APP + 1 {
        let id = wparam.0 as i32;
        let modifiers = (lparam.0 as u32) & 0xFFFF;
        let key = ((lparam.0 as u32) >> 16) & 0xFFFF;
        // SAFETY: hwnd 为热键窗口过程收到的有效窗口句柄。
        return if unsafe {
            RegisterHotKey(Some(hwnd), id, HOT_KEY_MODIFIERS(modifiers), key)
        }
        .is_ok()
        {
            LRESULT(1)
        } else {
            LRESULT(0)
        };
    }
    if message == WM_APP + 2 {
        // SAFETY: hwnd 为热键窗口过程收到的有效窗口句柄。
        return if unsafe { UnregisterHotKey(Some(hwnd), wparam.0 as i32) }.is_ok() {
            LRESULT(1)
        } else {
            LRESULT(0)
        };
    }
    // SAFETY: 热键窗口过程消息参数由系统传入，转交默认处理。
    unsafe { DefWindowProcW(hwnd, message, wparam, lparam) }
}

unsafe extern "system" fn hotkey_thread(_param: *mut c_void) -> u32 {
    let class_name = to_wide_nul("NeoJiYuTrainerHotkeyHost");
    // SAFETY: 空模块名返回当前进程模块句柄，API 允许失败返回默认空句柄。
    let instance = unsafe { GetModuleHandleW(PCWSTR::null()) }.unwrap_or_default();
    // SAFETY: WNDCLASSEXW 全零是合法初始值，字段随后逐项填写。
    let mut window_class: WNDCLASSEXW = unsafe { std::mem::zeroed() };
    window_class.cbSize = size_of::<WNDCLASSEXW>() as u32;
    window_class.lpfnWndProc = Some(hotkey_wnd_proc);
    window_class.hInstance = instance.into();
    window_class.lpszClassName = PCWSTR(class_name.as_ptr());
    // SAFETY: window_class 字段有效，类名字符串在调用期间存活。
    unsafe {
        let _ = RegisterClassExW(&window_class);
    }
    let empty = to_wide_nul("");
    // SAFETY: 类名与空标题为有效宽字符串，窗口过程与实例句柄已注册。
    let window = match unsafe {
        CreateWindowExW(
            WINDOW_EX_STYLE(0),
            PCWSTR(class_name.as_ptr()),
            PCWSTR(empty.as_ptr()),
            WINDOW_STYLE(0),
            0,
            0,
            0,
            0,
            Some(HWND_MESSAGE),
            None,
            Some(instance.into()),
            None,
        )
    } {
        Ok(window) => window,
        Err(error) => {
            let error = crate::sys_hlp::error_code(&error);
            logger::error(format!("创建热键窗口失败：error={error}"));
            // 窗口创建失败时释放就绪事件，下一次注册可以重新创建线程与事件。
            let ready =
                HANDLE(HOTKEY_READY_EVENT.swap(0, Ordering::SeqCst) as *mut c_void);
            if !ready.is_invalid() {
                // SAFETY: 事件句柄由本线程关闭一次。
                unsafe {
                    let _ = CloseHandle(ready);
                }
            }
            return 0;
        }
    };
    HOTKEY_WINDOW.store(window.0, Ordering::SeqCst);
    let ready = HANDLE(HOTKEY_READY_EVENT.load(Ordering::SeqCst) as *mut c_void);
    if !ready.is_invalid() {
        // SAFETY: 事件句柄有效，通知等待方窗口已创建。
        unsafe {
            let _ = SetEvent(ready);
        }
    }
    // SAFETY: MSG 全零可初始化，由 GetMessageW 写入。
    let mut message: MSG = unsafe { std::mem::zeroed() };
    loop {
        // SAFETY: message 可写，窗口句柄为空表示接收本线程消息。
        let result = unsafe { GetMessageW(&mut message, None, 0, 0) };
        if result.0 <= 0 {
            if result.0 < 0 {
                // SAFETY: GetLastError 读取当前线程最后错误码。
                let error = unsafe { GetLastError() }.0;
                logger::error(format!("热键消息循环 GetMessageW 失败：error={error}"));
            }
            break;
        }
        // SAFETY: message 已由 GetMessageW 填充。
        unsafe {
            let _ = TranslateMessage(&message);
            let _ = DispatchMessageW(&message);
        }
    }
    0
}

fn ensure_hotkey_window() -> bool {
    if !HOTKEY_WINDOW.load(Ordering::SeqCst).is_null() {
        return true;
    }
    let ready = HANDLE(HOTKEY_READY_EVENT.load(Ordering::SeqCst) as *mut c_void);
    if ready.is_invalid() {
        // SAFETY: 安全属性与事件名为空，创建手动复位事件。
        let event = match unsafe { CreateEventW(None, true, false, PCWSTR::null()) } {
            Ok(event) => event,
            Err(error) => {
                let error = crate::sys_hlp::error_code(&error);
                logger::error(format!("创建热键就绪事件失败：error={error}"));
                return false;
            }
        };
        HOTKEY_READY_EVENT.store(event.0 as usize, Ordering::SeqCst);
        // SAFETY: 事件句柄有效，线程参数为空。
        let thread = unsafe {
            CreateThread(
                None,
                0,
                Some(hotkey_thread),
                None,
                THREAD_CREATION_FLAGS(0),
                None,
            )
        };
        match thread {
            Err(error) => {
                let error = crate::sys_hlp::error_code(&error);
                logger::error(format!("创建热键窗口线程失败：error={error}"));
                HOTKEY_READY_EVENT.store(0, Ordering::SeqCst);
                // SAFETY: 事件句柄由本函数创建，尚未交给线程。
                unsafe {
                    let _ = CloseHandle(event);
                }
                return false;
            }
            Ok(thread) => {
                // SAFETY: 句柄由对应创建/打开 API 返回且尚未关闭。
                unsafe {
                    let _ = CloseHandle(thread);
                }
            }
        }
    }
    let ready = HANDLE(HOTKEY_READY_EVENT.load(Ordering::SeqCst) as *mut c_void);
    if !ready.is_invalid() {
        // SAFETY: ready 为 CreateEventW 返回的事件句柄且非空。
        unsafe {
            let _ = WaitForSingleObject(ready, 3000);
        }
    }
    !HOTKEY_WINDOW.load(Ordering::SeqCst).is_null()
}

/// 注册全局热键，返回上游消息处理结果。
pub fn hotkey_register(id: i32, modifiers: u32, key: u32) -> i32 {
    if !ensure_hotkey_window() {
        return 0;
    }
    let window = HWND(HOTKEY_WINDOW.load(Ordering::SeqCst));
    let packed = LPARAM(((modifiers & 0xFFFF) | ((key & 0xFFFF) << 16)) as isize);
    // SAFETY: 热键窗口有效。
    unsafe {
        SendMessageW(window, WM_APP + 1, Some(WPARAM(id as usize)), Some(packed)).0
            as i32
    }
}

/// 注销全局热键。
pub fn hotkey_unregister(id: i32) -> i32 {
    let window = HWND(HOTKEY_WINDOW.load(Ordering::SeqCst));
    if window.is_invalid() {
        return 0;
    }
    // SAFETY: 热键窗口有效。
    unsafe {
        SendMessageW(
            window,
            WM_APP + 2,
            Some(WPARAM(id as usize)),
            Some(LPARAM(0)),
        )
        .0 as i32
    }
}

/// 取出并清空已触发的热键位图。
pub fn hotkey_take_mask() -> i32 {
    HOTKEY_MASK.swap(0, Ordering::SeqCst) as i32
}

#[cfg(test)]
mod tests {
    use super::*;

    fn test_state() -> AppState {
        AppState {
            full_path: Vec::new(),
            full_dir: Vec::new(),
            part_ini: Vec::new(),
            part_log: Vec::new(),
            part_hooker: Vec::new(),
            hooker_explicit: false,
            settings: SettingHlp::new(&[]),
        }
    }

    #[test]
    fn refresh_paths_keeps_explicit_hooker() {
        let mut state = test_state();
        state.set_hooker_path(Some(&to_wide("C:\\Bundle\\Native\\GuardX64.dll")));
        state.full_dir = to_wide("C:\\Portable\\Data");
        state.refresh_paths();
        assert_eq!(
            state.part_hooker,
            to_wide("C:\\Bundle\\Native\\GuardX64.dll")
        );
        assert_eq!(
            state.part_ini,
            to_wide("C:\\Portable\\Data\\NeoJiYuTrainer.ini")
        );
        assert_eq!(state.part_log, to_wide("C:\\Portable\\Data\\Log\\Host.log"));
    }

    #[test]
    fn refresh_paths_uses_data_default_without_explicit_hooker() {
        let mut state = test_state();
        state.full_dir = to_wide("C:\\Portable\\Data");
        state.refresh_paths();
        assert_eq!(
            state.part_hooker,
            to_wide("C:\\Portable\\Data\\NeoJiYuTrainerHooks.dll")
        );
    }
}
