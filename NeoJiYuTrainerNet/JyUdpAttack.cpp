#include "JyUdpAttack.h"

#include <iphlpapi.h>
#include <icmpapi.h>

#include <cstdio>
#include <set>
#include <ws2tcpip.h>

#include "NetUtils.h"

namespace
{
    // 局域网 RTT 通常远小于 200ms；固定等 400ms 会让每次发送都多出
    // 0.4 秒体感。这里缩短到 200ms，仍能覆盖端口不可达的即时反馈。
    const DWORD kIcmpWaitMs = 200;
    const DWORD kEchoTimeoutMs = 400;
    const int kSelectBatch = 60;
    const int kPingWorkers = 64;

    struct TrackedHost
    {
        sockaddr_in dest = {};
        SOCKET sock = INVALID_SOCKET;
        int sent = 0;
        int state = JIYU_DELIVERY_DELIVERED;
        char detail[128] = {};
    };

    void SetDetail(char* detail, const char* text)
    {
        if (detail != nullptr)
            strncpy_s(detail, 128, text != nullptr ? text : "", _TRUNCATE);
    }

    void SetWsaDetail(char* detail, int code)
    {
        char message[256] = {};
        DWORD length =
            FormatMessageA(FORMAT_MESSAGE_FROM_SYSTEM | FORMAT_MESSAGE_IGNORE_INSERTS,
                           nullptr, code, 0, message, sizeof(message), nullptr);
        while (length > 0 &&
               (message[length - 1] == '\r' || message[length - 1] == '\n'))
            message[--length] = '\0';
        char text[320] = {};
        if (length > 0)
            sprintf_s(text, "error %d: %s", code, message);
        else
            sprintf_s(text, "error %d", code);
        SetDetail(detail, text);
    }

    bool IsPortUnreachable(int code)
    {
        return code == WSAECONNRESET || code == WSAECONNREFUSED;
    }

    struct ScanIPSubTask
    {
        std::vector<std::wstring> address;
        ULONG localValue = 0;
        JiyuNetHost* out = nullptr;
        int capacity = 0;
        int* found = nullptr;
        CRITICAL_SECTION* lock = nullptr;
        volatile LONG* cancel = nullptr;
        JiyuNetProgress progress = nullptr;
        void* user = nullptr;
        volatile LONG* done = nullptr;
        int total = 0;
    };

    DWORD WINAPI ScanNetworkIPSubTaskThread(void* data)
    {
        auto task = (ScanIPSubTask*)data;
        for (const std::wstring& ip : task->address)
        {
            if (task->cancel != nullptr && *task->cancel)
                break;

            unsigned char mac[6] = {0};
            if (NetUtils::GetMacByIP(ip.c_str(), task->localValue, mac))
            {
                EnterCriticalSection(task->lock);
                const int index = *task->found;
                if (index < task->capacity)
                {
                    wcscpy_s(task->out[index].ip, ip.c_str());
                    swprintf_s(task->out[index].mac, L"%02X-%02X-%02X-%02X-%02X-%02X",
                               (unsigned int)mac[0], (unsigned int)mac[1],
                               (unsigned int)mac[2], (unsigned int)mac[3],
                               (unsigned int)mac[4], (unsigned int)mac[5]);
                    *task->found = index + 1;
                }
                LeaveCriticalSection(task->lock);
            }

            if (task->done != nullptr)
            {
                const int done = InterlockedIncrement(task->done);
                if (task->progress != nullptr)
                    task->progress(done, task->total, task->user);
            }
        }

        return 0;
    }

    struct PingTask
    {
        std::vector<int>* indices = nullptr;
        std::vector<TrackedHost>* hosts = nullptr;
        volatile LONG* cancel = nullptr;
    };

