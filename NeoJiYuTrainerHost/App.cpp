// 无界面宿主：提供课堂助手需要的消息循环、隐藏窗口与日志。
#include "App.h"

#include <shellapi.h>

#include "MsgCenter.h"
#include "NtHlp.h"
#include "TrainerWorker.h"

#include <vector>

// 课堂助手需要窗口所属线程有消息循环，否则 SetTimer 的两个定时器不会触发。
// 上游主窗口由 App.cpp 创建；这里在独立线程上建一个不可见的顶层窗口代替。
// 必须是顶层窗口而不是 message-only：上游协议用 FindWindow 按标题找到对方，
// 注入端也要能反过来找到宿主，message-only 窗口不参与 FindWindow 查找。
static const wchar_t kHostWindowTitle[] = L"NeoJiYuTrainer Main Window";
static const wchar_t kGuardWindowTitle[] = L"NeoJiYuTrainer Guard Window";
static const wchar_t kGuardSenderClass[] = L"JiyuGuardSenderWindow";
static const wchar_t kGuardSenderTitle[] = L"NeoJiYuTrainer Guard Sender";
static const ULONG_PTR kGuardCopyDataMagic = 0x4A475544;
static HWND g_hostWindow = nullptr;
static HANDLE g_hostReady = nullptr;
static HANDLE g_hostThread = nullptr;
static TrainerWorkerInternal* g_hostWorker = nullptr;
static WCHAR g_hostPassword[512] = {0};
static volatile LONG g_hostPid = 0;
typedef void(__stdcall* HostNotifyCallback)(const wchar_t* text);
static HostNotifyCallback g_notifyCallback = nullptr;

static void NotifyHost(const wchar_t* text)
{
    // 与上游 MainWindow::OnResolveBlackScreenWindow / OnAllowGbTop 一样，
    // 直接在宿主进程内回调界面，不再绕 WM_COPYDATA。
    if (g_notifyCallback != nullptr && text != nullptr)
    {
        g_notifyCallback(text);
    }
}

void JiyuTrainerSetNotifyCallback(HostNotifyCallback callback)
{
    g_notifyCallback = callback;
}

class JiyuHostCallback : public TrainerWorkerCallback
{
public:
    void OnUpdateStudentMainInfo(bool running, LPCWSTR fullPath, DWORD pid,
                                 bool byuser) override
    {
        InterlockedExchange(&g_hostPid, (LONG)pid);
    }
    void OnAllowGbTop() override
    {
        // 上游 MainWindow::OnAllowGbTop 无询问，直接把 AllowGbTop 置真并保存。
        if (g_hostWorker != nullptr)
        {
            g_hostWorker->SetAllowGbTop(true);
        }
        if (currentApp != nullptr && currentApp->GetSettings() != nullptr)
        {
            currentApp->GetSettings()->SetSettingBool(L"AllowGbTop", true);
        }
        NotifyHost(L"allow_top");
    }
    void OnResolveBlackScreenWindow() override
    {
        // 对应上游 MainWindow::OnResolveBlackScreenWindow 的快速提示。
        NotifyHost(L"black");
    }
    void OnSimpleMessageCallback(LPCWSTR text) override
    {
        // 注入成功/失败等简单事件直接转给 Python 界面，不再只写 Host.log。
        NotifyHost(text);
    }
    HWND GetMainHWND() override
    {
        return g_hostWindow;
    }
};

static JiyuHostCallback g_hostCallback;

// 全局热键：上游在 MainWindow 里 RegisterHotKey 并处理 WM_HOTKEY，
// 换成 Python 界面后由宿主单独建一个消息窗口做同样的事。
static HWND g_hotkeyWindow = nullptr;
static HANDLE g_hotkeyReady = nullptr;
static volatile LONG g_hotkeyMask = 0;

