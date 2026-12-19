// SPDX-License-Identifier: MIT
//! UDP 批量发送、逐目标送达判定与 ARP 并发扫描。

use parking_lot::Mutex;
use std::collections::HashMap;
use std::ffi::{c_char, c_int, c_void};
use std::ptr;
use std::sync::atomic::{AtomicI32, Ordering};

use crate::logger;
use crate::net_utils::{
    self, AF_INET, FdSet, INVALID_SOCKET, SO_SNDTIMEO, SOCKET_ERROR, SockAddrIn,
    WsaSession, bind_udp_socket, close_socket, copy_c_string_bytes, create_udp_socket,
    format_wsa_error, get_mac_by_ip, icmp_close, icmp_echo_with_handle, icmp_open,
    is_canceled, is_port_unreachable, last_wsa_error, parse_ipv4_a, parse_ipv4_w,
    read_arp_cache, read_arp_table, recv_byte, select_read, send_bytes, send_to,
    set_detail, set_send_buffer, set_socket_timeout, sleep_ms, tick_count64,
};
use crate::{
    JiyuNetDelivery, JiyuNetHost, JiyuNetPayload, JiyuNetProgress, JiyuNetRoundProgress,
};

const ICMP_WAIT_MS: u64 = 200;
const ECHO_TIMEOUT_MS: u32 = 400;
const SELECT_BATCH: usize = 60;
const PING_WORKERS: usize = 64;
// ARP 扫描先向每个目标发一个 UDP 空包触发系统 ARP 解析，再轮询 ARP 缓存；
// 比逐个同步调用 SendARP 快得多，且能在主机回复后立即上报。
const ARP_SCAN_TIMEOUT_MS: u64 = 1200;
const ARP_REPROBE_INTERVAL_MS: u64 = 300;
const ARP_POLL_INTERVAL_MS: u32 = 20;
const ARP_PROBE_PORT: u16 = 9;

pub const DELIVERY_DELIVERED: i32 = 0;
pub const DELIVERY_REJECTED: i32 = 1;
pub const DELIVERY_UNREACHABLE: i32 = 2;
pub const DELIVERY_NO_RESPONSE: i32 = 3;

struct TrackedHost {
    dest: SockAddrIn,
    sock: usize,
    sent: i32,
    state: i32,
    failed: u32,
    last_error: c_int,
    detail: [u8; 128],
}

impl TrackedHost {
    fn new() -> Self {
        Self {
            dest: SockAddrIn::default(),
            sock: INVALID_SOCKET,
            sent: 0,
            state: DELIVERY_DELIVERED,
            failed: 0,
            last_error: 0,
            detail: [0; 128],
        }
    }
}

#[derive(Clone, Copy, Default)]
struct BatchFailure {
    failed: u32,
    last_error: c_int,
    invalid: bool,
    addr: u32,
}

fn ipv4_text(address: u32) -> String {
    format!(
        "{}.{}.{}.{}",
        address & 0xFF,
        (address >> 8) & 0xFF,
        (address >> 16) & 0xFF,
        (address >> 24) & 0xFF
    )
}

fn detail_text(detail: &[u8; 128]) -> String {
    let end = detail.iter().position(|&byte| byte == 0).unwrap_or(128);
    String::from_utf8_lossy(&detail[..end]).into_owned()
}

fn wsa_error_text(code: c_int) -> String {
    if code == 0 {
        return "无".to_owned();
    }
    let mut detail = [0u8; 128];
    format_wsa_error(code, &mut detail);
    detail_text(&detail)
}

unsafe fn host_text(host: *const c_char) -> String {
    if host.is_null() {
        return "(null)".to_owned();
    }
    // SAFETY: host 是调用方传入的 NUL 结尾 IPv4 字符串；仅在失败路径复制。
    let bytes = unsafe { copy_c_string_bytes(host) };
    String::from_utf8_lossy(&bytes).into_owned()
}

fn wait_with_cancel(interval_ms: i32, cancel_addr: usize) -> bool {
    let mut waited = 0i32;
    while waited < interval_ms {
        if is_canceled(cancel_addr) {
            return true;
        }
        let slice = (interval_ms - waited).min(50);
        sleep_ms(slice as u32);
        waited += 50;
    }
    false
}

