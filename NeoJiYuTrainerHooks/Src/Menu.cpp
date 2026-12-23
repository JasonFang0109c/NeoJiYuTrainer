// SPDX-License-Identifier: MIT
// 广播窗口子类化：右键菜单、显示时窗口化、ESC 退出假全屏与 TDDesk 布局，
// 行为对应上游 JiYuTrainerHooks.cpp 的 VFixGuangBoWindow / JiYuWndProc /
// JiYuTDDeskWndProc。菜单命令统一通过 hkb: 文本交给宿主执行，注入端只维护
// 菜单勾选状态。
#include <windows.h>

#include <cwchar>

#include "Menu.h"
#include "NeoJiYuTrainerHooks.h"

namespace
{

    // 与上游 JiYuTrainerHooks.cpp 的菜单 ID 保持一致。
    constexpr UINT kMenuTopmost = 25600;
    constexpr UINT kMenuFull = 25601;
    constexpr UINT kMenuHelpAbout = 25602;
    constexpr UINT kMenuClose = 25603;

    constexpr int kMaxMenuWindows = 64;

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
        bool topmost;
        bool system_menu_added;
    };

    MenuWindow g_menu_windows[kMaxMenuWindows] = {};
    CRITICAL_SECTION g_menu_lock;
    bool g_menu_lock_ready = false;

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
        // 菜单窗口都在本进程内，直接读标题；上游 JiYuWndProc 也这样做。
        // 这里不能在 g_menu_lock 内做跨线程消息等待，否则拖动窗口时
        // 窗口过程会卡在锁上。
        const int length = GetWindowTextW(hwnd, title, capacity);
        title[capacity - 1] = L'\0';
        return length > 0;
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
                GuardTrueSetWindowLongPtr(g_tddesk_wnd, GWLP_WNDPROC,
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

    void SyncMenuChecks(MenuWindow* item)
    {
        if (item == nullptr || !IsWindow(item->hwnd))
        {
            return;
        }
        HMENU menu = GetSystemMenu(item->hwnd, FALSE);
        if (menu == nullptr)
        {
            return;
        }
        CheckMenuItem(menu, kMenuFull, item->fullscreen ? MF_CHECKED : MF_UNCHECKED);
        CheckMenuItem(menu, kMenuTopmost, item->topmost ? MF_CHECKED : MF_UNCHECKED);
    }

    void ToggleFullscreen(MenuWindow* item)
    {
        if (item == nullptr || !IsWindow(item->hwnd))
        {
            return;
        }
        item->fullscreen = !item->fullscreen;
        // 与上游 IDM_FULL 一致：只通知宿主切换广播窗口全屏，本地不再改样式。
        SendHostCommand(item->fullscreen ? L"hkb:gbmfull" : L"hkb:gbmnofull");
        SyncMenuChecks(item);
    }

    void ToggleTopmost(MenuWindow* item)
    {
        if (item == nullptr || !IsWindow(item->hwnd))
        {
            return;
        }
        // 与上游 IDM_TOPMOST 一致：按窗口当前真实的 WS_EX_TOPMOST 决定
        // 方向，不能只翻缓存；宿主修改置顶后缓存会过期导致反向操作。
        const bool current_topmost =
            (GetWindowLongPtrW(item->hwnd, GWL_EXSTYLE) & WS_EX_TOPMOST) != 0;
        item->topmost = !current_topmost;
        if (item->topmost)
        {
            // 上游在未允许广播置顶时先发 algbtop，让桌面端询问用户。
            SendHostCommand(L"hkb:algbtop");
            SendHostCommand(L"hkb:gbtop");
        }
        else
        {
            SendHostCommand(L"hkb:gbuntop");
        }
        SyncMenuChecks(item);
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
        SyncMenuChecks(item);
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
            TrackPopupMenu(menu, TPM_RETURNCMD | TPM_LEFTALIGN | TPM_TOPALIGN,
                           point.x + 10, point.y + 10, 0, hwnd, nullptr);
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
        case kMenuClose:
            if (MessageBoxW(hwnd, L"您真的要关闭广播窗口吗？", L"NeoJiYuTrainer - 提示",
                            MB_YESNO | MB_ICONEXCLAMATION) == IDYES)
            {
                CloseWindow(hwnd);
                DestroyWindow(hwnd);
            }
            break;
        default:
            break;
        }
    }

    LRESULT CALLBACK MenuWndProc(HWND hwnd, UINT message, WPARAM wparam, LPARAM lparam);

    MenuWindow* FindMenuWindow(HWND hwnd)
    {
        for (int index = 0; index < kMaxMenuWindows; ++index)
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
            GuardTrueSetWindowLongPtr(item->hwnd, GWLP_WNDPROC,
                                      reinterpret_cast<LONG_PTR>(item->original));
        }
        item->original = nullptr;
    }

    void RemoveWindowAt(int index)
    {
        RestoreWindow(&g_menu_windows[index]);
        // 只清空槽位，不搬动其它元素：窗口过程可能拿着指向槽位的指针，
        // 交换槽位会让它读到另一个窗口的原窗口过程。
        g_menu_windows[index] = {};
    }

    void RemoveWindowNoRestore(HWND hwnd)
    {
        for (int index = 0; index < kMaxMenuWindows; ++index)
        {
            if (g_menu_windows[index].hwnd == hwnd)
            {
                g_menu_windows[index] = {};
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
        wchar_t title[50] = {};
        if (!ReadWindowTitle(hwnd, title, 50) || !IsBroadcastTitle(title))
        {
            return;
        }
        bool added = false;
        EnterCriticalSection(&g_menu_lock);
        if (FindMenuWindow(hwnd) == nullptr)
        {
            MenuWindow* slot = nullptr;
            for (int index = 0; index < kMaxMenuWindows; ++index)
            {
                if (g_menu_windows[index].hwnd == nullptr)
                {
                    slot = &g_menu_windows[index];
                    break;
                }
            }
            if (slot != nullptr)
            {
                if (g_student_version == kStudentVersionAuto)
                {
                    DetectStudentVersion();
                }
                ZeroMemory(slot, sizeof(*slot));
                slot->hwnd = hwnd;
                slot->original =
                    reinterpret_cast<WNDPROC>(GetWindowLongPtrW(hwnd, GWLP_WNDPROC));
                slot->topmost =
                    (GetWindowLongPtrW(hwnd, GWL_EXSTYLE) & WS_EX_TOPMOST) != 0;
                // 不能直接 SetWindowLongPtrW：x86 下它会被本模块自己的
                // SetWindowLongW 钩子拦截，导致子类化静默失败。
                GuardTrueSetWindowLongPtr(hwnd, GWLP_WNDPROC,
                                          reinterpret_cast<LONG_PTR>(MenuWndProc));
                AddSystemMenu(slot);
                added = true;
            }
        }
        LeaveCriticalSection(&g_menu_lock);
        if (added)
        {
            // 上游 VFixGuangBoWindow：接管窗口过程后立即触发一次
            // WM_SHOWWINDOW，让窗口先回到 3/4 × 4/5 的窗口化尺寸。
            // 必须在锁外发送，窗口过程会再次进入 g_menu_lock。
            SendMessageW(hwnd, WM_SHOWWINDOW, TRUE, FALSE);
        }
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
            else
            {
                // 与上游 JiYuWndProc 的 WM_SHOWWINDOW(FALSE) 一致：隐藏过的
                // 广播窗口下次允许改尺寸。
                GuardAddCanSizeWindow(hwnd);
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
                    // 上游 ESC 等价于再点一次“广播窗口全屏”，只发取消全屏。
                    SendHostCommand(L"hkb:gbmnofull");
                    SyncMenuChecks(item);
                }
            }
            break;
        case WM_COMMAND:
            // 上游 JiYuWndProc：2016HH 的广播工具栏用 0x07E5/0x03EC 两个
            // 按钮命令，需要转成右键菜单里的置顶/全屏。
            if (g_student_version == kStudentVersion2016HH)
            {
                if (LOWORD(wparam) == 0x07E5)
                {
                    HandleCommand(item, hwnd, kMenuTopmost);
                    return 0;
                }
                if (LOWORD(wparam) == 0x03EC)
                {
                    HandleCommand(item, hwnd, kMenuFull);
                    return 0;
                }
            }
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
            // 与上游 JiYuWndProc 的 WM_DESTROY 一致：广播窗口销毁时清掉锁定
            // 状态，避免宿主一直以为课堂还处于锁屏/锁键。
            GuardSwitchLockState(hwnd, false);
            // 同时把它从窗口修复/可改尺寸名单里移除，防止 HWND 复用后
            // 无关窗口被当成广播窗口处理。
            GuardRemoveTrackedWindow(hwnd);
            // 槽位保留到 WM_NCDESTROY 再移除，这样最后一条消息仍能转发给
            // 原窗口过程，不会让原窗口漏掉自己的销毁清理。
            break;
        }
        case WM_NCDESTROY:
        {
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

}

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
    if (!g_menu_lock_ready)
    {
        InitializeCriticalSection(&g_menu_lock);
        g_menu_lock_ready = true;
    }
    g_student_version = kStudentVersionAuto;
    DetectStudentVersion();
}

void StopGuardMenu()
{
    if (g_menu_lock_ready)
    {
        EnterCriticalSection(&g_menu_lock);
        for (int index = 0; index < kMaxMenuWindows; ++index)
        {
            if (g_menu_windows[index].hwnd != nullptr)
            {
                RemoveWindowAt(index);
            }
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
            GuardTrueSetWindowLongPtr(g_tddesk_wnd, GWLP_WNDPROC,
                                      reinterpret_cast<LONG_PTR>(g_tddesk_original));
        }
    }
    g_tddesk_wnd = nullptr;
    g_tddesk_tool_wnd = nullptr;
    g_tddesk_tool_height = 0;
    g_tddesk_original = nullptr;
}
