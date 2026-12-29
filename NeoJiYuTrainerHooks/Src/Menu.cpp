// SPDX-License-Identifier: MIT
// 广播窗口子类化：右键菜单、显示时窗口化、ESC 退出假全屏与 TDDesk 布局，
// 行为对应上游 JiYuTrainerHooks.cpp 的 VFixGuangBoWindow / JiYuWndProc /
// JiYuTDDeskWndProc。菜单命令统一通过 hkb: 文本交给宿主执行，注入端只维护
// 菜单勾选状态。
#include <windows.h>

#include <atomic>
#include <cwchar>
#include <memory>
#include <mutex>
#include <new>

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
    const wchar_t kMenuRecordProp[] = L"NeoJiYuTrainer.BroadcastMenu.Record";

    enum StudentVersion
    {
        kStudentVersionAuto = 0,
        kStudentVersion2010 = 1,
        kStudentVersion2016HH = 2,
    };

    struct MenuWindow
    {
        HWND hwnd = nullptr;
        WNDPROC original = nullptr;
        std::atomic<UINT_PTR> initialization_id{0};
        // 窗口销毁后属性随之移除，窗口属性与 token 不符说明 HWND 已被复用。
        UINT_PTR token = 0;
        std::atomic<bool> active{false};
        bool destroying = false;
        bool fullscreen = false;
        bool topmost = false;
    };

    std::shared_ptr<MenuWindow> g_menu_windows[kMaxMenuWindows];
    std::mutex g_menu_lock;
    bool g_menu_running = false;
    UINT_PTR g_next_initialization_id = 0;

    std::atomic<StudentVersion> g_student_version{kStudentVersionAuto};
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
        using ReadCaption = int(WINAPI*)(HWND, LPWSTR, int);
        // 读取系统保存的标题，避免 GetWindowTextW 向同进程窗口发送 WM_GETTEXT。
        // 此入口为可选项，系统缺少它时跳过菜单登记。
        static const auto read_caption = reinterpret_cast<ReadCaption>(
            GetProcAddress(GetModuleHandleW(L"user32.dll"), "InternalGetWindowText"));
        return read_caption != nullptr && read_caption(hwnd, title, capacity) > 0;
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

    StudentVersion DetectStudentVersion()
    {
        wchar_t path[MAX_PATH] = {};
        if (GetModuleFileNameW(nullptr, path, MAX_PATH) == 0)
        {
            return kStudentVersionAuto;
        }
        wchar_t version[64] = {};
        if (!GetExeInfo(path, L"ProductVersion", version, 64))
        {
            return kStudentVersionAuto;
        }
        if (wcscmp(version, L"5.01 Baseline") == 0)
        {
            return kStudentVersion2010;
        }
        if (wcscmp(version, L"2.07 CMPC") == 0)
        {
            return kStudentVersion2016HH;
        }
        return kStudentVersionAuto;
    }

    LRESULT CALLBACK TdDeskWndProc(HWND hwnd, UINT message, WPARAM wparam,
                                   LPARAM lparam);

    void LayoutTdDesk(HWND parent)
    {
        RECT client = {};
        GetClientRect(parent, &client);
        HWND desktop = nullptr;
        int tool_height = 0;
        {
            const std::lock_guard<std::mutex> lock(g_menu_lock);
            if (!g_menu_running)
            {
                return;
            }
            if (g_tddesk_wnd == nullptr || !IsWindow(g_tddesk_wnd) ||
                GetParent(g_tddesk_wnd) != parent)
            {
                g_tddesk_wnd =
                    FindWindowExW(parent, nullptr, nullptr, L"TDDesk Render Window");
                if (g_tddesk_wnd == nullptr)
                {
                    g_tddesk_tool_wnd = nullptr;
                    g_tddesk_tool_height = 0;
                    return;
                }
                g_tddesk_tool_wnd = nullptr;
                g_tddesk_tool_height = 0;
                if (g_student_version == kStudentVersion2016HH)
                {
                    g_tddesk_tool_wnd =
                        FindWindowExW(parent, g_tddesk_wnd, nullptr, L"");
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
                    GuardTrueSetWindowLongPtr(
                        g_tddesk_wnd, GWLP_WNDPROC,
                        reinterpret_cast<LONG_PTR>(TdDeskWndProc));
                }
            }
            if (!IsWindow(g_tddesk_wnd) || GetParent(g_tddesk_wnd) != parent)
            {
                g_tddesk_wnd = nullptr;
                return;
            }
            desktop = g_tddesk_wnd;
            tool_height = g_tddesk_tool_height;
        }
        ShowWindow(desktop, SW_SHOW);
        const int top = GuardIsLocked() ? 0 : tool_height;
        const int width = client.right - client.left;
        const int height = client.bottom - client.top - top;
        GuardTrueMoveWindow(desktop, 0, top, width, height, TRUE);
    }

    LRESULT CALLBACK TdDeskWndProc(HWND hwnd, UINT message, WPARAM wparam,
                                   LPARAM lparam)
    {
        int tool_height = 0;
        WNDPROC original = nullptr;
        {
            const std::lock_guard<std::mutex> lock(g_menu_lock);
            tool_height = g_tddesk_tool_height;
            original = g_tddesk_original;
        }
        if (message == WM_SIZE)
        {
            HWND parent = GetParent(hwnd);
            RECT rc_parent = {};
            GetClientRect(parent, &rc_parent);
            const int width = LOWORD(lparam);
            const int height = HIWORD(lparam);
            const int expected_width = rc_parent.right - rc_parent.left;
            const bool locked = GuardIsLocked();
            const int top = locked ? 0 : tool_height;
            const int expected_height = rc_parent.bottom - rc_parent.top - top;
            if (width != expected_width || height != expected_height)
            {
                GuardTrueMoveWindow(hwnd, 0, top, expected_width, expected_height,
                                    TRUE);
            }
        }
        else if (message == WM_RBUTTONUP || message == WM_KEYUP)
        {
            SendMessageW(GetParent(hwnd), message, wparam, lparam);
        }
        if (original != nullptr)
        {
            return CallWindowProcW(original, hwnd, message, wparam, lparam);
        }
        return DefWindowProcW(hwnd, message, wparam, lparam);
    }

    void SendHostCommand(const wchar_t* text)
    {
        GuardSendHostMessage(text);
    }

    void SyncMenuChecks(MenuWindow* item)
    {
        if (!item->active || !IsWindow(item->hwnd))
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
        if (!item->active || !IsWindow(item->hwnd))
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
        if (!item->active || !IsWindow(item->hwnd))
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
        if (!item->active || !IsWindow(item->hwnd))
        {
            return;
        }
        HMENU menu = GetSystemMenu(item->hwnd, FALSE);
        if (menu == nullptr)
        {
            return;
        }
        const bool missing_full =
            GetMenuState(menu, kMenuFull, MF_BYCOMMAND) == UINT(-1);
        const bool missing_topmost =
            GetMenuState(menu, kMenuTopmost, MF_BYCOMMAND) == UINT(-1);
        if (missing_full && missing_topmost)
        {
            AppendMenuW(menu, MF_SEPARATOR, 0, nullptr);
        }
        if (missing_full)
        {
            AppendMenuW(menu, MF_STRING, kMenuFull, L"广播窗口全屏");
        }
        if (missing_topmost)
        {
            AppendMenuW(menu, MF_STRING, kMenuTopmost, L"广播窗口置顶");
        }
        SyncMenuChecks(item);
    }

    void ShowContextMenu(MenuWindow* item, HWND hwnd)
    {
        if (!item->active || !IsWindow(item->hwnd))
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
        if (command != 0 && item->active)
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
                            MB_YESNO | MB_ICONEXCLAMATION) == IDYES &&
                item->active)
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

    UINT MenuInitializationMessage()
    {
        static const UINT message =
            RegisterWindowMessageW(L"NeoJiYuTrainer.BroadcastMenu.Initialize");
        return message;
    }

    // 调用方持有 g_menu_lock。
    std::shared_ptr<MenuWindow> FindMenuWindow(HWND hwnd)
    {
        for (const auto& slot : g_menu_windows)
        {
            if (slot && slot->hwnd == hwnd)
            {
                return slot;
            }
        }
        return {};
    }

    bool RestoreWindow(const MenuWindow& item)
    {
        if (!IsWindow(item.hwnd))
        {
            return true;
        }
        // 上层子类仍可能调用本过程，停用菜单并保留转发记录到窗口销毁。
        if (GetWindowLongPtrW(item.hwnd, GWLP_WNDPROC) !=
            reinterpret_cast<LONG_PTR>(MenuWndProc))
        {
            return false;
        }
        return GuardTrueSetWindowLongPtr(item.hwnd, GWLP_WNDPROC,
                                         reinterpret_cast<LONG_PTR>(item.original)) !=
               0;
    }

    void AddWindow(HWND hwnd)
    {
        if (hwnd == nullptr || !IsWindow(hwnd) || !IsCurrentProcessWindow(hwnd))
        {
            return;
        }
        wchar_t title[50] = {};
        const UINT initialize = MenuInitializationMessage();
        if (initialize == 0 || !ReadWindowTitle(hwnd, title, 50) ||
            !IsBroadcastTitle(title))
        {
            return;
        }
        const std::lock_guard<std::mutex> lock(g_menu_lock);
        if (!g_menu_running || !IsCurrentProcessWindow(hwnd))
        {
            return;
        }
        std::shared_ptr<MenuWindow>* empty_slot = nullptr;
        for (auto& slot : g_menu_windows)
        {
            if (slot && slot->hwnd == hwnd)
            {
                if (slot->token != 0 && GetPropW(hwnd, kMenuRecordProp) !=
                                            reinterpret_cast<HANDLE>(slot->token))
                {
                    // 窗口已销毁并被复用：回收旧槽位，按新窗口重新子类化。
                    slot.reset();
                }
                else
                {
                    if (slot->active || slot->destroying)
                    {
                        return;
                    }
                    slot->initialization_id = ++g_next_initialization_id;
                    slot->active =
                        PostMessageW(hwnd, initialize, slot->initialization_id.load(),
                                     0) != FALSE;
                    return;
                }
            }
            if (!slot && empty_slot == nullptr)
            {
                empty_slot = &slot;
            }
        }
        if (empty_slot == nullptr)
        {
            return;
        }
        std::shared_ptr<MenuWindow> item;
        try
        {
            item = std::make_shared<MenuWindow>();
        }
        catch (const std::bad_alloc&)
        {
            return;
        }
        item->hwnd = hwnd;
        item->initialization_id = ++g_next_initialization_id;
        // 使用实际换下的窗口过程，避免先读后换期间覆盖其他子类。
        item->original = reinterpret_cast<WNDPROC>(GuardTrueSetWindowLongPtr(
            hwnd, GWLP_WNDPROC, reinterpret_cast<LONG_PTR>(MenuWndProc)));
        if (item->original == nullptr)
        {
            return;
        }
        item->token = ++g_next_initialization_id;
        if (!SetPropW(hwnd, kMenuRecordProp, reinterpret_cast<HANDLE>(item->token)))
        {
            item->token = 0;
        }
        *empty_slot = item;
        item->active =
            PostMessageW(hwnd, initialize, item->initialization_id.load(), 0) != FALSE;
        if (!item->active && RestoreWindow(*item))
        {
            empty_slot->reset();
        }
    }

    LRESULT ForwardMenuMessage(WNDPROC original, HWND hwnd, UINT message, WPARAM wparam,
                               LPARAM lparam)
    {
        if (original != nullptr && original != MenuWndProc)
        {
            return CallWindowProcW(original, hwnd, message, wparam, lparam);
        }
        return DefWindowProcW(hwnd, message, wparam, lparam);
    }

    LRESULT CALLBACK MenuWndProc(HWND hwnd, UINT message, WPARAM wparam, LPARAM lparam)
    {
        std::shared_ptr<MenuWindow> record;
        WNDPROC original = nullptr;
        {
            const std::lock_guard<std::mutex> lock(g_menu_lock);
            record = FindMenuWindow(hwnd);
            if (record)
            {
                original = record->original;
                if (message == WM_NCDESTROY)
                {
                    record->destroying = true;
                    record->active = false;
                }
            }
            else
            {
                // 此次调用可能在窗口过程恢复之前已进入。
                original =
                    reinterpret_cast<WNDPROC>(GetWindowLongPtrW(hwnd, GWLP_WNDPROC));
            }
        }
        if (record && message == WM_NCDESTROY)
        {
            // 原窗口过程可能同步发回消息，转发链须保留到销毁消息处理结束。
            const LRESULT result =
                ForwardMenuMessage(original, hwnd, message, wparam, lparam);
            const std::lock_guard<std::mutex> lock(g_menu_lock);
            for (auto& slot : g_menu_windows)
            {
                if (slot == record)
                {
                    slot.reset();
                    break;
                }
            }
            return result;
        }
        if (message == MenuInitializationMessage())
        {
            if (record && record->active && wparam == record->initialization_id.load())
            {
                record->topmost =
                    (GetWindowLongPtrW(hwnd, GWL_EXSTYLE) & WS_EX_TOPMOST) != 0;
                AddSystemMenu(record.get());
                // 在窗口所属线程完成初始窗口化，登记线程无需等待。
                SendMessageW(hwnd, WM_SHOWWINDOW, TRUE, FALSE);
            }
            return 0;
        }
        if (!record || !record->active)
        {
            return ForwardMenuMessage(original, hwnd, message, wparam, lparam);
        }
        MenuWindow* const item = record.get();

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
            // 关闭命令或帮助框期间窗口可能已销毁，原窗口过程已收到销毁
            // 消息，不再把当前命令转发给已销毁的 HWND。
            if (!IsWindow(hwnd))
            {
                return 0;
            }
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
        default:
            break;
        }

        return ForwardMenuMessage(original, hwnd, message, wparam, lparam);
    }

}

