#include "stdafx.h"
#include "MsgCenter.h"

#include <cstring>
#include <list>

namespace
{
    constexpr ULONG_PTR kGuardCopyDataMagic = 0x4A475544;
    constexpr ULONG kGuardAuthMagic = 0x3141554A;
    constexpr ULONG kGuardAuthVersion = 1;

#pragma pack(push, 1)
    struct GuardAuthData
    {
        ULONG magic;
        ULONG version;
        unsigned char token[32];
    };
#pragma pack(pop)
    static_assert(sizeof(GuardAuthData) == 40,
                  "GuardAuthData layout must match Guard.py");

    HANDLE g_authMapping = nullptr;
    GuardAuthData* g_authData = nullptr;
    DWORD g_authPid = 0;
    SRWLOCK g_authLock = SRWLOCK_INIT;

    std::wstring BuildAuthPayload(const unsigned char token[32], LPCWSTR text)
    {
        static const wchar_t hex[] = L"0123456789abcdef";
        std::wstring payload;
        payload.resize(65);
        for (int i = 0; i < 32; i++)
        {
            payload[i * 2] = hex[token[i] >> 4];
            payload[i * 2 + 1] = hex[token[i] & 0x0F];
        }
        payload[64] = L':';
        if (text != nullptr)
            payload.append(text);
        return payload;
    }

    int HexDigit(wchar_t value)
    {
        if (value >= L'0' && value <= L'9')
            return value - L'0';
        if (value >= L'a' && value <= L'f')
            return value - L'a' + 10;
        if (value >= L'A' && value <= L'F')
            return value - L'A' + 10;
        return -1;
    }

    bool ParseAuthPayload(const std::wstring& raw, const unsigned char token[32],
                          std::wstring& payload)
    {
        if (raw.size() < 65 || raw[64] != L':')
            return false;
        unsigned int diff = 0;
        for (int i = 0; i < 32; i++)
        {
            const int hi = HexDigit(raw[i * 2]);
            const int lo = HexDigit(raw[i * 2 + 1]);
            if (hi < 0 || lo < 0)
                return false;
            diff |= (unsigned int)(((hi << 4) | lo) ^ token[i]);
        }
        if (diff != 0)
            return false;
        payload.assign(raw, 65, std::wstring::npos);
        return true;
    }
} // namespace

bool EnsureGuardAuthChannel(DWORD pid)
{
    if (pid <= 4)
        return false;
    AcquireSRWLockExclusive(&g_authLock);
    if (g_authData != nullptr && g_authPid == pid &&
        g_authData->magic == kGuardAuthMagic &&
        g_authData->version == kGuardAuthVersion)
    {
        ReleaseSRWLockExclusive(&g_authLock);
        return true;
    }
    if (g_authData != nullptr)
    {
        UnmapViewOfFile(g_authData);
        g_authData = nullptr;
    }
    if (g_authMapping != nullptr)
    {
        CloseHandle(g_authMapping);
        g_authMapping = nullptr;
    }

    wchar_t name[80] = {};
    swprintf_s(name, L"Local\\JiyuGuardAuth_%lu", (unsigned long)pid);
    // 令牌固定由目标进程里的 Guard 创建，宿主只读打开，避免高完整性
    // 宿主抢先建映射后中等完整性的学生端打不开。
    HANDLE mapping = OpenFileMappingW(FILE_MAP_READ, FALSE, name);
    GuardAuthData* data = nullptr;
    if (mapping != nullptr)
    {
        void* view = MapViewOfFile(mapping, FILE_MAP_READ, 0, 0, sizeof(GuardAuthData));
        if (view != nullptr)
        {
            data = static_cast<GuardAuthData*>(view);
            if (data->magic != kGuardAuthMagic || data->version != kGuardAuthVersion)
            {
                UnmapViewOfFile(data);
                data = nullptr;
            }
        }
        if (data == nullptr)
        {
            CloseHandle(mapping);
            mapping = nullptr;
        }
    }
    if (mapping == nullptr || data == nullptr)
    {
        ReleaseSRWLockExclusive(&g_authLock);
        return false;
    }
    g_authMapping = mapping;
    g_authData = data;
    g_authPid = pid;
    ReleaseSRWLockExclusive(&g_authLock);
    return true;
}

