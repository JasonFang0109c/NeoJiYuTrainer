// SPDX-License-Identifier: MIT
// 课堂防护：注入学生端后按上游 JiYuTrainerHooks 的判定逻辑拦截监视、控制、
// 关窗、关机与杀进程，并在被控进程内提供确认对话框与运行白名单。
//
// 上游参考：JiYuTrainerHooks/JiYuTrainerHooks.cpp（MIT）。
// 这里只保留 Win10+ 可用的用户态钩子，不加载驱动、不改系统设置。
#include <windows.h>

#include <shellapi.h>

#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <cwchar>
#include <cwctype>
#include <initializer_list>
#include <list>
#include <new>
#include <string>
#include <vector>

#ifndef DWM_EC_DISABLECOMPOSITION
#define DWM_EC_DISABLECOMPOSITION 0
#endif

#include "NeoJiYuTrainerHooks.h"
#include "Menu.h"
#include "Mhook/mhook.h"
#include "Policy.h"
#include "Remote.h"
#include "Status.h"

// 直接导入系统随机源：/OPT:REF 下仅靠 GetProcAddress 不会让链接器保留
// advapi32 依赖，目标进程未加载 advapi32 时会退回弱随机源。
extern "C" __declspec(dllimport) BOOLEAN NTAPI SystemFunction036(PVOID, ULONG);

volatile LONG g_jiyu_fake_full = 0;

namespace
{

    // ---------------------------------------------------------------------------
    // 全局状态
    // ---------------------------------------------------------------------------

    volatile LONG g_flags = 0;
    volatile LONG g_allow_all_session = 0;
    volatile LONG g_locked = 0;
    volatile LONG g_is_gb_founded = 0;
    HWND g_fake_desktop = nullptr;
    volatile LONG g_installed = 0;
    // 同一进程可能加载多个本项目防护副本。只允许第一个实例安装钩子，
    // 后来的副本保持惰性，避免两套钩子互相串联、同一条命令被评估两次。
    HANDLE g_instance_mutex = nullptr;
    bool g_duplicate_instance = false;
    // 助手进程只装上游 VirusModeMaster 的钩子子集，不启动状态窗、菜单、
    // 看门狗、伪桌面等学生端专用子系统。
    bool g_helper_mode = false;
    bool g_self_protect_only = false;
    HMODULE g_module = nullptr;
    DWORD g_current_pid = 0;

    // 上游协议：宿主的窗口标题是 "NeoJiYuTrainer Main Window"，注入端的状态窗口
    // 标题是 "NeoJiYuTrainer Guard Window"，双方用 FindWindow + WM_COPYDATA 互发
    // hk:/hkb:/hs:/hw: 文本。共享内存继续承担策略与窗口快照，消息通道只补回
    // 上游那几条控制指令，避免两条链路各说各话。
    // WM_COPYDATA 固定魔数：宿主、Python 与注入端只接受带这个标记的文本。
    constexpr ULONG_PTR kGuardCopyDataMagic = 0x4A475544;
    const wchar_t kHostClass[] = L"NeoJiYuTrainerHostWindow";
    const wchar_t kHostTitle[] = L"NeoJiYuTrainer Main Window";
    const wchar_t kPythonSenderClass[] = L"NeoJiYuTrainerPythonSender";
    const wchar_t kPythonSenderTitle[] = L"NeoJiYuTrainer Python Sender";
    const wchar_t kGuardClass[] = L"JiyuGuardStatusWindow";
    const wchar_t kGuardTitle[] = L"NeoJiYuTrainer Guard Window";
    // 自检拒绝等状态窗尚未创建的阶段，用临时发送窗向宿主回执。
    const wchar_t kGuardSenderClass[] = L"JiyuGuardSenderWindow";
    const wchar_t kGuardSenderTitle[] = L"NeoJiYuTrainer Guard Sender";
    // hk:ckend 触发的卸载不能再同步回发 hkb:quit，否则双方互相阻塞等超时。
    thread_local bool t_uninstall_from_host = false;

    HWND g_host_hwnd = nullptr;
    volatile LONG g_self_protect_pid = 0;
    std::wstring g_main_exe_path;
    std::wstring g_ini_path;
    // 路径在状态窗线程写入，进程启动钩子/日志/失联处理在任意线程读取；
    // std::wstring 赋值可能释放旧缓冲区，读写必须串行化。
    SRWLOCK g_path_lock = SRWLOCK_INIT;

    std::wstring MainExePath()
    {
        AcquireSRWLockShared(&g_path_lock);
        std::wstring copy = g_main_exe_path;
        ReleaseSRWLockShared(&g_path_lock);
        return copy;
    }

    void SetMainExePath(const std::wstring& path)
    {
        AcquireSRWLockExclusive(&g_path_lock);
        g_main_exe_path = path;
        ReleaseSRWLockExclusive(&g_path_lock);
    }

    std::wstring IniPath()
    {
        AcquireSRWLockShared(&g_path_lock);
        std::wstring copy = g_ini_path;
        ReleaseSRWLockShared(&g_path_lock);
        return copy;
    }

    void SetIniPath(const std::wstring& path)
    {
        AcquireSRWLockExclusive(&g_path_lock);
        g_ini_path = path;
        ReleaseSRWLockExclusive(&g_path_lock);
    }

    // 消息来源认证：桌面端与注入端共享一段目标进程专属的随机令牌，
    // 每条 WM_COPYDATA 文本前加 64 个十六进制字符的令牌；发送方窗口还要校验
    // 窗口类、标题、所属进程与可执行文件路径，避免只凭固定魔数仿冒控制命令。
    constexpr ULONG kGuardAuthMagic = 0x3141554A;
    constexpr ULONG kGuardAuthVersion = 1;
#pragma pack(push, 1)
    struct GuardAuthData
    {
        ULONG magic;
        ULONG version;
        unsigned char token[32];
    };
#pragma pack(pop)
    static_assert(sizeof(GuardAuthData) == 40,
                  "GuardAuthData layout must match Guard.py");

    HANDLE g_auth_mapping = nullptr;
    GuardAuthData* g_auth_data = nullptr;
    SRWLOCK g_auth_lock = SRWLOCK_INIT;

    bool GenerateAuthToken(unsigned char* token)
    {
        // 原生钩子可能在 DllMain 的加载器锁内初始化令牌，不能在这里
        // LoadLibrary 新模块；advapi32（转发到 cryptbase）已随 DLL 导入表
        // 在 DllMain 之前加载，可直接取系统随机源。
        if (SystemFunction036(token, 32))
            return true;
        LARGE_INTEGER counter = {};
        QueryPerformanceCounter(&counter);
        ULONGLONG state = (ULONGLONG)counter.QuadPart ^
                          ((ULONGLONG)GetTickCount64() << 32) ^
                          (ULONGLONG)GetCurrentProcessId();
        state ^= (ULONGLONG)(ULONG_PTR)&state;
        bool nonzero = false;
        for (int i = 0; i < 32; i++)
        {
            state ^= state << 13;
            state ^= state >> 7;
            state ^= state << 17;
            token[i] = (unsigned char)(state >> 24);
            if (token[i] != 0)
                nonzero = true;
        }
        if (!nonzero)
            token[0] = 1;
        return true;
    }

    bool AuthDataValid(const GuardAuthData* data)
    {
        return data != nullptr && data->magic == kGuardAuthMagic &&
               data->version == kGuardAuthVersion;
    }

    bool EnsureAuthToken(bool replace_existing = false)
    {
        AcquireSRWLockExclusive(&g_auth_lock);
        if (AuthDataValid(g_auth_data))
        {
            ReleaseSRWLockExclusive(&g_auth_lock);
            return true;
        }
        if (g_auth_data != nullptr)
        {
            UnmapViewOfFile(g_auth_data);
            g_auth_data = nullptr;
        }
        if (g_auth_mapping != nullptr)
        {
            CloseHandle(g_auth_mapping);
            g_auth_mapping = nullptr;
        }
        wchar_t name[80] = {};
        swprintf_s(name, L"Local\\JiyuGuardAuth_%lu",
                   (unsigned long)GetCurrentProcessId());
        HANDLE mapping = OpenFileMappingW(FILE_MAP_ALL_ACCESS, FALSE, name);
        if (mapping == nullptr)
        {
            mapping = CreateFileMappingW(INVALID_HANDLE_VALUE, nullptr, PAGE_READWRITE,
                                         0, sizeof(GuardAuthData), name);
        }
        GuardAuthData* data = nullptr;
        if (mapping != nullptr)
        {
            void* view = MapViewOfFile(mapping, FILE_MAP_ALL_ACCESS, 0, 0,
                                       sizeof(GuardAuthData));
            if (view != nullptr)
            {
                data = static_cast<GuardAuthData*>(view);
                // 首次初始化总是换成目标进程自己生成的新令牌，不沿用
                // 其它进程预先放好的同名映射内容；惰性副本只读取。
                if (replace_existing || !AuthDataValid(data))
                {
                    unsigned char token[32] = {};
                    GenerateAuthToken(token);
                    memset(data, 0, sizeof(GuardAuthData));
                    memcpy(data->token, token, sizeof(token));
                    MemoryBarrier();
                    data->version = kGuardAuthVersion;
                    MemoryBarrier();
                    data->magic = kGuardAuthMagic;
                    MemoryBarrier();
                }
            }
            else
            {
                CloseHandle(mapping);
                mapping = nullptr;
            }
        }
        if (mapping == nullptr || data == nullptr)
        {
            ReleaseSRWLockExclusive(&g_auth_lock);
            return false;
        }
        g_auth_mapping = mapping;
        g_auth_data = data;
        ReleaseSRWLockExclusive(&g_auth_lock);
        return true;
    }

    bool ReadAuthToken(unsigned char token[32])
    {
        if (!EnsureAuthToken() || token == nullptr)
            return false;
        AcquireSRWLockShared(&g_auth_lock);
        const bool valid = AuthDataValid(g_auth_data);
        if (valid)
            memcpy(token, g_auth_data->token, 32);
        ReleaseSRWLockShared(&g_auth_lock);
        return valid;
    }

    int AuthHexDigit(wchar_t value)
    {
        if (value >= L'0' && value <= L'9')
            return value - L'0';
        if (value >= L'a' && value <= L'f')
            return value - L'a' + 10;
        if (value >= L'A' && value <= L'F')
            return value - L'A' + 10;
        return -1;
    }

    std::wstring BuildAuthPayload(const unsigned char token[32],
                                  const std::wstring& text)
    {
        static const wchar_t hex[] = L"0123456789abcdef";
        std::wstring payload;
        payload.resize(65);
        for (int i = 0; i < 32; i++)
        {
            payload[i * 2] = hex[token[i] >> 4];
            payload[i * 2 + 1] = hex[token[i] & 0x0F];
        }
        payload[64] = L':';
        payload += text;
        return payload;
    }

    bool ParseAuthPayload(const std::wstring& raw, const unsigned char token[32],
                          std::wstring& payload)
    {
        if (raw.size() < 65 || raw[64] != L':')
            return false;
        unsigned int diff = 0;
        for (int i = 0; i < 32; i++)
        {
            const int hi = AuthHexDigit(raw[i * 2]);
            const int lo = AuthHexDigit(raw[i * 2 + 1]);
            if (hi < 0 || lo < 0)
                return false;
            diff |= (unsigned int)(((hi << 4) | lo) ^ token[i]);
        }
        if (diff != 0)
            return false;
        payload.assign(raw, 65, std::wstring::npos);
        return true;
    }

    std::wstring NormalizeComparePath(const std::wstring& path)
    {
        std::wstring normalized = path;
        std::vector<wchar_t> buffer(32768);
        DWORD length = GetFullPathNameW(normalized.c_str(), (DWORD)buffer.size(),
                                        buffer.data(), nullptr);
        if (length > 0 && length < buffer.size())
            normalized.assign(buffer.data(), length);
        length =
            GetLongPathNameW(normalized.c_str(), buffer.data(), (DWORD)buffer.size());
        if (length > 0 && length < buffer.size())
            normalized.assign(buffer.data(), length);
        if (normalized.rfind(L"\\\\?\\", 0) == 0)
            normalized.erase(0, 4);
        for (wchar_t& ch : normalized)
        {
            if (ch == L'/')
                ch = L'\\';
            ch = static_cast<wchar_t>(towlower(ch));
        }
        return normalized;
    }

    bool SameExecutablePath(const std::wstring& left, const std::wstring& right)
    {
        if (left.empty() || right.empty())
            return false;
        return NormalizeComparePath(left) == NormalizeComparePath(right);
    }

    bool GetProcessImagePath(DWORD pid, std::wstring& path)
    {
        HANDLE process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid);
        if (process == nullptr)
            return false;
        std::vector<wchar_t> buffer(32768);
        DWORD size = (DWORD)buffer.size();
        const BOOL ok = QueryFullProcessImageNameW(process, 0, buffer.data(), &size);
        CloseHandle(process);
        if (!ok || size == 0)
            return false;
        path.assign(buffer.data(), size);
        return true;
    }

    bool HasRunningMainHost(const std::wstring& main_exe)
    {
        for (HWND window = nullptr;;)
        {
            window = FindWindowExW(nullptr, window, kHostClass, kHostTitle);
            if (window == nullptr)
            {
                return false;
            }
            DWORD pid = 0;
            GetWindowThreadProcessId(window, &pid);
            if (pid == 0)
            {
                continue;
            }
            std::wstring image;
            if (GetProcessImagePath(pid, image) && SameExecutablePath(image, main_exe))
            {
                return true;
            }
        }
    }

    enum class GuardSenderKind
    {
        ExternalHost,
        ExternalPython,
        SelfGuard,
    };

    struct GuardSenderIdentity
    {
        GuardSenderKind kind = GuardSenderKind::ExternalHost;
        DWORD pid = 0;
        std::wstring imagePath;
    };

    bool ResolveSenderIdentity(HWND sender, GuardSenderIdentity& identity)
    {
        if (sender == nullptr || !IsWindow(sender))
            return false;
        DWORD owner = 0;
        GetWindowThreadProcessId(sender, &owner);
        if (owner == 0)
            return false;
        wchar_t className[128] = {};
        if (GetClassNameW(sender, className, 128) == 0)
            return false;
        wchar_t title[256] = {};
        GetWindowTextW(sender, title, 256);
        if (owner == GetCurrentProcessId())
        {
            if (wcscmp(className, kGuardClass) == 0 && wcscmp(title, kGuardTitle) == 0)
            {
                identity.kind = GuardSenderKind::SelfGuard;
                identity.pid = owner;
                return true;
            }
            return false;
        }
        if (wcscmp(className, kHostClass) == 0 && wcscmp(title, kHostTitle) == 0)
            identity.kind = GuardSenderKind::ExternalHost;
        else if (wcscmp(className, kPythonSenderClass) == 0 &&
                 wcscmp(title, kPythonSenderTitle) == 0)
            identity.kind = GuardSenderKind::ExternalPython;
        else
            return false;
        if (!GetProcessImagePath(owner, identity.imagePath))
            return false;
        identity.pid = owner;
        return true;
    }

    bool IsValidHostWindowTarget(HWND target, DWORD expectedPid)
    {
        if (target == nullptr || !IsWindow(target))
            return false;
        DWORD owner = 0;
        GetWindowThreadProcessId(target, &owner);
        if (owner != expectedPid)
            return false;
        wchar_t className[128] = {};
        if (GetClassNameW(target, className, 128) == 0 ||
            wcscmp(className, kHostClass) != 0)
            return false;
        wchar_t title[256] = {};
        if (GetWindowTextW(target, title, 256) == 0 || wcscmp(title, kHostTitle) != 0)
            return false;
        return true;
    }

    bool AuthorizeHostMessage(WPARAM wparam, const std::wstring& raw,
                              std::wstring& payload)
    {
        unsigned char token[32] = {};
        if (!ReadAuthToken(token) || !ParseAuthPayload(raw, token, payload))
            return false;
        GuardSenderIdentity sender;
        if (!ResolveSenderIdentity(reinterpret_cast<HWND>(wparam), sender))
            return false;
        if (sender.kind == GuardSenderKind::SelfGuard)
        {
            // 同进程重复副本刷新策略；不允许冒充自己发送爆破或卸载命令。
            return payload == L"hk:reset";
        }
        if (payload.rfind(L"hs:", 0) == 0)
        {
            if (sender.kind != GuardSenderKind::ExternalHost)
                return false;
            const std::wstring main = MainExePath();
            if (!main.empty() && !SameExecutablePath(sender.imagePath, main))
                return false;
            const std::wstring value = payload.substr(3);
            if (value.empty())
                return false;
            for (wchar_t ch : value)
            {
                if (!iswxdigit(ch))
                    return false;
            }
            wchar_t* end = nullptr;
            const unsigned long long rawHandle = wcstoull(value.c_str(), &end, 16);
            if (end == value.c_str() || *end != L'\0')
                return false;
            return IsValidHostWindowTarget(
                reinterpret_cast<HWND>(static_cast<LONG_PTR>(rawHandle)), sender.pid);
        }
        if (payload.rfind(L"hk:path:", 0) == 0)
        {
            const std::wstring path = payload.substr(8);
            if (path.empty() || !SameExecutablePath(sender.imagePath, path))
                return false;
            const std::wstring current = MainExePath();
            if (current.empty() || SameExecutablePath(current, path))
                return true;
            // 模块映射在宿主退出后继续留在学生端；升级后新宿主路径会变化。
            // 旧主程序仍在运行时拒绝抢占，旧宿主已退出则允许新宿主接管。
            return !HasRunningMainHost(current);
        }
        const std::wstring main = MainExePath();
        if (main.empty() || !SameExecutablePath(sender.imagePath, main))
            return false;
        if (payload.rfind(L"hk:", 0) == 0)
            return payload.size() > 3;
        if (payload == L"ukt" || payload == L"ss2:0" || payload == L"ss:0")
            return true;
        return payload.rfind(L"hw:", 0) == 0;
    }

    struct GuardLogRecord
    {
        SYSTEMTIME time;
        wchar_t level;
        std::wstring message;
    };

    std::vector<GuardLogRecord> g_pending_guard_logs;
    void FlushPendingGuardLogs();
    volatile LONG g_host_seen = 0;
    volatile LONG g_disconnect_handled = 0;
    volatile LONG g_host_succ_pending = 0;
    extern HWND g_guard_hwnd;

    extern "C" __declspec(dllexport) int JiyuGuardUninstall();

    void ReadPolicy();
    void ApplyPolicySwitches();
    void LoadWhitelist();
    void AddTrackedWindow(HWND window);
    void AddCanSizeWindow(HWND window);
    void RemoveCanSizeWindow(HWND window);
    HWND CreateFakeDesktop();
    bool UnlockKeyboardWithLibTDMaster();
    void GuardLog(const wchar_t* text, wchar_t level = L'I');
    void ReportGuardLogError(const wchar_t* stage);
    void LogProcessDecision(const std::wstring& path, const std::wstring& params,
                            const wchar_t* api, const wchar_t* decision);

    // 策略来源：INI 优先，读不到时退回注入方写的共享内存。来源写进状态
    // 共享内存，界面与命令行用它判断当前生效的是哪一份设置。
    volatile LONG g_policy_source = JIYU_GUARD_POLICY_SOURCE_NONE;
    // 钩子安装结果与策略快照，Python 侧通过 Local\JiyuGuardStatus_<pid> 读取。
    HANDLE g_status_mapping = nullptr;
    JiyuGuardStatus* g_status = nullptr;
    void WriteGuardStatus();
    // 模块身份标记与安装状态分开：卸载钩子后仍保留，桌面端据此确认
    // 找到的是本项目加载的模块，而不是进程里的其它模块。
    HANDLE g_module_mapping = nullptr;
    JiyuGuardModule* g_module_identity = nullptr;
    void EnsureGuardIdentityChannel()
    {
        if (g_module_identity != nullptr)
        {
            return;
        }
        wchar_t name[64] = {};
        swprintf_s(name, L"Local\\JiyuGuardModule_%lu", GetCurrentProcessId());
        g_module_mapping =
            CreateFileMappingW(INVALID_HANDLE_VALUE, nullptr, PAGE_READWRITE, 0,
                               sizeof(JiyuGuardModule), name);
        if (g_module_mapping == nullptr)
        {
            GuardLog(L"模块身份共享内存创建失败", L'W');
            return;
        }
        g_module_identity = static_cast<JiyuGuardModule*>(MapViewOfFile(
            g_module_mapping, FILE_MAP_WRITE, 0, 0, sizeof(JiyuGuardModule)));
        if (g_module_identity == nullptr)
        {
            wchar_t message[160] = {};
            swprintf_s(message, L"模块身份共享内存映射失败：error=%lu", GetLastError());
            GuardLog(message, L'W');
            CloseHandle(g_module_mapping);
            g_module_mapping = nullptr;
            return;
        }
        // 第一个加载的副本写入自己的基址；同一进程里后来注入的副本保持
        // 原记录不变，桌面端据此只认真正属于本项目的那个模块。
        if (g_module_identity->magic == JIYU_GUARD_MODULE_MAGIC &&
            g_module_identity->version == JIYU_GUARD_MODULE_VERSION &&
            g_module_identity->pid == GetCurrentProcessId())
        {
            return;
        }
        const auto base = reinterpret_cast<unsigned long long>(g_module);
        g_module_identity->reserved = 0;
        g_module_identity->module_base_low = static_cast<unsigned int>(base);
        g_module_identity->module_base_high = static_cast<unsigned int>(base >> 32);
        MemoryBarrier();
        g_module_identity->pid = GetCurrentProcessId();
        g_module_identity->version = JIYU_GUARD_MODULE_VERSION;
        g_module_identity->magic = JIYU_GUARD_MODULE_MAGIC;
        MemoryBarrier();
    }
    void CloseGuardStatusChannel();

    HWND FindHostWindow()
    {
        if (g_host_hwnd != nullptr && IsWindow(g_host_hwnd))
        {
            wchar_t className[128] = {};
            if (GetClassNameW(g_host_hwnd, className, 128) > 0 &&
                wcscmp(className, kHostClass) == 0)
                return g_host_hwnd;
        }
        g_host_hwnd = FindWindowW(kHostClass, kHostTitle);
        return g_host_hwnd;
    }

    void RefreshSelfProtectPid()
    {
        HWND host = FindHostWindow();
        DWORD pid = 0;
        if (host != nullptr)
        {
            GetWindowThreadProcessId(host, &pid);
        }
        InterlockedExchange(&g_self_protect_pid, pid > 4 ? static_cast<LONG>(pid) : 0);
    }

    bool SendHostMessageWithSender(const wchar_t* text, HWND sender)
    {
        if (text == nullptr || sender == nullptr || !IsWindow(sender))
        {
            return false;
        }
        unsigned char token[32] = {};
        if (!ReadAuthToken(token))
        {
            return false;
        }
        HWND host = FindHostWindow();
        if (host == nullptr)
        {
            return false;
        }
        const std::wstring payload = BuildAuthPayload(token, text);
        COPYDATASTRUCT data = {};
        data.dwData = kGuardCopyDataMagic;
        data.cbData = static_cast<DWORD>(sizeof(wchar_t) * (payload.size() + 1));
        data.lpData = const_cast<wchar_t*>(payload.c_str());
        // 宿主正在同步等待注入结果时，界面线程可能暂时不处理消息；确认
        // 受控的 hkb:succ 多等一会儿。安装持有生命周期锁，这里不能等满
        // 5 秒：宿主若同时在等 guard 窗口卸载，会形成短暂的循环等待。
        const DWORD timeout = wcscmp(text, L"hkb:succ") == 0 ? 1500 : 500;
        DWORD_PTR result = 0;
        const LRESULT sent =
            SendMessageTimeoutW(host, WM_COPYDATA, reinterpret_cast<WPARAM>(sender),
                                reinterpret_cast<LPARAM>(&data),
                                SMTO_ABORTIFHUNG | SMTO_NORMAL, timeout, &result);
        if (sent == 0)
            return false;
        InterlockedExchange(&g_host_seen, 1);
        InterlockedExchange(&g_disconnect_handled, 0);
        return true;
    }

    bool SendHostMessage(const wchar_t* text)
    {
        HWND sender = (g_guard_hwnd != nullptr && IsWindow(g_guard_hwnd)) ? g_guard_hwnd
                                                                          : nullptr;
        return SendHostMessageWithSender(text, sender);
    }

    struct RejectNotifyArgs
    {
        std::wstring text;
    };

    DWORD WINAPI RejectNotifyThread(LPVOID parameter)
    {
        // 自检拒绝发生在 DllMain 加载器锁内，状态窗线程此时无法建窗；
        // 由独立线程等锁释放后创建临时发送窗，把拒绝消息带有效来源补发给宿主。
        RejectNotifyArgs* args = static_cast<RejectNotifyArgs*>(parameter);
        if (args == nullptr)
        {
            return 0;
        }
        WNDCLASSEXW windowClass = {};
        windowClass.cbSize = sizeof(windowClass);
        windowClass.lpfnWndProc = DefWindowProcW;
        windowClass.hInstance = g_module;
        windowClass.lpszClassName = kGuardSenderClass;
        const ATOM atom = RegisterClassExW(&windowClass);
        if (atom == 0 && GetLastError() != ERROR_CLASS_ALREADY_EXISTS)
        {
            delete args;
            return 0;
        }
        HWND sender = nullptr;
        for (int attempt = 0; attempt < 100 && sender == nullptr; ++attempt)
        {
            sender = CreateWindowExW(0, kGuardSenderClass, kGuardSenderTitle, 0, 0, 0,
                                     0, 0, nullptr, nullptr, g_module, nullptr);
            if (sender == nullptr)
                Sleep(20);
        }
        if (sender != nullptr)
        {
            // 宿主等待注入结果时可能暂时阻塞在同步消息里；带超时重试，
            // 避免拒绝通知在宿主未处理消息期间丢失。
            for (int attempt = 0; attempt < 10; ++attempt)
            {
                if (SendHostMessageWithSender(args->text.c_str(), sender))
                    break;
                Sleep(100);
            }
            DestroyWindow(sender);
        }
        delete args;
        return 0;
    }

    void NotifyHostInstalled()
    {
        if (g_guard_hwnd != nullptr && IsWindow(g_guard_hwnd))
        {
            InterlockedExchange(&g_host_succ_pending, 0);
            SendHostMessage(L"hkb:succ");
            return;
        }
        // 状态窗线程还没建好（常见于 DllMain 安装路径），由
        // GuardWindowThread 建窗后补发，避免用空来源窗口骗过宿主。
        InterlockedExchange(&g_host_succ_pending, 1);
    }

    void NotifyHostRejected(DWORD pid)
    {
        const std::wstring text = L"hkb:wtf:" + std::to_wstring(pid);
        if (g_guard_hwnd != nullptr && IsWindow(g_guard_hwnd))
        {
            SendHostMessage(text.c_str());
            return;
        }
        RejectNotifyArgs* args = new (std::nothrow) RejectNotifyArgs{text};
        if (args == nullptr)
            return;
        HANDLE thread = CreateThread(nullptr, 0, RejectNotifyThread, args, 0, nullptr);
        if (thread != nullptr)
        {
            CloseHandle(thread);
        }
        else
        {
            delete args;
        }
    }

    void HandleHostMessage(const std::wstring& text)
    {
        if (text.rfind(L"hs:", 0) == 0)
        {
            g_host_hwnd = reinterpret_cast<HWND>(
                static_cast<LONG_PTR>(wcstoull(text.c_str() + 3, nullptr, 16)));
            InterlockedExchange(&g_host_seen, 1);
            RefreshSelfProtectPid();
            return;
        }
        if (text.rfind(L"hw:", 0) == 0)
        {
            const wchar_t* value = text.c_str() + 3;
            HWND window = reinterpret_cast<HWND>(
                static_cast<LONG_PTR>(wcstoull(value, nullptr, 16)));
            if (IsWindow(window))
            {
                AddTrackedWindow(window);
                AddGuardMenuWindow(window);
            }
            return;
        }
        if (text.rfind(L"ss2", 0) == 0)
        {
            // 上游 Kill 的受控分支：让注入端在进程内自杀，绕过外部保护。
            ExitProcess(0);
        }
        if (text == L"ss:0")
        {
            ExitProcess(0);
        }
        if (text == L"ukt")
        {
            // 上游 ukt：手动解锁极域锁定的键盘/鼠标，结果回执给宿主。
            const bool unlocked = UnlockKeyboardWithLibTDMaster();
            SendHostMessage(unlocked ? L"ukt:succ" : L"ukt:fail");
            return;
        }
        if (text.rfind(L"hk:", 0) != 0)
        {
            return;
        }
        const std::wstring command = text.substr(3);
        if (command.rfind(L"path:", 0) == 0)
        {
            SetMainExePath(command.substr(5));
            RefreshSelfProtectPid();
            return;
        }
        if (command.rfind(L"inipath:", 0) == 0)
        {
            SetIniPath(command.substr(8));
            FlushPendingGuardLogs();
            ReadPolicy();
            LoadWhitelist();
            return;
        }
        if (command == L"reset")
        {
            ReadPolicy();
            LoadWhitelist();
            SendHostMessage(L"hkb:succ");
            return;
        }
        if (command == L"hostbye")
        {
            // 命令行等一次性注入方退出前主动解除托管：钩子与状态窗保留，
            // 但不再把宿主窗口消失当成失联而弹窗或重启主程序。
            g_host_hwnd = nullptr;
            InterlockedExchange(&g_host_seen, 0);
            InterlockedExchange(&g_disconnect_handled, 0);
            GuardLog(L"宿主主动解除托管，保留防护钩子继续运行");
            return;
        }
        if (command == L"ckstat")
        {
            UnlockKeyboardWithLibTDMaster();
            // 与上游一致：ckstat 查询也是受控确认，需回发 hkb:succ，
            // 否则宿主收不到接管确认（首轮 succ 丢失时尤其明显）。
            SendHostMessage(L"hkb:succ");
            return;
        }
        if (command == L"ckend")
        {
            t_uninstall_from_host = true;
            JiyuGuardUninstall();
            t_uninstall_from_host = false;
            return;
        }
        if (command.rfind(L"fkfull:", 0) == 0)
        {
            const bool enabled = command.substr(7) == L"true";
            InterlockedExchange(&g_jiyu_fake_full, enabled ? 1 : 0);
        }
    }

    CRITICAL_SECTION g_window_lock;
    bool g_window_lock_ready = false;
    std::list<HWND> g_windows;
    std::list<HWND> g_can_size_windows;
    // 安装与卸载互斥：远端可能同时调用 Install（桌面端）与 Uninstall
    // （宿主 hk:ckend），并发改同一批 mhook 记录会把函数头改坏。
    CRITICAL_SECTION g_lifecycle_lock;
    bool g_lifecycle_lock_ready = false;

    CRITICAL_SECTION g_whitelist_lock;
    bool g_whitelist_lock_ready = false;
    std::vector<std::wstring> g_whitelist;

    HANDLE g_device_tdkeybd = INVALID_HANDLE_VALUE;
    HANDLE g_device_tdprochook = INVALID_HANDLE_VALUE;
    HANDLE g_device_tdnetfilter = INVALID_HANDLE_VALUE;

    using GetDesktopWindowFn = HWND(WINAPI*)();
    using GetWindowDCFn = HDC(WINAPI*)(HWND);
    using CreateDCWFn = HDC(WINAPI*)(LPCWSTR, LPCWSTR, LPCWSTR, const DEVMODEW*);
    using DwmEnableCompositionFn = HRESULT(WINAPI*)(UINT);
    using SetWindowsHookExWFn = HHOOK(WINAPI*)(int, HOOKPROC, HINSTANCE, DWORD);
    using SetWindowsHookExAFn = HHOOK(WINAPI*)(int, HOOKPROC, HINSTANCE, DWORD);
    using CallNextHookExFn = LRESULT(WINAPI*)(HHOOK, int, WPARAM, LPARAM);
    using UnhookWindowsHookExFn = BOOL(WINAPI*)(HHOOK);
    using SendInputFn = UINT(WINAPI*)(UINT, LPINPUT, int);
    using MouseEventFn = void(WINAPI*)(DWORD, DWORD, DWORD, DWORD, ULONG_PTR);
    using TerminateProcessFn = BOOL(WINAPI*)(HANDLE, UINT);
    using OpenProcessFn = HANDLE(WINAPI*)(DWORD, BOOL, DWORD);
    using NtOpenProcessFn = LONG(NTAPI*)(PHANDLE, ACCESS_MASK, PVOID, PVOID);
    using NtTerminateProcessFn = LONG(NTAPI*)(HANDLE, LONG);
    using PostMessageWFn = BOOL(WINAPI*)(HWND, UINT, WPARAM, LPARAM);
    using SendMessageWFn = LRESULT(WINAPI*)(HWND, UINT, WPARAM, LPARAM);
    using CreateProcessWFn = BOOL(WINAPI*)(LPCWSTR, LPWSTR, LPSECURITY_ATTRIBUTES,
                                           LPSECURITY_ATTRIBUTES, BOOL, DWORD, LPVOID,
                                           LPCWSTR, LPSTARTUPINFOW,
                                           LPPROCESS_INFORMATION);
    using CreateProcessAFn = BOOL(WINAPI*)(LPCSTR, LPSTR, LPSECURITY_ATTRIBUTES,
                                           LPSECURITY_ATTRIBUTES, BOOL, DWORD, LPVOID,
                                           LPCSTR, LPSTARTUPINFOA,
                                           LPPROCESS_INFORMATION);
    using WinExecFn = UINT(WINAPI*)(LPCSTR, UINT);
    using CreateProcessAsUserWFn = BOOL(WINAPI*)(HANDLE, LPCWSTR, LPWSTR,
                                                 LPSECURITY_ATTRIBUTES,
                                                 LPSECURITY_ATTRIBUTES, BOOL, DWORD,
                                                 LPVOID, LPCWSTR, LPSTARTUPINFOW,
                                                 LPPROCESS_INFORMATION);
    using CreateProcessWithTokenWFn = BOOL(WINAPI*)(HANDLE, DWORD, LPCWSTR, LPWSTR,
                                                    DWORD, LPVOID, LPCWSTR,
                                                    LPSTARTUPINFOW,
                                                    LPPROCESS_INFORMATION);
    using SetForegroundWindowFn = BOOL(WINAPI*)(HWND);
    using SetWindowPosFn = BOOL(WINAPI*)(HWND, HWND, int, int, int, int, UINT);
    using DeferWindowPosFn = HDWP(WINAPI*)(HDWP, HWND, HWND, int, int, int, int, UINT);
    using MoveWindowFn = BOOL(WINAPI*)(HWND, int, int, int, int, BOOL);
    using ShowWindowFn = BOOL(WINAPI*)(HWND, int);
    using SetWindowLongWFn = LONG(WINAPI*)(HWND, int, LONG);
    using SetWindowLongAFn = LONG(WINAPI*)(HWND, int, LONG);
