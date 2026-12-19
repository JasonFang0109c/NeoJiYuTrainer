// SPDX-License-Identifier: MIT
// JiyuGuard 可选内核驱动：设备与 IOCTL 分发、内核强杀、卸载清理。
//
// 由用户态 DriverLoader 按高级配置安装为内核服务。设备名 \Device\JiyuGuard、
// 符号链接 \??\JiyuGuard 与 5 个 IOCTL 功能码由用户态与已签名产物依赖，
// 名称与数值都不能改。
#include "Driver.h"
#include "Monitor.h"
#include "Protect.h"
#include "UnExp.h"

// 该 WDK 头没有声明 ZwQueryInformationProcess，但 ntoskrnl 始终导出；这里
// 只用它查询 ProcessBreakOnTermination，按标准内核原型自行声明。
NTKERNELAPI NTSTATUS ZwQueryInformationProcess(
    _In_ HANDLE ProcessHandle, _In_ PROCESSINFOCLASS ProcessInformationClass,
    _Out_ PVOID ProcessInformation, _In_ ULONG ProcessInformationLength,
    _Out_opt_ PULONG ReturnLength);

// 关键进程（csrss/wininit/services 等）被结束时内核会直接 bugcheck；
// 强杀前用 ProcessBreakOnTermination 查询并拒绝。查询被拒绝时按关键处理
// （保守失败关闭），其它查询失败按非关键处理，保持强杀可用性。
static BOOLEAN JiyuGuardIsCriticalProcess(_In_ PEPROCESS Process)
{
    HANDLE handle = NULL;
    ULONG critical = 0;
    NTSTATUS status;

    status = ObOpenObjectByPointer(Process, OBJ_KERNEL_HANDLE, NULL,
                                   PROCESS_QUERY_LIMITED_INFORMATION, *PsProcessType,
                                   KernelMode, &handle);
    if (!NT_SUCCESS(status))
    {
        // 无法确认是否关键进程时按关键处理，宁可拒绝也不冒蓝屏风险。
        JIYU_LOG_WARN("critical query open failed 0x%08X\n", status);
        return TRUE;
    }
    status = ZwQueryInformationProcess(handle, ProcessBreakOnTermination, &critical,
                                       sizeof(critical), NULL);
    ZwClose(handle);
    if (!NT_SUCCESS(status))
    {
        JIYU_LOG_WARN("critical query failed 0x%08X\n", status);
        return TRUE;
    }
    return critical != 0;
}

// 句柄优先：与上游一致，先把目标进程当普通进程结束。只请求
// PROCESS_TERMINATE，避免无关的读/写权限被拒就把请求推入线程回退路径。
// 对受保护进程，Ob 回调只清除 DesiredAccess 的结束权限位并返回
// OB_PREOP_SUCCESS，随后的 ZwTerminateProcess 会得到 STATUS_ACCESS_DENIED。
static NTSTATUS JiyuGuardKillProcessByHandle(_In_ PEPROCESS Process,
                                             _In_ ULONG ExitCode)
{
    HANDLE handle = NULL;
    NTSTATUS status;

    status = ObOpenObjectByPointer(Process, 0, NULL, PROCESS_TERMINATE, *PsProcessType,
                                   UserMode, &handle);
    if (!NT_SUCCESS(status))
    {
        return status;
    }
    status = ZwTerminateProcess(handle, (NTSTATUS)ExitCode);
    ZwClose(handle);
    return status;
}

// 内核强杀：先走进程句柄，被拒绝后再逐线程终止。
//   - CreateTime 必须与当前 PID 持有者的创建时间一致，防 PID 复用误杀；
//   - 受保护进程只允许它自己结束自己，防止同一设备绕过自保护；
//   - 关键系统进程直接拒绝，避免 CRITICAL_PROCESS_DIED 蓝屏。
static NTSTATUS JiyuGuardKillProcess(_In_ ULONG ProcessId, _In_ ULONG ExitCode,
                                     _In_ ULONGLONG CreateTime)
{
    PEPROCESS process = NULL;
    NTSTATUS status;

    if (ProcessId == 0)
    {
        JIYU_LOG_WARN("kill rejected: pid=0\n");
        return STATUS_INVALID_PARAMETER;
    }
    // System 进程（PID 4）只允许内核自己操作，用户请求一律拒绝；
    // 线程辅助函数里还有一道防御性检查。
    if (ProcessId == JIYU_GUARD_SYSTEM_PROCESS_ID)
    {
        JIYU_LOG_WARN("kill rejected: system pid=%u\n", ProcessId);
        return STATUS_ACCESS_DENIED;
    }

    status = PsLookupProcessByProcessId(ULongToHandle(ProcessId), &process);
    if (!NT_SUCCESS(status))
    {
        JIYU_LOG_WARN("kill lookup failed: pid=%u status=0x%08X\n", ProcessId, status);
        return status;
    }

    if (CreateTime == 0 ||
        (ULONGLONG)PsGetProcessCreateTimeQuadPart(process) != CreateTime)
    {
        JIYU_LOG_WARN("kill create time invalid: pid=%u expected=%llu actual=%llu\n",
                      ProcessId, CreateTime,
                      (unsigned long long)PsGetProcessCreateTimeQuadPart(process));
        ObDereferenceObject(process);
        return STATUS_INVALID_PARAMETER;
    }
    if (JiyuGuardIsProtected(process) &&
        HandleToULong(PsGetCurrentProcessId()) != ProcessId)
    {
        JIYU_LOG_WARN("kill rejected: protected pid=%u\n", ProcessId);
        ObDereferenceObject(process);
        return STATUS_ACCESS_DENIED;
    }
    if (JiyuGuardIsCriticalProcess(process))
    {
        JIYU_LOG_WARN("refusing to kill critical process %u\n", ProcessId);
        ObDereferenceObject(process);
        return STATUS_ACCESS_DENIED;
    }

    status = JiyuGuardKillProcessByHandle(process, ExitCode);
    const NTSTATUS handle_status = status;
    if (status == STATUS_ACCESS_DENIED)
    {
        JIYU_LOG_WARN("handle kill denied, fallback threads: pid=%u\n", ProcessId);
        status = JiyuGuardTerminateProcessThreads(process, ExitCode);
    }
    if (!NT_SUCCESS(status))
    {
        JIYU_LOG_WARN("kill failed: pid=%u status=0x%08X\n", ProcessId, status);
    }
    else
    {
        JIYU_LOG_INFO("kill requested: pid=%u handle_status=0x%08X\n", ProcessId,
                      handle_status);
    }
    ObDereferenceObject(process);
    return status;
}

