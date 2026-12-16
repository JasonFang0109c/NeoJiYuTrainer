// Win32/Winsock 的最小 FFI 封装，只暴露本模块真正用到的 API。

use std::ffi::{c_char, c_int, c_void};
use std::mem::{self, MaybeUninit};
use std::ptr;

pub type Socket = usize;

pub const INVALID_SOCKET: Socket = !0usize;
pub const SOCKET_ERROR: c_int = -1;
pub const INVALID_HANDLE_VALUE: isize = -1;

pub const AF_INET: c_int = 2;
pub const SOCK_STREAM: c_int = 1;
pub const SOCK_DGRAM: c_int = 2;
pub const IPPROTO_TCP: c_int = 6;
pub const IPPROTO_UDP: c_int = 17;
pub const SOL_SOCKET: c_int = 0xFFFF;
pub const SO_REUSEADDR: c_int = 0x0004;
pub const SO_SNDBUF: c_int = 0x1001;
pub const SO_SNDTIMEO: c_int = 0x1005;
pub const SO_RCVTIMEO: c_int = 0x1006;
pub const SD_BOTH: c_int = 2;

pub const WSAECONNRESET: c_int = 10054;
pub const WSAECONNREFUSED: c_int = 10061;
pub const WSAETIMEDOUT: c_int = 10060;
pub const WSAEWOULDBLOCK: c_int = 10035;

const FD_SETSIZE: usize = 64;
const ERROR_INSUFFICIENT_BUFFER: u32 = 122;
const FORMAT_MESSAGE_FROM_SYSTEM: u32 = 0x0000_1000;
const FORMAT_MESSAGE_IGNORE_INSERTS: u32 = 0x0000_0200;

#[repr(C)]
struct Wsadata {
    w_version: u16,
    w_high_version: u16,
    sz_description: [u8; 257],
    sz_system_status: [u8; 129],
    i_max_sockets: u16,
    i_max_udp_dg: u16,
    lp_vendor_info: *mut c_char,
}

#[repr(C)]
#[derive(Clone, Copy, Default)]
pub struct SockAddrIn {
    pub sin_family: u16,
    pub sin_port: u16,
    pub sin_addr: u32,
    pub sin_zero: [u8; 8],
}

#[repr(C)]
#[derive(Clone, Copy, Default)]
pub struct Timeval {
    pub tv_sec: i32,
    pub tv_usec: i32,
}

#[repr(C)]
pub struct FdSet {
    count: u32,
    array: [Socket; FD_SETSIZE],
}

impl FdSet {
    pub fn new() -> Self {
        Self {
            count: 0,
            array: [0; FD_SETSIZE],
        }
    }

    pub fn add(&mut self, socket: Socket) {
        if (self.count as usize) < FD_SETSIZE {
            self.array[self.count as usize] = socket;
            self.count += 1;
        }
    }

    pub fn contains(&self, socket: Socket) -> bool {
        self.array[..self.count as usize].contains(&socket)
    }
}

#[link(name = "ws2_32")]
unsafe extern "system" {
    fn WSAStartup(version_requested: u16, data: *mut Wsadata) -> c_int;
    fn WSACleanup() -> c_int;
    fn WSAGetLastError() -> c_int;
    fn socket(af: c_int, socket_type: c_int, protocol: c_int) -> Socket;
    fn closesocket(socket: Socket) -> c_int;
    fn shutdown(socket: Socket, how: c_int) -> c_int;
    fn bind(socket: Socket, name: *const c_void, namelen: c_int) -> c_int;
    fn listen(socket: Socket, backlog: c_int) -> c_int;
    fn accept(socket: Socket, addr: *mut c_void, addrlen: *mut c_int) -> Socket;
    fn getsockname(socket: Socket, name: *mut c_void, namelen: *mut c_int) -> c_int;
    fn setsockopt(
        socket: Socket,
        level: c_int,
        optname: c_int,
        optval: *const c_char,
        optlen: c_int,
    ) -> c_int;
    fn connect(socket: Socket, name: *const c_void, namelen: c_int) -> c_int;
    fn send(socket: Socket, buf: *const c_char, len: c_int, flags: c_int) -> c_int;
    fn sendto(
        socket: Socket,
        buf: *const c_char,
        len: c_int,
        flags: c_int,
        to: *const c_void,
        tolen: c_int,
    ) -> c_int;
    fn recv(socket: Socket, buf: *mut c_char, len: c_int, flags: c_int) -> c_int;
    fn select(
        nfds: c_int,
        readfds: *mut FdSet,
        writefds: *mut FdSet,
        exceptfds: *mut FdSet,
        timeout: *const Timeval,
    ) -> c_int;
    fn InetPtonW(family: c_int, src: *const u16, dst: *mut c_void) -> c_int;
}

