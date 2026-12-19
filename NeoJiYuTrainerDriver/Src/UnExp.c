// SPDX-License-Identifier: MIT
// 未导出内核例程定位与线程级强杀。
//
// 思路照搬上游 JiYuTrainerDriver 的 UnExp.c + KillProcess：先定位未导出的
// PspTerminateThreadByPointer，再对目标进程的每个 ETHREAD 调用它。区别在于
// 这里只保留 Win10/11（19041–26100）可用路径，去掉了 XP/2003 的特征码分支；
// 不再把退出 APC 排队到目标线程（APC 回调指向驱动映像，驱动卸载后目标线程
// 再执行会蓝屏），改为在 IOCTL 上下文里同步终止。所有地址解析都做了映像
// 范围与交叉校验，解析不出来就返回失败。
#include "Driver.h"
#include "UnExp.h"

JIYU_PSP_TERMINATE_THREAD g_JiyuGuardTerminateThread = NULL;

// 该 WDK 头没有声明 ZwGetNextThread，但 19041+ 的 ntoskrnl 导出它；
// 用它按进程线程链枚举，避免按线程号盲扫漏掉高 CID 线程。
NTKERNELAPI NTSTATUS ZwGetNextThread(_In_ HANDLE ProcessHandle,
                                     _In_opt_ HANDLE ThreadHandle,
                                     _In_ ACCESS_MASK DesiredAccess,
                                     _In_ ULONG HandleAttributes, _In_ ULONG Flags,
                                     _Out_ PHANDLE NewThreadHandle);

static PVOID g_JiyuGuardKernelBase = NULL;
static ULONG g_JiyuGuardKernelSize = 0;

// 把候选页按 PE32+ 头解析成内核映像范围；解析失败时继续向下找，避免某页
// 恰好以 MZ 开头就让整个线程路径失效。
static BOOLEAN JiyuGuardTryLoadKernelRange(_In_ PUCHAR Base, _In_ PVOID RoutineAddress)
{
    LONG lfanew;
    ULONG size;

    if (!MmIsAddressValid(Base + 0x40))
    {
        return FALSE;
    }

    lfanew = *(LONG*)(Base + 0x3C);
    if (lfanew <= 0 || lfanew > 0x1000)
    {
        return FALSE;
    }
    if (!MmIsAddressValid(Base + lfanew + 0x60))
    {
        return FALSE;
    }
    if (*(ULONG*)(Base + lfanew) != 0x00004550)
    { // "PE\0\0"
        return FALSE;
    }
    // 可选头 Magic：PE32+ 为 0x20B。驱动只支持 x64，遇到其它格式直接放弃。
    if (*(USHORT*)(Base + lfanew + 0x18) != 0x20B)
    {
        return FALSE;
    }

    // PE32+ 可选头偏移 0x18，SizeOfImage 在可选头内偏移 0x38。
    size = *(ULONG*)(Base + lfanew + 0x18 + 0x38);
    if (size == 0 || size > 0x4000000)
    {
        return FALSE;
    }
    if ((ULONG_PTR)RoutineAddress < (ULONG_PTR)Base ||
        (ULONG_PTR)RoutineAddress >= (ULONG_PTR)Base + size)
    {
        return FALSE;
    }

    g_JiyuGuardKernelBase = Base;
    g_JiyuGuardKernelSize = size;
    return TRUE;
}

static VOID JiyuGuardLoadKernelRange(_In_ PVOID Address)
{
    PUCHAR page;
    ULONG index;

    if (g_JiyuGuardKernelBase != NULL || Address == NULL)
    {
        return;
    }

    page = (PUCHAR)((ULONG_PTR)Address & ~(ULONG_PTR)(PAGE_SIZE - 1));
    for (index = 0; index < 0x2000; ++index)
    {
        if (!MmIsAddressValid(page))
        {
            return;
        }
        if (page[0] == 'M' && page[1] == 'Z' &&
            JiyuGuardTryLoadKernelRange(page, Address))
        {
            return;
        }
        page -= PAGE_SIZE;
    }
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

// 在候选函数体内确认存在 call PspExitThread + int3 的特征。它不直接使用
// PspExitThread，只作为“候选确实是终止线程函数”的交叉校验，避免多个 E8
// 字节并存时绑定到错误函数。
static BOOLEAN JiyuGuardContainsExitThreadCall(_In_ PUCHAR Start)
{
    ULONG offset;

    if (Start == NULL)
    {
        return FALSE;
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
        return TRUE;
    }
    return FALSE;
}

// 在 PsTerminateSystemThread 体内找候选 call rel32，并要求候选函数体内确实
// 存在 call PspExitThread + int3；找不到就返回 0，线程路径返回失败。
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
        if (!JiyuGuardContainsExitThreadCall((PUCHAR)target))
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
        ULONG_PTR terminate_thread = JiyuGuardResolveTerminateThread();
        if (terminate_thread != 0)
        {
            g_JiyuGuardTerminateThread = (JIYU_PSP_TERMINATE_THREAD)terminate_thread;
        }
    }

    if (g_JiyuGuardTerminateThread != NULL)
    {
        JIYU_LOG_DEBUG("PspTerminateThreadByPointer 0x%p\n",
                       g_JiyuGuardTerminateThread);
    }
    else
    {
        JIYU_LOG_ERROR("无法解析 PspTerminateThreadByPointer，线程强杀不可用\n");
    }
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
    return g_JiyuGuardTerminateThread(Thread, (NTSTATUS)ExitCode, TRUE);
}

