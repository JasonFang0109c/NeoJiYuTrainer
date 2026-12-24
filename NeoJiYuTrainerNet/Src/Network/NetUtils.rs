// SPDX-License-Identifier: MIT
//! Winsock、IP Helper 与错误文本封装；底层调用统一交给 windows crate。

use std::ffi::{c_char, c_int, c_void};
use std::mem;
use windows::Win32::Foundation::{ERROR_INSUFFICIENT_BUFFER, HANDLE};
use windows::Win32::NetworkManagement::IpHelper::{
    GetIpNetTable, IcmpCloseHandle, IcmpCreateFile, IcmpSendEcho, MIB_IPNETTABLE,
    SendARP,
};
pub use windows::Win32::Networking::WinSock::{
    AF_INET, INVALID_SOCKET, SD_BOTH, SO_RCVTIMEO, SO_REUSEADDR, SO_SNDBUF,
    SO_SNDTIMEO, SOCKADDR_IN, SOCKET, SOCKET_ERROR, WSAECONNREFUSED, WSAECONNRESET,
    WSAETIMEDOUT, WSAEWOULDBLOCK,
};
use windows::Win32::Networking::WinSock::{
    FD_SET, IN_ADDR, IN_ADDR_0, IPPROTO_TCP, IPPROTO_UDP, InetPtonW, SEND_RECV_FLAGS,
    SOCK_DGRAM, SOCK_STREAM, SOCKADDR, SOL_SOCKET, TIMEVAL, WSACleanup, WSADATA,
    WSAGetLastError, WSAStartup, accept, bind, closesocket, connect, getsockname,
    listen, recv, select, send, sendto, setsockopt, shutdown, socket,
};
use windows::Win32::System::Diagnostics::Debug::{
    FORMAT_MESSAGE_FROM_SYSTEM, FORMAT_MESSAGE_IGNORE_INSERTS, FormatMessageA,
};
use windows::Win32::System::SystemInformation::GetTickCount64;
use windows::Win32::System::Threading::Sleep;
use windows::core::{PCWSTR, PSTR};

use crate::logger;

/// 收发调用共用的“无标志”参数。
const NO_SEND_RECV_FLAGS: SEND_RECV_FLAGS = SEND_RECV_FLAGS(0);

/// Windows 独占绑定选项，阻止其他套接字复用同一端口。
// Windows 将该选项定义为 -5，而 SO_REUSEADDR 为 4，按位取反恰好相等。
pub const SO_EXCLUSIVEADDRUSE: c_int = !SO_REUSEADDR;

/// 按网络字节序 IPv4 地址与端口构造 `sockaddr_in`。
pub fn sockaddr_in(address: u32, port: u16) -> SOCKADDR_IN {
    SOCKADDR_IN {
        sin_family: AF_INET,
        sin_port: port.to_be(),
        sin_addr: IN_ADDR {
            S_un: IN_ADDR_0 { S_addr: address },
        },
        sin_zero: [0; 8],
    }
}

/// 读取 `sockaddr_in` 中的网络字节序 IPv4 地址。
pub fn sockaddr_addr(address: &SOCKADDR_IN) -> u32 {
    // SAFETY: IN_ADDR 的联合成员共享同一 4 字节存储，S_addr 表示地址。
    unsafe { address.sin_addr.S_un.S_addr }
}

/// 写入 `sockaddr_in` 中的网络字节序 IPv4 地址。
pub fn set_sockaddr_addr(address: &mut SOCKADDR_IN, value: u32) {
    address.sin_addr = IN_ADDR {
        S_un: IN_ADDR_0 { S_addr: value },
    };
}

#[repr(C)]
pub struct FdSet {
    inner: FD_SET,
}

impl FdSet {
    pub fn new() -> Self {
        Self {
            inner: FD_SET::default(),
        }
    }

    pub fn add(&mut self, socket: SOCKET) {
        let count = self.inner.fd_count as usize;
        if count < self.inner.fd_array.len() {
            self.inner.fd_array[count] = socket;
            self.inner.fd_count += 1;
        }
    }

    pub fn contains(&self, socket: SOCKET) -> bool {
        self.inner.fd_array[..self.inner.fd_count as usize].contains(&socket)
    }
}

/// 一次 WSAStartup/WsaCleanup 配对；随所属对象或调用结束自动释放。
pub struct WsaSession;

