// SPDX-License-Identifier: MIT
//! 课堂防护共享内存通道：策略、远程命令、心跳、状态、认证令牌与模块身份。

use crate::logger;
use crate::string_hlp::to_wide_nul;
use std::ffi::c_void;
use std::mem::size_of;
use std::ptr;
use std::sync::atomic::{AtomicI32, Ordering};
use windows_sys::Win32::Foundation::{CloseHandle, GetLastError, HANDLE, LocalFree};
use windows_sys::Win32::Security::Authorization::ConvertStringSecurityDescriptorToSecurityDescriptorW;
use windows_sys::Win32::Security::SECURITY_ATTRIBUTES;
use windows_sys::Win32::System::Memory::{
    CreateFileMappingW, FILE_MAP_READ, FILE_MAP_WRITE, MEMORY_MAPPED_VIEW_ADDRESS,
    MapViewOfFile, OpenFileMappingW, PAGE_READWRITE, UnmapViewOfFile,
};
use windows_sys::Win32::System::Threading::CreateEventW;

const POLICY_MAGIC: u32 = 0x3150_474A;
const POLICY_VERSION: u32 = 1;
const POLICY_SIZE: usize = 16;
const HEARTBEAT_MAGIC: u32 = 0x3148_474A;
const HEARTBEAT_VERSION: u32 = 1;
const HEARTBEAT_SIZE: usize = 16;
const REMOTE_MAGIC: u32 = 0x3152_474A;
const REMOTE_VERSION: u32 = 2;
const REMOTE_SLOTS: usize = 32;
const REMOTE_COMMAND_CHARS: usize = 1024;
const REMOTE_PENDING: i32 = 1;
const REMOTE_ALLOW: i32 = 2;
const REMOTE_DENY: i32 = 3;
const STATUS_MAGIC: u32 = 0x3153_474A;
const STATUS_VERSION: u32 = 1;
const STATUS_WORDS: usize = 9;
const AUTH_MAGIC: u32 = 0x3141_554A;
const AUTH_VERSION: u32 = 1;
const AUTH_SIZE: usize = 40;
const MODULE_MAGIC: u32 = 0x314D_474A;
const MODULE_VERSION: u32 = 1;
const MODULE_SIZE: usize = 24;
const SHARED_MAPPING_SDDL: &str = "S:(ML;;NW;;;ME)D:(A;;GA;;;WD)";

#[repr(C)]
#[derive(Clone, Copy)]
struct PolicyData {
    magic: u32,
    version: u32,
    flags: u32,
    reserved: u32,
}

#[repr(C)]
#[derive(Clone, Copy)]
struct HeartbeatData {
    magic: u32,
    version: u32,
    counter: i32,
    reserved: u32,
}

#[repr(C)]
#[derive(Clone, Copy)]
struct StatusData {
    magic: u32,
    version: u32,
    hooked_low: u32,
    hooked_high: u32,
    failed_low: u32,
    failed_high: u32,
    flags: u32,
    reserved: u32,
    source: u32,
}

#[repr(C)]
#[derive(Clone, Copy)]
struct AuthData {
    magic: u32,
    version: u32,
    token: [u8; 32],
}

#[repr(C)]
#[derive(Clone, Copy)]
struct ModuleData {
    magic: u32,
    version: u32,
    pid: u32,
    reserved: u32,
    base_low: u32,
    base_high: u32,
}

#[repr(C)]
#[derive(Clone, Copy)]
struct RemoteHeader {
    magic: u32,
    version: u32,
    slots: u32,
    reserved: u32,
}

#[repr(C)]
#[derive(Clone, Copy)]
struct RemoteEntry {
    state: i32,
    process_id: u32,
    command_length: u32,
    command: [u16; REMOTE_COMMAND_CHARS],
    generation: u32,
    resolve_generation: u32,
}

const REMOTE_HEADER_SIZE: usize = size_of::<RemoteHeader>();
const REMOTE_ENTRY_SIZE: usize = size_of::<RemoteEntry>();
const REMOTE_SIZE: usize = REMOTE_HEADER_SIZE + REMOTE_ENTRY_SIZE * REMOTE_SLOTS;