// 回退路径：按线程 ID 探测。仅在 ZwGetNextThread 线程链枚举不可用（旧系统或
// 受保护目标）时使用。第一段覆盖常见范围；整段都没命中时再扫到 0x100000，
// 避免繁忙机器上线程号整体超过 16 位时一个都杀不到。两段都找不到就按失败
// 返回，由用户态复核，不做无限范围扫描。
static ULONG JiyuGuardTerminateThreadRange(_In_ PEPROCESS Process, _In_ ULONG Start,
                                           _In_ ULONG End, _In_ ULONG ExitCode)
{
    ULONG count = 0;
    ULONG index;
    PETHREAD thread;

    for (index = Start; index < End; index += 4)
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
    return count;
}

// 按进程线程链枚举并终止：ZwGetNextThread 的游标线程必须保持存活，因此每次
// 先取到下一个线程，再终止上一轮作为游标的线程。句柄和对象在同一轮内释放，
// 不会随线程数增长而累积。
static ULONG JiyuGuardTerminateThreadsByHandle(_In_ PEPROCESS Process,
                                               _In_ ULONG ExitCode,
                                               _Out_ PBOOLEAN Complete)
{
    HANDLE process_handle = NULL;
    HANDLE cursor = NULL;
    HANDLE previous_handle = NULL;
    PETHREAD previous_thread = NULL;
    ULONG count = 0;
    NTSTATUS status;

    *Complete = FALSE;

    status = ObOpenObjectByPointer(Process, OBJ_KERNEL_HANDLE, NULL,
                                   PROCESS_QUERY_INFORMATION, *PsProcessType,
                                   KernelMode, &process_handle);
    if (!NT_SUCCESS(status))
    {
        return 0;
    }

    for (;;)
    {
        HANDLE next_handle = NULL;
        PETHREAD next_thread = NULL;

        status =
            ZwGetNextThread(process_handle, cursor, THREAD_QUERY_LIMITED_INFORMATION,
                            OBJ_KERNEL_HANDLE, 0, &next_handle);

        // 上一轮的线程已经作为游标完成使命；先终止再关闭它的句柄。
        if (previous_thread != NULL)
        {
            if (NT_SUCCESS(JiyuGuardTerminateOneThread(previous_thread, ExitCode)))
            {
                ++count;
            }
            ObDereferenceObject(previous_thread);
            previous_thread = NULL;
        }
        if (previous_handle != NULL)
        {
            ZwClose(previous_handle);
            previous_handle = NULL;
        }
        cursor = NULL;

        if (!NT_SUCCESS(status))
        {
            *Complete = (status == STATUS_NO_MORE_ENTRIES);
            break;
        }
        if (!NT_SUCCESS(ObReferenceObjectByHandle(
                next_handle, THREAD_QUERY_LIMITED_INFORMATION, *PsThreadType,
                KernelMode, (PVOID*)&next_thread, NULL)))
        {
            // 打不开对象的线程无法终止；结束枚举，让调用方回退到线程号扫描。
            ZwClose(next_handle);
            break;
        }
        cursor = next_handle;
        previous_handle = next_handle;
        previous_thread = next_thread;
    }

    ZwClose(process_handle);
    return count;
}

NTSTATUS
JiyuGuardTerminateProcessThreads(_In_ PEPROCESS Process, _In_ ULONG ExitCode)
{
    ULONG count;
    BOOLEAN complete;
    BOOLEAN suspended;

    if (Process == NULL)
    {
        return STATUS_INVALID_PARAMETER;
    }
    // System 进程（PID 4）只允许由内核自己动，用户请求一律拒绝。
    if (PsGetProcessId(Process) == (HANDLE)JIYU_GUARD_SYSTEM_PROCESS_ID)
    {
        return STATUS_ACCESS_DENIED;
    }
    if (g_JiyuGuardTerminateThread == NULL)
    {
        JIYU_LOG_WARN("终止线程失败：例程未解析 pid=%u\n",
                      (unsigned)PsGetProcessId(Process));
        return STATUS_NOT_SUPPORTED;
    }

    // 只有挂起成功才恢复，避免把外部调试器/工具已有的挂起计数减掉。
    suspended = NT_SUCCESS(PsSuspendProcess(Process));

    count = JiyuGuardTerminateThreadsByHandle(Process, ExitCode, &complete);
    if (!complete)
    {
        // 线程链枚举不可用（受保护目标或旧系统）：回退到线程号探测。
        count += JiyuGuardTerminateThreadRange(Process, 8, 0x10000, ExitCode);
        count += JiyuGuardTerminateThreadRange(Process, 0x10000, 0x100000, ExitCode);
    }

    if (suspended)
    {
        NTSTATUS resume_status = PsResumeProcess(Process);
        if (!NT_SUCCESS(resume_status))
        {
            JIYU_LOG_WARN("PsResumeProcess failed 0x%08X\n", resume_status);
        }
    }

    return (count > 0) ? STATUS_SUCCESS : STATUS_UNSUCCESSFUL;
}
