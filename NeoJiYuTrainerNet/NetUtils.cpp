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

    const DWORD result =
        SendARP((IPAddr)s.s_addr, (IPAddr)srcIp, mac_address, &mac_address_len);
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

bool NetUtils::SendAll(SOCKET sock, const char* data, int length)
{
    if (sock == INVALID_SOCKET || length < 0 || (data == nullptr && length > 0))
        return false;
    if (length == 0)
        return true;
    int sent = 0;
    while (sent < length)
    {
        const int result = send(sock, data + sent, length - sent, 0);
        if (result <= 0)
            return false;
        sent += result;
    }
    return true;
}

SOCKET NetUtils::CreateTcpListener(const char* bindHost, unsigned short port,
                                   int* outPort)
{
    if (outPort == nullptr)
        return INVALID_SOCKET;
    WSADATA wsa;
    if (WSAStartup(MAKEWORD(2, 2), &wsa) != 0)
        return INVALID_SOCKET;
    SOCKET listener = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (listener == INVALID_SOCKET)
    {
        WSACleanup();
        return INVALID_SOCKET;
    }
    int reuse = 1;
    setsockopt(listener, SOL_SOCKET, SO_REUSEADDR, (const char*)&reuse, sizeof(reuse));
    sockaddr_in address = {};
    address.sin_family = AF_INET;
    address.sin_port = htons(port);
    if (bindHost == nullptr)
        address.sin_addr.s_addr = INADDR_ANY;
    else if (InetPtonA(AF_INET, bindHost, &address.sin_addr) != 1)
    {
        closesocket(listener);
        WSACleanup();
        return INVALID_SOCKET;
    }
    if (bind(listener, (sockaddr*)&address, sizeof(address)) == SOCKET_ERROR ||
        listen(listener, 8) == SOCKET_ERROR)
    {
        closesocket(listener);
        WSACleanup();
        return INVALID_SOCKET;
    }
    int addressLength = sizeof(address);
    if (getsockname(listener, (sockaddr*)&address, &addressLength) == SOCKET_ERROR)
    {
        closesocket(listener);
        WSACleanup();
        return INVALID_SOCKET;
    }
    *outPort = ntohs(address.sin_port);
    return listener;
}
