#include "stdafx.h"
#include "nthlp.h"
#include "Logger.h"

#include <cstdlib>

extern LoggerInternal* currentLogger;

typedef NTSTATUS(NTAPI* NtCloseFun)(HANDLE);

static NtTerminateProcessFun NtTerminateProcess;
static NtOpenProcessFun NtOpenProcess;
static NtQueryInformationProcessFun NtQueryInformationProcess;
static NtCloseFun NtClose;

NtQuerySystemInformationFun NtQuerySystemInformation;

void MLoadNt()
{
    HMODULE hNtdll = GetModuleHandleW(L"ntdll.dll");
    if (hNtdll == nullptr)
    {
        if (currentLogger != nullptr)
            currentLogger->LogError(L"无法获取 ntdll.dll 模块句柄");
        return;
    }
    NtTerminateProcess =
        (NtTerminateProcessFun)GetProcAddress(hNtdll, "NtTerminateProcess");
    NtOpenProcess = (NtOpenProcessFun)GetProcAddress(hNtdll, "NtOpenProcess");
    NtQuerySystemInformation =
        (NtQuerySystemInformationFun)GetProcAddress(hNtdll, "NtQuerySystemInformation");
    NtQueryInformationProcess = (NtQueryInformationProcessFun)GetProcAddress(
        hNtdll, "NtQueryInformationProcess");
    NtClose = (NtCloseFun)GetProcAddress(hNtdll, "NtClose");
}

static NTSTATUS MQueryProcessVariableSize(_In_ HANDLE ProcessHandle,
                                          _In_ PROCESSINFOCLASS ProcessInformationClass,
                                          _Out_ PVOID* Buffer)
{
    if (Buffer == nullptr)
        return STATUS_INVALID_PARAMETER;
    *Buffer = nullptr;
    if (NtQueryInformationProcess == nullptr)
        return STATUS_UNSUCCESSFUL;

    ULONG returnLength = 0;
    NTSTATUS status = NtQueryInformationProcess(ProcessHandle, ProcessInformationClass,
                                                nullptr, 0, &returnLength);
    if (status != STATUS_BUFFER_OVERFLOW && status != STATUS_BUFFER_TOO_SMALL &&
        status != STATUS_INFO_LENGTH_MISMATCH)
        return status;
    if (returnLength == 0)
        return STATUS_UNSUCCESSFUL;

    PVOID buffer = malloc(returnLength);
    if (buffer == nullptr)
        return STATUS_UNSUCCESSFUL;
    ULONG length = returnLength;
    status = NtQueryInformationProcess(ProcessHandle, ProcessInformationClass, buffer,
                                       length, &returnLength);
    if (NT_SUCCESS(status))
        *Buffer = buffer;
    else
        free(buffer);
    return status;
}

static NTSTATUS MGetProcessImageFileNameWin32(HANDLE ProcessHandle,
                                              LPWSTR FileNameBuffer,
                                              ULONG FileNameBufferSize)
{
    if (FileNameBuffer == nullptr || FileNameBufferSize == 0)
        return STATUS_INVALID_PARAMETER;

    PUNICODE_STRING fileName = nullptr;
    NTSTATUS status = MQueryProcessVariableSize(
        ProcessHandle, ProcessImageFileNameWin32, reinterpret_cast<PVOID*>(&fileName));
    if (!NT_SUCCESS(status))
        return status;

    // 返回的 Buffer 不保证以 NUL 结尾，按 Length 复制并自行补结尾，
    // 避免 wcscpy_s 越界读或把后面的垃圾字节当成路径。
    ULONG chars = fileName->Length / sizeof(WCHAR);
    if (chars >= FileNameBufferSize)
        chars = FileNameBufferSize - 1;
    if (chars > 0 && fileName->Buffer != nullptr)
        wmemcpy(FileNameBuffer, fileName->Buffer, chars);
    else
        chars = 0;
    FileNameBuffer[chars] = L'\0';

    free(fileName);
    return STATUS_SUCCESS;
}

BOOL MGetProcessFullPathEx(HANDLE hProcess, LPWSTR outPath)
{
    if (hProcess == nullptr || outPath == nullptr)
        return FALSE;
    WCHAR szImagePath[MAX_PATH] = {};
    if (!NT_SUCCESS(MGetProcessImageFileNameWin32(hProcess, szImagePath, MAX_PATH)))
        return FALSE;
    wcscpy_s(outPath, MAX_PATH, szImagePath);
    return TRUE;
}

NTSTATUS MOpenProcessNt(DWORD dwId, PHANDLE pHandle)
{
    if (pHandle == nullptr)
        return STATUS_INVALID_PARAMETER;
    *pHandle = nullptr;
    if (NtOpenProcess == nullptr)
        return STATUS_UNSUCCESSFUL;
    if (dwId == 0 || dwId == 4)
        return STATUS_ACCESS_DENIED;

    OBJECT_ATTRIBUTES ObjectAttributes = {};
    ObjectAttributes.Length = sizeof(OBJECT_ATTRIBUTES);
    CLIENT_ID ClientId = {};
    ClientId.UniqueProcess = (HANDLE)(ULONG_PTR)dwId;

    HANDLE hProcess = nullptr;
    NTSTATUS status =
        NtOpenProcess(&hProcess, PROCESS_ALL_ACCESS, &ObjectAttributes, &ClientId);
    if (!NT_SUCCESS(status))
        return status;
    *pHandle = hProcess;
    return status;
}

NTSTATUS MTerminateProcessNt(DWORD dwId, HANDLE handle)
{
    if (NtTerminateProcess == nullptr)
        return STATUS_UNSUCCESSFUL;
    if (handle != nullptr)
    {
        NTSTATUS status = NtTerminateProcess(handle, 0);
        if (!NT_SUCCESS(status) && currentLogger != nullptr)
            currentLogger->LogError(L"TerminateProcess failed NTSTATUS : 0x%08X",
                                    status);
        return status;
    }
    if (dwId == 0 || dwId == 4)
        return STATUS_ACCESS_DENIED;
    HANDLE hProcess = nullptr;
    NTSTATUS status = MOpenProcessNt(dwId, &hProcess);
    if (!NT_SUCCESS(status))
        return status;
    status = NtTerminateProcess(hProcess, 0);
    if (hProcess != nullptr)
    {
        if (NtClose != nullptr)
            NtClose(hProcess);
        else
            CloseHandle(hProcess);
    }
    if (!NT_SUCCESS(status) && currentLogger != nullptr)
        currentLogger->LogError(
            L"TerminateProcess failed : (PID : %d) NTSTATUS : 0x%08X", dwId, status);
    return status;
}
