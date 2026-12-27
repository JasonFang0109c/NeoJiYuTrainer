// SPDX-License-Identifier: MIT
//! 网络库 JSONL 日志：写入 PID 专属文件，按 5 MiB 轮转并保留五份备份。

use parking_lot::Mutex;
use std::ffi::OsString;
use std::fs::{File, OpenOptions};
use std::io::{self, Write};
use std::os::windows::ffi::OsStringExt;
use std::os::windows::io::AsRawHandle;
use std::path::{Path, PathBuf};
use std::sync::OnceLock;
use std::time::{SystemTime, UNIX_EPOCH};
use windows::Win32::Foundation::HANDLE;
use windows::Win32::Storage::FileSystem::{
    LOCKFILE_EXCLUSIVE_LOCK, LOCKFILE_FAIL_IMMEDIATELY, LockFileEx, UnlockFileEx,
};
use windows::Win32::System::Diagnostics::Debug::OutputDebugStringW;
use windows::Win32::System::IO::OVERLAPPED;
use windows::core::PCWSTR;

const LOG_MAX_BYTES: u64 = 5 * 1024 * 1024;
const LOG_BACKUP_COUNT: usize = 5;
const LOG_MAX_RECORD_BYTES: usize = 64 * 1024;
const LOG_MESSAGE_MAX_BYTES: usize = 10 * 1024;

#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub enum LogLevel {
    Debug,
    Info,
    Warn,
    Error,
}

impl LogLevel {
    fn as_str(self) -> &'static str {
        match self {
            Self::Debug => "DEBUG",
            Self::Info => "INFO",
            Self::Warn => "WARNING",
            Self::Error => "ERROR",
        }
    }
}

struct ProcessLogLock {
    file: File,
    overlapped: OVERLAPPED,
}

// SAFETY: the OVERLAPPED and lock handle move together as one owned value, all access
// is serialized by the global logger mutex, and Windows byte-range locks are process-scoped.
unsafe impl Send for ProcessLogLock {}

impl ProcessLogLock {
    fn acquire(log_path: &Path) -> io::Result<Self> {
        let mut sidecar_name = log_path.as_os_str().to_os_string();
        sidecar_name.push(".lock");
        let sidecar = PathBuf::from(sidecar_name);
        let file = OpenOptions::new()
            .create(true)
            .read(true)
            .write(true)
            .truncate(false)
            .open(&sidecar)?;
        let mut overlapped = OVERLAPPED::default();
        // SAFETY: file remains open for the lock lifetime; the initialized OVERLAPPED
        // identifies byte range [0, 1), matching the Python sidecar contract.
        unsafe {
            LockFileEx(
                HANDLE(file.as_raw_handle() as _),
                LOCKFILE_EXCLUSIVE_LOCK | LOCKFILE_FAIL_IMMEDIATELY,
                Some(0),
                1,
                0,
                &mut overlapped,
            )
        }
        .map_err(|error| {
            io::Error::new(io::ErrorKind::WouldBlock, error.to_string())
        })?;
        Ok(Self { file, overlapped })
    }
}

impl Drop for ProcessLogLock {
    fn drop(&mut self) {
        // SAFETY: this handle owns the lock over the same one-byte range.
        let _ = unsafe {
            UnlockFileEx(
                HANDLE(self.file.as_raw_handle() as _),
                Some(0),
                1,
                0,
                &mut self.overlapped,
            )
        };
    }
}

struct Logger {
    path: Option<PathBuf>,
    file: Option<File>,
    lock: Option<ProcessLogLock>,
    level: LogLevel,
    run_id: String,
    sequence: u64,
}

fn now_parts() -> (String, u128) {
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_nanos();
    let seconds = (nanos / 1_000_000_000) as i64;
    let millis = ((nanos / 1_000_000) % 1000) as u32;
    let days = seconds.div_euclid(86_400);
    let day_seconds = seconds.rem_euclid(86_400);
    let z = days + 719_468;
    let era = if z >= 0 { z } else { z - 146_096 }.div_euclid(146_097);
    let day_of_era = z - era * 146_097;
    let year_of_era = (day_of_era - day_of_era / 1_460 + day_of_era / 36_524
        - day_of_era / 146_096)
        / 365;
    let mut year = year_of_era + era * 400;
    let day_of_year =
        day_of_era - (365 * year_of_era + year_of_era / 4 - year_of_era / 100);
    let month_prime = (5 * day_of_year + 2) / 153;
    let day = day_of_year - (153 * month_prime + 2) / 5 + 1;
    let month = month_prime + if month_prime < 10 { 3 } else { -9 };
    year += i64::from(month <= 2);
    let hour = day_seconds / 3_600;
    let minute = day_seconds % 3_600 / 60;
    let second = day_seconds % 60;
    (
        format!(
            "{year:04}-{month:02}-{day:02}T{hour:02}:{minute:02}:{second:02}.{millis:03}Z"
        ),
        nanos,
    )
}

