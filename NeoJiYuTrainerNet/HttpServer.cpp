// 临时脚本与文件 HTTP 服务。
//
// 蓝屏、提权、反弹终端只需要“任何路径都回同一份脚本”；文件传送需要按
// /b/<token> 与 /f/<token>/<index> 返回脚本和文件。两者都在 C++ 里完成
// 绑定、监听与发送，Python 只负责生成脚本、轮询状态与展示进度。
#include "JiYuNetApi.h"

#include <ws2tcpip.h>

#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

namespace
{
    struct ScriptServer
    {
        SOCKET listener = INVALID_SOCKET;
        std::vector<char> body;
        volatile LONG served = 0;
        volatile LONG servedCount = 0;
        std::vector<std::string> clients;
        std::string path;
        CRITICAL_SECTION lock;
        std::vector<SOCKET> sockets;
        std::vector<HANDLE> workers;
        volatile LONG stop = 0;
        HANDLE thread = nullptr;
        int port = 0;
    };

    struct FileServer
    {
        SOCKET listener = INVALID_SOCKET;
        HANDLE thread = nullptr;
        volatile LONG stop = 0;
        std::string token;
        std::vector<char> script;
        std::vector<std::wstring> paths;
        std::vector<long long> sizes;
        volatile LONG requestedStage = 0;
        volatile LONG servedCount = 0;
        std::vector<LONG> servedFlags;
        volatile LONG errorCode = 0;
        volatile LONGLONG bytesSent = 0;
        volatile PVOID activeClient = nullptr;
        int port = 0;
        bool started = false;
    };

    bool SendAll(SOCKET sock, const char* data, int length)
    {
        int sent = 0;
        while (sent < length)
        {
            const int result = send(sock, data + sent, length - sent, 0);
            if (result <= 0)
                return false;
            sent += result;
        }
        return true;
    }

    void SendFileNotFound(SOCKET client)
    {
        const char body[] = "not found";
        const char header[] = "HTTP/1.0 404 Not Found\r\nContent-Type: text/plain\r\n"
                              "Content-Length: 9\r\nConnection: close\r\n\r\n";
        SendAll(client, header, (int)strlen(header));
        SendAll(client, body, 9);
    }

    // 读到空行或缓冲满为止。慢链路下 GET 请求可能分多个 TCP 段到达，
    // 只 recv 一次会把请求当成非 GET 直接断开。
    void ReadRequest(SOCKET client, char* buffer, int capacity)
    {
        int used = 0;
        buffer[0] = '\0';
        while (used < capacity - 1)
        {
            const int read = recv(client, buffer + used, capacity - 1 - used, 0);
            if (read <= 0)
                break;
            used += read;
            buffer[used] = '\0';
            if (strstr(buffer, "\r\n\r\n") != nullptr ||
                strstr(buffer, "\n\n") != nullptr)
                break;
        }
    }

    // 返回 1 表示脚本、2 表示文件，index 为文件序号；返回 0 表示路径不匹配。
    int MatchRequest(const char* path, const std::string& token, int* index)
    {
        if (path == nullptr || path[0] != '/')
            return 0;
        const char* rest = path + 1;
        if (strncmp(rest, "b/", 2) == 0)
        {
            rest += 2;
            if (strncmp(rest, token.c_str(), token.size()) != 0)
                return 0;
            rest += token.size();
            return (*rest == '\0' || *rest == '?') ? 1 : 0;
        }
        if (strncmp(rest, "f/", 2) != 0)
            return 0;
        rest += 2;
        if (strncmp(rest, token.c_str(), token.size()) != 0)
            return 0;
        rest += token.size();
        *index = 0;
        if (*rest == '\0' || *rest == '?')
            return 2;
        if (*rest == '/')
        {
            rest++;
            if (*rest == '\0' || *rest == '?')
                return 0;
            char* end = nullptr;
            const long value = strtol(rest, &end, 10);
            if (end == rest || value < 0 || value > 1000000)
                return 0;
            if (*end != '\0' && *end != '?')
                return 0;
            *index = (int)value;
            return 2;
        }
        return 0;
    }

