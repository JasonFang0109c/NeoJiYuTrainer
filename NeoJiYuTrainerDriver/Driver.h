// SPDX-License-Identifier: MIT
// JiyuGuard 驱动内部公共头：模块间共享的类型、未导出例程句柄与函数声明。
//
// 只保留 Windows 10/11（19041–26100）可用路径，不再带任何 XP/2003 适配。
#pragma once

#include <ntifs.h>
#include <wdmsec.h>

#include "IoCtl.h"

// 统一的分级诊断日志：Error 用默认可见级别，其余等级需配置 Debug Print Filter。
#define JIYU_LOG_DEBUG(fmt, ...) \
    DbgPrintEx(DPFLTR_IHVDRIVER_ID, DPFLTR_TRACE_LEVEL, "JiyuGuard: [D] " fmt, \
               ##__VA_ARGS__)
#define JIYU_LOG_INFO(fmt, ...) \
    DbgPrintEx(DPFLTR_IHVDRIVER_ID, DPFLTR_INFO_LEVEL, "JiyuGuard: [I] " fmt, \
               ##__VA_ARGS__)
#define JIYU_LOG_WARN(fmt, ...) \
    DbgPrintEx(DPFLTR_IHVDRIVER_ID, DPFLTR_WARNING_LEVEL, "JiyuGuard: [W] " fmt, \
               ##__VA_ARGS__)
#define JIYU_LOG_ERROR(fmt, ...) \
    DbgPrintEx(DPFLTR_IHVDRIVER_ID, DPFLTR_ERROR_LEVEL, "JiyuGuard: [E] " fmt, \
               ##__VA_ARGS__)

// 受保护进程表容量，与用户态 IOCTL 行为保持一致。
#define JIYU_GUARD_MAX_PIDS 64
#define JIYU_GUARD_POOL_TAG 'gUYJ'
#define JIYU_GUARD_SYSTEM_PROCESS_ID 4

#ifndef PROCESS_TERMINATE
#define PROCESS_TERMINATE 0x0001
#endif
#ifndef PROCESS_CREATE_THREAD
#define PROCESS_CREATE_THREAD 0x0002
#endif
#ifndef PROCESS_VM_OPERATION
#define PROCESS_VM_OPERATION 0x0008
#endif
#ifndef PROCESS_VM_READ
#define PROCESS_VM_READ 0x0010
#endif
#ifndef PROCESS_VM_WRITE
#define PROCESS_VM_WRITE 0x0020
#endif
#ifndef PROCESS_SUSPEND_RESUME
#define PROCESS_SUSPEND_RESUME 0x0800
#endif
#ifndef PROCESS_QUERY_LIMITED_INFORMATION
#define PROCESS_QUERY_LIMITED_INFORMATION 0x1000
#endif
#ifndef PROCESS_QUERY_INFORMATION
#define PROCESS_QUERY_INFORMATION 0x0400
#endif
#ifndef THREAD_TERMINATE
#define THREAD_TERMINATE 0x0001
#endif
#ifndef THREAD_SUSPEND_RESUME
#define THREAD_SUSPEND_RESUME 0x0002
#endif
#ifndef THREAD_SET_CONTEXT
#define THREAD_SET_CONTEXT 0x0010
#endif
#ifndef THREAD_QUERY_LIMITED_INFORMATION
#define THREAD_QUERY_LIMITED_INFORMATION 0x0800
#endif

// PsSuspendProcess/PsResumeProcess 在该 WDK 头里没有声明，但 19041+ 的
// ntoskrnl 始终导出；按内核原型直接声明，避免为稳定导出维护运行期解析。
NTKERNELAPI NTSTATUS PsSuspendProcess(_In_ PEPROCESS Process);
NTKERNELAPI NTSTATUS PsResumeProcess(_In_ PEPROCESS Process);

// 未导出例程原型：这些函数在 WDK 头里没有声明，统一按内核真实调用约定自己声明，
// 使用前一律判空，拿不到时线程路径直接失败，绝不空指针调用。
typedef NTSTATUS(NTAPI* JIYU_PSP_TERMINATE_THREAD)(_In_ PETHREAD Thread,
                                                   _In_ NTSTATUS ExitStatus,
                                                   _In_ BOOLEAN DirectTerminate);

// 由 UnExp.c 在驱动加载时填充，未解析到时保持 NULL。
extern JIYU_PSP_TERMINATE_THREAD g_JiyuGuardTerminateThread;

// Driver.c
