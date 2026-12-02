#pragma once
#include <winsock2.h>
#include <iphlpapi.h>
#include <string>

// 对应上游 NeoJiYuTrainerHost/NetUtils.h，本项目只保留扫描实际使用的
// SendARP 封装；上游的 GetIP、GetIPForHostName、IPToStringW 没有调用者，已删除。
class NetUtils
{
public:
    static bool GetMacByIP(LPCWSTR ipAddr, ULONG srcIp, unsigned char* mac);
};