void AddGuardMenuWindow(HWND hwnd)
{
    AddWindow(hwnd);
}

void StartGuardMenu()
{
    const StudentVersion version = DetectStudentVersion();
    const std::lock_guard<std::mutex> lock(g_menu_lock);
    g_student_version = version;
    g_menu_running = true;
}

void StopGuardMenu()
{
    HWND tddesk_wnd = nullptr;
    WNDPROC tddesk_original = nullptr;
    {
        const std::lock_guard<std::mutex> lock(g_menu_lock);
        g_menu_running = false;
        for (auto& item : g_menu_windows)
        {
            if (item)
            {
                item->active = false;
                if (!item->destroying && RestoreWindow(*item))
                {
                    item.reset();
                }
            }
        }
        tddesk_wnd = g_tddesk_wnd;
        tddesk_original = g_tddesk_original;
        g_tddesk_wnd = nullptr;
        g_tddesk_tool_wnd = nullptr;
        g_tddesk_tool_height = 0;
        g_tddesk_original = nullptr;
    }
    // TDDesk 子窗口不在菜单窗口数组里，必须单独换回原窗口过程；否则 DLL
    // 卸载后它再收到消息会跳到已经释放的代码。
    if (tddesk_wnd != nullptr && IsWindow(tddesk_wnd))
    {
        WNDPROC current =
            reinterpret_cast<WNDPROC>(GetWindowLongPtrW(tddesk_wnd, GWLP_WNDPROC));
        if (current == TdDeskWndProc && tddesk_original != nullptr)
        {
            GuardTrueSetWindowLongPtr(tddesk_wnd, GWLP_WNDPROC,
                                      reinterpret_cast<LONG_PTR>(tddesk_original));
        }
    }
}
