// SPDX-License-Identifier: MIT
//! NeoJiYuTrainerNet：UDP 批量发送、送达判定、ARP 扫描与临时 HTTP/TCP 服务。
//!
//! 对外保持与旧 C++ 版本完全一致的 C ABI，Python 侧仍通过 ctypes 调用。

// Rust 模块标识符使用小写，用 `#[path]` 保持仓库要求的大驼峰文件名。
#[path = "Server/HttpServer.rs"]
mod http_server;
#[path = "Network/JyUdpAttack.rs"]
mod jy_udp_attack;
#[path = "Common/Logger.rs"]
mod logger;
#[path = "Network/NetAux.rs"]
mod net_aux;
#[path = "Network/NetUtils.rs"]
mod net_utils;
#[path = "Server/ShellServer.rs"]
mod shell_server;

use std::ffi::{c_char, c_int, c_void};

/// 原生日志格式能力：版本 1 表示 per-PID UTF-8 JSONL 与共享 sidecar 锁。
#[unsafe(no_mangle)]
pub extern "system" fn JiyuNetLogFormatVersion() -> c_int {
    1
}

/// 设置网络库 JSONL 写入门槛：0 DEBUG、1 INFO、2 WARNING、3 ERROR。
#[unsafe(no_mangle)]
pub extern "system" fn JiyuNetSetLogLevel(level: c_int) -> c_int {
    logger::set_level(level) as c_int
}

/// 设置原生网络库日志文件路径；空指针或空路径返回 0。
///
/// # Safety
/// `path` 必须是以 NUL 结尾的有效 UTF-16 字符串。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuNetSetLogPath(path: *const u16) -> c_int {
    if path.is_null() {
        return 0;
    }
    let mut len = 0usize;
    // SAFETY: 调用方保证 path 为 NUL 结尾字符串。
    while unsafe { *path.add(len) } != 0 {
        len += 1;
    }
    if len == 0 {
        return 0;
    }
    // SAFETY: 已确认长度，slice 仅在调用期间使用。
    let slice = unsafe { std::slice::from_raw_parts(path, len) };
    logger::set_output_file(slice) as c_int
}

/// 进度回调：参数为已完成项数、总项数与调用方传入的上下文指针。
pub type JiyuNetProgress = Option<unsafe extern "system" fn(c_int, c_int, *mut c_void)>;
/// 发现主机回调：参数为 IP、MAC（UTF-16 字符串）与调用方传入的上下文指针。
pub type JiyuNetHostFound =
    Option<unsafe extern "system" fn(*const u16, *const u16, *mut c_void)>;
/// 轮次进度回调：参数为已完成轮数、总轮数与调用方传入的上下文指针。
pub type JiyuNetRoundProgress =
    Option<unsafe extern "system" fn(c_int, c_int, *mut c_void)>;

/// 扫描结果：IPv4 与 MAC 的 UTF-16 字符串，均以 NUL 结尾。
#[repr(C)]
pub struct JiyuNetHost {
    pub ip: [u16; 16],
    pub mac: [u16; 18],
}

/// 单个目标的送达结果：主机字符串、发送数、状态码与说明。
#[repr(C)]
pub struct JiyuNetDelivery {
    pub host: [u8; 16],
    pub sent: c_int,
    pub state: c_int,
    pub detail: [u8; 128],
}

/// 一条待发送报文：数据缓冲区指针与字节长度。
#[repr(C)]
#[derive(Clone, Copy)]
pub struct JiyuNetPayload {
    pub data: *const c_void,
    pub length: c_int,
}

/// 文件服务状态：当前阶段、已服务次数、已发送字节数与错误码。
#[repr(C)]
pub struct JiyuFileServerStatus {
    pub requested_stage: c_int,
    pub served_count: c_int,
    pub bytes_sent: i64,
    pub error_code: c_int,
}

static VERSION: [u16; 4] = [b'1' as u16, b'.' as u16, b'0' as u16, 0];

/// 返回原生网络库版本号（UTF-16、NUL 结尾的静态字符串）。
///
/// 返回静态只读指针，调用方不得写入或释放。
#[unsafe(no_mangle)]
pub extern "system" fn JiyuNetVersion() -> *const u16 {
    VERSION.as_ptr()
}