    DWORD WINAPI PingSubTaskThread(void* data)
    {
        auto task = (PingTask*)data;
        HANDLE icmp = IcmpCreateFile();
        if (icmp == INVALID_HANDLE_VALUE)
        {
            for (int index : *task->indices)
            {
                (*task->hosts)[index].state = JIYU_DELIVERY_NO_RESPONSE;
                SetDetail((*task->hosts)[index].detail, "ICMP handle unavailable");
            }
            return 0;
        }
        const char payload[] = "NeoJiYuTrainer";
        char reply[sizeof(ICMP_ECHO_REPLY) + 128] = {};
        for (int index : *task->indices)
        {
            if (task->cancel != nullptr && *task->cancel)
                break;
            TrackedHost& host = (*task->hosts)[index];
            const DWORD count =
                IcmpSendEcho(icmp, host.dest.sin_addr.S_un.S_addr, (LPVOID)payload,
                             (WORD)(sizeof(payload) - 1), nullptr, reply, sizeof(reply),
                             kEchoTimeoutMs);
            if (count == 0 || reinterpret_cast<ICMP_ECHO_REPLY*>(reply)->Status != 0)
            {
                host.state = JIYU_DELIVERY_NO_RESPONSE;
                SetDetail(host.detail, "host may be offline or blocks ICMP echo");
            }
        }
        IcmpCloseHandle(icmp);
        return 0;
    }

    std::set<ULONG> ReadArpCache()
    {
        std::set<ULONG> addresses;
        ULONG size = 0;
        if (GetIpNetTable(nullptr, &size, FALSE) != ERROR_INSUFFICIENT_BUFFER ||
            size == 0)
            return addresses;
        std::vector<BYTE> buffer(size);
        auto table = reinterpret_cast<PMIB_IPNETTABLE>(buffer.data());
        if (GetIpNetTable(table, &size, TRUE) != NO_ERROR)
            return addresses;
        for (DWORD index = 0; index < table->dwNumEntries; index++)
        {
            const MIB_IPNETROW& row = table->table[index];
            if (row.dwPhysAddrLen == 0 || row.dwType == 2)
                continue;
            bool allZero = true;
            for (DWORD i = 0; i < row.dwPhysAddrLen && i < 8; i++)
            {
                if (row.bPhysAddr[i] != 0)
                    allZero = false;
            }
            if (!allZero)
                addresses.insert(row.dwAddr);
        }
        return addresses;
    }

    void PingPending(std::vector<TrackedHost>& hosts, std::vector<int>& pending,
                     volatile LONG* cancel)
    {
        if (pending.empty() || (cancel != nullptr && *cancel))
            return;
        // 先看 ARP 缓存：屏蔽 ICMP 的在线主机通常已经留下 ARP 记录。
        const std::set<ULONG> resolved = ReadArpCache();
        std::vector<int> unresolved;
        for (int index : pending)
        {
            if (resolved.count(hosts[index].dest.sin_addr.S_un.S_addr) != 0)
                continue;
            unresolved.push_back(index);
        }
        if (unresolved.empty())
            return;

        const int workers =
            unresolved.size() < kPingWorkers ? (int)unresolved.size() : kPingWorkers;
        std::vector<std::vector<int>> chunks(workers);
        for (size_t i = 0; i < unresolved.size(); i++)
            chunks[i % workers].push_back(unresolved[i]);
        std::vector<PingTask> tasks(workers);
        std::vector<HANDLE> threads;
        for (int i = 0; i < workers; i++)
        {
            tasks[i].indices = &chunks[i];
            tasks[i].hosts = &hosts;
            tasks[i].cancel = cancel;
            HANDLE thread =
                CreateThread(nullptr, 0, PingSubTaskThread, &tasks[i], 0, nullptr);
            if (thread != nullptr)
                threads.push_back(thread);
            else
            {
                for (int index : chunks[i])
                {
                    hosts[index].state = JIYU_DELIVERY_NO_RESPONSE;
                    SetDetail(hosts[index].detail, "cannot start ICMP probe thread");
                }
            }
        }
        for (HANDLE thread : threads)
        {
            WaitForSingleObject(thread, INFINITE);
            CloseHandle(thread);
        }
    }
} // namespace