#[expect(
    clippy::too_many_arguments,
    reason = "参数与 C ABI 逐项对应，拆结构体会增加 FFI 转换层"
)]
pub unsafe fn send_batch(
    payloads: *const JiyuNetPayload,
    payload_count: c_int,
    hosts: *const *const c_char,
    host_count: c_int,
    port: u16,
    loops: c_int,
    interval_ms: c_int,
    cancel: *mut c_int,
) -> c_int {
    if payloads.is_null()
        || payload_count <= 0
        || hosts.is_null()
        || host_count <= 0
        || loops <= 0
    {
        return -1;
    }
    let Some(_wsa) = WsaSession::start() else {
        return -1;
    };
    let sock = create_udp_socket(true);
    if sock == INVALID_SOCKET {
        return -1;
    }
    net_utils::set_reuse_addr(sock);
    set_send_buffer(sock, 1 << 20);
    let cancel_addr = cancel as usize;

    let mut failures = vec![BatchFailure::default(); host_count as usize];
    let result = (|| -> c_int {
        let mut sent = 0i32;
        for round in 0..loops {
            for host_index in 0..host_count {
                if is_canceled(cancel_addr) {
                    return sent;
                }
                // SAFETY: 调用方保证 hosts 指向 host_count 个字符串指针。
                let host_ptr = unsafe { *hosts.add(host_index as usize) };
                // SAFETY: host_ptr 是 NUL 结尾 IPv4 字符串或空指针。
                let Some(addr) = (unsafe { parse_ipv4_a(host_ptr) }) else {
                    failures[host_index as usize].invalid = true;
                    continue;
                };
                let dest = SockAddrIn {
                    sin_family: AF_INET as u16,
                    sin_port: port.to_be(),
                    sin_addr: addr,
                    sin_zero: [0; 8],
                };
                for payload_index in 0..payload_count {
                    if is_canceled(cancel_addr) {
                        return sent;
                    }
                    // SAFETY: 调用方保证 payloads 指向 payload_count 个载荷结构。
                    let payload = unsafe { *payloads.add(payload_index as usize) };
                    if payload.data.is_null() || payload.length <= 0 {
                        continue;
                    }
                    // SAFETY: 调用方保证 data 指向 length 字节有效内存。
                    let bytes = unsafe {
                        std::slice::from_raw_parts(
                            payload.data as *const u8,
                            payload.length as usize,
                        )
                    };
                    // SAFETY: sock 有效且 dest 已构造。
                    let result = unsafe { send_to(sock, bytes, &dest) };
                    if result != SOCKET_ERROR {
                        sent += 1;
                    } else {
                        // 内层循环只累计失败次数与最后错误码，结束时按目标汇总写日志。
                        let error = last_wsa_error();
                        let failure = &mut failures[host_index as usize];
                        failure.addr = addr;
                        failure.failed = failure.failed.saturating_add(1);
                        failure.last_error = error;
                    }
                }
            }
            if interval_ms > 0
                && round + 1 < loops
                && wait_with_cancel(interval_ms, cancel_addr)
            {
                return sent;
            }
        }
        sent
    })();

    for (index, failure) in failures.iter().enumerate() {
        if !failure.invalid && failure.failed == 0 {
            continue;
        }
        // SAFETY: hosts 至少有 host_count 个元素。
        let host_ptr = unsafe { *hosts.add(index) };
        if failure.invalid {
            // SAFETY: host_ptr 指向调用方保证有效的 C 字符串，仅在失败路径读取。
            let label = unsafe { host_text(host_ptr) };
            logger::warn(format!("UDP 批量发送失败：目标={label} 原因=IPv4 地址无效"));
        }
        if failure.failed > 0 {
            let label = if failure.addr != 0 {
                ipv4_text(failure.addr)
            } else {
                // SAFETY: host_ptr 指向调用方保证有效的 C 字符串，仅在失败路径读取。
                unsafe { host_text(host_ptr) }
            };
            logger::warn(format!(
                "UDP 批量发送失败：目标={label} failed={} last_error={}",
                failure.failed,
                wsa_error_text(failure.last_error)
            ));
        }
    }
    close_socket(sock);
    result
}