/// 按轮次与间隔向多个 IPv4 目标发送同一组报文。
///
/// # Safety
/// `payloads` 至少有 `payload_count` 个元素；`hosts` 至少有 `host_count`
/// 个 NUL 结尾 IPv4 字符串指针；`cancel` 可为空，非空时须指向有效 `int`。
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
        jy_udp_attack::send_batch(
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

/// 向多个目标发送报文，并逐目标返回送达判定结果。
///
/// # Safety
/// 参数要求同 `JiyuNetSendBatch`；`out` 至少有 `capacity` 个可写元素；
/// `progress` 可为空，非空时在发送过程中调用，`user` 须在调用期间有效。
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
        jy_udp_attack::send_tracked(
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

/// 探测局域网主机并返回 IPv4 与 MAC 地址（兼容旧导出，不流式上报）。
///
/// # Safety
/// `local_ip` 可为空或指向 NUL 结尾的 UTF-16 IPv4 字符串；`hosts` 至少有
/// `host_count` 个可空指针，非空元素须为 NUL 结尾 UTF-16 IPv4 字符串；
/// `out` 至少有 `capacity` 个可写元素；`cancel` 非空时须指向有效 `int`；
/// `progress` 可能在多个工作线程并发调用，须保证线程安全，`user` 在调用期间有效。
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
        jy_udp_attack::scan_network_ip(
            local_ip, hosts, host_count, out, capacity, progress, user, cancel,
        )
    }
}

/// 探测局域网主机并逐个回调发现的主机，结果同时写回 `out`。
///
/// # Safety
/// 参数要求同 `JiyuNetScanARP`；`host_found` 可为空，非空时可能被快速扫描
/// 路径或回退路径调用，`user` 在调用期间有效。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuNetScanARPEx(
    local_ip: *const u16,
    hosts: *const *const u16,
    host_count: c_int,
    out: *mut JiyuNetHost,
    capacity: c_int,
    progress: JiyuNetProgress,
    host_found: JiyuNetHostFound,
    user: *mut c_void,
    cancel: *mut c_int,
) -> c_int {
    // SAFETY: 参数由调用方按 C ABI 提供，函数内部统一判空与边界。
    unsafe {
        jy_udp_attack::scan_network_ip_stream(
            local_ip, hosts, host_count, out, capacity, progress, host_found, user,
            cancel,
        )
    }
}

/// 在指定地址和端口启动任意路径的脚本服务。
///
/// # Safety
/// `bind_host` 可为空或指向 NUL 结尾 IPv4 字节串；`body` 至少有 `length`
/// 个可读字节；`out_port` 不能为空且须指向可写 `int`。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuScriptServerStart(
    bind_host: *const c_char,
    port: u16,
    body: *const c_void,
    length: c_int,
    out_port: *mut c_int,
) -> *mut c_void {
    // SAFETY: 直接转发到带路径入口，path 为空表示任意路径。
    unsafe { http_server::script_server_start(bind_host, port, body, length, out_port) }
}

/// 在指定地址、端口与路径上启动脚本服务。
///
/// # Safety
/// 参数要求同 `JiyuScriptServerStart`；`path` 可为空或指向 NUL 结尾路径字节串。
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
        http_server::script_server_start_ex(
            bind_host, port, body, length, path, out_port,
        )
    }
}

/// 查询脚本服务是否已成功响应过请求，返回 0 或 1。
///
/// # Safety
/// `handle` 必须为空，或为脚本服务 Start/StartEx 返回且尚未 Stop 的句柄。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuScriptServerServed(handle: *mut c_void) -> c_int {
    // SAFETY: handle 来自本模块 Start/StartEx。
    unsafe { http_server::script_server_served(handle) }
}

/// 查询按客户端 IP 去重后已取走脚本的不同客户端数量。
///
/// # Safety
/// `handle` 必须为空，或为脚本服务 Start/StartEx 返回且尚未 Stop 的句柄。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuScriptServerServedCount(
    handle: *mut c_void,
) -> c_int {
    // SAFETY: handle 来自本模块 Start/StartEx。
    unsafe { http_server::script_server_served_count(handle) }
}

/// 替换脚本服务当前返回的脚本文本。
///
/// # Safety
/// `handle` 必须为空或为脚本服务 Start/StartEx 返回的有效句柄；
/// `body` 不能为空，至少有 `length` 个可读字节（`length` 不得为负）。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuScriptServerSetBody(
    handle: *mut c_void,
    body: *const c_void,
    length: c_int,
) -> c_int {
    // SAFETY: handle 来自本模块 Start/StartEx。
    unsafe { http_server::script_server_set_body(handle, body, length) }
}

