// 未导出内核例程定位与线程级强杀。
//
// 思路照搬上游 JiYuTrainerDriver 的 UnExp.c + KillProcess：先定位未导出的
// PspTerminateThreadByPointer，再对目标进程的每个 ETHREAD 调用它。区别在于
// 这里只保留 Win10/11（19041–26100）可用路径，去掉了 XP/2003 的特征码分支，
// 并且所有地址解析都做了映像范围校验，解析不出来就返回失败；强杀仍可先走
// 进程句柄，只有句柄被拒绝时才依赖这里的线程路径。
#include "Driver.h"
#include "UnExp.h"

JIYU_PSP_TERMINATE_THREAD g_JiyuGuardTerminateThread = NULL;
JIYU_PSP_EXIT_THREAD g_JiyuGuardExitThread = NULL;
JIYU_PS_SUSPEND_PROCESS g_JiyuGuardSuspendProcess = NULL;
JIYU_PS_SUSPEND_PROCESS g_JiyuGuardResumeProcess = NULL;

static PVOID g_JiyuGuardKernelBase = NULL;
static ULONG g_JiyuGuardKernelSize = 0;

// 从任意内核地址按页回退找 MZ 头，得到 ntoskrnl 映像基址。
static PVOID JiyuGuardFindKernelBase(_In_ PVOID Address)
{
    PUCHAR page;
    ULONG index;

    if (Address == NULL)
    {
        return NULL;
    }

    page = (PUCHAR)((ULONG_PTR)Address & ~(ULONG_PTR)(PAGE_SIZE - 1));
    for (index = 0; index < 0x2000; ++index)
    {
        if (!MmIsAddressValid(page))
        {
            return NULL;
        }
        if (page[0] == 'M' && page[1] == 'Z')
        {
            return page;
        }
        page -= PAGE_SIZE;
    }
    return NULL;
}

// 解析 ntoskrnl 的文件头，记下映像范围，用于校验后面的特征码命中是否可信。
static VOID JiyuGuardLoadKernelRange(_In_ PVOID Address)
{
    PUCHAR base;
    LONG lfanew;
    ULONG size;

    if (g_JiyuGuardKernelBase != NULL)
    {
        return;
    }

    base = (PUCHAR)JiyuGuardFindKernelBase(Address);
    if (base == NULL)
    {
        DbgPrint("JiyuGuard: kernel base not found\n");
        return;
    }
    if (!MmIsAddressValid(base + 0x40))
    {
        return;
    }

    lfanew = *(LONG*)(base + 0x3C);
    if (lfanew <= 0 || lfanew > 0x1000)
    {
        return;
    }
    if (!MmIsAddressValid(base + lfanew + 0x60))
    {
        return;
    }
    if (*(ULONG*)(base + lfanew) != 0x00004550)
    { // "PE\0\0"
        return;
    }

    // PE32+ 可选头偏移 0x18，SizeOfImage 在可选头内偏移 0x38。
    size = *(ULONG*)(base + lfanew + 0x18 + 0x38);
    if (size == 0 || size > 0x4000000)
    {
        return;
    }

    g_JiyuGuardKernelBase = base;
    g_JiyuGuardKernelSize = size;
}

static BOOLEAN JiyuGuardIsKernelAddress(_In_ ULONG_PTR Address)
{
    if (g_JiyuGuardKernelBase == NULL || g_JiyuGuardKernelSize == 0)
    {
        return FALSE;
    }
    if (Address < (ULONG_PTR)g_JiyuGuardKernelBase)
    {
        return FALSE;
    }
    return Address < (ULONG_PTR)g_JiyuGuardKernelBase + g_JiyuGuardKernelSize;
}

// 在 PsTerminateSystemThread 体内找唯一一条 call rel32，它的目标就是
// PspTerminateThreadByPointer。命中必须落在 ntoskrnl 映像内才算数。
static ULONG_PTR JiyuGuardResolveTerminateThread(VOID)
{
    UNICODE_STRING name;
    PUCHAR start;
    ULONG offset;

    RtlInitUnicodeString(&name, L"PsTerminateSystemThread");
    start = (PUCHAR)MmGetSystemRoutineAddress(&name);
    if (start == NULL)
    {
        return 0;
    }

    for (offset = 0; offset + 5 < 0x60; ++offset)
    {
        LONG relative;
        ULONG_PTR target;

        if (!MmIsAddressValid(start + offset + 5))
        {
            break;
        }
        if (start[offset] != 0xE8)
        { // call rel32
            continue;
        }

        RtlCopyMemory(&relative, start + offset + 1, sizeof(relative));
        target = (ULONG_PTR)(start + offset + 5) + (ULONG_PTR)(LONG_PTR)relative;
        if (target == (ULONG_PTR)start)
        {
            continue;
        }
        if (!JiyuGuardIsKernelAddress(target))
        {
            continue;
        }
        if (!MmIsAddressValid((PVOID)target))
        {
            continue;
        }
        // 被调函数开头不可能是 int 3 或空字节，命中这两类一律视为误匹配。
        if (*(PUCHAR)target == 0xCC || *(PUCHAR)target == 0x00)
        {
            continue;
        }
        return target;
    }
    return 0;
}

