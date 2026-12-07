// JiyuGuard 可选内核驱动：设备与 IOCTL 分发、内核强杀、卸载清理。
//
// 仅作为本地/隔离环境中的可选组件构建，不随主程序自动加载。
// 设备名 \Device\JiyuGuard、符号链接 \??\JiyuGuard 与 5 个 IOCTL 功能码由用户态
// 与已签名产物依赖，保持与旧实现完全一致。
//
// 另外照上游 NeoJiYuTrainerDriver 补齐了 0x89F–0x989E 一组兼容功能码。
#include "Driver.h"
#include "IoStructs.h"
#include "Monitor.h"
#include "Protect.h"
#include "UnExp.h"

// CTL_INITPARAM 记录的宿主机信息。本项目只支持 Win10/11，上游用来切
// XP ShadowSSDT Hook 的版本标志不再使用，也不再保存。

// METHOD_BUFFERED 的 SystemBuffer 由 IO 管理器分配，不保证 8 字节对齐：
// 写回 NTSTATUS / 句柄时用 RtlCopyMemory，避免未对齐访问；固定布局、
// 只含 4 字节字段的请求结构按普通指针读取。
static VOID JiyuGuardReadPointer(_In_ PVOID Buffer, _Out_ PULONG_PTR Value)
{
    RtlCopyMemory(Value, Buffer, sizeof(*Value));
}

static VOID JiyuGuardWriteStatus(_In_ PVOID Buffer, _In_ NTSTATUS Value)
{
    RtlCopyMemory(Buffer, &Value, sizeof(Value));
}

static VOID JiyuGuardWriteHandle(_In_ PVOID Buffer, _In_ HANDLE Value)
{
    RtlCopyMemory(Buffer, &Value, sizeof(Value));
}

static NTSTATUS JiyuGuardOpenObjectHandle(_In_ PVOID Object,
                                          _In_ POBJECT_TYPE ObjectType,
                                          _In_ ACCESS_MASK DesiredAccess,
                                          _Out_ PHANDLE Handle)
{
    return ObOpenObjectByPointer(Object, 0, NULL, DesiredAccess, ObjectType, UserMode,
                                 Handle);
}

// CTL_OPEN_PROCESS 与 CTL_OPEN_THREAD 共用：按进程/线程号查对象再开句柄。
static NTSTATUS JiyuGuardOpenById(_In_ ULONG_PTR Id, _In_ BOOLEAN Thread,
                                  _In_ ACCESS_MASK DesiredAccess, _Out_ PHANDLE Handle)
{
    NTSTATUS status;

    if (Id == 0 || Id > (ULONG_PTR)MAXULONG)
    {
        return STATUS_INVALID_PARAMETER;
    }
    if (Thread)
    {
        PETHREAD thread = NULL;
        status = PsLookupThreadByThreadId(ULongToHandle((ULONG)Id), &thread);
        if (NT_SUCCESS(status))
        {
            status =
                JiyuGuardOpenObjectHandle(thread, *PsThreadType, DesiredAccess, Handle);
            ObDereferenceObject(thread);
        }
        return status;
    }
    PEPROCESS process = NULL;
    status = PsLookupProcessByProcessId(ULongToHandle((ULONG)Id), &process);
    if (NT_SUCCESS(status))
    {
        status =
            JiyuGuardOpenObjectHandle(process, *PsProcessType, DesiredAccess, Handle);
        ObDereferenceObject(process);
    }
    return status;
}

// CTL_SUSPEND_PROCESS 与 CTL_RESUME_PROCESS 共用；例程指针由调用方传入。
static NTSTATUS JiyuGuardSuspendResumeById(_In_ ULONG_PTR ProcessId,
                                           _In_ JIYU_PS_SUSPEND_PROCESS Routine)
{
    PEPROCESS process = NULL;
    NTSTATUS status;

    if (ProcessId == 0 || ProcessId > (ULONG_PTR)MAXULONG)
        return STATUS_INVALID_PARAMETER;
    if (Routine == NULL)
        return STATUS_NOT_SUPPORTED;
    status = PsLookupProcessByProcessId(ULongToHandle((ULONG)ProcessId), &process);
    if (NT_SUCCESS(status))
    {
        status = Routine(process);
        ObDereferenceObject(process);
    }
    return status;
}