#ifdef _WIN64
    using SetWindowLongPtrWFn = LONG_PTR(WINAPI*)(HWND, int, LONG_PTR);
#endif
    using SetClassLongWFn = DWORD(WINAPI*)(HWND, int, LONG);
    using SetClassLongAFn = DWORD(WINAPI*)(HWND, int, LONG);
    using BringWindowToTopFn = BOOL(WINAPI*)(HWND);
    using CreateFileWFn = HANDLE(WINAPI*)(LPCWSTR, DWORD, DWORD, LPSECURITY_ATTRIBUTES,
                                          DWORD, DWORD, HANDLE);
    using CreateFileAFn = HANDLE(WINAPI*)(LPCSTR, DWORD, DWORD, LPSECURITY_ATTRIBUTES,
                                          DWORD, DWORD, HANDLE);
    using DeviceIoControlFn = BOOL(WINAPI*)(HANDLE, DWORD, LPVOID, DWORD, LPVOID, DWORD,
                                            LPDWORD, LPOVERLAPPED);
    using ExitWindowsExFn = BOOL(WINAPI*)(UINT, DWORD);
    using GetForegroundWindowFn = HWND(WINAPI*)();
    using EnableMenuItemFn = BOOL(WINAPI*)(HMENU, UINT, UINT);
    using OpenInputDesktopFn = HDESK(WINAPI*)(DWORD, BOOL, ACCESS_MASK);
    using OpenDesktopAFn = HDESK(WINAPI*)(LPCSTR, DWORD, BOOL, ACCESS_MASK);
    using ChangeDisplaySettingsWFn = LONG(WINAPI*)(DEVMODEW*, DWORD);
    using EncodeToJPEGBufferFn = int(__cdecl*)(int, int, int, int, int, DWORD*, int,
                                               int, int);
    using FilterConnectCommunicationPortFn = HRESULT(WINAPI*)(LPCWSTR, DWORD, LPCVOID,
                                                              WORD,
                                                              LPSECURITY_ATTRIBUTES,
                                                              HANDLE*);

    GetDesktopWindowFn TrueGetDesktopWindow = nullptr;
    GetWindowDCFn TrueGetWindowDC = nullptr;
    CreateDCWFn TrueCreateDCW = nullptr;
    DwmEnableCompositionFn TrueDwmEnableComposition = nullptr;
    SetWindowsHookExWFn TrueSetWindowsHookExW = nullptr;
    SetWindowsHookExAFn TrueSetWindowsHookExA = nullptr;
    CallNextHookExFn TrueCallNextHookEx = nullptr;
    UnhookWindowsHookExFn TrueUnhookWindowsHookEx = nullptr;
    SendInputFn TrueSendInput = nullptr;
    MouseEventFn TrueMouseEvent = nullptr;
    TerminateProcessFn TrueTerminateProcess = nullptr;
    OpenProcessFn TrueOpenProcess = nullptr;
    NtOpenProcessFn TrueNtOpenProcess = nullptr;
    NtTerminateProcessFn TrueNtTerminateProcess = nullptr;
    PostMessageWFn TruePostMessageW = nullptr;
    SendMessageWFn TrueSendMessageW = nullptr;
    CreateProcessWFn TrueCreateProcessW = nullptr;
    CreateProcessAFn TrueCreateProcessA = nullptr;
    WinExecFn TrueWinExec = nullptr;
    CreateProcessAsUserWFn TrueCreateProcessAsUserW = nullptr;
    CreateProcessWithTokenWFn TrueCreateProcessWithTokenW = nullptr;
    SetForegroundWindowFn TrueSetForegroundWindow = nullptr;
    SetWindowPosFn TrueSetWindowPos = nullptr;
    DeferWindowPosFn TrueDeferWindowPos = nullptr;
    MoveWindowFn TrueMoveWindow = nullptr;
    ShowWindowFn TrueShowWindow = nullptr;
    SetWindowLongWFn TrueSetWindowLongW = nullptr;
    SetWindowLongAFn TrueSetWindowLongA = nullptr;
#ifdef _WIN64
    SetWindowLongPtrWFn TrueSetWindowLongPtrW = nullptr;
