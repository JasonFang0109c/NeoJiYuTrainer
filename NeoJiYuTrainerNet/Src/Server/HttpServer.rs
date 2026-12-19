// SPDX-License-Identifier: MIT
//! 临时脚本与文件 HTTP 服务。

use parking_lot::Mutex;
use std::ffi::{c_char, c_int, c_void};
use std::fs::File;
use std::io::Read;
use std::os::windows::ffi::OsStringExt;
use std::path::PathBuf;
use std::ptr;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, AtomicI32, AtomicI64, Ordering};
use std::thread::{self, JoinHandle};

use crate::JiyuFileServerStatus;
use crate::logger;
use crate::net_utils::{
    INVALID_SOCKET, SO_RCVTIMEO, SO_SNDTIMEO, SockAddrIn, WsaSession, accept_client,
    clone_arc, close_socket, copy_c_string_bytes, copy_wide_string,
    create_tcp_listener, format_peer_address, join_timeout, recv_into, select_read,
    send_all_bytes, set_socket_timeout, shutdown_socket,
};

const READ_BUFFER_SIZE: usize = 2048;
const FILE_CHUNK_SIZE: usize = 256 * 1024;

fn send_not_found(client: usize) {
    let body = b"not found";
    let header = b"HTTP/1.0 404 Not Found\r\nContent-Type: text/plain\r\n\
Content-Length: 9\r\nConnection: close\r\n\r\n";
    let _ = send_all_bytes(client, header);
    let _ = send_all_bytes(client, body);
}

/// 读到空行或缓冲满为止。
fn read_request(client: usize, buffer: &mut [u8; READ_BUFFER_SIZE]) {
    buffer.fill(0);
    let mut used = 0usize;
    while used < buffer.len() - 1 {
        let capacity = buffer.len() - 1 - used;
        // SAFETY: client 为有效连接，buffer 可写。
        let read = unsafe { recv_into(client, &mut buffer[used..used + capacity]) };
        if read <= 0 {
            break;
        }
        used += read as usize;
        buffer[used] = 0;
        let current = &buffer[..used];
        if current.windows(4).any(|window| window == b"\r\n\r\n")
            || current.windows(2).any(|window| window == b"\n\n")
        {
            break;
        }
    }
}

/// 用 httparse 解析请求行与头部，取出方法与完整请求目标（含查询串）。
fn parse_request(buffer: &[u8; READ_BUFFER_SIZE]) -> Option<(String, String)> {
    let end = buffer
        .iter()
        .position(|&byte| byte == 0)
        .unwrap_or(buffer.len());
    let mut headers = [httparse::EMPTY_HEADER; 16];
    let mut request = httparse::Request::new(&mut headers);
    match request.parse(&buffer[..end]) {
        Ok(httparse::Status::Complete(_)) => {}
        _ => return None,
    }
    let method = request.method?;
    let path = request.path?;
    if method.is_empty() || path.is_empty() {
        return None;
    }
    Some((method.to_owned(), path.to_owned()))
}

/// 返回 (类型, 文件编号)：1 脚本，2 文件，0 不匹配。
fn match_request(path: &[u8], token: &[u8]) -> (i32, usize) {
    let Some(rest) = path.strip_prefix(b"/") else {
        return (0, 0);
    };
    if let Some(rest) = rest.strip_prefix(b"b/") {
        if let Some(tail) = rest.strip_prefix(token)
            && (tail.is_empty() || tail[0] == b'?')
        {
            return (1, 0);
        }
        return (0, 0);
    }
    let Some(rest) = rest.strip_prefix(b"f/") else {
        return (0, 0);
    };
    let Some(mut rest) = rest.strip_prefix(token) else {
        return (0, 0);
    };
    if rest.is_empty() || rest[0] == b'?' {
        return (2, 0);
    }
    if rest[0] != b'/' {
        return (0, 0);
    }
    rest = &rest[1..];
    if rest.is_empty() || rest[0] == b'?' {
        return (0, 0);
    }
    let mut value = 0i64;
    let mut cursor = 0usize;
    while cursor < rest.len() && rest[cursor].is_ascii_digit() {
        value = value * 10 + (rest[cursor] - b'0') as i64;
        if value > 1_000_000 {
            return (0, 0);
        }
        cursor += 1;
    }
    if cursor == 0 {
        return (0, 0);
    }
    if cursor < rest.len() && rest[cursor] != b'?' {
        return (0, 0);
    }
    (2, value as usize)
}

