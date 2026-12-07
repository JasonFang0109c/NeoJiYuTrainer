// 课堂窗口的进程内实现，对应上游 JiYuTrainer 的 TrainerWorker.cpp：
// CheckIsTargetWindow 判定窗口，FixWindow 改样式，FakeFull / ManualTop 调整
// 全屏与置顶。上游由主程序用 EnumDesktopWindows 跨进程改，这里改成在自己的
// 进程里枚举与修改：代码跑在学生端内部，句柄一定有效，也不需要额外权限。
//
// 与上游的差异只有一处：上游把“允许广播窗口置顶”等开关放在主程序内存里，
// 这里通过命名共享内存从桌面端读，开关变化后下一次调用即可生效。
#include "NeoJiYuTrainerHooks.h"

#include <algorithm>
#include <string>
#include <vector>

#include <cwchar>

volatile LONG g_jiyu_fake_full = 0;

namespace
{

    // 广播窗口标题关键字，与上游 CheckWindowTextIsGb 一致。
    const wchar_t* const kBroadcastKeywords[] = {
        L"广播",
        L"演示",
        L"共享",
        L"屏幕演播室窗口",
    };
    const wchar_t* const kBlackScreenTitle = L"BlackScreen Window";
    const wchar_t* const kRenderWindowTitle = L"TDDesk Render Window";

    // 桌面端可能稍后才创建映射，这里缓存句柄与视图，失败时下次重试。
    HANDLE g_mapping = nullptr;
    JiyuWindowHeader* g_header = nullptr;
    JiyuWindowRecord* g_records = nullptr;

    void CloseShared()
    {
        if (g_header != nullptr)
        {
            UnmapViewOfFile(g_header);
            g_header = nullptr;
            g_records = nullptr;
        }
        if (g_mapping != nullptr)
        {
            CloseHandle(g_mapping);
            g_mapping = nullptr;
        }
    }

    bool OpenShared()
    {
        if (g_header != nullptr)
        {
            return true;
        }
        wchar_t name[64] = {};
        JiyuWindowSharedName(name, _countof(name), GetCurrentProcessId());
        HANDLE mapping = OpenFileMappingW(FILE_MAP_ALL_ACCESS, FALSE, name);
        if (mapping == nullptr)
        {
            // 桌面端还没建映射时自己建一个，等它打开同一块内存。
            mapping = CreateFileMappingW(INVALID_HANDLE_VALUE, nullptr, PAGE_READWRITE,
                                         0, JIYU_WINDOW_SHARED_SIZE, name);
        }
        if (mapping == nullptr)
        {
            return false;
        }
        void* view =
            MapViewOfFile(mapping, FILE_MAP_ALL_ACCESS, 0, 0, JIYU_WINDOW_SHARED_SIZE);
        if (view == nullptr)
        {
            CloseHandle(mapping);
            return false;
        }
        g_mapping = mapping;
        g_header = static_cast<JiyuWindowHeader*>(view);
        g_records = reinterpret_cast<JiyuWindowRecord*>(static_cast<char*>(view) +
                                                        JIYU_WINDOW_HEADER_SIZE);
        g_header->capacity = JIYU_WINDOW_MAX;
        return true;
    }

    std::wstring WindowTitle(HWND window)
    {
        wchar_t buffer[JIYU_WINDOW_TITLE] = {};
        const int length = GetWindowTextW(window, buffer, JIYU_WINDOW_TITLE);
        if (length > 0)
        {
            return std::wstring(buffer, static_cast<size_t>(length));
        }
        // 极域的窗口有时由另一个进程创建，GetWindowTextW 拿不到，改发消息读取。
        if (SendMessageTimeoutW(window, WM_GETTEXT, JIYU_WINDOW_TITLE,
                                reinterpret_cast<LPARAM>(buffer),
                                SMTO_ABORTIFHUNG | SMTO_BLOCK, 200, nullptr) != 0)
        {
            return std::wstring(buffer);
        }
        return std::wstring();
    }