unsafe fn ping_chunk(indices: &[usize], hosts_addr: usize, cancel_addr: usize) {
    // SAFETY: 句柄由 icmp_open 创建并在结束时关闭。
    let Some(handle) = (unsafe { icmp_open() }) else {
        for &index in indices {
            // SAFETY: 各线程只写自己分到的互不重叠索引。
            let host = unsafe { &mut *(hosts_addr as *mut TrackedHost).add(index) };
            host.state = DELIVERY_NO_RESPONSE;
            set_detail(&mut host.detail, b"ICMP handle unavailable");
        }
        return;
    };
    for &index in indices {
        if is_canceled(cancel_addr) {
            break;
        }
        // SAFETY: 各线程只访问自己的索引。
        let host = unsafe { &mut *(hosts_addr as *mut TrackedHost).add(index) };
        // SAFETY: handle 有效，host.dest.sin_addr 为网络序 IPv4。
        let ok = unsafe {
            icmp_echo_with_handle(handle, host.dest.sin_addr, ECHO_TIMEOUT_MS)
        };
        if !ok {
            host.state = DELIVERY_NO_RESPONSE;
            set_detail(&mut host.detail, b"host may be offline or blocks ICMP echo");
        }
    }
    // SAFETY: 成对关闭句柄。
    unsafe {
        icmp_close(handle);
    }
}

unsafe fn ping_pending(
    hosts: &mut [TrackedHost],
    pending: &[usize],
    cancel_addr: usize,
) {
    if pending.is_empty() || is_canceled(cancel_addr) {
        return;
    }
    let resolved = read_arp_cache();
    let unresolved: Vec<usize> = pending
        .iter()
        .copied()
        .filter(|&index| !resolved.contains(&hosts[index].dest.sin_addr))
        .collect();
    if unresolved.is_empty() {
        return;
    }
    let workers = unresolved.len().min(PING_WORKERS);
    let mut chunks: Vec<Vec<usize>> = vec![Vec::new(); workers];
    for (position, index) in unresolved.into_iter().enumerate() {
        chunks[position % workers].push(index);
    }
    let hosts_addr = hosts.as_mut_ptr() as usize;
    std::thread::scope(|scope| {
        let mut handles = Vec::new();
        for chunk in &chunks {
            let indices: &[usize] = chunk.as_slice();
            match std::thread::Builder::new()
                .name("neojy-icmp".into())
                .spawn_scoped(scope, move || {
                    // SAFETY: 每个线程只写自己分块里的索引。
                    unsafe {
                        ping_chunk(indices, hosts_addr, cancel_addr);
                    }
                }) {
                Ok(handle) => handles.push(handle),
                Err(_) => {
                    for &index in indices {
                        // SAFETY: 主线程访问同一互不重叠索引集合。
                        let host = unsafe {
                            &mut *(hosts_addr as *mut TrackedHost).add(index)
                        };
                        host.state = DELIVERY_NO_RESPONSE;
                        set_detail(&mut host.detail, b"cannot start ICMP probe thread");
                    }
                }
            }
        }
        for handle in handles {
            let _ = handle.join();
        }
    });
}

