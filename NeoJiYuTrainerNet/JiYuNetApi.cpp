#include "JiYuNetApi.h"

#include "JyUdpAttack.h"

// 导出层只做参数转发，逻辑都在 JyUdpAttack 与 NetUtils 里，保持和上游
// “一个类管发送与扫描、一个类管网卡查询”的分工一致。
extern "C"
{

const wchar_t* __stdcall JiyuNetVersion(void)
{
    return L"1.0";
}

int __stdcall JiyuNetSendBatch(const JiyuNetPayload* payloads, int payloadCount,
                               const char* const* hosts, int hostCount,
                               unsigned short port, int loops, int intervalMs,
                               volatile LONG* cancel)
{
    return JyUdpAttack::SendBatch(payloads, payloadCount, hosts, hostCount, port, loops,
                                  intervalMs, cancel);
}

int __stdcall JiyuNetSendTracked(const JiyuNetPayload* payloads, int payloadCount,
                                 const char* const* hosts, int hostCount,
                                 unsigned short port, int loops, int intervalMs,
                                 volatile LONG* cancel, JiyuNetDelivery* out,
                                 int capacity, JiyuNetRoundProgress progress,
                                 void* user)
{
    return JyUdpAttack::SendTracked(payloads, payloadCount, hosts, hostCount, port,
                                    loops, intervalMs, cancel, out, capacity, progress,
                                    user);
}

int __stdcall JiyuNetScanARP(const wchar_t* localIp, const wchar_t* const* hosts,
                             int hostCount, JiyuNetHost* out, int capacity,
                             JiyuNetProgress progress, void* user,
                             volatile LONG* cancel)
{
    return JyUdpAttack::ScanNetworkIP(localIp, hosts, hostCount, out, capacity,
                                      progress, user, cancel);
}

} // extern "C"