int JyUdpAttack::SendBatch(const JiyuNetPayload* payloads, int payloadCount,
                           const char* const* hosts, int hostCount, unsigned short port,
                           int loops, int intervalMs, volatile LONG* cancel)
{
    if (payloads == nullptr || payloadCount <= 0 || hosts == nullptr ||
        hostCount <= 0 || loops <= 0)
        return -1;

    WSADATA wsa;
    if (WSAStartup(MAKEWORD(2, 2), &wsa) != 0)
        return -1;

    SOCKET sock = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
    if (sock == INVALID_SOCKET)
    {
        WSACleanup();
        return -1;
    }

    // 上游每个包新开 socket 并设 SO_REUSEADDR；这里复用同一个 socket，
    // 并把发送缓冲调大，批量发送时不会因为内核默认缓冲过小反复阻塞。
    int optval = 1;
    setsockopt(sock, SOL_SOCKET, SO_REUSEADDR, (const char*)&optval, sizeof(optval));
    int bufferSize = 1 << 20;
    setsockopt(sock, SOL_SOCKET, SO_SNDBUF, (const char*)&bufferSize,
               sizeof(bufferSize));

    int sent = 0;
    for (int round = 0; round < loops; round++)
    {
        for (int i = 0; i < hostCount; i++)
        {
            if (cancel != nullptr && *cancel)
            {
                closesocket(sock);
                WSACleanup();
                return sent;
            }

            sockaddr_in dest = {};
            dest.sin_family = AF_INET;
            dest.sin_port = htons(port);
            if (hosts[i] == nullptr ||
                InetPtonA(AF_INET, hosts[i], &dest.sin_addr) != 1)
                continue;

            for (int p = 0; p < payloadCount; p++)
            {
                if (cancel != nullptr && *cancel)
                {
                    closesocket(sock);
                    WSACleanup();
                    return sent;
                }
                if (payloads[p].data == nullptr || payloads[p].length <= 0)
                    continue;
                const int sendBytes =
                    sendto(sock, (const char*)payloads[p].data, payloads[p].length, 0,
                           (sockaddr*)&dest, sizeof(sockaddr_in));
                if (sendBytes != SOCKET_ERROR)
                    sent++;
            }
        }

        if (intervalMs > 0 && round + 1 < loops)
        {
            for (int waited = 0; waited < intervalMs; waited += 50)
            {
                if (cancel != nullptr && *cancel)
                {
                    closesocket(sock);
                    WSACleanup();
                    return sent;
                }
                Sleep((DWORD)((intervalMs - waited) < 50 ? (intervalMs - waited) : 50));
            }
        }
    }

    closesocket(sock);
    WSACleanup();
    return sent;
}

