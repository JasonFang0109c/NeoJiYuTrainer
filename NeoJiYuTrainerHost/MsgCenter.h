#pragma once
#include "stdafx.h"
#include <string>

bool MsgCenterSendToVirus(LPCWSTR buff, HWND form);
void MsgCenteAppendHWND(HWND hWnd);
void MsgCenterSendHWNDS(HWND fromHWnd);

// 打开目标进程 Guard 创建的消息认证令牌共享内存，并校验注入端发来的带令牌文本。
bool EnsureGuardAuthChannel(DWORD pid);
bool ValidateGuardAuthMessage(DWORD pid, LPCWSTR text, std::wstring& payload);
