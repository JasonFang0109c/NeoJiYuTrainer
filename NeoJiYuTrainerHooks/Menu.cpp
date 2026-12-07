// 广播窗口子类化：右键菜单、显示时窗口化、ESC 退出假全屏与 TDDesk 布局，
// 行为对应上游 JiYuTrainerHooks.cpp 的 VFixGuangBoWindow / JiYuWndProc /
// JiYuTDDeskWndProc。菜单命令优先通过 hkb: 文本交给宿主执行，宿主不在时
// 再退回本进程直接改样式。
#include <windows.h>

#include <cwchar>
#include <string>
#include <vector>

#include "Menu.h"
#include "NeoJiYuTrainerHooks.h"

namespace
{

    // 与上游 JiYuTrainerHooks.cpp 的菜单 ID 保持一致。
    constexpr UINT kMenuTopmost = 25600;
    constexpr UINT kMenuFull = 25601;
    constexpr UINT kMenuHelpAbout = 25602;
    constexpr UINT kMenuClose = 25603;
    constexpr UINT kMenuHelp = 25604;

    constexpr int kMaxMenuWindows = 64;
    constexpr DWORD kMenuPollMs = 600;

    enum StudentVersion
    {
        kStudentVersionAuto = 0,
        kStudentVersion2010 = 1,
        kStudentVersion2016HH = 2,
    };

    struct MenuWindow
    {
        HWND hwnd;
        WNDPROC original;
        bool fullscreen;
        bool system_menu_added;
        LONG original_style;
        LONG original_exstyle;
    };

    MenuWindow g_menu_windows[kMaxMenuWindows] = {};
    int g_menu_count = 0;
    CRITICAL_SECTION g_menu_lock;
    bool g_menu_lock_ready = false;
    HANDLE g_menu_thread = nullptr;
    volatile LONG g_menu_stop = 0;

    StudentVersion g_student_version = kStudentVersionAuto;
    HWND g_tddesk_wnd = nullptr;
    HWND g_tddesk_tool_wnd = nullptr;
    int g_tddesk_tool_height = 0;
    WNDPROC g_tddesk_original = nullptr;

    bool IsBroadcastTitle(const wchar_t* title)
    {
        if (title == nullptr)
        {
            return false;
        }
        return wcsstr(title, L"广播") != nullptr || wcsstr(title, L"演示") != nullptr ||
               wcsstr(title, L"共享") != nullptr ||
               wcsstr(title, L"共享屏幕") != nullptr ||
               wcscmp(title, L"屏幕演播室窗口") == 0;
    }

    bool IsCurrentProcessWindow(HWND hwnd)
    {
        DWORD pid = 0;
        GetWindowThreadProcessId(hwnd, &pid);
        return pid == GetCurrentProcessId();
    }

    bool ReadWindowTitle(HWND hwnd, wchar_t* title, int capacity)
    {
        if (title == nullptr || capacity <= 0)
        {
            return false;
        }
        title[0] = L'\0';
        DWORD_PTR copied = 0;
        // 跨线程窗口无响应时 GetWindowTextW 会无限等待；菜单线程改用带超时的
        // WM_GETTEXT，避免一个卡死的窗口把整个右键菜单线程拖住。
        LRESULT result =
            SendMessageTimeoutW(hwnd, WM_GETTEXT, static_cast<WPARAM>(capacity),
                                reinterpret_cast<LPARAM>(title),
                                SMTO_ABORTIFHUNG | SMTO_BLOCK, 100, &copied);
        if (result == 0 && copied == 0)
        {
            return false;
        }
        title[capacity - 1] = L'\0';
        return true;
    }

