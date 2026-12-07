#pragma once
#include <string>
#include <vector>

#include "JiYuNetApi.h"

// 对应上游 NeoJiYuTrainerHost/JyUdpAttack.h。上游把结果通过 WM_MY_* 消息发回界面，
// 这里改成返回值，发送、扫描与查端口三段逻辑保持上游的结构与命名。
#define SEND_BUFFER_SIZE 1024
#define PACK_BUFFER_SIZE 128

class JyUdpAttack
{
public:
    // 上游 SendThread 的同步版本：一批报文发往多个地址，循环 loops 轮。
    static int SendBatch(const JiyuNetPayload* payloads, int payloadCount,
                         const char* const* hosts, int hostCount, unsigned short port,
                         int loops, int intervalMs, volatile LONG* cancel);

    // 带送达判定的发送：逻辑与 Python 侧 send_tracked 一致，逐目标建立连接
    // 套接字，收集 ICMP 端口不可达，再用回显与 ARP 缓存区分在线与不存在。
    static int SendTracked(const JiyuNetPayload* payloads, int payloadCount,
                           const char* const* hosts, int hostCount, unsigned short port,
                           int loops, int intervalMs, volatile LONG* cancel,
                           JiyuNetDelivery* out, int capacity,
                           JiyuNetRoundProgress progress, void* user);

    // 上游 ScanNetworkIPThread 与 ScanNetworkIPSubTaskThread 的合并版本。
    static int ScanNetworkIP(const wchar_t* localIp, const wchar_t* const* hosts,
                             int hostCount, JiyuNetHost* out, int capacity,
                             JiyuNetProgress progress, void* user,
                             volatile LONG* cancel);
};

// 当前进程一次能处理的目标主机数量上限，Python 侧不会再问更多。
#define JIYU_NET_HOST_MAX 4096