/// 停止脚本服务并释放句柄。
///
/// # Safety
/// `handle` 必须为空，或为脚本服务 Start/StartEx 返回且尚未 Stop 的句柄；
/// 调用后不得再使用该句柄。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuScriptServerStop(handle: *mut c_void) {
    // SAFETY: handle 来自本模块 Start/StartEx，Stop 后调用方不再使用。
    unsafe {
        http_server::script_server_stop(handle);
    }
}

/// 创建文件服务并监听指定地址与端口，返回句柄与监听端口。
///
/// # Safety
/// `bind_host` 可为空或指向 NUL 结尾 IPv4 字节串；`token` 须指向 NUL 结尾
/// 字节串；`paths` 与 `sizes` 至少有 `count` 个元素，`paths` 的元素可为空，
/// 非空时须为 NUL 结尾 UTF-16 路径；`out_port` 不能为空。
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
        http_server::file_server_create(
            bind_host, port, token, paths, sizes, count, out_port,
        )
    }
}

/// 设置文件服务在脚本阶段返回的脚本文本。
///
/// # Safety
/// `handle` 必须为空或为 FileServerCreate 返回的有效句柄；`body` 不能为空，
/// 至少有 `length` 个可读字节（`length` 不得为负）。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuFileServerSetScript(
    handle: *mut c_void,
    body: *const c_void,
    length: c_int,
) -> c_int {
    // SAFETY: handle 来自本模块 Create。
    unsafe { http_server::file_server_set_script(handle, body, length) }
}

/// 开始处理文件服务连接并在脚本与文件阶段间推进。
///
/// # Safety
/// `handle` 必须为空，或为 FileServerCreate 返回且尚未 Stop 的句柄。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuFileServerStart(handle: *mut c_void) -> c_int {
    // SAFETY: handle 来自本模块 Create。
    unsafe { http_server::file_server_start(handle) }
}

/// 读取文件服务器的阶段、计数、字节数与错误码。
///
/// # Safety
/// `handle` 必须为空或为 FileServerCreate 返回的有效句柄；`status` 须指向
/// 可写的 `JiyuFileServerStatus`。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuFileServerGetStatus(
    handle: *mut c_void,
    status: *mut JiyuFileServerStatus,
) -> c_int {
    // SAFETY: handle 来自本模块 Create，status 由调用方提供。
    unsafe { http_server::file_server_get_status(handle, status) }
}

/// 停止文件服务并释放句柄。
///
/// # Safety
/// `handle` 必须为空，或为 FileServerCreate 返回且尚未 Stop 的句柄；
/// 调用后不得再使用该句柄。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuFileServerStop(handle: *mut c_void) {
    // SAFETY: handle 来自本模块 Create，Stop 后调用方不再使用。
    unsafe {
        http_server::file_server_stop(handle);
    }
}

/// 启动反弹终端 TCP 服务并返回句柄与监听端口。
///
/// # Safety
/// `bind_host` 可为空或指向 NUL 结尾 IPv4 字节串；`out_port` 不能为空且须
/// 指向可写 `int`。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuShellServerStart(
    bind_host: *const c_char,
    port: u16,
    out_port: *mut c_int,
) -> *mut c_void {
    // SAFETY: 参数由调用方按 C ABI 提供。
    unsafe { shell_server::shell_server_start(bind_host, port, out_port) }
}

/// 查询反弹终端当前是否有客户端连接，返回 0 或 1。
///
/// # Safety
/// `handle` 必须为空，或为 ShellServerStart 返回且尚未 Stop 的句柄。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuShellServerConnected(handle: *mut c_void) -> c_int {
    // SAFETY: handle 来自本模块 Start。
    unsafe { shell_server::shell_server_connected(handle) }
}

/// 读取当前客户端地址写入调用方缓冲区，返回写入长度。
///
/// # Safety
/// `handle` 必须为空或为 ShellServerStart 返回的有效句柄；`buffer` 须指向
/// 至少 `capacity` 个可写字节，`capacity` 为正数。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuShellServerAddress(
    handle: *mut c_void,
    buffer: *mut c_char,
    capacity: c_int,
) -> c_int {
    // SAFETY: handle 来自本模块 Start，buffer 由调用方提供。
    unsafe { shell_server::shell_server_address(handle, buffer, capacity) }
}