static LRESULT CALLBACK JiyuHotkeyProc(HWND hWnd, UINT msg, WPARAM wParam,
                                       LPARAM lParam)
{
    if (msg == WM_HOTKEY)
    {
        // 低 16 位存热键 id，按位记录下来等界面来取。
        InterlockedOr(&g_hotkeyMask, 1L << (((int)wParam) & 0x0F));
        return 0;
    }
    if (msg == WM_APP + 1)
    {
        // RegisterHotKey 只允许在窗口所属线程调用，这里代界面线程注册。
        return RegisterHotKey(hWnd, (int)wParam, LOWORD(lParam), HIWORD(lParam)) ? 1
                                                                                 : 0;
    }
    if (msg == WM_APP + 2)
    {
        return UnregisterHotKey(hWnd, (int)wParam) ? 1 : 0;
    }
    return DefWindowProcW(hWnd, msg, wParam, lParam);
}

static DWORD WINAPI JiyuHotkeyThread(LPVOID)
{
    WNDCLASSEXW wc = {sizeof(wc)};
    wc.lpfnWndProc = JiyuHotkeyProc;
    wc.hInstance = GetModuleHandleW(nullptr);
    wc.lpszClassName = L"NeoJiYuTrainerHotkeyHost";
    RegisterClassExW(&wc);
    g_hotkeyWindow = CreateWindowExW(0, wc.lpszClassName, L"", 0, 0, 0, 0, 0,
                                     HWND_MESSAGE, nullptr, wc.hInstance, nullptr);
    if (g_hotkeyWindow == nullptr)
    {
        SetEvent(g_hotkeyReady);
        return 0;
    }
    SetEvent(g_hotkeyReady);
    MSG msg;
    while (GetMessageW(&msg, nullptr, 0, 0) > 0)
    {
        TranslateMessage(&msg);
        DispatchMessageW(&msg);
    }
    return 0;
}

bool JiyuHotkeyEnsureWindow(void)
{
    if (g_hotkeyWindow != nullptr)
        return true;
    if (g_hotkeyReady == nullptr)
    {
        g_hotkeyReady = CreateEventW(nullptr, TRUE, FALSE, nullptr);
        if (g_hotkeyReady == nullptr)
            return false;
        CreateThread(nullptr, 0, JiyuHotkeyThread, nullptr, 0, nullptr);
    }
    WaitForSingleObject(g_hotkeyReady, 3000);
    return g_hotkeyWindow != nullptr;
}

int JiyuHotkeyRegisterHost(int id, unsigned int modifiers, unsigned int key)
{
    if (!JiyuHotkeyEnsureWindow())
        return 0;
    return (int)SendMessageW(g_hotkeyWindow, WM_APP + 1, (WPARAM)id,
                             MAKEWPARAM(modifiers, key));
}

int JiyuHotkeyUnregisterHost(int id)
{
    if (g_hotkeyWindow == nullptr)
        return 0;
    return (int)SendMessageW(g_hotkeyWindow, WM_APP + 2, (WPARAM)id, 0);
}

int JiyuHotkeyTakeMask(void)
{
    return (int)InterlockedExchange(&g_hotkeyMask, 0);
}

static bool IsGuardSenderWindow(DWORD expectedPid, HWND sender)
{
    if (sender == nullptr || !IsWindow(sender))
        return false;
    DWORD owner = 0;
    GetWindowThreadProcessId(sender, &owner);
    if (owner != expectedPid || owner == GetCurrentProcessId())
        return false;
    WCHAR className[128] = {};
    if (GetClassNameW(sender, className, 128) == 0)
        return false;
    WCHAR title[128] = {};
    if (GetWindowTextW(sender, title, 128) == 0)
        return false;
    const bool statusWindow = wcscmp(className, L"JiyuGuardStatusWindow") == 0 &&
                              wcscmp(title, L"NeoJiYuTrainer Guard Window") == 0;
    const bool senderWindow = wcscmp(className, kGuardSenderClass) == 0 &&
                              wcscmp(title, kGuardSenderTitle) == 0;
    return statusWindow || senderWindow;
}

