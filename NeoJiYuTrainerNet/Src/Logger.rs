// SPDX-License-Identifier: MIT
//! 网络库文件日志：写入 `Log\Net.log`，按 5 MB 轮转并保留五份备份。

use parking_lot::Mutex;
use std::ffi::OsString;
use std::fs::{File, OpenOptions};
use std::io::{self, Write};
use std::os::windows::ffi::OsStringExt;
use std::path::{Path, PathBuf};
use std::sync::OnceLock;
use windows_sys::Win32::Foundation::SYSTEMTIME;
use windows_sys::Win32::System::Diagnostics::Debug::OutputDebugStringW;
use windows_sys::Win32::System::SystemInformation::GetLocalTime;

const LOG_MAX_BYTES: u64 = 5 * 1024 * 1024;
const LOG_BACKUP_COUNT: usize = 5;

#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub enum LogLevel {
    Debug,
    Info,
    Warn,
    Error,
}

impl LogLevel {
    fn marker(self) -> char {
        match self {
            Self::Debug => 'D',
            Self::Info => 'I',
            Self::Warn => 'W',
            Self::Error => 'E',
        }
    }
}

struct Logger {
    level: LogLevel,
    path: Vec<u16>,
    file: Option<File>,
}

fn wide_nul(text: &str) -> Vec<u16> {
    text.encode_utf16().chain(std::iter::once(0)).collect()
}

fn output_debug(message: &str) {
    let wide = wide_nul(message);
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
        .unwrap_or_else(|| "Net".to_string());
    path.with_file_name(format!("{stem}-old{index}.log"))
}

impl Logger {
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
                    "重新打开 Net.log 失败：{}：{error}\n",
                    path.display()
                ));
            }
        }
    }

    fn rotate(&mut self) {
        let path = path_from_wide(&self.path);
        self.file = None;
        let _ = std::fs::remove_file(backup_path(&path, LOG_BACKUP_COUNT));
        for index in (1..LOG_BACKUP_COUNT).rev() {
            let previous = backup_path(&path, index);
            if previous.exists() {
                let _ = std::fs::rename(&previous, backup_path(&path, index + 1));
            }
        }
        if let Err(error) = std::fs::rename(&path, backup_path(&path, 1)) {
            output_debug(&format!("Net.log 轮转失败：{}：{error}\n", path.display()));
        }
        match Self::open_append(&path, true) {
            Ok(file) => self.file = Some(file),
            Err(error) => output_debug(&format!(
                "轮转后打开 Net.log 失败：{}：{error}\n",
                path.display()
            )),
        }
    }

    fn write(&mut self, level: LogLevel, message: &str) {
        if level < self.level {
            return;
        }
        // SAFETY: time 为栈上有效可写局部变量。
        let mut time: SYSTEMTIME = unsafe { std::mem::zeroed() };
        // SAFETY: GetLocalTime 写入有效的 SYSTEMTIME。
        unsafe {
            GetLocalTime(&mut time);
        }
        let line = format!(
            "[{:04}-{:02}-{:02} {:02}:{:02}:{:02}.{:03}] [{}] [{}] {}\n",
            time.wYear,
            time.wMonth,
            time.wDay,
            time.wHour,
            time.wMinute,
            time.wSecond,
            time.wMilliseconds,
            std::process::id(),
            level.marker(),
            message
        );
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
                output_debug(&format!("Net.log 写入失败：{error}\n"));
            }
        } else {
            output_debug(&line);
        }
    }

    fn set_output_file(&mut self, path: &[u16]) -> bool {
        if path.is_empty() {
            return false;
        }
        if self.path.as_slice() == path && self.file.is_some() {
            return true;
        }
        let target = path_from_wide(path);
        self.file = None;
        self.path.clear();
        let Some(parent) = target.parent() else {
            return false;
        };
        if let Err(error) = std::fs::create_dir_all(parent) {
            output_debug(&format!(
                "创建 Net.log 目录失败：{}：{error}\n",
                parent.display()
            ));
            return false;
        }
        match Self::open_append(&target, true) {
            Ok(file) => {
                self.path = path.to_vec();
                self.file = Some(file);
                true
            }
            Err(error) => {
                output_debug(&format!(
                    "打开 Net.log 失败：{}：{error}\n",
                    target.display()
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

/// 设置日志文件并开启调试等级；重复调用更新路径。
pub fn set_output_file(path: &[u16]) -> bool {
    let mut guard = global().lock();
    if guard.is_none() {
        *guard = Some(Logger {
            level: LogLevel::Debug,
            path: Vec::new(),
            file: None,
        });
    }
    guard
        .as_mut()
        .map(|logger| logger.set_output_file(path))
        .unwrap_or(false)
}

pub fn log(level: LogLevel, message: &str) {
    if let Some(logger) = global().lock().as_mut() {
        logger.write(level, message);
    }
}

pub fn debug(message: impl AsRef<str>) {
    log(LogLevel::Debug, message.as_ref());
}

pub fn info(message: impl AsRef<str>) {
    log(LogLevel::Info, message.as_ref());
}

pub fn warn(message: impl AsRef<str>) {
    log(LogLevel::Warn, message.as_ref());
}

pub fn error(message: impl AsRef<str>) {
    log(LogLevel::Error, message.as_ref());
}