    bool IsBlackScreenTitle(const std::wstring& title)
    {
        return _wcsicmp(title.c_str(), kBlackScreenTitle) == 0;
    }

    bool IsBroadcastTitle(const std::wstring& title)
    {
        if (title.empty() || title.find(kRenderWindowTitle) != std::wstring::npos)
        {
            return false;
        }
        for (const wchar_t* keyword : kBroadcastKeywords)
        {
            if (title.find(keyword) != std::wstring::npos)
            {
                return true;
            }
        }
        return false;
    }

    int KindOfTitle(const std::wstring& title)
    {
        if (title.empty())
        {
            return JIYU_WINDOW_KIND_OTHER;
        }
        if (IsBlackScreenTitle(title))
        {
            return JIYU_WINDOW_KIND_BLACK;
        }
        return IsBroadcastTitle(title) ? JIYU_WINDOW_KIND_BROADCAST
                                       : JIYU_WINDOW_KIND_OTHER;
    }

    bool IsFullScreenRect(HWND window)
    {
        RECT rect = {};
        if (!GetWindowRect(window, &rect))
        {
            return false;
        }
        return rect.left == 0 && rect.top == 0 &&
               rect.right == GetSystemMetrics(SM_CXSCREEN) &&
               rect.bottom == GetSystemMetrics(SM_CYSCREEN);
    }

    // 上游 CheckIsTargetWindow：先按标题判，再按“是否正好铺满屏幕”兜底。
    int KindOfWindow(HWND window, bool include_fullscreen)
    {
        const std::wstring title = WindowTitle(window);
        const int kind = KindOfTitle(title);
        if (kind != JIYU_WINDOW_KIND_OTHER)
        {
            return kind;
        }
        if (include_fullscreen && IsFullScreenRect(window))
        {
            return JIYU_WINDOW_KIND_FULLSCREEN;
        }
        return JIYU_WINDOW_KIND_OTHER;
    }

    struct CollectContext
    {
        std::vector<HWND>* found;
        bool include_fullscreen;
    };

    BOOL CALLBACK CollectChild(HWND window, LPARAM param)
    {
        auto* context = reinterpret_cast<CollectContext*>(param);
        if (KindOfWindow(window, context->include_fullscreen) != JIYU_WINDOW_KIND_OTHER)
        {
            context->found->push_back(window);
        }
        return TRUE;
    }

    BOOL CALLBACK CollectTop(HWND window, LPARAM param)
    {
        DWORD pid = 0;
        GetWindowThreadProcessId(window, &pid);
        if (pid != GetCurrentProcessId())
        {
            return TRUE;
        }
        auto* context = reinterpret_cast<CollectContext*>(param);
        if (KindOfWindow(window, context->include_fullscreen) != JIYU_WINDOW_KIND_OTHER)
        {
            context->found->push_back(window);
        }
        // 广播画面挂在顶层窗口的子窗口上，标题可能只出现在子窗口。
        EnumChildWindows(window, CollectChild, param);
        return TRUE;
    }

    std::vector<HWND> CollectTargets(bool include_fullscreen)
    {
        std::vector<HWND> found;
        CollectContext context{&found, include_fullscreen};
        EnumWindows(CollectTop, reinterpret_cast<LPARAM>(&context));
        return found;
    }

    void FillRecord(JiyuWindowRecord* record, HWND window, bool include_fullscreen)
    {
        SecureZeroMemory(record, sizeof(*record));
        record->hwnd = reinterpret_cast<unsigned __int64>(window);
        const std::wstring title = WindowTitle(window);
        wcsncpy_s(record->title, JIYU_WINDOW_TITLE, title.c_str(), _TRUNCATE);
        record->kind = KindOfWindow(window, include_fullscreen);
        record->visible = IsWindowVisible(window) ? 1 : 0;
        record->fullscreen = IsFullScreenRect(window) ? 1 : 0;
        record->topmost =
            (GetWindowLongW(window, GWL_EXSTYLE) & WS_EX_TOPMOST) != 0 ? 1 : 0;
        record->sizable =
            (GetWindowLongW(window, GWL_STYLE) & WS_OVERLAPPEDWINDOW) != 0 ? 1 : 0;
    }