#[link(name = "iphlpapi")]
unsafe extern "system" {
    fn SendARP(dest: u32, src: u32, mac: *mut c_void, len: *mut u32) -> u32;
    fn GetIpNetTable(table: *mut c_void, size: *mut u32, order: i32) -> u32;
    fn IcmpCreateFile() -> isize;
    fn IcmpCloseHandle(handle: isize) -> i32;
    fn IcmpSendEcho(
        handle: isize,
        dest: u32,
        request_data: *const c_void,
        request_size: u16,
        request_options: *const c_void,
        reply_buffer: *mut c_void,
        reply_size: u32,
        timeout: u32,
    ) -> u32;
}

#[link(name = "kernel32")]
unsafe extern "system" {
    fn Sleep(ms: u32);
    fn GetTickCount64() -> u64;
    fn FormatMessageA(
        flags: u32,
        source: *const c_void,
        message_id: u32,
        language_id: u32,
        buffer: *mut c_char,
        size: u32,
        args: *const *const c_void,
    ) -> u32;
}

/// 一次 WSAStartup/WsaCleanup 配对；随所属对象或调用结束自动释放。
pub struct WsaSession;

impl WsaSession {
    pub fn start() -> Option<Self> {
        let mut data = MaybeUninit::<Wsadata>::zeroed();
        // SAFETY: data 指向本栈上未初始化的 WSADATA，WSAStartup 会完整写入。
        let result = unsafe { WSAStartup(0x0202, data.as_mut_ptr()) };
        if result == 0 { Some(Self) } else { None }
    }
}

impl Drop for WsaSession {
    fn drop(&mut self) {
        // SAFETY: WsaSession 只在 WSAStartup 成功后创建，成对调用 WSACleanup。
        unsafe {
            WSACleanup();
        }
    }
}

pub fn last_wsa_error() -> c_int {
    // SAFETY: 读取当前线程的 Winsock 错误码。
    unsafe { WSAGetLastError() }
}

pub fn is_port_unreachable(error: c_int) -> bool {
    error == WSAECONNRESET || error == WSAECONNREFUSED
}

pub fn is_canceled(cancel_addr: usize) -> bool {
    if cancel_addr == 0 {
        return false;
    }
    // SAFETY: cancel 指向调用方在调用期间保持有效的 LONG，按 volatile 读取。
    unsafe { ptr::read_volatile(cancel_addr as *const c_int) != 0 }
}

pub fn sleep_ms(ms: u32) {
    // SAFETY: Sleep 不涉及指针。
    unsafe {
        Sleep(ms);
    }
}

pub fn tick_count64() -> u64 {
    // SAFETY: 无参数系统调用。
    unsafe { GetTickCount64() }
}

pub fn send_all_bytes(socket: Socket, data: &[u8]) -> bool {
    if socket == INVALID_SOCKET {
        return false;
    }
    if data.is_empty() {
        return true;
    }
    let mut sent = 0usize;
    while sent < data.len() {
        let remaining = match c_int::try_from(data.len() - sent) {
            Ok(value) => value,
            Err(_) => return false,
        };
        // SAFETY: data 在本调用期间有效，偏移不超过长度。
        let result = unsafe {
            send(
                socket,
                data.as_ptr().add(sent) as *const c_char,
                remaining,
                0,
            )
        };
        if result <= 0 {
            return false;
        }
        sent += result as usize;
    }
    true
}

pub unsafe fn send_all_raw(socket: Socket, data: *const u8, length: c_int) -> bool {
    if socket == INVALID_SOCKET || length < 0 || (data.is_null() && length > 0) {
        return false;
    }
    if length == 0 {
        return true;
    }
    // SAFETY: 调用方保证 data 指向 length 字节的有效内存。
    let bytes = unsafe { std::slice::from_raw_parts(data, length as usize) };
    send_all_bytes(socket, bytes)
}

