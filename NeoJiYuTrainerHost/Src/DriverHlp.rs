// SPDX-License-Identifier: MIT
//! 驱动服务、注册表与设备句柄：服务管理改走 SCM API，IOCTL 统一在 Rust 侧持有句柄。

use crate::logger;
use crate::string_hlp::{from_wide_ptr, to_wide_nul};
use crate::sys_hlp::convert_error_code_to_string;
use crate::system_hlp::{write_wide_text, write_wide_units};
use std::ffi::c_void;
use std::mem::zeroed;
use windows_sys::Win32::Foundation::{
    CloseHandle, ERROR_FILE_NOT_FOUND, ERROR_INVALID_PARAMETER, ERROR_PATH_NOT_FOUND,
    GetLastError, HANDLE,
};
use windows_sys::Win32::Security::SECURITY_ATTRIBUTES;
use windows_sys::Win32::Storage::FileSystem::{
    CreateFileW, DELETE, FILE_SHARE_READ, FILE_SHARE_WRITE, OPEN_EXISTING,
};
use windows_sys::Win32::System::IO::DeviceIoControl;
use windows_sys::Win32::System::Registry::{
    HKEY, KEY_ALL_ACCESS, KEY_READ, KEY_WOW64_64KEY, REG_SZ, RegCloseKey,
    RegDeleteKeyExW, RegDeleteTreeW, RegOpenKeyExW, RegQueryValueExW,
};
use windows_sys::Win32::System::Services::{
    CloseServiceHandle, ControlService, CreateServiceW, DeleteService, OpenSCManagerW,
    OpenServiceW, QueryServiceStatus, SC_MANAGER_CONNECT, SC_MANAGER_CREATE_SERVICE,
    SERVICE_CONTROL_STOP, SERVICE_DEMAND_START, SERVICE_ERROR_NORMAL,
    SERVICE_KERNEL_DRIVER, SERVICE_QUERY_STATUS, SERVICE_RUNNING, SERVICE_START,
    SERVICE_STATUS, SERVICE_STOP, SERVICE_STOPPED, StartServiceW,
};

const KEY_WOW64_64KEY_U32: u32 = KEY_WOW64_64KEY;
const KEY_READ_U32: u32 = KEY_READ;
const GENERIC_READ_WRITE: u32 = 0x8000_0000 | 0x4000_0000;
const FILE_SHARE_BOTH: u32 = FILE_SHARE_READ | FILE_SHARE_WRITE;
const DEVICE_PATH: &str = "\\\\.\\JiyuGuard";

fn read_wide(ptr: *const u16) -> String {
    // SAFETY: 调用方按 C ABI 契约传入 NUL 结尾宽字符串或空指针。
    let units = unsafe { from_wide_ptr(ptr) };
    String::from_utf16_lossy(&units)
}

fn write_message(out: *mut u16, capacity: i32, text: &str) {
    // SAFETY: 调用方提供输出缓冲区，辅助函数判空与截断。
    unsafe {
        write_wide_text(out, capacity, text);
    }
}

fn service_error_text(code: u32) -> String {
    convert_error_code_to_string(code)
}

fn sc_failure(action: &str, code: u32) -> String {
    format!("[SC] {action} FAILED {code}: {}", service_error_text(code))
}

fn sc_success(action: &str) -> String {
    format!("[SC] {action} SUCCESS")
}

fn service_name_z(service_name: &str) -> Vec<u16> {
    to_wide_nul(service_name)
}

