// SPDX-License-Identifier: MIT
//! 宿主日志：分级写入 OutputDebugStringW 或 `Log\Host.log`，文件按 5 MB 轮转。

use crate::string_hlp::to_wide_nul;
use parking_lot::Mutex;
use std::ffi::OsString;
use std::fs::{File, OpenOptions};
use std::io::{self, Write};
use std::os::windows::ffi::OsStringExt;
use std::panic::Location;
use std::path::{Path, PathBuf};
use std::sync::OnceLock;
use windows_sys::Win32::Foundation::SYSTEMTIME;
use windows_sys::Win32::System::Diagnostics::Debug::OutputDebugStringW;
use windows_sys::Win32::System::SystemInformation::GetLocalTime;

/// 单个日志文件上限与保留的旧备份数量，与 Python 侧 Rotation.py 保持一致。
const LOG_MAX_BYTES: u64 = 5 * 1024 * 1024;
const LOG_BACKUP_COUNT: usize = 5;

/// 日志等级顺序沿用上游：Text 作为 Debug 最低，Error 最高。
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
            Self::Text => 'D',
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

fn output_debug(message: &str) {
    let wide = to_wide_nul(message);
    // SAFETY: wide 是 NUL 结尾的宽字符串。
    unsafe {
        OutputDebugStringW(wide.as_ptr());
    }
}

fn path_from_wide(path: &[u16]) -> PathBuf {
    PathBuf::from(OsString::from_wide(path))
}

fn backup_path(path: &Path, index: usize) -> PathBuf {
    let stem = path
        .file_stem()
        .map(|value| value.to_string_lossy().into_owned())
        .unwrap_or_else(|| "Host".to_string());
    path.with_file_name(format!("{stem}-old{index}.log"))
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
        // SAFETY: SYSTEMTIME 全零是合法初始值，GetLocalTime 随后覆盖。
        let mut time: SYSTEMTIME = unsafe { std::mem::zeroed() };
        // SAFETY: time 是有效的 SYSTEMTIME 输出缓冲区。
        unsafe {
            GetLocalTime(&mut time);
        }
        let line = format!(
            "[{:04}-{:02}-{:02} {:02}:{:02}:{:02}.{:03}] [{}] {}\n",
            time.wYear,
            time.wMonth,
            time.wDay,
            time.wHour,
            time.wMinute,
            time.wSecond,
            time.wMilliseconds,
            level.marker(),
            message
        );
        match self.output {
            Output::Console => output_debug(&line),
            Output::File => {
                if self.file.is_none() {
                    self.reopen();
                }
                let need_rotate = self
                    .file
                    .as_ref()
                    .and_then(|file| file.metadata().ok())
                    .map(|meta| meta.len() >= LOG_MAX_BYTES)
                    .unwrap_or(false);
                if need_rotate {
                    self.rotate();
                }
                if let Some(file) = self.file.as_mut() {
                    if let Err(error) =
                        file.write_all(line.as_bytes()).and_then(|_| file.flush())
                    {
                        output_debug(&format!("Host.log 写入失败：{error}\n"));
                    }
                } else {
                    output_debug(&format!("Host.log 不可写：{}\n", message));
                }
            }
        }
    }

    fn open_append(path: &Path, write_bom: bool) -> io::Result<File> {
        let is_new = !path.exists();
        let mut file = OpenOptions::new().create(true).append(true).open(path)?;
        if write_bom && is_new {
            file.write_all(b"\xEF\xBB\xBF")?;
            file.flush()?;
        }
        Ok(file)
    }

    fn reopen(&mut self) {
        if self.path.is_empty() {
            return;
        }
        let path = path_from_wide(&self.path);
        match Self::open_append(&path, false) {
            Ok(file) => self.file = Some(file),
            Err(error) => {
                output_debug(&format!(
                    "重新打开 Host.log 失败：{}：{error}\n",
                    path.display()
                ));
            }
        }
    }

    fn rotate(&mut self) {
        let path = path_from_wide(&self.path);
        self.file = None;
        let oldest = backup_path(&path, LOG_BACKUP_COUNT);
        let _ = std::fs::remove_file(&oldest);
        for index in (1..LOG_BACKUP_COUNT).rev() {
            let previous = backup_path(&path, index);
            if previous.exists() {
                let _ = std::fs::rename(&previous, backup_path(&path, index + 1));
            }
        }
        if let Err(error) = std::fs::rename(&path, backup_path(&path, 1)) {
            output_debug(&format!("Host.log 轮转失败：{}：{error}\n", path.display()));
        }
        match Self::open_append(&path, true) {
            Ok(file) => self.file = Some(file),
            Err(error) => {
                output_debug(&format!(
                    "轮转后打开 Host.log 失败：{}：{error}\n",
                    path.display()
                ));
            }
        }
    }

    /// 切换日志输出到追加写文件；同一路径重复调用不重新打开。
    fn set_output_file(&mut self, path: &[u16]) -> bool {
        if path.is_empty() {
            return false;
        }
        if self.output == Output::File
            && self.path.as_slice() == path
            && self.file.is_some()
        {
            return true;
        }
        let restored = path_from_wide(path);
        self.file = None;
        self.path.clear();
        let Some(parent) = restored.parent() else {
            self.output = Output::Console;
            output_debug(&format!(
                "Host.log 路径没有父目录：{}\n",
                restored.display()
            ));
            return false;
        };
        if let Err(error) = std::fs::create_dir_all(parent) {
            self.output = Output::Console;
            output_debug(&format!(
                "创建 Host.log 目录失败：{}：{error}\n",
                parent.display()
            ));
            return false;
        }
        match Self::open_append(&restored, true) {
            Ok(file) => {
                self.output = Output::File;
                self.path = path.to_vec();
                self.file = Some(file);
                true
            }
            Err(error) => {
                self.output = Output::Console;
                output_debug(&format!(
                    "打开 Host.log 失败：{}：{error}\n",
                    restored.display()
                ));
                false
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
pub fn set_output_file(path: &[u16]) -> bool {
    global()
        .lock()
        .as_mut()
        .map(|logger| logger.set_output_file(path))
        .unwrap_or(false)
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
    let text = format!("{message} ({}:{})", location.file(), location.line());
    log(level, &text);
}

/// 写入 Debug 级详细日志（沿用上游 Text 级）。
pub fn text(message: impl AsRef<str>) {
    log(LogLevel::Text, message.as_ref());
}

/// 写入 Debug 级详细日志的别名，语义对应 Debug。
pub fn debug(message: impl AsRef<str>) {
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

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn backup_paths_follow_rotation_name() {
        let path = Path::new("C:/data/Log/Host.log");
        assert_eq!(
            backup_path(path, 1),
            PathBuf::from("C:/data/Log/Host-old1.log")
        );
        assert_eq!(
            backup_path(path, 5),
            PathBuf::from("C:/data/Log/Host-old5.log")
        );
    }

    #[test]
    fn backup_buffer_has_one_entry_per_level() {
        let markers: Vec<char> = [
            LogLevel::Text,
            LogLevel::Info,
            LogLevel::Warn,
            LogLevel::Error,
        ]
        .into_iter()
        .map(LogLevel::marker)
        .collect();
        assert_eq!(markers, vec!['D', 'I', 'W', 'E']);
    }
}
