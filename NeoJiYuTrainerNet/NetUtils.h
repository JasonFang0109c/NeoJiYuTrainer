#pragma once
#include <winsock2.h>
#include <iphlpapi.h>
#include <string>

// 对应上游 NeoJiYuTrainerHost/NetUtils.h。上游的 GetCanonname、IPToStringA 与
// GetHostNameByIP 在本项目没有调用者，未搬；其余保持同名同签名。
class NetUtils
{
public:
    static std::wstring GetIP(int family = AF_UNSPEC);
    static std::wstring GetIPForHostName(LPCWSTR hostName);
    static bool GetMacByIP(LPCWSTR ipAddr, ULONG srcIp, unsigned char* mac);
    static std::wstring IPToStringW(sockaddr_in* addr);
};
