// SPDX-License-Identifier: MIT
//! 网络辅助：IPv4 目标解析、扫描范围、本机地址探测与 ICMP 批量可达性。

use crate::logger;
use crate::net_utils::{icmp_close, icmp_echo_with_handle, icmp_open, read_arp_cache};
use std::ffi::{CStr, CString, c_char, c_void};
use std::net::{Ipv4Addr, SocketAddr, SocketAddrV4, ToSocketAddrs, UdpSocket};
use std::ptr;
use std::sync::atomic::{AtomicBool, AtomicU8, Ordering};
use windows_sys::Win32::Networking::WinSock::gethostname;

const ECHO_WORKERS: usize = 32;

#[derive(Clone, Copy)]
struct TargetSpec {
    start: [u8; 4],
    count: u32,
}

fn parse_ipv4_text(text: &str) -> Option<[u8; 4]> {
    let mut parts = text.split('.');
    let mut octets = [0u8; 4];
    for slot in &mut octets {
        let part = parts.next()?;
        if part.is_empty() || part.len() > 3 {
            return None;
        }
        if part.len() > 1 && part.starts_with('0') {
            return None;
        }
        if !part.bytes().all(|byte| byte.is_ascii_digit()) {
            return None;
        }
        let value: u16 = part.parse().ok()?;
        if value > 255 {
            return None;
        }
        *slot = value as u8;
    }
    if parts.next().is_some() {
        return None;
    }
    Some(octets)
}

fn format_ipv4(octets: [u8; 4]) -> String {
    format!("{}.{}.{}.{}", octets[0], octets[1], octets[2], octets[3])
}

fn parse_target_spec(value: &str) -> Option<TargetSpec> {
    let value = value.trim();
    if value.is_empty() {
        return None;
    }
    if let Some((start, end)) = value.split_once('-') {
        if end.contains('-') || start.contains('-') {
            return None;
        }
        let start_octets = parse_ipv4_text(start)?;
        if end.is_empty() || !end.bytes().all(|byte| byte.is_ascii_digit()) {
            return None;
        }
        let end_octet: u32 = end.parse().ok()?;
        let start_octet = u32::from(start_octets[3]);
        if !(1..=end_octet).contains(&start_octet) || end_octet > 254 {
            return None;
        }
        return Some(TargetSpec {
            start: start_octets,
            count: end_octet - start_octet + 1,
        });
    }
    if value.contains('/') {
        let prefix = value.strip_suffix("/24")?;
        if prefix.contains('/') {
            return None;
        }
        let address = parse_ipv4_text(prefix)?;
        let start = [address[0], address[1], address[2], 1];
        return Some(TargetSpec { start, count: 254 });
    }
    let address = parse_ipv4_text(value)?;
    Some(TargetSpec {
        start: address,
        count: 1,
    })
}

fn address_at(start: [u8; 4], offset: u32) -> [u8; 4] {
    let value = u32::from_be_bytes(start).wrapping_add(offset);
    value.to_be_bytes()
}

/// 目标解析：返回 0 成功、1 空输入、2 格式错误。
///
/// # Safety
/// 输入输出指针必须按契约有效。
pub unsafe fn target_count(ip: *const c_char, out_count: *mut i32) -> i32 {
    if ip.is_null() {
        return 1;
    }
    // SAFETY: 调用方保证 ip 为 C 字符串。
    let text = unsafe { CStr::from_ptr(ip) }.to_string_lossy();
    if text.trim().is_empty() {
        return 1;
    }
    let Some(spec) = parse_target_spec(&text) else {
        return 2;
    };
    if !out_count.is_null() {
        // SAFETY: 调用方保证 out_count 可写。
        unsafe {
            *out_count = spec.count as i32;
        }
    }
    0
}

/// 目标枚举回调：参数为 ASCII IPv4 C 字符串。
pub type NetStringCallback =
    Option<unsafe extern "system" fn(*const c_char, *mut c_void)>;

/// 枚举目标地址，返回 0 成功、1 空输入、2 格式错误。
///
/// # Safety
/// 输入指针与回调上下文由调用方保证有效。
pub unsafe fn target_enumerate(
    ip: *const c_char,
    callback: NetStringCallback,
    context: *mut c_void,
) -> i32 {
    if ip.is_null() {
        return 1;
    }
    // SAFETY: 调用方保证 ip 为 C 字符串。
    let text = unsafe { CStr::from_ptr(ip) }.to_string_lossy();
    if text.trim().is_empty() {
        return 1;
    }
    let Some(spec) = parse_target_spec(&text) else {
        return 2;
    };
    for offset in 0..spec.count {
        let value = format_ipv4(address_at(spec.start, offset));
        let Ok(c_string) = CString::new(value) else {
            continue;
        };
        if let Some(call) = callback {
            // SAFETY: 回调与上下文由调用方保证，临时字符串在调用期间有效。
            unsafe {
                call(c_string.as_ptr(), context);
            }
        }
    }
    0
}