    bool ServeScript(ScriptServer* server, SOCKET client)
    {
        std::vector<char> body;
        EnterCriticalSection(&server->lock);
        body = server->body;
        LeaveCriticalSection(&server->lock);

        char header[256] = {};
        const int headerLength =
            sprintf_s(header,
                      "HTTP/1.0 200 OK\r\nContent-Type: text/plain; charset=utf-8\r\n"
                      "Content-Length: %d\r\nCache-Control: no-store\r\n"
                      "Connection: close\r\n\r\n",
                      (int)body.size());
        if (SendAll(client, header, headerLength) &&
            SendAll(client, body.data(), (int)body.size()))
        {
            InterlockedExchange(&server->served, 1);
            return true;
        }
        return false;
    }

    struct ScriptClientArgument
    {
        ScriptServer* server = nullptr;
        SOCKET client = INVALID_SOCKET;
        char clientIp[16] = {};
    };

    DWORD WINAPI ScriptClientThread(void* data)
    {
        auto argument = (ScriptClientArgument*)data;
        ScriptServer* server = argument->server;
        SOCKET client = argument->client;
        std::string clientIp = argument->clientIp;
        delete argument;

        DWORD recvTimeout = 1000;
        setsockopt(client, SOL_SOCKET, SO_RCVTIMEO, (const char*)&recvTimeout,
                   sizeof(recvTimeout));
        DWORD sendTimeout = 1000;
        setsockopt(client, SOL_SOCKET, SO_SNDTIMEO, (const char*)&sendTimeout,
                   sizeof(sendTimeout));
        char request[2048] = {};
        ReadRequest(client, request, sizeof(request));
        char method[8] = {};
        char requestPath[1024] = {};
        const bool isGet =
            sscanf_s(request, "%7s %1023s", method, (unsigned)sizeof(method),
                     requestPath, (unsigned)sizeof(requestPath)) == 2 &&
            strcmp(method, "GET") == 0;
        const bool pathOk =
            server->path.empty() || strcmp(requestPath, server->path.c_str()) == 0;
        if (isGet && pathOk)
        {
            // 只有脚本真正发送成功才算“已取走”；404、探测端口和半途断开
            // 都不能让 Python 侧的 wait() 提前认为目标已经拿到脚本。
            if (ServeScript(server, client))
            {
                EnterCriticalSection(&server->lock);
                bool fresh = true;
                for (const std::string& known : server->clients)
                {
                    if (known == clientIp)
                    {
                        fresh = false;
                        break;
                    }
                }
                if (fresh)
                {
                    server->clients.push_back(clientIp);
                    InterlockedIncrement(&server->servedCount);
                }
                LeaveCriticalSection(&server->lock);
            }
        }
        else
            SendFileNotFound(client);
        shutdown(client, SD_BOTH);
        closesocket(client);
        EnterCriticalSection(&server->lock);
        for (size_t i = 0; i < server->sockets.size(); i++)
        {
            if (server->sockets[i] == client)
            {
                server->sockets.erase(server->sockets.begin() + i);
                break;
            }
        }
        LeaveCriticalSection(&server->lock);
        return 0;
    }

    void PruneScriptWorkers(ScriptServer* server)
    {
        // 连接线程结束后回收句柄，否则长时间监听时 workers 只增不减。
        EnterCriticalSection(&server->lock);
        for (auto it = server->workers.begin(); it != server->workers.end();)
        {
            if (WaitForSingleObject(*it, 0) == WAIT_OBJECT_0)
            {
                CloseHandle(*it);
                it = server->workers.erase(it);
            }
            else
                ++it;
        }
        LeaveCriticalSection(&server->lock);
    }