/// 执行 sc.exe 风格的驱动服务动作。
///
/// 成功返回 0 并写出成功提示；失败返回 Win32 错误码并把错误码写入提示文本。
fn run_service_command(
    action: &str,
    service_name: &str,
    image_path: &str,
) -> (u32, String) {
    let action_lower = action.to_ascii_lowercase();
    let name_z = service_name_z(service_name);
    let access = if action_lower == "create" {
        SC_MANAGER_CONNECT | SC_MANAGER_CREATE_SERVICE
    } else {
        SC_MANAGER_CONNECT
    };
    // SAFETY: 服务管理器名称与数据库名称为空表示本机与活动数据库。
    let manager = unsafe { OpenSCManagerW(std::ptr::null(), std::ptr::null(), access) };
    if manager.is_null() {
        // SAFETY: GetLastError 读取当前线程错误码。
        let error = unsafe { GetLastError() };
        return (error, sc_failure(action, error));
    }
    let result = match action_lower.as_str() {
        "query" => {
            // SAFETY: manager 有效，服务名称为 NUL 结尾宽字符串。
            let service =
                unsafe { OpenServiceW(manager, name_z.as_ptr(), SERVICE_QUERY_STATUS) };
            if service.is_null() {
                // SAFETY: GetLastError 读取当前线程错误码。
                let error = unsafe { GetLastError() };
                (error, sc_failure("OpenService", error))
            } else {
                // SAFETY: SERVICE_STATUS 全零是合法初始值，随后由系统 API 填充。
                let mut status: SERVICE_STATUS = unsafe { zeroed() };
                // SAFETY: service 有效，status 可写。
                let ok = unsafe { QueryServiceStatus(service, &mut status) };
                let outcome = if ok == 0 {
                    // SAFETY: GetLastError 读取当前线程错误码。
                    let error = unsafe { GetLastError() };
                    (error, sc_failure("QueryServiceStatus", error))
                } else if status.dwCurrentState == SERVICE_RUNNING {
                    (0, format!("STATE : 4 RUNNING (pid {})", std::process::id()))
                } else if status.dwCurrentState == SERVICE_STOPPED {
                    (0, "STATE : 1 STOPPED".to_owned())
                } else {
                    (0, format!("STATE : {} NOT_RUNNING", status.dwCurrentState))
                };
                // SAFETY: service 由 OpenServiceW 打开。
                unsafe {
                    CloseServiceHandle(service);
                }
                outcome
            }
        }
        "create" => {
            // SAFETY: manager 有效，服务名与驱动路径为 NUL 结尾宽字符串。
            let service = unsafe {
                CreateServiceW(
                    manager,
                    name_z.as_ptr(),
                    name_z.as_ptr(),
                    0,
                    SERVICE_KERNEL_DRIVER,
                    SERVICE_DEMAND_START,
                    SERVICE_ERROR_NORMAL,
                    to_wide_nul(image_path).as_ptr(),
                    std::ptr::null(),
                    std::ptr::null_mut(),
                    std::ptr::null(),
                    std::ptr::null(),
                    std::ptr::null(),
                )
            };
            if service.is_null() {
                // SAFETY: GetLastError 读取当前线程错误码。
                let error = unsafe { GetLastError() };
                (error, sc_failure("CreateService", error))
            } else {
                // SAFETY: service 由 CreateServiceW 返回。
                unsafe {
                    CloseServiceHandle(service);
                }
                (0, sc_success("CreateService"))
            }
        }
        "start" => {
            // SAFETY: manager 有效，服务名为 NUL 结尾宽字符串。
            let service = unsafe {
                OpenServiceW(
                    manager,
                    name_z.as_ptr(),
                    SERVICE_START | SERVICE_QUERY_STATUS,
                )
            };
            if service.is_null() {
                // SAFETY: GetLastError 读取当前线程错误码。
                let error = unsafe { GetLastError() };
                (error, sc_failure("OpenService", error))
            } else {
                // SAFETY: service 有效，无启动参数。
                let ok = unsafe { StartServiceW(service, 0, std::ptr::null()) };
                let outcome = if ok == 0 {
                    // SAFETY: GetLastError 读取当前线程错误码。
                    let error = unsafe { GetLastError() };
                    (error, sc_failure("StartService", error))
                } else {
                    (0, sc_success("StartService"))
                };
                // SAFETY: service 由 OpenServiceW 打开。
                unsafe {
                    CloseServiceHandle(service);
                }
                outcome
            }
        }
        "stop" => {
            // SAFETY: manager 有效，服务名为 NUL 结尾宽字符串。
            let service = unsafe {
                OpenServiceW(
                    manager,
                    name_z.as_ptr(),
                    SERVICE_STOP | SERVICE_QUERY_STATUS,
                )
            };
            if service.is_null() {
                // SAFETY: GetLastError 读取当前线程错误码。
                let error = unsafe { GetLastError() };
                (error, sc_failure("OpenService", error))
            } else {
                // SAFETY: SERVICE_STATUS 全零是合法初始值，随后由系统 API 填充。
                let mut status: SERVICE_STATUS = unsafe { zeroed() };
                // SAFETY: service 有效，status 可写。
                let ok = unsafe {
                    ControlService(service, SERVICE_CONTROL_STOP, &mut status)
                };
                let outcome = if ok == 0 {
                    // SAFETY: GetLastError 读取当前线程错误码。
                    let error = unsafe { GetLastError() };
                    (error, sc_failure("ControlService", error))
                } else {
                    (0, sc_success("ControlService"))
                };
                // SAFETY: service 由 OpenServiceW 打开。
                unsafe {
                    CloseServiceHandle(service);
                }
                outcome
            }
        }
        "delete" => {
            // SAFETY: manager 有效，服务名为 NUL 结尾宽字符串。
            let service = unsafe { OpenServiceW(manager, name_z.as_ptr(), DELETE) };
            if service.is_null() {
                // SAFETY: GetLastError 读取当前线程错误码。
                let error = unsafe { GetLastError() };
                (error, sc_failure("OpenService", error))
            } else {
                // SAFETY: service 有效，删除请求只影响该服务。
                let ok = unsafe { DeleteService(service) };
                let outcome = if ok == 0 {
                    // SAFETY: GetLastError 读取当前线程错误码。
                    let error = unsafe { GetLastError() };
                    (error, sc_failure("DeleteService", error))
                } else {
                    (0, sc_success("DeleteService"))
                };
                // SAFETY: service 由 OpenServiceW 打开。
                unsafe {
                    CloseServiceHandle(service);
                }
                outcome
            }
        }
        _ => (87, format!("[SC] 未知动作：{action}")),
    };
    // SAFETY: manager 由 OpenSCManagerW 打开。
    unsafe {
        CloseServiceHandle(manager);
    }
    result
}