int JyUdpAttack::SendTracked(const JiyuNetPayload* payloads, int payloadCount,
                             const char* const* hosts, int hostCount,
                             unsigned short port, int loops, int intervalMs,
                             volatile LONG* cancel, JiyuNetDelivery* out, int capacity,
                             JiyuNetRoundProgress progress, void* user)
{
    if (payloads == nullptr || payloadCount <= 0 || hosts == nullptr ||
        hostCount <= 0 || loops <= 0 || out == nullptr || capacity <= 0)
        return -1;
    if (hostCount > capacity)
        hostCount = capacity;

    WSADATA wsa;
    if (WSAStartup(MAKEWORD(2, 2), &wsa) != 0)
        return -1;

    std::vector<TrackedHost> state(hostCount);
    int totalSent = 0;
    for (int i = 0; i < hostCount; i++)
    {
        memset(&out[i], 0, sizeof(out[i]));
        if (hosts[i] != nullptr)
            strncpy_s(out[i].host, hosts[i], _TRUNCATE);
        state[i].dest.sin_family = AF_INET;
        state[i].dest.sin_port = htons(port);
        if (hosts[i] == nullptr ||
            InetPtonA(AF_INET, hosts[i], &state[i].dest.sin_addr) != 1)
        {
            state[i].state = JIYU_DELIVERY_UNREACHABLE;
            SetDetail(state[i].detail, "invalid IPv4 address");
            continue;
        }
        state[i].sock = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
        if (state[i].sock == INVALID_SOCKET)
        {
            state[i].state = JIYU_DELIVERY_UNREACHABLE;
            SetWsaDetail(state[i].detail, WSAGetLastError());
            continue;
        }
        int sendBuffer = 1 << 20;
        setsockopt(state[i].sock, SOL_SOCKET, SO_SNDBUF, (const char*)&sendBuffer,
                   sizeof(sendBuffer));
        // 与 Python 侧的 1 秒发送超时一致，发送缓冲耗尽时不会无限卡住。
        DWORD sendTimeout = 1000;
        setsockopt(state[i].sock, SOL_SOCKET, SO_SNDTIMEO, (const char*)&sendTimeout,
                   sizeof(sendTimeout));
        if (connect(state[i].sock, (sockaddr*)&state[i].dest, sizeof(sockaddr_in)) ==
            SOCKET_ERROR)
        {
            const int error = WSAGetLastError();
            closesocket(state[i].sock);
            state[i].sock = INVALID_SOCKET;
            state[i].state = JIYU_DELIVERY_UNREACHABLE;
            SetWsaDetail(state[i].detail, error);
            continue;
        }
    }

    bool canceled = false;
    for (int round = 0; round < loops && !canceled; round++)
    {
        for (int i = 0; i < hostCount && !canceled; i++)
        {
            if (state[i].sock == INVALID_SOCKET)
                continue;
            for (int p = 0; p < payloadCount; p++)
            {
                if (cancel != nullptr && *cancel)
                {
                    canceled = true;
                    break;
                }
                if (payloads[p].data == nullptr || payloads[p].length <= 0)
                    continue;
                const int result = send(state[i].sock, (const char*)payloads[p].data,
                                        payloads[p].length, 0);
                if (result != SOCKET_ERROR)
                {
                    state[i].sent++;
                    totalSent++;
                    continue;
                }
                const int error = WSAGetLastError();
                if (IsPortUnreachable(error))
                {
                    if (state[i].state == JIYU_DELIVERY_DELIVERED)
                        state[i].state = JIYU_DELIVERY_REJECTED;
                }
                else if (state[i].state == JIYU_DELIVERY_DELIVERED)
                {
                    state[i].state = JIYU_DELIVERY_UNREACHABLE;
                    SetWsaDetail(state[i].detail, error);
                }
            }
        }
        if (progress != nullptr && !canceled)
            progress(round + 1, loops, user);
        if (round + 1 < loops && intervalMs > 0 && !canceled)
        {
            // 与 Python 侧 Event.wait 一样按 50ms 切片，取消能及时生效。
            for (int waited = 0; waited < intervalMs; waited += 50)
            {
                if (cancel != nullptr && *cancel)
                {
                    canceled = true;
                    break;
                }
                Sleep((DWORD)((intervalMs - waited) < 50 ? (intervalMs - waited) : 50));
            }
        }
    }

    // 短暂等 ICMP：Windows 会把目标端口不可达转换成连接套接字错误。
    std::vector<int> pending;
    for (int i = 0; i < hostCount; i++)
    {
        if (state[i].sock != INVALID_SOCKET &&
            state[i].state == JIYU_DELIVERY_DELIVERED)
            pending.push_back(i);
    }
    if (!canceled && !pending.empty())
    {
        const ULONGLONG deadline = GetTickCount64() + kIcmpWaitMs;
        while (!pending.empty())
        {
            const ULONGLONG now = GetTickCount64();
            if (now >= deadline)
                break;
            if (cancel != nullptr && *cancel)
            {
                canceled = true;
                break;
            }
            std::vector<int> remaining;
            bool stopWait = false;
            for (size_t start = 0; start < pending.size(); start += kSelectBatch)
            {
                if (cancel != nullptr && *cancel)
                {
                    canceled = true;
                    stopWait = true;
                    break;
                }
                const ULONGLONG batchNow = GetTickCount64();
                if (batchNow >= deadline)
                {
                    stopWait = true;
                    break;
                }
                std::vector<int> batch;
                const size_t end = (start + kSelectBatch < pending.size())
                                       ? start + kSelectBatch
                                       : pending.size();
                for (size_t i = start; i < end; i++)
                    batch.push_back(pending[i]);

                fd_set readSet;
                FD_ZERO(&readSet);
                for (int index : batch)
                    FD_SET(state[index].sock, &readSet);
                const DWORD remainingMs = (DWORD)(deadline - batchNow);
                const DWORD waitMs = remainingMs < 50 ? remainingMs : 50;
                timeval timeout = {0, (long)(waitMs * 1000)};
                const int ready = select(0, &readSet, nullptr, nullptr, &timeout);
                if (ready == SOCKET_ERROR)
                {
                    stopWait = true;
                    break;
                }
                for (int index : batch)
                {
                    if (ready > 0 && FD_ISSET(state[index].sock, &readSet))
                    {
                        char byte = 0;
                        const int result = recv(state[index].sock, &byte, 1, 0);
                        if (result != SOCKET_ERROR)
                        {
                            remaining.push_back(index);
                            continue;
                        }
                        const int error = WSAGetLastError();
                        if (IsPortUnreachable(error))
                            state[index].state = JIYU_DELIVERY_REJECTED;
                        else
                        {
                            state[index].state = JIYU_DELIVERY_UNREACHABLE;
                            SetWsaDetail(state[index].detail, error);
                        }
                    }
                    else
                    {
                        remaining.push_back(index);
                    }
                }
            }
            if (stopWait)
                break;
            pending.swap(remaining);
        }
    }

    std::vector<int> silent;
    for (int i = 0; i < hostCount; i++)
    {
        if (state[i].sock != INVALID_SOCKET &&
            state[i].state == JIYU_DELIVERY_DELIVERED)
            silent.push_back(i);
    }
    if (!canceled)
        PingPending(state, silent, cancel);

    for (int i = 0; i < hostCount; i++)
    {
        out[i].sent = state[i].sent;
        out[i].state = state[i].state;
        strncpy_s(out[i].detail, state[i].detail, _TRUNCATE);
        if (state[i].sock != INVALID_SOCKET)
            closesocket(state[i].sock);
    }
    WSACleanup();
    return totalSent;
}