fn json_string(value: &str) -> String {
    let mut output = String::with_capacity(value.len() + 2);
    output.push('"');
    for character in value.chars() {
        match character {
            '"' => output.push_str("\\\""),
            '\\' => output.push_str("\\\\"),
            '\n' => output.push_str("\\n"),
            '\r' => output.push_str("\\r"),
            '\t' => output.push_str("\\t"),
            '\u{08}' => output.push_str("\\b"),
            '\u{0C}' => output.push_str("\\f"),
            value if value <= '\u{1F}' => {
                output.push_str(&format!("\\u{:04x}", value as u32));
            }
            value => output.push(value),
        }
    }
    output.push('"');
    output
}

fn truncate_message(message: &str) -> String {
    if message.len() <= LOG_MESSAGE_MAX_BYTES {
        return message.to_string();
    }
    const MARKER: &str = "…[truncated]";
    let max_prefix = LOG_MESSAGE_MAX_BYTES - MARKER.len();
    let mut end = 0;
    for (index, character) in message.char_indices() {
        let next = index + character.len_utf8();
        if next > max_prefix {
            break;
        }
        end = next;
    }
    format!("{}{}", &message[..end], MARKER)
}

fn json_record(
    level: LogLevel,
    pid: u32,
    run_id: &str,
    sequence: u64,
    message: &str,
) -> Vec<u8> {
    let (timestamp, _) = now_parts();
    let message = truncate_message(message);
    let text = format!(
        "{{\"v\":1,\"ts\":{},\"level\":{},\"source\":\"net\",\"pid\":{},\"run_id\":{},\"seq\":{},\"message\":{}}}\n",
        json_string(&timestamp),
        json_string(level.as_str()),
        pid,
        json_string(run_id),
        sequence,
        json_string(&message),
    );
    debug_assert!(text.len() <= LOG_MAX_RECORD_BYTES);
    text.into_bytes()
}

pub(crate) fn wide_nul(text: &str) -> Vec<u16> {
    text.encode_utf16().chain(std::iter::once(0)).collect()
}