struct Mapping {
    handle: HANDLE,
    view: MEMORY_MAPPED_VIEW_ADDRESS,
}

impl Mapping {
    fn base(&self) -> *mut u8 {
        self.view.Value as *mut u8
    }
}

impl Drop for Mapping {
    fn drop(&mut self) {
        // SAFETY: view 由 MapViewOfFile 返回且只释放一次；handle 由映射 API 打开。
        unsafe {
            UnmapViewOfFile(self.view);
            CloseHandle(self.handle);
        }
    }
}

fn current_error() -> u32 {
    // SAFETY: GetLastError 读取当前线程错误码，无内存安全前置条件。
    unsafe { GetLastError() }
}

fn create_medium_mapping_raw(name: &str, size: usize) -> Result<HANDLE, u32> {
    let name_z = to_wide_nul(name);
    let sddl_z = to_wide_nul(SHARED_MAPPING_SDDL);
    let mut descriptor: *mut c_void = ptr::null_mut();
    // SAFETY: SDDL 与输出指针有效，调用失败时 descriptor 保持为空。
    let converted = unsafe {
        ConvertStringSecurityDescriptorToSecurityDescriptorW(
            sddl_z.as_ptr(),
            1,
            &mut descriptor,
            ptr::null_mut(),
        )
    };
    let mut attributes = SECURITY_ATTRIBUTES {
        nLength: size_of::<SECURITY_ATTRIBUTES>() as u32,
        lpSecurityDescriptor: descriptor,
        bInheritHandle: 0,
    };
    let attributes_ptr = if converted != 0 {
        &mut attributes as *const SECURITY_ATTRIBUTES
    } else {
        ptr::null()
    };
    // SAFETY: 名称为 NUL 结尾宽字符串，安全属性按是否转换成功传入。
    let handle = unsafe {
        CreateFileMappingW(
            windows_sys::Win32::Foundation::INVALID_HANDLE_VALUE,
            attributes_ptr,
            PAGE_READWRITE,
            0,
            size as u32,
            name_z.as_ptr(),
        )
    };
    if converted != 0 && !descriptor.is_null() {
        // SAFETY: descriptor 由转换 API 分配，需用 LocalFree 释放。
        unsafe {
            LocalFree(descriptor);
        }
    }
    if handle.is_null() {
        return Err(current_error());
    }
    Ok(handle)
}

/// 以中等完整性安全描述符创建或打开命名共享内存，返回裸映射句柄。
///
/// 供需要自行映射视图（例如宿主策略）的调用方复用同一套安全属性。
pub fn create_medium_mapping_handle(name: &str, size: usize) -> HANDLE {
    create_medium_mapping_raw(name, size).unwrap_or(ptr::null_mut())
}

/// 以中等完整性安全描述符创建或打开命名自动复位事件。
///
/// 宿主与中完整性注入端之间跨完整性边界信号事件时，默认描述符会让
/// 低完整性进程无权打开，因此这里显式沿用共享内存的 SDDL。
pub fn create_medium_event(name: &str) -> HANDLE {
    let name_z = to_wide_nul(name);
    let sddl_z = to_wide_nul(SHARED_MAPPING_SDDL);
    let mut descriptor: *mut c_void = ptr::null_mut();
    // SAFETY: SDDL 与输出指针有效，调用失败时 descriptor 保持为空。
    let converted = unsafe {
        ConvertStringSecurityDescriptorToSecurityDescriptorW(
            sddl_z.as_ptr(),
            1,
            &mut descriptor,
            ptr::null_mut(),
        )
    };
    let mut attributes = SECURITY_ATTRIBUTES {
        nLength: size_of::<SECURITY_ATTRIBUTES>() as u32,
        lpSecurityDescriptor: descriptor,
        bInheritHandle: 0,
    };
    let attributes_ptr = if converted != 0 {
        &mut attributes as *const SECURITY_ATTRIBUTES
    } else {
        ptr::null()
    };
    // SAFETY: 名称为 NUL 结尾宽字符串，创建初始未触发的自动复位事件。
    let handle = unsafe { CreateEventW(attributes_ptr, 0, 0, name_z.as_ptr()) };
    if converted != 0 && !descriptor.is_null() {
        // SAFETY: descriptor 由转换 API 分配，需用 LocalFree 释放。
        unsafe {
            LocalFree(descriptor);
        }
    }
    handle
}