#endif
    SetClassLongWFn TrueSetClassLongW = nullptr;
    SetClassLongAFn TrueSetClassLongA = nullptr;
    BringWindowToTopFn TrueBringWindowToTop = nullptr;
    CreateFileWFn TrueCreateFileW = nullptr;
    CreateFileAFn TrueCreateFileA = nullptr;
    DeviceIoControlFn TrueDeviceIoControl = nullptr;
    ExitWindowsExFn TrueExitWindowsEx = nullptr;
    GetForegroundWindowFn TrueGetForegroundWindow = nullptr;
    EnableMenuItemFn TrueEnableMenuItem = nullptr;
    OpenInputDesktopFn TrueOpenInputDesktop = nullptr;
    OpenDesktopAFn TrueOpenDesktopA = nullptr;
    ChangeDisplaySettingsWFn TrueChangeDisplaySettingsW = nullptr;
    EncodeToJPEGBufferFn TrueEncodeToJPEGBuffer = nullptr;
    FilterConnectCommunicationPortFn TrueFilterConnectCommunicationPort = nullptr;

    HMODULE g_libjpeg_module = nullptr;
    HMODULE g_fltlib_module = nullptr;

    HHOOK g_mouse_hook = nullptr;
    HHOOK g_keyboard_hook = nullptr;
    HOOKPROC g_saved_mouse_proc = nullptr;
    HOOKPROC g_saved_keyboard_proc = nullptr;

    HANDLE g_remote_mapping = nullptr;
    JiyuGuardRemoteHeader* g_remote_header = nullptr;
    JiyuGuardRemoteEntry* g_remote_entries = nullptr;
    volatile LONG g_remote_generation = 0;
    // 卸载时先置关停位，并等待仍在 RequestRemoteCommand 里轮询的线程
    // 退出，再取消映射；否则读线程会访问已解除映射的槽位。
    volatile LONG g_remote_shutdown = 0;
    volatile LONG g_remote_users = 0;

    // 伪句柄：极域拿到的不是真实 HHOOK，真正 hook 由本 DLL 持有。
    const ULONG_PTR kPseudoMouseHook = 0x0001;
    const ULONG_PTR kPseudoKeyboardHook = 0x0002;

    // CreateProcessAsUserW 等 API 内部可能再调用另一个被钩住的启动函数；
    // 用线程局部深度避免同一条命令被评估/弹框两次。
    thread_local int g_launch_hook_depth = 0;
    struct LaunchHookGuard
    {
        LaunchHookGuard()
        {
            ++g_launch_hook_depth;
        }
        ~LaunchHookGuard()
        {
            --g_launch_hook_depth;
        }
    };

    // ---------------------------------------------------------------------------
    // 基础工具
    // ---------------------------------------------------------------------------

    bool HasFlag(unsigned int flag)
    {
        return (static_cast<unsigned int>(g_flags) & flag) != 0;
    }

    bool SessionAllowsAll()
    {
        return InterlockedCompareExchange(&g_allow_all_session, 0, 0) != 0;
    }

    std::wstring ToLowerString(const std::wstring& text)
    {
        std::wstring result(text);
        for (wchar_t& ch : result)
        {
            ch = static_cast<wchar_t>(towlower(ch));
        }
        return result;
    }

    bool ContainsText(const std::wstring& text, const wchar_t* needle)
    {
        return text.find(needle) != std::wstring::npos;
    }

    std::wstring TrimString(const std::wstring& text)
    {
        const size_t first = text.find_first_not_of(L" \t\r\n");
        if (first == std::wstring::npos)
        {
            return std::wstring();
        }
        const size_t last = text.find_last_not_of(L" \t\r\n");
        return text.substr(first, last - first + 1);
    }

    // SetWindowPos/DeferWindowPos/MoveWindow 是窗口拖动/布局的热路径，
    // 每次都查 GetSystemMetrics 没有必要；安装时与 WM_DISPLAYCHANGE 时刷新。
    volatile LONG g_screen_width = 0;
    volatile LONG g_screen_height = 0;

    void RefreshScreenMetrics()
    {
        InterlockedExchange(&g_screen_width, GetSystemMetrics(SM_CXSCREEN));
        InterlockedExchange(&g_screen_height, GetSystemMetrics(SM_CYSCREEN));
    }

    int ScreenWidth()
    {
        const LONG cached = InterlockedCompareExchange(&g_screen_width, 0, 0);
        return cached > 0 ? cached : GetSystemMetrics(SM_CXSCREEN);
    }

    int ScreenHeight()
    {
        const LONG cached = InterlockedCompareExchange(&g_screen_height, 0, 0);
        return cached > 0 ? cached : GetSystemMetrics(SM_CYSCREEN);
    }

    std::wstring GetWindowTitle(HWND window)
    {
        if (window == nullptr || !IsWindow(window))
        {
            return std::wstring();
        }
        // 与上游 VIsWindowGbOrHp 一样直接读本进程窗口标题。这里在窗口拖动、
        // 缩放的热路径上，不能用带超时的 SendMessage，否则每次移动都会同步
        // 等待目标窗口处理 WM_GETTEXT。
        wchar_t buffer[50] = {};
        const int length = GetWindowTextW(window, buffer, _countof(buffer));
        return std::wstring(buffer, length > 0 ? static_cast<size_t>(length) : 0);
    }

    bool IsBroadcastTitle(const std::wstring& raw_title)
    {
        if (raw_title.empty())
        {
            return false;
        }
        // 广播类标题均为中文，直接比较，避免热路径复制并遍历整串转小写。
        return ContainsText(raw_title, L"广播") || ContainsText(raw_title, L"演示") ||
               ContainsText(raw_title, L"共享") ||
               _wcsicmp(raw_title.c_str(), L"屏幕演播室窗口") == 0;
    }

    bool IsBlackScreenTitle(const std::wstring& raw_title)
    {
        return _wcsicmp(raw_title.c_str(), L"BlackScreen Window") == 0;
    }

    bool WindowIsBroadcastOrBlack(HWND window)
    {
        const std::wstring title = GetWindowTitle(window);
        if (title.empty())
        {
            return false;
        }
        return IsBroadcastTitle(title) || IsBlackScreenTitle(title);
    }

    void SetLockState(HWND window, bool locked)
    {
        if (window == nullptr)
        {
            return;
        }
        // 与上游 VSwitchLockState 一致：先确认状态需要变化，再验证窗口
        // 确实是广播/黑屏窗口，最后才原子切换。旧顺序先改 g_locked 再查
        // 窗口，非广播窗口的移动/缩放会把锁定状态错误地置位或清除。
        const LONG current = InterlockedCompareExchange(&g_locked, 0, 0);
        if (locked ? current != 0 : current != 1)
        {
            return;
        }
        const std::wstring title = GetWindowTitle(window);
        const bool broadcast = IsBroadcastTitle(title);
        if (title.empty() || !(broadcast || IsBlackScreenTitle(title)))
        {
            return;
        }
        if (locked)
        {
            if (InterlockedCompareExchange(&g_locked, 1, 0) != 0)
            {
                return;
            }
            if (broadcast)
            {
                InterlockedExchange(&g_is_gb_founded, 1);
            }
            SendHostMessage(L"hkb:jyk:1");
        }
        else
        {
            if (InterlockedCompareExchange(&g_locked, 0, 1) != 1)
            {
                return;
            }
            if (broadcast)
            {
                InterlockedExchange(&g_is_gb_founded, 0);
            }
            SendHostMessage(L"hkb:jyk:0");
        }
    }

    // ---------------------------------------------------------------------------
    // 窗口扫描：EnumWindows 只遍历顶层窗口，广播子窗口需要 EnumChildWindows 补上。
    // ---------------------------------------------------------------------------

    bool IsTrackedWindow(HWND window)
    {
        if (!g_window_lock_ready)
        {
            return false;
        }
        EnterCriticalSection(&g_window_lock);
        const bool found =
            std::find(g_windows.begin(), g_windows.end(), window) != g_windows.end();
        LeaveCriticalSection(&g_window_lock);
        return found;
    }

    bool IsCanSizeWindow(HWND window)
    {
        if (window == nullptr || !g_window_lock_ready)
        {
            return false;
        }
        EnterCriticalSection(&g_window_lock);
        const bool found =
            std::find(g_can_size_windows.begin(), g_can_size_windows.end(), window) !=
            g_can_size_windows.end();
        LeaveCriticalSection(&g_window_lock);
        if (!found)
        {
            return false;
        }
        if (!IsWindow(window))
        {
            // 列表里的窗口已销毁（句柄可能被系统复用），清掉后再返回，
            // 避免下一次同值句柄的缩放被误当成可改尺寸窗口。
            RemoveCanSizeWindow(window);
            return false;
        }
        return true;
    }

    void AddTrackedWindow(HWND window)
    {
        if (window == nullptr || !g_window_lock_ready)
        {
            return;
        }
        EnterCriticalSection(&g_window_lock);
        if (std::find(g_windows.begin(), g_windows.end(), window) == g_windows.end())
        {
            g_windows.push_back(window);
        }
        LeaveCriticalSection(&g_window_lock);
    }

    void AddCanSizeWindow(HWND window)
    {
        if (window == nullptr || !g_window_lock_ready)
        {
            return;
        }
        EnterCriticalSection(&g_window_lock);
        if (std::find(g_can_size_windows.begin(), g_can_size_windows.end(), window) ==
            g_can_size_windows.end())
        {
            g_can_size_windows.push_back(window);
        }
        LeaveCriticalSection(&g_window_lock);
    }

    void RemoveCanSizeWindow(HWND window)
    {
        if (!g_window_lock_ready)
        {
            return;
        }
        EnterCriticalSection(&g_window_lock);
        g_can_size_windows.remove(window);
        LeaveCriticalSection(&g_window_lock);
    }

    void RemoveTrackedWindow(HWND window)
    {
        if (!g_window_lock_ready)
        {
            return;
        }
        EnterCriticalSection(&g_window_lock);
        g_windows.remove(window);
        g_can_size_windows.remove(window);
        LeaveCriticalSection(&g_window_lock);
    }

    bool IsIllegalWindow(HWND window)
    {
        // 与上游 VIsInIllegalWindows 一致，只查宿主 hw: 消息维护的名单。
        return window != nullptr && IsWindow(window) && IsTrackedWindow(window);
    }

    // ---------------------------------------------------------------------------
    // 运行白名单：DLL 同目录 JiYuKillerOpWhiteList.txt，UTF-8，每行一条。
    // ---------------------------------------------------------------------------

    std::wstring ModuleDirectory()
    {
        wchar_t path[MAX_PATH] = {};
        HMODULE module = g_module != nullptr ? g_module : GetModuleHandleW(nullptr);
        const DWORD length = GetModuleFileNameW(module, path, _countof(path));
        std::wstring directory(path, length);
        const size_t slash = directory.find_last_of(L"\\/");
        if (slash != std::wstring::npos)
        {
            directory.erase(slash);
        }
        return directory;
    }

    std::wstring WhitelistDirectory()
    {
        // 上游把白名单放在主程序 EXE 同目录；注入端自己的模块目录在 PyInstaller
        // 单文件里是临时解包目录，不能当默认位置。源码运行时主程序是 python.exe，
        // 写进 Python 安装目录没有意义，改用 INI 所在目录（Data/ 的上一级）。
        const std::wstring main_exe = MainExePath();
        const std::wstring ini_path = IniPath();
        std::wstring directory;
        if (!main_exe.empty())
        {
            const size_t slash = main_exe.find_last_of(L"\\/");
            const std::wstring name =
                slash == std::wstring::npos ? main_exe : main_exe.substr(slash + 1);
            if (slash != std::wstring::npos &&
                _wcsicmp(name.c_str(), L"python.exe") != 0 &&
                _wcsicmp(name.c_str(), L"pythonw.exe") != 0)
            {
                directory = main_exe.substr(0, slash);
            }
        }
        if (directory.empty() && !ini_path.empty())
        {
            const size_t slash = ini_path.find_last_of(L"\\/");
            if (slash != std::wstring::npos)
            {
                directory = ini_path.substr(0, slash);
                const size_t parent = directory.find_last_of(L"\\/");
                if (parent != std::wstring::npos &&
                    _wcsicmp(directory.c_str() + parent + 1, L"Data") == 0)
                {
                    directory.resize(parent);
                }
            }
        }
        if (directory.empty())
        {
            directory = ModuleDirectory();
        }
        return directory;
    }

    std::wstring WhitelistPath()
    {
        return WhitelistDirectory() + L"\\JiYuKillerOpWhiteList.txt";
    }

    std::string ReadAllBytes(const std::wstring& path)
    {
        HANDLE file =
            CreateFileW(path.c_str(), GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
                        nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
        if (file == INVALID_HANDLE_VALUE)
        {
            return std::string();
        }
        LARGE_INTEGER size = {};
        if (!GetFileSizeEx(file, &size) || size.QuadPart <= 0 ||
            size.QuadPart > 4 * 1024 * 1024)
        {
            CloseHandle(file);
            return std::string();
        }
        std::string bytes(static_cast<size_t>(size.QuadPart), '\0');
        DWORD read = 0;
        if (!ReadFile(file, &bytes[0], static_cast<DWORD>(bytes.size()), &read,
                      nullptr))
        {
            CloseHandle(file);
            return std::string();
        }
        bytes.resize(read);
        CloseHandle(file);
        return bytes;
    }

    std::wstring Utf8ToWide(const std::string& bytes)
    {
        if (bytes.empty())
        {
            return std::wstring();
        }
        int length = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, bytes.data(),
                                         static_cast<int>(bytes.size()), nullptr, 0);
        UINT code_page = CP_UTF8;
        DWORD flags = MB_ERR_INVALID_CHARS;
        if (length <= 0)
        {
            code_page = CP_ACP;
            flags = 0;
            length = MultiByteToWideChar(code_page, flags, bytes.data(),
                                         static_cast<int>(bytes.size()), nullptr, 0);
        }
        if (length <= 0)
        {
            return std::wstring();
        }
        std::wstring text(static_cast<size_t>(length), L'\0');
        MultiByteToWideChar(code_page, flags, bytes.data(),
                            static_cast<int>(bytes.size()), &text[0], length);
        return text;
    }

    std::string WideToUtf8(const std::wstring& text)
    {
        if (text.empty())
        {
            return std::string();
        }
        const int length =
            WideCharToMultiByte(CP_UTF8, 0, text.data(), static_cast<int>(text.size()),
                                nullptr, 0, nullptr, nullptr);
        if (length <= 0)
        {
            return std::string();
        }
        std::string bytes(static_cast<size_t>(length), '\0');
        WideCharToMultiByte(CP_UTF8, 0, text.data(), static_cast<int>(text.size()),
                            &bytes[0], length, nullptr, nullptr);
        return bytes;
    }

    std::wstring NormalizePath(const std::wstring& path)
    {
        if (path.empty())
        {
            return std::wstring();
        }
        wchar_t buffer[MAX_PATH * 2] = {};
        const DWORD length =
            GetFullPathNameW(path.c_str(), _countof(buffer), buffer, nullptr);
        if (length > 0 && length < _countof(buffer))
        {
            return std::wstring(buffer, length);
        }
        return path;
    }

    void LoadWhitelist()
    {
        if (!g_whitelist_lock_ready)
        {
            return;
        }
        std::vector<std::wstring> loaded;
        const std::string bytes = ReadAllBytes(WhitelistPath());
        std::wstring text = Utf8ToWide(bytes);
        if (!text.empty() && text[0] == 0xFEFF)
        {
            text.erase(0, 1);
        }
        size_t start = 0;
        while (start <= text.size())
        {
            const size_t end = text.find(L'\n', start);
            const std::wstring line = TrimString(text.substr(
                start, end == std::wstring::npos ? std::wstring::npos : end - start));
            if (!line.empty() && line[0] != L'#')
            {
                const std::wstring lower = ToLowerString(line);
                if (std::find(loaded.begin(), loaded.end(), lower) == loaded.end())
                {
                    loaded.push_back(lower);
                }
            }
            if (end == std::wstring::npos)
            {
                break;
            }
            start = end + 1;
        }
        EnterCriticalSection(&g_whitelist_lock);
        g_whitelist.swap(loaded);
        LeaveCriticalSection(&g_whitelist_lock);
    }

    bool IsWhitelisted(const std::wstring& path)
    {
        if (!g_whitelist_lock_ready || path.empty())
        {
            return false;
        }
        const std::wstring normalized = ToLowerString(NormalizePath(path));
        const std::wstring raw = ToLowerString(path);
        EnterCriticalSection(&g_whitelist_lock);
        bool found = false;
        for (const std::wstring& item : g_whitelist)
        {
            if (item == normalized || item == raw)
            {
                found = true;
                break;
            }
        }
        LeaveCriticalSection(&g_whitelist_lock);
        return found;
    }

    void AddWhitelist(const std::wstring& path)
    {
        if (!g_whitelist_lock_ready || path.empty())
        {
            return;
        }
        const std::wstring normalized = ToLowerString(NormalizePath(path));
        if (normalized.empty())
        {
            return;
        }
        EnterCriticalSection(&g_whitelist_lock);
        const bool exists = std::find(g_whitelist.begin(), g_whitelist.end(),
                                      normalized) != g_whitelist.end();
        if (!exists)
        {
            g_whitelist.push_back(normalized);
        }
        LeaveCriticalSection(&g_whitelist_lock);
        if (exists)
        {
            return;
        }

        const std::wstring file_path = WhitelistPath();
        HANDLE file = CreateFileW(file_path.c_str(), FILE_APPEND_DATA, FILE_SHARE_READ,
                                  nullptr, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
        if (file == INVALID_HANDLE_VALUE)
        {
            ReportGuardLogError(L"写入白名单打开文件");
            return;
        }
        const std::string line = WideToUtf8(normalized) + "\r\n";
        DWORD written = 0;
        if (!WriteFile(file, line.data(), static_cast<DWORD>(line.size()), &written,
                       nullptr) ||
            written != line.size())
        {
            ReportGuardLogError(L"写入白名单文件");
        }
        CloseHandle(file);
    }

    // ---------------------------------------------------------------------------
    // 被控进程内确认对话框：独立线程 + 手搭窗口 + 单一队列。
    // ---------------------------------------------------------------------------

    enum ConfirmDecision
    {
        kConfirmDeny = 0,
        kConfirmAllow = 1,
        kConfirmAllowAll = 2,
        kConfirmUnavailable = 3,
    };

    struct ConfirmResult
    {
        HANDLE done;
        // 对应 ConfirmDecision 枚举。
        volatile LONG decision;
    };

    struct ConfirmRequest
    {
        wchar_t path[512];
        wchar_t params[1024];
        ConfirmResult* result;
        ConfirmRequest* next;
    };

    const wchar_t kConfirmClass[] = L"JiyuGuardConfirmWindow";
    const int kConfirmButtonAllow = 1001;
    const int kConfirmButtonDeny = 1002;
    const int kConfirmButtonAllowAll = 1003;
    const int kConfirmCheckSession = 1004;
    const int kConfirmCheckBandAll = 1005;
    const UINT_PTR kConfirmTimerCountdown = 2001;

    // 对话框里勾选“拒绝极域继续运行任何程序”后置位；策略位里的 BandAllRunOp
    // 来自 Python，两者任一为真都静默拒绝。
    volatile LONG g_band_all_run_override = 0;
    int g_confirm_seconds = 30;

    CRITICAL_SECTION g_confirm_lock;
    bool g_confirm_lock_ready = false;
    HANDLE g_confirm_event = nullptr;
    HANDLE g_confirm_thread = nullptr;
    DWORD g_confirm_thread_id = 0;
    volatile LONG g_confirm_stop = 0;
    ConfirmRequest* g_confirm_head = nullptr;
    ConfirmRequest* g_confirm_tail = nullptr;
    ConfirmRequest* g_confirm_current = nullptr;
    HWND g_confirm_hwnd = nullptr;
    bool g_confirm_finalized = false;
    bool g_confirm_class_registered = false;

    // 上游 VUnHookKeyBoard：极域锁键时已经装好的输入钩子不会因为本 DLL 的
    // 新钩子而消失，这里直接调 LibTDMaster 自己的解锁导出，失败再退回 DoneHook。
    bool UnlockKeyboardWithLibTDMaster()
    {
        HMODULE td_master = GetModuleHandleW(L"LibTDMaster.dll");
        if (td_master == nullptr)
        {
            return false;
        }
        using DoneHookFn = HHOOK (*)();
        using UnlockLocalInputFn = HMODULE (*)();
        auto unlock = reinterpret_cast<UnlockLocalInputFn>(
            GetProcAddress(td_master, "UnLockLocalInput"));
        if (unlock != nullptr)
        {
            unlock();
            return true;
        }
        auto done = reinterpret_cast<DoneHookFn>(GetProcAddress(td_master, "DoneHook"));
        if (done != nullptr)
        {
            done();
            return true;
        }
        return false;
    }

    void SetControlFont(HWND control)
    {
        SendMessageW(control, WM_SETFONT,
                     reinterpret_cast<WPARAM>(GetStockObject(DEFAULT_GUI_FONT)), TRUE);
    }

    void CompleteConfirmRequest(ConfirmRequest* request, ConfirmDecision decision)
    {
        if (request == nullptr || request->result == nullptr)
        {
            return;
        }
        request->result->decision = decision;
        SetEvent(request->result->done);
    }

    void FinalizeConfirm(ConfirmDecision decision)
    {
        if (g_confirm_current == nullptr || g_confirm_finalized)
        {
            return;
        }
        g_confirm_finalized = true;
        ConfirmRequest* request = g_confirm_current;
        // 上游的复选框是双向开关：勾上立即静默拒绝，取消后恢复逐条确认。
        // 之前只置位不清零，卸载重装后仍会停在“全部拒绝”，这里一并修正。
        const bool band_all =
            g_confirm_hwnd != nullptr &&
            IsDlgButtonChecked(g_confirm_hwnd, kConfirmCheckBandAll) == BST_CHECKED;
        InterlockedExchange(&g_band_all_run_override, band_all ? 1 : 0);
        if (decision != kConfirmDeny)
        {
            if (IsDlgButtonChecked(g_confirm_hwnd, kConfirmCheckSession) == BST_CHECKED)
            {
                InterlockedExchange(&g_allow_all_session, 1);
            }
            if (decision == kConfirmAllowAll)
            {
                AddWhitelist(request->path);
            }
        }
        std::wstring log_text =
            decision == kConfirmDeny ? L"远程命令已拒绝：" : L"远程命令已允许：";
        log_text += request->path;
        GuardLog(log_text.c_str());
        CompleteConfirmRequest(request, decision);
        if (g_confirm_hwnd != nullptr)
        {
            DestroyWindow(g_confirm_hwnd);
        }
    }

    void LayoutConfirmControls(HWND window)
    {
        const int margin = 18;
        const int width = 590;
        HWND path =
            CreateWindowExW(0, L"STATIC", L"", WS_CHILD | WS_VISIBLE | SS_LEFT, margin,
                            44, width, 34, window, nullptr, g_module, nullptr);
        HWND params =
            CreateWindowExW(0, L"STATIC", L"", WS_CHILD | WS_VISIBLE | SS_LEFT, margin,
                            82, width, 54, window, nullptr, g_module, nullptr);
        HWND hint = CreateWindowExW(0, L"STATIC", L"程序路径：",
                                    WS_CHILD | WS_VISIBLE | SS_LEFT, margin, 22, width,
                                    20, window, nullptr, g_module, nullptr);
        HWND param_hint = CreateWindowExW(
            0, L"STATIC", L"启动参数：", WS_CHILD | WS_VISIBLE | SS_LEFT, margin, 66,
            width, 18, window, nullptr, g_module, nullptr);
        HWND session = CreateWindowExW(
            0, L"BUTTON", L"本次运行期间全部允许",
            WS_CHILD | WS_VISIBLE | BS_AUTOCHECKBOX, margin, 148, 300, 24, window,
            reinterpret_cast<HMENU>(static_cast<INT_PTR>(kConfirmCheckSession)),
            g_module, nullptr);
        HWND band_all = CreateWindowExW(
            0, L"BUTTON", L"拒绝极域继续运行任何程序",
            WS_CHILD | WS_VISIBLE | BS_AUTOCHECKBOX, margin, 176, 360, 24, window,
            reinterpret_cast<HMENU>(static_cast<INT_PTR>(kConfirmCheckBandAll)),
            g_module, nullptr);
        HWND allow = CreateWindowExW(
            0, L"BUTTON", L"允许本次", WS_CHILD | WS_VISIBLE | BS_PUSHBUTTON, 292, 216,
            90, 32, window,
            reinterpret_cast<HMENU>(static_cast<INT_PTR>(kConfirmButtonAllow)),
            g_module, nullptr);
        HWND deny = CreateWindowExW(
            0, L"BUTTON", L"拒绝", WS_CHILD | WS_VISIBLE | BS_PUSHBUTTON, 392, 216, 90,
            32, window,
            reinterpret_cast<HMENU>(static_cast<INT_PTR>(kConfirmButtonDeny)), g_module,
            nullptr);
        HWND allow_all = CreateWindowExW(
            0, L"BUTTON", L"允许全部运行", WS_CHILD | WS_VISIBLE | BS_PUSHBUTTON, 492,
            216, 100, 32, window,
            reinterpret_cast<HMENU>(static_cast<INT_PTR>(kConfirmButtonAllowAll)),
            g_module, nullptr);

        for (HWND control : {hint, param_hint, path, params, session, band_all, allow,
                             deny, allow_all})
        {
            SetControlFont(control);
        }
        if (g_confirm_current != nullptr)
        {
            SetWindowTextW(path, g_confirm_current->path);
            SetWindowTextW(params, g_confirm_current->params);
        }
    }

    LRESULT CALLBACK ConfirmWindowProc(HWND window, UINT message, WPARAM wparam,
                                       LPARAM lparam)
    {
        switch (message)
        {
        case WM_CREATE:
            g_confirm_hwnd = window;
            LayoutConfirmControls(window);
            g_confirm_seconds = 30;
            SetTimer(window, kConfirmTimerCountdown, 1000, nullptr);
            SetWindowTextW(GetDlgItem(window, kConfirmButtonDeny), L"拒绝 (30)");
            return 0;
        case WM_TIMER:
            if (wparam == kConfirmTimerCountdown)
            {
                if (g_confirm_seconds > 0)
                {
                    --g_confirm_seconds;
                    wchar_t text[24] = {};
                    swprintf_s(text, L"拒绝 (%d)", g_confirm_seconds);
                    SetWindowTextW(GetDlgItem(window, kConfirmButtonDeny), text);
                }
                if (g_confirm_seconds <= 0)
                {
                    FinalizeConfirm(kConfirmDeny);
                }
                return 0;
            }
            break;
        case WM_COMMAND:
            switch (LOWORD(wparam))
            {
            case kConfirmButtonAllow:
                FinalizeConfirm(kConfirmAllow);
                return 0;
            case kConfirmButtonDeny:
                FinalizeConfirm(kConfirmDeny);
                return 0;
            case kConfirmButtonAllowAll:
                FinalizeConfirm(kConfirmAllowAll);
                return 0;
            default:
                break;
            }
            return 0;
        case WM_CLOSE:
            FinalizeConfirm(kConfirmDeny);
            return 0;
        case WM_DESTROY:
            KillTimer(window, kConfirmTimerCountdown);
            g_confirm_hwnd = nullptr;
            PostQuitMessage(0);
            return 0;
        default:
            break;
        }
        return DefWindowProcW(window, message, wparam, lparam);
    }

    bool RegisterConfirmClass()
    {
        if (g_confirm_class_registered)
        {
            return true;
        }
        WNDCLASSEXW window_class = {};
        window_class.cbSize = sizeof(window_class);
        window_class.lpfnWndProc = ConfirmWindowProc;
        window_class.hInstance = g_module;
        window_class.hCursor = LoadCursorW(nullptr, MAKEINTRESOURCEW(32512));
        window_class.hbrBackground = reinterpret_cast<HBRUSH>(COLOR_WINDOW + 1);
        window_class.lpszClassName = kConfirmClass;
        if (RegisterClassExW(&window_class) == 0 &&
            GetLastError() != ERROR_CLASS_ALREADY_EXISTS)
        {
            return false;
        }
        g_confirm_class_registered = true;
        return true;
    }

    bool PushConfirmRequest(ConfirmRequest* request)
    {
        if (!g_confirm_lock_ready)
        {
            return false;
        }
        EnterCriticalSection(&g_confirm_lock);
        // 与 StopConfirmThread 用同一把锁判定 stop：检查通过后不可能再被
        // Stop 抢先关闭事件，请求也不会落在 Drain 之后永远无人处理。
        if (g_confirm_thread == nullptr ||
            InterlockedCompareExchange(&g_confirm_stop, 0, 0) != 0)
        {
            LeaveCriticalSection(&g_confirm_lock);
            return false;
        }
        request->next = nullptr;
        if (g_confirm_tail != nullptr)
        {
            g_confirm_tail->next = request;
        }
        else
        {
            g_confirm_head = request;
        }
        g_confirm_tail = request;
        if (g_confirm_event != nullptr)
        {
            SetEvent(g_confirm_event);
        }
        LeaveCriticalSection(&g_confirm_lock);
        return true;
    }

    ConfirmRequest* PopConfirmRequest()
    {
        if (!g_confirm_lock_ready)
        {
            return nullptr;
        }
        EnterCriticalSection(&g_confirm_lock);
        ConfirmRequest* request = g_confirm_head;
        if (request != nullptr)
        {
            g_confirm_head = request->next;
            if (g_confirm_head == nullptr)
            {
                g_confirm_tail = nullptr;
            }
            request->next = nullptr;
        }
        LeaveCriticalSection(&g_confirm_lock);
        return request;
    }

    void DrainConfirmQueue()
    {
        for (;;)
        {
            ConfirmRequest* request = PopConfirmRequest();
            if (request == nullptr)
            {
                break;
            }
            CompleteConfirmRequest(request, kConfirmDeny);
            delete request;
        }
    }

    DWORD WINAPI ConfirmThreadProc(LPVOID parameter)
    {
        (void)parameter;
        while (InterlockedCompareExchange(&g_confirm_stop, 0, 0) == 0)
        {
            WaitForSingleObject(g_confirm_event, 100);
            if (InterlockedCompareExchange(&g_confirm_stop, 0, 0) != 0)
            {
                break;
            }
            ConfirmRequest* request = PopConfirmRequest();
            if (request == nullptr)
            {
                continue;
            }
            g_confirm_current = request;
            g_confirm_finalized = false;
            if (!RegisterConfirmClass())
            {
                // 窗口类注册失败通常意味着当前会话没有可用桌面；交给远程通道兜底。
                CompleteConfirmRequest(request, kConfirmUnavailable);
                delete request;
                g_confirm_current = nullptr;
                continue;
            }

            const int width = 626;
            const int height = 300;
            const int x = (ScreenWidth() - width) / 2;
            const int y = (ScreenHeight() - height) / 2;
            HWND window = CreateWindowExW(
                WS_EX_TOPMOST | WS_EX_TOOLWINDOW, kConfirmClass, L"JiYu Guard 防护警告",
                WS_POPUP | WS_CAPTION | WS_SYSMENU, x, y, width, height, nullptr,
                nullptr, g_module, nullptr);
            if (window == nullptr)
            {
                CompleteConfirmRequest(request, kConfirmUnavailable);
                delete request;
                g_confirm_current = nullptr;
                continue;
            }

            ShowWindow(window, SW_SHOWNORMAL);
            SetWindowPos(window, HWND_TOPMOST, 0, 0, 0, 0,
                         SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW);
            if (TrueSetForegroundWindow != nullptr)
            {
                TrueSetForegroundWindow(window);
            }
            FLASHWINFO flash = {sizeof(flash), window, FLASHW_ALL | FLASHW_TIMERNOFG, 3,
                                0};
            FlashWindowEx(&flash);
            MessageBeep(MB_ICONEXCLAMATION);

            MSG message = {};
            while (GetMessageW(&message, nullptr, 0, 0) > 0)
            {
                if (!IsDialogMessageW(window, &message))
                {
                    TranslateMessage(&message);
                    DispatchMessageW(&message);
                }
            }
            // WM_QUIT 可能来自 StopConfirmThread；此时窗口还没走 WM_CLOSE，
            // 必须把当前请求按拒绝收尾，并销毁窗口，避免调用方永久等待。
            if (g_confirm_current != nullptr)
            {
                if (!g_confirm_finalized)
                {
                    CompleteConfirmRequest(g_confirm_current, kConfirmDeny);
                }
                if (g_confirm_hwnd != nullptr && IsWindow(g_confirm_hwnd))
                {
                    DestroyWindow(g_confirm_hwnd);
                }
                delete g_confirm_current;
                g_confirm_current = nullptr;
            }
            g_confirm_hwnd = nullptr;
            g_confirm_finalized = false;
        }
        return 0;
    }

    bool StartConfirmThread()
    {
        if (g_confirm_thread != nullptr)
        {
            // 上一次 Stop 超时留下的线程若已经自行退出，这里清理句柄后
            // 重新创建；仍在运行则说明确认子系统暂时不可用，交由调用方
            // 按安装失败处理，不能假装复用成功。
            if (WaitForSingleObject(g_confirm_thread, 0) != WAIT_OBJECT_0)
            {
                return false;
            }
            CloseHandle(g_confirm_thread);
            g_confirm_thread = nullptr;
            g_confirm_thread_id = 0;
            if (g_confirm_event != nullptr)
            {
                CloseHandle(g_confirm_event);
                g_confirm_event = nullptr;
            }
        }
        if (!g_confirm_lock_ready)
        {
            return false;
        }
        InterlockedExchange(&g_confirm_stop, 0);
        g_confirm_event = CreateEventW(nullptr, FALSE, FALSE, nullptr);
        if (g_confirm_event == nullptr)
        {
            return false;
        }
        g_confirm_thread = CreateThread(nullptr, 0, ConfirmThreadProc, nullptr, 0,
                                        &g_confirm_thread_id);
        if (g_confirm_thread == nullptr)
        {
            g_confirm_thread_id = 0;
            CloseHandle(g_confirm_event);
            g_confirm_event = nullptr;
            return false;
        }
        return true;
    }

    bool StopConfirmThread()
    {
        bool exited = true;
        if (g_confirm_thread != nullptr)
        {
            if (g_confirm_lock_ready)
            {
                EnterCriticalSection(&g_confirm_lock);
                InterlockedExchange(&g_confirm_stop, 1);
                LeaveCriticalSection(&g_confirm_lock);
            }
            else
            {
                InterlockedExchange(&g_confirm_stop, 1);
            }
            if (g_confirm_event != nullptr)
            {
                SetEvent(g_confirm_event);
            }
            if (g_confirm_hwnd != nullptr && IsWindow(g_confirm_hwnd))
            {
                PostMessageW(g_confirm_hwnd, WM_CLOSE, 0, 0);
            }
            // 对话框线程可能正卡在创建窗口或消息循环里，补一个线程级 WM_QUIT，
            // 让它走统一的收尾路径；线程内的当前请求会按拒绝完成。
            if (g_confirm_thread_id != 0)
            {
                PostThreadMessageW(g_confirm_thread_id, WM_QUIT, 0, 0);
            }
            exited = WaitForSingleObject(g_confirm_thread, 5000) == WAIT_OBJECT_0;
            if (exited)
            {
                CloseHandle(g_confirm_thread);
                g_confirm_thread = nullptr;
                g_confirm_thread_id = 0;
            }
            // 线程未退出时保留事件句柄：它可能仍阻塞在 WaitForSingleObject
            // 上，关闭句柄会让等待变成对无效句柄的调用。下次 Start 会在线程
            // 退出后清理。
        }
        if (exited && g_confirm_event != nullptr)
        {
            CloseHandle(g_confirm_event);
            g_confirm_event = nullptr;
        }
        DrainConfirmQueue();
        return exited;
    }

    ConfirmDecision ShowCommandConfirm(const std::wstring& path,
                                       const std::wstring& params)
    {
        if (g_confirm_thread == nullptr ||
            InterlockedCompareExchange(&g_confirm_stop, 0, 0) != 0)
        {
            return kConfirmUnavailable;
        }
        auto* result = new (std::nothrow) ConfirmResult();
        if (result == nullptr)
        {
            return kConfirmUnavailable;
        }
        result->done = CreateEventW(nullptr, TRUE, FALSE, nullptr);
        result->decision = kConfirmDeny;
        if (result->done == nullptr)
        {
            delete result;
            return kConfirmUnavailable;
        }
        auto* request = new (std::nothrow) ConfirmRequest();
        if (request == nullptr)
        {
            CloseHandle(result->done);
            delete result;
            return kConfirmUnavailable;
        }
        wcsncpy_s(request->path, path.c_str(), _TRUNCATE);
        wcsncpy_s(request->params, params.c_str(), _TRUNCATE);
        request->result = result;
        request->next = nullptr;
        if (!PushConfirmRequest(request))
        {
            delete request;
            CloseHandle(result->done);
            delete result;
            return kConfirmUnavailable;
        }

        // 等待结果事件不设额外超时；确认窗自身有 30 秒倒计时，归零按拒绝
        // 收尾，注入线程退出时 StopConfirmThread 也会把队列请求按拒绝收尾。
        WaitForSingleObject(result->done, INFINITE);
        const ConfirmDecision decision = static_cast<ConfirmDecision>(result->decision);
        CloseHandle(result->done);
        delete result;
        return decision;
    }

    // ---------------------------------------------------------------------------
    // 状态窗口与看门狗心跳
    // ---------------------------------------------------------------------------
    //
    // 行为对齐上游 JiYuTrainerHooks/JiYuTrainerHooks.cpp：
    //   MainWndProc（1753-1902 行）的三色指示灯、6666 ms 看门狗、2600 ms 自动滑出
    //   屏幕、WM_LBUTTONDOWN 拉回窗口、WM_TIMER 里 wcd 计数到 32768 归零；
    //   VSendMessageBack（571-603 行）里的心跳与 forceKill 分支、VBoom（561-570）。
    //
    // 差异：
    //   1. 上游用 FindWindow(L"JiYu Trainer Main Window") + WM_COPYDATA 通知主程序，
    //      本项目主程序走自己的共享内存约定，所以心跳计数直接写共享内存，由 Python
    //      侧轮询判断 DLL 是否还活着。标题也换成 NeoJiYuTrainer Guard Window，避免
    //      与上游同类窗口互相找到。
    //   2. 没有 .rc 资源，三色位图 IDB_BITMAP_RED/GREEN/GRRY 换成三个 STATIC 文字灯
    //      （● 运行 / ● 锁定 / ● 全屏），WM_CTLCOLORSTATIC 换文字色与底色表达灰/绿/红。
    //   3. 上游 VSendMessageBack 在失联强制结束路径会先 ShellExecute 主程序 -r2
    //      再退出；本项目的对应逻辑集中在 HandleHostLost，JiyuGuardBoom 主动爆破
    //      只负责结束自身进程，不拉起主程序。
    //
    // 远程指令 wchide：现有 Remote.h 通道只用于逐条命令的允许/拒绝（CreateProcess
    // 钩子写 PENDING，桌面端回 ALLOW/DENY），没有可承载"隐藏状态窗口"这类控制消息
    // 的语义，因此这里不接该指令，只保留 2600 ms 定时器自动滑出屏幕。

    const int kGuardTimerWatchDog = 10011;
    const int kGuardTimerAutoHide = 10012;
    const int kGuardTimerLightDelay = 10013;
    const int kGuardStatusRunning = 3001;
    const int kGuardStatusLock = 3002;
    const int kGuardStatusFakeFull = 3003;
    const int kGuardButtonHide = 3004;
    const int kGuardButtonMinimize = 3008;
    const int kGuardStatusHint = 3005;
    const int kGuardStatusLog = 3006;
    const int kGuardButtonKill = 3007;
    const UINT kGuardMessageDestroy = WM_APP + 51;
    const UINT kGuardMessageApplyPolicy = WM_APP + 52;
    const UINT kGuardMessageHostReady = WM_APP + 53;

    enum GuardLightState
    {
        kGuardLightGrey = 0,
        kGuardLightGreen = 1,
        kGuardLightRed = 2,
    };

    struct GuardLight
    {
        int control;
        const wchar_t* label;
        volatile LONG state;
    };

    GuardLight g_guard_lights[3] = {
        {kGuardStatusRunning, L"运行", kGuardLightGrey},
        {kGuardStatusLock, L"锁定", kGuardLightGrey},
        {kGuardStatusFakeFull, L"全屏", kGuardLightGrey},
    };

    const COLORREF kGuardTextColors[3] = {RGB(110, 110, 110), RGB(0, 128, 0),
                                          RGB(190, 0, 0)};
    const COLORREF kGuardBackColors[3] = {RGB(242, 242, 242), RGB(226, 246, 226),
                                          RGB(252, 228, 228)};

    // 策略结构 reserved 字段的位（见 Policy.h 的 JiyuGuardReservedFlags）。
    volatile LONG g_policy_reserved = 0;

    bool HasReservedFlag(unsigned int bit)
    {
        return (static_cast<unsigned int>(
                    InterlockedCompareExchange(&g_policy_reserved, 0, 0)) &
                bit) != 0;
    }

    HWND g_guard_hwnd = nullptr;
    HANDLE g_guard_thread = nullptr;
    DWORD g_guard_thread_id = 0;
    volatile LONG g_guard_stop = 0;
    volatile LONG g_guard_wd_count = 0;
    HBRUSH g_guard_brushes[3] = {nullptr, nullptr, nullptr};

    HANDLE g_heartbeat_mapping = nullptr;
    JiyuGuardHeartbeatHeader* g_heartbeat = nullptr;
    // 状态窗口的 DPI 缩放百分比（96 = 100%），WM_CREATE 时按窗口所在显示器取。
    UINT g_guard_dpi_percent = 100;
    HFONT g_guard_font = nullptr;

    int ScaleGuard(int value)
    {
        return MulDiv(value, static_cast<int>(g_guard_dpi_percent), 100);
    }

    // 状态窗口用自己的字体（微软雅黑 UI），随 DPI 缩放；确认框仍用 SetControlFont。
    void SetGuardFont(HWND control)
    {
        if (control == nullptr)
        {
            return;
        }
        if (g_guard_font == nullptr)
        {
            SetControlFont(control);
            return;
        }
        SendMessageW(control, WM_SETFONT, reinterpret_cast<WPARAM>(g_guard_font), TRUE);
    }

    // GetDpiForWindow 只有 Win10 1607+ 才有，动态取，取不到就按 96 DPI 处理。
    UINT QueryWindowDpi(HWND window)
    {
        using GetDpiForWindowFn = UINT(WINAPI*)(HWND);
        static GetDpiForWindowFn get_dpi = nullptr;
        static bool resolved = false;
        if (!resolved)
        {
            HMODULE user32 = GetModuleHandleW(L"user32.dll");
            if (user32 != nullptr)
            {
                get_dpi = reinterpret_cast<GetDpiForWindowFn>(
                    reinterpret_cast<void*>(GetProcAddress(user32, "GetDpiForWindow")));
            }
            resolved = true;
        }
        if (get_dpi == nullptr || window == nullptr)
        {
            return 96;
        }
        UINT dpi = get_dpi(window);
        return dpi == 0 ? 96 : dpi;
    }

    // 让状态窗口自己按显示器 DPI 缩放，避免宿主进程（StudentMain.exe）是 DPI 无关
    // 时被系统位图拉伸而糊掉。只影响本线程创建的窗口，不改宿主进程的整体设置。
    void EnableThreadDpiAwareness()
    {
        using SetThreadDpiAwarenessContextFn = HANDLE(WINAPI*)(HANDLE);
        static SetThreadDpiAwarenessContextFn set_context = nullptr;
        static bool resolved = false;
        if (!resolved)
        {
            HMODULE user32 = GetModuleHandleW(L"user32.dll");
            if (user32 != nullptr)
            {
                set_context = reinterpret_cast<SetThreadDpiAwarenessContextFn>(
                    reinterpret_cast<void*>(
                        GetProcAddress(user32, "SetThreadDpiAwarenessContext")));
            }
            resolved = true;
        }
        if (set_context == nullptr)
        {
            return;
        }
        // DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = (HANDLE)-4
        set_context(reinterpret_cast<HANDLE>(static_cast<INT_PTR>(-4)));
    }

    void BuildGuardFont()
    {
        if (g_guard_font != nullptr)
        {
            DeleteObject(g_guard_font);
            g_guard_font = nullptr;
        }
        g_guard_font = CreateFontW(-ScaleGuard(14), 0, 0, 0, FW_NORMAL, FALSE, FALSE,
                                   FALSE, DEFAULT_CHARSET, OUT_DEFAULT_PRECIS,
                                   CLIP_DEFAULT_PRECIS, CLEARTYPE_QUALITY,
                                   DEFAULT_PITCH | FF_DONTCARE, L"Microsoft YaHei UI");
    }

    // DPI 变化后只挪现存控件，不重建，避免闪烁与焦点丢失。
    void RepositionGuardControls(HWND window, int width)
    {
        const int margin = ScaleGuard(18);
        for (int index = 0; index < 3; ++index)
        {
            HWND control = GetDlgItem(window, g_guard_lights[index].control);
            if (control == nullptr)
            {
                continue;
            }
            MoveWindow(control, margin, ScaleGuard(14) + index * ScaleGuard(30),
                       ScaleGuard(150), ScaleGuard(24), TRUE);
            SetGuardFont(control);
        }
        HWND hint = GetDlgItem(window, kGuardStatusHint);
        if (hint != nullptr)
        {
            MoveWindow(hint, margin, ScaleGuard(108), ScaleGuard(220), ScaleGuard(20),
                       TRUE);
            SetGuardFont(hint);
        }
        HWND hide = GetDlgItem(window, kGuardButtonHide);
        if (hide != nullptr)
        {
            MoveWindow(hide, width - ScaleGuard(100), ScaleGuard(204), ScaleGuard(82),
                       ScaleGuard(28), TRUE);
            SetGuardFont(hide);
        }
        HWND minimize = GetDlgItem(window, kGuardButtonMinimize);
        if (minimize != nullptr)
        {
            MoveWindow(minimize, width - ScaleGuard(280), ScaleGuard(204),
                       ScaleGuard(82), ScaleGuard(28), TRUE);
            SetGuardFont(minimize);
        }
        HWND kill = GetDlgItem(window, kGuardButtonKill);
        if (kill != nullptr)
        {
            MoveWindow(kill, width - ScaleGuard(190), ScaleGuard(204), ScaleGuard(82),
                       ScaleGuard(28), TRUE);
            SetGuardFont(kill);
        }
        HWND log = GetDlgItem(window, kGuardStatusLog);
        if (log != nullptr)
        {
            MoveWindow(log, margin, ScaleGuard(126), width - ScaleGuard(36),
                       ScaleGuard(70), TRUE);
            SetGuardFont(log);
        }
    }

    bool EnsureHeartbeat()
    {
        if (g_heartbeat != nullptr)
        {
            return true;
        }
        wchar_t name[64] = {};
        swprintf_s(name, L"Local\\JiyuGuardHeartbeat_%lu", GetCurrentProcessId());
        g_heartbeat_mapping = OpenFileMappingW(FILE_MAP_ALL_ACCESS, FALSE, name);
        if (g_heartbeat_mapping == nullptr)
        {
            g_heartbeat_mapping =
                CreateFileMappingW(INVALID_HANDLE_VALUE, nullptr, PAGE_READWRITE, 0,
                                   sizeof(JiyuGuardHeartbeatHeader), name);
        }
        if (g_heartbeat_mapping == nullptr)
        {
            static volatile LONG reported = 0;
            if (InterlockedCompareExchange(&reported, 1, 0) == 0)
            {
                wchar_t message[160] = {};
                swprintf_s(message, L"心跳共享内存创建失败：error=%lu", GetLastError());
                GuardLog(message, L'W');
            }
            return false;
        }
        auto* view = static_cast<unsigned char*>(
            MapViewOfFile(g_heartbeat_mapping, FILE_MAP_ALL_ACCESS, 0, 0,
                          sizeof(JiyuGuardHeartbeatHeader)));
        if (view == nullptr)
        {
            static volatile LONG reported = 0;
            if (InterlockedCompareExchange(&reported, 1, 0) == 0)
            {
                wchar_t message[160] = {};
                swprintf_s(message, L"心跳共享内存映射失败：error=%lu", GetLastError());
                GuardLog(message, L'W');
            }
            CloseHandle(g_heartbeat_mapping);
            g_heartbeat_mapping = nullptr;
            return false;
        }
        g_heartbeat = reinterpret_cast<JiyuGuardHeartbeatHeader*>(view);
        // 首次建区时把 magic/version 写好，counter 置 1（0 专表示心跳已停止），
        // reserved 置 0（正常）。已存在的区（重复 Install）不动 counter。
        if (g_heartbeat->magic != JIYU_GUARD_HEARTBEAT_MAGIC ||
            g_heartbeat->version != JIYU_GUARD_HEARTBEAT_VERSION)
        {
            g_heartbeat->magic = JIYU_GUARD_HEARTBEAT_MAGIC;
            g_heartbeat->version = JIYU_GUARD_HEARTBEAT_VERSION;
            InterlockedExchange(&g_heartbeat->counter, 1);
            InterlockedExchange(&g_guard_wd_count, 1);
            g_heartbeat->reserved = JIYU_GUARD_HEARTBEAT_OK;
        }
        else if (InterlockedCompareExchange(&g_heartbeat->counter, 1, 0) == 0)
        {
            // 复用上一次卸载留下的映射时把 0（已停止）恢复为运行状态。
            InterlockedExchange(&g_guard_wd_count, 1);
            g_heartbeat->reserved = JIYU_GUARD_HEARTBEAT_OK;
        }
        return true;
    }

    void CloseHeartbeat()
    {
        // 卸载时 counter 归 0，Python 侧看到 0 就知道心跳已停。
        if (g_heartbeat != nullptr)
        {
            InterlockedExchange(&g_heartbeat->counter, 0);
            UnmapViewOfFile(g_heartbeat);
            g_heartbeat = nullptr;
        }
        if (g_heartbeat_mapping != nullptr)
        {
            CloseHandle(g_heartbeat_mapping);
            g_heartbeat_mapping = nullptr;
        }
    }

    void WriteHeartbeat(unsigned int counter)
    {
        if (!EnsureHeartbeat())
        {
            return;
        }
        InterlockedExchange(&g_heartbeat->counter, static_cast<LONG>(counter));
    }

    // 状态窗里的注入端日志：上游 IDD_MSGCT 的列表，这里用只读多行 EDIT 代替。
    // 文件日志使用 Guard-<pid>.jsonl；PID 隔离写入者，run_id 区分同 PID 的运行。
    // 同一条记录仍会写入状态窗纯文本，JSONL 只改变磁盘诊断格式。
    SRWLOCK g_log_lock = SRWLOCK_INIT;
    std::wstring g_log_path;
    std::wstring g_log_locked_path;
    HANDLE g_log_lock_file = INVALID_HANDLE_VALUE;
    OVERLAPPED g_log_lock_range = {};
    std::wstring g_log_run_id;
    ULONGLONG g_log_sequence = 0;

    constexpr ULONGLONG kGuardLogMaxBytes = 5ull * 1024ull * 1024ull;
    constexpr size_t kGuardLogMaxRecordBytes = 64u * 1024u;
    constexpr size_t kGuardLogMaxMessageChars = 8192;

    std::wstring GuardLogPath()
    {
        // 与界面日志放在同一个 Data/Log 下；路径由宿主通过 hk:inipath 告知。
        // 没有路径时先缓存日志，不写 ProgramData 或其它固定目录。
        const std::wstring ini_path = IniPath();
        const std::wstring main_exe = MainExePath();
        std::wstring directory;
        if (!ini_path.empty())
        {
            const size_t slash = ini_path.find_last_of(L"\\/");
            if (slash != std::wstring::npos)
            {
                directory = ini_path.substr(0, slash) + L"\\Log";
            }
        }
        else if (!main_exe.empty())
        {
            const size_t slash = main_exe.find_last_of(L"\\/");
            if (slash != std::wstring::npos)
            {
                directory = main_exe.substr(0, slash) + L"\\Data\\Log";
            }
        }
        if (directory.empty())
        {
            return std::wstring();
        }
        if (CreateDirectoryW(directory.c_str(), nullptr) == 0 &&
            GetLastError() != ERROR_ALREADY_EXISTS)
        {
            wchar_t message[320] = {};
            swprintf_s(message, L"JiyuGuard 创建日志目录失败：%s error=%lu\r\n",
                       directory.c_str(), GetLastError());
            OutputDebugStringW(message);
        }
        return directory + L"\\Guard-" + std::to_wstring(GetCurrentProcessId()) +
               L".jsonl";
    }

    // 备份从新到旧命名为 -old1.log 到 -old5.log，只保留 5 份。
    const int kGuardLogBackupCount = 5;

    std::wstring GuardLogBackupPath(int index)
    {
        std::wstring backup = g_log_path;
        if (backup.size() > 6 && backup.compare(backup.size() - 6, 6, L".jsonl") == 0)
        {
            backup.resize(backup.size() - 6);
        }
        backup += L"-old" + std::to_wstring(index) + L".jsonl";
        return backup;
    }

    void ReportGuardLogError(const wchar_t* stage)
    {
        const DWORD error = GetLastError();
        static volatile LONG reported = 0;
        if (InterlockedIncrement(&reported) <= 5)
        {
            wchar_t message[320] = {};
            swprintf_s(message, L"JiyuGuard 防护日志写入失败：阶段=%s error=%lu\r\n",
                       stage, error);
            OutputDebugStringW(message);
        }
    }

    void ReleaseGuardLogFileLockLocked()
    {
        if (g_log_lock_file != INVALID_HANDLE_VALUE)
        {
            UnlockFileEx(g_log_lock_file, 0, 1, 0, &g_log_lock_range);
            CloseHandle(g_log_lock_file);
            g_log_lock_file = INVALID_HANDLE_VALUE;
        }
        g_log_locked_path.clear();
        g_log_lock_range = {};
    }

    bool EnsureGuardLogFileLockLocked()
    {
        if (g_log_path.empty())
        {
            return false;
        }
        if (g_log_lock_file != INVALID_HANDLE_VALUE && g_log_locked_path == g_log_path)
        {
            return true;
        }
        ReleaseGuardLogFileLockLocked();
        const std::wstring lock_path = g_log_path + L".lock";
        HANDLE lock_file =
            CreateFileW(lock_path.c_str(), GENERIC_READ | GENERIC_WRITE,
                        FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, nullptr,
                        OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
        if (lock_file == INVALID_HANDLE_VALUE)
        {
            ReportGuardLogError(L"打开日志锁");
            return false;
        }
        OVERLAPPED range = {};
        if (!LockFileEx(lock_file, LOCKFILE_EXCLUSIVE_LOCK | LOCKFILE_FAIL_IMMEDIATELY,
                        0, 1, 0, &range))
        {
            CloseHandle(lock_file);
            ReportGuardLogError(L"获取日志锁");
            return false;
        }
        g_log_lock_file = lock_file;
        g_log_lock_range = range;
        g_log_locked_path = g_log_path;
        return true;
    }

    bool IsDebugMainExecutable()
    {
        const std::wstring path = MainExePath();
        const size_t separator = path.find_last_of(L"\\/");
        const std::wstring name =
            separator == std::wstring::npos ? path : path.substr(separator + 1);
        const wchar_t suffix[] = L"_debug.exe";
        const size_t suffix_length = _countof(suffix) - 1;
        return name.size() >= suffix_length &&
               _wcsicmp(name.c_str() + name.size() - suffix_length, suffix) == 0;
    }

    int GuardLogLevelRank(wchar_t level)
    {
        switch (towupper(level))
        {
        case L'D':
            return 0;
        case L'I':
            return 1;
        case L'W':
            return 2;
        case L'E':
            return 3;
        default:
            return 1;
        }
    }

    int GuardLogMinimumRank()
    {
        // PyInstaller 的官方调试产物使用 _debug.exe 后缀；源码运行或
        // 无法确认构建类型时按发布版处理，不猜测 DEBUG 等级。
        if (IsDebugMainExecutable())
        {
            return 0;
        }
        const std::wstring ini_path = IniPath();
        if (ini_path.empty())
        {
            return 1;
        }
        wchar_t configured[32] = L"INFO";
        GetPrivateProfileStringW(L"JTSettings", L"LogLevel", L"INFO", configured,
                                 _countof(configured), ini_path.c_str());
        if (_wcsicmp(configured, L"WARNING") == 0 || _wcsicmp(configured, L"WARN") == 0)
        {
            return 2;
        }
        if (_wcsicmp(configured, L"ERROR") == 0)
        {
            return 3;
        }
        // DEBUG 在发布版不接受，未知值也安全回退为 INFO。
        return 1;
    }

    GuardLogRecord MakeGuardLogRecord(const wchar_t* text, wchar_t level)
    {
        GuardLogRecord record = {};
        GetSystemTime(&record.time);
        record.level = level;
        if (text != nullptr)
        {
            record.message = text;
        }
        return record;
    }

    const wchar_t* GuardLogLevelName(wchar_t level)
    {
        switch (towupper(level))
        {
        case L'D':
            return L"DEBUG";
        case L'W':
            return L"WARNING";
        case L'E':
            return L"ERROR";
        case L'I':
        default:
            return L"INFO";
        }
    }

    void InitializeGuardLogRunIdLocked()
    {
        if (!g_log_run_id.empty())
        {
            return;
        }
        unsigned char bytes[8] = {};
        if (!SystemFunction036(bytes, sizeof(bytes)))
        {
            LARGE_INTEGER counter = {};
            FILETIME now = {};
            QueryPerformanceCounter(&counter);
            GetSystemTimeAsFileTime(&now);
            const ULONGLONG mixed =
                counter.QuadPart ^ (static_cast<ULONGLONG>(now.dwHighDateTime) << 32) ^
                now.dwLowDateTime ^
                (static_cast<ULONGLONG>(GetCurrentProcessId()) << 17) ^
                static_cast<ULONGLONG>(reinterpret_cast<ULONG_PTR>(&bytes));
            memcpy(bytes, &mixed, sizeof(bytes));
        }
        static const wchar_t hex[] = L"0123456789abcdef";
        g_log_run_id.reserve(16);
        for (unsigned char byte : bytes)
        {
            g_log_run_id.push_back(hex[(byte >> 4) & 0x0f]);
            g_log_run_id.push_back(hex[byte & 0x0f]);
        }
    }

    void AppendJsonString(std::wstring& output, const std::wstring& value)
    {
        static const wchar_t hex[] = L"0123456789abcdef";
        output.push_back(L'"');
        for (wchar_t character : value)
        {
            switch (character)
            {
            case L'"':
                output += L"\\\"";
                break;
            case L'\\':
                output += L"\\\\";
                break;
            case L'\b':
                output += L"\\b";
                break;
            case L'\f':
                output += L"\\f";
                break;
            case L'\n':
                output += L"\\n";
                break;
            case L'\r':
                output += L"\\r";
                break;
            case L'\t':
                output += L"\\t";
                break;
            default:
                if (character < 0x20)
                {
                    output += L"\\u00";
                    output.push_back(hex[(character >> 4) & 0x0f]);
                    output.push_back(hex[character & 0x0f]);
                }
                else
                {
                    output.push_back(character);
                }
                break;
            }
        }
        output.push_back(L'"');
    }

    std::string SerializeGuardLogRecord(const GuardLogRecord& record,
                                        ULONGLONG sequence)
    {
        std::wstring message = record.message;
        bool truncated = message.size() > kGuardLogMaxMessageChars;
        if (truncated)
        {
            message.resize(kGuardLogMaxMessageChars);
            if (!message.empty() && message.back() >= 0xd800 &&
                message.back() <= 0xdbff)
            {
                message.pop_back();
            }
            message += L" [日志内容已截断]";
        }

        wchar_t timestamp[32] = {};
        swprintf_s(timestamp, L"%04u-%02u-%02uT%02u:%02u:%02u.%03uZ",
                   static_cast<unsigned int>(record.time.wYear),
                   static_cast<unsigned int>(record.time.wMonth),
                   static_cast<unsigned int>(record.time.wDay),
                   static_cast<unsigned int>(record.time.wHour),
                   static_cast<unsigned int>(record.time.wMinute),
                   static_cast<unsigned int>(record.time.wSecond),
                   static_cast<unsigned int>(record.time.wMilliseconds));
        std::wstring json = L"{\"v\":1,\"ts\":\"";
        json += timestamp;
        json += L"\",\"level\":\"";
        json += GuardLogLevelName(record.level);
        json += L"\",\"source\":\"guard\",\"pid\":";
        json += std::to_wstring(GetCurrentProcessId());
        json += L",\"run_id\":\"";
        json += g_log_run_id;
        json += L"\",\"seq\":";
        json += std::to_wstring(sequence);
        json += L",\"message\":";
        AppendJsonString(json, message);
        if (truncated)
        {
            json += L",\"message_truncated\":true";
        }
        json += L"}";
        std::string encoded = WideToUtf8(json);
        if (encoded.empty() || encoded.size() + 1 > kGuardLogMaxRecordBytes)
        {
            return std::string();
        }
        encoded.push_back('\n');
        return encoded;
    }

    bool RotateGuardLogLocked()
    {
        const std::wstring oldest = GuardLogBackupPath(kGuardLogBackupCount);
        if (!DeleteFileW(oldest.c_str()) && GetLastError() != ERROR_FILE_NOT_FOUND)
        {
            ReportGuardLogError(L"删除最旧备份");
            return false;
        }
        for (int index = kGuardLogBackupCount - 1; index >= 1; --index)
        {
            const std::wstring previous = GuardLogBackupPath(index);
            if (GetFileAttributesW(previous.c_str()) != INVALID_FILE_ATTRIBUTES &&
                !MoveFileExW(previous.c_str(), GuardLogBackupPath(index + 1).c_str(),
                             MOVEFILE_REPLACE_EXISTING))
            {
                ReportGuardLogError(L"轮转旧备份");
                return false;
            }
        }
        if (!MoveFileExW(g_log_path.c_str(), GuardLogBackupPath(1).c_str(),
                         MOVEFILE_REPLACE_EXISTING))
        {
            ReportGuardLogError(L"轮转当前日志");
            return false;
        }
        return true;
    }

    bool AppendGuardLogLocked(const GuardLogRecord& record)
    {
        if (g_log_path.empty() || record.message.empty() ||
            !EnsureGuardLogFileLockLocked())
        {
            return false;
        }
        InitializeGuardLogRunIdLocked();
        const std::string line = SerializeGuardLogRecord(record, ++g_log_sequence);
        if (line.empty() || line.size() > kGuardLogMaxRecordBytes)
        {
            ReportGuardLogError(L"序列化日志");
            return false;
        }
        HANDLE file =
            CreateFileW(g_log_path.c_str(), FILE_APPEND_DATA,
                        FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, nullptr,
                        OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
        if (file == INVALID_HANDLE_VALUE)
        {
            ReportGuardLogError(L"打开文件");
            return false;
        }
        LARGE_INTEGER size = {};
        if (!GetFileSizeEx(file, &size))
        {
            CloseHandle(file);
            ReportGuardLogError(L"读取文件大小");
            return false;
        }
        if (size.QuadPart > 0 &&
            static_cast<ULONGLONG>(size.QuadPart) + line.size() > kGuardLogMaxBytes)
        {
            CloseHandle(file);
            if (!RotateGuardLogLocked())
            {
                return false;
            }
            file = CreateFileW(g_log_path.c_str(), FILE_APPEND_DATA,
                               FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                               nullptr, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
            if (file == INVALID_HANDLE_VALUE)
            {
                ReportGuardLogError(L"轮转后重新打开");
                return false;
            }
        }
        DWORD written = 0;
        const BOOL success = WriteFile(
            file, line.data(), static_cast<DWORD>(line.size()), &written, nullptr);
        if (!success || written != static_cast<DWORD>(line.size()))
        {
            // 单次 WriteFile 可能因磁盘耗尽留下半条 JSON；尽力隔开下一条，
            // 读取器即可跳过损坏行而继续读取后续记录。
            DWORD separator_written = 0;
            WriteFile(file, "\n", 1, &separator_written, nullptr);
            CloseHandle(file);
            ReportGuardLogError(L"写入文件");
            return false;
        }
        CloseHandle(file);
        return true;
    }

    void QueuePendingGuardLogLocked(const GuardLogRecord& record)
    {
        if (g_pending_guard_logs.size() < 200)
        {
            g_pending_guard_logs.emplace_back(record);
            return;
        }
        static volatile LONG dropped = 0;
        if (InterlockedIncrement(&dropped) == 1)
        {
            OutputDebugStringW(L"JiyuGuard 日志待写队列超过 200 条，后续记录丢弃\r\n");
        }
    }

    void FlushPendingGuardLogs()
    {
        AcquireSRWLockExclusive(&g_log_lock);
        const std::wstring path = GuardLogPath();
        if (!path.empty() && path != g_log_path)
        {
            ReleaseGuardLogFileLockLocked();
            g_log_path = path;
        }
        if (!g_log_path.empty() && EnsureGuardLogFileLockLocked())
        {
            for (const GuardLogRecord& record : g_pending_guard_logs)
            {
                if (GuardLogLevelRank(record.level) >= GuardLogMinimumRank())
                {
                    AppendGuardLogLocked(record);
                }
            }
            g_pending_guard_logs.clear();
        }
        ReleaseSRWLockExclusive(&g_log_lock);
    }

    void WriteGuardLogFile(const wchar_t* text, wchar_t level)
    {
        if (text == nullptr)
        {
            return;
        }
        const GuardLogRecord record = MakeGuardLogRecord(text, level);
        AcquireSRWLockExclusive(&g_log_lock);
        const std::wstring path = GuardLogPath();
        if (!path.empty() && path != g_log_path)
        {
            ReleaseGuardLogFileLockLocked();
            g_log_path = path;
        }
        if (g_log_path.empty())
        {
            // 路径由宿主稍后通过 hk:inipath 送入；先缓存最早的安装日志。
            QueuePendingGuardLogLocked(record);
            ReleaseSRWLockExclusive(&g_log_lock);
            return;
        }
        if (GuardLogLevelRank(record.level) >= GuardLogMinimumRank())
        {
            if (!EnsureGuardLogFileLockLocked())
            {
                QueuePendingGuardLogLocked(record);
            }
            else
            {
                for (const GuardLogRecord& pending : g_pending_guard_logs)
                {
                    if (GuardLogLevelRank(pending.level) >= GuardLogMinimumRank())
                    {
                        AppendGuardLogLocked(pending);
                    }
                }
                g_pending_guard_logs.clear();
                AppendGuardLogLocked(record);
            }
        }
        ReleaseSRWLockExclusive(&g_log_lock);
    }

    void GuardLog(const wchar_t* text, wchar_t level)
    {
        WriteGuardLogFile(text, level);
        if (g_guard_hwnd == nullptr || text == nullptr)
        {
            return;
        }
        HWND log = GetDlgItem(g_guard_hwnd, kGuardStatusLog);
        if (log == nullptr)
        {
            return;
        }
        // 任意 StudentMain 线程都会写日志；状态窗线程可能正卡在
        // SendMessageTimeout 里，用带超时的发送避免两边互相等死。
        const DWORD kSendTimeout = 100;
        const DWORD kSendFlags = SMTO_ABORTIFHUNG | SMTO_NORMAL;
        DWORD_PTR ignored = 0;
        DWORD_PTR length_result = 0;
        if (SendMessageTimeoutW(log, WM_GETTEXTLENGTH, 0, 0, kSendFlags, kSendTimeout,
                                &length_result) == 0)
        {
            return;
        }
        int length = static_cast<int>(length_result);
        if (length > 60000)
        {
            // 课堂一整天下来 EDIT 会无限增长，超过约 6 万字符整体清空，
            // 文件日志仍保留完整历史。
            SendMessageTimeoutW(log, EM_SETSEL, 0, static_cast<LPARAM>(-1), kSendFlags,
                                kSendTimeout, &ignored);
            SendMessageTimeoutW(log, EM_REPLACESEL, FALSE,
                                reinterpret_cast<LPARAM>(L""), kSendFlags, kSendTimeout,
                                &ignored);
            length = 0;
        }
        if (SendMessageTimeoutW(log, EM_SETSEL, static_cast<WPARAM>(length),
                                static_cast<LPARAM>(length), kSendFlags, kSendTimeout,
                                &ignored) == 0)
        {
            return;
        }
        std::wstring line(text);
        line += L"\r\n";
        SendMessageTimeoutW(log, EM_REPLACESEL, FALSE,
                            reinterpret_cast<LPARAM>(line.c_str()), kSendFlags,
                            kSendTimeout, &ignored);
    }

    bool IsSourceMain(const std::wstring& main_exe)
    {
        if (main_exe.empty())
        {
            return false;
        }
        const wchar_t* name = wcsrchr(main_exe.c_str(), L'\\');
        name = name != nullptr ? name + 1 : main_exe.c_str();
        return _wcsicmp(name, L"python.exe") == 0 ||
               _wcsicmp(name, L"pythonw.exe") == 0;
    }

    // 源码运行时主程序路径是 python.exe，直接 ShellExecute -r2/-r3 只会拉起
    // 一个空解释器；这种场景不自动重启，交给用户手动处理。旧版本 EXE
    // 被清理后路径也会失效，先确认文件仍存在再尝试拉起。
    bool CanRestartMain()
    {
        const std::wstring main_exe = MainExePath();
        if (main_exe.empty() || IsSourceMain(main_exe))
        {
            return false;
        }
        const DWORD attributes = GetFileAttributesW(main_exe.c_str());
        return attributes != INVALID_FILE_ATTRIBUTES &&
               (attributes & FILE_ATTRIBUTE_DIRECTORY) == 0;
    }

    // 上游失联对话框的 7 秒倒计时：倒计时归零按“重启主程序”处理。
    constexpr UINT kLostRestartButton = 1001;
    constexpr UINT kLostKillButton = 1002;
    constexpr UINT kLostCancelButton = 1003;
    constexpr UINT_PTR kLostCountdownTimer = 1;
    constexpr int kLostCountdownSeconds = 7;
    constexpr wchar_t kLostDialogClass[] = L"NeoJiYuTrainerLostDialog";

    LONG g_lost_dialog_choice = 0;
    int g_lost_countdown = kLostCountdownSeconds;
    HWND g_lost_restart_button = nullptr;
    bool g_lost_class_registered = false;

    void UpdateLostRestartButton()
    {
        if (g_lost_restart_button == nullptr || !IsWindow(g_lost_restart_button))
        {
            return;
        }
        wchar_t text[48] = {};
        swprintf_s(text, L"重启主程序 (%d)", g_lost_countdown);
        SetWindowTextW(g_lost_restart_button, text);
    }

    LRESULT CALLBACK LostDialogProc(HWND hwnd, UINT message, WPARAM wParam,
                                    LPARAM lParam)
    {
        switch (message)
        {
        case WM_TIMER:
            if (wParam == kLostCountdownTimer)
            {
                if (g_lost_countdown > 0)
                {
                    --g_lost_countdown;
                    UpdateLostRestartButton();
                }
                if (g_lost_countdown <= 0)
                {
                    // 上游在 7 秒后自动点“重启主程序”。
                    g_lost_dialog_choice = IDYES;
                    DestroyWindow(hwnd);
                }
            }
            return 0;
        case WM_COMMAND:
        {
            // 按钮 ID 是 1001/1002/1003，而 HandleHostLost 按 IDYES/IDNO/
            // IDCANCEL 判断；这里统一映射，手动点击三个按钮才会生效。
            const UINT id = LOWORD(wParam);
            if (id == kLostRestartButton)
                g_lost_dialog_choice = IDYES;
            else if (id == kLostKillButton)
                g_lost_dialog_choice = IDNO;
            else
                g_lost_dialog_choice = IDCANCEL;
            DestroyWindow(hwnd);
            return 0;
        }
        case WM_CLOSE:
            g_lost_dialog_choice = IDCANCEL;
            DestroyWindow(hwnd);
            return 0;
        case WM_DESTROY:
            KillTimer(hwnd, kLostCountdownTimer);
            PostQuitMessage(0);
            return 0;
        default:
            break;
        }
        return DefWindowProcW(hwnd, message, wParam, lParam);
    }

    // 与上游 VShowOutOfControlDlg 对应的三选一：重启主程序 / 结束学生端 /
    // 暂不处理。窗口建不起来（例如没有交互桌面）时退回系统 MessageBox。
    int AskHostLostChoice()
    {
        HINSTANCE instance = GetModuleHandleW(nullptr);
        if (!g_lost_class_registered)
        {
            WNDCLASSEXW window_class = {};
            window_class.cbSize = sizeof(window_class);
            window_class.style = CS_HREDRAW | CS_VREDRAW;
            window_class.lpfnWndProc = LostDialogProc;
            window_class.hInstance = instance;
            // IDI_WARNING / IDC_ARROW 在本工程未定义 UNICODE 宏时展开成 ANSI，
            // 这里用宽字符版的资源整数值，避免 Load*W 的参数类型不匹配。
            window_class.hIcon = LoadIconW(nullptr, MAKEINTRESOURCEW(32515));
            window_class.hCursor = LoadCursorW(nullptr, MAKEINTRESOURCEW(32512));
            window_class.hbrBackground = reinterpret_cast<HBRUSH>(COLOR_WINDOW + 1);
            window_class.lpszClassName = kLostDialogClass;
            g_lost_class_registered = RegisterClassExW(&window_class) != 0 ||
                                      GetLastError() == ERROR_CLASS_ALREADY_EXISTS;
        }
        if (!g_lost_class_registered)
        {
            return MessageBoxW(nullptr,
                               L"与主程序失去联系。\n\n"
                               L"是：重启主程序\n"
                               L"否：结束学生端进程\n"
                               L"取消：暂不处理",
                               L"NeoJiYuTrainer 防护警告",
                               MB_YESNOCANCEL | MB_ICONERROR | MB_TOPMOST);
        }
        g_lost_dialog_choice = 0;
        g_lost_countdown = kLostCountdownSeconds;
        g_lost_restart_button = nullptr;
        HWND window = CreateWindowExW(
            WS_EX_TOPMOST | WS_EX_DLGMODALFRAME, kLostDialogClass,
            L"NeoJiYuTrainer 防护警告",
            WS_POPUP | WS_CAPTION | WS_SYSMENU | WS_CLIPCHILDREN, CW_USEDEFAULT,
            CW_USEDEFAULT, 430, 210, nullptr, nullptr, instance, nullptr);
        if (window == nullptr)
        {
            return MessageBoxW(nullptr,
                               L"与主程序失去联系。\n\n"
                               L"是：重启主程序\n"
                               L"否：结束学生端进程\n"
                               L"取消：暂不处理",
                               L"NeoJiYuTrainer 防护警告",
                               MB_YESNOCANCEL | MB_ICONERROR | MB_TOPMOST);
        }
        HFONT font = static_cast<HFONT>(GetStockObject(DEFAULT_GUI_FONT));
        RECT work = {};
        SystemParametersInfoW(SPI_GETWORKAREA, 0, &work, 0);
        const int width = 430;
        const int height = 210;
        const int left = work.left + (work.right - work.left - width) / 2;
        const int top = work.top + (work.bottom - work.top - height) / 2;
        SetWindowPos(window, HWND_TOPMOST, left, top, width, height, SWP_SHOWWINDOW);
        HWND text = CreateWindowExW(
            0, L"STATIC",
            L"与主程序失去联系。\n\n"
            L"7 秒后将自动重启主程序；也可以立即选择结束学生端或暂不处理。",
            WS_CHILD | WS_VISIBLE | SS_LEFT, 24, 18, 382, 60, window, nullptr, instance,
            nullptr);
        SendMessageW(text, WM_SETFONT, reinterpret_cast<WPARAM>(font), TRUE);
        g_lost_restart_button = CreateWindowExW(
            0, L"BUTTON", L"重启主程序 (7)",
            WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_PUSHBUTTON, 24, 104, 140, 34,
            window, reinterpret_cast<HMENU>(static_cast<INT_PTR>(kLostRestartButton)),
            instance, nullptr);
        HWND kill = CreateWindowExW(
            0, L"BUTTON", L"结束学生端",
            WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_PUSHBUTTON, 172, 104, 110, 34,
            window, reinterpret_cast<HMENU>(static_cast<INT_PTR>(kLostKillButton)),
            instance, nullptr);
        HWND cancel = CreateWindowExW(
            0, L"BUTTON", L"暂不处理",
            WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_PUSHBUTTON, 290, 104, 110, 34,
            window, reinterpret_cast<HMENU>(static_cast<INT_PTR>(kLostCancelButton)),
            instance, nullptr);
        SendMessageW(g_lost_restart_button, WM_SETFONT, reinterpret_cast<WPARAM>(font),
                     TRUE);
        SendMessageW(kill, WM_SETFONT, reinterpret_cast<WPARAM>(font), TRUE);
        SendMessageW(cancel, WM_SETFONT, reinterpret_cast<WPARAM>(font), TRUE);
        SetFocus(g_lost_restart_button);
        SetTimer(window, kLostCountdownTimer, 1000, nullptr);
        MSG message = {};
        while (GetMessageW(&message, nullptr, 0, 0) > 0)
        {
            TranslateMessage(&message);
            DispatchMessageW(&message);
        }
        g_lost_restart_button = nullptr;
        return g_lost_dialog_choice != 0 ? g_lost_dialog_choice : IDCANCEL;
    }

    // 上游 VSendMessageBack 的失联分支：主程序窗口不见了才处理。
    // forceKill 位打开时直接 ShellExecute -r2 后自杀；否则弹三选一，
    // 倒计时归零按“重启主程序”处理。
    void HandleHostLost()
    {
        if (InterlockedCompareExchange(&g_disconnect_handled, 1, 0) != 0)
        {
            return;
        }
        GuardLog(L"与主程序失去联系", L'W');
        const std::wstring main_exe = MainExePath();
        if (HasReservedFlag(JIYU_GUARD_RESERVED_FORCE_KILL))
        {
            if (CanRestartMain())
            {
                const HINSTANCE launched =
                    ShellExecuteW(g_guard_hwnd, L"open", main_exe.c_str(), L"-r2",
                                  nullptr, SW_NORMAL);
                if (reinterpret_cast<INT_PTR>(launched) <= 32)
                {
                    GuardLog(L"强制重启时拉起主程序失败", L'W');
                }
            }
            ExitProcess(0);
        }
        const int choice = AskHostLostChoice();
        if (choice == IDYES)
        {
            if (CanRestartMain())
            {
                const HINSTANCE launched =
                    ShellExecuteW(g_guard_hwnd, L"open", main_exe.c_str(), L"-r3",
                                  nullptr, SW_NORMAL);
                if (reinterpret_cast<INT_PTR>(launched) > 32)
                {
                    InterlockedExchange(&g_disconnect_handled, 0);
                }
                else
                {
                    // 启动失败时保留已处理标记，否则看门狗每个周期都会再弹一次。
                    GuardLog(L"自动重启主程序失败，未复位失联处理标记", L'W');
                }
            }
            else
            {
                // 无法拉起主程序时同样保留标记，避免倒计时归零后无限重复弹窗；
                // 用户手动启动主程序后新宿主会重新接管并复位该标记。
                if (main_exe.empty())
                {
                    GuardLog(L"未记录主程序路径，未自动重启", L'W');
                }
                else if (IsSourceMain(main_exe))
                {
                    GuardLog(L"主程序是源码运行，未自动重启", L'W');
                }
                else
                {
                    GuardLog(L"主程序文件不存在，未自动重启", L'W');
                }
            }
        }
        else if (choice == IDNO)
        {
            ExitProcess(0);
        }
    }

    void SetGuardLight(int index, int state)
    {
        if (index < 0 || index >= 3)
        {
            return;
        }
        InterlockedExchange(&g_guard_lights[index].state, state);
        if (g_guard_hwnd == nullptr)
        {
            return;
        }
        HWND control = GetDlgItem(g_guard_hwnd, g_guard_lights[index].control);
        if (control == nullptr)
        {
            return;
        }
        wchar_t text[48] = {};
        swprintf_s(text, L"● %s", g_guard_lights[index].label);
        SetWindowTextW(control, text);
        InvalidateRect(control, nullptr, TRUE);
    }

    // 等价上游 VBoom（561-570 行）：先置停止位并拆状态窗口，再 ExitProcess。
    //
    // 这里刻意不拉起主程序：GetModuleFileNameW(nullptr) 拿到的是被注入进程
    // （StudentMain.exe）的路径，不是主程序路径，猜出来只会拉起错的目标。失联
    // 自动重启由 HandleHostLost 处理；DLL 这里只提供"被要求自杀"的能力。
    void BoomProcess(UINT exit_code = 0)
    {
        // 先置停止位：WM_DESTROY 看到后不再重建替代状态窗，等待循环能立即结束。
        InterlockedExchange(&g_guard_stop, 1);
        if (g_guard_hwnd != nullptr && IsWindow(g_guard_hwnd))
        {
            if (GetCurrentThreadId() == g_guard_thread_id)
            {
                DestroyWindow(g_guard_hwnd);
            }
            else
            {
                // DestroyWindow 只能由窗口所属线程调用，投递消息让它自己拆。
                PostMessageW(g_guard_hwnd, kGuardMessageDestroy, 0, 0);
                for (int wait = 0; wait < 100 && IsWindow(g_guard_hwnd); ++wait)
                {
                    Sleep(10);
                }
            }
        }
        ExitProcess(exit_code);
    }

    void SlideGuardWindowOut(HWND window)
    {
        RECT rc = {};
        GetWindowRect(window, &rc);
        SetWindowPos(window, 0, rc.left, -(rc.bottom - rc.top - 8), 0, 0,
                     SWP_NOZORDER | SWP_NOACTIVATE | SWP_NOSIZE);
    }

    void ApplyPolicySwitches()
    {
        HWND window = g_guard_hwnd;
        if (window == nullptr || !IsWindow(window))
        {
            return;
        }
        // SetTimer/KillTimer 要求窗口属于调用线程。JiyuGuardRefresh 可能由
        // 桌面端在新远程线程里调用，这里转投给状态窗线程执行。
        if (GetCurrentThreadId() != g_guard_thread_id)
        {
            PostMessageW(window, kGuardMessageApplyPolicy, 0, 0);
            return;
        }
        if (HasReservedFlag(JIYU_GUARD_RESERVED_NO_VIRUS_WINDOW))
        {
            ShowWindow(window, SW_HIDE);
        }
        else if (!IsWindowVisible(window))
        {
            // 之前因策略隐藏或滑出屏幕，策略关闭后拉回屏幕中央。
            SetWindowPos(window, 0, (ScreenWidth() - 360) / 2, 24, 0, 0,
                         SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE);
            ShowWindow(window, SW_SHOWNOACTIVATE);
        }
        if (HasReservedFlag(JIYU_GUARD_RESERVED_DISABLE_WATCHDOG))
        {
            KillTimer(window, kGuardTimerWatchDog);
        }
        else
        {
            SetTimer(window, kGuardTimerWatchDog, 6666, nullptr);
        }
    }

    void LayoutGuardControls(HWND window, int width)
    {
        const int margin = ScaleGuard(18);
        const int light_height = ScaleGuard(24);
        const int light_gap = ScaleGuard(30);
        for (int index = 0; index < 3; ++index)
        {
            HWND control =
                CreateWindowExW(0, L"STATIC", L"", WS_CHILD | WS_VISIBLE | SS_LEFT,
                                margin, ScaleGuard(14) + index * light_gap,
                                ScaleGuard(150), light_height, window,
                                reinterpret_cast<HMENU>(static_cast<INT_PTR>(
                                    g_guard_lights[index].control)),
                                g_module, nullptr);
            if (control != nullptr)
            {
                SetGuardFont(control);
            }
            SetGuardLight(index, kGuardLightGrey);
        }
        HWND hint = CreateWindowExW(
            0, L"STATIC", L"点击任意位置可拉回窗口", WS_CHILD | WS_VISIBLE | SS_LEFT,
            margin, ScaleGuard(108), ScaleGuard(220), ScaleGuard(20), window,
            reinterpret_cast<HMENU>(static_cast<INT_PTR>(kGuardStatusHint)), g_module,
            nullptr);
        HWND hide = CreateWindowExW(
            0, L"BUTTON", L"隐藏", WS_CHILD | WS_VISIBLE | BS_PUSHBUTTON,
            width - ScaleGuard(100), ScaleGuard(204), ScaleGuard(82), ScaleGuard(28),
            window, reinterpret_cast<HMENU>(static_cast<INT_PTR>(kGuardButtonHide)),
            g_module, nullptr);
        HWND minimize = CreateWindowExW(
            0, L"BUTTON", L"最小化", WS_CHILD | WS_VISIBLE | BS_PUSHBUTTON,
            width - ScaleGuard(280), ScaleGuard(204), ScaleGuard(82), ScaleGuard(28),
            window, reinterpret_cast<HMENU>(static_cast<INT_PTR>(kGuardButtonMinimize)),
            g_module, nullptr);
        HWND kill = CreateWindowExW(
            0, L"BUTTON", L"备用杀死", WS_CHILD | WS_VISIBLE | BS_PUSHBUTTON,
            width - ScaleGuard(190), ScaleGuard(204), ScaleGuard(82), ScaleGuard(28),
            window, reinterpret_cast<HMENU>(static_cast<INT_PTR>(kGuardButtonKill)),
            g_module, nullptr);
        HWND log = CreateWindowExW(
            0, L"EDIT", L"",
            WS_CHILD | WS_VISIBLE | WS_BORDER | WS_VSCROLL | ES_MULTILINE |
                ES_READONLY | ES_AUTOVSCROLL,
            margin, ScaleGuard(126), width - ScaleGuard(36), ScaleGuard(70), window,
            reinterpret_cast<HMENU>(static_cast<INT_PTR>(kGuardStatusLog)), g_module,
            nullptr);
        if (hint != nullptr)
        {
            SetGuardFont(hint);
        }
        if (hide != nullptr)
        {
            SetGuardFont(hide);
        }
        if (minimize != nullptr)
        {
            SetGuardFont(minimize);
        }
        if (kill != nullptr)
        {
            SetGuardFont(kill);
        }
        if (log != nullptr)
        {
            SetGuardFont(log);
        }
    }

    HWND CreateGuardWindowInstance()
    {
        const int width = 360;
        const int height = 240;
        const int x = (ScreenWidth() - width) / 2;
        // WS_EX_NOACTIVATE：点它不抢焦点、不影响被监视的课堂窗口；
        // WS_EX_APPWINDOW：给出任务栏按钮，最小化后能从任务栏恢复。
        return CreateWindowExW(WS_EX_TOPMOST | WS_EX_APPWINDOW | WS_EX_NOACTIVATE,
                               kGuardClass, kGuardTitle,
                               WS_POPUP | WS_CAPTION | WS_SYSMENU | WS_MINIMIZEBOX, x,
                               24, width, height, nullptr, nullptr, g_module, nullptr);
    }

    LRESULT CALLBACK GuardWindowProc(HWND window, UINT message, WPARAM wparam,
                                     LPARAM lparam)
    {
        switch (message)
        {
        case WM_CREATE:
        {
            g_guard_hwnd = window;
            SetWindowTextW(window, kGuardTitle);
            // 按窗口所在显示器的 DPI 缩放控件与字号，保证高 DPI 下不糊、不挤。
            g_guard_dpi_percent = static_cast<UINT>(
                MulDiv(100, static_cast<int>(QueryWindowDpi(window)), 96));
            BuildGuardFont();
            for (int index = 0; index < 3; ++index)
            {
                if (g_guard_brushes[index] == nullptr)
                {
                    g_guard_brushes[index] = CreateSolidBrush(kGuardBackColors[index]);
                }
            }
            RECT rc = {};
            GetClientRect(window, &rc);
            LayoutGuardControls(window, rc.right > 0 ? rc.right : ScaleGuard(360));
            SetTimer(window, kGuardTimerWatchDog, 6666, nullptr);
            SetTimer(window, kGuardTimerAutoHide, 2600, nullptr);
            return 0;
        }
        case WM_DPICHANGED:
        {
            // 拖到另一块不同缩放的显示器：重算比例、换字号、挪控件。
            g_guard_dpi_percent =
                static_cast<UINT>(MulDiv(100, static_cast<int>(HIWORD(wparam)), 96));
            if (g_guard_dpi_percent < 50)
            {
                g_guard_dpi_percent = 50;
            }
            if (g_guard_dpi_percent > 500)
            {
                g_guard_dpi_percent = 500;
            }
            BuildGuardFont();
            RECT rc = {};
            GetClientRect(window, &rc);
            RepositionGuardControls(window, rc.right > 0 ? rc.right : ScaleGuard(360));
            return 0;
        }
        case WM_CTLCOLORSTATIC:
        {
            HWND control = reinterpret_cast<HWND>(lparam);
            if (control == nullptr)
            {
                break;
            }
            const int id = GetDlgCtrlID(control);
            for (int index = 0; index < 3; ++index)
            {
                if (g_guard_lights[index].control != id)
                {
                    continue;
                }
                const int state = static_cast<int>(
                    InterlockedCompareExchange(&g_guard_lights[index].state, 0, 0));
                const int safe_state = (state >= 0 && state <= 2) ? state : 0;
                HDC dc = reinterpret_cast<HDC>(wparam);
                SetTextColor(dc, kGuardTextColors[safe_state]);
                SetBkColor(dc, kGuardBackColors[safe_state]);
                if (g_guard_brushes[safe_state] == nullptr)
                {
                    g_guard_brushes[safe_state] =
                        CreateSolidBrush(kGuardBackColors[safe_state]);
                }
                return reinterpret_cast<LRESULT>(g_guard_brushes[safe_state]);
            }
            break;
        }
        case WM_COMMAND:
        {
            if (LOWORD(wparam) == kGuardButtonHide)
            {
                SlideGuardWindowOut(window);
                return 0;
            }
            if (LOWORD(wparam) == kGuardButtonMinimize)
            {
                // 与标题栏最小化一致；窗口带 WS_EX_APPWINDOW，可从任务栏恢复。
                ShowWindow(window, SW_MINIMIZE);
                return 0;
            }
            if (LOWORD(wparam) == kGuardButtonKill)
            {
                if (MessageBoxW(window, L"确定结束学生端进程吗？",
                                L"NeoJiYuTrainer - 提示",
                                MB_YESNO | MB_ICONEXCLAMATION | MB_TOPMOST) == IDYES)
                {
                    ExitProcess(0);
                }
                return 0;
            }
            break;
        }
        case WM_SYSCOMMAND:
        {
            // 关闭按钮只把状态窗滑出屏幕，方便从托盘/热键恢复；不销毁
            // 窗口，否则宿主卸载前找不到窗口，会误判模块也无需清理。
            if ((wparam & 0xFFF0) == SC_CLOSE)
            {
                SlideGuardWindowOut(window);
                return 0;
            }
            break;
        }
        case WM_LBUTTONDOWN:
        {
            RECT rc = {};
            GetWindowRect(window, &rc);
            if (rc.top < 0)
            {
                SetWindowPos(window, 0, rc.left, 0, 0, 0,
                             SWP_NOZORDER | SWP_NOACTIVATE | SWP_NOSIZE);
            }
            else
            {
                ReleaseCapture();
                SendMessageW(window, WM_NCLBUTTONDOWN, HTCAPTION, 0);
            }
            return 0;
        }
        case WM_COPYDATA:
        {
            PCOPYDATASTRUCT data = reinterpret_cast<PCOPYDATASTRUCT>(lparam);
            bool accepted = false;
            if (data != nullptr && data->dwData == kGuardCopyDataMagic &&
                data->lpData != nullptr && data->cbData >= sizeof(wchar_t) &&
                data->cbData <= 4096 * sizeof(wchar_t))
            {
                std::wstring text(reinterpret_cast<const wchar_t*>(data->lpData),
                                  data->cbData / sizeof(wchar_t));
                const size_t end = text.find(L'\0');
                if (end != std::wstring::npos)
                {
                    text.resize(end);
                }
                std::wstring payload;
                if (AuthorizeHostMessage(wparam, text, payload))
                {
                    HandleHostMessage(payload);
                    accepted = true;
                }
            }
            return accepted ? TRUE : FALSE;
        }
        case WM_TIMER:
        {
            if (wparam == kGuardTimerAutoHide)
            {
                // 只跑一次：滑出屏幕顶部，然后按策略决定是否直接隐藏 / 关看门狗。
                KillTimer(window, kGuardTimerAutoHide);
                SlideGuardWindowOut(window);
                if (HasReservedFlag(JIYU_GUARD_RESERVED_NO_VIRUS_WINDOW))
                {
                    ShowWindow(window, SW_HIDE);
                }
                if (HasReservedFlag(JIYU_GUARD_RESERVED_DISABLE_WATCHDOG))
                {
                    KillTimer(window, kGuardTimerWatchDog);
                }
                return 0;
            }
            if (wparam == kGuardTimerWatchDog)
            {
                // 对齐上游：wdCount 到 32768 回到 1，再写心跳并闪运行灯。
                // 不能写 0：心跳值 0 专表示防护已停止，宿主会误判掉线。
                LONG count = InterlockedIncrement(&g_guard_wd_count);
                if (count > 32768)
                {
                    InterlockedExchange(&g_guard_wd_count, 1);
                    count = 1;
                }
                WriteHeartbeat(static_cast<unsigned int>(count));
                wchar_t wcd[32] = {};
                swprintf_s(wcd, L"wcd:%ld", count);
                SendHostMessage(wcd);
                if (InterlockedCompareExchange(&g_host_seen, 0, 0) != 0 &&
                    FindHostWindow() == nullptr)
                {
                    HandleHostLost();
                }
                if (g_heartbeat == nullptr)
                {
                    // 心跳通道建不起来时按红灯提示，不再闪绿。
                    SetGuardLight(0, kGuardLightRed);
                }
                else
                {
                    SetGuardLight(0, kGuardLightGreen);
                    SetTimer(window, kGuardTimerLightDelay, 1000, nullptr);
                }
                const bool locked = InterlockedCompareExchange(&g_locked, 0, 0) != 0;
                const bool fake_full =
                    InterlockedCompareExchange(&g_jiyu_fake_full, 0, 0) != 0;
                SetGuardLight(1, locked
                                     ? (fake_full ? kGuardLightGreen : kGuardLightRed)
                                     : kGuardLightGrey);
                SetGuardLight(2, fake_full ? kGuardLightGreen : kGuardLightGrey);
                return 0;
            }
            if (wparam == kGuardTimerLightDelay)
            {
                // 绿灯闪一下回落灰色，等下一次看门狗心跳。
                KillTimer(window, kGuardTimerLightDelay);
                if (g_heartbeat != nullptr)
                {
                    SetGuardLight(0, kGuardLightGrey);
                }
                return 0;
            }
            break;
        }
        case kGuardMessageApplyPolicy:
            ApplyPolicySwitches();
            return 0;
        case kGuardMessageHostReady:
            if (InterlockedCompareExchange(&g_installed, 0, 0) != 0)
            {
                SendHostMessage(L"hkb:succ");
            }
            return 0;
        case WM_DISPLAYCHANGE:
            // 分辨率/显示器变化后刷新缓存，窗口定位钩子才能继续识别全屏。
            RefreshScreenMetrics();
            break;
        case kGuardMessageDestroy:
            DestroyWindow(window);
            return 0;
        case WM_DESTROY:
            KillTimer(window, kGuardTimerWatchDog);
            KillTimer(window, kGuardTimerAutoHide);
            KillTimer(window, kGuardTimerLightDelay);
            for (int index = 0; index < 3; ++index)
            {
                if (g_guard_brushes[index] != nullptr)
                {
                    DeleteObject(g_guard_brushes[index]);
                    g_guard_brushes[index] = nullptr;
                }
            }
            g_guard_hwnd = nullptr;
            // 主动停止（stop=1）时由拥有线程销毁伪桌面；外部 DestroyWindow
            // 会重建状态窗，此时钩子仍在工作，不能拆掉伪桌面。
            if (InterlockedCompareExchange(&g_guard_stop, 0, 0) != 0 &&
                g_fake_desktop != nullptr)
            {
                DestroyWindow(g_fake_desktop);
                g_fake_desktop = nullptr;
            }
            // 外部进程 DestroyWindow 时重建状态窗，保证宿主仍能通过
            // hk:ckend 正常卸载；只有主动停止/卸载才退出消息循环。
            if (InterlockedCompareExchange(&g_guard_stop, 0, 0) == 0 && g_installed)
            {
                HWND replacement = CreateGuardWindowInstance();
                if (replacement != nullptr)
                {
                    g_guard_hwnd = replacement;
                    ShowWindow(replacement, SW_SHOWNOACTIVATE);
                    return 0;
                }
            }
            PostQuitMessage(0);
            return 0;
        default:
            break;
        }
        return DefWindowProcW(window, message, wparam, lparam);
    }

    bool RegisterGuardClass()
    {
        // 重新安装时状态窗线程会重建窗口；不能只信缓存的布尔值，若窗口类
        // 已随旧窗口线程消失会报 1407，这里每次尝试注册并接受已存在。
        WNDCLASSEXW window_class = {};
        window_class.cbSize = sizeof(window_class);
        window_class.lpfnWndProc = GuardWindowProc;
        window_class.hInstance = g_module;
        window_class.hCursor = LoadCursorW(nullptr, MAKEINTRESOURCEW(32512));
        window_class.hbrBackground = reinterpret_cast<HBRUSH>(COLOR_WINDOW + 1);
        window_class.lpszClassName = kGuardClass;
        if (RegisterClassExW(&window_class) == 0 &&
            GetLastError() != ERROR_CLASS_ALREADY_EXISTS)
        {
            return false;
        }
        return true;
    }

    DWORD WINAPI GuardWindowThread(LPVOID parameter)
    {
        (void)parameter;
        // 只把本线程标成 Per-Monitor V2 感知：窗口按真实像素布局，不被系统位图拉伸，
        // 也不影响宿主进程 StudentMain.exe 自己的 DPI 设置。
        EnableThreadDpiAwareness();
        if (!RegisterGuardClass())
        {
            GuardLog(L"状态窗窗口类注册失败，防护以降级模式运行", L'W');
            return 0;
        }
        // 伪桌面必须由常驻的消息线程创建：窗口属于创建线程，注入线程在
        // LoadLibraryW 返回后就退出了，它创建的窗口会立刻被系统销毁。
        g_fake_desktop = CreateFakeDesktop();
        HWND window = CreateGuardWindowInstance();
        if (window == nullptr)
        {
            const DWORD error = GetLastError();
            if (g_fake_desktop != nullptr)
            {
                DestroyWindow(g_fake_desktop);
                g_fake_desktop = nullptr;
            }
            wchar_t message[96] = {};
            swprintf_s(message, L"状态窗创建失败（错误 %lu），防护以降级模式运行",
                       error);
            GuardLog(message);
            return 0;
        }
        ShowWindow(window, SW_SHOWNOACTIVATE);
        if (InterlockedExchange(&g_host_succ_pending, 0) != 0)
        {
            // 用自定义消息在消息循环启动后补发成功通知，避免窗口线程在
            // 进入 GetMessage 之前和宿主的同步通知互相等待超时。
            PostMessageW(window, kGuardMessageHostReady, 0, 0);
        }

        MSG message = {};
        while (InterlockedCompareExchange(&g_guard_stop, 0, 0) == 0 &&
               GetMessageW(&message, nullptr, 0, 0) > 0)
        {
            TranslateMessage(&message);
            DispatchMessageW(&message);
        }
        if (g_fake_desktop != nullptr)
        {
            DestroyWindow(g_fake_desktop);
            g_fake_desktop = nullptr;
        }
        return 0;
    }

    bool StartGuardWindow()
    {
        if (g_guard_thread != nullptr)
        {
            // 上一次 Stop 超时：线程已自行退出就清掉句柄重来，仍在运行
            // 则不能假装窗口已就绪。
            if (WaitForSingleObject(g_guard_thread, 0) != WAIT_OBJECT_0)
            {
                return false;
            }
            CloseHandle(g_guard_thread);
            g_guard_thread = nullptr;
            g_guard_thread_id = 0;
        }
        InterlockedExchange(&g_guard_stop, 0);
        g_guard_thread =
            CreateThread(nullptr, 0, GuardWindowThread, nullptr, 0, &g_guard_thread_id);
        if (g_guard_thread == nullptr)
        {
            g_guard_thread_id = 0;
            return false;
        }
        // 不在这里等窗口就绪：注入路径的安装通常发生在 DllMain/加载器锁
        // 内，窗口线程要等 DllMain 返回才能建窗口；等待只会白耗 3 秒并把
        // “稍后创建成功”误报成失败。钩子不依赖伪桌面，晚几百毫秒无影响。
        return true;
    }

    bool StopGuardWindow()
    {
        if (g_guard_thread == nullptr)
        {
            return true;
        }
        InterlockedExchange(&g_guard_stop, 1);
        if (g_guard_hwnd != nullptr && IsWindow(g_guard_hwnd))
        {
            PostMessageW(g_guard_hwnd, kGuardMessageDestroy, 0, 0);
        }
        const bool self =
            g_guard_thread_id != 0 && g_guard_thread_id == GetCurrentThreadId();
        if (g_guard_thread_id != 0)
        {
            PostThreadMessageW(g_guard_thread_id, WM_QUIT, 0, 0);
        }
        // hk:ckend 就在状态窗线程里执行卸载，等待自己会白白耗满 3 秒；
        // 返回后该线程会自行退出。
        const bool stopped =
            self || WaitForSingleObject(g_guard_thread, 3000) == WAIT_OBJECT_0;
        if (stopped)
        {
            CloseHandle(g_guard_thread);
            g_guard_thread = nullptr;
            g_guard_thread_id = 0;
        }
        // 超时保留线程句柄和线程 id，供宿主继续等待；但不能再让其它线程
        // 向卡住的窗口发消息。
        g_guard_hwnd = nullptr;
        return stopped;
    }

    // ---------------------------------------------------------------------------
    // 远程命令共享内存通道（保留给无人值守/无会话场景）
    // ---------------------------------------------------------------------------

    bool ReadIniBool(const wchar_t* key, bool default_value)
    {
        const std::wstring ini_path = IniPath();
        if (ini_path.empty())
        {
            return default_value;
        }
        wchar_t buffer[32] = {};
        GetPrivateProfileStringW(L"JTSettings", key, default_value ? L"TRUE" : L"FALSE",
                                 buffer, 32, ini_path.c_str());
        return _wcsicmp(buffer, L"TRUE") == 0 || _wcsicmp(buffer, L"1") == 0 ||
               _wcsicmp(buffer, L"YES") == 0 || _wcsicmp(buffer, L"ON") == 0 ||
               _wcsicmp(buffer, L"是") == 0;
    }

    bool ReadPolicyFromIni(unsigned int& flags, unsigned int& reserved)
    {
        const std::wstring ini_path = IniPath();
        if (ini_path.empty() ||
            GetFileAttributesW(ini_path.c_str()) == INVALID_FILE_ATTRIBUTES)
        {
            return false;
        }
        // 与上游 VInitSettings 同一组键、同一套默认值，INI 是策略的唯一事实源：
        // 桌面端不在、设置改过或学生端重启时，DLL 都能按最新设置工作。
        flags = 0;
        if (!ReadIniBool(L"AllowMonitor", true))
        {
            flags |= JIYU_GUARD_ANTI_MONITOR;
        }
        if (!ReadIniBool(L"AllowControl", false))
        {
            flags |= JIYU_GUARD_ANTI_CONTROL;
        }
        if (ReadIniBool(L"ProhibitCloseWindow", true))
        {
            flags |= JIYU_GUARD_BLOCK_CLOSE;
        }
        if (ReadIniBool(L"ProhibitKillProcess", true))
        {
            flags |= JIYU_GUARD_BLOCK_TERMINATE;
        }
        reserved = 0;
        if (ReadIniBool(L"AutoForceKill", false))
        {
            reserved |= JIYU_GUARD_RESERVED_FORCE_KILL;
        }
        if (ReadIniBool(L"DoNotShowVirusWindow", true))
        {
            reserved |= JIYU_GUARD_RESERVED_NO_VIRUS_WINDOW;
        }
        if (ReadIniBool(L"ForceDisableWatchDog", false))
        {
            reserved |= JIYU_GUARD_RESERVED_DISABLE_WATCHDOG;
        }
        if (ReadIniBool(L"AllowAllRunOp", false))
        {
            reserved |= JIYU_GUARD_RESERVED_ALLOW_RUN;
        }
        if (ReadIniBool(L"BandAllRunOp", true))
        {
            reserved |= JIYU_GUARD_RESERVED_BAND_ALL_RUN;
        }
        if (ReadIniBool(L"UserSelfProtect", false))
        {
            reserved |= JIYU_GUARD_RESERVED_SELF_PROTECT;
        }
        return true;
    }

    bool ReadPolicyFromShared(unsigned int& flags, unsigned int& reserved)
    {
        wchar_t name[64] = {};
        swprintf_s(name, L"Local\\JiyuGuardPolicy_%lu", GetCurrentProcessId());
        HANDLE mapping = OpenFileMappingW(FILE_MAP_READ, FALSE, name);
        if (mapping == nullptr)
        {
            return false;
        }
        bool valid = false;
        auto* policy = static_cast<JiyuGuardPolicy*>(
            MapViewOfFile(mapping, FILE_MAP_READ, 0, 0, sizeof(JiyuGuardPolicy)));
        if (policy != nullptr)
        {
            if (policy->magic == JIYU_GUARD_POLICY_MAGIC &&
                policy->version == JIYU_GUARD_POLICY_VERSION)
            {
                flags = policy->flags;
                reserved = policy->reserved;
                valid = true;
            }
            UnmapViewOfFile(policy);
        }
        CloseHandle(mapping);
        return valid;
    }

    void ReadPolicy()
    {
        // 默认值与 Python 的 DEFAULT_GUARD_FLAGS / guard_extend 一致：允许监视、
        // 禁止控制/关窗/结束进程，静默拒绝教师程序。两份来源都读不到时才使用。
        unsigned int flags = JIYU_GUARD_ANTI_CONTROL | JIYU_GUARD_BLOCK_CLOSE |
                             JIYU_GUARD_BLOCK_TERMINATE;
        unsigned int reserved =
            JIYU_GUARD_RESERVED_NO_VIRUS_WINDOW | JIYU_GUARD_RESERVED_BAND_ALL_RUN;
        unsigned int shared_flags = 0;
        unsigned int shared_reserved = 0;
        const bool shared = ReadPolicyFromShared(shared_flags, shared_reserved);
        unsigned int source = JIYU_GUARD_POLICY_SOURCE_NONE;
        if (ReadPolicyFromIni(flags, reserved))
        {
            source = JIYU_GUARD_POLICY_SOURCE_INI;
        }
        else if (shared)
        {
            flags = shared_flags;
            reserved = shared_reserved;
            source = JIYU_GUARD_POLICY_SOURCE_SHARED;
        }
        if (g_helper_mode)
        {
            // 宿主为自保护自动注入助手时会在共享策略里置位该标志；
            // 命令行按上游方式显式注入的助手没有该标志，仍安装完整子集。
            g_self_protect_only =
                shared &&
                (shared_reserved & JIYU_GUARD_RESERVED_HELPER_SELF_PROTECT_ONLY) != 0;
        }
        // 设置里关掉 BandAllRunOp 后，确认框里勾过的“拒绝全部”会话覆盖
        // 必须一起清掉，否则界面开关改了也永远不再弹确认框。上游在
        // hk:reset 重读 VInitSettings 时同样会覆盖这个会话位。
        if ((reserved & JIYU_GUARD_RESERVED_BAND_ALL_RUN) == 0)
        {
            InterlockedExchange(&g_band_all_run_override, 0);
        }
        const bool changed =
            flags !=
                static_cast<unsigned int>(InterlockedCompareExchange(&g_flags, 0, 0)) ||
            reserved != static_cast<unsigned int>(
                            InterlockedCompareExchange(&g_policy_reserved, 0, 0)) ||
            static_cast<LONG>(source) !=
                InterlockedCompareExchange(&g_policy_source, 0, 0);
        if (changed)
        {
            InterlockedExchange(&g_flags, static_cast<LONG>(flags));
            InterlockedExchange(&g_policy_reserved, static_cast<LONG>(reserved));
            InterlockedExchange(&g_policy_source, static_cast<LONG>(source));
            const wchar_t* source_name = source == JIYU_GUARD_POLICY_SOURCE_INI ? L"INI"
                                         : source == JIYU_GUARD_POLICY_SOURCE_SHARED
                                             ? L"共享内存"
                                             : L"默认";
            wchar_t text[160] = {};
            swprintf_s(text, L"策略已更新：flags=0x%X，reserved=0x%X，来源=%s", flags,
                       reserved, source_name);
            GuardLog(text);
        }
        RefreshSelfProtectPid();
        ApplyPolicySwitches();
        WriteGuardStatus();
    }

    bool EnsureRemoteChannel()
    {
        if (InterlockedCompareExchange(&g_remote_shutdown, 0, 0) != 0)
        {
            return false;
        }
        if (g_remote_header != nullptr)
        {
            return true;
        }
        wchar_t name[64] = {};
        swprintf_s(name, L"Local\\JiyuGuardRemote_%lu", GetCurrentProcessId());
        g_remote_mapping = OpenFileMappingW(FILE_MAP_ALL_ACCESS, FALSE, name);
        if (g_remote_mapping == nullptr)
        {
            g_remote_mapping =
                CreateFileMappingW(INVALID_HANDLE_VALUE, nullptr, PAGE_READWRITE, 0,
                                   JiyuGuardRemoteSize(), name);
        }
        if (g_remote_mapping == nullptr)
        {
            return false;
        }
        auto* view = static_cast<unsigned char*>(
            MapViewOfFile(g_remote_mapping, FILE_MAP_ALL_ACCESS, 0, 0, 0));
        if (view == nullptr)
        {
            CloseHandle(g_remote_mapping);
            g_remote_mapping = nullptr;
            return false;
        }
        MEMORY_BASIC_INFORMATION region = {};
        if (VirtualQuery(view, &region, sizeof(region)) == 0 ||
            region.RegionSize < JiyuGuardRemoteSize())
        {
            GuardLog(L"远程命令共享内存尺寸不足，拒绝使用", L'W');
            UnmapViewOfFile(view);
            CloseHandle(g_remote_mapping);
            g_remote_mapping = nullptr;
            return false;
        }
        g_remote_header = reinterpret_cast<JiyuGuardRemoteHeader*>(view);
        g_remote_entries = reinterpret_cast<JiyuGuardRemoteEntry*>(
            view + sizeof(JiyuGuardRemoteHeader));
        // 每次重新安装都从空槽位开始：其他进程可能仍持有旧映射句柄，
        // 不能把上一次卸载前的待确认命令留给新会话。
        ZeroMemory(view, JiyuGuardRemoteSize());
        g_remote_header->magic = JIYU_GUARD_REMOTE_MAGIC;
        g_remote_header->version = JIYU_GUARD_REMOTE_VERSION;
        g_remote_header->slots = JIYU_GUARD_REMOTE_SLOTS;
        g_remote_header->reserved = 0;
        return true;
    }

    void CloseRemoteChannel()
    {
        InterlockedExchange(&g_remote_shutdown, 1);
        // 先拒绝所有仍挂起的请求，让等待用户确认的钩子线程尽快退出；
        // 否则它们会占着 g_remote_users 让卸载一直等到超时。
        if (g_remote_entries != nullptr)
        {
            for (unsigned int index = 0; index < JIYU_GUARD_REMOTE_SLOTS; ++index)
            {
                JiyuGuardRemoteEntry* entry = &g_remote_entries[index];
                const LONG state = InterlockedCompareExchange(&entry->state, 0, 0);
                if (state == JIYU_GUARD_REMOTE_PENDING)
                {
                    // 先写代号再改状态，与桌面端回写顺序一致。
                    entry->resolve_generation = entry->generation;
                    MemoryBarrier();
                    InterlockedCompareExchange(&entry->state, JIYU_GUARD_REMOTE_DENY,
                                               JIYU_GUARD_REMOTE_PENDING);
                }
            }
        }
        // 等待所有正在轮询槽位的线程退出（每 25ms 检查一次关停位），
        // 最长 3 秒；超时说明线程被挂起，保留下映射交给进程退出回收。
        for (int wait = 0;
             wait < 300 && InterlockedCompareExchange(&g_remote_users, 0, 0) != 0;
             ++wait)
        {
            Sleep(10);
        }
        if (InterlockedCompareExchange(&g_remote_users, 0, 0) != 0)
        {
            GuardLog(L"远程命令通道仍有线程在读取，保留映射等待进程退出", L'W');
            return;
        }
        if (g_remote_header != nullptr)
        {
            UnmapViewOfFile(g_remote_header);
            g_remote_header = nullptr;
            g_remote_entries = nullptr;
        }
        if (g_remote_mapping != nullptr)
        {
            CloseHandle(g_remote_mapping);
            g_remote_mapping = nullptr;
        }
    }

    bool RequestRemoteCommand(LPCWSTR application, LPCWSTR command_line)
    {
        // 上游没有“监控总开关”：CreateProcess/WinExec 钩子始终生效，确认框
        // 起不来时才落到共享内存兜底。这里不再检查 JIYU_GUARD_BLOCK_REMOTE。
        if (InterlockedCompareExchange(&g_remote_shutdown, 0, 0) != 0)
        {
            SetLastError(ERROR_ACCESS_DENIED);
            return false;
        }
        InterlockedIncrement(&g_remote_users);
        struct RemoteUserRelease
        {
            ~RemoteUserRelease()
            {
                InterlockedDecrement(&g_remote_users);
            }
        } user_release;
        if (!EnsureRemoteChannel())
        {
            SetLastError(ERROR_ACCESS_DENIED);
            return false;
        }
        wchar_t text[JIYU_GUARD_REMOTE_COMMAND_CHARS] = {};
        if (application != nullptr && *application != L'\0')
        {
            wcsncpy_s(text, application, _TRUNCATE);
        }
        if (command_line != nullptr && *command_line != L'\0')
        {
            if (text[0] != L'\0')
            {
                wcsncat_s(text, L" ", _TRUNCATE);
            }
            wcsncat_s(text, command_line, _TRUNCATE);
        }
        if (text[0] == L'\0')
        {
            return true;
        }

        JiyuGuardRemoteEntry* slot = nullptr;
        for (unsigned int index = 0; index < JIYU_GUARD_REMOTE_SLOTS; ++index)
        {
            JiyuGuardRemoteEntry* candidate = &g_remote_entries[index];
            // 先占 RESERVED，写完命令内容再发布 PENDING，避免桌面端读到
            // 上一条命令或半截内容。
            if (InterlockedCompareExchange(
                    &candidate->state, JIYU_GUARD_REMOTE_RESERVED,
                    JIYU_GUARD_REMOTE_EMPTY) == JIYU_GUARD_REMOTE_EMPTY)
            {
                slot = candidate;
                break;
            }
        }
        if (slot == nullptr)
        {
            SetLastError(ERROR_ACCESS_DENIED);
            return false;
        }

        const LONG generation = InterlockedIncrement(&g_remote_generation);
        slot->process_id = GetCurrentProcessId();
        slot->command_length = 0;
        wcsncpy_s(slot->command, text, _TRUNCATE);
        slot->command_length = static_cast<unsigned int>(wcslen(slot->command));
        slot->generation = static_cast<unsigned int>(generation);
        slot->resolve_generation = 0;
        MemoryBarrier();
        InterlockedExchange(&slot->state, JIYU_GUARD_REMOTE_PENDING);

        const DWORD started = GetTickCount();
        while (GetTickCount() - started < 30000)
        {
            if (InterlockedCompareExchange(&g_remote_shutdown, 0, 0) != 0)
            {
                break;
            }
            const LONG state = slot->state;
            MemoryBarrier();
            if (state == JIYU_GUARD_REMOTE_ALLOW || state == JIYU_GUARD_REMOTE_DENY)
            {
                // 旧对话框的决定可能写在复用后的槽位上；只接受与本次请求
                // generation 匹配的回写。
                if (slot->generation != static_cast<unsigned int>(generation) ||
                    slot->resolve_generation != static_cast<unsigned int>(generation))
                {
                    Sleep(25);
                    continue;
                }
                InterlockedExchange(&slot->state, JIYU_GUARD_REMOTE_EMPTY);
                if (state == JIYU_GUARD_REMOTE_ALLOW)
                {
                    return true;
                }
                SetLastError(ERROR_ACCESS_DENIED);
                return false;
            }
            Sleep(25);
        }
        // 桌面端可能刚好把 PENDING 回写成 ALLOW/DENY，单次 CAS 失败会留下
        // 非空槽位；有界重试直到清空、代号变化或槽位被其他请求复用。
        for (int attempt = 0; attempt < 40; ++attempt)
        {
            const LONG current = slot->state;
            if (current == JIYU_GUARD_REMOTE_EMPTY ||
                slot->generation != static_cast<unsigned int>(generation))
            {
                break;
            }
            if (InterlockedCompareExchange(&slot->state, JIYU_GUARD_REMOTE_EMPTY,
                                           current) == current)
            {
                break;
            }
        }
        SetLastError(ERROR_ACCESS_DENIED);
        return false;
    }

    // 对话框优先；没有会话（对话框线程未起来）时才走共享内存。
    bool ConfirmOrRemote(const std::wstring& path, const std::wstring& params)
    {
        // 上游 allowAllRunOp：开关打开后直接放行，连确认框都不弹。
        if (HasReservedFlag(JIYU_GUARD_RESERVED_ALLOW_RUN))
        {
            return true;
        }
        const ConfirmDecision decision = ShowCommandConfirm(path, params);
        if (decision == kConfirmUnavailable)
        {
            return RequestRemoteCommand(path.c_str(), params.c_str());
        }
        return decision != kConfirmDeny;
    }

    // ---------------------------------------------------------------------------
    // 进程启动判定
    // ---------------------------------------------------------------------------

    std::wstring FirstCommandToken(const std::wstring& command_line)
    {
        size_t begin = command_line.find_first_not_of(L" \t");
        if (begin == std::wstring::npos)
        {
            return std::wstring();
        }
        if (command_line[begin] == L'"')
        {
            const size_t end = command_line.find(L'"', begin + 1);
            return command_line.substr(begin + 1, end == std::wstring::npos
                                                      ? std::wstring::npos
                                                      : end - begin - 1);
        }
        size_t end = begin;
        while (end < command_line.size() && command_line[end] != L' ' &&
               command_line[end] != L'\t')
        {
            ++end;
        }
        return command_line.substr(begin, end - begin);
    }

    std::wstring ResolveExecutablePath(LPCWSTR application, LPCWSTR command_line)
    {
        const std::wstring app = application != nullptr ? application : L"";
        const std::wstring command = command_line != nullptr ? command_line : L"";
        if (!app.empty() && GetFileAttributesW(app.c_str()) != INVALID_FILE_ATTRIBUTES)
        {
            return app;
        }
        const std::wstring token = FirstCommandToken(command);
        if (!token.empty() &&
            GetFileAttributesW(token.c_str()) != INVALID_FILE_ATTRIBUTES)
        {
            return token;
        }
        if (!app.empty())
        {
            return app;
        }
        return token;
    }

    std::wstring ExecutableBaseName(const std::wstring& lower_path)
    {
        const size_t slash = lower_path.find_last_of(L"\\/");
        return slash == std::wstring::npos ? lower_path : lower_path.substr(slash + 1);
    }

    bool IsOwnExecutable(const std::wstring& lower_path)
    {
        wchar_t path[MAX_PATH * 2] = {};
        const DWORD length = GetModuleFileNameW(nullptr, path, _countof(path));
        if (length == 0 || length >= _countof(path))
        {
            return false;
        }
        const std::wstring current = ToLowerString(
            NormalizePath(std::wstring(path, static_cast<size_t>(length))));
        const std::wstring candidate =
            ToLowerString(NormalizePath(std::wstring(lower_path)));
        return !current.empty() && current == candidate;
    }

    bool IsBenignProcess(const std::wstring& lower_path)
    {
        const std::wstring name = ExecutableBaseName(lower_path);
        // 上游按小写路径子串放行这些程序；本项目改名后仍要包含
        // NeoJiYuTrainer.exe / _debug / 带版本后缀的 EXE（失联后由本程序重启）。
        if (name.find(L"jiyutrainer") != std::wstring::npos ||
            name == L"explorer.exe" || name == L"sogouinput.exe" ||
            name == L"sogoucloud.exe" || name == L"sogoutsf.exe" ||
            name == L"sgtool.exe" || name == L"sogou.exe" ||
            name == L"baidupinyin.exe" || name == L"baiduime.exe" ||
            name == L"imebroker.exe" || name == L"chsime.exe")
        {
            return true;
        }
        // 输入法组件常位于安装目录子进程且文件名与主程序不同，按上游
        // 思路用路径片段识别 SogouInput / BaiduPinyin / InputMethod / IME。
        return lower_path.find(L"sogouinput") != std::wstring::npos ||
               lower_path.find(L"baidupinyin") != std::wstring::npos ||
               lower_path.find(L"\\inputmethod\\") != std::wstring::npos ||
               lower_path.find(L"\\ime\\") != std::wstring::npos ||
               lower_path.find(L"explorer.exe") != std::wstring::npos;
    }

    std::wstring TruncateForLog(const std::wstring& text, size_t limit)
    {
        return text.size() <= limit ? text : text.substr(0, limit) + L"…";
    }

    void LogProcessDecision(const std::wstring& path, const std::wstring& params,
                            const wchar_t* api, const wchar_t* decision)
    {
        // 静默拒绝过去不留痕迹，真机上没法判断“钩子到底看到命令没有”。
        // 每次评估都写一行（API、路径与参数截断），状态窗和 Guard-<pid>.log
        // 都能查；API 一栏能直接区分命令走的是 CreateProcessW 还是 AsUser。
        std::wstring text = L"远程命令（";
        text += api != nullptr ? api : L"未知 API";
        text += L"）：";
        text += TruncateForLog(path.empty() ? L"(unknown)" : path, 300);
        if (!params.empty() && params != path)
        {
            text += L" 参数：";
            text += TruncateForLog(params, 160);
        }
        text += L" → ";
        text += decision;
        GuardLog(text.c_str());
    }

    bool EvaluateProcessStart(LPCWSTR application, LPCWSTR command_line,
                              const wchar_t* api_name)
    {
        const std::wstring exe = ResolveExecutablePath(application, command_line);
        const std::wstring lower = ToLowerString(exe);
        const std::wstring base_name = ExecutableBaseName(lower);
        const std::wstring params = command_line != nullptr ? command_line : L"";

        // 上游顺序：AllowAllRunOp 直接放行，shutdown.exe 单独询问，常见输入法/
        // 资源管理器/白名单放行，tdchalk.exe 硬拒绝，BandAllRunOp 静默拒绝，
        // 其余才弹确认框。AllowAll 必须在 BandAll 之前，否则“监控极域运行进程”
        // 关掉后仍会被 BandAll 拦下，与界面说明和上游行为都不一致。
        if (HasReservedFlag(JIYU_GUARD_RESERVED_ALLOW_RUN))
        {
            LogProcessDecision(exe, params, api_name, L"允许（AllowAllRunOp）");
            return true;
        }
        if (SessionAllowsAll())
        {
            LogProcessDecision(exe, params, api_name, L"允许（本次运行期间全部允许）");
            return true;
        }
        if (base_name == L"shutdown.exe")
        {
            const bool allowed = ConfirmOrRemote(L"shutdown.exe", params);
            LogProcessDecision(L"shutdown.exe", params, api_name,
                               allowed ? L"允许（关机/重启询问）"
                                       : L"拒绝（关机/重启询问）");
            return allowed;
        }
        if (IsBenignProcess(lower) || IsWhitelisted(exe))
        {
            LogProcessDecision(exe, params, api_name, L"允许（常见程序或白名单）");
            return true;
        }
        if (IsOwnExecutable(exe))
        {
            // 学生端断线后会用 CreateProcessW(自身, "Restart") 自动恢复；即使
            // 开启 BandAllRunOp 也不能拦住它自己的重启，否则客户端会退出或进入
            // 反复掉线循环。
            LogProcessDecision(exe, params, api_name, L"允许（学生端自身）");
            return true;
        }
        if (base_name == L"tdchalk.exe")
        {
            LogProcessDecision(exe, params, api_name, L"拒绝（tdchalk.exe）");
            return false;
        }
        if (HasReservedFlag(JIYU_GUARD_RESERVED_BAND_ALL_RUN) ||
            InterlockedCompareExchange(&g_band_all_run_override, 0, 0) != 0)
        {
            LogProcessDecision(exe, params, api_name, L"拒绝（BandAllRunOp）");
            return false;
        }
        LogProcessDecision(exe, params, api_name, L"等待确认");
        return ConfirmOrRemote(exe.empty() ? L"(unknown)" : exe, params);
    }

    std::wstring AnsiToWideString(LPCSTR text)
    {
        if (text == nullptr)
        {
            return std::wstring();
        }
        const int length = MultiByteToWideChar(CP_ACP, 0, text, -1, nullptr, 0);
        if (length <= 1)
        {
            return std::wstring();
        }
        std::wstring result(static_cast<size_t>(length), L'\0');
        MultiByteToWideChar(CP_ACP, 0, text, -1, &result[0], length);
        result.resize(static_cast<size_t>(length - 1));
        return result;
    }

    // 拒绝启动时按上游约定返回 TRUE（避免极域重试），但 PROCESS_INFORMATION
    // 只在真正成功时有效；不清零会让调用方拿未初始化的句柄去 Wait/Close。
    void ClearProcessInformation(LPPROCESS_INFORMATION information)
    {
        if (information == nullptr)
        {
            return;
        }
        information->hProcess = nullptr;
        information->hThread = nullptr;
        information->dwProcessId = 0;
        information->dwThreadId = 0;
    }

    // ---------------------------------------------------------------------------
    // 原有策略钩子
    // ---------------------------------------------------------------------------

    HWND WINAPI HookGetDesktopWindow()
    {
        if (HasFlag(JIYU_GUARD_ANTI_MONITOR) && g_fake_desktop != nullptr)
        {
            return g_fake_desktop;
        }
        return TrueGetDesktopWindow ? TrueGetDesktopWindow() : nullptr;
    }

    HDC WINAPI HookGetWindowDC(HWND window)
    {
        if (HasFlag(JIYU_GUARD_ANTI_MONITOR) && g_fake_desktop != nullptr &&
            window != nullptr && TrueGetDesktopWindow != nullptr &&
            window == TrueGetDesktopWindow())
        {
            return TrueGetWindowDC ? TrueGetWindowDC(g_fake_desktop) : nullptr;
        }
        return TrueGetWindowDC ? TrueGetWindowDC(window) : nullptr;
    }

    HDC WINAPI HookCreateDCW(LPCWSTR driver, LPCWSTR device, LPCWSTR port,
                             const DEVMODEW* mode)
    {
        if (InterlockedCompareExchange(&g_is_gb_founded, 1, 1) == 1)
        {
            // 广播窗口已建立时放行显示 DC，避免极域自身的广播渲染被误伤。
            return TrueCreateDCW ? TrueCreateDCW(driver, device, port, mode) : nullptr;
        }
        if (HasFlag(JIYU_GUARD_ANTI_MONITOR) && driver != nullptr &&
            _wcsicmp(driver, L"DISPLAY") == 0)
        {
            SetLastError(ERROR_ACCESS_DENIED);
            return nullptr;
        }
        return TrueCreateDCW ? TrueCreateDCW(driver, device, port, mode) : nullptr;
    }

    HRESULT WINAPI HookDwmEnableComposition(UINT action)
    {
        if (g_installed && HasFlag(JIYU_GUARD_ANTI_MONITOR) &&
            action == DWM_EC_DISABLECOMPOSITION)
        {
            return S_OK;
        }
        return TrueDwmEnableComposition ? TrueDwmEnableComposition(action) : E_NOTIMPL;
    }

    UINT WINAPI HookSendInput(UINT count, LPINPUT inputs, int size)
    {
        if (g_installed && HasFlag(JIYU_GUARD_ANTI_CONTROL))
        {
            SetLastError(ERROR_ACCESS_DENIED);
            // 上游按“已吞掉的输入条数”返回，调用方据此判断输入是否生效。
            return count;
        }
        return TrueSendInput ? TrueSendInput(count, inputs, size) : 0;
    }

    void WINAPI HookMouseEvent(DWORD flags, DWORD dx, DWORD dy, DWORD data,
                               ULONG_PTR extra)
    {
        if (g_installed && HasFlag(JIYU_GUARD_ANTI_CONTROL))
        {
            return;
        }
        if (TrueMouseEvent)
        {
            TrueMouseEvent(flags, dx, dy, data, extra);
        }
    }

    struct GuardClientId
    {
        HANDLE UniqueProcess;
        HANDLE UniqueThread;
    };

    constexpr DWORD kSelfProtectDeniedProcessAccess =
        PROCESS_TERMINATE | PROCESS_CREATE_THREAD | PROCESS_VM_OPERATION |
        PROCESS_VM_WRITE | PROCESS_VM_READ | PROCESS_SUSPEND_RESUME;

    bool SelfProtectActive()
    {
        return (static_cast<unsigned int>(
                    InterlockedCompareExchange(&g_policy_reserved, 0, 0)) &
                JIYU_GUARD_RESERVED_SELF_PROTECT) != 0;
    }

    DWORD ProtectedTrainerPid()
    {
        return static_cast<DWORD>(
            InterlockedCompareExchange(&g_self_protect_pid, 0, 0));
    }

    bool IsProtectedTrainerPid(DWORD pid)
    {
        const DWORD protected_pid = ProtectedTrainerPid();
        if (!SelfProtectActive() || protected_pid <= 4 || pid != protected_pid)
        {
            return false;
        }
        // 宿主窗口已销毁（主程序正常退出或被结束时）立即停止保护旧 PID，
        // 避免 PID 被系统复用后误拦无关进程。
        HWND host = g_host_hwnd;
        return host != nullptr && IsWindow(host) != 0;
    }

    bool IsProtectedTrainerHandle(HANDLE process)
    {
        if (process == nullptr || process == GetCurrentProcess())
        {
            return false;
        }
        const DWORD pid = GetProcessId(process);
        return pid > 4 && IsProtectedTrainerPid(pid);
    }

    HANDLE WINAPI HookOpenProcess(DWORD access, BOOL inherit, DWORD pid)
    {
        if (IsProtectedTrainerPid(pid) &&
            (access & kSelfProtectDeniedProcessAccess) != 0)
        {
            SetLastError(ERROR_ACCESS_DENIED);
            return nullptr;
        }
        return TrueOpenProcess ? TrueOpenProcess(access, inherit, pid) : nullptr;
    }

    LONG NTAPI HookNtOpenProcess(PHANDLE handle, ACCESS_MASK access, PVOID attributes,
                                 PVOID client_id)
    {
        if (handle != nullptr && client_id != nullptr)
        {
            const auto* id = static_cast<const GuardClientId*>(client_id);
            const DWORD pid =
                static_cast<DWORD>(reinterpret_cast<ULONG_PTR>(id->UniqueProcess));
            if (IsProtectedTrainerPid(pid) &&
                (access & kSelfProtectDeniedProcessAccess) != 0)
            {
                *handle = nullptr;
                return static_cast<LONG>(0xC0000022L);
            }
        }
        return TrueNtOpenProcess
                   ? TrueNtOpenProcess(handle, access, attributes, client_id)
                   : static_cast<LONG>(0xC0000002L);
    }

    LONG NTAPI HookNtTerminateProcess(HANDLE process, LONG status)
    {
        if (SelfProtectActive() && IsProtectedTrainerHandle(process))
        {
            return static_cast<LONG>(0xC0000022L);
        }
        return TrueNtTerminateProcess ? TrueNtTerminateProcess(process, status)
                                      : static_cast<LONG>(0xC0000002L);
    }

    BOOL WINAPI HookTerminateProcess(HANDLE process, UINT code)
    {
        if (process != nullptr && process != GetCurrentProcess())
        {
            if (SelfProtectActive() && IsProtectedTrainerHandle(process))
            {
                SetLastError(ERROR_ACCESS_DENIED);
                return FALSE;
            }
            if (!g_helper_mode && HasFlag(JIYU_GUARD_BLOCK_TERMINATE))
            {
                SetLastError(ERROR_ACCESS_DENIED);
                return FALSE;
            }
        }
        return TrueTerminateProcess ? TrueTerminateProcess(process, code) : FALSE;
    }

    bool IsCloseMessage(UINT message)
    {
        return message == WM_CLOSE || message == WM_DESTROY;
    }

    bool TargetsOtherProcess(HWND window)
    {
        DWORD pid = 0;
        GetWindowThreadProcessId(window, &pid);
        return pid != 0 && pid != GetCurrentProcessId();
    }

    BOOL WINAPI HookPostMessageW(HWND window, UINT message, WPARAM wparam,
                                 LPARAM lparam)
    {
        if (HasFlag(JIYU_GUARD_BLOCK_CLOSE) && IsCloseMessage(message) &&
            TargetsOtherProcess(window))
        {
            SetLastError(ERROR_ACCESS_DENIED);
            return FALSE;
        }
        return TruePostMessageW ? TruePostMessageW(window, message, wparam, lparam)
                                : FALSE;
    }

    LRESULT WINAPI HookSendMessageW(HWND window, UINT message, WPARAM wparam,
                                    LPARAM lparam)
    {
        if (HasFlag(JIYU_GUARD_BLOCK_CLOSE) && IsCloseMessage(message) &&
            TargetsOtherProcess(window))
        {
            SetLastError(ERROR_ACCESS_DENIED);
            return 0;
        }
        return TrueSendMessageW ? TrueSendMessageW(window, message, wparam, lparam) : 0;
    }

    // ---------------------------------------------------------------------------
    // 窗口位置/显示钩子
    // ---------------------------------------------------------------------------

    BOOL WINAPI HookSetForegroundWindow(HWND window)
    {
        (void)window;
        if (g_installed)
        {
            // 上游语义：启用防护后无条件返回 TRUE，不转调原函数。
            return TRUE;
        }
        return TrueSetForegroundWindow ? TrueSetForegroundWindow(window) : FALSE;
    }

    BOOL WINAPI HookSetWindowPos(HWND window, HWND insert_after, int x, int y, int cx,
                                 int cy, UINT flags)
    {
        if (!g_installed)
        {
            return TrueSetWindowPos
                       ? TrueSetWindowPos(window, insert_after, x, y, cx, cy, flags)
                       : FALSE;
        }
        if ((flags & SWP_NOSIZE) == 0)
        {
            const bool full_screen =
                x == 0 && y == 0 && cx == ScreenWidth() && cy == ScreenHeight();
            if (full_screen)
            {
                SetLockState(window, true);
                // 上游 hkSetWindowPos：假全屏开启时放行广播窗口自己的铺满请求，
                // 否则宿主 FakeFull 的动作会先被这里吞掉。
                if (g_jiyu_fake_full != 0 && WindowIsBroadcastOrBlack(window))
                {
                    return TrueSetWindowPos ? TrueSetWindowPos(window, insert_after, x,
                                                               y, cx, cy, flags)
                                            : FALSE;
                }
                if (IsCanSizeWindow(window))
                {
                    RemoveCanSizeWindow(window);
                    const BOOL result =
                        TrueSetWindowPos
                            ? TrueSetWindowPos(window, insert_after, x, y, cx, cy,
                                               flags | SWP_NOZORDER)
                            : FALSE;
                    if (TrueSendMessageW != nullptr)
                    {
                        TrueSendMessageW(window, WM_SIZE, 0, 0);
                    }
                    return TRUE;
                }
                return TRUE;
            }
            SetLockState(window, false);
            if (g_jiyu_fake_full != 0)
            {
                return TrueSetWindowPos ? TrueSetWindowPos(window, HWND_NOTOPMOST, x, y,
                                                           cx, cy, flags)
                                        : FALSE;
            }
            if (IsIllegalWindow(window))
            {
                return TRUE;
            }
            return TrueSetWindowPos
                       ? TrueSetWindowPos(window, insert_after, x, y, cx, cy, flags)
                       : FALSE;
        }
        if (IsIllegalWindow(window))
        {
            return TRUE;
        }
        return TrueSetWindowPos
                   ? TrueSetWindowPos(window, insert_after, x, y, cx, cy, flags)
                   : FALSE;
    }

    HDWP WINAPI HookDeferWindowPos(HDWP position, HWND window, HWND insert_after, int x,
                                   int y, int cx, int cy, UINT flags)
    {
        if (!g_installed)
        {
            return TrueDeferWindowPos
                       ? TrueDeferWindowPos(position, window, insert_after, x, y, cx,
                                            cy, flags)
                       : nullptr;
        }
        if ((flags & SWP_NOSIZE) == 0)
        {
            const bool full_screen =
                x == 0 && y == 0 && cx == ScreenWidth() && cy == ScreenHeight();
            if (full_screen)
            {
                SetLockState(window, true);
                // 与 HookSetWindowPos 一致：假全屏期间放行 DLL 自己发出的铺满请求。
                if (g_jiyu_fake_full != 0 && WindowIsBroadcastOrBlack(window))
                {
                    return TrueDeferWindowPos
                               ? TrueDeferWindowPos(position, window, insert_after, x,
                                                    y, cx, cy, flags)
                               : nullptr;
                }
                if (IsCanSizeWindow(window))
                {
                    RemoveCanSizeWindow(window);
                    HDWP result =
                        TrueDeferWindowPos
                            ? TrueDeferWindowPos(position, window, insert_after, x, y,
                                                 cx, cy, flags | SWP_NOZORDER)
                            : nullptr;
                    if (TrueSendMessageW != nullptr)
                    {
                        TrueSendMessageW(window, WM_SIZE, 0, 0);
                    }
                    return result;
                }
                return nullptr;
            }
            SetLockState(window, false);
            if (g_jiyu_fake_full != 0)
            {
                return TrueDeferWindowPos
                           ? TrueDeferWindowPos(position, window, HWND_NOTOPMOST, x, y,
                                                cx, cy, flags)
                           : nullptr;
            }
            if (IsIllegalWindow(window))
            {
                return nullptr;
            }
            return TrueDeferWindowPos
                       ? TrueDeferWindowPos(position, window, insert_after, x, y, cx,
                                            cy, flags)
                       : nullptr;
        }
        if (IsIllegalWindow(window))
        {
            return nullptr;
        }
        return TrueDeferWindowPos ? TrueDeferWindowPos(position, window, insert_after,
                                                       x, y, cx, cy, flags)
                                  : nullptr;
    }

    BOOL WINAPI HookMoveWindow(HWND window, int x, int y, int cx, int cy, BOOL repaint)
    {
        if (!g_installed)
        {
            return TrueMoveWindow ? TrueMoveWindow(window, x, y, cx, cy, repaint)
                                  : FALSE;
        }
        const bool full_screen =
            x == 0 && y == 0 && cx == ScreenWidth() && cy == ScreenHeight();
        if (full_screen)
        {
            SetLockState(window, true);
            // 与 HookSetWindowPos 一致：假全屏期间放行 DLL 自己发出的铺满请求。
            if (g_jiyu_fake_full != 0 && WindowIsBroadcastOrBlack(window))
            {
                return TrueMoveWindow ? TrueMoveWindow(window, x, y, cx, cy, repaint)
                                      : FALSE;
            }
            if (IsCanSizeWindow(window))
            {
                RemoveCanSizeWindow(window);
                return TrueMoveWindow ? TrueMoveWindow(window, x, y, cx, cy, repaint)
                                      : FALSE;
            }
            return TRUE;
        }
        SetLockState(window, false);
        if (g_jiyu_fake_full != 0)
        {
            return TrueMoveWindow ? TrueMoveWindow(window, x, y, cx, cy, repaint)
                                  : FALSE;
        }
        if (IsIllegalWindow(window))
        {
            return TRUE;
        }
        return TrueMoveWindow ? TrueMoveWindow(window, x, y, cx, cy, repaint) : FALSE;
    }

    bool IsShowCommand(int command)
    {
        switch (command)
        {
        case SW_SHOW:
        case SW_SHOWNORMAL:
        // SW_MAXIMIZE 与 SW_SHOWMAXIMIZED 同值。
        case SW_MAXIMIZE:
        // SW_MAX 与 SW_SHOWDEFAULT 同值。
        case SW_MAX:
        case SW_SHOWNA:
        case SW_SHOWNOACTIVATE:
            return true;
        default:
            return false;
        }
    }

    BOOL WINAPI HookShowWindow(HWND window, int command)
    {
        if (g_installed && window != nullptr)
        {
            const std::wstring title = GetWindowTitle(window);
            const bool broadcast = IsBroadcastTitle(title);
            const bool target =
                !title.empty() && (broadcast || IsBlackScreenTitle(title));
            if (target && IsShowCommand(command))
            {
                if (broadcast)
                {
                    InterlockedExchange(&g_is_gb_founded, 1);
                }
                SetLockState(window, true);
                // 上游 ShowWindow 钩子在显示时通知桌面立即 RunCk。
                SendHostMessage(L"hkb:immck");
            }
            else if (target && command == SW_HIDE)
            {
                if (broadcast)
                {
                    InterlockedExchange(&g_is_gb_founded, 0);
                }
                SetLockState(window, false);
                // 与上游窗口子类的 WM_SHOWWINDOW(FALSE) 一致：隐藏过的广播
                // 窗口下次允许改尺寸；黑屏窗口不加入，保持对其全屏缩放的拦截。
                if (broadcast)
                {
                    AddCanSizeWindow(window);
                }
            }
        }
        return TrueShowWindow ? TrueShowWindow(window, command) : FALSE;
    }

    LONG WINAPI HookSetWindowLongW(HWND window, int index, LONG new_value)
    {
        if (g_installed)
        {
            if (window == g_guard_hwnd)
            {
                return 0;
            }
            if (g_jiyu_fake_full != 0 && WindowIsBroadcastOrBlack(window))
            {
                return TrueSetWindowLongW ? TrueSetWindowLongW(window, index, new_value)
                                          : 0;
            }
            if (IsIllegalWindow(window))
            {
                return GetWindowLongW(window, index);
            }
        }
        return TrueSetWindowLongW ? TrueSetWindowLongW(window, index, new_value) : 0;
    }

    LONG WINAPI HookSetWindowLongA(HWND window, int index, LONG new_value)
    {
        if (g_installed)
        {
            if (window == g_guard_hwnd)
            {
                return 0;
            }
            if (g_jiyu_fake_full != 0 && WindowIsBroadcastOrBlack(window))
            {
                return TrueSetWindowLongA ? TrueSetWindowLongA(window, index, new_value)
                                          : 0;
            }
            if (IsIllegalWindow(window))
            {
                return GetWindowLongA(window, index);
            }
        }
        return TrueSetWindowLongA ? TrueSetWindowLongA(window, index, new_value) : 0;
    }

#ifdef _WIN64
    LONG_PTR WINAPI HookSetWindowLongPtrW(HWND window, int index, LONG_PTR new_value)
    {
        if (g_installed)
        {
            if (window == g_guard_hwnd)
            {
                return 0;
            }
            if (g_jiyu_fake_full != 0 && WindowIsBroadcastOrBlack(window))
            {
                return TrueSetWindowLongPtrW
                           ? TrueSetWindowLongPtrW(window, index, new_value)
                           : 0;
            }
            if (IsIllegalWindow(window))
            {
                return GetWindowLongPtrW(window, index);
            }
        }
        return TrueSetWindowLongPtrW ? TrueSetWindowLongPtrW(window, index, new_value)
                                     : 0;
    }
#endif

    DWORD WINAPI HookSetClassLongW(HWND window, int index, LONG new_value)
    {
        if (g_installed && HasFlag(JIYU_GUARD_BLOCK_CLOSE) && index == GCL_STYLE &&
            (new_value & CS_NOCLOSE) == CS_NOCLOSE)
        {
            return TrueSetClassLongW
                       ? TrueSetClassLongW(window, index, new_value ^ CS_NOCLOSE)
                       : 0;
        }
        return TrueSetClassLongW ? TrueSetClassLongW(window, index, new_value) : 0;
    }

    DWORD WINAPI HookSetClassLongA(HWND window, int index, LONG new_value)
    {
        if (g_installed && HasFlag(JIYU_GUARD_BLOCK_CLOSE) && index == GCL_STYLE &&
            (new_value & CS_NOCLOSE) == CS_NOCLOSE)
        {
            return TrueSetClassLongA
                       ? TrueSetClassLongA(window, index, new_value ^ CS_NOCLOSE)
                       : 0;
        }
        return TrueSetClassLongA ? TrueSetClassLongA(window, index, new_value) : 0;
    }

    BOOL WINAPI HookEnableMenuItem(HMENU menu, UINT item, UINT enable)
    {
        if (g_installed && HasFlag(JIYU_GUARD_BLOCK_CLOSE) && item == SC_CLOSE)
        {
            return 0;
        }
        return TrueEnableMenuItem ? TrueEnableMenuItem(menu, item, enable) : 0;
    }

    BOOL WINAPI HookBringWindowToTop(HWND window)
    {
        if (g_installed && HasFlag(JIYU_GUARD_ANTI_MONITOR) && IsIllegalWindow(window))
        {
            return TRUE;
        }
        return TrueBringWindowToTop ? TrueBringWindowToTop(window) : FALSE;
    }

    // ---------------------------------------------------------------------------
    // 设备与文件钩子
    // ---------------------------------------------------------------------------

    bool IsBlockedDeviceName(const wchar_t* name)
    {
        if (name == nullptr)
        {
            return false;
        }
        return _wcsicmp(name, L"\\\\.\\TDKeybd") == 0 ||
               _wcsicmp(name, L"\\\\.\\TDProcHook") == 0 ||
               _wcsicmp(name, L"\\\\.\\TDNetFilter") == 0;
    }

    bool IsBlockedDeviceNameA(const char* name)
    {
        if (name == nullptr)
        {
            return false;
        }
        return _stricmp(name, "\\\\.\\TDKeybd") == 0 ||
               _stricmp(name, "\\\\.\\TDProcHook") == 0 ||
               _stricmp(name, "\\\\.\\TDNetFilter") == 0;
    }

    HANDLE WINAPI HookCreateFileW(LPCWSTR name, DWORD access, DWORD share,
                                  LPSECURITY_ATTRIBUTES attributes, DWORD disposition,
                                  DWORD flags, HANDLE template_file)
    {
        if (g_installed && HasFlag(JIYU_GUARD_ANTI_CONTROL) &&
            IsBlockedDeviceName(name))
        {
            SetLastError(ERROR_ACCESS_DENIED);
            return INVALID_HANDLE_VALUE;
        }
        return TrueCreateFileW ? TrueCreateFileW(name, access, share, attributes,
                                                 disposition, flags, template_file)
                               : INVALID_HANDLE_VALUE;
    }

    HANDLE WINAPI HookCreateFileA(LPCSTR name, DWORD access, DWORD share,
                                  LPSECURITY_ATTRIBUTES attributes, DWORD disposition,
                                  DWORD flags, HANDLE template_file)
    {
        if (g_installed && HasFlag(JIYU_GUARD_ANTI_CONTROL) &&
            IsBlockedDeviceNameA(name))
        {
            SetLastError(ERROR_ACCESS_DENIED);
            return INVALID_HANDLE_VALUE;
        }
        return TrueCreateFileA ? TrueCreateFileA(name, access, share, attributes,
                                                 disposition, flags, template_file)
                               : INVALID_HANDLE_VALUE;
    }

    BOOL WINAPI HookDeviceIoControl(HANDLE device, DWORD code, LPVOID input,
                                    DWORD input_size, LPVOID output, DWORD output_size,
                                    LPDWORD returned, LPOVERLAPPED overlapped)
    {
        if (g_installed && HasFlag(JIYU_GUARD_ANTI_CONTROL) &&
            device != INVALID_HANDLE_VALUE &&
            (device == g_device_tdkeybd || device == g_device_tdprochook ||
             device == g_device_tdnetfilter))
        {
            SetLastError(ERROR_ACCESS_DENIED);
            return FALSE;
        }
        return TrueDeviceIoControl
                   ? TrueDeviceIoControl(device, code, input, input_size, output,
                                         output_size, returned, overlapped)
                   : FALSE;
    }

    // ---------------------------------------------------------------------------
    // 关机与进程启动钩子
    // ---------------------------------------------------------------------------

    BOOL WINAPI HookExitWindowsEx(UINT flags, DWORD reason)
    {
        if (!g_installed)
        {
            return TrueExitWindowsEx ? TrueExitWindowsEx(flags, reason) : FALSE;
        }
        // 上游 hkExitWindowsEx：不看 BandAll/AllowAll，关机、重启、注销都直接
        // 弹一次是/否确认。
        const wchar_t* action = L"注销您的计算机";
        if ((flags & EWX_POWEROFF) == EWX_POWEROFF)
        {
            action = L"关闭您的计算机";
        }
        else if ((flags & EWX_REBOOT) == EWX_REBOOT)
        {
            action = L"重启您的计算机";
        }
        wchar_t text[96] = {};
        swprintf_s(text, L"极域电子教室试图%s，是否允许极域继续操作？", action);
        if (MessageBoxW(nullptr, text, L"JiYu Killer 防护警告",
                        MB_ICONEXCLAMATION | MB_YESNO | MB_TOPMOST) == IDYES)
        {
            return TrueExitWindowsEx ? TrueExitWindowsEx(flags, reason) : FALSE;
        }
        SetLastError(ERROR_ACCESS_DENIED);
        return FALSE;
    }

    BOOL WINAPI HookCreateProcessW(LPCWSTR application, LPWSTR command_line,
                                   LPSECURITY_ATTRIBUTES process_attributes,
                                   LPSECURITY_ATTRIBUTES thread_attributes,
                                   BOOL inherit_handles, DWORD creation_flags,
                                   LPVOID environment, LPCWSTR current_directory,
                                   LPSTARTUPINFOW startup_info,
                                   LPPROCESS_INFORMATION process_information)
    {
        if (g_launch_hook_depth != 0)
        {
            return TrueCreateProcessW
                       ? TrueCreateProcessW(application, command_line,
                                            process_attributes, thread_attributes,
                                            inherit_handles, creation_flags,
                                            environment, current_directory,
                                            startup_info, process_information)
                       : FALSE;
        }
        LaunchHookGuard guard;
        if (g_installed &&
            !EvaluateProcessStart(application, command_line, L"CreateProcessW"))
        {
            // 上游约定：拒绝启动时返回 TRUE，避免极域重试弹框。
            ClearProcessInformation(process_information);
            return TRUE;
        }
        return TrueCreateProcessW
                   ? TrueCreateProcessW(application, command_line, process_attributes,
                                        thread_attributes, inherit_handles,
                                        creation_flags, environment, current_directory,
                                        startup_info, process_information)
                   : FALSE;
    }

    BOOL WINAPI HookCreateProcessA(LPCSTR application, LPSTR command_line,
                                   LPSECURITY_ATTRIBUTES process_attributes,
                                   LPSECURITY_ATTRIBUTES thread_attributes,
                                   BOOL inherit_handles, DWORD creation_flags,
                                   LPVOID environment, LPCSTR current_directory,
                                   LPSTARTUPINFOA startup_info,
                                   LPPROCESS_INFORMATION process_information)
    {
        if (g_launch_hook_depth != 0)
        {
            return TrueCreateProcessA
                       ? TrueCreateProcessA(application, command_line,
                                            process_attributes, thread_attributes,
                                            inherit_handles, creation_flags,
                                            environment, current_directory,
                                            startup_info, process_information)
                       : FALSE;
        }
        LaunchHookGuard guard;
        if (g_installed)
        {
            const std::wstring wide_application = AnsiToWideString(application);
            const std::wstring wide_command = AnsiToWideString(command_line);
            if (!EvaluateProcessStart(
                    wide_application.empty() ? nullptr : wide_application.c_str(),
                    wide_command.empty() ? nullptr : wide_command.c_str(),
                    L"CreateProcessA"))
            {
                ClearProcessInformation(process_information);
                return TRUE;
            }
        }
        return TrueCreateProcessA
                   ? TrueCreateProcessA(application, command_line, process_attributes,
                                        thread_attributes, inherit_handles,
                                        creation_flags, environment, current_directory,
                                        startup_info, process_information)
                   : FALSE;
    }

    UINT WINAPI HookWinExec(LPCSTR command_line, UINT show_command)
    {
        if (g_launch_hook_depth != 0)
        {
            return TrueWinExec ? TrueWinExec(command_line, show_command) : 0;
        }
        LaunchHookGuard guard;
        if (g_installed)
        {
            const std::wstring wide = AnsiToWideString(command_line);
            if (!EvaluateProcessStart(nullptr, wide.c_str(), L"WinExec"))
            {
                return 32;
            }
        }
        return TrueWinExec ? TrueWinExec(command_line, show_command) : 0;
    }

    BOOL WINAPI HookCreateProcessAsUserW(HANDLE token, LPCWSTR application,
                                         LPWSTR command_line,
                                         LPSECURITY_ATTRIBUTES process_attributes,
                                         LPSECURITY_ATTRIBUTES thread_attributes,
                                         BOOL inherit_handles, DWORD creation_flags,
                                         LPVOID environment, LPCWSTR current_directory,
                                         LPSTARTUPINFOW startup_info,
                                         LPPROCESS_INFORMATION process_information)
    {
        if (g_launch_hook_depth != 0)
        {
            return TrueCreateProcessAsUserW
                       ? TrueCreateProcessAsUserW(token, application, command_line,
                                                  process_attributes, thread_attributes,
                                                  inherit_handles, creation_flags,
                                                  environment, current_directory,
                                                  startup_info, process_information)
                       : FALSE;
        }
        LaunchHookGuard guard;
        if (g_installed &&
            !EvaluateProcessStart(application, command_line, L"CreateProcessAsUserW"))
        {
            // 与 CreateProcessW 一致：拒绝时伪装成功，避免极域重试。
            ClearProcessInformation(process_information);
            return TRUE;
        }
        return TrueCreateProcessAsUserW
                   ? TrueCreateProcessAsUserW(token, application, command_line,
                                              process_attributes, thread_attributes,
                                              inherit_handles, creation_flags,
                                              environment, current_directory,
                                              startup_info, process_information)
                   : FALSE;
    }

    BOOL WINAPI HookCreateProcessWithTokenW(HANDLE token, DWORD logon_flags,
                                            LPCWSTR application, LPWSTR command_line,
                                            DWORD creation_flags, LPVOID environment,
                                            LPCWSTR current_directory,
                                            LPSTARTUPINFOW startup_info,
                                            LPPROCESS_INFORMATION process_information)
    {
        if (g_launch_hook_depth != 0)
        {
            return TrueCreateProcessWithTokenW
                       ? TrueCreateProcessWithTokenW(token, logon_flags, application,
                                                     command_line, creation_flags,
                                                     environment, current_directory,
                                                     startup_info, process_information)
                       : FALSE;
        }
        LaunchHookGuard guard;
        if (g_installed && !EvaluateProcessStart(application, command_line,
                                                 L"CreateProcessWithTokenW"))
        {
            ClearProcessInformation(process_information);
            return TRUE;
        }
        return TrueCreateProcessWithTokenW
                   ? TrueCreateProcessWithTokenW(token, logon_flags, application,
                                                 command_line, creation_flags,
                                                 environment, current_directory,
                                                 startup_info, process_information)
                   : FALSE;
    }

    // ---------------------------------------------------------------------------
    // 钩子链与输入钩子伪句柄
    // ---------------------------------------------------------------------------

    LRESULT CALLBACK GuardLowLevelMouseProc(int code, WPARAM wparam, LPARAM lparam)
    {
        LRESULT result = TrueCallNextHookEx
                             ? TrueCallNextHookEx(g_mouse_hook, code, wparam, lparam)
                             : 0;
        if (g_saved_mouse_proc != nullptr)
        {
            g_saved_mouse_proc(code, wparam, lparam);
        }
        return result;
    }

    LRESULT CALLBACK GuardLowLevelKeyboardProc(int code, WPARAM wparam, LPARAM lparam)
    {
        LRESULT result = TrueCallNextHookEx
                             ? TrueCallNextHookEx(g_keyboard_hook, code, wparam, lparam)
                             : 0;
        if (g_saved_keyboard_proc != nullptr)
        {
            g_saved_keyboard_proc(code, wparam, lparam);
        }
        return result;
    }

    HHOOK InstallInputHook(int hook, HOOKPROC procedure, HINSTANCE module, DWORD thread,
                           bool wide)
    {
        HMODULE td_master = GetModuleHandleW(L"LibTDMaster.dll");
        // 只有 LibTDMaster 发起的低速输入钩子才接管；null 或其它模块一律拒绝，
        // 避免把普通进程自己的钩子也换成伪句柄。
        if (td_master == nullptr || module != td_master)
        {
            SetLastError(ERROR_ACCESS_DENIED);
            return nullptr;
        }
        // 线程级钩子（thread != 0）按文档应传 NULL；全局钩子才传本 DLL 模块。
        HINSTANCE hook_module = thread == 0 ? g_module : nullptr;
        if (hook == WH_KEYBOARD_LL)
        {
            if (g_keyboard_hook != nullptr && TrueUnhookWindowsHookEx != nullptr)
            {
                TrueUnhookWindowsHookEx(g_keyboard_hook);
                g_keyboard_hook = nullptr;
            }
            HHOOK installed =
                wide ? (TrueSetWindowsHookExW
                            ? TrueSetWindowsHookExW(hook, GuardLowLevelKeyboardProc,
                                                    hook_module, thread)
                            : nullptr)
                     : (TrueSetWindowsHookExA
                            ? TrueSetWindowsHookExA(hook, GuardLowLevelKeyboardProc,
                                                    hook_module, thread)
                            : nullptr);
            if (installed == nullptr)
            {
                g_saved_keyboard_proc = nullptr;
                if (GetLastError() == 0)
                {
                    SetLastError(ERROR_ACCESS_DENIED);
                }
                return nullptr;
            }
            g_saved_keyboard_proc = procedure;
            g_keyboard_hook = installed;
            return reinterpret_cast<HHOOK>(kPseudoKeyboardHook);
        }
        if (hook == WH_MOUSE_LL || hook == WH_MOUSE)
        {
            if (g_mouse_hook != nullptr && TrueUnhookWindowsHookEx != nullptr)
            {
                TrueUnhookWindowsHookEx(g_mouse_hook);
                g_mouse_hook = nullptr;
            }
            HHOOK installed =
                wide ? (TrueSetWindowsHookExW
                            ? TrueSetWindowsHookExW(hook, GuardLowLevelMouseProc,
                                                    hook_module, thread)
                            : nullptr)
                     : (TrueSetWindowsHookExA
                            ? TrueSetWindowsHookExA(hook, GuardLowLevelMouseProc,
                                                    hook_module, thread)
                            : nullptr);
            if (installed == nullptr)
            {
                g_saved_mouse_proc = nullptr;
                if (GetLastError() == 0)
                {
                    SetLastError(ERROR_ACCESS_DENIED);
                }
                return nullptr;
            }
            g_saved_mouse_proc = procedure;
            g_mouse_hook = installed;
            return reinterpret_cast<HHOOK>(kPseudoMouseHook);
        }
        return nullptr;
    }

    HHOOK WINAPI HookSetWindowsHookExW(int hook, HOOKPROC procedure, HINSTANCE module,
                                       DWORD thread)
    {
        if (g_installed && HasFlag(JIYU_GUARD_ANTI_CONTROL))
        {
            if (hook == WH_CBT)
            {
                // MFC 的 AfxHookWindowCreate 会用当前线程 ID 安装线程级 CBT
                // 钩子来子类化本进程窗口；拦截它会让学生端抛
                // CMemoryException 后 abort（Runtime Error）。只放行调用线程
                // 自己的线程级钩子，全局/跨线程 CBT（如 LibTDProcHook）仍拒绝。
                if (thread == 0 || thread != GetCurrentThreadId())
                {
                    SetLastError(ERROR_ACCESS_DENIED);
                    return nullptr;
                }
            }
            if (hook == WH_MOUSE_LL || hook == WH_MOUSE || hook == WH_KEYBOARD_LL)
            {
                return InstallInputHook(hook, procedure, module, thread, true);
            }
        }
        return TrueSetWindowsHookExW
                   ? TrueSetWindowsHookExW(hook, procedure, module, thread)
                   : nullptr;
    }

    HHOOK WINAPI HookSetWindowsHookExA(int hook, HOOKPROC procedure, HINSTANCE module,
                                       DWORD thread)
    {
        if (g_installed && HasFlag(JIYU_GUARD_ANTI_CONTROL))
        {
            if (hook == WH_CBT)
            {
                // 与 W 版一致：放行调用线程自己的线程级 CBT 钩子。
                if (thread == 0 || thread != GetCurrentThreadId())
                {
                    SetLastError(ERROR_ACCESS_DENIED);
                    return nullptr;
                }
            }
            if (hook == WH_MOUSE_LL || hook == WH_MOUSE || hook == WH_KEYBOARD_LL)
            {
                return InstallInputHook(hook, procedure, module, thread, false);
            }
        }
        return TrueSetWindowsHookExA
                   ? TrueSetWindowsHookExA(hook, procedure, module, thread)
                   : nullptr;
    }

    LRESULT WINAPI HookCallNextHookEx(HHOOK hook, int code, WPARAM wparam,
                                      LPARAM lparam)
    {
        const ULONG_PTR value = reinterpret_cast<ULONG_PTR>(hook);
        if (value == kPseudoMouseHook || value == kPseudoKeyboardHook)
        {
            return 0;
        }
        return TrueCallNextHookEx ? TrueCallNextHookEx(hook, code, wparam, lparam) : 0;
    }

    BOOL WINAPI HookUnhookWindowsHookEx(HHOOK hook)
    {
        const ULONG_PTR value = reinterpret_cast<ULONG_PTR>(hook);
        if (value == kPseudoMouseHook)
        {
            BOOL result = TRUE;
            if (g_mouse_hook != nullptr && TrueUnhookWindowsHookEx != nullptr)
            {
                result = TrueUnhookWindowsHookEx(g_mouse_hook);
            }
            g_mouse_hook = nullptr;
            g_saved_mouse_proc = nullptr;
            return result;
        }
        if (value == kPseudoKeyboardHook)
        {
            BOOL result = TRUE;
            if (g_keyboard_hook != nullptr && TrueUnhookWindowsHookEx != nullptr)
            {
                result = TrueUnhookWindowsHookEx(g_keyboard_hook);
            }
            g_keyboard_hook = nullptr;
            g_saved_keyboard_proc = nullptr;
            return result;
        }
        return TrueUnhookWindowsHookEx ? TrueUnhookWindowsHookEx(hook) : FALSE;
    }

    // ---------------------------------------------------------------------------
    // 桌面、显示与过滤驱动钩子
    // ---------------------------------------------------------------------------

    HWND WINAPI HookGetForegroundWindow()
    {
        // 与上游 hkGetForegroundWindow 一致：AllowAllRunOp 没开（正在监控
        // 教师运行）就返回空；会话级“全部允许”是本地额外放行。
        if (g_installed && !HasReservedFlag(JIYU_GUARD_RESERVED_ALLOW_RUN) &&
            !SessionAllowsAll())
        {
            return nullptr;
        }
        return TrueGetForegroundWindow ? TrueGetForegroundWindow() : nullptr;
    }

    HDESK WINAPI HookOpenInputDesktop(DWORD flags, BOOL inherit, ACCESS_MASK access)
    {
        if (g_installed && HasFlag(JIYU_GUARD_ANTI_MONITOR))
        {
            SetLastError(ERROR_ACCESS_DENIED);
            return nullptr;
        }
        return TrueOpenInputDesktop ? TrueOpenInputDesktop(flags, inherit, access)
                                    : nullptr;
    }

    HDESK WINAPI HookOpenDesktopA(LPCSTR name, DWORD flags, BOOL inherit,
                                  ACCESS_MASK access)
    {
        if (g_installed && HasFlag(JIYU_GUARD_ANTI_MONITOR))
        {
            SetLastError(ERROR_ACCESS_DENIED);
            return nullptr;
        }
        return TrueOpenDesktopA ? TrueOpenDesktopA(name, flags, inherit, access)
                                : nullptr;
    }

    LONG WINAPI HookChangeDisplaySettingsW(DEVMODEW* mode, DWORD flags)
    {
        if (g_installed && HasFlag(JIYU_GUARD_ANTI_MONITOR))
        {
            return DISP_CHANGE_SUCCESSFUL;
        }
        return TrueChangeDisplaySettingsW ? TrueChangeDisplaySettingsW(mode, flags)
                                          : DISP_CHANGE_FAILED;
    }

    int __cdecl HookEncodeToJPEGBuffer(int a1, int a2, int a3, int a4, int a5,
                                       DWORD* a6, int a7, int a8, int a9)
    {
        if (g_installed && HasFlag(JIYU_GUARD_ANTI_MONITOR))
        {
            return FALSE;
        }
        return TrueEncodeToJPEGBuffer
                   ? TrueEncodeToJPEGBuffer(a1, a2, a3, a4, a5, a6, a7, a8, a9)
                   : FALSE;
    }

    HRESULT WINAPI HookFilterConnectCommunicationPort(LPCWSTR port_name, DWORD options,
                                                      LPCVOID context,
                                                      WORD context_size,
                                                      LPSECURITY_ATTRIBUTES security,
                                                      HANDLE* port)
    {
        if (g_installed && HasFlag(JIYU_GUARD_ANTI_CONTROL) && port_name != nullptr &&
            _wcsicmp(port_name, L"\\TDFileFilterPort") == 0)
        {
            return S_FALSE;
        }
        return TrueFilterConnectCommunicationPort
                   ? TrueFilterConnectCommunicationPort(port_name, options, context,
                                                        context_size, security, port)
                   : E_FAIL;
    }

    // ---------------------------------------------------------------------------
    // 安装/卸载
    // ---------------------------------------------------------------------------

    HWND CreateFakeDesktop()
    {
        return CreateWindowExW(0, L"STATIC", L"JiyuGuardFakeDesktop", WS_POPUP, 0, 0, 1,
                               1, nullptr, nullptr, nullptr, nullptr);
    }

    void OpenProtectedDeviceHandles()
    {
        if (g_device_tdkeybd == INVALID_HANDLE_VALUE)
        {
            g_device_tdkeybd =
                CreateFileW(L"\\\\.\\TDKeybd", GENERIC_READ | GENERIC_WRITE,
                            FILE_SHARE_READ | FILE_SHARE_WRITE, nullptr, OPEN_EXISTING,
                            FILE_ATTRIBUTE_NORMAL, nullptr);
        }
        if (g_device_tdprochook == INVALID_HANDLE_VALUE)
        {
            g_device_tdprochook =
                CreateFileW(L"\\\\.\\TDProcHook", GENERIC_READ | GENERIC_WRITE,
                            FILE_SHARE_READ | FILE_SHARE_WRITE, nullptr, OPEN_EXISTING,
                            FILE_ATTRIBUTE_NORMAL, nullptr);
        }
        if (g_device_tdnetfilter == INVALID_HANDLE_VALUE)
        {
            g_device_tdnetfilter =
                CreateFileW(L"\\\\.\\TDNetFilter", GENERIC_READ | GENERIC_WRITE,
                            FILE_SHARE_READ | FILE_SHARE_WRITE, nullptr, OPEN_EXISTING,
                            FILE_ATTRIBUTE_NORMAL, nullptr);
        }
    }

    void CloseProtectedDeviceHandles()
    {
        if (g_device_tdkeybd != INVALID_HANDLE_VALUE)
        {
            CloseHandle(g_device_tdkeybd);
            g_device_tdkeybd = INVALID_HANDLE_VALUE;
        }
        if (g_device_tdprochook != INVALID_HANDLE_VALUE)
        {
            CloseHandle(g_device_tdprochook);
            g_device_tdprochook = INVALID_HANDLE_VALUE;
        }
        if (g_device_tdnetfilter != INVALID_HANDLE_VALUE)
        {
            CloseHandle(g_device_tdnetfilter);
            g_device_tdnetfilter = INVALID_HANDLE_VALUE;
        }
    }

    uint64_t g_hooked = 0;
    uint64_t g_hook_failed = 0;

    // 学生端与助手模式可能安装的全部钩子位数：0-36 为原有钩子，
    // 37/38 是 CreateProcessAsUserW / CreateProcessWithTokenW，39-41 自保护。
    constexpr int kGuardHookTotal = 42;

    void HookOne(PVOID* target, PVOID hook, uint64_t bit)
    {
        if (*target == nullptr || !Mhook_SetHook(target, hook))
        {
            g_hook_failed |= bit;
            return;
        }
        g_hooked |= bit;
    }

    // CreateProcessAsUserW / CreateProcessWithTokenW 只在 advapi32 已加载且
    // 导出存在时安装；缺失不算失败（目标本来就不会走这条路径）。
    void HookUserLaunchHooks()
    {
        HMODULE advapi = GetModuleHandleW(L"advapi32.dll");
        if (advapi != nullptr)
        {
            TrueCreateProcessAsUserW = reinterpret_cast<CreateProcessAsUserWFn>(
                GetProcAddress(advapi, "CreateProcessAsUserW"));
            TrueCreateProcessWithTokenW = reinterpret_cast<CreateProcessWithTokenWFn>(
                GetProcAddress(advapi, "CreateProcessWithTokenW"));
        }
        if (TrueCreateProcessAsUserW != nullptr)
        {
            HookOne(reinterpret_cast<PVOID*>(&TrueCreateProcessAsUserW),
                    reinterpret_cast<PVOID>(HookCreateProcessAsUserW), 1ull << 37);
        }
        if (TrueCreateProcessWithTokenW != nullptr)
        {
            HookOne(reinterpret_cast<PVOID*>(&TrueCreateProcessWithTokenW),
                    reinterpret_cast<PVOID>(HookCreateProcessWithTokenW), 1ull << 38);
        }
    }

    bool HookAll()
    {
        g_hooked = 0;
        g_hook_failed = 0;
        TrueGetDesktopWindow = reinterpret_cast<GetDesktopWindowFn>(
            GetProcAddress(GetModuleHandleW(L"user32.dll"), "GetDesktopWindow"));
        TrueGetWindowDC = reinterpret_cast<GetWindowDCFn>(
            GetProcAddress(GetModuleHandleW(L"user32.dll"), "GetWindowDC"));
        TrueCreateDCW = reinterpret_cast<CreateDCWFn>(
            GetProcAddress(GetModuleHandleW(L"gdi32.dll"), "CreateDCW"));
        TrueSetWindowsHookExW = reinterpret_cast<SetWindowsHookExWFn>(
            GetProcAddress(GetModuleHandleW(L"user32.dll"), "SetWindowsHookExW"));
        TrueSetWindowsHookExA = reinterpret_cast<SetWindowsHookExAFn>(
            GetProcAddress(GetModuleHandleW(L"user32.dll"), "SetWindowsHookExA"));
        TrueCallNextHookEx = reinterpret_cast<CallNextHookExFn>(
            GetProcAddress(GetModuleHandleW(L"user32.dll"), "CallNextHookEx"));
        TrueUnhookWindowsHookEx = reinterpret_cast<UnhookWindowsHookExFn>(
            GetProcAddress(GetModuleHandleW(L"user32.dll"), "UnhookWindowsHookEx"));
        TrueSendInput = reinterpret_cast<SendInputFn>(
            GetProcAddress(GetModuleHandleW(L"user32.dll"), "SendInput"));
        TrueMouseEvent = reinterpret_cast<MouseEventFn>(
            GetProcAddress(GetModuleHandleW(L"user32.dll"), "mouse_event"));
        TrueTerminateProcess = reinterpret_cast<TerminateProcessFn>(
            GetProcAddress(GetModuleHandleW(L"kernel32.dll"), "TerminateProcess"));
        TrueOpenProcess = reinterpret_cast<OpenProcessFn>(
            GetProcAddress(GetModuleHandleW(L"kernel32.dll"), "OpenProcess"));
        if (HMODULE ntdll = GetModuleHandleW(L"ntdll.dll"))
        {
            TrueNtOpenProcess = reinterpret_cast<NtOpenProcessFn>(
                GetProcAddress(ntdll, "NtOpenProcess"));
            TrueNtTerminateProcess = reinterpret_cast<NtTerminateProcessFn>(
                GetProcAddress(ntdll, "NtTerminateProcess"));
        }
        TruePostMessageW = reinterpret_cast<PostMessageWFn>(
            GetProcAddress(GetModuleHandleW(L"user32.dll"), "PostMessageW"));
        TrueSendMessageW = reinterpret_cast<SendMessageWFn>(
            GetProcAddress(GetModuleHandleW(L"user32.dll"), "SendMessageW"));
        TrueCreateProcessW = reinterpret_cast<CreateProcessWFn>(
            GetProcAddress(GetModuleHandleW(L"kernel32.dll"), "CreateProcessW"));
        TrueCreateProcessA = reinterpret_cast<CreateProcessAFn>(
            GetProcAddress(GetModuleHandleW(L"kernel32.dll"), "CreateProcessA"));
        TrueWinExec = reinterpret_cast<WinExecFn>(
            GetProcAddress(GetModuleHandleW(L"kernel32.dll"), "WinExec"));
        TrueSetForegroundWindow = reinterpret_cast<SetForegroundWindowFn>(
            GetProcAddress(GetModuleHandleW(L"user32.dll"), "SetForegroundWindow"));
        TrueSetWindowPos = reinterpret_cast<SetWindowPosFn>(
            GetProcAddress(GetModuleHandleW(L"user32.dll"), "SetWindowPos"));
        TrueDeferWindowPos = reinterpret_cast<DeferWindowPosFn>(
            GetProcAddress(GetModuleHandleW(L"user32.dll"), "DeferWindowPos"));
        TrueMoveWindow = reinterpret_cast<MoveWindowFn>(
            GetProcAddress(GetModuleHandleW(L"user32.dll"), "MoveWindow"));
        TrueShowWindow = reinterpret_cast<ShowWindowFn>(
            GetProcAddress(GetModuleHandleW(L"user32.dll"), "ShowWindow"));
        TrueSetWindowLongW = reinterpret_cast<SetWindowLongWFn>(
            GetProcAddress(GetModuleHandleW(L"user32.dll"), "SetWindowLongW"));
        TrueSetWindowLongA = reinterpret_cast<SetWindowLongAFn>(
            GetProcAddress(GetModuleHandleW(L"user32.dll"), "SetWindowLongA"));
#ifdef _WIN64
        TrueSetWindowLongPtrW = reinterpret_cast<SetWindowLongPtrWFn>(
            GetProcAddress(GetModuleHandleW(L"user32.dll"), "SetWindowLongPtrW"));
#endif
        TrueSetClassLongW = reinterpret_cast<SetClassLongWFn>(
            GetProcAddress(GetModuleHandleW(L"user32.dll"), "SetClassLongW"));
        TrueSetClassLongA = reinterpret_cast<SetClassLongAFn>(
            GetProcAddress(GetModuleHandleW(L"user32.dll"), "SetClassLongA"));
        TrueBringWindowToTop = reinterpret_cast<BringWindowToTopFn>(
            GetProcAddress(GetModuleHandleW(L"user32.dll"), "BringWindowToTop"));
        TrueCreateFileW = reinterpret_cast<CreateFileWFn>(
            GetProcAddress(GetModuleHandleW(L"kernel32.dll"), "CreateFileW"));
        TrueCreateFileA = reinterpret_cast<CreateFileAFn>(
            GetProcAddress(GetModuleHandleW(L"kernel32.dll"), "CreateFileA"));
        TrueDeviceIoControl = reinterpret_cast<DeviceIoControlFn>(
            GetProcAddress(GetModuleHandleW(L"kernel32.dll"), "DeviceIoControl"));
        TrueExitWindowsEx = reinterpret_cast<ExitWindowsExFn>(
            GetProcAddress(GetModuleHandleW(L"user32.dll"), "ExitWindowsEx"));
        TrueGetForegroundWindow = reinterpret_cast<GetForegroundWindowFn>(
            GetProcAddress(GetModuleHandleW(L"user32.dll"), "GetForegroundWindow"));
        TrueEnableMenuItem = reinterpret_cast<EnableMenuItemFn>(
            GetProcAddress(GetModuleHandleW(L"user32.dll"), "EnableMenuItem"));
        TrueOpenInputDesktop = reinterpret_cast<OpenInputDesktopFn>(
            GetProcAddress(GetModuleHandleW(L"user32.dll"), "OpenInputDesktop"));
        TrueOpenDesktopA = reinterpret_cast<OpenDesktopAFn>(
            GetProcAddress(GetModuleHandleW(L"user32.dll"), "OpenDesktopA"));
        TrueChangeDisplaySettingsW = reinterpret_cast<ChangeDisplaySettingsWFn>(
            GetProcAddress(GetModuleHandleW(L"user32.dll"), "ChangeDisplaySettingsW"));

        HMODULE dwm = LoadLibraryW(L"dwmapi.dll");
        if (dwm != nullptr)
        {
            TrueDwmEnableComposition = reinterpret_cast<DwmEnableCompositionFn>(
                GetProcAddress(dwm, "DwmEnableComposition"));
        }
        g_libjpeg_module = LoadLibraryW(L"LibJPEG20.dll");
        if (g_libjpeg_module != nullptr)
        {
            TrueEncodeToJPEGBuffer = reinterpret_cast<EncodeToJPEGBufferFn>(
                GetProcAddress(g_libjpeg_module, "EncodeToJPEGBuffer"));
        }
        g_fltlib_module = LoadLibraryW(L"FltLib.dll");
        if (g_fltlib_module != nullptr)
        {
            TrueFilterConnectCommunicationPort =
                reinterpret_cast<FilterConnectCommunicationPortFn>(
                    GetProcAddress(g_fltlib_module, "FilterConnectCommunicationPort"));
        }

        if (g_helper_mode)
        {
            if (g_self_protect_only)
            {
                // 宿主为自保护自动注入的助手只安装自保护相关钩子，不启用
                // 上游 VirusModeMaster 的关机/进程启动/输入子集。
                HookOne(reinterpret_cast<PVOID*>(&TrueTerminateProcess),
                        reinterpret_cast<PVOID>(HookTerminateProcess), 1ull << 8);
                HookOne(reinterpret_cast<PVOID*>(&TrueOpenProcess),
                        reinterpret_cast<PVOID>(HookOpenProcess), 1ull << 39);
                HookOne(reinterpret_cast<PVOID*>(&TrueNtOpenProcess),
                        reinterpret_cast<PVOID>(HookNtOpenProcess), 1ull << 40);
                HookOne(reinterpret_cast<PVOID*>(&TrueNtTerminateProcess),
                        reinterpret_cast<PVOID>(HookNtTerminateProcess), 1ull << 41);
                if (g_hook_failed != 0)
                {
                    wchar_t text[64] = {};
                    swprintf_s(text, L"自保护钩子安装失败：0x%llX", g_hook_failed);
                    GuardLog(text, L'D');
                }
                return g_hooked != 0;
            }
            // 上游 VirusModeMaster：助手只安装关机、进程启动与输入钩子，
            // 不碰窗口/屏幕/设备等学生端专用防护；自保护所需的进程结束
            // 拦截在助手模式也会安装，未开启自保护时直接放行。
            HookOne(reinterpret_cast<PVOID*>(&TrueTerminateProcess),
                    reinterpret_cast<PVOID>(HookTerminateProcess), 1ull << 8);
            HookOne(reinterpret_cast<PVOID*>(&TrueOpenProcess),
                    reinterpret_cast<PVOID>(HookOpenProcess), 1ull << 39);
            HookOne(reinterpret_cast<PVOID*>(&TrueNtOpenProcess),
                    reinterpret_cast<PVOID>(HookNtOpenProcess), 1ull << 40);
            HookOne(reinterpret_cast<PVOID*>(&TrueNtTerminateProcess),
                    reinterpret_cast<PVOID>(HookNtTerminateProcess), 1ull << 41);
            HookOne(reinterpret_cast<PVOID*>(&TrueSetWindowsHookExW),
                    reinterpret_cast<PVOID>(HookSetWindowsHookExW), 1ull << 4);
            HookOne(reinterpret_cast<PVOID*>(&TrueSetWindowsHookExA),
                    reinterpret_cast<PVOID>(HookSetWindowsHookExA), 1ull << 5);
            HookOne(reinterpret_cast<PVOID*>(&TrueCreateProcessW),
                    reinterpret_cast<PVOID>(HookCreateProcessW), 1ull << 11);
            HookOne(reinterpret_cast<PVOID*>(&TrueCreateProcessA),
                    reinterpret_cast<PVOID>(HookCreateProcessA), 1ull << 12);
            HookOne(reinterpret_cast<PVOID*>(&TrueWinExec),
                    reinterpret_cast<PVOID>(HookWinExec), 1ull << 13);
            HookOne(reinterpret_cast<PVOID*>(&TrueExitWindowsEx),
                    reinterpret_cast<PVOID>(HookExitWindowsEx), 1ull << 28);
            HookUserLaunchHooks();
            if (g_hook_failed != 0)
            {
                wchar_t text[64] = {};
                swprintf_s(text, L"部分钩子安装失败：0x%llX", g_hook_failed);
                GuardLog(text, L'D');
            }
            return g_hooked != 0;
        }
        HookOne(reinterpret_cast<PVOID*>(&TrueGetDesktopWindow),
                reinterpret_cast<PVOID>(HookGetDesktopWindow), 1ull << 0);
        HookOne(reinterpret_cast<PVOID*>(&TrueGetWindowDC),
                reinterpret_cast<PVOID>(HookGetWindowDC), 1ull << 1);
        HookOne(reinterpret_cast<PVOID*>(&TrueCreateDCW),
                reinterpret_cast<PVOID>(HookCreateDCW), 1ull << 2);
        if (TrueDwmEnableComposition != nullptr)
        {
            // 新版 Windows 的 DwmEnableComposition 常是转发导出，钩不上也不
            // 影响假全屏；缺这一项或安装失败都不算防护失败。
            HookOne(reinterpret_cast<PVOID*>(&TrueDwmEnableComposition),
                    reinterpret_cast<PVOID>(HookDwmEnableComposition), 1ull << 3);
            g_hook_failed &= ~(1ull << 3);
        }
        HookOne(reinterpret_cast<PVOID*>(&TrueSetWindowsHookExW),
                reinterpret_cast<PVOID>(HookSetWindowsHookExW), 1ull << 4);
        HookOne(reinterpret_cast<PVOID*>(&TrueSetWindowsHookExA),
                reinterpret_cast<PVOID>(HookSetWindowsHookExA), 1ull << 5);
        HookOne(reinterpret_cast<PVOID*>(&TrueSendInput),
                reinterpret_cast<PVOID>(HookSendInput), 1ull << 6);
        HookOne(reinterpret_cast<PVOID*>(&TrueMouseEvent),
                reinterpret_cast<PVOID>(HookMouseEvent), 1ull << 7);
        HookOne(reinterpret_cast<PVOID*>(&TrueTerminateProcess),
                reinterpret_cast<PVOID>(HookTerminateProcess), 1ull << 8);
        HookOne(reinterpret_cast<PVOID*>(&TrueOpenProcess),
                reinterpret_cast<PVOID>(HookOpenProcess), 1ull << 39);
        HookOne(reinterpret_cast<PVOID*>(&TrueNtOpenProcess),
                reinterpret_cast<PVOID>(HookNtOpenProcess), 1ull << 40);
        HookOne(reinterpret_cast<PVOID*>(&TrueNtTerminateProcess),
                reinterpret_cast<PVOID>(HookNtTerminateProcess), 1ull << 41);
        HookOne(reinterpret_cast<PVOID*>(&TruePostMessageW),
                reinterpret_cast<PVOID>(HookPostMessageW), 1ull << 9);
        HookOne(reinterpret_cast<PVOID*>(&TrueSendMessageW),
                reinterpret_cast<PVOID>(HookSendMessageW), 1ull << 10);
        HookOne(reinterpret_cast<PVOID*>(&TrueCreateProcessW),
                reinterpret_cast<PVOID>(HookCreateProcessW), 1ull << 11);
        HookOne(reinterpret_cast<PVOID*>(&TrueCreateProcessA),
                reinterpret_cast<PVOID>(HookCreateProcessA), 1ull << 12);
        HookOne(reinterpret_cast<PVOID*>(&TrueWinExec),
                reinterpret_cast<PVOID>(HookWinExec), 1ull << 13);
        HookOne(reinterpret_cast<PVOID*>(&TrueSetForegroundWindow),
                reinterpret_cast<PVOID>(HookSetForegroundWindow), 1ull << 14);
        HookOne(reinterpret_cast<PVOID*>(&TrueSetWindowPos),
                reinterpret_cast<PVOID>(HookSetWindowPos), 1ull << 15);
        HookOne(reinterpret_cast<PVOID*>(&TrueDeferWindowPos),
                reinterpret_cast<PVOID>(HookDeferWindowPos), 1ull << 16);
        HookOne(reinterpret_cast<PVOID*>(&TrueMoveWindow),
                reinterpret_cast<PVOID>(HookMoveWindow), 1ull << 17);
        HookOne(reinterpret_cast<PVOID*>(&TrueShowWindow),
                reinterpret_cast<PVOID>(HookShowWindow), 1ull << 18);
#ifdef _WIN64
        // x64 的 SetWindowLongW 与 SetWindowLongPtrW 是两个独立导出，
        // 共用 bit19：任一挂钩失败都回滚，避免只拦一半形成绕过。
        bool long_w_ok = TrueSetWindowLongW != nullptr &&
                         Mhook_SetHook(reinterpret_cast<PVOID*>(&TrueSetWindowLongW),
                                       reinterpret_cast<PVOID>(HookSetWindowLongW));
        bool long_ptr_ok =
            TrueSetWindowLongPtrW != nullptr &&
            Mhook_SetHook(reinterpret_cast<PVOID*>(&TrueSetWindowLongPtrW),
                          reinterpret_cast<PVOID>(HookSetWindowLongPtrW));
        if (long_w_ok && long_ptr_ok)
        {
            g_hooked |= 1ull << 19;
        }
        else
        {
            if (long_w_ok)
                Mhook_Unhook(reinterpret_cast<PVOID*>(&TrueSetWindowLongW));
            if (long_ptr_ok)
                Mhook_Unhook(reinterpret_cast<PVOID*>(&TrueSetWindowLongPtrW));
            g_hook_failed |= 1ull << 19;
        }
#else
        HookOne(reinterpret_cast<PVOID*>(&TrueSetWindowLongW),
                reinterpret_cast<PVOID>(HookSetWindowLongW), 1ull << 19);
#endif
        HookOne(reinterpret_cast<PVOID*>(&TrueSetWindowLongA),
                reinterpret_cast<PVOID>(HookSetWindowLongA), 1ull << 20);
        HookOne(reinterpret_cast<PVOID*>(&TrueSetClassLongW),
                reinterpret_cast<PVOID>(HookSetClassLongW), 1ull << 21);
        HookOne(reinterpret_cast<PVOID*>(&TrueSetClassLongA),
                reinterpret_cast<PVOID>(HookSetClassLongA), 1ull << 22);
        HookOne(reinterpret_cast<PVOID*>(&TrueEnableMenuItem),
                reinterpret_cast<PVOID>(HookEnableMenuItem), 1ull << 23);
        HookOne(reinterpret_cast<PVOID*>(&TrueBringWindowToTop),
                reinterpret_cast<PVOID>(HookBringWindowToTop), 1ull << 24);
        HookOne(reinterpret_cast<PVOID*>(&TrueCreateFileW),
                reinterpret_cast<PVOID>(HookCreateFileW), 1ull << 25);
        HookOne(reinterpret_cast<PVOID*>(&TrueCreateFileA),
                reinterpret_cast<PVOID>(HookCreateFileA), 1ull << 26);
        HookOne(reinterpret_cast<PVOID*>(&TrueDeviceIoControl),
                reinterpret_cast<PVOID>(HookDeviceIoControl), 1ull << 27);
        HookOne(reinterpret_cast<PVOID*>(&TrueExitWindowsEx),
                reinterpret_cast<PVOID>(HookExitWindowsEx), 1ull << 28);
        HookOne(reinterpret_cast<PVOID*>(&TrueCallNextHookEx),
                reinterpret_cast<PVOID>(HookCallNextHookEx), 1ull << 29);
        HookOne(reinterpret_cast<PVOID*>(&TrueUnhookWindowsHookEx),
                reinterpret_cast<PVOID>(HookUnhookWindowsHookEx), 1ull << 30);
        HookOne(reinterpret_cast<PVOID*>(&TrueGetForegroundWindow),
                reinterpret_cast<PVOID>(HookGetForegroundWindow), 1ull << 31);
        HookOne(reinterpret_cast<PVOID*>(&TrueOpenInputDesktop),
                reinterpret_cast<PVOID>(HookOpenInputDesktop), 1ull << 32);
        HookOne(reinterpret_cast<PVOID*>(&TrueOpenDesktopA),
                reinterpret_cast<PVOID>(HookOpenDesktopA), 1ull << 33);
        HookOne(reinterpret_cast<PVOID*>(&TrueChangeDisplaySettingsW),
                reinterpret_cast<PVOID>(HookChangeDisplaySettingsW), 1ull << 34);
        if (TrueEncodeToJPEGBuffer != nullptr)
        {
            HookOne(reinterpret_cast<PVOID*>(&TrueEncodeToJPEGBuffer),
                    reinterpret_cast<PVOID>(HookEncodeToJPEGBuffer), 1ull << 35);
        }
        if (TrueFilterConnectCommunicationPort != nullptr)
        {
            HookOne(reinterpret_cast<PVOID*>(&TrueFilterConnectCommunicationPort),
                    reinterpret_cast<PVOID>(HookFilterConnectCommunicationPort),
                    1ull << 36);
        }
        HookUserLaunchHooks();
        if (g_hook_failed != 0)
        {
            wchar_t text[64] = {};
            swprintf_s(text, L"部分钩子安装失败：0x%llX", g_hook_failed);
            GuardLog(text);
        }
        return g_hooked != 0;
    }

    // 卸载全部已安装钩子；只有确认撤掉的位才从 g_hooked 清除，
    // 失败位保留以便重试。返回是否已全部卸载。
    bool UnhookAll()
    {
        uint64_t remaining = g_hooked;
        struct UnhookTarget
        {
            int bit;
            PVOID* target;
        };
        static const UnhookTarget kTargets[] = {
            {0, reinterpret_cast<PVOID*>(&TrueGetDesktopWindow)},
            {1, reinterpret_cast<PVOID*>(&TrueGetWindowDC)},
            {2, reinterpret_cast<PVOID*>(&TrueCreateDCW)},
            {3, reinterpret_cast<PVOID*>(&TrueDwmEnableComposition)},
            {4, reinterpret_cast<PVOID*>(&TrueSetWindowsHookExW)},
            {5, reinterpret_cast<PVOID*>(&TrueSetWindowsHookExA)},
            {6, reinterpret_cast<PVOID*>(&TrueSendInput)},
            {7, reinterpret_cast<PVOID*>(&TrueMouseEvent)},
            {8, reinterpret_cast<PVOID*>(&TrueTerminateProcess)},
            {9, reinterpret_cast<PVOID*>(&TruePostMessageW)},
            {10, reinterpret_cast<PVOID*>(&TrueSendMessageW)},
            {11, reinterpret_cast<PVOID*>(&TrueCreateProcessW)},
            {12, reinterpret_cast<PVOID*>(&TrueCreateProcessA)},
            {13, reinterpret_cast<PVOID*>(&TrueWinExec)},
            {14, reinterpret_cast<PVOID*>(&TrueSetForegroundWindow)},
            {15, reinterpret_cast<PVOID*>(&TrueSetWindowPos)},
            {16, reinterpret_cast<PVOID*>(&TrueDeferWindowPos)},
            {17, reinterpret_cast<PVOID*>(&TrueMoveWindow)},
            {18, reinterpret_cast<PVOID*>(&TrueShowWindow)},
            {19, reinterpret_cast<PVOID*>(&TrueSetWindowLongW)},
            {20, reinterpret_cast<PVOID*>(&TrueSetWindowLongA)},
            {21, reinterpret_cast<PVOID*>(&TrueSetClassLongW)},
            {22, reinterpret_cast<PVOID*>(&TrueSetClassLongA)},
            {23, reinterpret_cast<PVOID*>(&TrueEnableMenuItem)},
            {24, reinterpret_cast<PVOID*>(&TrueBringWindowToTop)},
            {25, reinterpret_cast<PVOID*>(&TrueCreateFileW)},
            {26, reinterpret_cast<PVOID*>(&TrueCreateFileA)},
            {27, reinterpret_cast<PVOID*>(&TrueDeviceIoControl)},
            {28, reinterpret_cast<PVOID*>(&TrueExitWindowsEx)},
            {29, reinterpret_cast<PVOID*>(&TrueCallNextHookEx)},
            {30, reinterpret_cast<PVOID*>(&TrueUnhookWindowsHookEx)},
            {31, reinterpret_cast<PVOID*>(&TrueGetForegroundWindow)},
            {32, reinterpret_cast<PVOID*>(&TrueOpenInputDesktop)},
            {33, reinterpret_cast<PVOID*>(&TrueOpenDesktopA)},
            {34, reinterpret_cast<PVOID*>(&TrueChangeDisplaySettingsW)},
            {35, reinterpret_cast<PVOID*>(&TrueEncodeToJPEGBuffer)},
            {36, reinterpret_cast<PVOID*>(&TrueFilterConnectCommunicationPort)},
            {37, reinterpret_cast<PVOID*>(&TrueCreateProcessAsUserW)},
            {38, reinterpret_cast<PVOID*>(&TrueCreateProcessWithTokenW)},
            {39, reinterpret_cast<PVOID*>(&TrueOpenProcess)},
            {40, reinterpret_cast<PVOID*>(&TrueNtOpenProcess)},
            {41, reinterpret_cast<PVOID*>(&TrueNtTerminateProcess)},
        };
        for (const UnhookTarget& item : kTargets)
        {
            const uint64_t mask = 1ull << item.bit;
            if ((remaining & mask) == 0)
            {
                continue;
            }
#ifdef _WIN64
            if (item.bit == 19)
            {
                // 首次卸载成功的一半已恢复为原函数地址，重试时 Mhook_Unhook
                // 会返回 FALSE；按当前指针是否已是原函数判断，避免 bit19
                // 永久残留在 g_hooked。
                HMODULE user32 = GetModuleHandleW(L"user32.dll");
                const bool long_w_restored =
                    TrueSetWindowLongW == nullptr ||
                    TrueSetWindowLongW == reinterpret_cast<SetWindowLongWFn>(
                                              GetProcAddress(user32, "SetWindowLongW"));
                const bool long_ptr_restored =
                    TrueSetWindowLongPtrW == nullptr ||
                    TrueSetWindowLongPtrW ==
                        reinterpret_cast<SetWindowLongPtrWFn>(
                            GetProcAddress(user32, "SetWindowLongPtrW"));
                const bool long_w =
                    long_w_restored ||
                    Mhook_Unhook(reinterpret_cast<PVOID*>(&TrueSetWindowLongW));
                const bool long_ptr =
                    long_ptr_restored ||
                    Mhook_Unhook(reinterpret_cast<PVOID*>(&TrueSetWindowLongPtrW));
                if (long_w && long_ptr)
                {
                    remaining &= ~mask;
                }
                continue;
            }
#endif
            if (Mhook_Unhook(item.target))
            {
                remaining &= ~mask;
            }
        }
        g_hooked = remaining;
        return remaining == 0;
    }

    // ---------------------------------------------------------------------------
    // 运行状态共享内存（供 Python 诊断钩子与策略）
    // ---------------------------------------------------------------------------

    int CountBits(uint64_t value)
    {
        int count = 0;
        while (value != 0)
        {
            value &= value - 1;
            ++count;
        }
        return count;
    }

    // 状态共享内存在安装、策略热更新与卸载之间共享；用一把读写锁
    // 保证 Close 不会在 Write 写到一半时解除映射。
    SRWLOCK g_status_lock = SRWLOCK_INIT;

    void EnsureGuardStatusChannelLocked()
    {
        if (g_status != nullptr)
        {
            return;
        }
        wchar_t name[64] = {};
        swprintf_s(name, L"Local\\JiyuGuardStatus_%lu", GetCurrentProcessId());
        g_status_mapping =
            CreateFileMappingW(INVALID_HANDLE_VALUE, nullptr, PAGE_READWRITE, 0,
                               sizeof(JiyuGuardStatus), name);
        if (g_status_mapping == nullptr)
        {
            static volatile LONG reported = 0;
            if (InterlockedCompareExchange(&reported, 1, 0) == 0)
            {
                wchar_t message[160] = {};
                swprintf_s(message, L"防护状态共享内存创建失败：error=%lu",
                           GetLastError());
                GuardLog(message, L'W');
            }
            return;
        }
        g_status = static_cast<JiyuGuardStatus*>(MapViewOfFile(
            g_status_mapping, FILE_MAP_WRITE, 0, 0, sizeof(JiyuGuardStatus)));
        if (g_status == nullptr)
        {
            wchar_t message[160] = {};
            swprintf_s(message, L"防护状态共享内存映射失败：error=%lu", GetLastError());
            GuardLog(message, L'W');
            CloseHandle(g_status_mapping);
            g_status_mapping = nullptr;
        }
    }

    void WriteGuardStatus()
    {
        // 卸载结束后不要再把状态区建回来：迟到的策略刷新会让宿主/界面
        // 误以为防护仍在。安装过程中 g_installed 尚未置位的中间状态由
        // 安装末尾那次写入补齐。
        if (InterlockedCompareExchange(&g_installed, 0, 0) == 0)
        {
            return;
        }
        AcquireSRWLockExclusive(&g_status_lock);
        EnsureGuardStatusChannelLocked();
        if (g_status != nullptr)
        {
            g_status->magic = JIYU_GUARD_STATUS_MAGIC;
            g_status->version = JIYU_GUARD_STATUS_VERSION;
            g_status->hooked_low = static_cast<unsigned int>(g_hooked & 0xFFFFFFFFull);
            g_status->hooked_high = static_cast<unsigned int>(g_hooked >> 32);
            g_status->failed_low =
                static_cast<unsigned int>(g_hook_failed & 0xFFFFFFFFull);
            g_status->failed_high = static_cast<unsigned int>(g_hook_failed >> 32);
            g_status->flags =
                static_cast<unsigned int>(InterlockedCompareExchange(&g_flags, 0, 0));
            g_status->reserved = static_cast<unsigned int>(
                InterlockedCompareExchange(&g_policy_reserved, 0, 0));
            g_status->source = static_cast<unsigned int>(
                InterlockedCompareExchange(&g_policy_source, 0, 0));
            MemoryBarrier();
        }
        ReleaseSRWLockExclusive(&g_status_lock);
    }

    void CloseGuardStatusChannel()
    {
        AcquireSRWLockExclusive(&g_status_lock);
        if (g_status != nullptr)
        {
            g_status->magic = 0;
            g_status->version = 0;
            g_status->hooked_low = 0;
            g_status->hooked_high = 0;
            g_status->failed_low = 0;
            g_status->failed_high = 0;
            g_status->flags = 0;
            g_status->reserved = 0;
            g_status->source = JIYU_GUARD_POLICY_SOURCE_NONE;
            MemoryBarrier();
            UnmapViewOfFile(g_status);
            g_status = nullptr;
        }
        if (g_status_mapping != nullptr)
        {
            CloseHandle(g_status_mapping);
            g_status_mapping = nullptr;
        }
        ReleaseSRWLockExclusive(&g_status_lock);
    }

    // 部分卸载失败时保留状态区，并用 reserved 高位标记未安装/仍有残留；
    // 宿主据此知道防护已不完整，必须重装或再次清理，同时保持 v1 布局兼容。
    void MarkGuardStatusUninstalled()
    {
        AcquireSRWLockExclusive(&g_status_lock);
        if (g_status != nullptr)
        {
            g_status->reserved = static_cast<unsigned int>(InterlockedCompareExchange(
                                     &g_policy_reserved, 0, 0)) |
                                 JIYU_GUARD_STATUS_RESIDUAL;
            g_status->hooked_low = static_cast<unsigned int>(g_hooked & 0xFFFFFFFFull);
            g_status->hooked_high = static_cast<unsigned int>(g_hooked >> 32);
            g_status->failed_low =
                static_cast<unsigned int>(g_hook_failed & 0xFFFFFFFFull);
            g_status->failed_high = static_cast<unsigned int>(g_hook_failed >> 32);
            MemoryBarrier();
        }
        ReleaseSRWLockExclusive(&g_status_lock);
    }

    void SignalHostUnloadDone()
    {
        wchar_t name[80] = {};
        swprintf_s(name, L"Local\\JiyuGuardUnloadDone_%lu",
                   static_cast<unsigned long>(g_current_pid));
        HANDLE done = OpenEventW(EVENT_MODIFY_STATE, FALSE, name);
        if (done != nullptr)
        {
            SetEvent(done);
            CloseHandle(done);
        }
    }

    void EnsureLocks()
    {
        if (!g_window_lock_ready)
        {
            InitializeCriticalSection(&g_window_lock);
            g_window_lock_ready = true;
        }
        if (!g_whitelist_lock_ready)
        {
            InitializeCriticalSection(&g_whitelist_lock);
            g_whitelist_lock_ready = true;
        }
        if (!g_confirm_lock_ready)
        {
            InitializeCriticalSection(&g_confirm_lock);
            g_confirm_lock_ready = true;
        }
        if (!g_lifecycle_lock_ready)
        {
            InitializeCriticalSection(&g_lifecycle_lock);
            g_lifecycle_lock_ready = true;
        }
    }

} // namespace

// ---------------------------------------------------------------------------
// 导出接口（符号名与 Python 侧保持一致）
// ---------------------------------------------------------------------------

extern "C" __declspec(dllexport) const char* JiyuGuardVersion()
{
    return "1.5.0";
}

// 上游 DllMain 的自检：宿主必须是极域主程序或它加载的助手进程，且同目录有
// LibTDMaster.dll，否则回 hkb:wtf 并把 PID 拉黑。本项目改成在 Install 时检查，
// 返回 -2 让 Python 记下这个 PID，下一次不再选它；消息通道可用时同时通知宿主。
bool IsExpectedStudentTarget()
{
    static const wchar_t* const kTargetNames[] = {
        L"StudentMain.exe", L"StudentMain64.exe", L"MasterHelper.exe",
        L"ProcHelper64.exe"};
    wchar_t path[MAX_PATH] = {};
    if (GetModuleFileNameW(nullptr, path, MAX_PATH) == 0)
    {
        return false;
    }
    wchar_t* name = wcsrchr(path, L'\\');
    if (name == nullptr)
    {
        return false;
    }
    bool matched = false;
    g_helper_mode = false;
    for (const wchar_t* expected : kTargetNames)
    {
        if (_wcsicmp(name + 1, expected) == 0)
        {
            matched = true;
            g_helper_mode = _wcsicmp(expected, L"StudentMain.exe") != 0 &&
                            _wcsicmp(expected, L"StudentMain64.exe") != 0;
            break;
        }
    }
    if (!matched)
    {
        return false;
    }
    // 与上游 DllMain 的自检一致：学生端必须已经加载 LibTDMaster.dll，
    // 只有同目录存在文件还不够，避免注入到改名冒牌的 StudentMain。
    // 助手进程本来就不加载它，仍按同目录文件判断。
    if (!g_helper_mode && GetModuleHandleW(L"LibTDMaster.dll") == nullptr)
    {
        return false;
    }
    name[1] = L'\0';
    if (wcslen(path) + 16 >= MAX_PATH)
    {
        return false;
    }
    wcscat_s(path, L"LibTDMaster.dll");
    return GetFileAttributesW(path) != INVALID_FILE_ATTRIBUTES;
}

extern "C" __declspec(dllexport) BOOL JiyuGuardInstall()
{
    // 安装与卸载必须串行：宿主和桌面端会各自从不同线程调用导出，并发
    // 修改同一批 mhook 补丁会让学生端执行到半截跳转并崩溃（日志里的
    // 0xC000001D / 远程线程超时都由此而来）。
    if (!g_lifecycle_lock_ready)
    {
        EnsureLocks();
    }
    EnterCriticalSection(&g_lifecycle_lock);
    struct LifecycleRelease
    {
        ~LifecycleRelease()
        {
            LeaveCriticalSection(&g_lifecycle_lock);
        }
    } release;
    if (g_instance_mutex == nullptr)
    {
        g_duplicate_instance = false;
        wchar_t name[80] = {};
        swprintf_s(name, L"Local\\JiyuGuardInstance_%lu", GetCurrentProcessId());
        g_instance_mutex = CreateMutexW(nullptr, FALSE, name);
        if (g_instance_mutex != nullptr && GetLastError() == ERROR_ALREADY_EXISTS)
        {
            // 重复实例不持有命名互斥量，否则真正例卸载后它仍让后来者
            // 命中 ERROR_ALREADY_EXISTS，误以为自己也是重复实例。
            CloseHandle(g_instance_mutex);
            g_instance_mutex = nullptr;
            g_duplicate_instance = true;
            GuardLog(L"同一进程已有防护实例，本模块保持惰性", L'W');
            return TRUE;
        }
    }
    if (g_duplicate_instance)
    {
        return TRUE;
    }
    // 令牌由目标进程里的防护副本创建：桌面端只读打开，避免桌面端以高
    // 完整性抢先建映射时中等完整性的学生端无法打开。
    EnsureAuthToken(true);
    if (g_installed)
    {
        ReadPolicy();
        LoadWhitelist();
        WriteGuardStatus();
        if (!g_helper_mode)
        {
            NotifyHostInstalled();
        }
        return TRUE;
    }
    if (!IsExpectedStudentTarget())
    {
        // 自检失败不安装任何钩子；关掉这次打开的实例互斥量，
        // 否则宿主拒绝卸载后同一进程下次加载会一直误判为重复实例。
        if (g_instance_mutex != nullptr)
        {
            CloseHandle(g_instance_mutex);
            g_instance_mutex = nullptr;
        }
        if (!g_helper_mode)
        {
            NotifyHostRejected(GetCurrentProcessId());
        }
        return -2;
    }
    if (g_hooked != 0)
    {
        // 上一次卸载有钩子没撤掉。此时再 SetHook 会在已跳转的函数头上
        // 再打一跳，形成自跳死循环；必须先重试卸载，失败就拒绝重装。
        if (!UnhookAll())
        {
            GuardLog(L"上次卸载残留钩子，拒绝重复安装", L'W');
            return FALSE;
        }
    }
    g_current_pid = GetCurrentProcessId();
    EnsureLocks();
    RefreshScreenMetrics();
    ReadPolicy();
    LoadWhitelist();
    InterlockedExchange(&g_remote_shutdown, 0);
    EnsureRemoteChannel();
    if (!g_helper_mode)
    {
        OpenProtectedDeviceHandles();
        EnsureHeartbeat();
    }
    if (!StartConfirmThread())
    {
        GuardLog(L"确认框线程启动失败，远程命令改走共享内存确认", L'W');
    }
    if (!g_helper_mode && !StartGuardWindow())
    {
        // 无交互桌面（Session 0/容器）时窗口线程可能起不来；钩子仍可
        // 工作，只是反监视拿不到伪桌面、界面没有状态窗。上游同样不把
        // 这种环境当成安装失败。
        GuardLog(L"状态窗线程启动失败，防护以降级模式运行", L'W');
    }
    InterlockedExchange(&g_installed, HookAll() ? 1 : 0);
    WriteGuardStatus();
    if (InterlockedCompareExchange(&g_installed, 0, 0) == 0)
    {
        GuardLog(L"防护安装失败：有钩子未能安装", L'E');
        StopGuardWindow();
        StopConfirmThread();
        UnhookAll();
        CloseProtectedDeviceHandles();
        CloseRemoteChannel();
        CloseHeartbeat();
        CloseGuardStatusChannel();
        // 安装失败不占用实例锁，允许桌面端稍后重试。
        if (g_instance_mutex != nullptr)
        {
            CloseHandle(g_instance_mutex);
            g_instance_mutex = nullptr;
        }
        return FALSE;
    }
    // 右键菜单与防护同生命周期：guard 已注入学生端时才能安全子类化窗口。
    if (!g_helper_mode)
    {
        StartGuardMenu();
        NotifyHostInstalled();
    }
    wchar_t summary[192] = {};
    const wchar_t* source_name = InterlockedCompareExchange(&g_policy_source, 0, 0) ==
                                         JIYU_GUARD_POLICY_SOURCE_INI
                                     ? L"INI"
                                 : InterlockedCompareExchange(&g_policy_source, 0, 0) ==
                                         JIYU_GUARD_POLICY_SOURCE_SHARED
                                     ? L"共享内存"
                                     : L"默认";
    const int hooked = CountBits(g_hooked);
    const int failed = CountBits(g_hook_failed);
    const int optional = kGuardHookTotal - hooked - failed;
    swprintf_s(
        summary,
        L"防护已安装：钩子 %d/%d，失败 %d 个（0x%llX），按需跳过 %d 个，策略来源 %s",
        hooked, kGuardHookTotal, failed, static_cast<unsigned long long>(g_hook_failed),
        optional, source_name);
    GuardLog(summary, L'I');
    return TRUE;
}

extern "C" __declspec(dllexport) int JiyuGuardUninstall()
{
    // 与 Install 共用一把生命周期锁：宿主的 hk:ckend 与桌面端的停止
    // 可能同时到达，两边各自 UnhookAll 会把 mhook 记录和函数头改坏。
    if (!g_lifecycle_lock_ready)
    {
        EnsureLocks();
    }
    EnterCriticalSection(&g_lifecycle_lock);
    struct LifecycleRelease
    {
        ~LifecycleRelease()
        {
            LeaveCriticalSection(&g_lifecycle_lock);
        }
    } release;
    if (g_duplicate_instance)
    {
        // 本模块没装过任何钩子、没建过任何通道，不能去动真正实例的现场。
        if (g_instance_mutex != nullptr)
        {
            CloseHandle(g_instance_mutex);
            g_instance_mutex = nullptr;
        }
        g_duplicate_instance = false;
        return 1;
    }
    const bool was_installed = g_installed;
    StopGuardMenu();
    // 卸载通知要在状态窗销毁前发出，发送方窗口才有效；宿主收到后只
    // 清掉受控标记，随后继续撤钩子并拆窗。
    if (was_installed && !g_helper_mode && !t_uninstall_from_host)
    {
        SendHostMessage(L"hkb:quit");
    }
    // 钩子函数可能仍在其它线程栈上；只有全部确认撤掉才允许调用方释放
    // DLL。失败位保留在 g_hooked 里，下次 Install 会先重试卸载。
    const bool unhooked = UnhookAll();
    // LibTDMaster 的锁键钩子指向本 DLL 的回调；卸载前必须由这里主动解除，
    // 否则 FreeLibrary 后下一次输入事件会跳到已释放的代码。
    bool input_unhooked = true;
    if (g_keyboard_hook != nullptr)
    {
        if (TrueUnhookWindowsHookEx != nullptr &&
            TrueUnhookWindowsHookEx(g_keyboard_hook))
        {
            g_keyboard_hook = nullptr;
            g_saved_keyboard_proc = nullptr;
        }
        else
        {
            input_unhooked = false;
        }
    }
    if (g_mouse_hook != nullptr)
    {
        if (TrueUnhookWindowsHookEx != nullptr && TrueUnhookWindowsHookEx(g_mouse_hook))
        {
            g_mouse_hook = nullptr;
            g_saved_mouse_proc = nullptr;
        }
        else
        {
            input_unhooked = false;
        }
    }
    if (input_unhooked)
    {
        UnlockKeyboardWithLibTDMaster();
    }
    // 状态窗与确认线程放在撤钩子之后处理：任一步失败时保留状态窗，宿主
    // 才能再次找到窗口发送 hk:ckend 重试卸载，而不是只能等下次安装。
    bool guard_stopped = false;
    bool confirm_stopped = false;
    if (unhooked && input_unhooked)
    {
        guard_stopped = StopGuardWindow();
        confirm_stopped = StopConfirmThread();
    }
    const bool uninstalled =
        guard_stopped && confirm_stopped && unhooked && input_unhooked;
    wchar_t summary[160] = {};
    swprintf_s(summary,
               L"卸载结果：状态窗=%d，确认线程=%d，钩子=%d，输入钩子=%d，残留=0x%llX",
               guard_stopped ? 1 : 0, confirm_stopped ? 1 : 0, unhooked ? 1 : 0,
               input_unhooked ? 1 : 0, static_cast<unsigned long long>(g_hooked));
    if (!uninstalled)
    {
        // 卸载不完整时不能关闭共享内存/设备/状态通道：残留钩子和仍在运行的
        // 窗口/确认线程还会访问它们。清掉 g_installed 让残留回调立即旁路，
        // 并用 reserved 高位在状态区标记残留，宿主据此知道仍需重装或清理。
        InterlockedExchange(&g_installed, 0);
        MarkGuardStatusUninstalled();
        GuardLog(summary, L'E');
        GuardLog(L"防护卸载不完整，保留策略状态、共享资源与实例锁等待重试", L'E');
        if (!g_helper_mode)
        {
            SignalHostUnloadDone();
        }
        return 0;
    }
    CloseProtectedDeviceHandles();
    CloseRemoteChannel();
    CloseHeartbeat();
    // 伪桌面由状态窗线程自己销毁（StopGuardWindow 已发停止消息）；
    // 这里不能跨线程 DestroyWindow，否则句柄会失效而窗口仍在。
    if (g_window_lock_ready)
    {
        EnterCriticalSection(&g_window_lock);
        g_windows.clear();
        g_can_size_windows.clear();
        LeaveCriticalSection(&g_window_lock);
    }
    InterlockedExchange(&g_locked, 0);
    InterlockedExchange(&g_is_gb_founded, 0);
    InterlockedExchange(&g_allow_all_session, 0);
    // 确认框里勾过“拒绝极域继续运行任何程序”同样要复位，否则同一学生端
    // 进程重新启用防护后仍会保持静默拒绝。
    InterlockedExchange(&g_band_all_run_override, 0);
    CloseGuardStatusChannel();
    // 清理全部结束后再通知宿主；宿主收到后才继续后续清理，保证
    // DLL_PROCESS_DETACH 里没有需要等待的线程。用命名事件而不是
    // WM_COPYDATA，是因为宿主等待期间不能处理窗口消息，发消息会互相等。
    GuardLog(summary, L'I');
    InterlockedExchange(&g_installed, 0);
    GuardLog(L"防护已卸载", L'I');
    if (!g_helper_mode)
    {
        SignalHostUnloadDone();
    }
    // 兜底清掉策略位：卸载后钩子回调即使被在飞线程再进一次，也不会
    // 按旧策略继续拦截。
    InterlockedExchange(&g_flags, 0);
    InterlockedExchange(&g_policy_reserved, 0);
    InterlockedExchange(&g_policy_source, JIYU_GUARD_POLICY_SOURCE_NONE);
    g_self_protect_only = false;
    if (g_instance_mutex != nullptr)
    {
        CloseHandle(g_instance_mutex);
        g_instance_mutex = nullptr;
    }
    return 1;
}

extern "C" __declspec(dllexport) void JiyuGuardRefresh()
{
    if (g_duplicate_instance)
    {
        // 惰性副本收到策略刷新时，转给真正安装钩子的实例，
        // 让桌面端的设置热更新仍然生效。
        HWND window = FindWindowW(kGuardClass, kGuardTitle);
        unsigned char token[32] = {};
        if (window != nullptr && ReadAuthToken(token))
        {
            const std::wstring payload = BuildAuthPayload(token, L"hk:reset");
            COPYDATASTRUCT data = {};
            data.dwData = kGuardCopyDataMagic;
            data.cbData = static_cast<DWORD>(sizeof(wchar_t) * (payload.size() + 1));
            data.lpData = const_cast<wchar_t*>(payload.c_str());
            SendMessageTimeoutW(window, WM_COPYDATA, reinterpret_cast<WPARAM>(window),
                                reinterpret_cast<LPARAM>(&data),
                                SMTO_ABORTIFHUNG | SMTO_NORMAL, 1000, nullptr);
        }
        return;
    }
    ReadPolicy();
    LoadWhitelist();
}

// 被要求自杀时等价上游 VBoom：先拆状态窗口再 ExitProcess。
// 主动爆破不拉起主程序；失联重启由 HandleHostLost 处理，见 BoomProcess 注释。
// 这是 Python/宿主主动发起的爆破，和失联自动重启无关，调用即生效；
// 未启用自杀位时也允许，避免“停止防护”被旧策略卡住。
extern "C" __declspec(dllexport) int JiyuGuardBoom()
{
    if (g_helper_mode)
    {
        // 助手进程只卸载 DLL，不能把教师的 MasterHelper/ProcHelper64 杀掉。
        return 0;
    }
    BoomProcess(1);
    return 1;
}

// 窗口子类化与菜单共用：发上游 hkb: 文本、读锁定状态、绕过自家钩子。
bool GuardSendHostMessage(const wchar_t* text)
{
    return SendHostMessage(text);
}

bool GuardIsLocked()
{
    return InterlockedCompareExchange(&g_locked, 0, 0) != 0;
}

void GuardSwitchLockState(HWND window, bool locked)
{
    SetLockState(window, locked);
}

void GuardAddCanSizeWindow(HWND window)
{
    AddCanSizeWindow(window);
}

void GuardRemoveTrackedWindow(HWND window)
{
    RemoveTrackedWindow(window);
}

BOOL GuardTrueSetWindowPos(HWND hwnd, HWND insert_after, int x, int y, int cx, int cy,
                           UINT flags)
{
    return TrueSetWindowPos ? TrueSetWindowPos(hwnd, insert_after, x, y, cx, cy, flags)
                            : SetWindowPos(hwnd, insert_after, x, y, cx, cy, flags);
}

BOOL GuardTrueMoveWindow(HWND hwnd, int x, int y, int cx, int cy, BOOL repaint)
{
    return TrueMoveWindow ? TrueMoveWindow(hwnd, x, y, cx, cy, repaint)
                          : MoveWindow(hwnd, x, y, cx, cy, repaint);
}

LONG_PTR GuardTrueSetWindowLongPtr(HWND hwnd, int index, LONG_PTR new_value)
{
#ifdef _WIN64
    return TrueSetWindowLongPtrW ? TrueSetWindowLongPtrW(hwnd, index, new_value)
                                 : SetWindowLongPtrW(hwnd, index, new_value);
#else
    if (TrueSetWindowLongW != nullptr)
    {
        return TrueSetWindowLongW(hwnd, index, static_cast<LONG>(new_value));
    }
    return SetWindowLongW(hwnd, index, static_cast<LONG>(new_value));
#endif
}

BOOL APIENTRY DllMain(HMODULE module, DWORD reason, LPVOID reserved)
{
    (void)reserved;
    if (reason == DLL_PROCESS_ATTACH)
    {
        g_module = module;
        g_current_pid = GetCurrentProcessId();
        DisableThreadLibraryCalls(module);
        // 先初始化四把锁：即使目标自检失败（Install 返回 -2），宿主随后
        // 调 Uninstall 时 StopConfirmThread/DrainConfirmQueue 也不会对
        // 全零的 CRITICAL_SECTION 调用 EnterCriticalSection。
        EnsureLocks();
        // 模块身份标记要在自检之前建立：自检失败时安装会放弃，但模块
        // 仍是本项目代码，桌面端需要能安全地调用它的导出。
        EnsureGuardIdentityChannel();
        // 与上游 dllmain.cpp 的 VLoad 一致：加载后立即安装；宿主和 Python
        // 都可能负责注入，Install 本身是幂等的。
        JiyuGuardInstall();
    }
    else if (reason == DLL_PROCESS_DETACH)
    {
        // 进程退出时所有线程都会被系统终止，这里再做 Stop/Suspend/Unhook
        // 既没有意义，也可能在加载器锁里等待其它正在退出的线程。模块正常
        // 卸载由卸载方先调用 JiyuGuardUninstall；这里只清运行标记。
        // 关闭 sidecar 句柄会释放 JSONL 写锁；此处不再执行轮转或写入。
        if (g_log_lock_file != INVALID_HANDLE_VALUE)
        {
            CloseHandle(g_log_lock_file);
            g_log_lock_file = INVALID_HANDLE_VALUE;
        }
        InterlockedExchange(&g_installed, 0);
        if (g_module_identity != nullptr)
        {
            UnmapViewOfFile(g_module_identity);
            g_module_identity = nullptr;
        }
        if (g_module_mapping != nullptr)
        {
            CloseHandle(g_module_mapping);
            g_module_mapping = nullptr;
        }
        if (g_auth_data != nullptr)
        {
            UnmapViewOfFile(g_auth_data);
            g_auth_data = nullptr;
        }
        if (g_auth_mapping != nullptr)
        {
            CloseHandle(g_auth_mapping);
            g_auth_mapping = nullptr;
        }
    }
    return TRUE;
}
