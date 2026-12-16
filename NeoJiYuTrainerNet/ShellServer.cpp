// 反弹终端的 TCP 会话：监听目标回连、收发 UTF-8 字节并缓冲输出。
//
// 交互层仍由 Python/终端负责；这里只把 accept、recv、send 与连接替换做成
// 原生线程，避免 GUI 每 120ms 轮询时经过 Python socket 对象。
#include "JiYuNetApi.h"

#include "NetUtils.h"

#include <ws2tcpip.h>

#include <cstring>
#include <string>
#include <vector>

namespace
{
    const int kReadSize = 8192;
    const size_t kIncomingLimit = 1024 * 1024;

    struct ShellServer
    {
        SOCKET listener = INVALID_SOCKET;
        HANDLE acceptThread = nullptr;
        std::vector<HANDLE> readers;
        volatile LONG stop = 0;
        CRITICAL_SECTION lock;
        SOCKET client = INVALID_SOCKET;
        // 固定容量环形缓冲：容量是上限的两倍，积压超过两倍上限时只移动
        // 头指针丢弃旧数据，不再对约 1MB 字符串做整体平移。
        std::vector<char> incoming;
        size_t incomingHead = 0;
        size_t incomingSize = 0;
        std::string address;
        int port = 0;
    };

    void AppendIncoming(ShellServer* server, const char* buffer, size_t read)
    {
        const size_t capacity = server->incoming.size();
        if (capacity == 0 || read == 0)
            return;
        if (server->incomingSize + read > kIncomingLimit * 2)
        {
            const size_t drop = server->incomingSize + read - kIncomingLimit;
            if (drop > 0)
            {
                server->incomingHead = (server->incomingHead + drop) % capacity;
                server->incomingSize -= drop;
            }
        }
        const size_t tail = (server->incomingHead + server->incomingSize) % capacity;
        const size_t first = read < capacity - tail ? read : capacity - tail;
        memcpy(server->incoming.data() + tail, buffer, first);
        if (read > first)
            memcpy(server->incoming.data(), buffer + first, read - first);
        server->incomingSize += read;
    }

    struct ReaderArgument
    {
        ShellServer* server = nullptr;
        SOCKET client = INVALID_SOCKET;
    };

    DWORD WINAPI ReaderThread(void* data)
    {
        auto argument = (ReaderArgument*)data;
        ShellServer* server = argument->server;
        const SOCKET client = argument->client;
        delete argument;
        char buffer[kReadSize];
        while (!server->stop)
        {
            const int read = recv(client, buffer, sizeof(buffer), 0);
            if (read > 0)
            {
                EnterCriticalSection(&server->lock);
                if (server->client == client)
                    AppendIncoming(server, buffer, (size_t)read);
                LeaveCriticalSection(&server->lock);
                continue;
            }
            if (read == 0)
                break;
            const int error = WSAGetLastError();
            if (error == WSAETIMEDOUT || error == WSAEWOULDBLOCK)
                continue;
            break;
        }
        EnterCriticalSection(&server->lock);
        // 只有当前连接才有资格清空；已被新连接替换时保持新连接。
        if (server->client == client)
        {
            server->client = INVALID_SOCKET;
            server->address.clear();
        }
        LeaveCriticalSection(&server->lock);
        shutdown(client, SD_BOTH);
        closesocket(client);
        return 0;
    }

    DWORD WINAPI AcceptThread(void* data)
    {
        auto server = (ShellServer*)data;
        while (!server->stop)
        {
            fd_set readSet;
            FD_ZERO(&readSet);
            FD_SET(server->listener, &readSet);
            timeval timeout = {0, 100 * 1000};
            if (select(0, &readSet, nullptr, nullptr, &timeout) <= 0)
                continue;

            sockaddr_in peer = {};
            int peerLength = sizeof(peer);
            SOCKET client = accept(server->listener, (sockaddr*)&peer, &peerLength);
            if (client == INVALID_SOCKET)
                continue;
            DWORD sendTimeout = 1000;
            setsockopt(client, SOL_SOCKET, SO_SNDTIMEO, (const char*)&sendTimeout,
                       sizeof(sendTimeout));
            DWORD recvTimeout = 500;
            setsockopt(client, SOL_SOCKET, SO_RCVTIMEO, (const char*)&recvTimeout,
                       sizeof(recvTimeout));

            char ip[16] = {};
            InetNtopA(AF_INET, &peer.sin_addr, ip, sizeof(ip));
            char address[32] = {};
            sprintf_s(address, "%s:%u", ip, (unsigned)ntohs(peer.sin_port));

            EnterCriticalSection(&server->lock);
            SOCKET previous = server->client;
            server->client = client;
            server->address = address;
            LeaveCriticalSection(&server->lock);

            if (previous != INVALID_SOCKET)
            {
                // 读线程独占关闭自己的 client；这里只 shutdown 唤醒它。
                // 先关闭再让旧读线程也关一次会造成重复关闭/句柄复用。
                shutdown(previous, SD_BOTH);
            }
            auto argument = new ReaderArgument();
            argument->server = server;
            argument->client = client;
            HANDLE reader =
                CreateThread(nullptr, 0, ReaderThread, argument, 0, nullptr);
            if (reader == nullptr)
            {
                delete argument;
                EnterCriticalSection(&server->lock);
                if (server->client == client)
                {
                    server->client = INVALID_SOCKET;
                    server->address.clear();
                }
                LeaveCriticalSection(&server->lock);
                shutdown(client, SD_BOTH);
                closesocket(client);
                continue;
            }
            EnterCriticalSection(&server->lock);
            // 回收已经结束的读线程句柄，长时间监听时不会只增不减。
            for (auto it = server->readers.begin(); it != server->readers.end();)
            {
                if (WaitForSingleObject(*it, 0) == WAIT_OBJECT_0)
                {
                    CloseHandle(*it);
                    it = server->readers.erase(it);
                }
                else
                    ++it;
            }
            server->readers.push_back(reader);
            LeaveCriticalSection(&server->lock);
        }
        return 0;
    }
} // namespace