impl WsaSession {
    pub fn start() -> Option<Self> {
        let mut data = WSADATA::default();
        // SAFETY: WSAStartup 参数版本与输出缓冲区均有效。
        let result = unsafe { WSAStartup(0x0202, &mut data) };
        if result == 0 {
            Some(Self)
        } else {
            logger::error(format!("WSAStartup 失败：error={result}"));
            None
        }
    }
}

impl Drop for WsaSession {
    fn drop(&mut self) {
        // SAFETY: WsaSession 只在 WSAStartup 成功后创建，成对调用 WSACleanup。
        unsafe {
            let _ = WSACleanup();
        }
    }
}

pub fn last_wsa_error() -> c_int {
    // SAFETY: 读取当前线程的 Winsock 错误码。
    unsafe { WSAGetLastError().0 }
}

pub fn is_port_unreachable(error: c_int) -> bool {
    error == WSAECONNRESET.0 || error == WSAECONNREFUSED.0
}

pub fn is_canceled(cancel_addr: usize) -> bool {
    if cancel_addr == 0 {
        return false;
    }
    // SAFETY: cancel 指向调用方在调用期间保持有效的 LONG，按 volatile 读取。
    unsafe { std::ptr::read_volatile(cancel_addr as *const c_int) != 0 }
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

pub fn send_all_bytes(socket: SOCKET, data: &[u8]) -> bool {
    if socket == INVALID_SOCKET {
        return false;
    }
    if data.is_empty() {
        return true;
    }
    let mut sent = 0usize;
    while sent < data.len() {
        if c_int::try_from(data.len() - sent).is_err() {
            return false;
        }
        // SAFETY: 剩余切片在调用期间有效且长度不超过 i32 上限。
        let result = unsafe { send(socket, &data[sent..], NO_SEND_RECV_FLAGS) };
        if result <= 0 {
            logger::debug(format!(
                "TCP 发送失败：sent={sent} total={} error={}",
                data.len(),
                last_wsa_error()
            ));
            return false;
        }
        sent += result as usize;
    }
    true
}

pub unsafe fn send_all_raw(socket: SOCKET, data: *const u8, length: c_int) -> bool {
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
    // SAFETY: wide 是 NUL 结尾宽字符串，addr 可写。
    let ok = unsafe {
        InetPtonW(
            AF_INET.0 as i32,
            PCWSTR::from_raw(wide.as_ptr()),
            &mut addr as *mut u32 as *mut c_void,
        )
    };
    (ok == 1).then_some(addr)
}

pub unsafe fn parse_ipv4_w(host: *const u16) -> u32 {
    if host.is_null() {
        return 0;
    }
    let mut addr = 0u32;
    // SAFETY: host 为调用方传入的宽字符 IPv4 字符串，addr 可写。
    let ok = unsafe {
        InetPtonW(
            AF_INET.0 as i32,
            PCWSTR::from_raw(host),
            &mut addr as *mut u32 as *mut c_void,
        )
    };
    if ok == 1 { addr } else { 0 }
}

fn set_socket_option_i32(socket: SOCKET, name: c_int, value: i32) {
    let bytes = value.to_ne_bytes();
    // SAFETY: bytes 在调用期间有效，长度与 setsockopt 要求一致。
    let result =
        unsafe { setsockopt(socket, SOL_SOCKET, name, Some(bytes.as_slice())) };
    if result == SOCKET_ERROR {
        logger::debug(format!(
            "setsockopt 失败：option={name} value={value} error={}",
            last_wsa_error()
        ));
    }
}

pub fn set_reuse_addr(socket: SOCKET) {
    set_socket_option_i32(socket, SO_REUSEADDR, 1);
}

pub fn set_send_buffer(socket: SOCKET, bytes: i32) {
    set_socket_option_i32(socket, SO_SNDBUF, bytes);
}

pub fn set_socket_timeout(socket: SOCKET, name: c_int, timeout_ms: i32) {
    set_socket_option_i32(socket, name, timeout_ms);
}

pub fn close_socket(socket: SOCKET) {
    if socket != INVALID_SOCKET {
        // SAFETY: 仅关闭由本模块创建且尚未关闭的套接字。
        unsafe {
            let _ = closesocket(socket);
        }
    }
}

pub fn shutdown_socket(socket: SOCKET) {
    if socket != INVALID_SOCKET {
        // SAFETY: shutdown 对已关闭套接字只会返回错误，不造成内存问题。
        unsafe {
            let _ = shutdown(socket, SD_BOTH);
        }
    }
}

/// 创建监听全部/指定 IPv4 地址的 TCP 套接字，返回 (套接字, 实际端口)。
pub unsafe fn create_tcp_listener(
    bind_host: *const c_char,
    port: u16,
) -> Option<(SOCKET, u16)> {
    // SAFETY: 调用方已创建 WsaSession。
    let listener = match unsafe { socket(AF_INET.0 as i32, SOCK_STREAM, IPPROTO_TCP.0) }
    {
        Ok(value) => value,
        Err(_) => {
            logger::error(format!("创建 TCP 套接字失败：error={}", last_wsa_error()));
            return None;
        }
    };
    // Windows 上监听套接字使用 SO_EXCLUSIVEADDRUSE，避免其他进程抢占同一端口。
    set_socket_option_i32(listener, SO_EXCLUSIVEADDRUSE, 1);
    let mut address = sockaddr_in(0, port);
    if !bind_host.is_null() {
        // SAFETY: bind_host 是调用方传入的 NUL 结尾字符串。
        let Some(parsed) = (unsafe { parse_ipv4_a(bind_host) }) else {
            logger::error("TCP 监听地址无效");
            close_socket(listener);
            return None;
        };
        set_sockaddr_addr(&mut address, parsed);
    }
    let addr_len = mem::size_of::<SOCKADDR_IN>() as c_int;
    // SAFETY: address 布局与 sockaddr_in 一致。
    let bind_result = unsafe {
        bind(
            listener,
            &address as *const SOCKADDR_IN as *const SOCKADDR,
            addr_len,
        )
    };
    if bind_result == SOCKET_ERROR {
        logger::error(format!(
            "TCP 绑定失败：port={port} error={}",
            last_wsa_error()
        ));
        close_socket(listener);
        return None;
    }
    // SAFETY: 套接字已绑定且参数有效。
    if unsafe { listen(listener, 8) } == SOCKET_ERROR {
        logger::error(format!(
            "TCP 监听失败：port={port} error={}",
            last_wsa_error()
        ));
        close_socket(listener);
        return None;
    }
    let mut actual = SOCKADDR_IN::default();
    let mut actual_len = addr_len;
    // SAFETY: actual 可写且长度正确。
    if unsafe {
        getsockname(
            listener,
            &mut actual as *mut SOCKADDR_IN as *mut SOCKADDR,
            &mut actual_len,
        )
    } == SOCKET_ERROR
    {
        logger::error(format!("读取监听端口失败：error={}", last_wsa_error()));
        close_socket(listener);
        return None;
    }
    Some((listener, u16::from_be(actual.sin_port)))
}

pub fn select_read(sockets: &[SOCKET], timeout_ms: i32) -> (c_int, FdSet) {
    let mut set = FdSet::new();
    for &socket in sockets {
        set.add(socket);
    }
    let timeout = TIMEVAL {
        tv_sec: 0,
        tv_usec: timeout_ms.saturating_mul(1000),
    };
    // SAFETY: set 与 timeout 在调用期间有效，写与异常集合传空。
    let ready = unsafe {
        select(
            0,
            Some(&mut set.inner as *mut FD_SET),
            None,
            None,
            Some(&timeout as *const TIMEVAL),
        )
    };
    (ready, set)
}

pub fn recv_byte(socket: SOCKET) -> c_int {
    let mut byte = 0u8;
    // SAFETY: byte 可写，长度 1。
    unsafe { recv(socket, std::slice::from_mut(&mut byte), NO_SEND_RECV_FLAGS) }
}

pub fn recv_into(socket: SOCKET, buffer: &mut [u8]) -> c_int {
    if buffer.is_empty() {
        return 0;
    }
    if c_int::try_from(buffer.len()).is_err() {
        return SOCKET_ERROR;
    }
    // SAFETY: buffer 可写且长度已确认不超过 i32 上限。
    unsafe { recv(socket, buffer, NO_SEND_RECV_FLAGS) }
}

pub fn accept_client(
    listener: SOCKET,
    peer: &mut SOCKADDR_IN,
) -> windows::core::Result<SOCKET> {
    let mut length = mem::size_of::<SOCKADDR_IN>() as c_int;
    // SAFETY: peer 可写，length 指向正确大小。
    unsafe {
        accept(
            listener,
            Some(peer as *mut SOCKADDR_IN as *mut SOCKADDR),
            Some(&mut length),
        )
    }
}

pub fn connect_socket(socket: SOCKET, dest: &SOCKADDR_IN) -> c_int {
    // SAFETY: dest 为 sockaddr_in 布局。
    unsafe {
        connect(
            socket,
            dest as *const SOCKADDR_IN as *const SOCKADDR,
            mem::size_of::<SOCKADDR_IN>() as c_int,
        )
    }
}

pub fn send_bytes(socket: SOCKET, data: &[u8]) -> c_int {
    if c_int::try_from(data.len()).is_err() {
        return SOCKET_ERROR;
    }
    // SAFETY: data 在调用期间有效且长度不超过 i32 上限。
    unsafe { send(socket, data, NO_SEND_RECV_FLAGS) }
}

pub fn send_to(socket: SOCKET, data: &[u8], dest: &SOCKADDR_IN) -> c_int {
    if c_int::try_from(data.len()).is_err() {
        return SOCKET_ERROR;
    }
    // SAFETY: data 与 dest 在调用期间有效。
    unsafe {
        sendto(
            socket,
            data,
            0,
            dest as *const SOCKADDR_IN as *const SOCKADDR,
            mem::size_of::<SOCKADDR_IN>() as c_int,
        )
    }
}

pub fn create_udp_socket() -> Option<SOCKET> {
    // SAFETY: 调用方已启动 Winsock。
    unsafe { socket(AF_INET.0 as i32, SOCK_DGRAM, IPPROTO_UDP.0) }.ok()
}

/// 把 UDP 套接字绑定到指定本地 IPv4（0 表示任意）与端口（0 由系统分配）。
pub fn bind_udp_socket(socket: SOCKET, local_addr: u32, port: u16) -> bool {
    if socket == INVALID_SOCKET {
        return false;
    }
    let address = sockaddr_in(local_addr, port);
    // SAFETY: socket 有效，address 布局与 sockaddr_in 一致。
    let result = unsafe {
        bind(
            socket,
            &address as *const SOCKADDR_IN as *const SOCKADDR,
            mem::size_of::<SOCKADDR_IN>() as c_int,
        )
    };
    result != SOCKET_ERROR
}

pub unsafe fn get_mac_by_ip(ip: *const u16, src_ip: u32, mac: &mut [u8; 6]) -> bool {
    if ip.is_null() {
        return false;
    }
    let mut address = 0u32;
    // SAFETY: ip 是宽字符 IPv4 字符串，address 可写。
    let parsed = unsafe {
        InetPtonW(
            AF_INET.0 as i32,
            PCWSTR::from_raw(ip),
            &mut address as *mut u32 as *mut c_void,
        )
    };
    if parsed != 1 {
        logger::debug("SendARP 目标 IP 解析失败");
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
        logger::debug(format!("SendARP 失败：result={result} length={length}"));
        return false;
    }
    // SAFETY: mac_words 是 8 字节数组，length 已确认在 1..=6 范围内。
    let bytes = unsafe {
        std::slice::from_raw_parts(mac_words.as_ptr() as *const u8, length as usize)
    };
    let all_zero = bytes.iter().all(|&byte| byte == 0);
    mac[..bytes.len()].copy_from_slice(bytes);
    if all_zero {
        logger::debug("SendARP 返回全零 MAC");
    }
    !all_zero
}

// MIB_IPNETROW（ipmib.h）每行 24 字节：dwIndex(0)、dwPhysAddrLen(4)、
// bPhysAddr(8，最多 6 字节)、dwAddr(16)、dwType(20)；缓冲区开头 4 字节是行数。
const ARP_ROW_SIZE: usize = 24;
const ARP_PHYS_ADDR_OFFSET: usize = 8;

/// 读取系统 ARP 缓存到调用方提供的缓冲区，返回已解析的 IPv4 与 MAC 地址表。
pub fn read_arp_table_into(buffer: &mut Vec<u8>) -> Vec<(u32, [u8; 6])> {
    let mut entries = Vec::new();
    let mut size = 0u32;
    // SAFETY: 查询所需缓冲区大小。
    let first = unsafe { GetIpNetTable(None, &mut size, false) };
    if first != ERROR_INSUFFICIENT_BUFFER.0 || size == 0 {
        logger::debug(format!("读取 ARP 缓存大小失败：code={first} size={size}"));
        return entries;
    }
    buffer.clear();
    buffer.resize(size as usize, 0);
    // SAFETY: buffer 长度为系统返回的大小。
    let result = unsafe {
        GetIpNetTable(
            Some(buffer.as_mut_ptr() as *mut MIB_IPNETTABLE),
            &mut size,
            true,
        )
    };
    if result != 0 {
        logger::debug(format!("读取 ARP 缓存失败：code={result}"));
        return entries;
    }
    let raw = buffer.as_slice();
    if raw.len() < 4 {
        return entries;
    }
    let count = u32::from_ne_bytes([raw[0], raw[1], raw[2], raw[3]]) as usize;
    for index in 0..count {
        let offset = 4 + index * ARP_ROW_SIZE;
        if offset + ARP_ROW_SIZE > raw.len() {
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
        let take = (physical_len as usize).min(6);
        let mut mac = [0u8; 6];
        let address_start = offset + ARP_PHYS_ADDR_OFFSET;
        mac[..take].copy_from_slice(&raw[address_start..address_start + take]);
        if mac.iter().all(|&byte| byte == 0) {
            continue;
        }
        entries.push((address, mac));
    }
    entries
}

/// 读取系统 ARP 缓存中已解析的 IPv4 与 MAC 地址表。
pub fn read_arp_table() -> Vec<(u32, [u8; 6])> {
    let mut buffer = Vec::new();
    read_arp_table_into(&mut buffer)
}

/// 读取系统 ARP 缓存中的已解析 IPv4 地址集合。
pub fn read_arp_cache() -> std::collections::HashSet<u32> {
    read_arp_table()
        .into_iter()
        .map(|(address, _)| address)
        .collect()
}

/// 打开一次 IcmpSendEcho 句柄，失败返回 None。
pub fn icmp_open() -> Option<HANDLE> {
    // SAFETY: IcmpCreateFile 无参数。
    unsafe { IcmpCreateFile() }.ok()
}

pub fn icmp_close(handle: HANDLE) {
    // SAFETY: handle 由 icmp_open 创建且只关闭一次。
    unsafe {
        let _ = IcmpCloseHandle(handle);
    }
}

/// 用已打开的 Icmp 句柄发送一次回显并检查回复状态。
pub fn icmp_echo_with_handle(handle: HANDLE, address: u32, timeout_ms: u32) -> bool {
    let payload = b"NeoJiYuTrainer";
    let mut reply = [0u8; 512];
    // SAFETY: payload 与 reply 在调用期间有效，handle 由调用方保证有效。
    let count = unsafe {
        IcmpSendEcho(
            handle,
            address,
            payload.as_ptr() as *const c_void,
            payload.len() as u16,
            None,
            reply.as_mut_ptr() as *mut c_void,
            reply.len() as u32,
            timeout_ms,
        )
    };
    if count == 0 {
        return false;
    }
    // ICMP_ECHO_REPLY（ipexport.h）：Address 占前 4 字节，Status 在偏移 4，0 表示成功。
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
            None,
            code as u32,
            0,
            PSTR::from_raw(message.as_mut_ptr()),
            message.len() as u32,
            None,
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

pub fn format_ipv4(address: u32) -> String {
    format!(
        "{}.{}.{}.{}",
        address & 0xFF,
        (address >> 8) & 0xFF,
        (address >> 16) & 0xFF,
        (address >> 24) & 0xFF
    )
}

pub fn format_peer_address(peer: &SOCKADDR_IN) -> String {
    format!(
        "{}:{}",
        format_ipv4(sockaddr_addr(peer)),
        u16::from_be(peer.sin_port)
    )
}

/// 从 FFI 句柄指针临时克隆一份 Arc 引用，不消耗句柄本身持有的强引用。
pub unsafe fn clone_arc<T>(pointer: *const T) -> std::sync::Arc<T> {
    // SAFETY: pointer 来自 Arc::into_raw 且句柄在调用期间有效。
    unsafe {
        std::sync::Arc::increment_strong_count(pointer);
        std::sync::Arc::from_raw(pointer)
    }
}

/// 回收已结束的线程句柄，保留仍在运行的句柄。
pub fn prune_finished_threads(handles: &mut Vec<std::thread::JoinHandle<()>>) {
    let mut active = Vec::with_capacity(handles.len());
    for handle in handles.drain(..) {
        if handle.is_finished() {
            let _ = handle.join();
        } else {
            active.push(handle);
        }
    }
    *handles = active;
}

/// 等待线程结束，超时返回 false；线程继续保持运行不阻塞调用方。
pub fn join_timeout(
    mut handle: Option<std::thread::JoinHandle<()>>,
    timeout_ms: u64,
) -> bool {
    let Some(thread) = handle.take() else {
        return true;
    };
    let deadline =
        std::time::Instant::now() + std::time::Duration::from_millis(timeout_ms);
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