    // 上游 VGetExeInfo：读 EXE 版本资源里的字符串字段。
    BOOL GetExeInfo(LPCWSTR path, LPCWSTR item, LPWSTR out, int capacity)
    {
        DWORD ignored = 0;
        const DWORD size = GetFileVersionInfoSizeW(path, &ignored);
        if (size == 0)
        {
            return FALSE;
        }
        HGLOBAL memory = GlobalAlloc(GMEM_MOVEABLE, size);
        if (memory == nullptr)
        {
            return FALSE;
        }
        void* data = GlobalLock(memory);
        if (data == nullptr)
        {
            GlobalFree(memory);
            return FALSE;
        }
        BOOL found = FALSE;
        if (GetFileVersionInfoW(path, ignored, size, data))
        {
            wchar_t translation[64] = L"041904b0";
            LPVOID value = nullptr;
            UINT length = 0;
            if (VerQueryValueW(data, L"\\VarFileInfo\\Translation", &value, &length) &&
                length >= sizeof(DWORD) && value != nullptr)
            {
                const DWORD* language = static_cast<const DWORD*>(value);
                swprintf_s(translation, L"%04x%04x", LOWORD(*language),
                           HIWORD(*language));
            }
            wchar_t query[256] = {};
            swprintf_s(query, L"\\StringFileInfo\\%s\\%s", translation, item);
            value = nullptr;
            length = 0;
            if (VerQueryValueW(data, query, &value, &length) && value != nullptr &&
                length > 0 && out != nullptr && capacity > 0)
            {
                wcsncpy_s(out, static_cast<size_t>(capacity),
                          static_cast<LPCWSTR>(value), _TRUNCATE);
                found = TRUE;
            }
        }
        GlobalUnlock(memory);
        GlobalFree(memory);
        return found;
    }

    void DetectStudentVersion()
    {
        wchar_t path[MAX_PATH] = {};
        if (GetModuleFileNameW(nullptr, path, MAX_PATH) == 0)
        {
            return;
        }
        wchar_t version[64] = {};
        if (!GetExeInfo(path, L"ProductVersion", version, 64))
        {
            return;
        }
        if (wcscmp(version, L"5.01 Baseline") == 0)
        {
            g_student_version = kStudentVersion2010;
        }
        else if (wcscmp(version, L"2.07 CMPC") == 0)
        {
            g_student_version = kStudentVersion2016HH;
        }
    }

    LRESULT CALLBACK TdDeskWndProc(HWND hwnd, UINT message, WPARAM wparam,
                                   LPARAM lparam);

    void LayoutTdDesk(HWND parent)
    {
        RECT client = {};
        GetClientRect(parent, &client);
        if (g_tddesk_wnd == nullptr || !IsWindow(g_tddesk_wnd) ||
            GetParent(g_tddesk_wnd) != parent)
        {
            g_tddesk_wnd =
                FindWindowExW(parent, nullptr, nullptr, L"TDDesk Render Window");
            if (g_tddesk_wnd == nullptr)
            {
                return;
            }
            g_tddesk_tool_wnd = nullptr;
            g_tddesk_tool_height = 0;
            if (g_student_version == kStudentVersion2016HH)
            {
                g_tddesk_tool_wnd = FindWindowExW(parent, g_tddesk_wnd, nullptr, L"");
                if (g_tddesk_tool_wnd != nullptr)
                {
                    RECT tool = {};
                    GetClientRect(g_tddesk_tool_wnd, &tool);
                    g_tddesk_tool_height = tool.bottom - tool.top;
                }
            }
            WNDPROC original = reinterpret_cast<WNDPROC>(
                GetWindowLongPtrW(g_tddesk_wnd, GWLP_WNDPROC));
            if (original != TdDeskWndProc)
            {
                g_tddesk_original = original;
                SetWindowLongPtrW(g_tddesk_wnd, GWLP_WNDPROC,
                                  reinterpret_cast<LONG_PTR>(TdDeskWndProc));
            }
        }
        if (!IsWindow(g_tddesk_wnd) || GetParent(g_tddesk_wnd) != parent)
        {
            g_tddesk_wnd = nullptr;
            return;
        }
        ShowWindow(g_tddesk_wnd, SW_SHOW);
        const int top = GuardIsLocked() ? 0 : g_tddesk_tool_height;
        const int width = client.right - client.left;
        const int height = client.bottom - client.top - top;
        GuardTrueMoveWindow(g_tddesk_wnd, 0, top, width, height, TRUE);
    }