fn script_path_matches(server_path: &[u8], request_path: &[u8]) -> bool {
    let request_path = request_path
        .split(|byte| *byte == b'?')
        .next()
        .unwrap_or(request_path);
    server_path.is_empty() || server_path == request_path
}

struct ScriptServer {
    listener: usize,
    stop: AtomicBool,
    body: Mutex<Vec<u8>>,
    path: Vec<u8>,
    served: AtomicI32,
    served_count: AtomicI32,
    clients: Mutex<Vec<String>>,
    sockets: Mutex<Vec<usize>>,
    workers: Mutex<Vec<JoinHandle<()>>>,
    serve_thread: Mutex<Option<JoinHandle<()>>>,
    port: u16,
    _wsa: WsaSession,
}

fn prune_workers(server: &ScriptServer) {
    let mut guard = server.workers.lock();
    let mut active = Vec::with_capacity(guard.len());
    for handle in guard.drain(..) {
        if handle.is_finished() {
            let _ = handle.join();
        } else {
            active.push(handle);
        }
    }
    *guard = active;
}

fn serve_script(server: &ScriptServer, client: usize) -> bool {
    let body = server.body.lock().clone();
    let header = format!(
        "HTTP/1.0 200 OK\r\nContent-Type: text/plain; charset=utf-8\r\n\
Content-Length: {}\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n",
        body.len()
    );
    if send_all_bytes(client, header.as_bytes()) && send_all_bytes(client, &body) {
        server.served.store(1, Ordering::SeqCst);
        return true;
    }
    false
}

fn script_client_thread(server: Arc<ScriptServer>, client: usize, client_ip: String) {
    set_socket_timeout(client, SO_RCVTIMEO, 1000);
    set_socket_timeout(client, SO_SNDTIMEO, 1000);
    let mut request = [0u8; READ_BUFFER_SIZE];
    read_request(client, &mut request);
    let parsed = parse_request(&request);
    let is_get = parsed.as_ref().is_some_and(|(method, _)| method == "GET");
    let path_ok = parsed
        .as_ref()
        .is_some_and(|(_, path)| script_path_matches(&server.path, path.as_bytes()));
    if is_get && path_ok {
        if serve_script(&server, client) {
            let mut clients = server.clients.lock();
            if !clients.iter().any(|known| known == &client_ip) {
                clients.push(client_ip);
                server.served_count.fetch_add(1, Ordering::SeqCst);
            }
        }
    } else {
        send_not_found(client);
    }
    shutdown_socket(client);
    close_socket(client);
    let mut sockets = server.sockets.lock();
    if let Some(position) = sockets.iter().position(|&socket| socket == client) {
        sockets.remove(position);
    }
}

fn script_serve_thread(server: Arc<ScriptServer>) {
    while !server.stop.load(Ordering::SeqCst) {
        // SAFETY: listener 有效直到 stop 设置后关闭。
        let (ready, set) = unsafe { select_read(&[server.listener], 100) };
        if ready <= 0 || !set.contains(server.listener) {
            continue;
        }
        let mut peer = SockAddrIn::default();
        // SAFETY: listener 有效。
        let client = unsafe { accept_client(server.listener, &mut peer) };
        if client == INVALID_SOCKET {
            continue;
        }
        prune_workers(&server);
        let client_ip = format_peer_address(&peer)
            .rsplit_once(':')
            .map(|(ip, _)| ip.to_string())
            .unwrap_or_default();
        server.sockets.lock().push(client);
        let worker_server = Arc::clone(&server);
        match thread::Builder::new()
            .name("neojy-script-client".into())
            .spawn(move || script_client_thread(worker_server, client, client_ip))
        {
            Ok(handle) => {
                server.workers.lock().push(handle);
            }
            Err(_) => {
                shutdown_socket(client);
                close_socket(client);
                let mut sockets = server.sockets.lock();
                if let Some(position) =
                    sockets.iter().position(|&socket| socket == client)
                {
                    sockets.remove(position);
                }
            }
        }
    }
}

