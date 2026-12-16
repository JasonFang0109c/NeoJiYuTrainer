// NeoJiYuTrainerNet：UDP 批量发送、送达判定、ARP 扫描与临时 HTTP/TCP 服务。
//
// 对外保持与旧 C++ 版本完全一致的 C ABI，Python 侧仍通过 ctypes 调用。

mod http;
mod shell;
mod udp;
mod win;

use std::ffi::{c_char, c_int, c_void};

pub type JiyuNetProgress = Option<unsafe extern "system" fn(c_int, c_int, *mut c_void)>;
pub type JiyuNetRoundProgress =
    Option<unsafe extern "system" fn(c_int, c_int, *mut c_void)>;

#[repr(C)]
pub struct JiyuNetHost {
    pub ip: [u16; 16],
    pub mac: [u16; 18],
}

#[repr(C)]
pub struct JiyuNetDelivery {
    pub host: [u8; 16],
    pub sent: c_int,
    pub state: c_int,
    pub detail: [u8; 128],
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct JiyuNetPayload {
    pub data: *const c_void,
    pub length: c_int,
}

#[repr(C)]
pub struct JiyuFileServerStatus {
    pub requested_stage: c_int,
    pub served_count: c_int,
    pub bytes_sent: i64,
    pub error_code: c_int,
}

static VERSION: [u16; 4] = [b'1' as u16, b'.' as u16, b'0' as u16, 0];

#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuNetVersion() -> *const u16 {
    VERSION.as_ptr()
}