// 在 PspTerminateThreadByPointer 体内找 call PspExitThread 后紧跟 int 3 的特征。
// 上游用固定偏移；这里沿用映像范围与目标首字节校验，避免补丁改变序言后误跳。
static ULONG_PTR JiyuGuardResolveExitThread(_In_ PUCHAR Start)
{
    ULONG offset;

    if (Start == NULL)
    {
        return 0;
    }
    for (offset = 1; offset + 5 < 0x60; ++offset)
    {
        LONG relative;
        ULONG_PTR target;

        if (!MmIsAddressValid(Start + offset + 5))
        {
            break;
        }
        if (Start[offset] != 0xE8 || Start[offset + 5] != 0xCC)
        {
            continue;
        }
        RtlCopyMemory(&relative, Start + offset + 1, sizeof(relative));
        target = (ULONG_PTR)(Start + offset + 5) + (ULONG_PTR)(LONG_PTR)relative;
        if (target == (ULONG_PTR)Start || !JiyuGuardIsKernelAddress(target) ||
            !MmIsAddressValid((PVOID)target))
        {
            continue;
        }
        if (*(PUCHAR)target == 0xCC || *(PUCHAR)target == 0x00)
        {
            continue;
        }
        return target;
    }
    return 0;
}

VOID JiyuGuardResolveUnexported(VOID)
{
    UNICODE_STRING name;

    if (g_JiyuGuardKernelBase == NULL)
    {
        RtlInitUnicodeString(&name, L"PsTerminateSystemThread");
        JiyuGuardLoadKernelRange(MmGetSystemRoutineAddress(&name));
    }

    if (g_JiyuGuardTerminateThread == NULL)
    {
        ULONG_PTR address = JiyuGuardResolveTerminateThread();
        if (address != 0)
        {
            g_JiyuGuardTerminateThread = (JIYU_PSP_TERMINATE_THREAD)address;
        }
    }
    if (g_JiyuGuardExitThread == NULL && g_JiyuGuardTerminateThread != NULL)
    {
        ULONG_PTR address =
            JiyuGuardResolveExitThread((PUCHAR)g_JiyuGuardTerminateThread);
        if (address != 0)
        {
            g_JiyuGuardExitThread = (JIYU_PSP_EXIT_THREAD)address;
        }
    }

    if (g_JiyuGuardSuspendProcess == NULL)
    {
        RtlInitUnicodeString(&name, L"PsSuspendProcess");
        *(PVOID*)&g_JiyuGuardSuspendProcess = MmGetSystemRoutineAddress(&name);
    }
    if (g_JiyuGuardResumeProcess == NULL)
    {
        RtlInitUnicodeString(&name, L"PsResumeProcess");
        *(PVOID*)&g_JiyuGuardResumeProcess = MmGetSystemRoutineAddress(&name);
    }

    DbgPrint("JiyuGuard: PspTerminateThreadByPointer 0x%p, PsSuspendProcess 0x%p, "
             "PsResumeProcess 0x%p\n",
             g_JiyuGuardTerminateThread, g_JiyuGuardSuspendProcess,
             g_JiyuGuardResumeProcess);
}

// 这版 WDK 的 ntifs.h 没有带出 APC 的公开声明，按内核真实 ABI 自行声明；
// 只在这里使用，参数用 PVOID 承载函数指针，避免依赖未定义的类型名。
NTKERNELAPI VOID KeInitializeApc(_In_ PKAPC Apc, _In_ PVOID Thread,
                                 _In_ ULONG Environment, _In_ PVOID KernelRoutine,
                                 _In_opt_ PVOID RundownRoutine,
                                 _In_opt_ PVOID NormalRoutine,
                                 _In_ KPROCESSOR_MODE ApcMode,
                                 _In_opt_ PVOID NormalContext);

NTKERNELAPI BOOLEAN KeInsertQueueApc(_In_ PKAPC Apc, _In_opt_ PVOID SystemArgument1,
                                     _In_opt_ PVOID SystemArgument2,
                                     _In_ ULONG Increment);

