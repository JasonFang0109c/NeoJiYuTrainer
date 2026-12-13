// 32 位注入器：由 x64 宿主启动，在与学生端相同的位数下执行 LoadLibraryW
// 或 FreeLibrary。
//
// 上游由对应位数的宿主注入与卸载；本项目的宿主是 x64，无法把 32 位
// GuardX86.dll 的 LoadLibraryW / FreeLibrary 地址直接用于 32 位目标，所以
// 把这两步交给这个短命的 32 位进程。
// 用法：NeoJiYuTrainerInject32.exe <pid> <dll>
//       NeoJiYuTrainerInject32.exe --unload <pid> <模块名>
#include <windows.h>
#include <tlhelp32.h>

#include <cstdlib>
#include <cstring>
#include <cwchar>
#include <string>
#include <vector>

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
        BOOL written = WriteProcessMemory(process, remote, dll_path, bytes, nullptr);
        if (!written)
        {
            VirtualFreeEx(process, remote, 0, MEM_RELEASE);
            CloseHandle(process);
            return 12;
        }
        auto load = reinterpret_cast<LPTHREAD_START_ROUTINE>(
            GetProcAddress(GetModuleHandleW(L"kernel32.dll"), "LoadLibraryW"));
        HANDLE thread = load == nullptr ? nullptr
                                        : CreateRemoteThread(process, nullptr, 0, load,
                                                             remote, 0, nullptr);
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
            // 只有线程确认结束才释放路径缓冲区；超时说明 LoadLibraryW
            // 可能仍在读它，释放会变成 use-after-free。这块内存随目标
            // 进程退出回收。
            VirtualFreeEx(process, remote, 0, MEM_RELEASE);
        }
        CloseHandle(thread);
        CloseHandle(process);
        if (waited != WAIT_OBJECT_0)
        {
            return 15;
        }
        return exit_code != 0 ? 0 : 17;
    }

    DWORD_PTR FindModuleBase(DWORD pid, const wchar_t* module_name)
    {
        // 32 位进程的工具快照能直接给出目标里 32 位模块的基址，不必再到
        // 目标进程里远程调用 GetModuleHandleW。
        HANDLE snapshot =
            CreateToolhelp32Snapshot(TH32CS_SNAPMODULE | TH32CS_SNAPMODULE32, pid);
        if (snapshot == INVALID_HANDLE_VALUE)
        {
            return 0;
        }
        MODULEENTRY32W entry = {};
        entry.dwSize = sizeof(entry);
        DWORD_PTR base = 0;
        if (Module32FirstW(snapshot, &entry))
        {
            do
            {
                if (_wcsicmp(entry.szModule, module_name) == 0)
                {
                    base = reinterpret_cast<DWORD_PTR>(entry.modBaseAddr);
                    break;
                }
            } while (Module32NextW(snapshot, &entry));
        }
        CloseHandle(snapshot);
        return base;
    }

    bool ReadU16(const std::vector<unsigned char>& data, size_t offset,
                 unsigned short& value)
    {
        if (offset + 2 > data.size())
        {
            return false;
        }
        value = static_cast<unsigned short>(
            data[offset] | (static_cast<unsigned short>(data[offset + 1]) << 8));
        return true;
    }

    bool ReadU32(const std::vector<unsigned char>& data, size_t offset, DWORD& value)
    {
        if (offset + 4 > data.size())
        {
            return false;
        }
        value = static_cast<DWORD>(data[offset]) |
                (static_cast<DWORD>(data[offset + 1]) << 8) |
                (static_cast<DWORD>(data[offset + 2]) << 16) |
                (static_cast<DWORD>(data[offset + 3]) << 24);
        return true;
    }

    struct PeSection
    {
        DWORD virtual_address;
        DWORD virtual_size;
        DWORD raw_size;
        DWORD raw_offset;
        DWORD characteristics;
    };

    bool ParseSections(const std::vector<unsigned char>& data,
                       std::vector<PeSection>& sections, size_t& optional_header)
    {
        DWORD pe_offset = 0;
        unsigned short count = 0;
        unsigned short optional_size = 0;
        if (!ReadU32(data, 0x3C, pe_offset) || pe_offset + 24 > data.size() ||
            !ReadU16(data, pe_offset + 6, count) ||
            !ReadU16(data, pe_offset + 20, optional_size))
        {
            return false;
        }
        optional_header = pe_offset + 24;
        const size_t table = optional_header + optional_size;
        if (table + static_cast<size_t>(count) * 40 > data.size())
        {
            return false;
        }
        sections.clear();
        for (unsigned short index = 0; index < count; ++index)
        {
            const size_t entry = table + index * 40;
            PeSection section = {};
            ReadU32(data, entry + 8, section.virtual_size);
            ReadU32(data, entry + 12, section.virtual_address);
            ReadU32(data, entry + 16, section.raw_size);
            ReadU32(data, entry + 20, section.raw_offset);
            ReadU32(data, entry + 36, section.characteristics);
            sections.push_back(section);
        }
        return true;
    }

    bool RvaToOffset(const std::vector<unsigned char>& data,
                     const std::vector<PeSection>& sections, DWORD rva, size_t& offset,
                     DWORD* characteristics = nullptr)
    {
        for (const PeSection& section : sections)
        {
            const DWORD span = section.virtual_size > section.raw_size
                                   ? section.virtual_size
                                   : section.raw_size;
            if (rva < section.virtual_address || rva - section.virtual_address >= span)
            {
                continue;
            }
            const size_t file_offset = static_cast<size_t>(section.raw_offset) +
                                       (rva - section.virtual_address);
            if (file_offset >= data.size())
            {
                return false;
            }
            offset = file_offset;
            if (characteristics != nullptr)
            {
                *characteristics = section.characteristics;
            }
            return true;
        }
        return false;
    }

    bool FindExportRva(const std::vector<unsigned char>& data, const char* name,
                       DWORD& rva)
    {
        std::vector<PeSection> sections;
        size_t optional_header = 0;
        if (!ParseSections(data, sections, optional_header))
        {
            return false;
        }
        unsigned short magic = 0;
        if (!ReadU16(data, optional_header, magic))
        {
            return false;
        }
        const size_t directory = optional_header + (magic == 0x20B ? 112 : 96);
        DWORD export_rva = 0;
        if (!ReadU32(data, directory, export_rva) || export_rva == 0)
        {
            return false;
        }
        size_t export_offset = 0;
        if (!RvaToOffset(data, sections, export_rva, export_offset))
        {
            return false;
        }
        DWORD fields[5] = {};
        for (int index = 0; index < 5; ++index)
        {
            if (!ReadU32(data, export_offset + 20 + index * 4, fields[index]))
            {
                return false;
            }
        }
        const DWORD function_count = fields[0];
        const DWORD name_count = fields[1];
        size_t names_file = 0;
        size_t functions_file = 0;
        size_t ordinals_file = 0;
        if (!RvaToOffset(data, sections, fields[3], names_file) ||
            !RvaToOffset(data, sections, fields[2], functions_file) ||
            !RvaToOffset(data, sections, fields[4], ordinals_file))
        {
            return false;
        }
        for (DWORD index = 0; index < name_count; ++index)
        {
            DWORD item_rva = 0;
            if (!ReadU32(data, names_file + index * 4, item_rva))
            {
                return false;
            }
            size_t item_offset = 0;
            if (!RvaToOffset(data, sections, item_rva, item_offset))
            {
                return false;
            }
            const char* text = reinterpret_cast<const char*>(data.data() + item_offset);
            const size_t limit = data.size() - item_offset;
            const size_t length = strnlen(text, limit);
            if (length == limit || std::string(text, length) != name)
            {
                continue;
            }
            unsigned short ordinal = 0;
            if (!ReadU16(data, ordinals_file + index * 2, ordinal) ||
                ordinal >= function_count)
            {
                return false;
            }
            DWORD function_rva = 0;
            if (!ReadU32(data, functions_file + ordinal * 4, function_rva))
            {
                return false;
            }
            DWORD characteristics = 0;
            size_t function_offset = 0;
            if (!RvaToOffset(data, sections, function_rva, function_offset,
                             &characteristics) ||
                (characteristics & IMAGE_SCN_MEM_EXECUTE) == 0)
            {
                // 转发导出指向导出表里的字符串，不能直接当函数地址执行。
                return false;
            }
            rva = function_rva;
            return true;
        }
        return false;
    }

    bool ReadWholeFile(const wchar_t* path, std::vector<unsigned char>& data)
    {
        HANDLE file = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ, nullptr,
                                  OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
        if (file == INVALID_HANDLE_VALUE)
        {
            return false;
        }
        LARGE_INTEGER size = {};
        bool ok = GetFileSizeEx(file, &size) && size.QuadPart > 0 &&
                  size.QuadPart <= 64 * 1024 * 1024;
        if (ok)
        {
            data.resize(static_cast<size_t>(size.QuadPart));
            DWORD read = 0;
            ok = ReadFile(file, data.data(), static_cast<DWORD>(data.size()), &read,
                          nullptr) &&
                 static_cast<size_t>(read) == data.size();
        }
        CloseHandle(file);
        return ok;
    }

    DWORD_PTR FreeLibraryAddress(DWORD pid)
    {
        // 用目标 kernel32 基址 + 磁盘 kernel32 的导出 RVA，不假设所有 WOW64
        // 进程的 32 位系统 DLL 基址相同。辅助进程本身是 32 位，它加载的
        // 就是 SysWOW64\kernel32.dll。
        wchar_t path[MAX_PATH] = {};
        if (GetModuleFileNameW(GetModuleHandleW(L"kernel32.dll"), path, MAX_PATH) != 0)
        {
            std::vector<unsigned char> data;
            DWORD rva = 0;
            if (ReadWholeFile(path, data) && FindExportRva(data, "FreeLibrary", rva))
            {
                const DWORD_PTR base = FindModuleBase(pid, L"kernel32.dll");
                if (base != 0)
                {
                    return base + rva;
                }
            }
        }
        // 解析失败时退回本进程的导出地址；同一台机器上的 WOW64 进程通常
        // 共享 32 位 kernel32 基址，仍比直接不卸载更接近目标。
        return reinterpret_cast<DWORD_PTR>(
            GetProcAddress(GetModuleHandleW(L"kernel32.dll"), "FreeLibrary"));
    }

    int Unload(DWORD pid, const wchar_t* module_name)
    {
        const DWORD_PTR base = FindModuleBase(pid, module_name);
        if (base == 0)
        {
            // 已经卸载或从未加载：目标状态已经满足，按成功返回。
            return 0;
        }
        HANDLE process =
            OpenProcess(PROCESS_CREATE_THREAD | PROCESS_QUERY_INFORMATION |
                            PROCESS_VM_OPERATION | PROCESS_VM_WRITE | PROCESS_VM_READ,
                        FALSE, pid);
        if (process == nullptr)
        {
            return 22;
        }
        auto free_library =
            reinterpret_cast<LPTHREAD_START_ROUTINE>(FreeLibraryAddress(pid));
        HANDLE thread =
            free_library == nullptr
                ? nullptr
                : CreateRemoteThread(process, nullptr, 0, free_library,
                                     reinterpret_cast<LPVOID>(base), 0, nullptr);
        if (thread == nullptr)
        {
            const DWORD error = GetLastError();
            CloseHandle(process);
            return static_cast<int>(400 + (error & 0x7F));
        }
        DWORD exit_code = 0;
        const DWORD waited = WaitForSingleObject(thread, 15000);
        if (waited == WAIT_OBJECT_0)
        {
            GetExitCodeThread(thread, &exit_code);
        }
        CloseHandle(thread);
        CloseHandle(process);
        if (waited != WAIT_OBJECT_0)
        {
            return 24;
        }
        if (exit_code == 0)
        {
            return 25;
        }
        // FreeLibrary 成功只代表引用计数减一；确认模块真的消失后再报成功。
        for (int attempt = 0; attempt < 50; ++attempt)
        {
            if (FindModuleBase(pid, module_name) == 0)
            {
                return 0;
            }
            Sleep(20);
        }
        return 26;
    }
} // namespace

int wmain(int argc, wchar_t** argv)
{
    if (argc == 4 && wcscmp(argv[1], L"--unload") == 0)
    {
        wchar_t* end = nullptr;
        const unsigned long pid = wcstoul(argv[2], &end, 10);
        if (end == argv[2] || pid == 0)
        {
            return 2;
        }
        return Unload(static_cast<DWORD>(pid), argv[3]);
    }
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