fn create_medium_mapping(name: &str, size: usize) -> Result<Mapping, u32> {
    let handle = create_medium_mapping_raw(name, size)?;
    // SAFETY: handle 有效，请求读写视图。
    let view = unsafe { MapViewOfFile(handle, FILE_MAP_WRITE, 0, 0, size) };
    if view.Value.is_null() {
        let error = current_error();
        // SAFETY: handle 由 CreateFileMappingW 打开。
        unsafe {
            CloseHandle(handle);
        }
        return Err(error);
    }
    Ok(Mapping { handle, view })
}

fn open_readonly_mapping(name: &str, size: usize) -> Result<Mapping, u32> {
    let name_z = to_wide_nul(name);
    // SAFETY: 名称为 NUL 结尾宽字符串，只请求只读视图。
    let handle = unsafe { OpenFileMappingW(FILE_MAP_READ, 0, name_z.as_ptr()) };
    if handle.is_null() {
        return Err(current_error());
    }
    // SAFETY: handle 有效，请求只读视图。
    let view = unsafe { MapViewOfFile(handle, FILE_MAP_READ, 0, 0, size) };
    if view.Value.is_null() {
        let error = current_error();
        // SAFETY: handle 由 OpenFileMappingW 打开。
        unsafe {
            CloseHandle(handle);
        }
        return Err(error);
    }
    Ok(Mapping { handle, view })
}

fn read_mapping_data<T: Copy>(base: *const u8) -> T {
    // SAFETY: 调用方保证映射大小足以容纳 T，读取只复制值。
    unsafe { ptr::read_unaligned(base as *const T) }
}

struct PolicyChannel {
    mapping: Mapping,
}

struct RemoteChannel {
    mapping: Mapping,
}

struct HeartbeatChannel {
    mapping: Mapping,
}

struct StatusChannel {
    mapping: Mapping,
}

/// 打开策略共享内存并创建可写视图。
///
/// # Safety
/// `out_error` 必须为空指针或可写 `u32` 指针；成功返回的句柄需由
/// `guard_policy_close` 释放。
pub unsafe fn guard_policy_open(pid: u32, out_error: *mut u32) -> *mut c_void {
    let name = format!("Local\\JiyuGuardPolicy_{pid}");
    match create_medium_mapping(&name, POLICY_SIZE) {
        Ok(mapping) => {
            Box::into_raw(Box::new(PolicyChannel { mapping })) as *mut c_void
        }
        Err(error) => {
            logger::debug(format!("创建策略共享内存失败：PID={pid} error={error}"));
            if !out_error.is_null() {
                // SAFETY: 调用方保证 out_error 可写。
                unsafe {
                    *out_error = error;
                }
            }
            ptr::null_mut()
        }
    }
}

/// 写入策略结构。
///
/// # Safety
/// `handle` 必须为 `guard_policy_open` 返回且尚未关闭的句柄。
pub unsafe fn guard_policy_update(handle: *mut c_void, flags: u32, extend: u32) -> i32 {
    if handle.is_null() {
        return 0;
    }
    // SAFETY: handle 来自 guard_policy_open 的 Box。
    let channel = unsafe { &*(handle as *const PolicyChannel) };
    let data = PolicyData {
        magic: POLICY_MAGIC,
        version: POLICY_VERSION,
        flags,
        reserved: extend,
    };
    // SAFETY: 映射大小至少为 POLICY_SIZE，写入固定结构。
    unsafe {
        ptr::write_unaligned(channel.mapping.base() as *mut PolicyData, data);
    }
    1
}