static bool IsKnownGuardMessage(const std::wstring& payload, DWORD expectedPid)
{
    if (payload.rfind(L"hkb:", 0) == 0)
    {
        if (payload.rfind(L"hkb:wtf:", 0) == 0)
        {
            const wchar_t* value = payload.c_str() + 8;
            wchar_t* end = nullptr;
            const unsigned long pid = wcstoul(value, &end, 10);
            return end != value && *end == L'\0' && pid == expectedPid;
        }
        return true;
    }
    return payload == L"ukt" || payload.rfind(L"ukt:", 0) == 0 ||
           payload.rfind(L"wcd:", 0) == 0 || payload.rfind(L"vback:", 0) == 0;
}

static LRESULT CALLBACK JiyuHostProc(HWND hWnd, UINT msg, WPARAM wParam, LPARAM lParam)
{
    // 注入等待期间宿主会泵消息以接收 hkb:succ；此时卸载/结束/改配置等
    // 控制消息必须回投延后，不能在 install 还没结束时重入。密码查询
    // （WM_APP+9）只同步读注册表，不需要串行化，延后会让调用方拿到 0。
    if (g_hostWorker != nullptr && g_hostWorker->Injecting() && msg >= WM_APP + 1 &&
        msg <= WM_APP + 20 && msg != WM_APP + 9 && msg != WM_APP + 13 &&
        msg != WM_APP + 14)
    {
        if (msg == WM_APP + 10)
        {
            // lParam 是调用方栈上的路径指针，不能延后投递。
            return 0;
        }
        PostMessageW(hWnd, msg, wParam, lParam);
        return 0;
    }
    switch (msg)
    {
    case WM_APP + 1:
        if (g_hostWorker)
            g_hostWorker->Init();
        return 1;
    case WM_APP + 2:
        if (g_hostWorker)
            g_hostWorker->Start();
        return 1;
    case WM_APP + 3:
        if (g_hostWorker)
            g_hostWorker->Stop();
        return 1;
    case WM_APP + 4:
        return (g_hostWorker && g_hostWorker->Kill(true)) ? 1 : 0;
    case WM_APP + 5:
        return (g_hostWorker && g_hostWorker->Rerun(true)) ? 1 : 0;
    case WM_APP + 6:
        // 上游没有单独的“立即修复”入口，窗口由 TIMER_CK 常驻修复。
        return 0;
    case WM_APP + 15:
        if (g_hostWorker)
            g_hostWorker->SetCheckInterval((int)lParam);
        return 1;
    case WM_APP + 16:
        return 0;
    case WM_APP + 7:
        return (g_hostWorker && g_hostWorker->SwitchFakeFull()) ? 1 : 0;
    case WM_APP + 8:
        // 上游手动置顶由右键菜单发 hkb:gbtop 处理，没有单独导出。
        return 0;
    case WM_APP + 9:
    {
        if (!g_hostWorker)
            return 0;
        void* value =
            g_hostWorker->RunOperation(wParam ? TrainerWorkerOp3 : TrainerWorkerOp2);
        if (value == nullptr)
            return 0;
        wcsncpy_s(g_hostPassword, (LPCWSTR)value, _TRUNCATE);
        return 1;
    }
    case WM_APP + 10:
        return (g_hostWorker &&
                g_hostWorker->AppointStudentMainLocation((LPCWSTR)lParam))
                   ? 1
                   : 0;
    case WM_APP + 11:
        return (g_hostWorker &&
                g_hostWorker->RunOperation(TrainerWorkerOpForceUnLoadVirus))
                   ? 1
                   : 0;
    case WM_APP + 12:
        return (g_hostWorker && g_hostWorker->RunOperation(TrainerWorkerOp5)) ? 1 : 0;
    case WM_APP + 13:
        PostQuitMessage(0);
        return 1;
    case WM_APP + 14:
        return (g_hostWorker && g_hostWorker->Running()) ? 1 : 0;
    case WM_APP + 17:
        // 注入完成后由 Python 调用：把主程序路径与 INI 路径告诉注入端，
        // 对应上游 RunOperation(TrainerWorkerOp1) 的 hk:path / hk:inipath。
        if (g_hostWorker)
            g_hostWorker->RunOperation(TrainerWorkerOp1);
        return 1;
    case WM_APP + 18:
        // Python 已经用自己的注入方式装好 Hook DLL，这里只登记 PID，
        // 避免宿主的两秒探测再注入一次。
        if (g_hostWorker)
            g_hostWorker->AttachInjectedStudent((DWORD)wParam);
        return 1;
    case WM_APP + 19:
        if (g_hostWorker)
            g_hostWorker->DetachInjectedStudent();
        return 1;
    case WM_APP + 20:
        if (g_hostWorker)
            g_hostWorker->ReloadSettings();
        return 1;
    case WM_COPYDATA:
    {
        // 上游注入端用 WM_COPYDATA 发 hkb:succ、hkb:jyk、hkb:gbmfull 等文本，
        // 这里恢复这条通道；共享内存仍然保留给策略与窗口快照。
        PCOPYDATASTRUCT data = (PCOPYDATASTRUCT)lParam;
        const DWORD expectedPid =
            g_hostWorker != nullptr ? g_hostWorker->StudentMainPid() : 0;
        if (data != nullptr && data->dwData == kGuardCopyDataMagic &&
            data->lpData != nullptr && data->cbData >= sizeof(WCHAR) &&
            data->cbData <= 4096 * sizeof(WCHAR) && g_hostWorker != nullptr &&
            expectedPid > 4)
        {
            std::wstring raw((LPCWSTR)data->lpData, data->cbData / sizeof(WCHAR));
            const size_t end = raw.find(L'\0');
            if (end != std::wstring::npos)
                raw.resize(end);
            std::wstring payload;
            if (ValidateGuardAuthMessage(expectedPid, raw.c_str(), payload))
            {
                HWND sender = reinterpret_cast<HWND>(wParam);
                if (IsKnownGuardMessage(payload, expectedPid) &&
                    IsGuardSenderWindow(expectedPid, sender))
                {
                    g_hostWorker->HandleMessageFromVirus(payload.c_str());
                }
            }
        }
        return TRUE;
    }
    default:
        return DefWindowProcW(hWnd, msg, wParam, lParam);
    }
}

