#include "JyUdpAttack.h"

#include <process.h>
#include <ws2tcpip.h>

#include "NetUtils.h"

namespace
{
    struct ScanIPSubTask
    {
        std::vector<std::wstring> address;
        ULONG localValue = 0;
        JiyuNetHost* out = nullptr;
        int capacity = 0;
        int* found = nullptr;
        CRITICAL_SECTION* lock = nullptr;
        volatile LONG* working = nullptr;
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
                               (unsigned int)mac[0], (unsigned int)mac[1], (unsigned int)mac[2],
                               (unsigned int)mac[3], (unsigned int)mac[4], (unsigned int)mac[5]);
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

        InterlockedDecrement(task->working);
        return 0;
    }
}

int JyUdpAttack::SendBatch(const JiyuNetPayload* payloads, int payloadCount,
                           const char* const* hosts, int hostCount, unsigned short port, int loops,
                           int intervalMs, volatile LONG* cancel)
{
    if (payloads == nullptr || payloadCount <= 0 || hosts == nullptr || hostCount <= 0 ||
        loops <= 0)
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
    setsockopt(sock, SOL_SOCKET, SO_SNDBUF, (const char*)&bufferSize, sizeof(bufferSize));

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
            if (InetPtonA(AF_INET, hosts[i], &dest.sin_addr) != 1)
                continue;

            for (int p = 0; p < payloadCount; p++)
            {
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
            Sleep((DWORD)intervalMs);
    }

    closesocket(sock);
    WSACleanup();
    return sent;
}

int JyUdpAttack::SendPayload(const void* payload, int length, const char* const* hosts,
                             int hostCount, unsigned short port, int loops, int intervalMs,
                             volatile LONG* cancel)
{
    JiyuNetPayload single = {payload, length};
    return SendBatch(&single, 1, hosts, hostCount, port, loops, intervalMs, cancel);
}

int JyUdpAttack::ScanNetworkIP(const wchar_t* localIp, const wchar_t* const* hosts, int hostCount,
                               JiyuNetHost* out, int capacity, JiyuNetProgress progress, void* user,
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

    // 上游按“每 10 个地址一组”拆线程；向上取整，避免 254/15 这类
    // 非 10 倍数范围丢掉尾部地址。
    int count = (hostCount + 9) / 10;
    if (count < 1)
        count = 1;
    if (count > 64)
        count = 64;

    CRITICAL_SECTION lock;
    InitializeCriticalSection(&lock);

    volatile LONG working = 0;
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
            task->address.push_back(hosts[current]);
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
        task->working = &working;
        task->cancel = cancelPtr;
        task->progress = progress;
        task->user = user;
        task->done = &done;
        task->total = hostCount;

        InterlockedIncrement(&working);
        HANDLE thread = CreateThread(nullptr, 0, ScanNetworkIPSubTaskThread, task, 0, nullptr);
        if (thread == nullptr)
        {
            InterlockedDecrement(&working);
            delete task;
            continue;
        }
        tasks.push_back(task);
        threads.push_back(thread);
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
