// SPDX-License-Identifier: MIT
// 进程自保护：用 ObRegisterCallbacks 拦进程/线程句柄的危险权限。
//
// 受保护进程的普通句柄打开、句柄复制会被剥掉 PROCESS_TERMINATE /
// PROCESS_VM_OPERATION / PROCESS_VM_READ / PROCESS_VM_WRITE，以及远程线程与
// 挂起/恢复权限；其线程句柄会被剥掉 THREAD_TERMINATE、THREAD_SUSPEND_RESUME
// 与 THREAD_SET_CONTEXT，堵住“先开线程再结束/改上下文”的绕过。保护表按
// PID + 进程创建时间匹配，PID 复用后不会误保护新进程。
#include "Driver.h"
#include "Protect.h"

typedef struct _JIYU_GUARD_PROTECT_ENTRY
{
    ULONG ProcessId;
    LONGLONG CreateTime;
} JIYU_GUARD_PROTECT_ENTRY;

typedef struct _JIYU_GUARD_PROTECT_STATE
{
    // Ob 回调在 PASSIVE_LEVEL 运行；读写锁让大量并发的无关句柄操作可以并行
    // 查询，只有登记/移除保护时独占。
    EX_PUSH_LOCK Lock;
    JIYU_GUARD_PROTECT_ENTRY Entries[JIYU_GUARD_MAX_PIDS];
    ULONG Count;
    BOOLEAN CallbackActive;
} JIYU_GUARD_PROTECT_STATE;

static JIYU_GUARD_PROTECT_STATE g_JiyuGuardProtect;
static PVOID g_JiyuGuardRegistration = NULL;

// 回调函数：进程句柄即将创建或复制时调用。
static OB_PREOP_CALLBACK_STATUS JiyuGuardProcessPreOperation(
    _In_ PVOID RegistrationContext, _In_ POB_PRE_OPERATION_INFORMATION Information)
{
    ULONG process_id;
    ACCESS_MASK denied;

    UNREFERENCED_PARAMETER(RegistrationContext);

    if (Information->KernelHandle)
    {
        return OB_PREOP_SUCCESS;
    }
    if (Information->ObjectType != *PsProcessType)
    {
        return OB_PREOP_SUCCESS;
    }

    if (!JiyuGuardIsProtected((PEPROCESS)Information->Object))
    {
        return OB_PREOP_SUCCESS;
    }
    process_id = HandleToULong(PsGetProcessId((PEPROCESS)Information->Object));
    if (HandleToULong(PsGetCurrentProcessId()) == process_id)
    {
        // 保护只拦截其它进程；受保护进程自己仍可正常退出或管理子进程。
        return OB_PREOP_SUCCESS;
    }

    denied = PROCESS_TERMINATE | PROCESS_VM_OPERATION | PROCESS_VM_READ |
             PROCESS_VM_WRITE | PROCESS_CREATE_THREAD | PROCESS_SUSPEND_RESUME;
    if (Information->Operation == OB_OPERATION_HANDLE_CREATE)
    {
        Information->Parameters->CreateHandleInformation.DesiredAccess &= ~denied;
    }
    else if (Information->Operation == OB_OPERATION_HANDLE_DUPLICATE)
    {
        Information->Parameters->DuplicateHandleInformation.DesiredAccess &= ~denied;
    }
    return OB_PREOP_SUCCESS;
}

