// JiyuGuard 可选内核驱动：设备与 IOCTL 分发、内核强杀、卸载清理。
//
// 由用户态 DriverLoader 按高级配置安装为内核服务。设备名 \Device\JiyuGuard、
// 符号链接 \??\JiyuGuard 与 5 个 IOCTL 功能码由用户态与已签名产物依赖，
// 名称与数值都不能改。
#include "Driver.h"
#include "Monitor.h"
#include "Protect.h"
#include "UnExp.h"

// 句柄优先：与上游一致，先按进程对象开 PROCESS_ALL_ACCESS 句柄再终止。
// 对受保护进程，Ob 回调或 ZwTerminateProcess 会返回 STATUS_ACCESS_DENIED，
// 由调用方退回逐线程强杀。
static NTSTATUS JiyuGuardKillProcessByHandle(_In_ PEPROCESS Process,
                                             _In_ ULONG ExitCode)
{
    HANDLE handle = NULL;
    NTSTATUS status;

    status = ObOpenObjectByPointer(Process, 0, NULL, PROCESS_ALL_ACCESS, *PsProcessType,
                                   UserMode, &handle);
    if (!NT_SUCCESS(status))
    {
        return status;
    }
    status = ZwTerminateProcess(handle, (NTSTATUS)ExitCode);
    ZwClose(handle);
    return status;
}

// 内核强杀：先走进程句柄，被拒绝后再逐线程终止；线程路径也失败时返回
// 线程路径的真实状态（例如未导出例程不可用），便于用户态区分失败原因。
static NTSTATUS JiyuGuardKillProcess(_In_ ULONG ProcessId, _In_ ULONG ExitCode)
{
    PEPROCESS process = NULL;
    NTSTATUS status;
    NTSTATUS handle_status;
    ULONG terminated = 0;

    if (ProcessId == 0)
    {
        return STATUS_INVALID_PARAMETER;
    }
    // System 进程（PID 4）只允许内核自己操作，用户请求一律拒绝；
    // 线程辅助函数里还有一道防御性检查。
    if (ProcessId == 4)
    {
        return STATUS_ACCESS_DENIED;
    }

    status = PsLookupProcessByProcessId(ULongToHandle(ProcessId), &process);
    if (!NT_SUCCESS(status))
    {
        return status;
    }

    handle_status = JiyuGuardKillProcessByHandle(process, ExitCode);
    if (handle_status == STATUS_ACCESS_DENIED)
    {
        status = JiyuGuardTerminateProcessThreads(process, ExitCode, &terminated);
        if (NT_SUCCESS(status) && terminated > 0)
        {
            handle_status = STATUS_SUCCESS;
        }
        else if (!NT_SUCCESS(status))
        {
            handle_status = status;
        }
    }
    ObDereferenceObject(process);
    return handle_status;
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

    // 解析未导出例程：拿不到只记录。强杀先走进程句柄，只有句柄被拒绝时
    // 才需要线程路径；线程例程不可用则直接返回句柄路径的状态。
    JiyuGuardResolveUnexported();

    RtlInitUnicodeString(&device_name, JIYU_GUARD_DEVICE_NAME);
    // 只允许 SYSTEM 与 Administrators 打开设备：本项目 IOCTL 包含强杀，
    // FILE_ANY_ACCESS 不能配合默认 DACL 暴露给普通进程。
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