#[expect(
    clippy::too_many_arguments,
    reason = "参数与 C ABI 逐项对应，拆结构体会增加 FFI 转换层"
)]
pub unsafe fn send_tracked(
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
    if payloads.is_null()
        || payload_count <= 0
        || hosts.is_null()
        || host_count <= 0
        || loops <= 0
        || out.is_null()
        || capacity <= 0
    {
        return -1;
    }
    let host_count = host_count.min(capacity) as usize;
    let Some(_wsa) = WsaSession::start() else {
        return -1;
    };

    let mut state: Vec<TrackedHost> =
        (0..host_count).map(|_| TrackedHost::new()).collect();
    for (index, slot) in state.iter_mut().enumerate() {
        // SAFETY: hosts 至少有 host_count 个元素。
        let host_ptr = unsafe { *hosts.add(index) };
        // SAFETY: out 至少有 capacity >= host_count 个元素，host_ptr 可空或为
        // 调用方提供的 C 字符串。
        unsafe {
            ptr::write_bytes(out.add(index), 0, 1);
            let delivery = &mut *out.add(index);
            net_utils::copy_c_string_truncated(&mut delivery.host, host_ptr);
        }
        slot.dest = SockAddrIn {
            sin_family: AF_INET as u16,
            sin_port: port.to_be(),
            sin_addr: 0,
            sin_zero: [0; 8],
        };
        // SAFETY: host_ptr 为 NUL 结尾 IPv4 字符串或空指针。
        let Some(addr) = (unsafe { parse_ipv4_a(host_ptr) }) else {
            slot.state = DELIVERY_UNREACHABLE;
            set_detail(&mut slot.detail, b"invalid IPv4 address");
            continue;
        };
        slot.dest.sin_addr = addr;
        let sock = create_udp_socket(true);
        if sock == INVALID_SOCKET {
            slot.state = DELIVERY_UNREACHABLE;
            slot.last_error = last_wsa_error();
            format_wsa_error(slot.last_error, &mut slot.detail);
            continue;
        }
        slot.sock = sock;
        set_send_buffer(sock, 1 << 20);
        set_socket_timeout(sock, SO_SNDTIMEO, 1000);
        // SAFETY: sock 与 slot.dest 均有效。
        if unsafe { net_utils::connect_socket(sock, &slot.dest) } == SOCKET_ERROR {
            let error = last_wsa_error();
            close_socket(sock);
            slot.sock = INVALID_SOCKET;
            slot.state = DELIVERY_UNREACHABLE;
            slot.last_error = error;
            format_wsa_error(error, &mut slot.detail);
        }
    }

    let cancel_addr = cancel as usize;
    let mut canceled = false;
    let mut total_sent = 0i32;
    for round in 0..loops {
        if canceled {
            break;
        }
        for slot in &mut state {
            if canceled {
                break;
            }
            if slot.sock == INVALID_SOCKET {
                continue;
            }
            for payload_index in 0..payload_count {
                if is_canceled(cancel_addr) {
                    canceled = true;
                    break;
                }
                // SAFETY: 调用方保证 payloads 数组有效。
                let payload = unsafe { *payloads.add(payload_index as usize) };
                if payload.data.is_null() || payload.length <= 0 {
                    continue;
                }
                // SAFETY: 调用方保证 data 指向 length 字节。
                let bytes = unsafe {
                    std::slice::from_raw_parts(
                        payload.data as *const u8,
                        payload.length as usize,
                    )
                };
                // SAFETY: sock 有效。
                let result = unsafe { send_bytes(slot.sock, bytes) };
                if result != SOCKET_ERROR {
                    slot.sent += 1;
                    total_sent += 1;
                    continue;
                }
                let error = last_wsa_error();
                slot.failed = slot.failed.saturating_add(1);
                slot.last_error = error;
                if is_port_unreachable(error) {
                    if slot.state == DELIVERY_DELIVERED {
                        slot.state = DELIVERY_REJECTED;
                    }
                } else if slot.state == DELIVERY_DELIVERED {
                    slot.state = DELIVERY_UNREACHABLE;
                    format_wsa_error(error, &mut slot.detail);
                }
            }
        }
        if let Some(callback) = progress
            && !canceled
        {
            // SAFETY: 回调由调用方提供，user 原样回传。
            unsafe {
                callback(round + 1, loops, user);
            }
        }
        if round + 1 < loops
            && interval_ms > 0
            && !canceled
            && wait_with_cancel(interval_ms, cancel_addr)
        {
            canceled = true;
        }
    }

    let mut pending: Vec<usize> = (0..host_count)
        .filter(|&index| {
            state[index].sock != INVALID_SOCKET
                && state[index].state == DELIVERY_DELIVERED
        })
        .collect();
    if !canceled && !pending.is_empty() {
        let deadline = tick_count64() + ICMP_WAIT_MS;
        while !pending.is_empty() {
            let now = tick_count64();
            if now >= deadline {
                break;
            }
            if is_canceled(cancel_addr) {
                canceled = true;
                break;
            }
            let mut remaining = Vec::new();
            let mut stop_wait = false;
            let mut start = 0usize;
            while start < pending.len() {
                if is_canceled(cancel_addr) {
                    canceled = true;
                    stop_wait = true;
                    break;
                }
                let batch_now = tick_count64();
                if batch_now >= deadline {
                    stop_wait = true;
                    break;
                }
                let end = (start + SELECT_BATCH).min(pending.len());
                let batch = &pending[start..end];
                let sockets: Vec<usize> =
                    batch.iter().map(|&index| state[index].sock).collect();
                let wait_ms = deadline.saturating_sub(batch_now).min(50);
                // SAFETY: sockets 不超过 60 个。
                let (ready, set): (c_int, FdSet) =
                    unsafe { select_read(&sockets, wait_ms as i32) };
                if ready == SOCKET_ERROR {
                    stop_wait = true;
                    break;
                }
                for &index in batch {
                    let sock = state[index].sock;
                    if ready > 0 && set.contains(sock) {
                        // SAFETY: sock 有效。
                        let result = unsafe { recv_byte(sock) };
                        if result != SOCKET_ERROR {
                            remaining.push(index);
                            continue;
                        }
                        let error = last_wsa_error();
                        state[index].last_error = error;
                        if is_port_unreachable(error) {
                            state[index].state = DELIVERY_REJECTED;
                        } else {
                            state[index].state = DELIVERY_UNREACHABLE;
                            format_wsa_error(error, &mut state[index].detail);
                        }
                    } else {
                        remaining.push(index);
                    }
                }
                start = end;
            }
            if stop_wait {
                break;
            }
            pending = remaining;
        }
    }

    let silent: Vec<usize> = (0..host_count)
        .filter(|&index| {
            state[index].sock != INVALID_SOCKET
                && state[index].state == DELIVERY_DELIVERED
        })
        .collect();
    if !canceled {
        // SAFETY: 每个索引最多属于一个线程分块。
        unsafe {
            ping_pending(&mut state, &silent, cancel_addr);
        }
    }

    for (index, slot) in state.iter_mut().enumerate() {
        // SAFETY: out 至少 host_count 项；slot 仍有效。
        unsafe {
            let item = &mut *out.add(index);
            item.sent = slot.sent;
            item.state = slot.state;
            let detail = &slot.detail;
            let end = detail.iter().position(|&byte| byte == 0).unwrap_or(127);
            let end = end.min(127);
            item.detail.fill(0);
            item.detail[..end].copy_from_slice(&detail[..end]);
        }
        if slot.sock != INVALID_SOCKET {
            close_socket(slot.sock);
            slot.sock = INVALID_SOCKET;
        }
    }
    for (index, slot) in state.iter().enumerate() {
        if slot.failed == 0 && slot.state == DELIVERY_DELIVERED {
            continue;
        }
        // SAFETY: hosts 至少有 host_count 个元素。
        let host_ptr = unsafe { *hosts.add(index) };
        let target = if slot.dest.sin_addr != 0 {
            ipv4_text(slot.dest.sin_addr)
        } else {
            // SAFETY: host_ptr 指向调用方保证有效的 C 字符串，仅在失败路径读取。
            unsafe { host_text(host_ptr) }
        };
        let detail = detail_text(&slot.detail);
        logger::warn(format!(
            "UDP 发送失败：目标={target} state={} failed={} last_error={} detail={}",
            slot.state,
            slot.failed,
            wsa_error_text(slot.last_error),
            if detail.is_empty() {
                "无"
            } else {
                detail.as_str()
            }
        ));
    }
    total_sent
}

