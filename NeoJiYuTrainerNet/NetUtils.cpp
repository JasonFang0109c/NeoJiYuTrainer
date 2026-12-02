#include "NetUtils.h"

#include <ws2tcpip.h>

// 上游 NetUtils.cpp 里扫描实际使用的部分：SendARP 取 MAC。
// GetMacByIP 的行为与上游一致——mac_address_len 为 0 时返回 false，
// 否则按实际长度写入 mac。
bool NetUtils::GetMacByIP(LPCWSTR ipAddr, ULONG srcIp, unsigned char* mac)
{
    ULONG mac_address[2] = {0, 0};
    ULONG mac_address_len = 6;

    struct in_addr s;
    if (InetPtonW(AF_INET, ipAddr, &s) != 1)
        return false;

    const DWORD result = SendARP((IPAddr)s.s_addr, (IPAddr)srcIp, mac_address,
                                 &mac_address_len);
    if (result != NO_ERROR || mac_address_len == 0 || mac_address_len > 6)
        return false;

    BYTE* mac_address_buffer = (BYTE*)&mac_address;
    bool all_zero = true;
    for (int i = 0; i < (int)mac_address_len && i < 6; i++)
    {
        mac[i] = (unsigned char)mac_address_buffer[i];
        if (mac[i] != 0)
            all_zero = false;
    }
    // 某些 Windows 版本在目标不可达时仍回 6 字节全零 MAC，不能当成在线。
    return !all_zero;
}