    LRESULT CALLBACK TdDeskWndProc(HWND hwnd, UINT message, WPARAM wparam,
                                   LPARAM lparam)
    {
        if (message == WM_SIZE)
        {
            HWND parent = GetParent(hwnd);
            RECT rc_parent = {};
            GetClientRect(parent, &rc_parent);
            const int width = LOWORD(lparam);
            const int height = HIWORD(lparam);
            const int expected_width = rc_parent.right - rc_parent.left;
            const int expected_height = rc_parent.bottom - rc_parent.top -
                                        (GuardIsLocked() ? 0 : g_tddesk_tool_height);
            if (width != expected_width || height != expected_height)
            {
                GuardTrueMoveWindow(hwnd, 0, GuardIsLocked() ? 0 : g_tddesk_tool_height,
                                    expected_width, expected_height, TRUE);
            }
        }
        else if (message == WM_RBUTTONUP || message == WM_KEYUP)
        {
            SendMessageW(GetParent(hwnd), message, wparam, lparam);
        }
        if (g_tddesk_original != nullptr)
        {
            return CallWindowProcW(g_tddesk_original, hwnd, message, wparam, lparam);
        }
        return DefWindowProcW(hwnd, message, wparam, lparam);
    }

    void SendHostCommand(const wchar_t* text)
    {
        GuardSendHostMessage(text);
    }

    void SaveWindowState(MenuWindow* item)
    {
        if (item == nullptr || !IsWindow(item->hwnd))
        {
            return;
        }
        item->original_style =
            static_cast<LONG>(GetWindowLongPtrW(item->hwnd, GWL_STYLE));
        item->original_exstyle =
            static_cast<LONG>(GetWindowLongPtrW(item->hwnd, GWL_EXSTYLE));
    }

    void ApplyFullscreenLocal(MenuWindow* item, bool fullscreen)
    {
        if (item == nullptr || !IsWindow(item->hwnd))
        {
            return;
        }
        HWND hwnd = item->hwnd;
        if (fullscreen)
        {
            SaveWindowState(item);
            SetWindowLongPtrW(
                hwnd, GWL_EXSTYLE,
                static_cast<LONG_PTR>(item->original_exstyle | WS_EX_TOPMOST));
            SetWindowLongPtrW(
                hwnd, GWL_STYLE,
                static_cast<LONG_PTR>(
                    (item->original_style ^ (WS_BORDER | WS_OVERLAPPEDWINDOW)) |
                    WS_SYSMENU));
            const int width = GetSystemMetrics(SM_CXSCREEN);
            const int height = GetSystemMetrics(SM_CYSCREEN);
            GuardTrueSetWindowPos(hwnd, HWND_TOPMOST, 0, 0, width, height,
                                  SWP_SHOWWINDOW);
            SendMessageW(hwnd, WM_SIZE, MAKEWPARAM(width, height), 0);
            item->fullscreen = true;
        }
        else
        {
            SetWindowLongPtrW(
                hwnd, GWL_STYLE,
                static_cast<LONG_PTR>(
                    (item->original_style ^ (WS_BORDER | WS_OVERLAPPEDWINDOW)) |
                    WS_SYSMENU));
            SetWindowLongPtrW(
                hwnd, GWL_EXSTYLE,
                static_cast<LONG_PTR>(item->original_exstyle & ~WS_EX_TOPMOST));
            const int width = GetSystemMetrics(SM_CXSCREEN) * 3 / 4;
            const int height = GetSystemMetrics(SM_CYSCREEN) * 4 / 5;
            const int left = (GetSystemMetrics(SM_CXSCREEN) - width) / 2;
            const int top = (GetSystemMetrics(SM_CYSCREEN) - height) / 2;
            GuardTrueSetWindowPos(hwnd, HWND_NOTOPMOST, left, top, width, height,
                                  SWP_SHOWWINDOW);
            SendMessageW(hwnd, WM_SIZE, MAKEWPARAM(width, height), 0);
            item->fullscreen = false;
        }
    }