/// 展开扫描范围，返回 0 或 1..4 的错误分类。
///
/// # Safety
/// 输入指针与回调上下文由调用方保证有效。
pub unsafe fn expand_range(
    start: *const c_char,
    end: *const c_char,
    callback: NetStringCallback,
    context: *mut c_void,
) -> i32 {
    if start.is_null() || end.is_null() {
        return 1;
    }
    // SAFETY: 调用方保证输入为 C 字符串。
    let start_text = unsafe { CStr::from_ptr(start) }.to_string_lossy();
    // SAFETY: 同上。
    let end_text = unsafe { CStr::from_ptr(end) }.to_string_lossy();
    let Some(first) = parse_ipv4_text(start_text.trim()) else {
        return 1;
    };
    let Some(last) = parse_ipv4_text(end_text.trim()) else {
        return 1;
    };
    if first[..3] != last[..3] {
        return 2;
    }
    if first[3] > last[3] {
        return 3;
    }
    if !(1..=254).contains(&first[3]) || !(1..=254).contains(&last[3]) {
        return 4;
    }
    for octet in first[3]..=last[3] {
        let value = format_ipv4([first[0], first[1], first[2], octet]);
        let Ok(c_string) = CString::new(value) else {
            continue;
        };
        if let Some(call) = callback {
            // SAFETY: 回调与上下文由调用方保证，临时字符串在调用期间有效。
            unsafe {
                call(c_string.as_ptr(), context);
            }
        }
    }
    0
}

fn read_c_text(ptr: *const c_char) -> Option<String> {
    if ptr.is_null() {
        return None;
    }
    // SAFETY: 调用方保证指针为 C 字符串。
    Some(
        unsafe { CStr::from_ptr(ptr) }
            .to_string_lossy()
            .into_owned(),
    )
}

fn write_c_text(out: *mut c_char, capacity: i32, text: &str) -> i32 {
    if out.is_null() || capacity <= 0 {
        return 0;
    }
    let bytes = text.as_bytes();
    let take = bytes.len().min(capacity as usize - 1);
    // SAFETY: 调用方保证 out 至少可写 capacity 字节。
    unsafe {
        ptr::copy_nonoverlapping(bytes.as_ptr(), out as *mut u8, take);
        *(out as *mut u8).add(take) = 0;
    }
    1
}

/// 校验并规范化发送端 IPv4，成功返回 1。
///
/// # Safety
/// `value` 为 C 字符串；`out` 至少可写 `capacity` 字节。
pub unsafe fn normalize_listen_ipv4(
    value: *const c_char,
    out: *mut c_char,
    capacity: i32,
) -> i32 {
    let Some(text) = read_c_text(value) else {
        return 0;
    };
    let Some(octets) = parse_ipv4_text(text.trim()) else {
        return 0;
    };
    write_c_text(out, capacity, &format_ipv4(octets))
}

fn is_loopback(octets: [u8; 4]) -> bool {
    octets[0] == 127
}

fn is_link_local(octets: [u8; 4]) -> bool {
    octets[0] == 169 && octets[1] == 254
}

fn is_private(octets: [u8; 4]) -> bool {
    let [a, b, c, _] = octets;
    a == 10
        || a == 127
        // RFC 1918 私有地址与 RFC 3927 链路本地地址。
        || (a == 172 && (16..=31).contains(&b))
        || (a == 192 && b == 168)
        || (a == 169 && b == 254)
        || a == 0
        // 198.18.0.0/15 是 RFC 2544 基准测试网段，Mihomo 等 TUN 虚拟网卡常返回；
        // 192.0.2.0/24、198.51.100.0/24、203.0.113.0/24 是 RFC 5737 文档网段。
        || (a == 198 && (b & 0xFE) == 18)
        || (a == 192 && b == 0 && c == 2)
        || (a == 198 && b == 51 && c == 100)
        || (a == 203 && b == 0 && c == 113)
}

fn address_penalty(octets: [u8; 4]) -> i32 {
    let [a, b, _, _] = octets;
    // 172.16.0.0/12（RFC 1918）与 100.64.0.0/10（RFC 6598 运营商级 NAT）
    // 常被 TUN、Docker、WSL 虚拟网卡占用，排序时让它们靠后。
    if (a == 172 && (16..=31).contains(&b)) || (a == 100 && (64..=127).contains(&b)) {
        1
    } else {
        0
    }
}