// CTL_KILL_THREAD 与 CTL_TREMINATE_THREAD 共用。
static NTSTATUS JiyuGuardKillThreadById(_In_ ULONG_PTR ThreadId)
{
    PETHREAD thread = NULL;
    NTSTATUS status;

    if (ThreadId == 0 || ThreadId > (ULONG_PTR)MAXULONG)
        return STATUS_INVALID_PARAMETER;
    if (g_JiyuGuardTerminateThread == NULL)
        return STATUS_NOT_SUPPORTED;
    status = PsLookupThreadByThreadId(ULongToHandle((ULONG)ThreadId), &thread);
    if (NT_SUCCESS(status))
    {
        status = g_JiyuGuardTerminateThread(thread, 0, TRUE);
        ObDereferenceObject(thread);
    }
    return status;
}

// 主路径：按指针开 PROCESS_ALL_ACCESS 句柄再 ZwTerminateProcess；
// 受保护进程拿不到 PROCESS_TERMINATE，ObOpenObjectByPointer 或
// ZwTerminateProcess 会回 STATUS_ACCESS_DENIED，此时退回逐线程强杀。
// CTL_KILL_PROCESS 与 CTL_TREMINATE_PROCESS 共用这条路径。
static NTSTATUS JiyuGuardKillProcessByHandle(_In_ ULONG_PTR ProcessId)
{
    PEPROCESS process = NULL;
    HANDLE handle = NULL;
    NTSTATUS status;

    if (ProcessId == 0 || ProcessId > (ULONG_PTR)MAXULONG)
    {
        return STATUS_INVALID_PARAMETER;
    }

    status = PsLookupProcessByProcessId(ULongToHandle((ULONG)ProcessId), &process);
    if (!NT_SUCCESS(status))
    {
        return status;
    }

    status =
        JiyuGuardOpenObjectHandle(process, *PsProcessType, PROCESS_ALL_ACCESS, &handle);
    if (NT_SUCCESS(status))
    {
        status = ZwTerminateProcess(handle, STATUS_SUCCESS);
        ZwClose(handle);
    }
    if (status == STATUS_ACCESS_DENIED)
    {
        ULONG terminated = 0;
        status = JiyuGuardTerminateProcessThreads(process, 0, &terminated);
        if (NT_SUCCESS(status) && terminated > 0)
        {
            status = STATUS_SUCCESS;
        }
    }
    ObDereferenceObject(process);
    return status;
}

// 只按线程级强杀，不走进程句柄；破坏性的 ZeroKill 单独走 0x903。
static NTSTATUS JiyuGuardKillProcessByThreads(_In_ ULONG_PTR ProcessId)
{
    PEPROCESS process = NULL;
    NTSTATUS status;
    ULONG terminated = 0;

    if (ProcessId == 0)
    {
        return STATUS_INVALID_PARAMETER;
    }

    // 进程 ID 超出句柄可表示范围时 PsLookupProcessByProcessId 会直接失败，
    // 这里先挡掉截断，避免把截断后的 ID 当成真实进程。
    if (ProcessId > (ULONG_PTR)MAXULONG)
    {
        return STATUS_INVALID_PARAMETER;
    }

    status = PsLookupProcessByProcessId(ULongToHandle((ULONG)ProcessId), &process);
    if (!NT_SUCCESS(status))
    {
        return status;
    }

    status = JiyuGuardTerminateProcessThreads(process, 0, &terminated);
    ObDereferenceObject(process);
    return status;
}

// 上游 ZeroKill：把目标进程的用户地址空间逐页写 0xCC，再按句柄/线程终止。
// 保留上游的破坏性语义，但先用 ProbeForWrite + SEH 跳过不可写页，避免
// 上游因未捕获异常直接蓝屏。
static NTSTATUS JiyuGuardZeroKill(_In_ ULONG_PTR ProcessId)
{
    PEPROCESS process = NULL;
    KAPC_STATE apc;
    NTSTATUS status;
    ULONG_PTR address;
    BOOLEAN attached = FALSE;

    if (ProcessId == 0 || ProcessId > (ULONG_PTR)MAXULONG)
    {
        return STATUS_INVALID_PARAMETER;
    }
    status = PsLookupProcessByProcessId(ULongToHandle((ULONG)ProcessId), &process);
    if (!NT_SUCCESS(status))
    {
        return status;
    }

    KeStackAttachProcess(process, &apc);
    attached = TRUE;
    for (address = 0; address < 0x80000000ULL; address += PAGE_SIZE)
    {
        if (!MmIsAddressValid((PVOID)address))
        {
            if (address > 0x1000000ULL)
            {
                break;
            }
            continue;
        }
        __try
        {
            ProbeForWrite((PVOID)address, PAGE_SIZE, 1);
            RtlFillMemory((PVOID)address, PAGE_SIZE, 0xCC);
        }
        __except (EXCEPTION_EXECUTE_HANDLER)
        {
            // 只读页、守卫页与已换出的页跳过，继续处理后面的地址。
        }
    }
    if (attached)
    {
        KeUnstackDetachProcess(&apc);
    }
    ObDereferenceObject(process);

    status = JiyuGuardKillProcessByThreads(ProcessId);
    if (!NT_SUCCESS(status))
    {
        status = JiyuGuardKillProcessByHandle(ProcessId);
    }
    return status;
}