    DWORD WINAPI ScriptServeThread(void* data)
    {
        auto server = (ScriptServer*)data;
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
            PruneScriptWorkers(server);

            char clientIp[16] = {};
            InetNtopA(AF_INET, &peer.sin_addr, clientIp, sizeof(clientIp));
            EnterCriticalSection(&server->lock);
            server->sockets.push_back(client);
            LeaveCriticalSection(&server->lock);

            // 每个连接独立线程处理，慢客户端不会阻塞其他目标取脚本。
            auto argument = new ScriptClientArgument();
            argument->server = server;
            argument->client = client;
            strcpy_s(argument->clientIp, clientIp);
            HANDLE worker =
                CreateThread(nullptr, 0, ScriptClientThread, argument, 0, nullptr);
            if (worker == nullptr)
            {
                delete argument;
                shutdown(client, SD_BOTH);
                closesocket(client);
                EnterCriticalSection(&server->lock);
                for (size_t i = 0; i < server->sockets.size(); i++)
                {
                    if (server->sockets[i] == client)
                    {
                        server->sockets.erase(server->sockets.begin() + i);
                        break;
                    }
                }
                LeaveCriticalSection(&server->lock);
                continue;
            }
            EnterCriticalSection(&server->lock);
            if (worker != nullptr)
                server->workers.push_back(worker);
            LeaveCriticalSection(&server->lock);
        }
        return 0;
    }

    void ServeFile(FileServer* server, SOCKET client, int index)
    {
        if (index < 0 || index >= (int)server->paths.size())
        {
            InterlockedExchange(&server->errorCode, 4);
            SendFileNotFound(client);
            return;
        }
        FILE* file = nullptr;
        if (_wfopen_s(&file, server->paths[index].c_str(), L"rb") != 0 ||
            file == nullptr)
        {
            InterlockedExchange(&server->errorCode, 4);
            SendFileNotFound(client);
            return;
        }
        // 以启动文件服务时记录的大小为准：传送期间源文件被追加/截断时，
        // Content-Length 仍然对得上；截短会在发送循环里按不完整处理。
        const long long size = server->sizes[index];
        char header[320] = {};
        const int headerLength =
            sprintf_s(header,
                      "HTTP/1.0 200 OK\r\nContent-Type: application/octet-stream\r\n"
                      "Content-Length: %lld\r\nCache-Control: no-store\r\n"
                      "Content-Disposition: attachment\r\nConnection: close\r\n\r\n",
                      size);
        InterlockedExchange(&server->requestedStage, 2);
        if (!SendAll(client, header, headerLength))
        {
            InterlockedExchange(&server->errorCode, 1);
            fclose(file);
            return;
        }
        std::vector<char> buffer(256 * 1024);
        long long sentTotal = 0;
        while (!server->stop && sentTotal < size)
        {
            const size_t want = (size_t)((size - sentTotal) < (long long)buffer.size()
                                             ? (size - sentTotal)
                                             : (long long)buffer.size());
            const size_t read = fread(buffer.data(), 1, want, file);
            if (read == 0)
                break;
            if (!SendAll(client, buffer.data(), (int)read))
            {
                InterlockedExchange(&server->errorCode, 2);
                fclose(file);
                return;
            }
            sentTotal += (long long)read;
            InterlockedAdd64(&server->bytesSent, (LONGLONG)read);
        }
        fclose(file);
        if (sentTotal == size)
        {
            if (InterlockedExchange(&server->servedFlags[index], 1) == 0)
                InterlockedIncrement(&server->servedCount);
        }
        else
            InterlockedExchange(&server->errorCode, 3);
    }

    DWORD WINAPI FileServeThread(void* data)
    {
        auto server = (FileServer*)data;
        while (!server->stop)
        {
            fd_set readSet;
            FD_ZERO(&readSet);
            FD_SET(server->listener, &readSet);
            timeval timeout = {0, 100 * 1000};
            if (select(0, &readSet, nullptr, nullptr, &timeout) <= 0)
                continue;
            SOCKET client = accept(server->listener, nullptr, nullptr);
            if (client == INVALID_SOCKET)
                continue;
            DWORD recvTimeout = 1000;
            setsockopt(client, SOL_SOCKET, SO_RCVTIMEO, (const char*)&recvTimeout,
                       sizeof(recvTimeout));
            DWORD sendTimeout = 1000;
            setsockopt(client, SOL_SOCKET, SO_SNDTIMEO, (const char*)&sendTimeout,
                       sizeof(sendTimeout));
            char request[2048] = {};
            ReadRequest(client, request, sizeof(request));
            char method[8] = {};
            char path[1024] = {};
            int index = 0;
            const int matched =
                sscanf_s(request, "%7s %1023s", method, (unsigned)sizeof(method), path,
                         (unsigned)sizeof(path)) == 2 &&
                        strcmp(method, "GET") == 0
                    ? MatchRequest(path, server->token, &index)
                    : 0;
            if (matched == 1)
            {
                if (server->requestedStage == 0)
                    InterlockedExchange(&server->requestedStage, 1);
                char header[256] = {};
                const int headerLength = sprintf_s(
                    header,
                    "HTTP/1.0 200 OK\r\nContent-Type: text/plain; charset=utf-8\r\n"
                    "Content-Length: %d\r\nCache-Control: no-store\r\n"
                    "Connection: close\r\n\r\n",
                    (int)server->script.size());
                if (SendAll(client, header, headerLength))
                    SendAll(client, server->script.data(), (int)server->script.size());
            }
            else if (matched == 2)
            {
                // 目标直接请求 /f/ 时也要先标成文件阶段，避免源文件打开
                // 失败后被误判为仍在发现脚本阶段而空等超时。
                InterlockedExchange(&server->requestedStage, 2);
                ServeFile(server, client, index);
            }
            else
            {
                SendFileNotFound(client);
            }
            shutdown(client, SD_BOTH);
            closesocket(client);
        }
        return 0;
    }
} // namespace