/// 发现主机回调：参数为 IP、MAC（均为 NUL 结尾 UTF-16 字符串）与上下文指针。
pub type HostFoundCallback =
    Option<unsafe extern "system" fn(*const u16, *const u16, *mut c_void)>;

fn format_mac(mac: &[u8; 6]) -> String {
    format!(
        "{:02X}-{:02X}-{:02X}-{:02X}-{:02X}-{:02X}",
        mac[0], mac[1], mac[2], mac[3], mac[4], mac[5]
    )
}

fn encode_wide_nul(text: &str) -> Vec<u16> {
    let mut wide: Vec<u16> = text.encode_utf16().collect();
    wide.push(0);
    wide
}

unsafe fn write_host_slot(
    out_addr: usize,
    index: usize,
    capacity: usize,
    ip_text: &str,
    mac_text: &str,
) -> bool {
    if index >= capacity {
        return false;
    }
    // SAFETY: 索引在 capacity 范围内，out 由调用方提供足够空间。
    let host = unsafe { &mut *(out_addr as *mut JiyuNetHost).add(index) };
    host.ip.fill(0);
    for (slot, value) in host.ip.iter_mut().zip(ip_text.encode_utf16()) {
        *slot = value;
    }
    host.mac.fill(0);
    for (slot, value) in host.mac.iter_mut().zip(mac_text.encode_utf16()) {
        *slot = value;
    }
    true
}

fn probe_unresolved(sock: usize, addresses: &[u32], reported: &[bool]) -> bool {
    let mut any_sent = false;
    for (index, &address) in addresses.iter().enumerate() {
        if reported[index] || address == 0 {
            continue;
        }
        let dest = SockAddrIn {
            sin_family: AF_INET as u16,
            sin_port: ARP_PROBE_PORT.to_be(),
            sin_addr: address,
            sin_zero: [0; 8],
        };
        // SAFETY: sock 有效，dest 为本地栈上 sockaddr_in。
        let result = unsafe { send_to(sock, b"\0", &dest) };
        if result != SOCKET_ERROR {
            any_sent = true;
        }
    }
    any_sent
}

