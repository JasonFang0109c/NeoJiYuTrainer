// 32 位注入器：由 x64 宿主启动，在与学生端相同的位数下执行 LoadLibraryW。
//
// 上游由对应位数的宿主注入；本项目的宿主是 x64，无法把 32 位
// GuardX86.dll 的 LoadLibraryW 地址直接用于 32 位目标，所以把这一步交给
// 这个短命的 32 位进程。用法：NeoJiYuTrainerInject32.exe <pid> <dll>。
#include <windows.h>

#include <cstdlib>
#include <cwchar>

namespace
{
    int Inject(DWORD pid, const wchar_t* dll_path)
    {
        HANDLE process = OpenProcess(PROCESS_CREATE_THREAD | PROCESS_VM_OPERATION |
                                         PROCESS_VM_WRITE | PROCESS_VM_READ |
                                         PROCESS_QUERY_INFORMATION,
                                     FALSE, pid);
        if (process == nullptr)
        {
            return 10;
        }
        const SIZE_T bytes = (wcslen(dll_path) + 1) * sizeof(wchar_t);
        void* remote = VirtualAllocEx(process, nullptr, bytes, MEM_COMMIT | MEM_RESERVE,
                                      PAGE_READWRITE);
        if (remote == nullptr)
        {
            const DWORD error = GetLastError();
            CloseHandle(process);
            return static_cast<int>(200 + (error & 0x7F));
        }
        BOOL written =
            WriteProcessMemory(process, remote, dll_path, bytes, nullptr);
        if (!written)
        {
            VirtualFreeEx(process, remote, 0, MEM_RELEASE);
            CloseHandle(process);
            return 12;
        }
        auto load = reinterpret_cast<LPTHREAD_START_ROUTINE>(
            GetProcAddress(GetModuleHandleW(L"kernel32.dll"), "LoadLibraryW"));
        HANDLE thread = load == nullptr
                            ? nullptr
                            : CreateRemoteThread(process, nullptr, 0, load, remote, 0,
                                                 nullptr);
        if (thread == nullptr)
        {
            const DWORD error = GetLastError();
            VirtualFreeEx(process, remote, 0, MEM_RELEASE);
            CloseHandle(process);
            return static_cast<int>(300 + (error & 0x7F));
        }
        DWORD exit_code = 0;
        const DWORD waited = WaitForSingleObject(thread, 15000);
        if (waited == WAIT_OBJECT_0)
        {
            GetExitCodeThread(thread, &exit_code);
        }
        CloseHandle(thread);
        VirtualFreeEx(process, remote, 0, MEM_RELEASE);
        CloseHandle(process);
        if (waited != WAIT_OBJECT_0)
        {
            return 15;
        }
        return exit_code != 0 ? 0 : 17;
    }
} // namespace

int wmain(int argc, wchar_t** argv)
{
    if (argc != 3)
    {
        return 2;
    }
    wchar_t* end = nullptr;
    const unsigned long pid = wcstoul(argv[1], &end, 10);
    if (end == argv[1] || pid == 0)
    {
        return 2;
    }
    return Inject(static_cast<DWORD>(pid), argv[2]);
}