static DWORD WINAPI JiyuHostThread(LPVOID)
{
    WNDCLASSEXW wc = {0};
    wc.cbSize = sizeof(wc);
    wc.lpfnWndProc = JiyuHostProc;
    wc.hInstance = GetModuleHandleW(nullptr);
    wc.lpszClassName = L"NeoJiYuTrainerHostWindow";
    RegisterClassExW(&wc);

    g_hostWindow = CreateWindowExW(0, wc.lpszClassName, kHostWindowTitle, WS_OVERLAPPED,
                                   0, 0, 0, 0, nullptr, nullptr, wc.hInstance, nullptr);

    g_hostWorker = new TrainerWorkerInternal();
    g_hostWorker->SetUpdateInfoCallback(&g_hostCallback);
    SetEvent(g_hostReady);

    MSG msg;
    while (GetMessageW(&msg, nullptr, 0, 0))
    {
        TranslateMessage(&msg);
        DispatchMessageW(&msg);
    }

    delete g_hostWorker;
    g_hostWorker = nullptr;
    // 线程退出后必须复位窗口句柄，否则 HostReady 仍为真，密码/修复/网络
    // 控制会静默失败且不再回退 DLL。
    g_hostWindow = nullptr;
    return 0;
}

void JTAppInternal::StartHostWorker()
{
    if (g_hostWindow != nullptr && IsWindow(g_hostWindow))
    {
        return;
    }
    if (g_hostThread != nullptr &&
        WaitForSingleObject(g_hostThread, 0) == WAIT_OBJECT_0)
    {
        CloseHandle(g_hostThread);
        g_hostThread = nullptr;
    }
    if (g_hostWindow != nullptr && !IsWindow(g_hostWindow))
    {
        g_hostWindow = nullptr;
        g_hostWorker = nullptr;
    }
    g_hostReady = CreateEventW(nullptr, TRUE, FALSE, nullptr);
    HANDLE thread = CreateThread(nullptr, 0, JiyuHostThread, nullptr, 0, nullptr);
    if (thread != nullptr)
    {
        WaitForSingleObject(g_hostReady, 5000);
        g_hostThread = thread;
    }
    CloseHandle(g_hostReady);
    g_hostReady = nullptr;
}