// 上游 KxTerminateThreadApc：把 PspExitThread 包进内核 APC，让线程自己退出。
// KernelRoutine 在 APC 从队列取出、正式分发前执行，此时可以释放 KAPC；
// 线程若在分发前退出，内核改调 RundownRoutine，两条路径只会走一条。
VOID JiyuGuardExitThreadApc(_In_ PKAPC Apc, _Inout_ PVOID* NormalRoutine,
                            _Inout_ PVOID* NormalContext,
                            _Inout_ PVOID* SystemArgument1,
                            _Inout_ PVOID* SystemArgument2)
{
    NTSTATUS exit_status = STATUS_SUCCESS;

    UNREFERENCED_PARAMETER(NormalRoutine);
    UNREFERENCED_PARAMETER(NormalContext);
    UNREFERENCED_PARAMETER(SystemArgument2);

    if (SystemArgument1 != NULL)
    {
        // KeInsertQueueApc 的第一个参数按值存入 KAPC，KernelRoutine 收到的是
        // 指向该字段的指针，取一次内容才是请求里的退出码。
        exit_status = (NTSTATUS)(ULONG_PTR)*SystemArgument1;
    }
    ExFreePoolWithTag(Apc, JIYU_GUARD_POOL_TAG);
    if (g_JiyuGuardExitThread != NULL)
    {
        g_JiyuGuardExitThread(exit_status);
    }
}

VOID JiyuGuardExitThreadApcRundown(_In_ PKAPC Apc)
{
    ExFreePoolWithTag(Apc, JIYU_GUARD_POOL_TAG);
}

static NTSTATUS JiyuGuardTerminateOneThread(_In_ PETHREAD Thread, _In_ ULONG ExitCode)
{
    // 与上游 KxTerminateThreadApc 相同的三道检查：不能结束自己、正在退出的
    // 线程和系统线程；PID 4 的内核工作线程号很小，漏掉检查会误杀。
    if (Thread == PsGetCurrentThread())
        return STATUS_ACCESS_DENIED;
    if (PsIsThreadTerminating(Thread))
        return STATUS_THREAD_IS_TERMINATING;
    if (PsIsSystemThread(Thread))
        return STATUS_ACCESS_DENIED;
    if (g_JiyuGuardExitThread != NULL)
    {
        PKAPC apc = (PKAPC)ExAllocatePoolWithTag(NonPagedPoolNx, sizeof(KAPC),
                                                 JIYU_GUARD_POOL_TAG);
        if (apc != NULL)
        {
            KeInitializeApc(apc, Thread, 0, (PVOID)JiyuGuardExitThreadApc,
                            (PVOID)JiyuGuardExitThreadApcRundown, NULL, KernelMode, NULL);
            if (KeInsertQueueApc(apc, (PVOID)(ULONG_PTR)ExitCode, NULL, 2))
            {
                return STATUS_SUCCESS;
            }
            ExFreePoolWithTag(apc, JIYU_GUARD_POOL_TAG);
        }
    }
    return g_JiyuGuardTerminateThread(Thread, (NTSTATUS)ExitCode, TRUE);
}

// 逐个线程调用未导出的 PspTerminateThreadByPointer。
// 线程链没有导出可用，按线程 ID 探测；至少结束一个线程才算成功。
NTSTATUS
JiyuGuardTerminateProcessThreads(_In_ PEPROCESS Process, _In_ ULONG ExitCode,
                                 _Out_ PULONG TerminatedCount)
{
    PETHREAD thread;
    ULONG count = 0;
    ULONG index;

    if (TerminatedCount == NULL)
    {
        return STATUS_INVALID_PARAMETER;
    }
    *TerminatedCount = 0;
    if (Process == NULL)
    {
        return STATUS_INVALID_PARAMETER;
    }
    // System 进程（PID 4）只允许由内核自己动，用户请求一律拒绝。
    if (PsGetProcessId(Process) == (HANDLE)4)
    {
        return STATUS_ACCESS_DENIED;
    }
    if (g_JiyuGuardTerminateThread == NULL)
    {
        return STATUS_NOT_SUPPORTED;
    }

    // 先挂起，避免目标在遍历线程时又开出新线程。上游无论挂起是否成功，
    // 结束遍历后都会恢复一次，这里保持一致。
    BOOLEAN suspendAttempted = FALSE;
    if (g_JiyuGuardSuspendProcess != NULL)
    {
        suspendAttempted = TRUE;
        g_JiyuGuardSuspendProcess(Process);
    }

    for (index = 8; index < 0x10000; index += 4)
    {
        thread = NULL;
        if (!NT_SUCCESS(PsLookupThreadByThreadId(ULongToHandle(index), &thread)))
        {
            continue;
        }
        if (IoThreadToProcess(thread) == Process)
        {
            if (NT_SUCCESS(JiyuGuardTerminateOneThread(thread, ExitCode)))
            {
                ++count;
            }
        }
        ObDereferenceObject(thread);
    }

    if (suspendAttempted && g_JiyuGuardResumeProcess != NULL)
    {
        g_JiyuGuardResumeProcess(Process);
    }

    *TerminatedCount = count;
    return (count > 0) ? STATUS_SUCCESS : STATUS_UNSUCCESSFUL;
}