    void ToggleTopmostLocal(MenuWindow* item)
    {
        if (item == nullptr || !IsWindow(item->hwnd))
        {
            return;
        }
        LONG exstyle = static_cast<LONG>(GetWindowLongPtrW(item->hwnd, GWL_EXSTYLE));
        const bool topmost = (exstyle & WS_EX_TOPMOST) != 0;
        exstyle = topmost ? (exstyle & ~WS_EX_TOPMOST) : (exstyle | WS_EX_TOPMOST);
        SetWindowLongPtrW(item->hwnd, GWL_EXSTYLE, static_cast<LONG_PTR>(exstyle));
        GuardTrueSetWindowPos(
            item->hwnd, topmost ? HWND_NOTOPMOST : HWND_TOPMOST, 0, 0, 0, 0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW);
    }

    void ToggleFullscreen(MenuWindow* item)
    {
        if (item == nullptr || !IsWindow(item->hwnd))
        {
            return;
        }
        item->fullscreen = !item->fullscreen;
        SendHostCommand(item->fullscreen ? L"hkb:gbmfull" : L"hkb:gbmnofull");
        if (item->fullscreen)
        {
            SendHostCommand(L"hkb:gbtop");
        }
        else
        {
            SendHostCommand(L"hkb:gbuntop");
        }
        // 宿主不在时（例如只加载了 DLL、没有启动主程序）直接改本进程窗口。
        if (FindWindowW(nullptr, L"NeoJiYuTrainer Main Window") == nullptr)
        {
            ApplyFullscreenLocal(item, item->fullscreen);
        }
    }

    void ToggleTopmost(MenuWindow* item)
    {
        if (item == nullptr || !IsWindow(item->hwnd))
        {
            return;
        }
        const bool topmost =
            (GetWindowLongPtrW(item->hwnd, GWL_EXSTYLE) & WS_EX_TOPMOST) != 0;
        if (!topmost)
        {
            // 上游在未允许广播置顶时先发 algbtop，让桌面端询问用户。
            SendHostCommand(L"hkb:algbtop");
            SendHostCommand(L"hkb:gbtop");
        }
        else
        {
            SendHostCommand(L"hkb:gbuntop");
        }
        if (FindWindowW(nullptr, L"NeoJiYuTrainer Main Window") == nullptr)
        {
            ToggleTopmostLocal(item);
        }
    }

    void AddSystemMenu(MenuWindow* item)
    {
        if (item == nullptr || item->system_menu_added || !IsWindow(item->hwnd))
        {
            return;
        }
        HMENU menu = GetSystemMenu(item->hwnd, FALSE);
        if (menu == nullptr)
        {
            return;
        }
        AppendMenuW(menu, MF_SEPARATOR, 0, nullptr);
        AppendMenuW(menu, MF_STRING, kMenuFull, L"广播窗口全屏");
        AppendMenuW(menu, MF_STRING, kMenuTopmost, L"广播窗口置顶");
        item->system_menu_added = true;
    }