/// 关闭策略共享内存通道。
///
/// # Safety
/// `handle` 必须为空，或为 `guard_policy_open` 返回且尚未关闭的句柄。
pub unsafe fn guard_policy_close(handle: *mut c_void) {
    if handle.is_null() {
        return;
    }
    // SAFETY: 指针由 Box::into_raw 创建且只释放一次。
    unsafe {
        drop(Box::from_raw(handle as *mut PolicyChannel));
    }
}

/// 创建远程命令共享内存通道并初始化头部。
///
/// # Safety
/// `out_error` 必须为空指针或可写 `u32` 指针；成功返回的句柄需由
/// `guard_remote_close` 释放。
pub unsafe fn guard_remote_open(pid: u32, out_error: *mut u32) -> *mut c_void {
    let name = format!("Local\\JiyuGuardRemote_{pid}");
    match create_medium_mapping(&name, REMOTE_SIZE) {
        Ok(mapping) => {
            let base = mapping.base();
            // SAFETY: 映射大小由 create_medium_mapping 按 REMOTE_SIZE 保证，
            // 头部为对齐的固定结构，用 volatile 读取当前内容。
            let header_valid = unsafe {
                let header = ptr::read_volatile(base as *const RemoteHeader);
                header.magic == REMOTE_MAGIC
                    && header.version == REMOTE_VERSION
                    && header.slots == REMOTE_SLOTS as u32
            };
            if !header_valid {
                // 只有新建或旧版本残留的映射才清零并写头部；复用已有通道
                // 时绝不能清空，否则会抹掉注入端尚未处理的远程命令。
                // SAFETY: 映射大小足够容纳头部与全部槽位。
                unsafe {
                    ptr::write_bytes(base, 0, REMOTE_SIZE);
                }
                let header = RemoteHeader {
                    magic: REMOTE_MAGIC,
                    version: REMOTE_VERSION,
                    slots: REMOTE_SLOTS as u32,
                    reserved: 0,
                };
                // SAFETY: 映射大小足够容纳头部与全部槽位。
                unsafe {
                    ptr::write_unaligned(base as *mut RemoteHeader, header);
                }
            }
            Box::into_raw(Box::new(RemoteChannel { mapping })) as *mut c_void
        }
        Err(error) => {
            logger::debug(format!("创建远程命令共享内存失败：PID={pid} error={error}"));
            if !out_error.is_null() {
                // SAFETY: 调用方保证 out_error 可写。
                unsafe {
                    *out_error = error;
                }
            }
            ptr::null_mut()
        }
    }
}

/// 遍历待确认命令的回调：槽位、PID、命令文本、generation。
pub type RemotePollCallback =
    Option<unsafe extern "system" fn(u32, u32, *const u16, u32, *mut c_void)>;

/// 轮询当前所有待确认命令，不修改槽位状态。
///
/// # Safety
/// `handle` 必须为 `guard_remote_open` 返回的有效句柄；`callback` 可为空。
pub unsafe fn guard_remote_poll(
    handle: *mut c_void,
    callback: RemotePollCallback,
    context: *mut c_void,
) {
    if handle.is_null() {
        return;
    }
    // SAFETY: handle 来自 guard_remote_open。
    let channel = unsafe { &*(handle as *const RemoteChannel) };
    let entries =
        channel.mapping.base().wrapping_add(REMOTE_HEADER_SIZE) as *const RemoteEntry;
    for index in 0..REMOTE_SLOTS {
        // SAFETY: 映射包含 REMOTE_SLOTS 个槽位，索引在范围内。
        let entry = unsafe { &*entries.add(index) };
        // SAFETY: state 由注入端用 volatile 语义写入，这里按 volatile 读取。
        let state = unsafe { ptr::read_volatile(&entry.state) };
        if state != REMOTE_PENDING {
            continue;
        }
        let length = (entry.command_length as usize).min(REMOTE_COMMAND_CHARS);
        if length == 0 {
            continue;
        }
        let mut units = Vec::with_capacity(length + 1);
        for slot in entry.command.iter().take(length) {
            // SAFETY: slot 指向命令字符数组内的有效位置。
            let value = unsafe { ptr::read_volatile(slot) };
            units.push(value);
        }
        while units.last() == Some(&0) {
            units.pop();
        }
        if units.is_empty() {
            continue;
        }
        units.push(0);
        if let Some(call) = callback {
            // SAFETY: 回调与上下文字段由调用方保证，宽字符串在调用期间有效。
            unsafe {
                call(
                    index as u32,
                    entry.process_id,
                    units.as_ptr(),
                    entry.generation,
                    context,
                );
            }
        }
    }
}