#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuNetSendBatch(
    payloads: *const JiyuNetPayload,
    payload_count: c_int,
    hosts: *const *const c_char,
    host_count: c_int,
    port: u16,
    loops: c_int,
    interval_ms: c_int,
    cancel: *mut c_int,
) -> c_int {
    // SAFETY: 参数由调用方按 C ABI 提供，函数内部统一判空与边界。
    unsafe {
        udp::send_batch(
            payloads,
            payload_count,
            hosts,
            host_count,
            port,
            loops,
            interval_ms,
            cancel,
        )
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuNetSendTracked(
    payloads: *const JiyuNetPayload,
    payload_count: c_int,
    hosts: *const *const c_char,
    host_count: c_int,
    port: u16,
    loops: c_int,
    interval_ms: c_int,
    cancel: *mut c_int,
    out: *mut JiyuNetDelivery,
    capacity: c_int,
    progress: JiyuNetRoundProgress,
    user: *mut c_void,
) -> c_int {
    // SAFETY: 参数由调用方按 C ABI 提供，函数内部统一判空与边界。
    unsafe {
        udp::send_tracked(
            payloads,
            payload_count,
            hosts,
            host_count,
            port,
            loops,
            interval_ms,
            cancel,
            out,
            capacity,
            progress,
            user,
        )
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuNetScanARP(
    local_ip: *const u16,
    hosts: *const *const u16,
    host_count: c_int,
    out: *mut JiyuNetHost,
    capacity: c_int,
    progress: JiyuNetProgress,
    user: *mut c_void,
    cancel: *mut c_int,
) -> c_int {
    // SAFETY: 参数由调用方按 C ABI 提供，函数内部统一判空与边界。
    unsafe {
        udp::scan_network_ip(
            local_ip, hosts, host_count, out, capacity, progress, user, cancel,
        )
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuScriptServerStart(
    bind_host: *const c_char,
    port: u16,
    body: *const c_void,
    length: c_int,
    out_port: *mut c_int,
) -> *mut c_void {
    // SAFETY: 直接转发到带路径入口，path 为空表示任意路径。
    unsafe { http::script_server_start(bind_host, port, body, length, out_port) }
}

#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuScriptServerStartEx(
    bind_host: *const c_char,
    port: u16,
    body: *const c_void,
    length: c_int,
    path: *const c_char,
    out_port: *mut c_int,
) -> *mut c_void {
    // SAFETY: 参数由调用方按 C ABI 提供。
    unsafe {
        http::script_server_start_ex(bind_host, port, body, length, path, out_port)
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuScriptServerServed(handle: *mut c_void) -> c_int {
    // SAFETY: handle 来自本模块 Start/StartEx。
    unsafe { http::script_server_served(handle) }
}

#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuScriptServerServedCount(
    handle: *mut c_void,
) -> c_int {
    // SAFETY: handle 来自本模块 Start/StartEx。
    unsafe { http::script_server_served_count(handle) }
}

#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuScriptServerSetBody(
    handle: *mut c_void,
    body: *const c_void,
    length: c_int,
) -> c_int {
    // SAFETY: handle 来自本模块 Start/StartEx。
    unsafe { http::script_server_set_body(handle, body, length) }
}

#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuScriptServerStop(handle: *mut c_void) {
    // SAFETY: handle 来自本模块 Start/StartEx，Stop 后调用方不再使用。
    unsafe {
        http::script_server_stop(handle);
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuFileServerCreate(
    bind_host: *const c_char,
    port: u16,
    token: *const c_char,
    paths: *const *const u16,
    sizes: *const i64,
    count: c_int,
    out_port: *mut c_int,
) -> *mut c_void {
    // SAFETY: 参数由调用方按 C ABI 提供，内部统一判空。
    unsafe {
        http::file_server_create(bind_host, port, token, paths, sizes, count, out_port)
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuFileServerSetScript(
    handle: *mut c_void,
    body: *const c_void,
    length: c_int,
) -> c_int {
    // SAFETY: handle 来自本模块 Create。
    unsafe { http::file_server_set_script(handle, body, length) }
}

#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuFileServerStart(handle: *mut c_void) -> c_int {
    // SAFETY: handle 来自本模块 Create。
    unsafe { http::file_server_start(handle) }
}

#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuFileServerGetStatus(
    handle: *mut c_void,
    status: *mut JiyuFileServerStatus,
) -> c_int {
    // SAFETY: handle 来自本模块 Create，status 由调用方提供。
    unsafe { http::file_server_get_status(handle, status) }
}

#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuFileServerStop(handle: *mut c_void) {
    // SAFETY: handle 来自本模块 Create，Stop 后调用方不再使用。
    unsafe {
        http::file_server_stop(handle);
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuShellServerStart(
    bind_host: *const c_char,
    port: u16,
    out_port: *mut c_int,
) -> *mut c_void {
    // SAFETY: 参数由调用方按 C ABI 提供。
    unsafe { shell::shell_server_start(bind_host, port, out_port) }
}

#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuShellServerConnected(handle: *mut c_void) -> c_int {
    // SAFETY: handle 来自本模块 Start。
    unsafe { shell::shell_server_connected(handle) }
}

#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuShellServerAddress(
    handle: *mut c_void,
    buffer: *mut c_char,
    capacity: c_int,
) -> c_int {
    // SAFETY: handle 来自本模块 Start，buffer 由调用方提供。
    unsafe { shell::shell_server_address(handle, buffer, capacity) }
}

#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuShellServerPoll(
    handle: *mut c_void,
    buffer: *mut c_char,
    capacity: c_int,
) -> c_int {
    // SAFETY: handle 来自本模块 Start，buffer 由调用方提供。
    unsafe { shell::shell_server_poll(handle, buffer, capacity) }
}

#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuShellServerSend(
    handle: *mut c_void,
    text: *const c_char,
    length: c_int,
) -> c_int {
    // SAFETY: handle 来自本模块 Start，text 由调用方提供。
    unsafe { shell::shell_server_send(handle, text, length) }
}

#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuShellServerStop(handle: *mut c_void) {
    // SAFETY: handle 来自本模块 Start，Stop 后调用方不再使用。
    unsafe {
        shell::shell_server_stop(handle);
    }
}