pub unsafe fn script_server_start_ex(
    bind_host: *const c_char,
    port: u16,
    body: *const c_void,
    length: c_int,
    path: *const c_char,
    out_port: *mut c_int,
) -> *mut c_void {
    if body.is_null() || length < 0 || out_port.is_null() {
        return ptr::null_mut();
    }
    let Some(wsa) = WsaSession::start() else {
        return ptr::null_mut();
    };
    // SAFETY: 调用方已经启动 Winsock，bind_host 可为空或 NUL 结尾字符串。
    let Some((listener, actual_port)) =
        (unsafe { create_tcp_listener(bind_host, port) })
    else {
        return ptr::null_mut();
    };
    let body_bytes = if length > 0 {
        // SAFETY: 调用方保证 body 至少有 length 字节。
        unsafe {
            std::slice::from_raw_parts(body as *const u8, length as usize).to_vec()
        }
    } else {
        Vec::new()
    };
    let path_bytes = if path.is_null() {
        Vec::new()
    } else {
        // SAFETY: path 为 NUL 结尾字符串。
        unsafe { copy_c_string_bytes(path) }
    };
    let server = Arc::new(ScriptServer {
        listener,
        stop: AtomicBool::new(false),
        body: Mutex::new(body_bytes),
        path: path_bytes,
        served: AtomicI32::new(0),
        served_count: AtomicI32::new(0),
        clients: Mutex::new(Vec::new()),
        sockets: Mutex::new(Vec::new()),
        workers: Mutex::new(Vec::new()),
        serve_thread: Mutex::new(None),
        port: actual_port,
        _wsa: wsa,
    });
    let thread_server = Arc::clone(&server);
    match thread::Builder::new()
        .name("neojy-script-serve".into())
        .spawn(move || script_serve_thread(thread_server))
    {
        Ok(handle) => {
            *server.serve_thread.lock() = Some(handle);
        }
        Err(_) => {
            close_socket(listener);
            return ptr::null_mut();
        }
    }
    // SAFETY: out_port 已经判空。
    unsafe {
        *out_port = server.port as c_int;
    }
    Arc::into_raw(server) as *mut c_void
}

pub unsafe fn script_server_start(
    bind_host: *const c_char,
    port: u16,
    body: *const c_void,
    length: c_int,
    out_port: *mut c_int,
) -> *mut c_void {
    // SAFETY: 直接转发到带路径的入口，path 传空表示任意路径。
    unsafe {
        script_server_start_ex(bind_host, port, body, length, ptr::null(), out_port)
    }
}

unsafe fn borrow_script<'a>(handle: *mut c_void) -> Option<&'a ScriptServer> {
    if handle.is_null() {
        None
    } else {
        // SAFETY: handle 来自 Arc::into_raw，调用方在 Stop 前保持句柄有效。
        Some(unsafe { &*(handle as *const ScriptServer) })
    }
}

pub unsafe fn script_server_served(handle: *mut c_void) -> c_int {
    // SAFETY: handle 为空或有效句柄。
    let Some(server) = (unsafe { borrow_script(handle) }) else {
        return 0;
    };
    i32::from(server.served.load(Ordering::SeqCst) != 0)
}

pub unsafe fn script_server_served_count(handle: *mut c_void) -> c_int {
    // SAFETY: handle 为空或有效句柄。
    let Some(server) = (unsafe { borrow_script(handle) }) else {
        return 0;
    };
    server.served_count.load(Ordering::SeqCst)
}

pub unsafe fn script_server_set_body(
    handle: *mut c_void,
    body: *const c_void,
    length: c_int,
) -> c_int {
    // SAFETY: handle/body 由调用方传入并按契约使用。
    let Some(server) = (unsafe { borrow_script(handle) }) else {
        return 0;
    };
    if body.is_null() || length < 0 {
        return 0;
    }
    let bytes = if length > 0 {
        // SAFETY: body 至少有 length 字节。
        unsafe {
            std::slice::from_raw_parts(body as *const u8, length as usize).to_vec()
        }
    } else {
        Vec::new()
    };
    *server.body.lock() = bytes;
    1
}