// 回调函数：受保护进程的线程句柄即将创建或复制时调用，去掉结束/挂起/改
// 上下文的权限。
static OB_PREOP_CALLBACK_STATUS JiyuGuardThreadPreOperation(
    _In_ PVOID RegistrationContext, _In_ POB_PRE_OPERATION_INFORMATION Information)
{
    PEPROCESS process;
    ULONG process_id;
    ACCESS_MASK denied;

    UNREFERENCED_PARAMETER(RegistrationContext);

    if (Information->KernelHandle)
    {
        return OB_PREOP_SUCCESS;
    }
    if (Information->ObjectType != *PsThreadType)
    {
        return OB_PREOP_SUCCESS;
    }

    process = IoThreadToProcess((PETHREAD)Information->Object);
    if (!JiyuGuardIsProtected(process))
    {
        return OB_PREOP_SUCCESS;
    }
    process_id = HandleToULong(PsGetProcessId(process));
    if (HandleToULong(PsGetCurrentProcessId()) == process_id)
    {
        return OB_PREOP_SUCCESS;
    }

    denied = THREAD_TERMINATE | THREAD_SUSPEND_RESUME | THREAD_SET_CONTEXT;
    if (Information->Operation == OB_OPERATION_HANDLE_CREATE)
    {
        Information->Parameters->CreateHandleInformation.DesiredAccess &= ~denied;
    }
    else if (Information->Operation == OB_OPERATION_HANDLE_DUPLICATE)
    {
        Information->Parameters->DuplicateHandleInformation.DesiredAccess &= ~denied;
    }
    return OB_PREOP_SUCCESS;
}

// 保护表满时清除已经退出或 PID 已被复用的表项，避免进程通知注册失败后
// 旧 PID 永久占满 64 个槽位。只在 Add 的满表路径调用。
static VOID JiyuGuardProtectPrune(VOID)
{
    ULONG index = 0;

    for (;;)
    {
        JIYU_GUARD_PROTECT_ENTRY entry;
        PEPROCESS process = NULL;
        BOOLEAN dead = TRUE;
        ULONG i;

        ExAcquirePushLockShared(&g_JiyuGuardProtect.Lock);
        if (index >= g_JiyuGuardProtect.Count)
        {
            ExReleasePushLockShared(&g_JiyuGuardProtect.Lock);
            break;
        }
        entry = g_JiyuGuardProtect.Entries[index];
        ExReleasePushLockShared(&g_JiyuGuardProtect.Lock);

        if (NT_SUCCESS(
                PsLookupProcessByProcessId(ULongToHandle(entry.ProcessId), &process)))
        {
            dead = PsGetProcessCreateTimeQuadPart(process) != entry.CreateTime;
            ObDereferenceObject(process);
        }

        if (!dead)
        {
            ++index;
            continue;
        }

        ExAcquirePushLockExclusive(&g_JiyuGuardProtect.Lock);
        for (i = 0; i < g_JiyuGuardProtect.Count; ++i)
        {
            if (g_JiyuGuardProtect.Entries[i].ProcessId == entry.ProcessId &&
                g_JiyuGuardProtect.Entries[i].CreateTime == entry.CreateTime)
            {
                g_JiyuGuardProtect.Entries[i] =
                    g_JiyuGuardProtect.Entries[g_JiyuGuardProtect.Count - 1];
                --g_JiyuGuardProtect.Count;
                break;
            }
        }
        ExReleasePushLockExclusive(&g_JiyuGuardProtect.Lock);
        // 不递增 index：交换过来的表项还要继续检查。
    }
}

static NTSTATUS JiyuGuardProtectAddInternal(_In_ ULONG ProcessId,
                                            _In_ LONGLONG CreateTime,
                                            _In_ BOOLEAN AllowPrune)
{
    ULONG index;

    ExAcquirePushLockExclusive(&g_JiyuGuardProtect.Lock);
    for (index = 0; index < g_JiyuGuardProtect.Count; ++index)
    {
        if (g_JiyuGuardProtect.Entries[index].ProcessId == ProcessId)
        {
            // 同一 PID 但创建时间不同说明发生了 PID 复用，直接刷新表项。
            g_JiyuGuardProtect.Entries[index].CreateTime = CreateTime;
            ExReleasePushLockExclusive(&g_JiyuGuardProtect.Lock);
            return STATUS_SUCCESS;
        }
    }
    if (g_JiyuGuardProtect.Count >= JIYU_GUARD_MAX_PIDS)
    {
        ExReleasePushLockExclusive(&g_JiyuGuardProtect.Lock);
        if (!AllowPrune)
        {
            return STATUS_INSUFFICIENT_RESOURCES;
        }
        JiyuGuardProtectPrune();
        return JiyuGuardProtectAddInternal(ProcessId, CreateTime, FALSE);
    }

    g_JiyuGuardProtect.Entries[g_JiyuGuardProtect.Count].ProcessId = ProcessId;
    g_JiyuGuardProtect.Entries[g_JiyuGuardProtect.Count].CreateTime = CreateTime;
    ++g_JiyuGuardProtect.Count;
    ExReleasePushLockExclusive(&g_JiyuGuardProtect.Lock);
    return STATUS_SUCCESS;
}

