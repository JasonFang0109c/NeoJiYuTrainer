// SPDX-License-Identifier: MIT
//! 进程权限辅助：管理员检测与命名特权开启。

use crate::logger;
use crate::string_hlp::to_wide_nul;
use windows_sys::Win32::Foundation::{
    CloseHandle, ERROR_NOT_ALL_ASSIGNED, GetLastError, HANDLE, LUID, SetLastError,
};
use windows_sys::Win32::Security::{
    AdjustTokenPrivileges, LUID_AND_ATTRIBUTES, LookupPrivilegeValueW,
    SE_PRIVILEGE_ENABLED, TOKEN_ADJUST_PRIVILEGES, TOKEN_PRIVILEGES, TOKEN_QUERY,
};
use windows_sys::Win32::System::Threading::{GetCurrentProcess, OpenProcessToken};
use windows_sys::Win32::UI::Shell::IsUserAnAdmin;

/// 当前进程是否具备管理员权限。
pub fn is_admin() -> bool {
    // SAFETY: IsUserAnAdmin 无指针参数，由系统检查当前进程令牌。
    unsafe { IsUserAnAdmin() != 0 }
}

fn enable_one(token: HANDLE, name: &str) -> bool {
    let name_wide = to_wide_nul(name);
    let mut luid = LUID {
        LowPart: 0,
        HighPart: 0,
    };
    // SAFETY: 特权名称为 NUL 结尾宽字符串，luid 为可写输出。
    let found = unsafe {
        LookupPrivilegeValueW(std::ptr::null(), name_wide.as_ptr(), &mut luid)
    };
    if found == 0 {
        // SAFETY: GetLastError 读取当前线程错误码。
        let error = unsafe { GetLastError() };
        logger::debug(format!("查找特权 LUID 失败：特权={name} error={error}"));
        return false;
    }
    let privileges = TOKEN_PRIVILEGES {
        PrivilegeCount: 1,
        Privileges: [LUID_AND_ATTRIBUTES {
            Luid: luid,
            Attributes: SE_PRIVILEGE_ENABLED,
        }],
    };
    // SAFETY: SetLastError 只写线程局部错误码。
    unsafe {
        SetLastError(0);
    }
    // SAFETY: token 有效，privileges 在调用期间有效。
    let adjusted = unsafe {
        AdjustTokenPrivileges(
            token,
            0,
            &privileges,
            0,
            std::ptr::null_mut(),
            std::ptr::null_mut(),
        )
    };
    if adjusted == 0 {
        // SAFETY: GetLastError 读取当前线程错误码。
        let error = unsafe { GetLastError() };
        logger::debug(format!("启用特权失败：特权={name} error={error}"));
        return false;
    }
    // AdjustTokenPrivileges 返回成功但可能未分配，需要再看 LastError。
    // SAFETY: GetLastError 读取当前线程错误码。
    let error = unsafe { GetLastError() };
    if error == ERROR_NOT_ALL_ASSIGNED {
        logger::debug(format!("特权未分配：特权={name}"));
        return false;
    }
    true
}

/// 为当前进程开启指定命名特权。
pub fn enable_privilege_for_current(name: &str) -> bool {
    let mut token: HANDLE = std::ptr::null_mut();
    // SAFETY: 进程句柄来自系统伪句柄，token 为可写输出。
    let opened = unsafe {
        OpenProcessToken(
            GetCurrentProcess(),
            TOKEN_ADJUST_PRIVILEGES | TOKEN_QUERY,
            &mut token,
        )
    };
    if opened == 0 {
        // SAFETY: GetLastError 读取当前线程错误码。
        let error = unsafe { GetLastError() };
        logger::debug(format!("打开进程令牌失败：错误码={error}"));
        return false;
    }
    let result = enable_one(token, name);
    // SAFETY: token 由 OpenProcessToken 打开。
    unsafe {
        CloseHandle(token);
    }
    result
}
