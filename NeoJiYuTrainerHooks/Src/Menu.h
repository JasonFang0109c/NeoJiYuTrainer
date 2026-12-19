// SPDX-License-Identifier: MIT
// 广播窗口右键菜单：由 guard DLL 在学生端进程内安装。
#pragma once

#include <windows.h>

void StartGuardMenu();
void StopGuardMenu();
// 宿主按上游 hw: 消息下发的窗口，直接加入子类化名单。
void AddGuardMenuWindow(HWND hwnd);