fn is_usable_local_address(octets: [u8; 4], target: Option<[u8; 4]>) -> bool {
    let [a, b, _, _] = octets;
    if octets == [0, 0, 0, 0] || is_loopback(octets) || is_link_local(octets) {
        return target.is_some_and(is_loopback);
    }
    if (224..=239).contains(&a) || a >= 240 {
        return false;
    }
    // 198.18.0.0/15（RFC 2544 基准测试网段）常由 TUN 虚拟网卡返回，目标无法回连。
    if a == 198 && (b & 0xFE) == 18 {
        return false;
    }
    true
}

fn hostname_candidates() -> Vec<[u8; 4]> {
    let mut buffer = [0u8; 257];
    // SAFETY: buffer 可写且长度与 gethostname 参数一致。
    let result = unsafe { gethostname(buffer.as_mut_ptr(), buffer.len() as i32) };
    if result != 0 {
        return Vec::new();
    }
    // SAFETY: gethostname 成功时 buffer 包含 NUL 结尾主机名。
    let hostname = unsafe { CStr::from_ptr(buffer.as_ptr() as *const c_char) }
        .to_string_lossy()
        .into_owned();
    let mut candidates = Vec::new();
    if let Ok(addresses) = (hostname.as_str(), 0u16).to_socket_addrs() {
        for address in addresses {
            if let SocketAddr::V4(v4) = address {
                let octets = v4.ip().octets();
                if !candidates.contains(&octets) {
                    candidates.push(octets);
                }
            }
        }
    }
    candidates
}

fn detect_local_ip_text(target: Option<&str>) -> String {
    let mut probes: Vec<([u8; 4], u16)> = Vec::new();
    let mut first_target: Option<[u8; 4]> = None;
    if let Some(text) = target {
        if let Some(spec) = parse_target_spec(text) {
            first_target = Some(spec.start);
            probes.push((spec.start, 9));
        } else if !text.trim().is_empty() {
            logger::debug(format!("本机地址探测的目标无效：目标={text}"));
        }
    }
    if probes.is_empty() {
        probes.push(([8, 8, 8, 8], 80));
    }
    let mut route_local: Option<[u8; 4]> = None;
    for (host, port) in probes {
        let bind = SocketAddrV4::new(Ipv4Addr::UNSPECIFIED, 0);
        let socket = match UdpSocket::bind(bind) {
            Ok(value) => value,
            Err(error) => {
                logger::debug(format!("出口地址探测套接字创建失败：{error}"));
                continue;
            }
        };
        let destination = SocketAddrV4::new(Ipv4Addr::from(host), port);
        if let Err(error) = socket.connect(destination) {
            logger::debug(format!(
                "出口地址探测失败：目标={} 原因={error}",
                format_ipv4(host)
            ));
            continue;
        }
        let Ok(SocketAddr::V4(local)) = socket.local_addr() else {
            continue;
        };
        let octets = local.ip().octets();
        route_local = Some(octets);
        if is_usable_local_address(octets, Some(host)) {
            logger::debug(format!(
                "出口地址探测成功：目标={} 本机={}",
                format_ipv4(host),
                format_ipv4(octets)
            ));
            return format_ipv4(octets);
        }
    }
    let candidates = hostname_candidates();
    let mut usable: Vec<[u8; 4]> = candidates
        .into_iter()
        .filter(|value| is_usable_local_address(*value, first_target))
        .collect();
    if !usable.is_empty() {
        let target_prefix = first_target.and_then(|value| {
            if is_loopback(value) {
                None
            } else {
                Some([value[0], value[1]])
            }
        });
        usable.sort_by(|left, right| {
            let same_prefix_left =
                target_prefix.is_some_and(|prefix| [left[0], left[1]] == prefix);
            let same_prefix_right =
                target_prefix.is_some_and(|prefix| [right[0], right[1]] == prefix);
            let key_left = (
                i32::from(!same_prefix_left),
                address_penalty(*left),
                i32::from(!is_private(*left)),
            );
            let key_right = (
                i32::from(!same_prefix_right),
                address_penalty(*right),
                i32::from(!is_private(*right)),
            );
            key_left
                .cmp(&key_right)
                .then_with(|| format_ipv4(*left).cmp(&format_ipv4(*right)))
        });
        if let Some(best) = usable.first() {
            return format_ipv4(*best);
        }
    }
    if let Some(local) = route_local {
        logger::warn(format!(
            "本机地址回退到出口地址：出口={}",
            format_ipv4(local)
        ));
        return format_ipv4(local);
    }
    logger::warn("本机地址探测失败，回退到回环地址");
    "127.0.0.1".to_owned()
}