/// 执行驱动服务动作，写出 `sc.exe` 风格提示文本。
///
/// # Safety
/// 三个输入均为 NUL 结尾宽字符串指针，输出缓冲区至少可写 `capacity` 个 `u16`。
pub unsafe fn service_run(
    action: *const u16,
    service_name: *const u16,
    image_path: *const u16,
    out_message: *mut u16,
    message_capacity: i32,
) -> u32 {
    let action_text = read_wide(action);
    let service_text = read_wide(service_name);
    let image_text = read_wide(image_path);
    let (code, message) = run_service_command(&action_text, &service_text, &image_text);
    write_message(out_message, message_capacity, &message);
    logger::debug(format!(
        "驱动服务动作：action={action_text} service={service_text} code={code} output={message}"
    ));
    code
}

/// 读取服务的 ImagePath 注册表值。
///
/// # Safety
/// `service_name` 为 NUL 结尾宽字符串；`out` 至少可写 `capacity` 个 `u16`。
pub unsafe fn read_service_image_path(
    service_name: *const u16,
    out: *mut u16,
    capacity: i32,
) -> u32 {
    let name = read_wide(service_name);
    let key_path = to_wide_nul(&format!("SYSTEM\\CurrentControlSet\\Services\\{name}"));
    let mut key: HKEY = std::ptr::null_mut();
    // SAFETY: 路径为 NUL 结尾宽字符串，key 为可写输出。
    let opened = unsafe {
        RegOpenKeyExW(
            windows_sys::Win32::System::Registry::HKEY_LOCAL_MACHINE,
            key_path.as_ptr(),
            0,
            KEY_READ_U32 | KEY_WOW64_64KEY_U32,
            &mut key,
        )
    };
    if opened != 0 {
        write_message(out, capacity, "");
        return opened;
    }
    let value_name = to_wide_nul("ImagePath");
    let mut buffer = vec![0u16; 4096];
    let mut value_type: u32 = REG_SZ;
    let mut bytes = (buffer.len() * std::mem::size_of::<u16>()) as u32;
    // SAFETY: key 有效，缓冲区与长度参数匹配，值名有效。
    let queried = unsafe {
        RegQueryValueExW(
            key,
            value_name.as_ptr(),
            std::ptr::null(),
            &mut value_type,
            buffer.as_mut_ptr() as *mut u8,
            &mut bytes,
        )
    };
    // SAFETY: key 由 RegOpenKeyExW 打开。
    unsafe {
        RegCloseKey(key);
    }
    if queried != 0 {
        write_message(out, capacity, "");
        return queried;
    }
    let chars = ((bytes as usize) / std::mem::size_of::<u16>()).min(buffer.len());
    buffer.truncate(chars);
    // SAFETY: 输出缓冲区由调用方提供，辅助函数会判空与截断。
    unsafe {
        write_wide_units(out, capacity, &buffer);
    }
    0
}