    void ShowContextMenu(MenuWindow* item, HWND hwnd)
    {
        if (item == nullptr || !IsWindow(item->hwnd))
        {
            return;
        }
        POINT point = {};
        GetCursorPos(&point);
        HMENU menu = CreatePopupMenu();
        if (menu == nullptr)
        {
            return;
        }
        AppendMenuW(menu, MF_STRING, kMenuHelpAbout, L"JiYuTrainer 添加的菜单");
        AppendMenuW(menu, MF_STRING, kMenuHelp, L"JiYuTrainer 帮助");
        AppendMenuW(menu, MF_SEPARATOR, 0, nullptr);
        AppendMenuW(menu, MF_STRING | (item->fullscreen ? MF_CHECKED : 0), kMenuFull,
                    L"广播窗口全屏");
        const bool topmost =
            (GetWindowLongPtrW(item->hwnd, GWL_EXSTYLE) & WS_EX_TOPMOST) != 0;
        AppendMenuW(menu, MF_STRING | (topmost ? MF_CHECKED : 0), kMenuTopmost,
                    L"广播窗口置顶");
        AppendMenuW(menu, MF_SEPARATOR, 0, nullptr);
        AppendMenuW(menu, MF_STRING, kMenuClose, L"关闭广播窗口");
        const UINT command =
            TrackPopupMenu(menu, TPM_RETURNCMD | TPM_LEFTALIGN | TPM_TOPALIGN, point.x,
                           point.y, 0, hwnd, nullptr);
        DestroyMenu(menu);
        if (command != 0)
        {
            SendMessageW(hwnd, WM_COMMAND, command, 0);
        }
    }

    void HandleCommand(MenuWindow* item, HWND hwnd, UINT command)
    {
        switch (command)
        {
        case kMenuFull:
            ToggleFullscreen(item);
            break;
        case kMenuTopmost:
            ToggleTopmost(item);
            break;
        case kMenuHelpAbout:
            MessageBoxW(hwnd,
                        L"这个右键菜单是本工具为方便控制广播全屏和窗口添加的。\n"
                        L"如果您需要打开极域自带的右键菜单，请在窗口中心右键。",
                        L"NeoJiYuTrainer 提示", MB_ICONINFORMATION);
            break;
        case kMenuHelp:
            SendHostCommand(L"hkb:showhelp");
            break;
        case kMenuClose:
            if (MessageBoxW(hwnd, L"您真的要关闭广播窗口吗？", L"NeoJiYuTrainer - 提示",
                            MB_YESNO | MB_ICONEXCLAMATION) == IDYES)
            {
                PostMessageW(hwnd, WM_CLOSE, 0, 0);
            }
            break;
        default:
            break;
        }
    }

    LRESULT CALLBACK MenuWndProc(HWND hwnd, UINT message, WPARAM wparam, LPARAM lparam);

    MenuWindow* FindMenuWindow(HWND hwnd)
    {
        for (int index = 0; index < g_menu_count; ++index)
        {
            if (g_menu_windows[index].hwnd == hwnd)
            {
                return &g_menu_windows[index];
            }
        }
        return nullptr;
    }

    void RestoreWindow(MenuWindow* item)
    {
        if (item->original != nullptr && IsWindow(item->hwnd))
        {
            SetWindowLongPtrW(item->hwnd, GWLP_WNDPROC,
                              reinterpret_cast<LONG_PTR>(item->original));
        }
        item->original = nullptr;
    }

    void RemoveWindowAt(int index)
    {
        RestoreWindow(&g_menu_windows[index]);
        g_menu_windows[index] = g_menu_windows[g_menu_count - 1];
        --g_menu_count;
    }

    void RemoveWindowNoRestore(HWND hwnd)
    {
        for (int index = 0; index < g_menu_count; ++index)
        {
            if (g_menu_windows[index].hwnd == hwnd)
            {
                g_menu_windows[index] = g_menu_windows[g_menu_count - 1];
                --g_menu_count;
                return;
            }
        }
    }