fn output_debug(message: &str) {
    let wide = wide_nul(message);
    // SAFETY: wide 是 NUL 结尾的宽字符串。
    unsafe {
        OutputDebugStringW(PCWSTR::from_raw(wide.as_ptr()));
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
    path.with_file_name(format!("{stem}-old{index}.jsonl"))
}

impl Logger {
    fn new() -> Self {
        let (_, nanos) = now_parts();
        let pid = std::process::id();
        Self {
            path: None,
            file: None,
            lock: None,
            level: LogLevel::Info,
            run_id: format!("{pid}-{nanos:x}"),
            sequence: 0,
        }
    }

    fn open_append(path: &Path) -> io::Result<File> {
        OpenOptions::new().create(true).append(true).open(path)
    }

    fn reopen(&mut self) {
        let Some(path) = self.path.clone() else {
            return;
        };
        match Self::open_append(&path) {
            Ok(file) => self.file = Some(file),
            Err(error) => {
                output_debug(&format!(
                    "重新打开 Net JSONL 失败：{}：{error}\n",
                    path.display()
                ));
            }
        }
    }

    fn rotate(&mut self) -> bool {
        let Some(path) = self.path.clone() else {
            return false;
        };
        self.file = None;
        let oldest = backup_path(&path, LOG_BACKUP_COUNT);
        if let Err(error) = std::fs::remove_file(&oldest)
            && error.kind() != io::ErrorKind::NotFound
        {
            output_debug(&format!("Net JSONL 删除最旧备份失败：{error}\n"));
            self.reopen();
            return false;
        }
        for index in (1..LOG_BACKUP_COUNT).rev() {
            let previous = backup_path(&path, index);
            if previous.exists()
                && let Err(error) =
                    std::fs::rename(&previous, backup_path(&path, index + 1))
            {
                output_debug(&format!("Net JSONL 移动旧备份失败：{error}\n"));
                self.reopen();
                return false;
            }
        }
        if let Err(error) = std::fs::rename(&path, backup_path(&path, 1)) {
            output_debug(&format!(
                "Net JSONL 轮转失败：{}：{error}\n",
                path.display()
            ));
            self.reopen();
            return false;
        }
        match Self::open_append(&path) {
            Ok(file) => {
                self.file = Some(file);
                true
            }
            Err(error) => {
                output_debug(&format!(
                    "轮转后打开 Net JSONL 失败：{}：{error}\n",
                    path.display()
                ));
                false
            }
        }
    }

    fn write(&mut self, level: LogLevel, message: &str) {
        if level < self.level {
            return;
        }
        self.sequence = self.sequence.saturating_add(1);
        let record = json_record(
            level,
            std::process::id(),
            &self.run_id,
            self.sequence,
            message,
        );
        if self.file.is_none() {
            self.reopen();
        }
        if let Some(file) = self.file.as_mut() {
            let current_size = file.metadata().map(|metadata| metadata.len());
            match current_size {
                Ok(size)
                    if size.saturating_add(record.len() as u64) > LOG_MAX_BYTES =>
                {
                    if !self.rotate() {
                        output_debug(
                            "Net JSONL 轮转失败，已拒绝写入以免超过文件上限\n",
                        );
                        return;
                    }
                }
                Ok(_) => {}
                Err(error) => {
                    output_debug(&format!("Net JSONL 大小检查失败：{error}\n"));
                    return;
                }
            }
            if let Some(file) = self.file.as_mut() {
                if let Err(error) = file.write_all(&record).and_then(|_| file.flush()) {
                    output_debug(&format!("Net JSONL 写入失败：{error}\n"));
                    self.file = None;
                }
            } else {
                output_debug("Net JSONL 轮转失败，已拒绝写入以免超过文件上限\n");
            }
        } else {
            output_debug(&String::from_utf8_lossy(&record));
        }
    }

    fn set_output_file(&mut self, path: &[u16]) -> bool {
        if path.is_empty() {
            return false;
        }
        let target = path_from_wide(path);
        if self.path.as_ref() == Some(&target)
            && self.file.is_some()
            && self.lock.is_some()
        {
            return true;
        }
        self.file = None;
        self.lock = None;
        self.path = None;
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
        match ProcessLogLock::acquire(&target) {
            Ok(lock) => match Self::open_append(&target) {
                Ok(file) => {
                    self.path = Some(target);
                    self.file = Some(file);
                    self.lock = Some(lock);
                    true
                }
                Err(error) => {
                    output_debug(&format!(
                        "打开 Net JSONL 失败：{}：{error}\n",
                        target.display()
                    ));
                    false
                }
            },
            Err(error) => {
                output_debug(&format!(
                    "Net JSONL 文件已被其他写入者锁定：{}：{error}\n",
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

/// 设置日志文件；重复调用更新路径。
pub fn set_output_file(path: &[u16]) -> bool {
    let mut guard = global().lock();
    if guard.is_none() {
        *guard = Some(Logger::new());
    }
    guard
        .as_mut()
        .map(|logger| logger.set_output_file(path))
        .unwrap_or(false)
}

pub fn set_level(level: i32) -> bool {
    let Some(level) = (match level {
        0 => Some(LogLevel::Debug),
        1 => Some(LogLevel::Info),
        2 => Some(LogLevel::Warn),
        3 => Some(LogLevel::Error),
        _ => None,
    }) else {
        return false;
    };
    let mut guard = global().lock();
    if guard.is_none() {
        *guard = Some(Logger::new());
    }
    if let Some(logger) = guard.as_mut() {
        logger.level = level;
        true
    } else {
        false
    }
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

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn json_record_is_single_line_utf8_without_bom() {
        let record = json_record(LogLevel::Warn, 42, "42-abcd", 7, "中文\n\"引号\"");
        let text = std::str::from_utf8(&record).unwrap();
        assert!(text.ends_with("}\n"));
        assert_eq!(text.lines().count(), 1);
        assert!(!text.starts_with('\u{feff}'));
        assert!(text.contains("\\n"));
        assert!(text.contains("\\\"引号\\\""));
        assert!(text.contains("\"source\":\"net\""));
    }

    #[test]
    fn long_message_is_safely_truncated_under_record_limit() {
        let record =
            json_record(LogLevel::Error, 42, "42-abcd", 8, &"\0".repeat(20_000));
        assert!(record.len() <= LOG_MAX_RECORD_BYTES);
        assert!(
            std::str::from_utf8(&record)
                .unwrap()
                .contains("…[truncated]")
        );
    }

    #[test]
    fn timestamp_is_rfc3339_utc_milliseconds() {
        let (stamp, _) = now_parts();
        assert!(stamp.ends_with('Z'));
        assert_eq!(stamp.len(), 24);
        assert_eq!(&stamp[10..11], "T");
    }
}