static NTSTATUS JiyuGuardHandleSelfProtection(_In_ PVOID buffer, _In_ ULONG inputLength,
                                              _In_ BOOLEAN protect)
{
    ULONG process_id;
    if (inputLength < sizeof(ULONG))
    {
        return STATUS_BUFFER_TOO_SMALL;
    }
    process_id = *(ULONG*)buffer;
    if (process_id == 0)
    {
        return STATUS_INVALID_PARAMETER;
    }
    // 保护表只允许登记调用者自己：避免同设备上的其它进程替别人
    // 加保护，也避免用 CLEAR/UNPROTECT 摘掉别人的保护。
    if (process_id != HandleToULong(PsGetCurrentProcessId()))
    {
        return STATUS_ACCESS_DENIED;
    }
    return protect ? JiyuGuardProtectAdd(process_id)
                   : JiyuGuardProtectRemove(process_id);
}

static NTSTATUS JiyuGuardDeviceControl(_In_ PDEVICE_OBJECT DeviceObject, _In_ PIRP Irp)
{
    PIO_STACK_LOCATION stack;
    ULONG code;
    ULONG input_length;
    ULONG output_length;
    PVOID buffer;
    NTSTATUS status = STATUS_SUCCESS;
    ULONG bytes = 0;

    UNREFERENCED_PARAMETER(DeviceObject);

    stack = IoGetCurrentIrpStackLocation(Irp);
    code = stack->Parameters.DeviceIoControl.IoControlCode;
    input_length = stack->Parameters.DeviceIoControl.InputBufferLength;
    output_length = stack->Parameters.DeviceIoControl.OutputBufferLength;
    buffer = Irp->AssociatedIrp.SystemBuffer;

    // METHOD_BUFFERED 在有输入/输出长度时由 I/O 管理器分配 SystemBuffer；
    // 这里仍显式判空，防止异常 IRP 让下面的解引用落到空指针。
    if ((input_length != 0 || output_length != 0) && buffer == NULL)
    {
        JIYU_LOG_WARN("ioctl buffer null: code=0x%08X in=%lu out=%lu\n", code,
                      input_length, output_length);
        status = STATUS_INVALID_PARAMETER;
        goto complete;
    }

    switch (code)
    {
    case IOCTL_JIYU_GUARD_PROTECT:
        status = JiyuGuardHandleSelfProtection(buffer, input_length, TRUE);
        break;
    case IOCTL_JIYU_GUARD_UNPROTECT:
        status = JiyuGuardHandleSelfProtection(buffer, input_length, FALSE);
        break;
    case IOCTL_JIYU_GUARD_KILL:
        if (input_length < sizeof(JIYU_GUARD_KILL_REQUEST))
        {
            status = STATUS_BUFFER_TOO_SMALL;
            break;
        }
        {
            JIYU_GUARD_KILL_REQUEST* request = (JIYU_GUARD_KILL_REQUEST*)buffer;
            status = JiyuGuardKillProcess(request->process_id, request->exit_code,
                                          request->create_time);
        }
        break;
    case IOCTL_JIYU_GUARD_STATUS:
        if (output_length < sizeof(JIYU_GUARD_STATUS))
        {
            status = STATUS_BUFFER_TOO_SMALL;
            break;
        }
        {
            JIYU_GUARD_STATUS* driver_status = (JIYU_GUARD_STATUS*)buffer;
            driver_status->version = JIYU_GUARD_DRIVER_VERSION;
            driver_status->protected_count = JiyuGuardProtectedCount();
            driver_status->callback_active = JiyuGuardCallbackActive() ? 1u : 0u;
            driver_status->flags =
                JiyuGuardMonitorActive() ? JIYU_GUARD_STATUS_MONITOR_ACTIVE : 0u;
            bytes = sizeof(JIYU_GUARD_STATUS);
        }
        break;
    case IOCTL_JIYU_GUARD_CLEAR:
        // 语义与上游 CLIENT_QUIT 对齐：只移除调用者自己的保护。
        status = JiyuGuardProtectRemove(HandleToULong(PsGetCurrentProcessId()));
        if (status == STATUS_NOT_FOUND)
        {
            status = STATUS_SUCCESS;
        }
        break;

    default:
        JIYU_LOG_WARN("unknown ioctl: code=0x%08X in=%lu out=%lu\n", code, input_length,
                      output_length);
        status = STATUS_INVALID_DEVICE_REQUEST;
        break;
    }

complete:
    Irp->IoStatus.Status = status;
    Irp->IoStatus.Information = bytes;
    IoCompleteRequest(Irp, IO_NO_INCREMENT);
    return status;
}