    void AddWindow(HWND hwnd)
    {
        if (hwnd == nullptr || !IsWindow(hwnd) || !IsCurrentProcessWindow(hwnd))
        {
            return;
        }
        EnterCriticalSection(&g_menu_lock);
        if (FindMenuWindow(hwnd) == nullptr && g_menu_count < kMaxMenuWindows)
        {
            wchar_t title[256] = {};
            if (ReadWindowTitle(hwnd, title, 256) && IsBroadcastTitle(title))
            {
                if (g_student_version == kStudentVersionAuto)
                {
                    DetectStudentVersion();
                }
                MenuWindow* item = &g_menu_windows[g_menu_count];
                ZeroMemory(item, sizeof(*item));
                item->hwnd = hwnd;
                item->original =
                    reinterpret_cast<WNDPROC>(GetWindowLongPtrW(hwnd, GWLP_WNDPROC));
                SaveWindowState(item);
                SetWindowLongPtrW(hwnd, GWLP_WNDPROC,
                                  reinterpret_cast<LONG_PTR>(MenuWndProc));
                AddSystemMenu(item);
                ++g_menu_count;
            }
        }
        LeaveCriticalSection(&g_menu_lock);
    }

    LRESULT CALLBACK MenuWndProc(HWND hwnd, UINT message, WPARAM wparam, LPARAM lparam)
    {
        MenuWindow* item = nullptr;
        EnterCriticalSection(&g_menu_lock);
        item = FindMenuWindow(hwnd);
        LeaveCriticalSection(&g_menu_lock);
        if (item == nullptr)
        {
            return DefWindowProcW(hwnd, message, wparam, lparam);
        }

        switch (message)
        {
        case WM_GETMINMAXINFO:
        {
            auto* info = reinterpret_cast<PMINMAXINFO>(lparam);
            info->ptMinTrackSize.x = 0;
            info->ptMinTrackSize.y = 0;
            return 0;
        }
        case WM_SHOWWINDOW:
            if (wparam)
            {
                SendMessageW(hwnd, WM_SIZE, 0, 0);
                const int width = GetSystemMetrics(SM_CXSCREEN) * 3 / 4;
                const int height = GetSystemMetrics(SM_CYSCREEN) * 4 / 5;
                GuardTrueSetWindowPos(hwnd, nullptr,
                                      (GetSystemMetrics(SM_CXSCREEN) - width) / 2,
                                      (GetSystemMetrics(SM_CYSCREEN) - height) / 2,
                                      width, height, SWP_NOZORDER | SWP_NOACTIVATE);
            }
            break;
        case WM_SIZE:
            LayoutTdDesk(hwnd);
            break;
        case WM_KEYUP:
            if (wparam == VK_ESCAPE)
            {
                const bool fake_full =
                    InterlockedCompareExchange(&g_jiyu_fake_full, 0, 0) != 0;
                // 假全屏可能由宿主或页面按钮开启，不一定经过这个菜单；按全局
                // 状态判断，ESC 时补发取消消息，不能只看 item->fullscreen。
                if (fake_full)
                {
                    item->fullscreen = false;
                    SendHostCommand(L"hkb:gbmnofull");
                    SendHostCommand(L"hkb:gbuntop");
                    if (FindWindowW(nullptr, L"NeoJiYuTrainer Main Window") == nullptr)
                    {
                        ApplyFullscreenLocal(item, false);
                    }
                }
            }
            break;
        case WM_COMMAND:
            HandleCommand(item, hwnd, LOWORD(wparam));
            break;
        case WM_SYSCOMMAND:
            if ((wparam & 0xFFF0) == SC_CLOSE)
            {
                HandleCommand(item, hwnd, kMenuClose);
                return 0;
            }
            if (wparam == kMenuFull || wparam == kMenuTopmost)
            {
                HandleCommand(item, hwnd, static_cast<UINT>(wparam));
                return 0;
            }
            break;
        case WM_RBUTTONUP:
        {
            bool show = true;
            const int x = static_cast<short>(LOWORD(lparam));
            const int y = static_cast<short>(HIWORD(lparam));
            if (g_student_version == kStudentVersion2010 && (x > 60 || y > 20))
            {
                show = false;
            }
            if (show)
            {
                ShowContextMenu(item, hwnd);
                return 0;
            }
            break;
        }
        case WM_DESTROY:
        {
            // 先保存原窗口过程，再把自己从数组里移除：移除会用末尾元素
            // 覆盖当前槽位，之后 item 可能已指向另一个窗口。
            WNDPROC original = item->original;
            EnterCriticalSection(&g_menu_lock);
            RemoveWindowNoRestore(hwnd);
            LeaveCriticalSection(&g_menu_lock);
            if (g_tddesk_wnd == hwnd)
            {
                g_tddesk_wnd = nullptr;
                g_tddesk_tool_wnd = nullptr;
                g_tddesk_tool_height = 0;
            }
            if (original != nullptr)
            {
                return CallWindowProcW(original, hwnd, message, wparam, lparam);
            }
            return DefWindowProcW(hwnd, message, wparam, lparam);
        }
        default:
            break;
        }

        if (item->original != nullptr)
        {
            return CallWindowProcW(item->original, hwnd, message, wparam, lparam);
        }
        return DefWindowProcW(hwnd, message, wparam, lparam);
    }