    // 上游 FixWindow：黑屏窗口缩到角落并隐藏，广播窗口补边框、去掉多余置顶。
    void FixWindow(HWND window, int kind, LONG allow_top, LONG hide_black)
    {
        if (kind == JIYU_WINDOW_KIND_BLACK)
        {
            if (!hide_black)
            {
                return;
            }
            const LONG ex_style = GetWindowLongW(window, GWL_EXSTYLE);
            SetWindowLongW(window, GWL_EXSTYLE,
                           ex_style ^ (WS_EX_APPWINDOW | WS_EX_NOACTIVATE));
            GuardTrueSetWindowPos(window, nullptr, 20, 20, 90, 150,
                                  SWP_NOZORDER | SWP_DRAWFRAME | SWP_NOACTIVATE);
            ShowWindow(window, SW_HIDE);
            return;
        }

        const LONG ex_style = GetWindowLongW(window, GWL_EXSTYLE);
        if (!allow_top && (ex_style & WS_EX_TOPMOST) != 0)
        {
            SetWindowLongW(window, GWL_EXSTYLE, ex_style & ~WS_EX_TOPMOST);
            GuardTrueSetWindowPos(window, HWND_NOTOPMOST, 0, 0, 0, 0,
                                  SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE);
        }

        // 上游 gbFullManual 为假时补回标题栏与边框，否则窗口没法拖动缩放。
        if (g_jiyu_fake_full == 0)
        {
            const LONG style = GetWindowLongW(window, GWL_STYLE);
            const LONG wanted = style | WS_BORDER | WS_OVERLAPPEDWINDOW;
            if (wanted != style)
            {
                SetWindowLongW(window, GWL_STYLE, wanted);
            }
        }

        if (IsFullScreenRect(window))
        {
            const int width = GetSystemMetrics(SM_CXSCREEN) * 3 / 4;
            const int height = GetSystemMetrics(SM_CYSCREEN) * 4 / 5;
            GuardTrueSetWindowPos(
                window, nullptr, (GetSystemMetrics(SM_CXSCREEN) - width) / 2,
                (GetSystemMetrics(SM_CYSCREEN) - height) / 2, width, height,
                SWP_NOZORDER | SWP_DRAWFRAME | SWP_NOACTIVATE);
        }
        else
        {
            GuardTrueSetWindowPos(window, nullptr, 0, 0, 0, 0,
                                  SWP_NOZORDER | SWP_NOMOVE | SWP_NOSIZE |
                                      SWP_DRAWFRAME | SWP_NOACTIVATE);
        }
    }

    // 上游 FakeFull(TRUE)：铺满并置顶，同时去掉边框，让画面占满整块屏幕。
    void EnterFakeFull(HWND window)
    {
        const LONG ex_style = GetWindowLongW(window, GWL_EXSTYLE);
        SetWindowLongW(window, GWL_EXSTYLE, ex_style | WS_EX_TOPMOST);
        const LONG style = GetWindowLongW(window, GWL_STYLE);
        // 只清边框位：ESC 与看护会反复进入，异或会让边框在两次之间来回翻转。
        SetWindowLongW(window, GWL_STYLE, style & ~(WS_BORDER | WS_OVERLAPPEDWINDOW));
        const int width = GetSystemMetrics(SM_CXSCREEN);
        const int height = GetSystemMetrics(SM_CYSCREEN);
        GuardTrueSetWindowPos(window, HWND_TOPMOST, 0, 0, width, height,
                              SWP_SHOWWINDOW);
        SendMessageW(window, WM_SIZE, 0, MAKEWPARAM(width, height));
    }