/// 探测目标电脑可回连的本机 IPv4，写出结果并返回 1。
///
/// # Safety
/// `target` 可为空或 C 字符串；`out` 至少可写 `capacity` 字节。
pub unsafe fn detect_local_ip(
    target: *const c_char,
    out: *mut c_char,
    capacity: i32,
) -> i32 {
    let text = read_c_text(target);
    let result = detect_local_ip_text(text.as_deref());
    write_c_text(out, capacity, &result)
}

fn probe_echo_chunk(
    chunk: &[(usize, [u8; 4])],
    alive: &[AtomicU8],
    available: &AtomicBool,
    timeout_ms: u32,
) {
    // SAFETY: Icmp 句柄由 icmp_open 创建，并在本块结束时关闭。
    let handle = unsafe { icmp_open() };
    let Some(handle) = handle else {
        // 无法打开 ICMP 句柄表示探测不可用，调用方据此返回 -1，
        // 让上层保留“已送达”而不是把所有主机判成离线。
        available.store(false, Ordering::Relaxed);
        return;
    };
    for (index, octets) in chunk {
        let address = u32::from_le_bytes(*octets);
        // SAFETY: handle 有效，地址与缓冲区由本线程持有。
        let ok = unsafe { icmp_echo_with_handle(handle, address, timeout_ms) };
        alive[*index].store(u8::from(ok), Ordering::Relaxed);
    }
    // SAFETY: handle 由 icmp_open 创建且此处关闭一次。
    unsafe {
        icmp_close(handle);
    }
}

/// 批量探测主机 ICMP 可达性，逐项写 1/0 结果，无效地址写 -1。
///
/// # Safety
/// `hosts` 至少包含 `count` 个 C 字符串指针，`results` 至少可写 `count` 字节。
pub unsafe fn ping_hosts(
    hosts: *const *const c_char,
    count: i32,
    timeout_ms: u32,
    results: *mut i8,
) -> i32 {
    if count <= 0 {
        return 0;
    }
    if hosts.is_null() || results.is_null() {
        return -1;
    }
    let total = count as usize;
    let mut valid: Vec<(usize, [u8; 4])> = Vec::new();
    for index in 0..total {
        // SAFETY: hosts 至少包含 count 个指针。
        let host_ptr = unsafe { *hosts.add(index) };
        let mut code = -1i8;
        if let Some(text) = read_c_text(host_ptr)
            && let Some(octets) = parse_ipv4_text(text.trim())
        {
            valid.push((index, octets));
            code = 0;
        }
        // SAFETY: results 至少可写 count 字节。
        unsafe {
            *results.add(index) = code;
        }
    }
    if valid.is_empty() {
        return 0;
    }
    let alive: Vec<AtomicU8> = (0..total).map(|_| AtomicU8::new(0)).collect();
    let available = AtomicBool::new(true);
    let workers = valid.len().clamp(1, ECHO_WORKERS);
    let chunk_size = valid.len().div_ceil(workers);
    std::thread::scope(|scope| {
        for chunk in valid.chunks(chunk_size) {
            let alive_ref = &alive;
            let available_ref = &available;
            let spawned = std::thread::Builder::new()
                .name("neojy-icmp".into())
                .spawn_scoped(scope, move || {
                    probe_echo_chunk(chunk, alive_ref, available_ref, timeout_ms);
                });
            if spawned.is_err() {
                // 线程创建失败时在当前线程完成这一批，避免 panic 跨 FFI 终止进程。
                probe_echo_chunk(chunk, &alive, &available, timeout_ms);
            }
        }
    });
    if !available.load(Ordering::Relaxed) {
        return -1;
    }
    let all_alive = valid
        .iter()
        .all(|(index, _)| alive[*index].load(Ordering::Relaxed) != 0);
    let cache = if all_alive {
        None
    } else {
        Some(read_arp_cache())
    };
    for (index, octets) in valid {
        let mut ok = alive[index].load(Ordering::Relaxed) != 0;
        if !ok
            && let Some(set) = cache.as_ref()
            && set.contains(&u32::from_le_bytes(octets))
        {
            ok = true;
        }
        // SAFETY: index 小于 count，results 至少可写 count 字节。
        unsafe {
            *results.add(index) = i8::from(ok);
        }
    }
    0
}
