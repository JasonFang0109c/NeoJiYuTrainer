//! 反弹终端的 TCP 会话：监听目标回连、收发字节并缓冲输出。

use std::collections::VecDeque;
use std::ffi::{c_char, c_int};
use std::ptr;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread::{self, JoinHandle};

use crate::net_utils::{
    INVALID_SOCKET, SO_RCVTIMEO, SO_SNDTIMEO, SockAddrIn, WSAETIMEDOUT, WSAEWOULDBLOCK,
    WsaSession, accept_client, close_socket, create_tcp_listener, format_peer_address,
    join_timeout, last_wsa_error, recv_into, select_read, send_all_raw,
    set_socket_timeout, shutdown_socket,
};

const READ_SIZE: usize = 8192;
const INCOMING_LIMIT: usize = 1024 * 1024;

struct ShellState {
    client: usize,
    incoming: VecDeque<u8>,
    address: String,
}

impl ShellState {
    fn new() -> Self {
        Self {
            client: INVALID_SOCKET,
            incoming: VecDeque::new(),
            address: String::new(),
        }
    }

    fn append_incoming(&mut self, data: &[u8]) {
        if data.is_empty() {
            return;
        }
        let new_size = self.incoming.len() + data.len();
        if new_size > INCOMING_LIMIT * 2 {
            let drop = new_size - INCOMING_LIMIT;
            let drop = drop.min(self.incoming.len());
            let _ = self.incoming.drain(..drop);
        }
        self.incoming.extend(data.iter().copied());
    }
}

struct ShellServer {
    listener: usize,
    accept_thread: Mutex<Option<JoinHandle<()>>>,
    readers: Mutex<Vec<JoinHandle<()>>>,
    stop: AtomicBool,
    state: Mutex<ShellState>,
    port: u16,
    _wsa: WsaSession,
}

fn reader_thread(server: Arc<ShellServer>, client: usize) {
    let mut buffer = [0u8; READ_SIZE];
    while !server.stop.load(Ordering::SeqCst) {
        // SAFETY: client 来自 accept，buffer 可写。
        let read = unsafe { recv_into(client, &mut buffer) };
        if read > 0 {
            let mut state = server
                .state
                .lock()
                .unwrap_or_else(|error| error.into_inner());
            if state.client == client {
                state.append_incoming(&buffer[..read as usize]);
            }
            continue;
        }
        if read == 0 {
            break;
        }
        let error = last_wsa_error();
        if error == WSAETIMEDOUT || error == WSAEWOULDBLOCK {
            continue;
        }
        break;
    }
    {
        let mut state = server
            .state
            .lock()
            .unwrap_or_else(|error| error.into_inner());
        if state.client == client {
            state.client = INVALID_SOCKET;
            state.address.clear();
        }
    }
    shutdown_socket(client);
    close_socket(client);
}

fn accept_thread(server: Arc<ShellServer>) {
    while !server.stop.load(Ordering::SeqCst) {
        // SAFETY: listener 在 Stop 前有效。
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
        set_socket_timeout(client, SO_SNDTIMEO, 1000);
        set_socket_timeout(client, SO_RCVTIMEO, 500);
        let address = format_peer_address(&peer);
        let previous = {
            let mut state = server
                .state
                .lock()
                .unwrap_or_else(|error| error.into_inner());
            let previous = state.client;
            state.client = client;
            state.address = address;
            previous
        };
        if previous != INVALID_SOCKET {
            // 读线程独占关闭旧客户端；这里只唤醒它。
            shutdown_socket(previous);
        }
        let reader_server = Arc::clone(&server);
        match thread::Builder::new()
            .name("neojy-shell-reader".into())
            .spawn(move || reader_thread(reader_server, client))
        {
            Ok(reader) => {
                let mut readers = server
                    .readers
                    .lock()
                    .unwrap_or_else(|error| error.into_inner());
                let mut active = Vec::with_capacity(readers.len() + 1);
                for handle in readers.drain(..) {
                    if handle.is_finished() {
                        let _ = handle.join();
                    } else {
                        active.push(handle);
                    }
                }
                active.push(reader);
                *readers = active;
            }
            Err(_) => {
                let mut state = server
                    .state
                    .lock()
                    .unwrap_or_else(|error| error.into_inner());
                if state.client == client {
                    state.client = INVALID_SOCKET;
                    state.address.clear();
                }
                drop(state);
                shutdown_socket(client);
                close_socket(client);
            }
        }
    }
}