bool ValidateGuardAuthMessage(DWORD pid, LPCWSTR text, std::wstring& payload)
{
    if (text == nullptr || !EnsureGuardAuthChannel(pid))
        return false;
    unsigned char token[32] = {};
    AcquireSRWLockShared(&g_authLock);
    const bool available = g_authData != nullptr && g_authPid == pid;
    if (available)
        memcpy(token, g_authData->token, sizeof(token));
    ReleaseSRWLockShared(&g_authLock);
    if (!available)
        return false;
    return ParseAuthPayload(std::wstring(text), token, payload);
}

std::list<HWND> jiyuWnds;

bool MsgCenterSendToVirus(LPCWSTR buff, HWND form)
{
    // 标题与 Guard DLL 状态窗口的 kGuardTitle 保持一致；上游叫
    // "JiYu Trainer Virus Window"，本项目改过名字，两边必须用同一个。
    HWND receiveWindow =
        FindWindowW(L"JiyuGuardStatusWindow", L"NeoJiYuTrainer Guard Window");
    if (receiveWindow == nullptr)
        return false;
    DWORD guardPid = 0;
    GetWindowThreadProcessId(receiveWindow, &guardPid);
    if (guardPid == 0 || !EnsureGuardAuthChannel(guardPid))
        return false;
    unsigned char token[32] = {};
    AcquireSRWLockShared(&g_authLock);
    if (g_authData == nullptr || g_authPid != guardPid)
    {
        ReleaseSRWLockShared(&g_authLock);
        return false;
    }
    memcpy(token, g_authData->token, sizeof(token));
    ReleaseSRWLockShared(&g_authLock);

    std::wstring payload = BuildAuthPayload(token, buff);
    COPYDATASTRUCT copyData = {};
    // 与 Guard DLL 约定的 WM_COPYDATA 魔数，载荷前再带目标专属令牌。
    copyData.dwData = kGuardCopyDataMagic;
    copyData.lpData = const_cast<wchar_t*>(payload.c_str());
    copyData.cbData = sizeof(WCHAR) * (payload.size() + 1);
    DWORD_PTR result = 0;
    const LRESULT sent =
        SendMessageTimeoutW(receiveWindow, WM_COPYDATA, (WPARAM)form, (LPARAM)&copyData,
                            SMTO_ABORTIFHUNG | SMTO_NORMAL, 500, &result);
    // 注入端鉴权失败或未处理时会返回 FALSE；不能只看窗口是否存在。
    return sent != 0 && result != 0;
}

bool IsInIllegalWindows(HWND hWnd)
{
    std::list<HWND>::iterator testiterator;
    for (testiterator = jiyuWnds.begin(); testiterator != jiyuWnds.end();
         ++testiterator)
    {
        if ((*testiterator) == hWnd)
            return true;
    }
    return false;
}
void MsgCenteAppendHWND(HWND hWnd)
{
    if (!IsInIllegalWindows(hWnd))
        jiyuWnds.push_back(hWnd);
}
void MsgCenterSendHWNDS(HWND fromHWnd)
{
    std::list<HWND>::iterator testiterator;
    for (testiterator = jiyuWnds.begin(); testiterator != jiyuWnds.end();
         ++testiterator)
    {
        HWND hWnd = (*testiterator);
        WCHAR str[65];
        // x64 的 HWND 超过 32 位，必须按指针宽度发，否则注入端会拿到截断值。
        swprintf_s(str, L"hw:%p", (void*)hWnd);
        MsgCenterSendToVirus(str, fromHWnd);
    }
    jiyuWnds.clear();
}
