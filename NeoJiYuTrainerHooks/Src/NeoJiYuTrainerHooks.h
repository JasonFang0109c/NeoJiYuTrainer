// SPDX-License-Identifier: MIT
// 课堂窗口菜单与窗口钩子共用的内部接口。
//
// 窗口修复、假全屏与置顶全部由宿主 TrainerWorker 执行（与上游一致）；
// 注入端只负责给广播窗口挂右键菜单，并提供绕过自身钩子的 user32 调用。
#pragma once

#include <windows.h>

// 假全屏状态，Hooks.cpp 的窗口定位钩子按它决定是否放行极域的全屏请求。
extern volatile LONG g_jiyu_fake_full;

// 供窗口子类化与菜单使用：绕过本 DLL 自己的 SetWindowPos/MoveWindow 钩子，
// 直接调用 user32 的原函数；GuardIsLocked 读 Hooks.cpp 的锁定状态。
bool GuardSendHostMessage(const wchar_t* text);
bool GuardIsLocked();
void GuardSwitchLockState(HWND window, bool locked);
void GuardAddCanSizeWindow(HWND window);
void GuardRemoveTrackedWindow(HWND window);
BOOL GuardTrueSetWindowPos(HWND hwnd, HWND insert_after, int x, int y, int cx, int cy,
                           UINT flags);
BOOL GuardTrueMoveWindow(HWND hwnd, int x, int y, int cx, int cy, BOOL repaint);
// 绕过本 DLL 的 SetWindowLongW / SetWindowLongPtrW 钩子，供菜单子类化使用。
LONG_PTR GuardTrueSetWindowLongPtr(HWND hwnd, int index, LONG_PTR new_value);
