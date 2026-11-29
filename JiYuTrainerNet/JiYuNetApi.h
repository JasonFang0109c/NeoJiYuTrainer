#pragma once

// winsock2.h 必须先于 windows.h：否则 windows.h 会拉进旧的 winsock.h，
// 之后 ws2tcpip.h 里的 MULTICAST_MODE_TYPE 等定义就找不到（上游工程靠
// stdafx.h 保证了这个顺序，这里没有预编译头，只能自己写在最前面）。
#ifndef _WIN32_WINNT
#define _WIN32_WINNT 0x0601
#endif

#include <winsock2.h>
#include <windows.h>

// 给 Python 调用的导出接口。结构体与回调都用固定宽度，x86 与 x64 一致。
#ifdef __cplusplus
extern "C" {
#endif

typedef struct JiyuNetHost
{
    wchar_t ip[16];
    wchar_t mac[18];
} JiyuNetHost;

typedef void(__stdcall* JiyuNetProgress)(int done, int total, void* user);

// 一条待发送的报文。上游把 4 条基础报文放在 basePack 数组里，这里用同样的
// 形态让 C++ 侧一次拿全，轮次与间隔都在 C++ 内控制。
typedef struct JiyuNetPayload
{
    const void* data;
    int length;
} JiyuNetPayload;

__declspec(dllexport) const wchar_t* __stdcall JiyuNetVersion(void);

// 对应上游 JyUdpAttack::SendThread：把报文发到多个地址，重复 loops 轮。
// 与上游的差别是复用同一个 socket（上游每个包新开一个），返回成功条数。
__declspec(dllexport) int __stdcall JiyuNetSendBatch(const JiyuNetPayload* payloads,
                                                    int payloadCount,
                                                    const char* const* hosts, int hostCount,
                                                    unsigned short port, int loops,
                                                    int intervalMs, volatile LONG* cancel);

__declspec(dllexport) int __stdcall JiyuNetSend(const void* payload, int length,
                                               const char* const* hosts, int hostCount,
                                               unsigned short port, int loops,
                                               int intervalMs, volatile LONG* cancel);

// 对应上游 JyUdpAttack::ScanNetworkIPThread：多线程 SendARP 扫一段地址。
// hosts 是已经展开好的地址数组，结果写进 out，返回找到的条数。
__declspec(dllexport) int __stdcall JiyuNetScanARP(const wchar_t* localIp,
                                                   const wchar_t* const* hosts, int hostCount,
                                                   JiyuNetHost* out, int capacity,
                                                   JiyuNetProgress progress, void* user,
                                                   volatile LONG* cancel);

#ifdef __cplusplus
}
#endif