// 内核强杀：先走未导出例程逐线程终止，失败再回退 ZwTerminateProcess。
static NTSTATUS JiyuGuardKillProcess(_In_ ULONG ProcessId, _In_ ULONG ExitCode)
{
    PEPROCESS process = NULL;
    NTSTATUS status;
    ULONG terminated = 0;
    HANDLE handle = NULL;
    CLIENT_ID client_id;
    OBJECT_ATTRIBUTES attributes;

    if (ProcessId == 0)
    {
        return STATUS_INVALID_PARAMETER;
    }

    status = PsLookupProcessByProcessId(ULongToHandle((ULONG)ProcessId), &process);
    if (!NT_SUCCESS(status))
    {
        return status;
    }

    // 首选：拿到 ETHREAD 后用未导出函数终止，能越过普通句柄拿不到
    // PROCESS_TERMINATE 的受保护进程。
    status = JiyuGuardTerminateProcessThreads(process, ExitCode, &terminated);
    ObDereferenceObject(process);
    if (NT_SUCCESS(status) && terminated > 0)
    {
        return STATUS_SUCCESS;
    }

    // 回退：按句柄终止，走的是系统正常路径。
    client_id.UniqueProcess = ULongToHandle(ProcessId);
    client_id.UniqueThread = NULL;
    InitializeObjectAttributes(&attributes, NULL,
                               OBJ_CASE_INSENSITIVE | OBJ_KERNEL_HANDLE, NULL, NULL);
    status = ZwOpenProcess(&handle, PROCESS_TERMINATE, &attributes, &client_id);
    if (!NT_SUCCESS(status))
    {
        DbgPrint("JiyuGuard: ZwOpenProcess(%u) failed 0x%08X\n", ProcessId, status);
        return status;
    }
    status = ZwTerminateProcess(handle, (NTSTATUS)ExitCode);
    ZwClose(handle);
    return status;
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

    switch (code)
    {
    case IOCTL_JIYU_GUARD_PROTECT:
        if (input_length < sizeof(ULONG))
        {
            status = STATUS_BUFFER_TOO_SMALL;
            break;
        }
        if (!JiyuGuardProtectAdd(*(ULONG*)buffer))
        {
            status = STATUS_INSUFFICIENT_RESOURCES;
        }
        break;
    case IOCTL_JIYU_GUARD_UNPROTECT:
        if (input_length < sizeof(ULONG))
        {
            status = STATUS_BUFFER_TOO_SMALL;
            break;
        }
        if (!JiyuGuardProtectRemove(*(ULONG*)buffer))
        {
            status = STATUS_NOT_FOUND;
        }
        break;
    case IOCTL_JIYU_GUARD_KILL:
        if (input_length < sizeof(JIYU_GUARD_KILL_REQUEST))
        {
            status = STATUS_BUFFER_TOO_SMALL;
            break;
        }
        {
            JIYU_GUARD_KILL_REQUEST* request = (JIYU_GUARD_KILL_REQUEST*)buffer;
            status = JiyuGuardKillProcess(request->process_id, request->exit_code);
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
            driver_status->reserved = 0;
            bytes = sizeof(JIYU_GUARD_STATUS);
        }
        break;
    case IOCTL_JIYU_GUARD_CLEAR:
        JiyuGuardProtectClear();
        break;

    // ---------------------------------------------------------------
    // 以下分支对应上游 NeoJiYuTrainerDriver/Driver.c 的 IOControlDispatch，
    // 功能码与语义照上游，关机/重启两条不实现。
    // ---------------------------------------------------------------
    case CTL_INITPARAM:
        // 上游 Driver.c:148-157：记录宿主机信息，然后解析未导出例程。
        // 上游在这里还会按 IsWinXP 切 XP 的 ShadowSSDT Hook；本项目没有该路径，
        // IsWinXP 只记录不使用。
        if (input_length < sizeof(JDRV_INITPARAM))
        {
            status = STATUS_BUFFER_TOO_SMALL;
            break;
        }
        {
            JDRV_INITPARAM param;

            // SystemBuffer 不保证对齐，先拷到栈上再读字段。
            RtlCopyMemory(&param, buffer, sizeof(param));
            DbgPrint("JiyuGuard: InitParam IsWin7 %u, IsWinXP %u, version %u\n",
                     (ULONG)param.IsWin7, (ULONG)param.IsWinXP, param.systemVersion);
        }
        JiyuGuardResolveUnexported();
        status = STATUS_SUCCESS;
        break;

    case CTL_INITSELFPROTECT:
        // 上游 Driver.c:168-178：把当前调用方自己的 pid 加进保护表。
        // 保护回调没注册成功（无有效签名时必然如此）就明确回失败，
        // 不假装保护已生效。
        if (input_length < sizeof(ULONG_PTR))
        {
            status = STATUS_BUFFER_TOO_SMALL;
            break;
        }
        if (!JiyuGuardCallbackActive())
        {
            status = STATUS_UNSUCCESSFUL;
            break;
        }
        {
            ULONG_PTR pid = 0;
            JiyuGuardReadPointer(buffer, &pid);
            if (pid == 0 || pid > (ULONG_PTR)MAXULONG ||
                !JiyuGuardProtectAdd((ULONG)pid))
            {
                status = STATUS_UNSUCCESSFUL;
            }
        }
        break;

    case CTL_OPEN_PROCESS:
    case CTL_OPEN_THREAD:
        // 上游 Driver.c:179-213：查进程/线程对象后按指针开 PROCESS/THREAD
        // 全部权限句柄；两个控制码只有对象类型和权限不同。
        if (input_length < sizeof(ULONG_PTR) || output_length < sizeof(HANDLE))
        {
            status = STATUS_BUFFER_TOO_SMALL;
            break;
        }
        {
            ULONG_PTR id = 0;
            HANDLE handle = NULL;
            const BOOLEAN isThread = (code == CTL_OPEN_THREAD);

            JiyuGuardReadPointer(buffer, &id);
            status = JiyuGuardOpenById(
                id, isThread, isThread ? THREAD_ALL_ACCESS : PROCESS_ALL_ACCESS,
                &handle);
            if (NT_SUCCESS(status))
            {
                JiyuGuardWriteHandle(buffer, handle);
                bytes = sizeof(HANDLE);
            }
        }
        break;

    case CTL_KILL_PROCESS:
    case CTL_TREMINATE_PROCESS:
        // 上游 Driver.c:214-235：先按句柄终止，被拒（受保护进程拿不到
        // PROCESS_TERMINATE 时 ObOpenObjectByPointer 或 ZwTerminateProcess
        // 会回 ACCESS_DENIED）再退回逐线程强杀。0x906 在上游没有独立实现，
        // 语义等同 0x900，这里共用同一段。
        if (input_length < sizeof(ULONG_PTR) || output_length < sizeof(NTSTATUS))
        {
            status = STATUS_BUFFER_TOO_SMALL;
            break;
        }
        {
            ULONG_PTR pid = 0;

            JiyuGuardReadPointer(buffer, &pid);
            // 上游在这里无条件把 Status 改成 STATUS_SUCCESS，会把失败也报成成功；
            // 这里如实回写真实结果，用户态才能分辨到底有没有杀掉。
            status = JiyuGuardKillProcessByHandle(pid);
            JiyuGuardWriteStatus(buffer, status);
            bytes = sizeof(NTSTATUS);
        }
        break;

    case CTL_KILL_PROCESS_SPARE_NO_EFFORT:
        // 上游同名码走 ZeroKill：逐页写 0xCC 后再终止。Python 的常规
        // 强杀走自有 0x802 KILL（线程优先），不会误触这条破坏性路径。
        if (input_length < sizeof(ULONG_PTR))
        {
            status = STATUS_BUFFER_TOO_SMALL;
            break;
        }
        {
            ULONG_PTR pid = 0;
            JiyuGuardReadPointer(buffer, &pid);
            status = JiyuGuardZeroKill(pid);
        }
        break;

    case CTL_KILL_THREAD:
    case CTL_TREMINATE_THREAD:
        // 上游 Driver.c:241-254：拿不到 PspTerminateThreadByPointer 就回
        // STATUS_NOT_SUPPORTED，绝不退化成猜地址。0x907 与 0x902 语义相同。
        if (input_length < sizeof(ULONG_PTR))
        {
            status = STATUS_BUFFER_TOO_SMALL;
            break;
        }
        {
            ULONG_PTR tid = 0;
            JiyuGuardReadPointer(buffer, &tid);
            status = JiyuGuardKillThreadById(tid);
        }
        break;

    case CTL_SUSPEND_PROCESS:
    case CTL_RESUME_PROCESS:
        // 上游 Driver.c:255-280：结果原样回写；两个控制码只差挂起/恢复例程。
        if (input_length < sizeof(ULONG_PTR) || output_length < sizeof(NTSTATUS))
        {
            status = STATUS_BUFFER_TOO_SMALL;
            break;
        }
        {
            ULONG_PTR pid = 0;
            JiyuGuardReadPointer(buffer, &pid);
            status = JiyuGuardSuspendResumeById(pid, code == CTL_SUSPEND_PROCESS
                                                         ? g_JiyuGuardSuspendProcess
                                                         : g_JiyuGuardResumeProcess);
            JiyuGuardWriteStatus(buffer, status);
            bytes = sizeof(NTSTATUS);
        }
        break;

    case CTL_CLIENT_QUIT:
        // 上游 Driver.c:158-162：调用方退出时把自己从保护表摘掉，
        // 免掉进程已经退出、表里还留着 PID 的情况。
        JiyuGuardProtectRemove((ULONG)(ULONG_PTR)PsGetCurrentProcessId());
        status = STATUS_SUCCESS;
        break;

    case CTL_UNINIT:
        // 上游 Driver.c:163-167 这里解 ShadowSSDT Hook；本项目没有 Hook，
        // 等价语义是清空保护表，与 IOCTL_JIYU_GUARD_CLEAR 一致。
        JiyuGuardProtectClear();
        status = STATUS_SUCCESS;
        break;

    default:
        status = STATUS_INVALID_DEVICE_REQUEST;
        break;
    }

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

    // 解析未导出例程：拿不到只记录，强杀自动走 ZwTerminateProcess 回退。
    JiyuGuardResolveUnexported();

    RtlInitUnicodeString(&device_name, JIYU_GUARD_DEVICE_NAME);
    // 只允许 SYSTEM 与 Administrators 打开设备：本项目 IOCTL 包含强杀/
    // ZeroKill，FILE_ANY_ACCESS 不能配合默认 DACL 暴露给普通进程。
    RtlInitUnicodeString(&sddl, L"D:P(A;;GA;;;SY)(A;;GA;;;BA)");
    status = IoCreateDeviceSecure(DriverObject, 0, &device_name, FILE_DEVICE_UNKNOWN,
                                  FILE_DEVICE_SECURE_OPEN, FALSE, &sddl, NULL,
                                  &device_object);
    if (!NT_SUCCESS(status))
    {
        DbgPrint("JiyuGuard: IoCreateDeviceSecure failed 0x%08X\n", status);
        return status;
    }

    RtlInitUnicodeString(&symlink, JIYU_GUARD_SYMLINK_NAME);
    status = IoCreateSymbolicLink(&symlink, &device_name);
    if (!NT_SUCCESS(status))
    {
        DbgPrint("JiyuGuard: IoCreateSymbolicLink failed 0x%08X\n", status);
        IoDeleteDevice(device_object);
        return status;
    }

    DriverObject->MajorFunction[IRP_MJ_CREATE] = JiyuGuardCreateClose;
    DriverObject->MajorFunction[IRP_MJ_CLOSE] = JiyuGuardCreateClose;
    DriverObject->MajorFunction[IRP_MJ_DEVICE_CONTROL] = JiyuGuardDeviceControl;
    DriverObject->DriverUnload = JiyuGuardUnload;

    status = JiyuGuardProtectInit();
    if (!NT_SUCCESS(status))
    {
        IoDeleteSymbolicLink(&symlink);
        IoDeleteDevice(device_object);
        return status;
    }

    // 进程退出回调需要 /integritycheck 与有效签名，拿不到只记录，
    // 保护表仍有清理接口，功能不受影响。
    JiyuGuardMonitorInit();

    return STATUS_SUCCESS;
}