#[expect(
    clippy::too_many_arguments,
    reason = "参数与扫描入口逐项对应，拆结构体会增加 FFI 转换层"
)]
unsafe fn scan_fast_arp(
    addresses: &[u32],
    local_value: u32,
    out_addr: usize,
    capacity: usize,
    progress: JiyuNetProgress,
    host_found: HostFoundCallback,
    user_addr: usize,
    cancel_addr: usize,
) -> Option<usize> {
    if addresses.is_empty() {
        return Some(0);
    }
    let _wsa = WsaSession::start()?;
    let sock = create_udp_socket(true);
    if sock == INVALID_SOCKET {
        return None;
    }
    // SAFETY: sock 有效；local_value 为 0 时绑定任意地址，否则绑定到指定网卡。
    if !unsafe { bind_udp_socket(sock, local_value, 0) } {
        close_socket(sock);
        return None;
    }
    let total = addresses.len();
    let mut address_index: HashMap<u32, usize> = HashMap::new();
    for (index, &address) in addresses.iter().enumerate() {
        if address != 0 {
            address_index.entry(address).or_insert(index);
        }
    }
    let valid_count = address_index.len();
    if valid_count == 0 {
        close_socket(sock);
        if let Some(callback) = progress {
            // SAFETY: 回调指针由调用方提供，user 原样回传。
            unsafe {
                callback(total as c_int, total as c_int, user_addr as *mut c_void);
            }
        }
        return Some(0);
    }
    let mut reported = vec![false; total];
    if !probe_unresolved(sock, addresses, &reported) {
        close_socket(sock);
        return None;
    }
    let started = tick_count64();
    let deadline = started + ARP_SCAN_TIMEOUT_MS;
    let mut next_probe = started + ARP_REPROBE_INTERVAL_MS;
    let mut written = 0usize;
    let mut resolved = 0usize;
    let mut canceled = false;
    while resolved < valid_count {
        if is_canceled(cancel_addr) {
            canceled = true;
            break;
        }
        for (address, mac) in read_arp_table() {
            let Some(&input_index) = address_index.get(&address) else {
                continue;
            };
            if reported[input_index] {
                continue;
            }
            reported[input_index] = true;
            resolved += 1;
            let ip_text = ipv4_text(address);
            let mac_text = format_mac(&mac);
            let mut callback_ip = None;
            let mut callback_mac = None;
            if written < capacity {
                // SAFETY: written < capacity，out 容量足够。
                unsafe {
                    write_host_slot(out_addr, written, capacity, &ip_text, &mac_text);
                }
                written += 1;
                if host_found.is_some() {
                    callback_ip = Some(encode_wide_nul(&ip_text));
                    callback_mac = Some(encode_wide_nul(&mac_text));
                }
            }
            if let Some(callback) = host_found
                && let (Some(ip), Some(mac)) = (&callback_ip, &callback_mac)
            {
                // SAFETY: 宽字符串在回调期间有效，user 原样回传。
                unsafe {
                    callback(ip.as_ptr(), mac.as_ptr(), user_addr as *mut c_void);
                }
            }
            if let Some(callback) = progress {
                // SAFETY: 回调指针由调用方提供，user 原样回传。
                unsafe {
                    callback(
                        resolved as c_int,
                        total as c_int,
                        user_addr as *mut c_void,
                    );
                }
            }
            if resolved >= valid_count {
                break;
            }
        }
        if resolved >= valid_count {
            break;
        }
        let now = tick_count64();
        if now >= deadline {
            break;
        }
        if now >= next_probe {
            probe_unresolved(sock, addresses, &reported);
            next_probe = now + ARP_REPROBE_INTERVAL_MS;
        }
        let wake = deadline.min(next_probe);
        let wait_ms = wake.saturating_sub(now).min(ARP_POLL_INTERVAL_MS as u64);
        if wait_ms > 0 {
            sleep_ms(wait_ms as u32);
        }
    }
    if !canceled && let Some(callback) = progress {
        // SAFETY: 回调指针由调用方提供，user 原样回传。
        unsafe {
            callback(total as c_int, total as c_int, user_addr as *mut c_void);
        }
    }
    close_socket(sock);
    Some(written)
}