/// 递归删除注册表键（含子键与值）；键不存在视为成功。
///
/// # Safety
/// `subkey` 必须是 NUL 结尾宽字符串指针。
pub unsafe fn delete_registry_tree(subkey: *const u16) -> u32 {
    let subkey_text = read_wide(subkey);
    // 空路径或包含空段/相对段的路径可能落到 HKLM 根或意外位置，一律拒绝。
    if subkey_text.is_empty()
        || subkey_text
            .split('\\')
            .any(|part| part.is_empty() || part == "." || part == "..")
    {
        logger::warn("拒绝删除空的或非法的注册表子键路径");
        return ERROR_INVALID_PARAMETER;
    }
    let subkey_z = to_wide_nul(&subkey_text);
    let mut key: HKEY = std::ptr::null_mut();
    // SAFETY: 注册表根键常量与 NUL 结尾子键路径有效，输出句柄可写。
    let opened = unsafe {
        RegOpenKeyExW(
            windows_sys::Win32::System::Registry::HKEY_LOCAL_MACHINE,
            subkey_z.as_ptr(),
            0,
            KEY_ALL_ACCESS | KEY_WOW64_64KEY,
            &mut key,
        )
    };
    if opened == ERROR_FILE_NOT_FOUND || opened == ERROR_PATH_NOT_FOUND {
        return 0;
    }
    if opened != 0 {
        return opened;
    }
    // SAFETY: 已打开的子键句柄有效，空子键名删除整棵子树。
    let tree_result = unsafe { RegDeleteTreeW(key, std::ptr::null()) };
    // SAFETY: key 由 RegOpenKeyExW 打开。
    unsafe {
        RegCloseKey(key);
    }
    if tree_result != 0
        && tree_result != ERROR_FILE_NOT_FOUND
        && tree_result != ERROR_PATH_NOT_FOUND
    {
        return tree_result;
    }
    // SAFETY: 子树已清理，在 64 位视图中删除键本身。
    let key_result = unsafe {
        RegDeleteKeyExW(
            windows_sys::Win32::System::Registry::HKEY_LOCAL_MACHINE,
            subkey_z.as_ptr(),
            KEY_WOW64_64KEY_U32,
            0,
        )
    };
    if key_result == ERROR_FILE_NOT_FOUND || key_result == ERROR_PATH_NOT_FOUND {
        0
    } else {
        key_result
    }
}

/// 打开驱动设备句柄；失败时通过 `out_error` 返回 Win32 错误码。
///
/// # Safety
/// `out_error` 必须为空指针或可写 `u32` 指针；返回句柄必须由
/// `close_driver_device` 释放。
pub unsafe fn open_driver_device(out_error: *mut u32) -> *mut c_void {
    let path = to_wide_nul(DEVICE_PATH);
    // SAFETY: 路径有效，安全属性为空，其余参数按设备打开约定传入。
    let handle = unsafe {
        CreateFileW(
            path.as_ptr(),
            GENERIC_READ_WRITE,
            FILE_SHARE_BOTH,
            std::ptr::null::<SECURITY_ATTRIBUTES>(),
            OPEN_EXISTING,
            0,
            std::ptr::null_mut(),
        )
    };
    if handle as isize == -1 {
        // SAFETY: GetLastError 读取当前线程错误码。
        let error = unsafe { GetLastError() };
        if !out_error.is_null() {
            // SAFETY: 调用方保证 out_error 可写。
            unsafe {
                *out_error = error;
            }
        }
        return std::ptr::null_mut();
    }
    let boxed = Box::new(DriverDevice { handle });
    Box::into_raw(boxed) as *mut c_void
}

struct DriverDevice {
    handle: HANDLE,
}

/// 关闭并释放驱动设备句柄。
///
/// # Safety
/// `handle` 必须为空，或为 `open_driver_device` 返回且尚未关闭的句柄。
pub unsafe fn close_driver_device(handle: *mut c_void) {
    if handle.is_null() {
        return;
    }
    // SAFETY: 指针由 Box::into_raw 创建，且只释放一次。
    let device = unsafe { Box::from_raw(handle as *mut DriverDevice) };
    if device.handle as isize != -1 {
        // SAFETY: handle 由 CreateFileW 打开。
        unsafe {
            CloseHandle(device.handle);
        }
    }
}

/// 对已打开的驱动设备执行 DeviceIoControl，返回 0 或 Win32 错误码。
///
/// # Safety
/// `handle` 必须有效；输入/输出指针与长度必须对应有效内存。
pub unsafe fn driver_ioctl(
    handle: *mut c_void,
    code: u32,
    input: *const u8,
    input_len: u32,
    output: *mut u8,
    output_len: u32,
    out_returned: *mut u32,
) -> u32 {
    if handle.is_null() {
        return 6;
    }
    // SAFETY: 句柄由 open_driver_device 创建，调用期间有效。
    let device = unsafe { &*(handle as *const DriverDevice) };
    let mut returned = 0u32;
    // SAFETY: 缓冲区与长度由调用方保证，设备句柄有效。
    let ok = unsafe {
        DeviceIoControl(
            device.handle,
            code,
            input as *const c_void,
            input_len,
            output as *mut c_void,
            output_len,
            &mut returned,
            std::ptr::null_mut(),
        )
    };
    if ok == 0 {
        // SAFETY: GetLastError 读取当前线程错误码。
        return unsafe { GetLastError() };
    }
    if !out_returned.is_null() {
        // SAFETY: 调用方保证 out_returned 可写。
        unsafe {
            *out_returned = returned;
        }
    }
    0
}
