// SPDX-License-Identifier: MIT
// 进程自保护：ObRegisterCallbacks 回调注册与受保护 PID 表。
#pragma once

#include "Driver.h"

// 回调高度值，与上游 JiYuTrainerDriver 保持一致。
#define JIYU_GUARD_ALTITUDE L"321000"

NTSTATUS JiyuGuardProtectInit(VOID);
VOID JiyuGuardProtectUninit(VOID);

BOOLEAN JiyuGuardIsProtected(_In_ PEPROCESS Process);
NTSTATUS JiyuGuardProtectAdd(_In_ ULONG ProcessId);
NTSTATUS JiyuGuardProtectRemove(_In_ ULONG ProcessId);
BOOLEAN JiyuGuardProtectRemoveExact(_In_ ULONG ProcessId, _In_ LONGLONG CreateTime);

ULONG JiyuGuardProtectedCount(VOID);
BOOLEAN JiyuGuardCallbackActive(VOID);