pub unsafe fn parse_ipv4_a(host: *const c_char) -> Option<u32> {
    if host.is_null() {
        return None;
    }
    // SAFETY: host 为调用方传入的 NUL 结尾 IPv4 字符串。
    let bytes = unsafe { copy_c_string_bytes(host) };
    let mut wide: Vec<u16> = bytes.into_iter().map(u16::from).collect();
    wide.push(0);
    let mut addr = 0u32;
    // SAFETY: wide 是 NUL 结尾宽字符串。
    let ok = unsafe { InetPtonW(AF_INET, wide.as_ptr(), &mut addr as *mut u32 as *mut c_void) };
    (ok == 1).then_some(addr)
}

pub unsafe fn parse_ipv4_w(host: *const u16) -> u32 {
    if host.is_null() {
        return 0;
    }
    let mut addr = 0u32;
    // SAFETY: host 为调用方传入的宽字符 IPv4 字符串。
    let ok = unsafe { InetPtonW(AF_INET, host, &mut addr as *mut u32 as *mut c_void) };
    if ok == 1 { addr } else { 0 }
}

unsafe fn set_socket_option_i32(socket: Socket, name: c_int, value: i32) {
    // SAFETY: value 在调用期间有效，长度与 setsockopt 要求一致。
    unsafe {
        setsockopt(
            socket,
            SOL_SOCKET,
            name,
            &value as *const i32 as *const c_char,
            mem::size_of::<i32>() as c_int,
        );
    }
}

pub fn set_reuse_addr(socket: Socket) {
    // SAFETY: socket 为有效套接字；忽略 setsockopt 失败，与上游一致。
    unsafe {
        set_socket_option_i32(socket, SO_REUSEADDR, 1);
    }
}

pub fn set_send_buffer(socket: Socket, bytes: i32) {
    // SAFETY: 同上。
    unsafe {
        set_socket_option_i32(socket, SO_SNDBUF, bytes);
    }
}

pub fn set_socket_timeout(socket: Socket, name: c_int, timeout_ms: i32) {
    // SAFETY: 同上。
    unsafe {
        set_socket_option_i32(socket, name, timeout_ms);
    }
}

pub fn close_socket(socket: Socket) {
    if socket != INVALID_SOCKET {
        // SAFETY: 仅关闭由本模块创建且尚未关闭的套接字。
        unsafe {
            closesocket(socket);
        }
    }
}

pub fn shutdown_socket(socket: Socket) {
    if socket != INVALID_SOCKET {
        // SAFETY: shutdown 对已关闭套接字只会返回错误，不造成内存问题。
        unsafe {
            shutdown(socket, SD_BOTH);
        }
    }
}

/// 创建监听全部/指定 IPv4 地址的 TCP 套接字，返回 (套接字, 实际端口)。
pub unsafe fn create_tcp_listener(
    bind_host: *const c_char,
    port: u16,
) -> Option<(Socket, u16)> {
    // SAFETY: 调用方已创建 WsaSession。
    let listener = unsafe { socket(AF_INET, SOCK_STREAM, IPPROTO_TCP) };
    if listener == INVALID_SOCKET {
        return None;
    }
    // SAFETY: listener 是刚创建的有效套接字。
    unsafe {
        set_socket_option_i32(listener, SO_REUSEADDR, 1);
    }
    let mut address = SockAddrIn {
        sin_family: AF_INET as u16,
        sin_port: port.to_be(),
        sin_addr: 0,
        sin_zero: [0; 8],
    };
    if !bind_host.is_null() {
        // SAFETY: bind_host 是调用方传入的 NUL 结尾字符串。
        let Some(parsed) = (unsafe { parse_ipv4_a(bind_host) }) else {
            close_socket(listener);
            return None;
        };
        address.sin_addr = parsed;
    }
    let addr_len = mem::size_of::<SockAddrIn>() as c_int;
    // SAFETY: address 布局与 sockaddr_in 一致。
    let bind_result = unsafe {
        bind(
            listener,
            &address as *const SockAddrIn as *const c_void,
            addr_len,
        )
    };
    if bind_result == SOCKET_ERROR {
        close_socket(listener);
        return None;
    }
    // SAFETY: 同上。
    if unsafe { listen(listener, 8) } == SOCKET_ERROR {
        close_socket(listener);
        return None;
    }
    let mut actual = SockAddrIn::default();
    let mut actual_len = addr_len;
    // SAFETY: actual 可写且长度正确。
    if unsafe {
        getsockname(
            listener,
            &mut actual as *mut SockAddrIn as *mut c_void,
            &mut actual_len,
        )
    } == SOCKET_ERROR
    {
        close_socket(listener);
        return None;
    }
    Some((listener, u16::from_be(actual.sin_port)))
}