/// 取出并清空已收到的终端输出写入缓冲区，返回写入字节数。
///
/// # Safety
/// `handle` 必须为空或为 ShellServerStart 返回的有效句柄；`buffer` 须指向
/// 至少 `capacity` 个可写字节，`capacity` 为正数。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuShellServerPoll(
    handle: *mut c_void,
    buffer: *mut c_char,
    capacity: c_int,
) -> c_int {
    // SAFETY: handle 来自本模块 Start，buffer 由调用方提供。
    unsafe { shell_server::shell_server_poll(handle, buffer, capacity) }
}

/// 向当前连接的客户端发送终端输入字节，返回实际发送字节数。
///
/// # Safety
/// `handle` 必须为空或为 ShellServerStart 返回的有效句柄；`text` 不能为空，
/// 至少有 `length` 个可读字节（`length` 不得为负）。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuShellServerSend(
    handle: *mut c_void,
    text: *const c_char,
    length: c_int,
) -> c_int {
    // SAFETY: handle 来自本模块 Start，text 由调用方提供。
    unsafe { shell_server::shell_server_send(handle, text, length) }
}

/// 停止反弹终端服务并释放句柄。
///
/// # Safety
/// `handle` 必须为空，或为 ShellServerStart 返回且尚未 Stop 的句柄；
/// 调用后不得再使用该句柄。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuShellServerStop(handle: *mut c_void) {
    // SAFETY: handle 来自本模块 Start，Stop 后调用方不再使用。
    unsafe {
        shell_server::shell_server_stop(handle);
    }
}

/// 校验发送端 IPv4 并写出规范化文本，成功返回 1。
///
/// # Safety
/// `value` 为 C 字符串；`out` 至少可写 `capacity` 字节。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuNetNormalizeListenIpv4(
    value: *const c_char,
    out: *mut c_char,
    capacity: c_int,
) -> c_int {
    // SAFETY: 字符串与输出缓冲区按调用方契约提供。
    unsafe { net_aux::normalize_listen_ipv4(value, out, capacity) }
}

/// 统计目标地址数量，返回 0 成功、1 空输入、2 格式错误。
///
/// # Safety
/// `ip` 为 C 字符串；`out_count` 可空或可写。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuNetTargetCount(
    ip: *const c_char,
    out_count: *mut c_int,
) -> c_int {
    // SAFETY: 输入指针与输出指针按契约提供。
    unsafe { net_aux::target_count(ip, out_count) }
}

/// 枚举目标地址，逐项回调 ASCII IPv4 文本。
///
/// # Safety
/// `ip` 为 C 字符串；`callback` 可为空；`context` 原样传出。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuNetTargetEnumerate(
    ip: *const c_char,
    callback: net_aux::NetStringCallback,
    context: *mut c_void,
) -> c_int {
    // SAFETY: 输入指针、回调与上下文按契约提供。
    unsafe { net_aux::target_enumerate(ip, callback, context) }
}

/// 展开扫描起止地址，返回 0 或 1..4 的错误分类。
///
/// # Safety
/// 两个输入均为 C 字符串；`callback` 可为空；`context` 原样传出。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuNetExpandRange(
    start: *const c_char,
    end: *const c_char,
    callback: net_aux::NetStringCallback,
    context: *mut c_void,
) -> c_int {
    // SAFETY: 输入指针、回调与上下文按契约提供。
    unsafe { net_aux::expand_range(start, end, callback, context) }
}

/// 探测目标电脑可回连的本机 IPv4，成功写出文本并返回 1。
///
/// # Safety
/// `target` 可为空或 C 字符串；`out` 至少可写 `capacity` 字节。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuNetDetectLocalIp(
    target: *const c_char,
    out: *mut c_char,
    capacity: c_int,
) -> c_int {
    // SAFETY: 输入与输出缓冲区按调用方契约提供。
    unsafe { net_aux::detect_local_ip(target, out, capacity) }
}

/// 批量探测主机 ICMP 可达性，逐项写 1/0 结果，无效地址写 -1。
///
/// # Safety
/// `hosts` 至少包含 `count` 个 C 字符串指针；`results` 至少可写 `count` 字节。
#[unsafe(no_mangle)]
pub unsafe extern "system" fn JiyuNetPingHosts(
    hosts: *const *const c_char,
    count: c_int,
    timeout_ms: u32,
    results: *mut i8,
) -> c_int {
    // SAFETY: 指针数组与结果缓冲区按契约提供。
    unsafe { net_aux::ping_hosts(hosts, count, timeout_ms, results) }
}