#[expect(
    clippy::too_many_arguments,
    reason = "参数由扫描线程上下文直接传递，避免共享可变状态"
)]
unsafe fn scan_chunk(
    chunk: &[Vec<u16>],
    local_value: u32,
    out_addr: usize,
    capacity: usize,
    found: &Mutex<usize>,
    done: &AtomicI32,
    progress: JiyuNetProgress,
    user_addr: usize,
    cancel_addr: usize,
    total: c_int,
) {
    for ip in chunk {
        if is_canceled(cancel_addr) {
            break;
        }
        let mut mac = [0u8; 6];
        // SAFETY: ip 是 NUL 结尾宽字符串。
        if unsafe { get_mac_by_ip(ip.as_ptr(), local_value, &mut mac) } {
            let mut found_guard = found.lock();
            let index = *found_guard;
            if index < capacity {
                // SAFETY: 写的是当前唯一索引，out 容量足够。
                let host = unsafe { &mut *(out_addr as *mut JiyuNetHost).add(index) };
                host.ip.fill(0);
                for (slot, value) in host.ip.iter_mut().zip(ip.iter()) {
                    *slot = *value;
                }
                host.mac.fill(0);
                let mac_text = format_mac(&mac);
                for (slot, value) in host.mac.iter_mut().zip(mac_text.encode_utf16()) {
                    *slot = value;
                }
                *found_guard = index + 1;
            }
        }
        let completed = done.fetch_add(1, Ordering::SeqCst) + 1;
        if let Some(callback) = progress {
            // SAFETY: 回调由调用方提供，user 原样回传。
            unsafe {
                callback(completed, total, user_addr as *mut c_void);
            }
        }
    }
}

/// SendARP 回退扫描：UDP/ARP 缓存路径不可用时使用原有的并发同步探测。
#[expect(
    clippy::too_many_arguments,
    reason = "参数与 C ABI 逐项对应，便于回退路径直接转发"
)]
unsafe fn scan_sendarp(
    local_ip: *const u16,
    hosts: *const *const u16,
    host_count: c_int,
    out: *mut JiyuNetHost,
    capacity: c_int,
    progress: JiyuNetProgress,
    user: *mut c_void,
    cancel: *mut c_int,
) -> c_int {
    if hosts.is_null() || host_count <= 0 || out.is_null() || capacity <= 0 {
        return 0;
    }
    let Some(_wsa) = WsaSession::start() else {
        return 0;
    };
    // SAFETY: local_ip 为宽字符 IPv4 或空指针。
    let local_value = unsafe { parse_ipv4_w(local_ip) };

    let mut valid_hosts: Vec<Vec<u16>> = Vec::with_capacity(host_count as usize);
    for index in 0..host_count as usize {
        // SAFETY: hosts 至少有 host_count 个元素。
        let host_ptr = unsafe { *hosts.add(index) };
        if host_ptr.is_null() {
            continue;
        }
        // SAFETY: host_ptr 是 NUL 结尾宽字符串。
        let address = unsafe { net_utils::copy_wide_string(host_ptr) };
        if address.is_empty() {
            continue;
        }
        valid_hosts.push(address);
    }
    let total = valid_hosts.len();
    if total == 0 {
        return 0;
    }
    let worker_count = total.div_ceil(2).clamp(1, 128);
    let chunk_size = total.div_ceil(worker_count);
    let chunks: Vec<Vec<Vec<u16>>> = valid_hosts
        .chunks(chunk_size)
        .map(|chunk| chunk.to_vec())
        .collect();

    let found = Mutex::new(0usize);
    let done = AtomicI32::new(0);
    let out_addr = out as usize;
    let cancel_addr = cancel as usize;
    let user_addr = user as usize;
    let capacity = capacity as usize;
    let found_count = std::thread::scope(|scope| {
        let mut handles = Vec::new();
        for chunk in &chunks {
            let chunk_ref: &[Vec<u16>] = chunk.as_slice();
            let found_ref = &found;
            let done_ref = &done;
            match std::thread::Builder::new()
                .name("neojy-arp".into())
                .spawn_scoped(scope, move || {
                    // SAFETY: 各线程通过锁串行写结果，进度回调互斥由调用方自理。
                    unsafe {
                        scan_chunk(
                            chunk_ref,
                            local_value,
                            out_addr,
                            capacity,
                            found_ref,
                            done_ref,
                            progress,
                            user_addr,
                            cancel_addr,
                            total as c_int,
                        );
                    }
                }) {
                Ok(handle) => handles.push(handle),
                Err(_) => {
                    // SAFETY: 线程创建失败时在当前线程完成该分块。
                    unsafe {
                        scan_chunk(
                            chunk_ref,
                            local_value,
                            out_addr,
                            capacity,
                            found_ref,
                            done_ref,
                            progress,
                            user_addr,
                            cancel_addr,
                            total as c_int,
                        );
                    }
                }
            }
        }
        for handle in handles {
            let _ = handle.join();
        }
        *found.lock()
    });
    found_count as c_int
}