pub unsafe fn script_server_stop(handle: *mut c_void) {
    if handle.is_null() {
        return;
    }
    // SAFETY: Stop 消耗句柄持有的 Arc 强引用。
    let server = unsafe { Arc::from_raw(handle as *const ScriptServer) };
    server.stop.store(true, Ordering::SeqCst);
    shutdown_socket(server.listener);
    let serve_handle = server.serve_thread.lock().take();
    let serve_joined = join_timeout(serve_handle, 5000);
    close_socket(server.listener);
    let workers = {
        let mut guard = server.workers.lock();
        std::mem::take(&mut *guard)
    };
    for handle in workers {
        let _ = join_timeout(Some(handle), 5000);
    }
    let _ = serve_joined;
}

struct FileServer {
    listener: usize,
    stop: AtomicBool,
    token: Vec<u8>,
    script: Mutex<Vec<u8>>,
    paths: Vec<Vec<u16>>,
    requested_stage: AtomicI32,
    served_count: AtomicI32,
    served_flags: Vec<AtomicI32>,
    error_code: AtomicI32,
    bytes_sent: AtomicI64,
    started: AtomicBool,
    thread: Mutex<Option<JoinHandle<()>>>,
    port: u16,
    _wsa: WsaSession,
}

fn serve_file(server: &FileServer, client: usize, index: usize) {
    if index >= server.paths.len() {
        server.error_code.store(4, Ordering::SeqCst);
        send_not_found(client);
        return;
    }
    let path = PathBuf::from(std::ffi::OsString::from_wide(&server.paths[index]));
    let mut source = match File::open(path) {
        Ok(file) => file,
        Err(_) => {
            server.error_code.store(4, Ordering::SeqCst);
            send_not_found(client);
            return;
        }
    };
    let size = match source.metadata() {
        Ok(metadata) => match i64::try_from(metadata.len()) {
            Ok(value) => value,
            Err(_) => {
                server.error_code.store(4, Ordering::SeqCst);
                send_not_found(client);
                return;
            }
        },
        Err(_) => {
            server.error_code.store(4, Ordering::SeqCst);
            send_not_found(client);
            return;
        }
    };
    let header = format!(
        "HTTP/1.0 200 OK\r\nContent-Type: application/octet-stream\r\n\
Content-Length: {size}\r\nCache-Control: no-store\r\n\
Content-Disposition: attachment\r\nConnection: close\r\n\r\n"
    );
    server.requested_stage.store(2, Ordering::SeqCst);
    if !send_all_bytes(client, header.as_bytes()) {
        server.error_code.store(1, Ordering::SeqCst);
        return;
    }
    let mut buffer = vec![0u8; FILE_CHUNK_SIZE];
    let mut sent_total = 0i64;
    while !server.stop.load(Ordering::SeqCst) && sent_total < size {
        let want = (size - sent_total).min(buffer.len() as i64) as usize;
        let read = match source.read(&mut buffer[..want]) {
            Ok(value) => value,
            Err(error) => {
                logger::warn(format!("文件读取失败：index={index} error={error}"));
                server.error_code.store(3, Ordering::SeqCst);
                return;
            }
        };
        if read == 0 {
            break;
        }
        if !send_all_bytes(client, &buffer[..read]) {
            server.error_code.store(2, Ordering::SeqCst);
            return;
        }
        sent_total += read as i64;
        server.bytes_sent.fetch_add(read as i64, Ordering::SeqCst);
    }
    if sent_total == size {
        if server.served_flags[index]
            .compare_exchange(0, 1, Ordering::SeqCst, Ordering::SeqCst)
            .is_ok()
        {
            server.served_count.fetch_add(1, Ordering::SeqCst);
        }
    } else {
        server.error_code.store(3, Ordering::SeqCst);
    }
}