int JyUdpAttack::ScanNetworkIP(const wchar_t* localIp, const wchar_t* const* hosts,
                               int hostCount, JiyuNetHost* out, int capacity,
                               JiyuNetProgress progress, void* user,
                               volatile LONG* cancel)
{
    if (hosts == nullptr || hostCount <= 0 || out == nullptr || capacity <= 0)
        return 0;

    WSADATA wsa;
    if (WSAStartup(MAKEWORD(2, 2), &wsa) != 0)
        return 0;

    ULONG localValue = 0;
    if (localIp != nullptr)
    {
        struct in_addr s;
        if (InetPtonW(AF_INET, localIp, &s) == 1)
            localValue = s.s_addr;
    }

    // 上游按“每 10 个地址一组”拆线程；/24 只有 26 个线程，未响应地址会
    // 被 SendARP 的超时串行拖慢。这里按每 2 个地址一组、最多 128 线程，
    // 254 个地址能并行发 127 个 ARP，最坏等待从 10 个超时降到 2 个。
    int count = (hostCount + 1) / 2;
    if (count < 1)
        count = 1;
    if (count > 128)
        count = 128;

    CRITICAL_SECTION lock;
    InitializeCriticalSection(&lock);

    volatile LONG cancelFlag = 0;
    volatile LONG* cancelPtr = (cancel != nullptr) ? cancel : &cancelFlag;
    int found = 0;
    volatile LONG done = 0;

    std::vector<ScanIPSubTask*> tasks;
    std::vector<HANDLE> threads;
    int current = 0;
    const int chunk = (hostCount + count - 1) / count;
    for (int i = 0; i < count; i++)
    {
        auto task = new ScanIPSubTask();
        for (int j = 0; j < chunk && current < hostCount; j++, current++)
        {
            if (hosts[current] != nullptr)
                task->address.push_back(hosts[current]);
        }
        if (task->address.empty())
        {
            delete task;
            break;
        }
        task->localValue = localValue;
        task->out = out;
        task->capacity = capacity;
        task->found = &found;
        task->lock = &lock;
        task->cancel = cancelPtr;
        task->progress = progress;
        task->user = user;
        task->done = &done;
        task->total = hostCount;

        HANDLE thread =
            CreateThread(nullptr, 0, ScanNetworkIPSubTaskThread, task, 0, nullptr);
        if (thread == nullptr)
            // 线程创建失败时在本线程把这个分块扫完，不能静默丢掉这些地址。
            ScanNetworkIPSubTaskThread(task);
        else
            threads.push_back(thread);
        tasks.push_back(task);
    }

    for (HANDLE thread : threads)
    {
        WaitForSingleObject(thread, INFINITE);
        CloseHandle(thread);
    }
    for (ScanIPSubTask* task : tasks)
        delete task;

    DeleteCriticalSection(&lock);
    WSACleanup();
    return found;
}