    void ScanWindows()
    {
        EnumWindows(
            [](HWND hwnd, LPARAM) -> BOOL
            {
                AddWindow(hwnd);
                return TRUE;
            },
            0);
        EnterCriticalSection(&g_menu_lock);
        for (int index = g_menu_count - 1; index >= 0; --index)
        {
            if (!IsWindow(g_menu_windows[index].hwnd))
            {
                RemoveWindowAt(index);
            }
        }
        LeaveCriticalSection(&g_menu_lock);
    }

    DWORD WINAPI MenuThread(LPVOID)
    {
        while (InterlockedCompareExchange(&g_menu_stop, 0, 0) == 0)
        {
            ScanWindows();
            Sleep(kMenuPollMs);
        }
        EnterCriticalSection(&g_menu_lock);
        while (g_menu_count > 0)
        {
            RemoveWindowAt(g_menu_count - 1);
        }
        LeaveCriticalSection(&g_menu_lock);
        return 0;
    }

} // namespace

void AddGuardMenuWindow(HWND hwnd)
{
    if (!g_menu_lock_ready)
    {
        return;
    }
    AddWindow(hwnd);
}

void StartGuardMenu()
{
    if (g_menu_thread != nullptr)
    {
        return;
    }
    if (!g_menu_lock_ready)
    {
        InitializeCriticalSection(&g_menu_lock);
        g_menu_lock_ready = true;
    }
    g_student_version = kStudentVersionAuto;
    DetectStudentVersion();
    InterlockedExchange(&g_menu_stop, 0);
    g_menu_thread = CreateThread(nullptr, 0, MenuThread, nullptr, 0, nullptr);
}

void StopGuardMenu()
{
    if (g_menu_thread == nullptr)
    {
        return;
    }
    InterlockedExchange(&g_menu_stop, 1);
    WaitForSingleObject(g_menu_thread, 3000);
    CloseHandle(g_menu_thread);
    g_menu_thread = nullptr;
    if (g_menu_lock_ready)
    {
        EnterCriticalSection(&g_menu_lock);
        while (g_menu_count > 0)
        {
            RemoveWindowAt(g_menu_count - 1);
        }
        LeaveCriticalSection(&g_menu_lock);
    }
    // TDDesk 子窗口不在菜单窗口数组里，必须单独换回原窗口过程；否则 DLL
    // 卸载后它再收到消息会跳到已经释放的代码。
    if (g_tddesk_wnd != nullptr && IsWindow(g_tddesk_wnd))
    {
        WNDPROC current =
            reinterpret_cast<WNDPROC>(GetWindowLongPtrW(g_tddesk_wnd, GWLP_WNDPROC));
        if (current == TdDeskWndProc && g_tddesk_original != nullptr)
        {
            SetWindowLongPtrW(g_tddesk_wnd, GWLP_WNDPROC,
                              reinterpret_cast<LONG_PTR>(g_tddesk_original));
        }
    }
    g_tddesk_wnd = nullptr;
    g_tddesk_tool_wnd = nullptr;
    g_tddesk_tool_height = 0;
    g_tddesk_original = nullptr;
}