    // 上游 ManualTop：只切 WS_EX_TOPMOST，不动位置与尺寸。
    void ApplyTopmost(HWND window, bool enabled)
    {
        const LONG ex_style = GetWindowLongW(window, GWL_EXSTYLE);
        const LONG wanted =
            enabled ? (ex_style | WS_EX_TOPMOST) : (ex_style & ~WS_EX_TOPMOST);
        if (wanted != ex_style)
        {
            SetWindowLongW(window, GWL_EXSTYLE, wanted);
        }
        GuardTrueSetWindowPos(window, enabled ? HWND_TOPMOST : HWND_NOTOPMOST, 0, 0, 0,
                              0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE);
    }

} // namespace

void JiyuWindowSharedName(wchar_t* buffer, int length, unsigned long pid)
{
    if (buffer == nullptr || length <= 0)
    {
        return;
    }
    swprintf_s(buffer, static_cast<size_t>(length), L"Local\\JiyuGuardWindow_%lu", pid);
}

extern "C" __declspec(dllexport) const char* JiyuWindowVersion(void)
{
    return "1.0";
}

extern "C" __declspec(dllexport) int JiyuWindowRefresh(void)
{
    if (!OpenShared())
    {
        return 0;
    }
    const bool include_fullscreen = g_header->include_fullscreen != 0;
    const std::vector<HWND> targets = CollectTargets(include_fullscreen);
    int count = 0;
    for (HWND window : targets)
    {
        if (count >= JIYU_WINDOW_MAX)
        {
            break;
        }
        FillRecord(&g_records[count], window, include_fullscreen);
        ++count;
    }
    g_header->count = count;
    return count;
}

extern "C" __declspec(dllexport) int JiyuWindowRepair(void)
{
    if (!OpenShared())
    {
        return 0;
    }
    const LONG allow_top = g_header->allow_top;
    const LONG hide_black = g_header->hide_black;
    const bool include_fullscreen = g_header->include_fullscreen != 0;
    const std::vector<HWND> targets = CollectTargets(include_fullscreen);
    int changed = 0;
    for (HWND window : targets)
    {
        const int kind = KindOfWindow(window, include_fullscreen);
        if (kind == JIYU_WINDOW_KIND_OTHER)
        {
            continue;
        }
        FixWindow(window, kind, allow_top, hide_black);
        ++changed;
    }
    // 修完顺手刷新快照，桌面端接着读就是最新状态。
    JiyuWindowRefresh();
    return changed;
}

extern "C" __declspec(dllexport) int JiyuWindowSetTopmost(void)
{
    if (!OpenShared())
    {
        return 0;
    }
    const bool enabled = g_header->topmost != 0;
    const bool include_fullscreen = g_header->include_fullscreen != 0;
    const std::vector<HWND> targets = CollectTargets(include_fullscreen);
    int changed = 0;
    for (HWND window : targets)
    {
        if (KindOfWindow(window, include_fullscreen) == JIYU_WINDOW_KIND_BLACK)
        {
            continue;
        }
        ApplyTopmost(window, enabled);
        ++changed;
    }
    JiyuWindowRefresh();
    return changed;
}

extern "C" __declspec(dllexport) int JiyuWindowSetFakeFull(void)
{
    if (!OpenShared())
    {
        return 0;
    }
    const bool enabled = g_header->fake_full != 0;
    InterlockedExchange(&g_jiyu_fake_full, enabled ? 1 : 0);
    const bool include_fullscreen = g_header->include_fullscreen != 0;
    const std::vector<HWND> targets = CollectTargets(include_fullscreen);
    int changed = 0;
    for (HWND window : targets)
    {
        const int kind = KindOfWindow(window, include_fullscreen);
        if (kind == JIYU_WINDOW_KIND_OTHER)
        {
            continue;
        }
        if (enabled)
        {
            EnterFakeFull(window);
        }
        else
        {
            FixWindow(window, kind, g_header->allow_top, g_header->hide_black);
        }
        ++changed;
    }
    JiyuWindowRefresh();
    return changed;
}
