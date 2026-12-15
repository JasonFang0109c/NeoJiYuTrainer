#include "stdafx.h"
#include "MsgCenter.h"
#include <list>

std::list<HWND> jiyuWnds;

bool MsgCenterSendToVirus(LPCWSTR buff, HWND form)
{
    // 标题与 Guard DLL 状态窗口的 kGuardTitle 保持一致；上游叫
    // "JiYu Trainer Virus Window"，本项目改过名字，两边必须用同一个。
    HWND receiveWindow = FindWindow(NULL, L"NeoJiYuTrainer Guard Window");
    if (receiveWindow)
    {
        COPYDATASTRUCT copyData = {0};
        // 与 Guard DLL 约定的 WM_COPYDATA 魔数，防止无关进程伪造控制文本。
        copyData.dwData = (ULONG_PTR)0x4A475544;
        copyData.lpData = (PVOID)buff;
        copyData.cbData = sizeof(WCHAR) * (wcslen(buff) + 1);
        SendMessageTimeout(receiveWindow, WM_COPYDATA, (WPARAM)form, (LPARAM)&copyData,
                           SMTO_ABORTIFHUNG | SMTO_NORMAL, 500, 0);
        return true;
    }
    return false;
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