pub unsafe fn select_read(
    sockets: &[Socket],
    timeout_ms: i32,
) -> (c_int, FdSet) {
    let mut set = FdSet::new();
    for &socket in sockets {
        set.add(socket);
    }
    let timeout = Timeval {
        tv_sec: 0,
        tv_usec: timeout_ms.saturating_mul(1000),
    };
    // SAFETY: set 与 timeout 在调用期间有效。
    let ready = unsafe {
        select(
            0,
            &mut set,
            ptr::null_mut(),
            ptr::null_mut(),
            &timeout,
        )
    };
    (ready, set)
}

pub unsafe fn recv_byte(socket: Socket) -> c_int {
    let mut byte = 0u8;
    // SAFETY: byte 可写，长度 1。
    unsafe { recv(socket, &mut byte as *mut u8 as *mut c_char, 1, 0) }
}

pub unsafe fn recv_into(socket: Socket, buffer: &mut [u8]) -> c_int {
    if buffer.is_empty() {
        return 0;
    }
    let length = match c_int::try_from(buffer.len()) {
        Ok(value) => value,
        Err(_) => return SOCKET_ERROR,
    };
    // SAFETY: buffer 可写且长度与 length 一致。
    unsafe { recv(socket, buffer.as_mut_ptr() as *mut c_char, length, 0) }
}

pub unsafe fn accept_client(listener: Socket, peer: &mut SockAddrIn) -> Socket {
    let mut length = mem::size_of::<SockAddrIn>() as c_int;
    // SAFETY: peer 可写，length 指向正确大小。
    unsafe {
        accept(
            listener,
            peer as *mut SockAddrIn as *mut c_void,
            &mut length,
        )
    }
}

pub unsafe fn connect_socket(socket: Socket, dest: &SockAddrIn) -> c_int {
    // SAFETY: dest 为 sockaddr_in 布局。
    unsafe {
        connect(
            socket,
            dest as *const SockAddrIn as *const c_void,
            mem::size_of::<SockAddrIn>() as c_int,
        )
    }
}

pub unsafe fn send_bytes(socket: Socket, data: &[u8]) -> c_int {
    let length = match c_int::try_from(data.len()) {
        Ok(value) => value,
        Err(_) => return SOCKET_ERROR,
    };
    // SAFETY: data 在调用期间有效。
    unsafe { send(socket, data.as_ptr() as *const c_char, length, 0) }
}

pub unsafe fn send_to(socket: Socket, data: &[u8], dest: &SockAddrIn) -> c_int {
    let length = match c_int::try_from(data.len()) {
        Ok(value) => value,
        Err(_) => return SOCKET_ERROR,
    };
    // SAFETY: data 与 dest 在调用期间有效。
    unsafe {
        sendto(
            socket,
            data.as_ptr() as *const c_char,
            length,
            0,
            dest as *const SockAddrIn as *const c_void,
            mem::size_of::<SockAddrIn>() as c_int,
        )
    }
}

pub fn create_udp_socket(session_started: bool) -> Socket {
    let _ = session_started;
    // SAFETY: 调用方已启动 Winsock。
    unsafe { socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP) }
}