NTSTATUS
JiyuGuardProtectInit(VOID)
{
    OB_OPERATION_REGISTRATION operations[2];
    OB_CALLBACK_REGISTRATION registration;
    UNICODE_STRING altitude;
    NTSTATUS status;

    ExInitializePushLock(&g_JiyuGuardProtect.Lock);
    g_JiyuGuardProtect.Count = 0;
    g_JiyuGuardProtect.CallbackActive = FALSE;

    RtlZeroMemory(operations, sizeof(operations));
    operations[0].ObjectType = PsProcessType;
    operations[0].Operations =
        OB_OPERATION_HANDLE_CREATE | OB_OPERATION_HANDLE_DUPLICATE;
    operations[0].PreOperation = JiyuGuardProcessPreOperation;
    operations[1].ObjectType = PsThreadType;
    operations[1].Operations =
        OB_OPERATION_HANDLE_CREATE | OB_OPERATION_HANDLE_DUPLICATE;
    operations[1].PreOperation = JiyuGuardThreadPreOperation;

    RtlInitUnicodeString(&altitude, JIYU_GUARD_ALTITUDE);
    RtlZeroMemory(&registration, sizeof(registration));
    registration.Version = ObGetFilterVersion();
    registration.OperationRegistrationCount = 2;
    registration.Altitude = altitude;
    registration.RegistrationContext = NULL;
    registration.OperationRegistration = operations;

    status = ObRegisterCallbacks(&registration, &g_JiyuGuardRegistration);
    if (!NT_SUCCESS(status))
    {
        JIYU_LOG_ERROR("ObRegisterCallbacks failed 0x%08X\n", status);
        return status;
    }
    g_JiyuGuardProtect.CallbackActive = TRUE;
    return STATUS_SUCCESS;
}

VOID JiyuGuardProtectUninit(VOID)
{
    if (g_JiyuGuardRegistration != NULL)
    {
        ObUnRegisterCallbacks(g_JiyuGuardRegistration);
        g_JiyuGuardRegistration = NULL;
    }

    ExAcquirePushLockExclusive(&g_JiyuGuardProtect.Lock);
    g_JiyuGuardProtect.CallbackActive = FALSE;
    g_JiyuGuardProtect.Count = 0;
    ExReleasePushLockExclusive(&g_JiyuGuardProtect.Lock);
}

// 按“PID + 创建时间”判断对象是否为受保护进程。Ob 回调持有的是对象指针，
// 直接用它取当前创建时间，PID 被复用后不会命中旧表项。
BOOLEAN
JiyuGuardIsProtected(_In_ PEPROCESS Process)
{
    ULONG process_id;
    LONGLONG create_time;
    ULONG index;
    BOOLEAN found = FALSE;

    if (Process == NULL)
    {
        return FALSE;
    }
    process_id = HandleToULong(PsGetProcessId(Process));
    if (process_id == 0 || process_id == JIYU_GUARD_SYSTEM_PROCESS_ID)
    {
        return FALSE;
    }
    create_time = PsGetProcessCreateTimeQuadPart(Process);

    ExAcquirePushLockShared(&g_JiyuGuardProtect.Lock);
    for (index = 0; index < g_JiyuGuardProtect.Count; ++index)
    {
        if (g_JiyuGuardProtect.Entries[index].ProcessId == process_id &&
            g_JiyuGuardProtect.Entries[index].CreateTime == create_time)
        {
            found = TRUE;
            break;
        }
    }
    ExReleasePushLockShared(&g_JiyuGuardProtect.Lock);
    return found;
}