fn file_serve_thread(server: Arc<FileServer>) {
    while !server.stop.load(Ordering::SeqCst) {
        // SAFETY: listener 有效直到 Stop 在等待线程前关闭。
        let (ready, set) = unsafe { select_read(&[server.listener], 100) };
        if ready <= 0 || !set.contains(server.listener) {
            continue;
        }
        let mut peer = SockAddrIn::default();
        // SAFETY: listener 有效。
        let client = unsafe { accept_client(server.listener, &mut peer) };
        if client == INVALID_SOCKET {
            continue;
        }
        set_socket_timeout(client, SO_RCVTIMEO, 1000);
        set_socket_timeout(client, SO_SNDTIMEO, 1000);
        let mut request = [0u8; READ_BUFFER_SIZE];
        read_request(client, &mut request);
        let parsed = parse_request(&request);
        let matched = match parsed {
            Some((method, path)) if method == "GET" => {
                let (kind, index) = match_request(path.as_bytes(), &server.token);
                (kind, index)
            }
            _ => (0, 0),
        };
        match matched {
            (1, _) => {
                let _ = server.requested_stage.compare_exchange(
                    0,
                    1,
                    Ordering::SeqCst,
                    Ordering::SeqCst,
                );
                let script = server.script.lock().clone();
                let header = format!(
                    "HTTP/1.0 200 OK\r\nContent-Type: text/plain; charset=utf-8\r\n\
Content-Length: {}\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n",
                    script.len()
                );
                if send_all_bytes(client, header.as_bytes()) {
                    let _ = send_all_bytes(client, &script);
                }
            }
            (2, index) => {
                server.requested_stage.store(2, Ordering::SeqCst);
                serve_file(&server, client, index);
            }
            _ => send_not_found(client),
        }
        shutdown_socket(client);
        close_socket(client);
    }
}

pub unsafe fn file_server_create(
    bind_host: *const c_char,
    port: u16,
    token: *const c_char,
    paths: *const *const u16,
    sizes: *const i64,
    count: c_int,
    out_port: *mut c_int,
) -> *mut c_void {
    if token.is_null()
        || paths.is_null()
        || sizes.is_null()
        || count <= 0
        || out_port.is_null()
    {
        return ptr::null_mut();
    }
    let count = count as usize;
    // SAFETY: sizes 至少有 count 个 long long。
    let size_list = unsafe { std::slice::from_raw_parts(sizes, count).to_vec() };
    if size_list.iter().any(|&size| size < 0) {
        return ptr::null_mut();
    }
    let mut path_list = Vec::with_capacity(count);
    for index in 0..count {
        // SAFETY: paths 至少有 count 个指针，每个可空或宽字符串。
        let path_ptr = unsafe { *paths.add(index) };
        // SAFETY: path_ptr 可空或 NUL 结尾宽字符串。
        let mut path = unsafe { copy_wide_string(path_ptr) };
        if path.last() == Some(&0) {
            path.pop();
        }
        path_list.push(path);
    }
    let Some(wsa) = WsaSession::start() else {
        return ptr::null_mut();
    };
    // SAFETY: bind_host 可为空或 NUL 结尾地址字符串。
    let Some((listener, actual_port)) =
        (unsafe { create_tcp_listener(bind_host, port) })
    else {
        return ptr::null_mut();
    };
    let flags = (0..count).map(|_| AtomicI32::new(0)).collect();
    // SAFETY: token 为调用方按 C ABI 提供的 NUL 结尾字节串。
    let token_bytes = unsafe { copy_c_string_bytes(token) };
    let server = Arc::new(FileServer {
        listener,
        stop: AtomicBool::new(false),
        token: token_bytes,
        script: Mutex::new(Vec::new()),
        paths: path_list,
        requested_stage: AtomicI32::new(0),
        served_count: AtomicI32::new(0),
        served_flags: flags,
        error_code: AtomicI32::new(0),
        bytes_sent: AtomicI64::new(0),
        started: AtomicBool::new(false),
        thread: Mutex::new(None),
        port: actual_port,
        _wsa: wsa,
    });
    // SAFETY: out_port 已判空。
    unsafe {
        *out_port = server.port as c_int;
    }
    Arc::into_raw(server) as *mut c_void
}

unsafe fn borrow_file<'a>(handle: *mut c_void) -> Option<&'a FileServer> {
    if handle.is_null() {
        None
    } else {
        // SAFETY: handle 来自 Arc::into_raw，调用方在 Stop 前保持句柄有效。
        Some(unsafe { &*(handle as *const FileServer) })
    }
}