pub unsafe fn get_mac_by_ip(ip: *const u16, src_ip: u32, mac: &mut [u8; 6]) -> bool {
    if ip.is_null() {
        return false;
    }
    let mut address = 0u32;
    // SAFETY: ip 是宽字符 IPv4 字符串。
    let parsed = unsafe { InetPtonW(AF_INET, ip, &mut address as *mut u32 as *mut c_void) };
    if parsed != 1 {
        return false;
    }
    let mut mac_words = [0u32; 2];
    let mut length = 6u32;
    // SAFETY: SendARP 写入最多 8 字节的 mac_words，长度受 length 限制。
    let result = unsafe {
        SendARP(
            address,
            src_ip,
            mac_words.as_mut_ptr() as *mut c_void,
            &mut length,
        )
    };
    if result != 0 || length == 0 || length > 6 {
        return false;
    }
    let bytes = unsafe {
        std::slice::from_raw_parts(mac_words.as_ptr() as *const u8, length as usize)
    };
    let all_zero = bytes.iter().all(|&byte| byte == 0);
    mac[..bytes.len()].copy_from_slice(bytes);
    !all_zero
}

/// 读取系统 ARP 缓存中的已解析 IPv4 地址集合。
pub fn read_arp_cache() -> std::collections::HashSet<u32> {
    let mut addresses = std::collections::HashSet::new();
    let mut size = 0u32;
    // SAFETY: 查询所需缓冲区大小。
    let first = unsafe { GetIpNetTable(ptr::null_mut(), &mut size, 0) };
    if first != ERROR_INSUFFICIENT_BUFFER || size == 0 {
        return addresses;
    }
    let mut buffer = vec![0u8; size as usize];
    // SAFETY: buffer 长度为系统返回的大小。
    let result = unsafe {
        GetIpNetTable(
            buffer.as_mut_ptr() as *mut c_void,
            &mut size,
            1,
        )
    };
    if result != 0 {
        return addresses;
    }
    let raw = buffer.as_slice();
    if raw.len() < 4 {
        return addresses;
    }
    let count = u32::from_ne_bytes([raw[0], raw[1], raw[2], raw[3]]) as usize;
    for index in 0..count {
        let offset = 4 + index * 24;
        if offset + 24 > raw.len() {
            break;
        }
        let physical_len = u32::from_ne_bytes([
            raw[offset + 4],
            raw[offset + 5],
            raw[offset + 6],
            raw[offset + 7],
        ]);
        let address = u32::from_ne_bytes([
            raw[offset + 16],
            raw[offset + 17],
            raw[offset + 18],
            raw[offset + 19],
        ]);
        let kind = u32::from_ne_bytes([
            raw[offset + 20],
            raw[offset + 21],
            raw[offset + 22],
            raw[offset + 23],
        ]);
        if physical_len == 0 || kind == 2 {
            continue;
        }
        let mut all_zero = true;
        for byte in raw[offset + 8..offset + 16]
            .iter()
            .take(physical_len.min(8) as usize)
        {
            if *byte != 0 {
                all_zero = false;
            }
        }
        if !all_zero {
            addresses.insert(address);
        }
    }
    addresses
}

/// 打开一次 IcmpSendEcho 句柄，失败返回 None。
pub unsafe fn icmp_open() -> Option<isize> {
    // SAFETY: IcmpCreateFile 无参数。
    let handle = unsafe { IcmpCreateFile() };
    if handle == 0 || handle == INVALID_HANDLE_VALUE {
        None
    } else {
        Some(handle)
    }
}

pub unsafe fn icmp_close(handle: isize) {
    // SAFETY: handle 由 icmp_open 创建且只关闭一次。
    unsafe {
        IcmpCloseHandle(handle);
    }
}

/// 用已打开的 Icmp 句柄发送一次回显并检查回复状态。
pub unsafe fn icmp_echo_with_handle(handle: isize, address: u32, timeout_ms: u32) -> bool {
    let payload = b"NeoJiYuTrainer";
    let mut reply = [0u8; 512];
    // SAFETY: payload 与 reply 在调用期间有效，handle 由调用方保证有效。
    let count = unsafe {
        IcmpSendEcho(
            handle,
            address,
            payload.as_ptr() as *const c_void,
            payload.len() as u16,
            ptr::null(),
            reply.as_mut_ptr() as *mut c_void,
            reply.len() as u32,
            timeout_ms,
        )
    };
    if count == 0 {
        return false;
    }
    let status = u32::from_ne_bytes([reply[4], reply[5], reply[6], reply[7]]);
    status == 0
}

