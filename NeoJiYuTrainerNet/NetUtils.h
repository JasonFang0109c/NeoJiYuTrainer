#pragma once
#include <winsock2.h>
#include <iphlpapi.h>

// 对应上游 NeoJiYuTrainerHost/NetUtils.h，本项目只保留扫描实际使用的
// SendARP 封装；上游的 GetIP、GetIPForHostName、IPToStringW 没有调用者，已删除。
class NetUtils
{
public:
    static bool GetMacByIP(LPCWSTR ipAddr, ULONG srcIp, unsigned char* mac);
    static bool SendAll(SOCKET sock, const char* data, int length);
    // 创建并监听 TCP 套接字；bindHost 为 nullptr 时监听全部地址，outPort 必填。
    // 成功时已完成 WSAStartup，调用方关闭服务时负责 WSACleanup。
    static SOCKET CreateTcpListener(const char* bindHost, unsigned short port,
                                    int* outPort);
};