static NTSTATUS JiyuGuardCreateClose(_In_ PDEVICE_OBJECT DeviceObject, _In_ PIRP Irp)
{
    UNREFERENCED_PARAMETER(DeviceObject);

    Irp->IoStatus.Status = STATUS_SUCCESS;
    Irp->IoStatus.Information = 0;
    IoCompleteRequest(Irp, IO_NO_INCREMENT);
    return STATUS_SUCCESS;
}

static VOID JiyuGuardUnload(_In_ PDRIVER_OBJECT DriverObject)
{
    UNICODE_STRING symlink;
    PDEVICE_OBJECT device_object;
    PDEVICE_OBJECT next;

    // 先注销回调和删除设备，再卸载映像；线程强杀是同步调用，不排队任何
    // 指向驱动映像的回调。
    JiyuGuardMonitorUninit();
    JiyuGuardProtectUninit();

    RtlInitUnicodeString(&symlink, JIYU_GUARD_SYMLINK_NAME);
    IoDeleteSymbolicLink(&symlink);

    device_object = DriverObject->DeviceObject;
    while (device_object != NULL)
    {
        next = device_object->NextDevice;
        IoDeleteDevice(device_object);
        device_object = next;
    }
}

NTSTATUS
DriverEntry(_In_ PDRIVER_OBJECT DriverObject, _In_ PUNICODE_STRING RegistryPath)
{
    NTSTATUS status;
    PDEVICE_OBJECT device_object = NULL;
    UNICODE_STRING device_name;
    UNICODE_STRING symlink;
    UNICODE_STRING sddl;

    UNREFERENCED_PARAMETER(RegistryPath);

    // 解析未导出例程：拿不到只记录。强杀先走进程句柄，只有句柄被拒绝时
    // 才需要线程路径；线程例程不可用则直接返回句柄路径的状态。
    JiyuGuardResolveUnexported();

    // 先注册 Ob 回调再做设备可达：避免设备已经能打开、保护状态却还没初始化。
    status = JiyuGuardProtectInit();
    if (!NT_SUCCESS(status))
    {
        return status;
    }

    RtlInitUnicodeString(&device_name, JIYU_GUARD_DEVICE_NAME);
    // 只允许 SYSTEM 与 Administrators 打开设备：本项目 IOCTL 包含强杀，
    // FILE_ANY_ACCESS 不能配合默认 DACL 暴露给普通进程。
    RtlInitUnicodeString(&sddl, L"D:P(A;;GA;;;SY)(A;;GA;;;BA)");
    status = IoCreateDeviceSecure(DriverObject, 0, &device_name, FILE_DEVICE_UNKNOWN,
                                  FILE_DEVICE_SECURE_OPEN, FALSE, &sddl, NULL,
                                  &device_object);
    if (!NT_SUCCESS(status))
    {
        JIYU_LOG_ERROR("IoCreateDeviceSecure failed 0x%08X\n", status);
        JiyuGuardProtectUninit();
        return status;
    }

    RtlInitUnicodeString(&symlink, JIYU_GUARD_SYMLINK_NAME);
    status = IoCreateSymbolicLink(&symlink, &device_name);
    if (!NT_SUCCESS(status))
    {
        JIYU_LOG_ERROR("IoCreateSymbolicLink failed 0x%08X\n", status);
        IoDeleteDevice(device_object);
        JiyuGuardProtectUninit();
        return status;
    }

    DriverObject->MajorFunction[IRP_MJ_CREATE] = JiyuGuardCreateClose;
    DriverObject->MajorFunction[IRP_MJ_CLOSE] = JiyuGuardCreateClose;
    DriverObject->MajorFunction[IRP_MJ_DEVICE_CONTROL] = JiyuGuardDeviceControl;
    DriverObject->DriverUnload = JiyuGuardUnload;

    // 进程退出回调需要 /integritycheck 与有效签名，拿不到只记录；保护表
    // 按创建时间匹配，残留项不会再命中复用后的 PID。
    JiyuGuardMonitorInit();
    JIYU_LOG_INFO("driver loaded: callback=%u\n", JiyuGuardCallbackActive() ? 1u : 0u);

    return STATUS_SUCCESS;
}