/// 流式扫描入口：优先走 UDP 触发 ARP 缓存，失败时回退到 SendARP。
#[expect(
    clippy::too_many_arguments,
    reason = "参数与 C ABI 逐项对应，便于 FFI 直接转发"
)]
pub unsafe fn scan_network_ip_stream(
    local_ip: *const u16,
    hosts: *const *const u16,
    host_count: c_int,
    out: *mut JiyuNetHost,
    capacity: c_int,
    progress: JiyuNetProgress,
    host_found: HostFoundCallback,
    user: *mut c_void,
    cancel: *mut c_int,
) -> c_int {
    if hosts.is_null() || host_count <= 0 || out.is_null() || capacity <= 0 {
        return 0;
    }
    let Some(_wsa) = WsaSession::start() else {
        return 0;
    };
    // SAFETY: local_ip 为宽字符 IPv4 或空指针。
    let local_value = unsafe { parse_ipv4_w(local_ip) };
    let mut addresses = Vec::with_capacity(host_count as usize);
    for index in 0..host_count as usize {
        // SAFETY: hosts 至少有 host_count 个元素。
        let host_ptr = unsafe { *hosts.add(index) };
        if host_ptr.is_null() {
            continue;
        }
        // SAFETY: host_ptr 是 NUL 结尾宽字符串。
        let wide = unsafe { net_utils::copy_wide_string(host_ptr) };
        if wide.len() <= 1 {
            continue;
        }
        // SAFETY: host_ptr 已确认为非空且为 NUL 结尾宽字符串。
        addresses.push(unsafe { parse_ipv4_w(host_ptr) });
    }
    if addresses.is_empty() {
        return 0;
    }
    // SAFETY: out 容量为 capacity，其余指针由调用方按契约提供。
    if let Some(found) = unsafe {
        scan_fast_arp(
            &addresses,
            local_value,
            out as usize,
            capacity as usize,
            progress,
            host_found,
            user as usize,
            cancel as usize,
        )
    } {
        return found as c_int;
    }
    // SAFETY: 回退路径参数与 C ABI 一致。
    let found = unsafe {
        scan_sendarp(
            local_ip, hosts, host_count, out, capacity, progress, user, cancel,
        )
    };
    if let Some(callback) = host_found {
        for index in 0..found.max(0) as usize {
            // SAFETY: 索引小于返回的 found 数量，out 至少有该数量元素。
            let host = unsafe { &*out.add(index) };
            // SAFETY: 宽字符串在回调期间有效，user 原样回传。
            unsafe {
                callback(host.ip.as_ptr(), host.mac.as_ptr(), user);
            }
        }
    }
    found
}

/// 兼容旧导出：不流式上报，结果写回 out。
#[expect(clippy::too_many_arguments, reason = "参数与旧 C ABI 逐项对应")]
pub unsafe fn scan_network_ip(
    local_ip: *const u16,
    hosts: *const *const u16,
    host_count: c_int,
    out: *mut JiyuNetHost,
    capacity: c_int,
    progress: JiyuNetProgress,
    user: *mut c_void,
    cancel: *mut c_int,
) -> c_int {
    // SAFETY: 参数与 C ABI 一致，host_found 传空表示不流式上报。
    unsafe {
        scan_network_ip_stream(
            local_ip, hosts, host_count, out, capacity, progress, None, user, cancel,
        )
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn formats_network_order_ipv4() {
        assert_eq!(ipv4_text(0x0100007F), "127.0.0.1");
        assert_eq!(ipv4_text(0x0101A8C0), "192.168.1.1");
    }

    #[test]
    fn formats_mac_bytes_with_dashes() {
        assert_eq!(
            format_mac(&[0xAA, 0xBB, 0xCC, 0xDD, 0xEE, 0xFF]),
            "AA-BB-CC-DD-EE-FF"
        );
        assert_eq!(format_mac(&[0, 1, 2, 3, 4, 5]), "00-01-02-03-04-05");
    }

    #[test]
    fn trims_detail_at_nul_boundary() {
        let mut detail = [0u8; 128];
        detail[..7].copy_from_slice(b"timeout");
        assert_eq!(detail_text(&detail), "timeout");
        assert_eq!(wsa_error_text(0), "无");
    }
}