/// 写回单个槽位的允许/拒绝决定；返回 1 表示已写入、0 表示未处理。
///
/// # Safety
/// `handle` 必须为有效句柄，`index` 必须在槽位范围内。
pub unsafe fn guard_remote_resolve(
    handle: *mut c_void,
    index: u32,
    allow: bool,
    has_generation: bool,
    generation: u32,
) -> i32 {
    if handle.is_null() || index as usize >= REMOTE_SLOTS {
        return 0;
    }
    // 缺少请求代号时无法确认决定对应哪一次请求，直接拒绝写回。
    if !has_generation {
        return 0;
    }
    // SAFETY: handle 有效且 index 已检查。
    let channel = unsafe { &*(handle as *const RemoteChannel) };
    let entry = channel
        .mapping
        .base()
        .wrapping_add(REMOTE_HEADER_SIZE + index as usize * REMOTE_ENTRY_SIZE);
    // SAFETY: 索引在范围内，字段偏移由 repr(C) 布局确定。
    let generation_ptr = unsafe {
        entry.add(std::mem::offset_of!(RemoteEntry, generation)) as *const u32
    };
    // SAFETY: generation 为 4 字节对齐字段，使用 volatile 读取最新值。
    let current = unsafe { ptr::read_volatile(generation_ptr) };
    if generation != current {
        return 0;
    }
    // SAFETY: state 位于槽位起始的 4 字节对齐字段，用原子比较交换发布决定，
    // 避免与注入端清理槽位或另一个写回者互相覆盖。
    let state_ptr = unsafe {
        entry.add(std::mem::offset_of!(RemoteEntry, state)) as *const AtomicI32
    };
    // SAFETY: state_ptr 指向映射内有效的 i32 字段，映射在通道生命周期内保持有效。
    let state = unsafe { &*state_ptr };
    // SAFETY: 回执代号在状态切换前写入，注入端看到 ALLOW/DENY 时必能读到。
    let resolve_generation_ptr = unsafe {
        entry.add(std::mem::offset_of!(RemoteEntry, resolve_generation)) as *mut u32
    };
    // SAFETY: resolve_generation_ptr 指向映射内有效的 u32 字段。
    unsafe {
        ptr::write_volatile(resolve_generation_ptr, current);
    }
    let desired = if allow { REMOTE_ALLOW } else { REMOTE_DENY };
    if state
        .compare_exchange(REMOTE_PENDING, desired, Ordering::SeqCst, Ordering::SeqCst)
        .is_err()
    {
        return 0;
    }
    1
}

/// 拒绝所有仍在等待的命令。
///
/// # Safety
/// `handle` 必须为 `guard_remote_open` 返回的有效句柄或空指针。
pub unsafe fn guard_remote_deny_all(handle: *mut c_void) {
    if handle.is_null() {
        return;
    }
    // SAFETY: handle 来自 guard_remote_open。
    let channel = unsafe { &*(handle as *const RemoteChannel) };
    let base = channel.mapping.base();
    for index in 0..REMOTE_SLOTS {
        // SAFETY: 索引在映射槽位范围内，字段偏移由 repr(C) 布局确定。
        let entry = base.wrapping_add(REMOTE_HEADER_SIZE + index * REMOTE_ENTRY_SIZE);
        // SAFETY: entry 指向映射内当前槽位，state 位于 4 字节对齐的起始偏移。
        let state = unsafe {
            &*(entry.add(std::mem::offset_of!(RemoteEntry, state)) as *const AtomicI32)
        };
        if state.load(Ordering::SeqCst) != REMOTE_PENDING {
            continue;
        }
        // SAFETY: 槽位待处理，读取其请求代号并写入回执代号。
        let generation = unsafe {
            ptr::read_volatile(
                entry.add(std::mem::offset_of!(RemoteEntry, generation)) as *const u32
            )
        };
        // SAFETY: resolve_generation 位于当前槽位的有效偏移，写入本次请求代号。
        unsafe {
            ptr::write_volatile(
                entry.add(std::mem::offset_of!(RemoteEntry, resolve_generation))
                    as *mut u32,
                generation,
            );
        }
        let _ = state.compare_exchange(
            REMOTE_PENDING,
            REMOTE_DENY,
            Ordering::SeqCst,
            Ordering::SeqCst,
        );
    }
}