// 由 JiYuApi.cpp 的课堂助手导出调用：把请求转给宿主线程执行。
bool JiyuTrainerHostReady(void)
{
    return g_hostWindow != nullptr && IsWindow(g_hostWindow) && g_hostWorker != nullptr;
}

LRESULT JiyuTrainerHostCall(UINT msg, WPARAM wParam, LPARAM lParam)
{
    if (g_hostWindow == nullptr || !IsWindow(g_hostWindow))
    {
        return 0;
    }
    return SendMessageW(g_hostWindow, msg, wParam, lParam);
}

LPCWSTR JiyuTrainerHostPassword()
{
    return g_hostPassword;
}

long JiyuTrainerHostStudentPid()
{
    return (long)g_hostPid;
}

bool JiyuTrainerHostControlled()
{
    return g_hostWorker != nullptr && g_hostWorker->Controlled();
}

bool JiyuTrainerStopHostWorker()
{
    // 宿主可能也向学生端注入过 Hook DLL；退出前卸载，避免应用关闭后
    // 学生端里留下仍在运行的防护模块。
    if (g_hostWindow != nullptr && IsWindow(g_hostWindow))
    {
        SendMessageW(g_hostWindow, WM_APP + 11, 0, 0);
        SendMessageW(g_hostWindow, WM_APP + 13, 0, 0);
    }
    // 宿主线程退出时会关闭日志与 INI；清除数据前必须等它确实结束，
    // 否则 Windows 上目录句柄未释放，删除目录会失败或文件立刻被写回。
    if (g_hostThread != nullptr)
    {
        // 注入器最长 30 秒，卸载确认/FreeLibrary 还要更久；等太短会在
        // 宿主线程仍工作时销毁对象。正常路径远快于这个上限。
        if (WaitForSingleObject(g_hostThread, 60000) != WAIT_OBJECT_0)
        {
            return false;
        }
        CloseHandle(g_hostThread);
        g_hostThread = nullptr;
    }
    return true;
}

JTApp* currentApp = nullptr;
LoggerInternal* currentLogger = nullptr;

static std::wstring JoinPath(const std::wstring& dir, LPCWSTR name)
{
    std::wstring path = dir;
    if (!path.empty() && path.back() != L'\\')
    {
        path.push_back(L'\\');
    }
    path.append(name);
    return path;
}

JTAppInternal::JTAppInternal()
    : worker(nullptr), appLogger(nullptr), appSetting(nullptr)
{
    WCHAR module[MAX_PATH] = {0};
    if (GetModuleFileNameW(nullptr, module, MAX_PATH) != 0)
    {
        fullPath.assign(module);
    }
    const size_t slash = fullPath.find_last_of(L'\\');
    fullDir = slash == std::wstring::npos ? std::wstring() : fullPath.substr(0, slash);
    RefreshPaths();
}