pub fn format_wsa_error(code: c_int, detail: &mut [u8; 128]) {
    detail.fill(0);
    let mut message = [0u8; 256];
    // SAFETY: message 可写，长度与 FormatMessageA 参数一致。
    let length = unsafe {
        FormatMessageA(
            FORMAT_MESSAGE_FROM_SYSTEM | FORMAT_MESSAGE_IGNORE_INSERTS,
            ptr::null(),
            code as u32,
            0,
            message.as_mut_ptr() as *mut c_char,
            message.len() as u32,
            ptr::null(),
        )
    } as usize;
    let mut trim_end = length.min(message.len());
    while trim_end > 0
        && (message[trim_end - 1] == b'\r' || message[trim_end - 1] == b'\n')
    {
        trim_end -= 1;
    }
    let prefix = format!("error {code}");
    let mut text = prefix.into_bytes();
    if trim_end > 0 {
        text.extend_from_slice(b": ");
        text.extend_from_slice(&message[..trim_end]);
    }
    copy_detail(detail, &text);
}

pub fn set_detail(detail: &mut [u8; 128], text: &[u8]) {
    detail.fill(0);
    copy_detail(detail, text);
}

fn copy_detail(detail: &mut [u8; 128], text: &[u8]) {
    let length = text.len().min(detail.len() - 1);
    detail[..length].copy_from_slice(&text[..length]);
}

/// 把 C 字符串截断复制到固定字节数组，目标剩余部分清零。
pub unsafe fn copy_c_string_truncated<const N: usize>(
    destination: &mut [u8; N],
    source: *const c_char,
) {
    destination.fill(0);
    if source.is_null() {
        return;
    }
    for (index, slot) in destination.iter_mut().take(N - 1).enumerate() {
        // SAFETY: source 为 NUL 结尾字符串，读取到 NUL 即停止。
        let byte = unsafe { *source.add(index) as u8 };
        if byte == 0 {
            break;
        }
        *slot = byte;
    }
}

/// 复制 NUL 结尾宽字符串（包含结尾 NUL）。
pub unsafe fn copy_wide_string(source: *const u16) -> Vec<u16> {
    let mut result = Vec::new();
    if source.is_null() {
        return result;
    }
    for index in 0..32768usize {
        // SAFETY: 调用方保证 source 是 NUL 结尾宽字符串。
        let value = unsafe { *source.add(index) };
        result.push(value);
        if value == 0 {
            return result;
        }
    }
    result.push(0);
    result
}

/// 复制 NUL 结尾字节字符串（不含结尾 NUL）。
pub unsafe fn copy_c_string_bytes(source: *const c_char) -> Vec<u8> {
    let mut result = Vec::new();
    if source.is_null() {
        return result;
    }
    for index in 0..65536usize {
        // SAFETY: 调用方保证 source 是 NUL 结尾字符串。
        let value = unsafe { *source.add(index) as u8 };
        if value == 0 {
            return result;
        }
        result.push(value);
    }
    result
}

pub fn format_peer_address(peer: &SockAddrIn) -> String {
    let address = peer.sin_addr;
    let ip = format!(
        "{}.{}.{}.{}",
        address & 0xFF,
        (address >> 8) & 0xFF,
        (address >> 16) & 0xFF,
        (address >> 24) & 0xFF
    );
    format!("{ip}:{}", u16::from_be(peer.sin_port))
}

/// 从 FFI 句柄指针临时克隆一份 Arc 引用，不消耗句柄本身持有的强引用。
pub unsafe fn clone_arc<T>(pointer: *const T) -> std::sync::Arc<T> {
    // SAFETY: pointer 来自 Arc::into_raw 且句柄在调用期间有效。
    unsafe {
        std::sync::Arc::increment_strong_count(pointer);
        std::sync::Arc::from_raw(pointer)
    }
}

/// 等待线程结束，超时返回 false；线程继续保持运行不阻塞调用方。
pub fn join_timeout(mut handle: Option<std::thread::JoinHandle<()>>, timeout_ms: u64) -> bool {
    let Some(thread) = handle.take() else {
        return true;
    };
    let deadline = std::time::Instant::now() + std::time::Duration::from_millis(timeout_ms);
    while !thread.is_finished() {
        if std::time::Instant::now() >= deadline {
            // 不等待的线程句柄直接分离，线程持有的 Arc 仍保证状态存活。
            return false;
        }
        std::thread::sleep(std::time::Duration::from_millis(5));
    }
    let _ = thread.join();
    true
}