/// 关闭远程命令通道。
///
/// # Safety
/// `handle` 必须为空，或为 `guard_remote_open` 返回且尚未关闭的句柄。
pub unsafe fn guard_remote_close(handle: *mut c_void) {
    if handle.is_null() {
        return;
    }
    // SAFETY: 指针由 Box::into_raw 创建且只释放一次。
    unsafe {
        drop(Box::from_raw(handle as *mut RemoteChannel));
    }
}

/// 打开只读心跳共享内存。
///
/// # Safety
/// `out_error` 必须为空指针或可写 `u32` 指针；成功返回的句柄需关闭。
pub unsafe fn guard_heartbeat_open(pid: u32, out_error: *mut u32) -> *mut c_void {
    let name = format!("Local\\JiyuGuardHeartbeat_{pid}");
    match open_readonly_mapping(&name, HEARTBEAT_SIZE) {
        Ok(mapping) => {
            Box::into_raw(Box::new(HeartbeatChannel { mapping })) as *mut c_void
        }
        Err(error) => {
            if !out_error.is_null() {
                // SAFETY: 调用方保证 out_error 可写。
                unsafe {
                    *out_error = error;
                }
            }
            ptr::null_mut()
        }
    }
}

/// 读取心跳计数，返回 1 表示结构有效并写出结果。
///
/// # Safety
/// `handle` 必须为有效心跳句柄；输出指针可为空或可写。
pub unsafe fn guard_heartbeat_read(
    handle: *mut c_void,
    out_counter: *mut i32,
    out_reserved: *mut u32,
) -> i32 {
    if handle.is_null() {
        return 0;
    }
    // SAFETY: handle 来自 guard_heartbeat_open。
    let channel = unsafe { &*(handle as *const HeartbeatChannel) };
    let data = read_mapping_data::<HeartbeatData>(channel.mapping.base() as *const u8);
    if data.magic != HEARTBEAT_MAGIC || data.version != HEARTBEAT_VERSION {
        return 0;
    }
    if !out_counter.is_null() {
        // SAFETY: 调用方保证输出指针可写。
        unsafe {
            *out_counter = data.counter;
        }
    }
    if !out_reserved.is_null() {
        // SAFETY: 调用方保证输出指针可写。
        unsafe {
            *out_reserved = data.reserved;
        }
    }
    1
}

/// 关闭心跳通道。
///
/// # Safety
/// `handle` 必须为空，或为 `guard_heartbeat_open` 返回且尚未关闭的句柄。
pub unsafe fn guard_heartbeat_close(handle: *mut c_void) {
    if handle.is_null() {
        return;
    }
    // SAFETY: 指针由 Box::into_raw 创建且只释放一次。
    unsafe {
        drop(Box::from_raw(handle as *mut HeartbeatChannel));
    }
}

/// 打开只读状态共享内存。
///
/// # Safety
/// `out_error` 必须为空指针或可写 `u32` 指针；成功返回的句柄需关闭。
pub unsafe fn guard_status_open(pid: u32, out_error: *mut u32) -> *mut c_void {
    let name = format!("Local\\JiyuGuardStatus_{pid}");
    match open_readonly_mapping(&name, size_of::<StatusData>()) {
        Ok(mapping) => {
            Box::into_raw(Box::new(StatusChannel { mapping })) as *mut c_void
        }
        Err(error) => {
            if !out_error.is_null() {
                // SAFETY: 调用方保证 out_error 可写。
                unsafe {
                    *out_error = error;
                }
            }
            ptr::null_mut()
        }
    }
}