void JTAppInternal::SetDataDir(LPCWSTR dir)
{
    if (dir != nullptr && dir[0] != L'\0')
    {
        fullDir.assign(dir);
    }
    else
    {
        RefreshPaths();
    }
    RefreshPaths();

    // Logger 不负责建目录；Host.log 放在 Data/Log 下，先保证目录存在。
    const std::wstring logDir = JoinPath(fullDir, L"Log");
    CreateDirectoryW(logDir.c_str(), nullptr);

    if (appSetting != nullptr)
    {
        delete appSetting;
        appSetting = nullptr;
    }
    appSetting = new SettingHlpInternal(partIni.c_str());

    if (appLogger != nullptr)
    {
        appLogger->SetLogOutPut(LogOutPutFile);
        appLogger->SetLogOutPutFile(partLog.c_str());
        appLogger->LogInfo(L"原生日志已启用：%s", partLog.c_str());
    }
}

void JTAppInternal::SetHookerPath(LPCWSTR path)
{
    if (path != nullptr && path[0] != L'\0')
    {
        partHooker.assign(path);
    }
}

void JTAppInternal::RefreshPaths()
{
    partIni = JoinPath(fullDir, L"NeoJiYuTrainer.ini");
    partLog = JoinPath(fullDir, L"Log\\Host.log");
    partHooker = JoinPath(fullDir, L"NeoJiYuTrainerHooks.dll");
    partDriver = JoinPath(fullDir, L"JiYuGuardDriver.sys");
}

LPCWSTR JTAppInternal::GetPartFullPath(int partId)
{
    switch (partId)
    {
    case PART_INI:
        return partIni.c_str();
    case PART_LOG:
        return partLog.c_str();
    case PART_HOOKER:
        return partHooker.c_str();
    case PART_DRIVER:
        return partDriver.c_str();
    default:
        return fullPath.c_str();
    }
}

// 由 JiYuApi.cpp 的课堂助手导出使用：把请求转给宿主线程，取密码与 PID。
LRESULT JiyuTrainerHostCall(UINT msg, WPARAM wParam, LPARAM lParam);
LPCWSTR JiyuTrainerHostPassword();
long JiyuTrainerHostStudentPid();
bool JiyuTrainerStopHostWorker();
// 由 JiYuApi.cpp 在初始化时调用一次。
void JiyuTrainerCreateHost()
{
    if (currentApp != nullptr)
    {
        return;
    }
    // 宿主线程会通过 ntdll 原生接口枚举进程、打开/结束目标；不先解析函数
    // 指针，课堂助手 Start 后的定时器会调用空指针并带走加载 DLL 的进程。
    MLoadNt();
    JTAppInternal* host = new JTAppInternal();
    currentApp = host;

    LoggerInternal* logger = new LoggerInternal();
    // 记录全部级别（T/I/W/E），包括上游大量使用的 Log()/Log2() 定位日志；
    // 文件输出由 SetDataDir 配置，未配置前只走调试输出。
    logger->SetLogLevel(LogLevelText);
    host->SetLogger(logger);
    currentLogger = logger;
}

void JiyuTrainerSetDataDir(LPCWSTR dir)
{
    if (currentApp == nullptr)
    {
        JiyuTrainerCreateHost();
    }
    static_cast<JTAppInternal*>(currentApp)->SetDataDir(dir);
}

void JiyuTrainerApplyHookerPath(LPCWSTR path)
{
    if (currentApp == nullptr)
    {
        JiyuTrainerCreateHost();
    }
    static_cast<JTAppInternal*>(currentApp)->SetHookerPath(path);
}

void JiyuTrainerStartClassroom()
{
    if (currentApp == nullptr)
    {
        JiyuTrainerCreateHost();
    }
    static_cast<JTAppInternal*>(currentApp)->StartHostWorker();
}

void JiyuTrainerDestroyHost()
{
    if (currentApp != nullptr)
    {
        delete currentApp;
        currentApp = nullptr;
    }
    if (currentLogger != nullptr)
    {
        delete currentLogger;
        currentLogger = nullptr;
    }
}