NTSTATUS
JiyuGuardProtectAdd(_In_ ULONG ProcessId)
{
    PEPROCESS process = NULL;
    LONGLONG create_time;
    NTSTATUS status;

    if (ProcessId == 0)
    {
        return STATUS_INVALID_PARAMETER;
    }
    if (ProcessId == JIYU_GUARD_SYSTEM_PROCESS_ID)
    {
        return STATUS_ACCESS_DENIED;
    }

    // 加入前确认进程存在并记录创建时间；进程在调用前退出时直接返回错误，
    // 不会留下一个可以命中未来复用 PID 的裸编号。
    status = PsLookupProcessByProcessId(ULongToHandle(ProcessId), &process);
    if (!NT_SUCCESS(status))
    {
        return status;
    }
    create_time = PsGetProcessCreateTimeQuadPart(process);
    ObDereferenceObject(process);

    return JiyuGuardProtectAddInternal(ProcessId, create_time, TRUE);
}

NTSTATUS
JiyuGuardProtectRemove(_In_ ULONG ProcessId)
{
    ULONG index;
    NTSTATUS status = STATUS_NOT_FOUND;

    if (ProcessId == 0)
    {
        return STATUS_INVALID_PARAMETER;
    }

    ExAcquirePushLockExclusive(&g_JiyuGuardProtect.Lock);
    for (index = 0; index < g_JiyuGuardProtect.Count; ++index)
    {
        if (g_JiyuGuardProtect.Entries[index].ProcessId == ProcessId)
        {
            g_JiyuGuardProtect.Entries[index] =
                g_JiyuGuardProtect.Entries[g_JiyuGuardProtect.Count - 1];
            --g_JiyuGuardProtect.Count;
            status = STATUS_SUCCESS;
            break;
        }
    }
    ExReleasePushLockExclusive(&g_JiyuGuardProtect.Lock);
    return status;
}

// 进程退出通知专用：只摘除 PID 和创建时间都匹配的表项，避免在极端竞态下
// 误删同一 PID 的新进程。
BOOLEAN
JiyuGuardProtectRemoveExact(_In_ ULONG ProcessId, _In_ LONGLONG CreateTime)
{
    ULONG index;
    BOOLEAN removed = FALSE;

    if (ProcessId == 0)
    {
        return FALSE;
    }

    ExAcquirePushLockExclusive(&g_JiyuGuardProtect.Lock);
    for (index = 0; index < g_JiyuGuardProtect.Count; ++index)
    {
        if (g_JiyuGuardProtect.Entries[index].ProcessId == ProcessId &&
            g_JiyuGuardProtect.Entries[index].CreateTime == CreateTime)
        {
            g_JiyuGuardProtect.Entries[index] =
                g_JiyuGuardProtect.Entries[g_JiyuGuardProtect.Count - 1];
            --g_JiyuGuardProtect.Count;
            removed = TRUE;
            break;
        }
    }
    ExReleasePushLockExclusive(&g_JiyuGuardProtect.Lock);
    return removed;
}

ULONG
JiyuGuardProtectedCount(VOID)
{
    ULONG count;

    ExAcquirePushLockShared(&g_JiyuGuardProtect.Lock);
    count = g_JiyuGuardProtect.Count;
    ExReleasePushLockShared(&g_JiyuGuardProtect.Lock);
    return count;
}

BOOLEAN
JiyuGuardCallbackActive(VOID)
{
    BOOLEAN active;

    ExAcquirePushLockShared(&g_JiyuGuardProtect.Lock);
    active = g_JiyuGuardProtect.CallbackActive;
    ExReleasePushLockShared(&g_JiyuGuardProtect.Lock);
    return active;
}