pub unsafe fn shell_server_start(
    bind_host: *const c_char,
    port: u16,
    out_port: *mut c_int,
) -> *mut std::ffi::c_void {
    if out_port.is_null() {
        return ptr::null_mut();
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
    let server = Arc::new(ShellServer {
        listener,
        accept_thread: Mutex::new(None),
        readers: Mutex::new(Vec::new()),
        stop: AtomicBool::new(false),
        state: Mutex::new(ShellState::new()),
        port: actual_port,
        _wsa: wsa,
    });
    let accept_server = Arc::clone(&server);
    match thread::Builder::new()
        .name("neojy-shell-accept".into())
        .spawn(move || accept_thread(accept_server))
    {
        Ok(handle) => {
            *server
                .accept_thread
                .lock()
                .unwrap_or_else(|error| error.into_inner()) = Some(handle);
        }
        Err(_) => {
            close_socket(listener);
            return ptr::null_mut();
        }
    }
    // SAFETY: out_port 已判空。
    unsafe {
        *out_port = server.port as c_int;
    }
    Arc::into_raw(server) as *mut std::ffi::c_void
}

unsafe fn borrow_shell<'a>(handle: *mut std::ffi::c_void) -> Option<&'a ShellServer> {
    if handle.is_null() {
        None
    } else {
        // SAFETY: handle 来自 Arc::into_raw，调用方在 Stop 前保持句柄有效。
        Some(unsafe { &*(handle as *const ShellServer) })
    }
}

pub unsafe fn shell_server_connected(handle: *mut std::ffi::c_void) -> c_int {
    // SAFETY: handle 为空或有效句柄。
    let Some(server) = (unsafe { borrow_shell(handle) }) else {
        return 0;
    };
    let state = server
        .state
        .lock()
        .unwrap_or_else(|error| error.into_inner());
    i32::from(state.client != INVALID_SOCKET)
}

pub unsafe fn shell_server_address(
    handle: *mut std::ffi::c_void,
    buffer: *mut c_char,
    capacity: c_int,
) -> c_int {
    if buffer.is_null() || capacity <= 0 {
        return 0;
    }
    // SAFETY: handle 为空或有效句柄。
    let Some(server) = (unsafe { borrow_shell(handle) }) else {
        return 0;
    };
    let state = server
        .state
        .lock()
        .unwrap_or_else(|error| error.into_inner());
    if state.client == INVALID_SOCKET {
        // SAFETY: buffer 至少 1 字节。
        unsafe {
            buffer.write(0);
        }
        return 0;
    }
    let available = capacity as usize - 1;
    let length = state.address.len().min(available);
    if length > 0 {
        // SAFETY: buffer 至少有 length + 1 字节，source 有效。
        unsafe {
            ptr::copy_nonoverlapping(state.address.as_ptr(), buffer as *mut u8, length);
        }
    }
    // SAFETY: length <= capacity - 1，写入位置在缓冲内。
    unsafe {
        buffer.add(length).write(0);
    }
    length as c_int
}

pub unsafe fn shell_server_poll(
    handle: *mut std::ffi::c_void,
    buffer: *mut c_char,
    capacity: c_int,
) -> c_int {
    if buffer.is_null() || capacity <= 0 {
        return 0;
    }
    // SAFETY: handle 为空或有效句柄。
    let Some(server) = (unsafe { borrow_shell(handle) }) else {
        return 0;
    };
    let mut state = server
        .state
        .lock()
        .unwrap_or_else(|error| error.into_inner());
    let copied = state.incoming.len().min(capacity as usize);
    if copied > 0 {
        // SAFETY: buffer 至少有 capacity 字节。
        let output =
            unsafe { std::slice::from_raw_parts_mut(buffer as *mut u8, copied) };
        for (slot, value) in output.iter_mut().zip(state.incoming.drain(..copied)) {
            *slot = value;
        }
    }
    copied as c_int
}

pub unsafe fn shell_server_send(
    handle: *mut std::ffi::c_void,
    text: *const c_char,
    length: c_int,
) -> c_int {
    if text.is_null() || length < 0 {
        return 0;
    }
    // SAFETY: handle 为空或有效句柄。
    let Some(server) = (unsafe { borrow_shell(handle) }) else {
        return 0;
    };
    let client = {
        let state = server
            .state
            .lock()
            .unwrap_or_else(|error| error.into_inner());
        state.client
    };
    if client == INVALID_SOCKET {
        return 0;
    }
    // SAFETY: text 至少有 length 字节，client 为当前连接句柄。
    let sent = unsafe { send_all_raw(client, text as *const u8, length) };
    i32::from(sent)
}

pub unsafe fn shell_server_stop(handle: *mut std::ffi::c_void) {
    if handle.is_null() {
        return;
    }
    // SAFETY: Stop 消耗句柄持有的 Arc 强引用。
    let server = unsafe { Arc::from_raw(handle as *const ShellServer) };
    server.stop.store(true, Ordering::SeqCst);
    shutdown_socket(server.listener);
    let accept_handle = server
        .accept_thread
        .lock()
        .unwrap_or_else(|error| error.into_inner())
        .take();
    let _ = join_timeout(accept_handle, 2000);
    close_socket(server.listener);
    let (client, readers) = {
        let mut state = server
            .state
            .lock()
            .unwrap_or_else(|error| error.into_inner());
        let client = state.client;
        state.client = INVALID_SOCKET;
        state.address.clear();
        drop(state);
        let mut guard = server
            .readers
            .lock()
            .unwrap_or_else(|error| error.into_inner());
        let readers = std::mem::take(&mut *guard);
        (client, readers)
    };
    if client != INVALID_SOCKET {
        // 读线程负责关闭自己的 client，这里只唤醒它。
        shutdown_socket(client);
    }
    for reader in readers {
        let _ = join_timeout(Some(reader), 2000);
    }
}