extern "C"
{

void* __stdcall JiyuShellServerStart(const char* bindHost, unsigned short port,
                                     int* outPort)
{
    if (outPort == nullptr)
        return nullptr;
    auto server = new ShellServer();
    server->incoming.resize(kIncomingLimit * 2);
    InitializeCriticalSection(&server->lock);
    int listenPort = 0;
    server->listener = NetUtils::CreateTcpListener(bindHost, port, &listenPort);
    if (server->listener == INVALID_SOCKET)
    {
        DeleteCriticalSection(&server->lock);
        delete server;
        return nullptr;
    }
    server->port = listenPort;
    server->acceptThread = CreateThread(nullptr, 0, AcceptThread, server, 0, nullptr);
    if (server->acceptThread == nullptr)
    {
        closesocket(server->listener);
        DeleteCriticalSection(&server->lock);
        delete server;
        WSACleanup();
        return nullptr;
    }
    *outPort = server->port;
    return server;
}

int __stdcall JiyuShellServerConnected(void* handle)
{
    auto server = (ShellServer*)handle;
    if (server == nullptr)
        return 0;
    EnterCriticalSection(&server->lock);
    const int connected = server->client != INVALID_SOCKET;
    LeaveCriticalSection(&server->lock);
    return connected;
}

int __stdcall JiyuShellServerAddress(void* handle, char* buffer, int capacity)
{
    auto server = (ShellServer*)handle;
    if (server == nullptr || buffer == nullptr || capacity <= 0)
        return 0;
    EnterCriticalSection(&server->lock);
    if (server->client == INVALID_SOCKET)
    {
        buffer[0] = '\0';
        LeaveCriticalSection(&server->lock);
        return 0;
    }
    const int length = (int)server->address.size();
    const int copied = length < capacity - 1 ? length : capacity - 1;
    if (copied > 0)
        memcpy(buffer, server->address.data(), (size_t)copied);
    buffer[copied] = '\0';
    LeaveCriticalSection(&server->lock);
    return copied;
}

int __stdcall JiyuShellServerPoll(void* handle, char* buffer, int capacity)
{
    auto server = (ShellServer*)handle;
    if (server == nullptr || buffer == nullptr || capacity <= 0)
        return 0;
    EnterCriticalSection(&server->lock);
    const size_t ringCapacity = server->incoming.size();
    const int length = (int)server->incomingSize;
    const int copied = length < capacity ? length : capacity;
    if (copied > 0 && ringCapacity > 0)
    {
        const size_t first = (size_t)copied < ringCapacity - server->incomingHead
                                 ? (size_t)copied
                                 : ringCapacity - server->incomingHead;
        memcpy(buffer, server->incoming.data() + server->incomingHead, first);
        if ((size_t)copied > first)
            memcpy(buffer + first, server->incoming.data(), (size_t)copied - first);
        server->incomingHead = (server->incomingHead + (size_t)copied) % ringCapacity;
        server->incomingSize -= (size_t)copied;
    }
    LeaveCriticalSection(&server->lock);
    return copied;
}

int __stdcall JiyuShellServerSend(void* handle, const char* text, int length)
{
    auto server = (ShellServer*)handle;
    if (server == nullptr || text == nullptr || length < 0)
        return 0;
    EnterCriticalSection(&server->lock);
    SOCKET client = server->client;
    LeaveCriticalSection(&server->lock);
    // 发送可能被慢客户端阻塞到超时，不能一直占着锁：轮询与状态查询
    // 还要用同一把锁。连接被替换时这里会得到错误，按发送失败处理。
    const bool sent =
        client != INVALID_SOCKET && NetUtils::SendAll(client, text, length);
    return sent ? 1 : 0;
}

void __stdcall JiyuShellServerStop(void* handle)
{
    auto server = (ShellServer*)handle;
    if (server == nullptr)
        return;
    InterlockedExchange(&server->stop, 1);
    shutdown(server->listener, SD_BOTH);
    bool safeToDelete = true;
    if (server->acceptThread != nullptr)
    {
        if (WaitForSingleObject(server->acceptThread, 2000) != WAIT_OBJECT_0)
            safeToDelete = false;
        CloseHandle(server->acceptThread);
        server->acceptThread = nullptr;
    }
    if (server->listener != INVALID_SOCKET)
    {
        closesocket(server->listener);
        server->listener = INVALID_SOCKET;
    }
    EnterCriticalSection(&server->lock);
    SOCKET client = server->client;
    server->client = INVALID_SOCKET;
    server->address.clear();
    std::vector<HANDLE> readers = server->readers;
    server->readers.clear();
    LeaveCriticalSection(&server->lock);
    if (client != INVALID_SOCKET)
        // 读线程负责关闭自己的 client，这里只唤醒它。
        shutdown(client, SD_BOTH);
    for (HANDLE reader : readers)
    {
        if (WaitForSingleObject(reader, 2000) != WAIT_OBJECT_0)
            safeToDelete = false;
        CloseHandle(reader);
    }
    // 有线程未退出时不能销毁 server/临界区，否则线程会访问已释放内存。
    if (!safeToDelete)
        return;
    DeleteCriticalSection(&server->lock);
    delete server;
    WSACleanup();
}

} // extern "C"
