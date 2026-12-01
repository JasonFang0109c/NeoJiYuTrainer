#include "NetUtils.h"

#include <ws2tcpip.h>
#include <Ip2string.h>

// 从上游 NeoJiYuTrainerHost/NetUtils.cpp 搬过来的部分：取本机地址、解析主机名，
// 以及扫描要用的 SendARP 封装。GetMacByIP 的行为与上游一致——mac_address_len
// 为 0 时返回 false，否则按实际长度写入 mac。
std::wstring NetUtils::GetIP(int family)
{
    WSADATA wsaData;
    std::wstring strResult;

    if (WSAStartup(MAKEWORD(2, 0), &wsaData) == 0)
    {
        ADDRINFOW* result = nullptr;
        ADDRINFOW* ptr = nullptr;
        ADDRINFOW hints = {0};
        hints.ai_flags = AI_CANONNAME;
        hints.ai_family = family;
        hints.ai_socktype = SOCK_STREAM;
        hints.ai_protocol = IPPROTO_TCP;
        if (GetAddrInfoW(L"", NULL, &hints, &result) == 0)
        {
            for (ptr = result; ptr != NULL; ptr = ptr->ai_next)
            {
                switch (ptr->ai_family)
                {
                case AF_INET:
                case AF_INET6:
                {
                    DWORD ipbufferlength = 128;
                    WCHAR ipstringbuffer[128];
                    if (WSAAddressToStringW(ptr->ai_addr, (DWORD)ptr->ai_addrlen, NULL,
                                            ipstringbuffer, &ipbufferlength) == 0)
                    {
                        strResult.append(ipstringbuffer);
                        strResult.append(L"\n");
                    }
                    break;
                }
                default:
                    break;
                }
            }
            FreeAddrInfoW(result);
        }
        WSACleanup();
    }
    return strResult;
}

std::wstring NetUtils::GetIPForHostName(LPCWSTR hostName)
{
    std::wstring strResult;

    ADDRINFOW* result = nullptr;
    ADDRINFOW* ptr = nullptr;
    ADDRINFOW hints = {0};
    hints.ai_flags = AI_CANONNAME;
    hints.ai_family = AF_UNSPEC;
    hints.ai_socktype = SOCK_STREAM;
    hints.ai_protocol = IPPROTO_TCP;
    if (GetAddrInfoW(hostName, NULL, &hints, &result) == 0)
    {
        for (ptr = result; ptr != NULL; ptr = ptr->ai_next)
        {
            switch (ptr->ai_family)
            {
            case AF_INET:
            case AF_INET6:
            {
                DWORD ipbufferlength = 128;
                WCHAR ipstringbuffer[128];
                if (WSAAddressToStringW(ptr->ai_addr, (DWORD)ptr->ai_addrlen, NULL,
                                        ipstringbuffer, &ipbufferlength) == 0)
                {
                    strResult.append(ipstringbuffer);
                    strResult.append(L"\n");
                }
                break;
            }
            default:
                break;
            }
        }
        FreeAddrInfoW(result);
    }
    return strResult;
}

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

std::wstring NetUtils::IPToStringW(sockaddr_in* addr)
{
    wchar_t sendBuf[100] = {L'\0'};
    InetNtopW(AF_INET, (void*)&addr->sin_addr, sendBuf, 100);
    return std::wstring(sendBuf);
}