pub unsafe fn file_server_set_script(
    handle: *mut c_void,
    body: *const c_void,
    length: c_int,
) -> c_int {
    // SAFETY: handle 为空或有效句柄。
    let Some(server) = (unsafe { borrow_file(handle) }) else {
        return 0;
    };
    if body.is_null() || length < 0 || server.started.load(Ordering::SeqCst) {
        return 0;
    }
    let bytes = if length > 0 {
        // SAFETY: body 至少有 length 字节。
        unsafe {
            std::slice::from_raw_parts(body as *const u8, length as usize).to_vec()
        }
    } else {
        Vec::new()
    };
    *server.script.lock() = bytes;
    1
}

pub unsafe fn file_server_start(handle: *mut c_void) -> c_int {
    // SAFETY: handle 为空或有效句柄。
    let Some(server) = (unsafe { borrow_file(handle) }) else {
        return 0;
    };
    if server.started.load(Ordering::SeqCst) {
        return 0;
    }
    // SAFETY: 句柄强引用仍然存在，克隆一份 Arc 交给服务线程。
    let thread_server = unsafe { clone_arc(handle as *const FileServer) };
    match thread::Builder::new()
        .name("neojy-file-serve".into())
        .spawn(move || file_serve_thread(thread_server))
    {
        Ok(thread) => {
            server.started.store(true, Ordering::SeqCst);
            *server.thread.lock() = Some(thread);
            1
        }
        Err(_) => 0,
    }
}

pub unsafe fn file_server_get_status(
    handle: *mut c_void,
    status: *mut JiyuFileServerStatus,
) -> c_int {
    if status.is_null() {
        return 0;
    }
    // SAFETY: handle 为空或有效句柄。
    let Some(server) = (unsafe { borrow_file(handle) }) else {
        return 0;
    };
    // SAFETY: status 已判空且由调用方提供可写内存。
    unsafe {
        let output = &mut *status;
        output.requested_stage = server.requested_stage.load(Ordering::SeqCst);
        output.served_count = server.served_count.load(Ordering::SeqCst);
        output.bytes_sent = server.bytes_sent.load(Ordering::SeqCst);
        output.error_code = server.error_code.load(Ordering::SeqCst);
    }
    1
}

pub unsafe fn file_server_stop(handle: *mut c_void) {
    if handle.is_null() {
        return;
    }
    // SAFETY: Stop 消耗句柄持有的 Arc 强引用。
    let server = unsafe { Arc::from_raw(handle as *const FileServer) };
    server.stop.store(true, Ordering::SeqCst);
    shutdown_socket(server.listener);
    let thread = server.thread.lock().take();
    if !join_timeout(thread, 5000) {
        logger::warn("HTTP 文件服务线程未在超时内退出");
    }
    // 监听套接字在等待线程前已经关闭以防新连接；发送线程持有 Arc，
    // 即使超时也会自行结束并释放剩余资源。
    close_socket(server.listener);
}

#[cfg(test)]
mod tests {
    use super::*;

    fn request_buffer(text: &str) -> [u8; READ_BUFFER_SIZE] {
        let mut buffer = [0u8; READ_BUFFER_SIZE];
        let bytes = text.as_bytes();
        buffer[..bytes.len()].copy_from_slice(bytes);
        buffer
    }

    #[test]
    fn parses_request_line_and_query() {
        let buffer = request_buffer("GET /b/token?x=1 HTTP/1.1\r\nHost: local\r\n\r\n");
        assert_eq!(
            parse_request(&buffer),
            Some(("GET".to_owned(), "/b/token?x=1".to_owned()))
        );
    }

    #[test]
    fn rejects_incomplete_or_invalid_request() {
        assert_eq!(parse_request(&request_buffer("GET")), None);
        assert_eq!(parse_request(&request_buffer("\r\n\r\n")), None);
    }

    #[test]
    fn script_path_ignores_query_string() {
        assert!(script_path_matches(b"", b"/any?x=1"));
        assert!(script_path_matches(b"/b/token", b"/b/token?x=1"));
        assert!(script_path_matches(b"/b/token", b"/b/token"));
        assert!(!script_path_matches(b"/b/token", b"/b/other?x=1"));
        assert!(!script_path_matches(b"/b/token", b"/b/token/extra"));
    }
}