/// 读取状态结构，返回 1 表示有效并把 9 个 u32 写入 `out_words`。
///
/// # Safety
/// `handle` 必须为有效状态句柄；`out_words` 至少可写 `STATUS_WORDS` 个 u32。
pub unsafe fn guard_status_read(
    handle: *mut c_void,
    out_words: *mut u32,
    out_len: i32,
) -> i32 {
    if handle.is_null() || out_words.is_null() || out_len < STATUS_WORDS as i32 {
        return 0;
    }
    // SAFETY: handle 来自 guard_status_open。
    let channel = unsafe { &*(handle as *const StatusChannel) };
    let data = read_mapping_data::<StatusData>(channel.mapping.base() as *const u8);
    if data.magic != STATUS_MAGIC || data.version != STATUS_VERSION {
        return 0;
    }
    let words = [
        data.magic,
        data.version,
        data.hooked_low,
        data.hooked_high,
        data.failed_low,
        data.failed_high,
        data.flags,
        data.reserved,
        data.source,
    ];
    // SAFETY: 调用方保证 out_words 至少容纳 9 个 u32。
    unsafe {
        ptr::copy_nonoverlapping(words.as_ptr(), out_words, STATUS_WORDS);
    }
    1
}

/// 关闭状态通道。
///
/// # Safety
/// `handle` 必须为空，或为 `guard_status_open` 返回且尚未关闭的句柄。
pub unsafe fn guard_status_close(handle: *mut c_void) {
    if handle.is_null() {
        return;
    }
    // SAFETY: 指针由 Box::into_raw 创建且只释放一次。
    unsafe {
        drop(Box::from_raw(handle as *mut StatusChannel));
    }
}

/// 打开目标进程创建的认证令牌共享内存并读取 32 字节令牌。
///
/// 返回 1 表示令牌已写入 `out_token`，0 表示映射不存在或结构不匹配。
///
/// # Safety
/// `out_token` 必须指向至少 32 字节可写缓冲区。
pub unsafe fn guard_read_auth_token(pid: u32, out_token: *mut u8) -> i32 {
    if out_token.is_null() || pid <= 4 {
        return 0;
    }
    let name = format!("Local\\JiyuGuardAuth_{pid}");
    let mapping = match open_readonly_mapping(&name, AUTH_SIZE) {
        Ok(value) => value,
        Err(error) => {
            logger::debug(format!("打开认证通道失败：PID={pid} error={error}"));
            return 0;
        }
    };
    let data = read_mapping_data::<AuthData>(mapping.base() as *const u8);
    if data.magic != AUTH_MAGIC || data.version != AUTH_VERSION {
        logger::debug(format!(
            "认证通道结构不匹配：PID={pid} magic=0x{:X} version={}",
            data.magic, data.version
        ));
        return 0;
    }
    // SAFETY: 调用方保证 out_token 至少可写 32 字节。
    unsafe {
        ptr::copy_nonoverlapping(data.token.as_ptr(), out_token, 32);
    }
    1
}

/// 读取本项目 DLL 写入的模块身份基址，结构不匹配返回 0。
///
/// # Safety
/// 无指针参数。
pub unsafe fn guard_module_base(pid: u32) -> u64 {
    let name = format!("Local\\JiyuGuardModule_{pid}");
    let mapping = match open_readonly_mapping(&name, MODULE_SIZE) {
        Ok(value) => value,
        Err(error) => {
            logger::debug(format!("打开模块身份映射失败：PID={pid} error={error}"));
            return 0;
        }
    };
    let data = read_mapping_data::<ModuleData>(mapping.base() as *const u8);
    if data.magic != MODULE_MAGIC || data.version != MODULE_VERSION || data.pid != pid {
        logger::debug(format!(
            "模块身份结构不匹配：PID={pid} magic=0x{:X} version={} owner={}",
            data.magic, data.version, data.pid
        ));
        return 0;
    }
    u64::from(data.base_low) | (u64::from(data.base_high) << 32)
}
