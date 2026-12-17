//! 宿主日志：保持上游的等级、时间前缀与追加写文件格式。

use crate::string_hlp::to_wide_nul;
use parking_lot::Mutex;
use std::fs::{File, OpenOptions};
use std::io::Write;
use std::os::windows::ffi::OsStringExt;
use std::panic::Location;
use std::path::PathBuf;
use std::sync::OnceLock;
use windows_sys::Win32::Foundation::SYSTEMTIME;
use windows_sys::Win32::System::Diagnostics::Debug::OutputDebugStringW;
use windows_sys::Win32::System::SystemInformation::GetLocalTime;

/// 日志等级顺序沿用上游：Text 最低，Error 最高。
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub enum LogLevel {
    Text,
    Info,
    Warn,
    Error,
}

impl LogLevel {
    fn marker(self) -> char {
        match self {
            Self::Text => 'T',
            Self::Info => 'I',
            Self::Warn => 'W',
            Self::Error => 'E',
        }
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Output {
    Console,
    File,
}

struct Logger {
    level: LogLevel,
    output: Output,
    path: Vec<u16>,
    file: Option<File>,
}

impl Logger {
    fn new() -> Self {
        Self {
            level: LogLevel::Info,
            output: Output::Console,
            path: Vec::new(),
            file: None,
        }
    }

    fn write(&mut self, level: LogLevel, message: &str) {
        if level < self.level {
            return;
        }
        // SAFETY: 时间/系统信息结构体为栈上有效可写局部变量。
        let mut time: SYSTEMTIME = unsafe { std::mem::zeroed() };
        // SAFETY: time 是有效的 SYSTEMTIME 输出缓冲区。
        unsafe {
            GetLocalTime(&mut time);
        }
        let line = format!(
            "[{:02}:{:02}:{:02}] [{}] {}\n",
            time.wHour,
            time.wMinute,
            time.wSecond,
            level.marker(),
            message
        );
        match self.output {
            Output::Console => {
                let wide = to_wide_nul(&line);
                // SAFETY: wide 是 NUL 结尾的宽字符串。
                unsafe {
                    OutputDebugStringW(wide.as_ptr());
                }
            }
            Output::File => {
                if let Some(file) = self.file.as_mut() {
                    let _ = file.write_all(line.as_bytes());
                    let _ = file.flush();
                }
            }
        }
    }

    fn set_output_file(&mut self, path: &[u16]) {
        self.output = Output::File;
        if self.path.as_slice() == path {
            return;
        }
        self.file = None;
        self.path.clear();
        if path.is_empty() {
            return;
        }
        let file_path = PathBuf::from(std::ffi::OsString::from_wide(path));
        let is_new = !file_path.exists();
        match OpenOptions::new()
            .create(true)
            .append(true)
            .open(&file_path)
        {
            Ok(mut file) => {
                // 上游以 `ccs=UTF-8` 追加写，新建文件会带 UTF-8 BOM。
                if is_new {
                    let _ = file.write_all(b"\xEF\xBB\xBF");
                    let _ = file.flush();
                }
                self.file = Some(file);
                self.path = path.to_vec();
            }
            Err(_) => {
                self.path.clear();
            }
        }
    }
}

fn global() -> &'static Mutex<Option<Logger>> {
    static LOGGER: OnceLock<Mutex<Option<Logger>>> = OnceLock::new();
    LOGGER.get_or_init(|| Mutex::new(None))
}

/// 创建宿主日志器并开启全部等级，对应上游创建 `LoggerInternal` 后的设置。
pub fn initialize() {
    let mut guard = global().lock();
    let mut logger = Logger::new();
    logger.level = LogLevel::Text;
    *guard = Some(logger);
}

/// 关闭并释放宿主日志器，写入句柄随文件对象关闭。
pub fn shutdown() {
    *global().lock() = None;
}

/// 切换日志输出到追加写文件；同一路径重复调用不重新打开。
pub fn set_output_file(path: &[u16]) {
    if let Some(logger) = global().lock().as_mut() {
        logger.set_output_file(path);
    }
}

/// 按指定等级写入一条日志。
pub fn log(level: LogLevel, message: &str) {
    if let Some(logger) = global().lock().as_mut() {
        logger.write(level, message);
    }
}

#[track_caller]
fn log_with_location(level: LogLevel, message: &str) {
    let location = Location::caller();
    let text = format!(
        "{}\n[In] {} ({})",
        message,
        location.file(),
        location.line()
    );
    log(level, &text);
}

/// 写入 Text 级普通日志。
pub fn text(message: impl AsRef<str>) {
    log(LogLevel::Text, message.as_ref());
}

/// 写入 Info 日志。
pub fn info(message: impl AsRef<str>) {
    log(LogLevel::Info, message.as_ref());
}

/// 写入 Warn 日志。
pub fn warn(message: impl AsRef<str>) {
    log(LogLevel::Warn, message.as_ref());
}

/// 写入 Error 日志。
pub fn error(message: impl AsRef<str>) {
    log(LogLevel::Error, message.as_ref());
}

/// 写入带源码位置后缀的 Warn 日志。
#[track_caller]
pub fn warn2(message: impl AsRef<str>) {
    log_with_location(LogLevel::Warn, message.as_ref());
}

/// 写入带源码位置后缀的 Error 日志。
#[track_caller]
pub fn error2(message: impl AsRef<str>) {
    log_with_location(LogLevel::Error, message.as_ref());
}
