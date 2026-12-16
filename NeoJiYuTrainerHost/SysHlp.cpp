#include "stdafx.h"
#include "SysHlp.h"

#include <CommCtrl.h>
#include <Shlwapi.h>
#include <ShellAPI.h>
#include <string>

BOOL _Is64BitOS = -1;

bool SysHlp::RunApplication(LPCWSTR path, LPCWSTR cmd)
{
    return (INT_PTR)ShellExecuteW(nullptr, L"open", path, cmd, nullptr, SW_NORMAL) > 32;
}

LPCWSTR SysHlp::ConvertErrorCodeToString(DWORD ErrorCode)
{
    static thread_local std::wstring buffer;
    HLOCAL LocalAddress = nullptr;
    FormatMessageW(FORMAT_MESSAGE_ALLOCATE_BUFFER | FORMAT_MESSAGE_IGNORE_INSERTS |
                       FORMAT_MESSAGE_FROM_SYSTEM,
                   nullptr, ErrorCode, 0, (LPWSTR)&LocalAddress, 0, nullptr);
    if (LocalAddress == nullptr)
    {
        // FormatMessage 失败时 LocalAddress 为空，不能直接把空指针赋给
        // std::wstring，否则错误日志路径本身会崩溃。
        buffer = L"错误码 " + std::to_wstring(ErrorCode);
        return buffer.c_str();
    }
    buffer = (LPCWSTR)LocalAddress;
    LocalFree(LocalAddress);
    while (!buffer.empty() && (buffer.back() == L'\r' || buffer.back() == L'\n'))
        buffer.pop_back();
    return buffer.c_str();
}

LPCWSTR SysHlp::ConvertLasyErrorToString()
{
    return ConvertErrorCodeToString(GetLastError());
}

bool SysHlp::Is64BitOS()
{
    if (_Is64BitOS == -1)
    {
        BOOL is64Bit = FALSE;
        SYSTEM_INFO info = {};
        GetNativeSystemInfo(&info);
        if (info.wProcessorArchitecture == PROCESSOR_ARCHITECTURE_AMD64 ||
            info.wProcessorArchitecture == PROCESSOR_ARCHITECTURE_IA64)
            is64Bit = TRUE;
        _Is64BitOS = is64Bit;
    }
    return _Is64BitOS != FALSE;
}

bool SysHlp::HotKeyCtlToKeyCode(int code, UINT* outModf, UINT* outVk)
{
    if (outModf == nullptr || outVk == nullptr)
        return false;
    WORD loword = LOWORD(code);
    BYTE mode = HIBYTE(loword);

    if ((mode & HOTKEYF_ALT) == HOTKEYF_ALT)
        *outModf |= MOD_ALT;
    if ((mode & HOTKEYF_CONTROL) == HOTKEYF_CONTROL)
        *outModf |= MOD_CONTROL;
    if ((mode & HOTKEYF_SHIFT) == HOTKEYF_SHIFT)
        *outModf |= MOD_SHIFT;

    *outVk = LOBYTE(code);
    return true;
}