extern "C"
{

void* __stdcall JiyuScriptServerStartEx(const char* bindHost, unsigned short port,
                                        const void* body, int length, const char* path,
                                        int* outPort)
{
    if (body == nullptr || length < 0 || outPort == nullptr)
        return nullptr;
    WSADATA wsa;
    if (WSAStartup(MAKEWORD(2, 2), &wsa) != 0)
        return nullptr;
    auto server = new ScriptServer();
    InitializeCriticalSection(&server->lock);
    server->body.assign((const char*)body, (const char*)body + length);
    if (path != nullptr)
        server->path = path;
    server->listener = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (server->listener == INVALID_SOCKET)
    {
        DeleteCriticalSection(&server->lock);
        delete server;
        WSACleanup();
        return nullptr;
    }
    int reuse = 1;
    setsockopt(server->listener, SOL_SOCKET, SO_REUSEADDR, (const char*)&reuse,
               sizeof(reuse));
    sockaddr_in address = {};
    address.sin_family = AF_INET;
    address.sin_port = htons(port);
    if (bindHost == nullptr)
        address.sin_addr.s_addr = INADDR_ANY;
    else if (InetPtonA(AF_INET, bindHost, &address.sin_addr) != 1)
    {
        closesocket(server->listener);
        DeleteCriticalSection(&server->lock);
        delete server;
        WSACleanup();
        return nullptr;
    }
    if (bind(server->listener, (sockaddr*)&address, sizeof(address)) == SOCKET_ERROR ||
        listen(server->listener, 8) == SOCKET_ERROR)
    {
        closesocket(server->listener);
        DeleteCriticalSection(&server->lock);
        delete server;
        WSACleanup();
        return nullptr;
    }
    int addressLength = sizeof(address);
    getsockname(server->listener, (sockaddr*)&address, &addressLength);
    server->port = ntohs(address.sin_port);
    server->thread = CreateThread(nullptr, 0, ScriptServeThread, server, 0, nullptr);
    if (server->thread == nullptr)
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

void* __stdcall JiyuScriptServerStart(const char* bindHost, unsigned short port,
                                      const void* body, int length, int* outPort)
{
    return JiyuScriptServerStartEx(bindHost, port, body, length, nullptr, outPort);
}

int __stdcall JiyuScriptServerServed(void* handle)
{
    auto server = (ScriptServer*)handle;
    return server != nullptr && server->served != 0;
}

int __stdcall JiyuScriptServerServedCount(void* handle)
{
    auto server = (ScriptServer*)handle;
    return server != nullptr ? (int)server->servedCount : 0;
}

int __stdcall JiyuScriptServerSetBody(void* handle, const void* body, int length)
{
    auto server = (ScriptServer*)handle;
    if (server == nullptr || body == nullptr || length < 0)
        return 0;
    EnterCriticalSection(&server->lock);
    server->body.assign((const char*)body, (const char*)body + length);
    LeaveCriticalSection(&server->lock);
    return 1;
}

void __stdcall JiyuScriptServerStop(void* handle)
{
    auto server = (ScriptServer*)handle;
    if (server == nullptr)
        return;
    InterlockedExchange(&server->stop, 1);
    shutdown(server->listener, SD_BOTH);
    bool safeToDelete = true;
    if (server->thread != nullptr)
    {
        if (WaitForSingleObject(server->thread, 5000) != WAIT_OBJECT_0)
            safeToDelete = false;
        CloseHandle(server->thread);
        server->thread = nullptr;
    }
    if (server->listener != INVALID_SOCKET)
    {
        closesocket(server->listener);
        server->listener = INVALID_SOCKET;
    }
    EnterCriticalSection(&server->lock);
    std::vector<HANDLE> workers = server->workers;
    server->workers.clear();
    LeaveCriticalSection(&server->lock);
    for (HANDLE worker : workers)
    {
        if (WaitForSingleObject(worker, 5000) != WAIT_OBJECT_0)
            safeToDelete = false;
        CloseHandle(worker);
    }
    // 仍有线程没退出时不能删除 server 与临界区，否则线程会访问已释放
    // 内存。宁可少回收这一块，也不能让宿主在退出时崩溃。
    if (!safeToDelete)
        return;
    DeleteCriticalSection(&server->lock);
    delete server;
    WSACleanup();
}

void* __stdcall JiyuFileServerCreate(const char* bindHost, unsigned short port,
                                     const char* token, const wchar_t* const* paths,
                                     const long long* sizes, int count, int* outPort)
{
    if (token == nullptr || paths == nullptr || sizes == nullptr || count <= 0 ||
        outPort == nullptr)
        return nullptr;
    WSADATA wsa;
    if (WSAStartup(MAKEWORD(2, 2), &wsa) != 0)
        return nullptr;
    auto server = new FileServer();
    server->token = token;
    server->servedFlags.assign(count, 0);
    for (int i = 0; i < count; i++)
    {
        server->paths.push_back(paths[i] != nullptr ? paths[i] : L"");
        server->sizes.push_back(sizes[i]);
    }
    server->listener = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (server->listener == INVALID_SOCKET)
    {
        delete server;
        WSACleanup();
        return nullptr;
    }
    int reuse = 1;
    setsockopt(server->listener, SOL_SOCKET, SO_REUSEADDR, (const char*)&reuse,
               sizeof(reuse));
    sockaddr_in address = {};
    address.sin_family = AF_INET;
    address.sin_port = htons(port);
    if (bindHost == nullptr)
        address.sin_addr.s_addr = INADDR_ANY;
    else if (InetPtonA(AF_INET, bindHost, &address.sin_addr) != 1)
    {
        closesocket(server->listener);
        delete server;
        WSACleanup();
        return nullptr;
    }
    if (bind(server->listener, (sockaddr*)&address, sizeof(address)) == SOCKET_ERROR ||
        listen(server->listener, 8) == SOCKET_ERROR)
    {
        closesocket(server->listener);
        delete server;
        WSACleanup();
        return nullptr;
    }
    int addressLength = sizeof(address);
    getsockname(server->listener, (sockaddr*)&address, &addressLength);
    server->port = ntohs(address.sin_port);
    *outPort = server->port;
    return server;
}

int __stdcall JiyuFileServerSetScript(void* handle, const void* body, int length)
{
    auto server = (FileServer*)handle;
    if (server == nullptr || body == nullptr || length < 0 || server->started)
        return 0;
    server->script.assign((const char*)body, (const char*)body + length);
    return 1;
}

int __stdcall JiyuFileServerStart(void* handle)
{
    auto server = (FileServer*)handle;
    if (server == nullptr || server->started)
        return 0;
    server->thread = CreateThread(nullptr, 0, FileServeThread, server, 0, nullptr);
    if (server->thread == nullptr)
        return 0;
    server->started = true;
    return 1;
}

int __stdcall JiyuFileServerGetStatus(void* handle, JiyuFileServerStatus* status)
{
    auto server = (FileServer*)handle;
    if (server == nullptr || status == nullptr)
        return 0;
    status->requestedStage = server->requestedStage;
    status->servedCount = server->servedCount;
    status->bytesSent = (long long)InterlockedCompareExchange64(
        (volatile LONG64*)&server->bytesSent, 0, 0);
    status->errorCode = server->errorCode;
    return 1;
}

void __stdcall JiyuFileServerStop(void* handle)
{
    auto server = (FileServer*)handle;
    if (server == nullptr)
        return;
    InterlockedExchange(&server->stop, 1);
    shutdown(server->listener, SD_BOTH);
    if (server->thread != nullptr)
    {
        if (WaitForSingleObject(server->thread, 5000) != WAIT_OBJECT_0)
        {
            // 发送线程还在读 server 字段，此时不能 delete。
            CloseHandle(server->thread);
            server->thread = nullptr;
            return;
        }
        CloseHandle(server->thread);
        server->thread = nullptr;
    }
    if (server->listener != INVALID_SOCKET)
    {
        closesocket(server->listener);
        server->listener = INVALID_SOCKET;
    }
    delete server;
    WSACleanup();
}

} // extern "C"
