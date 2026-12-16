#include "stdafx.h"
#include "TrainerWorker.h"
#include <Shlwapi.h>
#include <tlhelp32.h>
#include "NeoJiYuTrainer.h"
#include "AppPublic.h"
#include "NtHlp.h"
#include "PathHelper.h"
#include "StringHlp.h"
#include "MsgCenter.h"
#include "StringSplit.h"
#include "SysHlp.h"
#include "SettingHlp.h"
#include "RegHlp.h"

extern JTApp* currentApp;
extern LoggerInternal* currentLogger;

TrainerWorkerInternal* TrainerWorkerInternal::currentTrainerWorker = nullptr;

extern NtQuerySystemInformationFun NtQuerySystemInformation;

using namespace std;

#define TIMER_RESET_PID 40115
#define TIMER_CK 40116
#define TIMER_REJECT_UNLOAD 40117

PSYSTEM_PROCESSES current_system_process = NULL;

TrainerWorkerInternal::TrainerWorkerInternal()
{
    currentTrainerWorker = this;

    // For message box center
    hMsgBoxHook =
        SetWindowsHookEx(WH_CBT,              // Type of hook
                         CBTProc,             // Hook procedure (see below)
                         NULL,                // Module handle. Must be NULL (see docs)
                         GetCurrentThreadId() // Only install for THIS thread!!!
        );
}
TrainerWorkerInternal::~TrainerWorkerInternal()
{
    if (hDesktop)
    {
        CloseDesktop(hDesktop);
        hDesktop = NULL;
    }

    UnhookWindowsHookEx(hMsgBoxHook);

    if (_policyMapping != nullptr)
    {
        CloseHandle(_policyMapping);
        _policyMapping = nullptr;
    }

    StopInternal();
    ClearProcess();

    currentTrainerWorker = nullptr;
}

void TrainerWorkerInternal::Init()
{
    if (hDesktop == nullptr)
    {
        hDesktop = OpenDesktop(L"Default", 0, FALSE, DESKTOP_ENUMERATE);
    }
    UpdateScreenSize();

    if (LocateStudentMainLocation())
        currentLogger->Log(L"已定位极域电子教室位置： %s", _StudentMainPath.c_str());
    else
        currentLogger->LogWarn(L"无法定位极域电子教室位置");

    UpdateState();
    UpdateStudentMainInfo(false);

    InitSettings();
}
void TrainerWorkerInternal::InitSettings()
{
    SettingHlp* settings = currentApp->GetSettings();
    setAutoIncludeFullWindow = settings->GetSettingBool(L"AutoIncludeFullWindow");
    setCkInterval = currentApp->GetSettings()->GetSettingInt(L"CKInterval", 3100);
    setAllowGbTop = settings->GetSettingBool(L"AllowGbTop", false);
    setAllowMonitor = settings->GetSettingBool(L"AllowMonitor", true);
    setAllowControl = settings->GetSettingBool(L"AllowControl", false);
    setProhibitCloseWindow = settings->GetSettingBool(L"ProhibitCloseWindow", true);
    setProhibitKillProcess = settings->GetSettingBool(L"ProhibitKillProcess", true);
    setDoNotShowVirusWindow = settings->GetSettingBool(L"DoNotShowVirusWindow", true);
    setAllowAllRunOp = settings->GetSettingBool(L"AllowAllRunOp", false);
    setBandAllRunOp = settings->GetSettingBool(L"BandAllRunOp", true);
    setForceDisableWatchDog = settings->GetSettingBool(L"ForceDisableWatchDog", false);
    setAutoForceKill = settings->GetSettingBool(L"AutoForceKill", false);
    const bool previousAutoGuard = setAutoGuard;
    // 本项目扩展：关闭后宿主仍扫描窗口，但不再自动注入防护；与上游
    // “停止控制器”不同，窗口修复不受影响。
    setAutoGuard = settings->GetSettingBool(L"AutoGuard", true);
    if (!previousAutoGuard && setAutoGuard && _StudentMainPid > 4)
    {
        _AutoInjectPending = true;
    }
    // 与上游 InitSettings 一致：间隔只在 1–10 秒之间有效，默认 3.1 秒；
    // 0 表示用户关闭了自动修复，必须原样保留并停掉扫描定时器。
    if (setCkInterval != 0 && (setCkInterval < 1000 || setCkInterval > 10000))
        setCkInterval = 3000;
    if (_Running && hWndMain != nullptr)
    {
        KillTimer(hWndMain, TIMER_CK);
        if (setCkInterval > 0)
            SetTimer(hWndMain, TIMER_CK, (UINT)setCkInterval, TimerProc);
    }

    RefreshHostPolicy();
    if (_StudentMainControlled || _VirusInstalled)
        SendMessageToVirus(L"hk:reset");
}
void TrainerWorkerInternal::UpdateScreenSize()
{
    screenWidth = GetSystemMetrics(SM_CXSCREEN);
    screenHeight = GetSystemMetrics(SM_CYSCREEN);
}

void TrainerWorkerInternal::Start()
{
    if (!_Running)
    {
        _Running = true;

        // Settings

        // 对应上游 TIMER_CK：按 CKInterval 定时重扫课堂窗口。间隔由界面的
        // “自动看护间隔”经 JiyuClassroomSetInterval 下推，0 表示关掉定时重扫。
        if (setCkInterval > 0)
            SetTimer(hWndMain, TIMER_CK, (UINT)setCkInterval, TimerProc);
        SetTimer(hWndMain, TIMER_RESET_PID, 2000, TimerProc);

        UpdateState();
    }
}
void TrainerWorkerInternal::Stop()
{
    if (_Running)
    {
        StopInternal();
        UpdateState();
    }
}
void TrainerWorkerInternal::StopInternal()
{
    if (_Running)
    {
        _Running = false;
        KillTimer(hWndMain, TIMER_RESET_PID);
        KillTimer(hWndMain, TIMER_CK);
    }
}

void TrainerWorkerInternal::SetUpdateInfoCallback(TrainerWorkerCallback* callback)
{
    if (callback)
    {
        _Callback = callback;
        hWndMain = callback->GetMainHWND();
    }
}

void TrainerWorkerInternal::HandleMessageFromVirus(LPCWSTR buf)
{
    wstring act(buf);
    vector<wstring> arr;
    SplitString(act, arr, L":");
    if (arr.size() >= 2)
    {
        if (arr[0] == L"hkb")
        {
            if (arr[1] == L"succ")
            {
                _StudentMainControlled = true;
                currentLogger->LogInfo(L"Receive ctl success message ");
                if (_Callback)
                    _Callback->OnBeforeSendStartConf();
                UpdateState();

                // HS
                WCHAR hs[64];
                swprintf_s(hs, L"hs:%p", (void*)hWndMain);
                SendMessageToVirus(hs);
            }
            else if (arr[1] == L"immck")
            {
                currentLogger->LogInfo(L"Receive  immck message ");
                RunCk();
            }
            else if (arr[1] == L"jyk")
            {
                if (arr.size() >= 3)
                {
                    _StudentMainRunningLock = arr[2] == L"1";
                    UpdateState();
                }
            }
            else if (arr[1] == L"algbtop")
            {
                currentLogger->LogInfo(L"Receive allow gbTop message ");
                _Callback->OnAllowGbTop();
            }
            else if (arr[1] == L"gbmfull")
            {
                gbFullManual = true;
                ManualFull(gbFullManual);
            }
            else if (arr[1] == L"gbmnofull")
            {
                if (_FakeFull)
                    FakeFull(false);
                gbFullManual = false;
                ManualFull(gbFullManual);
            }
            else if (arr[1] == L"gbuntop")
                ManualTop(false);
            else if (arr[1] == L"gbtop")
                ManualTop(true);
            else if (arr[1] == L"wtf")
            {
                // 插入了错误的目标，现在重置状态。消息来源已在宿主窗口
                // 按令牌与注入端窗口校验过，字段不足或 PID 非法时忽略。
                if (arr.size() < 3)
                {
                    currentLogger->LogWarn2(L"hkb:wtf 消息缺少 PID，已忽略");
                    return;
                }
                DWORD pid = _wtol(arr[2].c_str());
                if (pid == 0 || pid == 4)
                {
                    currentLogger->LogWarn2(L"hkb:wtf 消息的 PID 无效：%s",
                                            arr[2].c_str());
                    return;
                }
                AddFilterdPid(pid);
                // DLL 可能仍在 SendHostMessage 里等待本消息返回；延后
                // 600ms 再 FreeLibrary，避免在它的调用栈上卸载模块。
                _RejectedPid = pid;
                if (hWndMain != nullptr)
                {
                    SetTimer(hWndMain, TIMER_REJECT_UNLOAD, 600, TimerProc);
                }

                if (_StudentMainFileLocatedByProcess)
                    _StudentMainFileLocated = false;
                _StudentMainPid = 0;
                _StudentMainControlled = false;
                _VirusInstalled = false;

                currentLogger->Log(L"插入了奇怪的 StudentMain.exe");

                UpdateState();
                UpdateStudentMainInfo(false);
            }
            else if (arr[1] == L"quit")
            {
                // 注入端已卸载：清掉受控状态，避免 Kill 继续发 ss2:0。
                _StudentMainControlled = false;
                _VirusInstalled = false;
                UpdateState();
            }
        }
        else if (arr[0] == L"ukt")
        {
            const bool unlocked = arr.size() >= 2 && arr[1] == L"succ";
            if (_Callback != nullptr)
            {
                _Callback->OnSimpleMessageCallback(unlocked ? L"unlock_ok"
                                                            : L"unlock_failed");
            }
        }
        else if (arr[0] == L"wcd")
        {
            // wwcd
            int wcdc = _wtoi(arr[1].c_str());
            if (wcdc % 20 == 0)
                currentLogger->LogInfo(L"Receive watch dog message %d ", wcdc);
        }
        else if (arr[0] == L"vback")
        {
            wstring strBuff = arr[1];
            if (arr.size() > 2)
            {
                for (UINT i = 2; i < arr.size(); i++)
                    strBuff += L":" + arr[i];
            }
            currentLogger->Log(L"Receive virus echo : %s", strBuff.c_str());
        }
    }
}
void TrainerWorkerInternal::SendMessageToVirus(LPCWSTR buf)
{
    MsgCenterSendToVirus(buf, hWndMain);
}

bool TrainerWorkerInternal::Kill(bool autoWork)
{
    if (_StudentMainPid <= 4)
    {
        currentLogger->LogError(L"未找到极域主进程");
        return false;
    }
    if (_StudentMainControlled)
    {
        bool vkill = autoWork;
        if (!vkill)
        {
            MSGBOXPARAMSW mbp = {0};
            mbp.hwndOwner = hWndMain;
            mbp.lpszCaption = L"JiYuTrainer - 提示";
            mbp.lpszText = L"您是否希望使用病毒进行爆破？";
            mbp.cbSize = sizeof(MSGBOXPARAMSW);
            mbp.dwStyle = MB_ICONEXCLAMATION | MB_TOPMOST | MB_YESNOCANCEL;
            int drs = MessageBoxIndirect(&mbp);
            if (drs == IDCANCEL)
                return false;
            else if (drs == IDYES)
                vkill = true;
        }
        if (vkill)
        {
            // 状态窗不在时消息发不出去，不能就此报成功；继续走进程结束回退。
            if (MsgCenterSendToVirus(L"ss2:0", hWndMain))
            {
                return true;
            }
        }
    }

    HANDLE hProcess;
    NTSTATUS status = MOpenProcessNt(_StudentMainPid, &hProcess);
    if (!NT_SUCCESS(status))
    {
        if (status == STATUS_INVALID_CID || status == STATUS_INVALID_HANDLE)
        {
            _StudentMainPid = 0;
            _StudentMainControlled = false;
            UpdateState();
            UpdateStudentMainInfo(!autoWork);
            return true;
        }
        else
        {
            currentLogger->LogError(L"打开进程错误：0x%08X，请手动结束", status);
            return false;
        }
    }
    status = MTerminateProcessNt(0, hProcess);
    if (NT_SUCCESS(status))
    {
        _StudentMainPid = 0;
        _StudentMainControlled = false;
        UpdateState();
        UpdateStudentMainInfo(!autoWork);
        CloseHandle(hProcess);
        return TRUE;
    }
    else
    {
        if (status == STATUS_ACCESS_DENIED)
            goto FORCEKILL;
        else if (status != STATUS_INVALID_CID && status != STATUS_INVALID_HANDLE)
        {
            currentLogger->LogError(L"结束进程错误：0x%08X，请手动结束", status);
            if (!autoWork)
                MessageBox(hWndMain,
                           L"无法结束极域电子教室，您需要使用其他工具手动结束",
                           L"JiYuTrainer - 错误", MB_ICONERROR);
            ;
            CloseHandle(hProcess);
            return false;
        }
        else if (status == STATUS_INVALID_CID || status == STATUS_INVALID_HANDLE)
        {
            _StudentMainPid = 0;
            _StudentMainControlled = false;
            UpdateState();
            UpdateStudentMainInfo(!autoWork);
            CloseHandle(hProcess);
            return true;
        }
    }

FORCEKILL:
    // 旧的上游 JKRK 驱动层已删除；内核强杀由 Python 侧 DriverLoader.py
    // 通过 JiyuGuard 设备完成，这里只记录用户态结束失败。
    currentLogger->LogWarn(
        L"用户态结束学生端失败（PID %d），交由上层决定是否使用 JiyuGuard 驱动",
        _StudentMainPid);
    CloseHandle(hProcess);
    return false;
}
bool TrainerWorkerInternal::Rerun(bool autoWork)
{
    if (!_StudentMainFileLocated)
    {
        currentLogger->LogWarn(L"未找到极域电子教室");
        if (!autoWork && _Callback)
            _Callback->OnSimpleMessageCallback(
                L"<h5>我们无法在此计算机上找到极域电子教室，您需要手动启动</h5>");
        return false;
    }
    return SysHlp::RunApplication(_StudentMainPath.c_str(), NULL);
}
void* TrainerWorkerInternal::RunOperation(TrainerWorkerOp op)
{
    switch (op)
    {
    case TrainerWorkerOp1:
    {
        WCHAR s[300];
        swprintf_s(s, L"hk:path:%s", currentApp->GetFullPath());
        // 状态窗由注入端的独立线程创建，注入返回时可能还没出现；等窗口
        // 就绪再发，否则日志目录送不到，Guard 日志只会留在内存里。
        bool sent = false;
        for (int attempt = 0; attempt < 100; ++attempt)
        {
            if (MsgCenterSendToVirus(s, hWndMain))
            {
                sent = true;
                break;
            }
            Sleep(10);
        }
        if (sent)
        {
            swprintf_s(s, L"hk:inipath:%s", currentApp->GetPartFullPath(PART_INI));
            MsgCenterSendToVirus(s, hWndMain);
        }
        else
        {
            currentLogger->LogWarn(L"注入端状态窗未就绪，日志目录未送达");
        }
        break;
    }
    case TrainerWorkerOpForceUnLoadVirus:
    {
        return (void*)UnLoadAllVirus();
    }
    case TrainerWorkerOp2:
    {
        if (ReadTopDomanPassword(false))
            return (LPVOID)_TopDomainPassword.c_str();
        return nullptr;
    }
    case TrainerWorkerOp3:
    {
        if (ReadTopDomanPassword(true))
            return (LPVOID)_TopDomainPassword.c_str();
        return nullptr;
    }
    case TrainerWorkerOp5:
    {
        return (void*)UnLoadNetFilterDriver();
    }
    }
    return nullptr;
}

bool TrainerWorkerInternal::RunCk()
{
    _LastResolveWindowCount = 0;
    _FirstBlackScreenWindow = false;
    EnumDesktopWindows(hDesktop, EnumWindowsProc, (LPARAM)this);

    MsgCenterSendHWNDS(hWndMain);

    return _LastResolveWindowCount > 0;
}
void TrainerWorkerInternal::SetCheckInterval(int ms)
{
    if (ms < 0)
        ms = 0;
    if (ms > 60000)
        ms = 60000;
    setCkInterval = ms;
    if (hWndMain != nullptr && _Running)
    {
        KillTimer(hWndMain, TIMER_CK);
        if (ms > 0)
            SetTimer(hWndMain, TIMER_CK, (UINT)ms, TimerProc);
    }
}
void TrainerWorkerInternal::AttachInjectedStudent(DWORD pid)
{
    if (pid <= 4)
        return;
    if (!EnsureGuardAuthChannel(pid) && currentLogger != nullptr)
        currentLogger->LogWarn(L"打开防护消息认证通道失败，将按令牌校验回报");
    _StudentMainPid = pid;
    _StudentMainControlled = true;
    _VirusInstalled = true;
    // Python 已经完成注入，清掉重新打开开关留下的补注入标记，
    // 避免下一个探测周期对同一个 PID 再注入一次。
    _AutoInjectPending = false;
    // 下一次两秒探测让注入端重新上报锁定状态，和上游注入成功后的节奏一致。
    _NextLoopGetCkStat = true;
    UpdateState();
    UpdateStudentMainInfo(false);
}
void TrainerWorkerInternal::DetachInjectedStudent()
{
    _StudentMainControlled = false;
    _VirusInstalled = false;
    _NextLoopGetCkStat = false;
    _AutoInjectPending = false;
    UpdateState();
}
void TrainerWorkerInternal::RunResetPid()
{
    if (!FlushProcess())
    {
        // 进程快照拿不到时不要继续遍历旧/空缓冲，等下一个 2 秒周期重试。
        return;
    }

    // CK GET STAT DELAY
    if (_NextLoopGetCkStat)
    {
        _NextLoopGetCkStat = false;
        SendMessageToVirus(L"hk:ckstat");
    }

    // Find jiyu main process
    DWORD newPid = 0;
    if (LocateStudentMain(&newPid))
    { // 找到极域

        if (_StudentMainPid != newPid || _AutoInjectPending)
        {
            const bool pid_changed = _StudentMainPid != newPid;
            _StudentMainPid = newPid;
            if (pid_changed)
            {
                // 旧进程的受控标记作废；新进程注入后由 hkb:succ 重新置真。
                _StudentMainControlled = false;
                _VirusInstalled = false;
            }
            const bool inject = setAutoGuard;
            _AutoInjectPending = false;
            if (!inject)
            {
                // 自动注入关闭时仍记录 PID，窗口修复和状态显示继续工作，
                // 但不向学生端加载防护 DLL。
                currentLogger->Log(L"自动注入已关闭，跳过 StudentMain.exe [%d]",
                                   newPid);
            }
            else
            {
                InterlockedExchange(&_injecting, 1);

                if (InstallVirus())
                {
                    if (_StudentMainPid == newPid)
                    {
                        _VirusInstalled = true;
                        _NextLoopGetCkStat = true;

                        currentLogger->Log(L"向 StudentMain.exe [%d] 注入DLL成功",
                                           newPid);
                        if (_Callback != nullptr)
                        {
                            wchar_t message[64] = {};
                            swprintf_s(message, L"inject_ok:%lu",
                                       static_cast<unsigned long>(newPid));
                            _Callback->OnSimpleMessageCallback(message);
                        }
                    }
                    else
                    {
                        // DllMain 的自检可能通过 hkb:wtf 把 PID/受控状态清掉；
                        // 此时 LoadLibraryW 仍算成功，但不能把拒绝写成注入成功。
                        currentLogger->LogWarn2(
                            L"StudentMain.exe [%d] 的自检拒绝了防护注入", newPid);
                    }
                }
                else
                {
                    currentLogger->LogError(L"向 StudentMain.exe [%d] 注入DLL失败",
                                            newPid);
                    // 宿主自动注入失败过去只写 Host.log，界面看不到；这里补一条
                    // 通知，与 Python 注入失败的提示走同一条界面通道。
                    if (_Callback != nullptr)
                    {
                        wchar_t message[64] = {};
                        swprintf_s(message, L"inject_failed:%lu",
                                   static_cast<unsigned long>(newPid));
                        _Callback->OnSimpleMessageCallback(message);
                    }
                }

                if (_StudentMainPid == newPid)
                {
                    currentLogger->Log(L"已锁定 StudentMain.exe [%d]", newPid);
                }

                InterlockedExchange(&_injecting, 0);
            }

            UpdateState();
            UpdateStudentMainInfo(false);
        }
    }
    else
    { // 没有找到

        if (_StudentMainPid != 0)
        {
            _StudentMainPid = 0;
            // 进程退出时 DLL 不会发 hkb:quit，旧受控标记必须主动作废。
            _StudentMainControlled = false;
            _VirusInstalled = false;
            _AutoInjectPending = false;

            currentLogger->Log(L"极域主进程 StudentMain.exe 已退出", newPid);

            UpdateState();
            UpdateStudentMainInfo(false);
        }
    }
}

bool TrainerWorkerInternal::FlushProcess()
{
    ClearProcess();

    if (NtQuerySystemInformation == nullptr)
    {
        currentLogger->LogError2(L"NtQuerySystemInformation 未加载，无法枚举进程");
        return false;
    }

    DWORD dwSize = 0;
    NTSTATUS status =
        NtQuerySystemInformation(SystemProcessInformation, NULL, 0, &dwSize);
    // 进程列表在两次查询之间可能变长，第二次仍可能返回长度不足；
    // 留出余量并最多重试三次，避免一次瞬时变化就整轮扫描失败。
    for (int attempt = 0; attempt < 3; ++attempt)
    {
        if (status != STATUS_INFO_LENGTH_MISMATCH || dwSize == 0)
        {
            if (!NT_SUCCESS(status))
            {
                currentLogger->LogError2(L"NtQuerySystemInformation failed ! 0x%08X",
                                         status);
            }
            return NT_SUCCESS(status) != FALSE;
        }
        const DWORD bufferSize = dwSize + 64 * 1024;
        current_system_process = (PSYSTEM_PROCESSES)malloc(bufferSize);
        if (current_system_process == nullptr)
        {
            currentLogger->LogError(L"分配进程快照缓冲区失败");
            return false;
        }
        DWORD returned = 0;
        status = NtQuerySystemInformation(
            SystemProcessInformation, current_system_process, bufferSize, &returned);
        if (NT_SUCCESS(status))
        {
            return true;
        }
        ClearProcess();
        if (status != STATUS_INFO_LENGTH_MISMATCH)
        {
            currentLogger->LogError2(L"NtQuerySystemInformation failed ! 0x%08X",
                                     status);
            return false;
        }
        dwSize = returned;
    }
    currentLogger->LogError(L"NtQuerySystemInformation 连续长度不足，跳过本轮扫描");
    return false;
}
void TrainerWorkerInternal::ClearProcess()
{
    if (current_system_process)
    {
        free(current_system_process);
        current_system_process = NULL;
    }
}
bool TrainerWorkerInternal::ReadTopDomanPassword(BOOL forceKnock)
{
    _TopDomainPassword.clear();

    HKEY hKey;
    LRESULT lastError;

    if (forceKnock)
        goto READ_EX;
    // 普通注册表读取，适用于4.0版本

    WCHAR Data[32];
    if (MRegReadKeyString64And32(
            HKEY_LOCAL_MACHINE, L"SOFTWARE\\TopDomain\\e-Learning Class Standard\\1.00",
            L"SOFTWARE\\Wow6432Node\\TopDomain\\e-Learning Class Standard\\1.00",
            L"UninstallPasswd", Data, 32))
    {

        if (StrEqual(Data, L"Passwd[123456]"))
            goto READ_EX; // 6.0以后读取不了了，都显示Passwd[123456]，用新的方法读取
        else
        {
            _TopDomainPassword = Data;
            if (_TopDomainPassword.size() > 6)
            {
                _TopDomainPassword =
                    _TopDomainPassword.substr(6, _TopDomainPassword.size() - 6);
            }
            else
            {
                _TopDomainPassword.clear();
            }
            return true;
        }
    }
    else
        currentLogger->LogWarn2(L"MRegReadKeyString64And32 Failed : %s (%d)",
                                PRINT_LAST_ERROR_STR);

    // HKEY_LOCAL_MACHINE\SOFTWARE\TopDomain\e-Learning Class\Student Knock1
READ_EX:

    lastError = RegOpenKeyEx(
        HKEY_LOCAL_MACHINE,
        SysHlp::Is64BitOS()
            ? L"SOFTWARE\\Wow6432Node\\TopDomain\\e-Learning Class\\Student"
            : L"SOFTWARE\\TopDomain\\e-Learning Class\\Student",
        0, KEY_WOW64_64KEY | KEY_READ, &hKey);
    if (lastError == ERROR_SUCCESS)
    {

        DWORD dwType = REG_BINARY;
        BYTE Data[120];
        DWORD cbData = 120;
        lastError = RegQueryValueEx(hKey, L"Knock1", 0, &dwType, (LPBYTE)Data, &cbData);
        if (lastError == ERROR_SUCCESS)
        {

            RegCloseKey(hKey);

            WCHAR ss[34] = {0};
            if (UnDecryptJiyuKnock(Data, cbData, ss))
            {
                _TopDomainPassword = ss;
                return true;
            }
            else
            {
                currentLogger->LogWarn2(L"UnDecryptJiyuKnock failed !");
                return false;
            }
        }
        else
            currentLogger->LogWarn2(L"RegQueryValueEx Failed : %d", lastError);
        RegCloseKey(hKey);
    }
    else
        currentLogger->LogWarn2(L"RegOpenKeyEx Failed : %d", lastError);
    return false;
}
bool TrainerWorkerInternal::AppointStudentMainLocation(LPCWSTR fullPath)
{
    if (Path::GetFileName(fullPath) != L"StudentMain.exe" &&
        Path::GetFileName(fullPath) != L"StudentMain64.exe")
        return false;
    if (Path::Exists(fullPath))
    {
        _StudentMainPath = fullPath;
        _StudentMainFileLocated = true;
        _StudentMainFileLocatedByProcess = false;

        currentApp->GetSettings()->SetSettingStr(L"StudentMainPath", fullPath);
        currentLogger->Log(L"成功手动定位极域电子教室位置： %s", fullPath);

        UpdateStudentMainInfo(false);
        return true;
    }
    return false;
}
bool TrainerWorkerInternal::LocateStudentMainLocation()
{
    // 注册表查找 极域 路径
    WCHAR Data[MAX_PATH];
    if (MRegReadKeyString64And32(HKEY_LOCAL_MACHINE,
                                 L"SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Uninst"
                                 L"all\\e-Learning Class V6.0",
                                 L"SOFTWARE\\Wow6432Node\\Microsoft\\Windows\\CurrentVe"
                                 L"rsion\\Uninstall\\e-Learning Class V6.0",
                                 L"DisplayIcon", Data, MAX_PATH))
    {

        if (Path::Exists(Data))
        {
            _StudentMainPath = Data;
            _StudentMainFileLocated = true;
            return true;
        }
        else
            currentLogger->Log(
                L"读取注册表 [DisplayIcon] 获得了一个无效的极域电子教室路径 : %s",
                Data);
    }
    else
        currentLogger->LogWarn2(L"MRegReadKeyString64And32 Failed : %s (%d)",
                                PRINT_LAST_ERROR_STR);

    // 读取用户指定的路径
    wstring appointStudentMainPath =
        currentApp->GetSettings()->GetSettingStr(L"StudentMainPath", L"", MAX_PATH);
    if (!StrEmepty(appointStudentMainPath.c_str()) &&
        Path::Exists(appointStudentMainPath))
    {
        wstring fileName = Path::GetFileName(appointStudentMainPath);
        if (StrEqual(fileName.c_str(), L"StudentMain.exe") ||
            StrEqual(fileName.c_str(), L"StudentMain64.exe"))
        {
            _StudentMainPath = appointStudentMainPath;
            _StudentMainFileLocated = true;
            return true;
        }
    }

    // 直接尝试查找
    LPCWSTR mabeInHere[6] = {
        L"c:\\Program Files\\Mythware\\极域课堂管理系统软件V6.0 2016 "
        L"豪华版\\StudentMain.exe",
        L"C:\\Program Files\\Mythware\\e-Learning Class\\StudentMain.exe",
        L"C:\\Program Files (x86)\\Mythware\\极域课堂管理系统软件V6.0 2016 "
        L"豪华版\\StudentMain.exe",
        L"C:\\Program Files (x86)\\Mythware\\e - Learning Class\\StudentMain.exe",
        L"C:\\e-Learning Class\\StudentMain.exe",
        L"c:\\极域课堂管理系统软件V6.0 2016 豪华版\\StudentMain.exe",
    };
    for (int i = 0; i < 6; i++)
    {
        if (Path::Exists(mabeInHere[i]))
        {
            _StudentMainPath = mabeInHere[i];
            _StudentMainFileLocated = true;
            _StudentMainFileLocatedByProcess = false;
            return true;
        }
    }

    return false;
}
bool TrainerWorkerInternal::LocateStudentMain(DWORD* outFirstPid)
{
    if (current_system_process)
    {
        bool done = false;
        for (PSYSTEM_PROCESSES p = current_system_process; !done;
             p = PSYSTEM_PROCESSES(PCHAR(p) + p->NextEntryOffset))
        {
            // 先记录是否已到末尾：下面两处 continue 会跳过循环体尾部，
            // 末项被过滤时 p 不会前进，不提前记录就会原地死循环。
            done = p->NextEntryOffset == 0;
            if (p->ImageName.Length &&
                (StrEqual(p->ImageName.Buffer, L"StudentMain.exe") ||
                 StrEqual(p->ImageName.Buffer, L"StudentMain64.exe")))
            {
                if (CheckPidFilterd((DWORD)p->ProcessId))
                    continue;

                HANDLE hProcess;
                if (NT_SUCCESS(MOpenProcessNt((DWORD)p->ProcessId, &hProcess)))
                {
                    WCHAR buffer[MAX_PATH];
                    if (MGetProcessFullPathEx(hProcess, buffer))
                    {
                        // 先把 exe 全路径保存下来：下面要把它改成同目录
                        // LibTDMaster.dll 的路径做检查，不能再用作启动路径。
                        WCHAR exePath[MAX_PATH];
                        wcscpy_s(exePath, buffer);
                        // 检查exe相同目录下是否存在 LibTDMaster.dll 不存在则排除
                        PathRemoveFileSpec(buffer);
                        wcscat_s(buffer, L"\\LibTDMaster.dll");
                        if (!PathFileExists(buffer))
                        {
                            AddFilterdPid((DWORD)p->ProcessId);
                            currentLogger->Log(L"奇怪的 StudentMain.exe [%d]",
                                               (DWORD)p->ProcessId);
                            continue;
                        }

                        // Exe 确定位置
                        if (!_StudentMainFileLocated)
                        {
                            currentLogger->Log(
                                L"通过进程 StudentMain.exe [%d] 定位到位置： %s",
                                (DWORD)p->ProcessId, exePath);
                            _StudentMainPath = exePath;
                            _StudentMainFileLocated = true;
                            _StudentMainFileLocatedByProcess = true;
                            // 把运行中进程的路径写回 INI：学生端被结束后
                            // 进程消失，桌面端“启动学生端”仍能直接用这个
                            // 路径，不必依赖注册表/固定目录猜安装位置。
                            currentApp->GetSettings()->SetSettingStr(L"StudentMainPath",
                                                                     exePath);
                        }
                    }
                    CloseHandle(hProcess);
                }

                if (outFirstPid)
                    *outFirstPid = (DWORD)p->ProcessId;

                ClearFilterdPid();
                return true;
            }
        }
        ClearFilterdPid();
    }
    return false;
}
bool TrainerWorkerInternal::CheckPidFilterd(DWORD pid)
{
    for (auto it = incorrectStudentMainPids.begin();
         it != incorrectStudentMainPids.end(); it++)
    {
        if (*it == pid)
            return true;
    }
    return false;
}
void TrainerWorkerInternal::AddFilterdPid(DWORD pid)
{
    incorrectStudentMainPids.push_back(pid);
}
void TrainerWorkerInternal::ClearFilterdPid()
{
    if (current_system_process)
    {
        auto it = incorrectStudentMainPids.begin();
        while (it != incorrectStudentMainPids.end())
        {
            const DWORD pid = *it;
            bool founded = false;
            bool done = false;
            for (PSYSTEM_PROCESSES p = current_system_process; !done;
                 p = PSYSTEM_PROCESSES(PCHAR(p) + p->NextEntryOffset))
            {
                if ((DWORD)p->ProcessId == pid)
                {
                    founded = true;
                    break;
                }
                done = p->NextEntryOffset == 0;
            }
            if (!founded)
            {
                it = incorrectStudentMainPids.erase(it);
            }
            else
            {
                ++it;
            }
        }
    }
}


void TrainerWorkerInternal::UpdateStudentMainInfo(bool byUser)
{
    if (_Callback)
        _Callback->OnUpdateStudentMainInfo(
            _StudentMainPid > 4, _StudentMainPath.c_str(), _StudentMainPid, byUser);
}
void TrainerWorkerInternal::UpdateState()
{
    if (_Callback)
    {
        TrainerWorkerCallback::TrainerStatus status;
        if (_StudentMainPid > 4)
        {
            if (_StudentMainControlled)
            {
                _StatusTextMain = L"已控制极域电子教室";

                if (!_Running)
                {
                    _StatusTextMain += L" 但控制器未启动";
                    status = TrainerWorkerCallback::TrainerStatus::TrainerStatusStopped;
                }
                else if (_StudentMainRunningLock)
                {
                    _StatusTextMore =
                        L"已为您解锁极域电子教室<br/>您可以放心继续您的工作";
                    status = TrainerWorkerCallback::TrainerStatus::
                        TrainerStatusControlledAndUnLocked;
                }
                else
                {
                    _StatusTextMore = L"您可以放心继续您的工作";
                    status =
                        TrainerWorkerCallback::TrainerStatus::TrainerStatusControlled;
                }
            }
            else
            {
                _StatusTextMain = L"无法控制极域电子教室";
                if (!_Running)
                {
                    _StatusTextMain = L"控制器未启动";
                    _StatusTextMore =
                        L"您已手动停止控制器<br / >当前不会对极域做任何操作";
                    status = TrainerWorkerCallback::TrainerStatus::TrainerStatusStopped;
                }
                else if (_VirusInstalled)
                {
                    _StatusTextMore =
                        L"毒已插入极域，但未正常运行<br / ><span "
                        L"style=\"color:#f41702\">您可能需要重新启动极域</span>";
                    status = TrainerWorkerCallback::TrainerStatus::
                        TrainerStatusUnknowProblem;
                }
                else
                {
                    _StatusTextMore = L"向极域电子教室插入病毒失败<br / "
                                      L">错误详情请查看 <a id=\"link_log\">日志</a>";
                    status = TrainerWorkerCallback::TrainerStatus::
                        TrainerStatusControllFailed;
                }
            }
        }
        else
        {
            _StatusTextMain = L"极域电子教室未运行";
            if (!_Running)
            {
                _StatusTextMain = L"极域电子教室未运行 并且控制器未启动";
                _StatusTextMore = L"您已手动停止控制器<br / >当前不会检测极域的运行";
                status = TrainerWorkerCallback::TrainerStatus::TrainerStatusStopped;
            }
            else if (_StudentMainFileLocated)
            {
                status = TrainerWorkerCallback::TrainerStatus::TrainerStatusNotRunning;
                _StatusTextMore = L"已在此计算机上找到极域电子教室<br / >你可以点击 "
                                  L"<b>下方按钮</b> 运行它";
            }
            else
            {
                status = TrainerWorkerCallback::TrainerStatus::TrainerStatusNotFound;
                _StatusTextMore = L"未在此计算机上找到极域电子教室";
            }
        }

        _Callback->OnUpdateState(status, _StatusTextMain.c_str(),
                                 _StatusTextMore.c_str());
    }
}

static void WriteHostPolicy(HANDLE mapping, bool allowMonitor, bool allowControl,
                            bool prohibitClose, bool prohibitKill, bool doNotShowWindow,
                            bool allowAllRun, bool bandAllRun, bool disableWatchDog,
                            bool autoForceKill)
{
    if (mapping == nullptr)
    {
        return;
    }
    auto* policy =
        static_cast<DWORD*>(MapViewOfFile(mapping, FILE_MAP_WRITE, 0, 0, 16));
    if (policy == nullptr)
    {
        return;
    }
    DWORD flags = 0;
    if (!allowMonitor)
        flags |= 1u << 0;
    if (!allowControl)
        flags |= 1u << 1;
    if (prohibitClose)
        flags |= 1u << 2;
    if (prohibitKill)
        flags |= 1u << 3;
    DWORD reserved = 0;
    if (doNotShowWindow)
        reserved |= 1u << 1;
    if (disableWatchDog)
        reserved |= 1u << 2;
    if (autoForceKill)
        reserved |= 1u << 0;
    // bit3（AutoForceKill）是上游遗留的“自动爆破”位，DLL 与 Python 都已
    // 不再读取；不再写入，避免三处常量互相矛盾。
    if (allowAllRun)
        reserved |= 1u << 4;
    if (bandAllRun)
        reserved |= 1u << 5;
    policy[0] = 0x3150474Au; // JIYU_GUARD_POLICY_MAGIC
    policy[1] = 1u;
    policy[2] = flags;
    policy[3] = reserved;
    UnmapViewOfFile(policy);
}

static HANDLE CreateHostPolicy(DWORD pid, bool allowMonitor, bool allowControl,
                               bool prohibitClose, bool prohibitKill,
                               bool doNotShowWindow, bool allowAllRun, bool bandAllRun,
                               bool disableWatchDog, bool autoForceKill)
{
    wchar_t name[64] = {};
    swprintf_s(name, L"Local\\JiyuGuardPolicy_%lu", pid);
    HANDLE mapping =
        CreateFileMappingW(INVALID_HANDLE_VALUE, nullptr, PAGE_READWRITE, 0, 16, name);
    if (mapping == nullptr)
    {
        return nullptr;
    }
    WriteHostPolicy(mapping, allowMonitor, allowControl, prohibitClose, prohibitKill,
                    doNotShowWindow, allowAllRun, bandAllRun, disableWatchDog,
                    autoForceKill);
    return mapping;
}

void TrainerWorkerInternal::RefreshHostPolicy()
{
    if (_policyMapping == nullptr)
    {
        return;
    }
    WriteHostPolicy(_policyMapping, setAllowMonitor, setAllowControl,
                    setProhibitCloseWindow, setProhibitKillProcess,
                    setDoNotShowVirusWindow, setAllowAllRunOp, setBandAllRunOp,
                    setForceDisableWatchDog, setAutoForceKill);
    if (currentLogger != nullptr)
        currentLogger->LogInfo(L"已按当前设置重写课堂防护策略共享内存");
}

static std::wstring DirectoryOf(LPCWSTR path)
{
    std::wstring text = path != nullptr ? path : L"";
    const size_t slash = text.find_last_of(L"\\/");
    return slash == std::wstring::npos ? std::wstring() : text.substr(0, slash);
}

// 等注入线程/注入器结束时保持消息泵工作：注入端在 DllMain 里用
// SendMessageTimeout 发 hkb:succ，宿主不处理就会超时并与注入器互相等待。
// 这里只让系统分发跨线程 sent 消息；本线程的 posted 消息（定时器等）
// 不取，避免在注入中途重入。
static DWORD WaitWithSentMessages(HANDLE handle, DWORD timeout)
{
    const DWORD started = GetTickCount();
    for (;;)
    {
        const DWORD elapsed = GetTickCount() - started;
        if (elapsed >= timeout)
        {
            return WAIT_TIMEOUT;
        }
        const DWORD slice = timeout - elapsed;
        const DWORD wait = MsgWaitForMultipleObjects(
            1, &handle, FALSE, slice < 50 ? slice : 50, QS_SENDMESSAGE);
        if (wait == WAIT_OBJECT_0)
        {
            return WAIT_OBJECT_0;
        }
        if (wait == WAIT_FAILED)
        {
            return WAIT_FAILED;
        }
        MSG message = {};
        PeekMessageW(&message, nullptr, 0, 0, PM_NOREMOVE);
    }
}

static bool RunInject32(DWORD pid, LPCWSTR hookerPath)
{
    const std::wstring directory = DirectoryOf(hookerPath);
    if (directory.empty())
    {
        currentLogger->LogError(L"32 位注入失败：Hook DLL 路径无效");
        return false;
    }
    const std::wstring helper = directory + L"\\NeoJiYuTrainerInject32.exe";
    const std::wstring dll = directory + L"\\GuardX86.dll";
    if (GetFileAttributesW(helper.c_str()) == INVALID_FILE_ATTRIBUTES ||
        GetFileAttributesW(dll.c_str()) == INVALID_FILE_ATTRIBUTES)
    {
        currentLogger->LogError(L"32 位注入失败：缺少 NeoJiYuTrainerInject32.exe 或 "
                                L"GuardX86.dll");
        return false;
    }
    std::wstring command = L"\"";
    command += helper;
    command += L"\" ";
    command += std::to_wstring(pid);
    command += L" \"";
    command += dll;
    command += L"\"";
    STARTUPINFOW startup = {};
    startup.cb = sizeof(startup);
    PROCESS_INFORMATION process = {};
    if (!CreateProcessW(helper.c_str(), &command[0], nullptr, nullptr, FALSE,
                        CREATE_NO_WINDOW, nullptr, nullptr, &startup, &process))
    {
        currentLogger->LogError2(L"32 位注入失败：启动注入器错误 %d", GetLastError());
        return false;
    }
    // 安装会与桌面端/Python 的调用串行，并可能同步通知宿主窗口；
    // 15 秒在并发注入场景下会过早判定失败，留给 DLL 完成安装。
    const DWORD waited = WaitWithSentMessages(process.hProcess, 30000);
    DWORD exit_code = 1;
    if (waited == WAIT_OBJECT_0)
    {
        GetExitCodeProcess(process.hProcess, &exit_code);
    }
    CloseHandle(process.hThread);
    CloseHandle(process.hProcess);
    if (waited != WAIT_OBJECT_0 || exit_code != 0)
    {
        currentLogger->LogError(L"32 位注入器未能加载 GuardX86.dll");
        return false;
    }
    return true;
}

static bool IsWow64Target(DWORD pid)
{
    HANDLE process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid);
    if (process == nullptr)
    {
        return false;
    }
    BOOL wow64 = FALSE;
    IsWow64Process(process, &wow64);
    CloseHandle(process);
    return wow64 != FALSE;
}

static bool RunUnload32(DWORD pid, LPCWSTR moduleName)
{
    // 与注入共用同一个 32 位注入器：只有同位数进程里的 FreeLibrary 地址
    // 才能在 32 位目标里执行，x64 宿主的地址会被目标拒绝。
    const std::wstring directory =
        DirectoryOf(currentApp->GetPartFullPath(PART_HOOKER));
    if (directory.empty())
    {
        currentLogger->LogError(L"32 位卸载失败：Hook DLL 路径无效");
        return false;
    }
    const std::wstring helper = directory + L"\\NeoJiYuTrainerInject32.exe";
    if (GetFileAttributesW(helper.c_str()) == INVALID_FILE_ATTRIBUTES)
    {
        currentLogger->LogError(L"32 位卸载失败：缺少 NeoJiYuTrainerInject32.exe");
        return false;
    }
    std::wstring command = L"\"";
    command += helper;
    command += L"\" --unload ";
    command += std::to_wstring(pid);
    command += L" \"";
    command += moduleName;
    command += L"\"";
    STARTUPINFOW startup = {};
    startup.cb = sizeof(startup);
    PROCESS_INFORMATION process = {};
    if (!CreateProcessW(helper.c_str(), &command[0], nullptr, nullptr, FALSE,
                        CREATE_NO_WINDOW, nullptr, nullptr, &startup, &process))
    {
        currentLogger->LogError2(L"32 位卸载失败：启动卸载器错误 %d", GetLastError());
        return false;
    }
    const DWORD waited = WaitForSingleObject(process.hProcess, 20000);
    DWORD exit_code = 1;
    if (waited == WAIT_OBJECT_0)
    {
        GetExitCodeProcess(process.hProcess, &exit_code);
    }
    CloseHandle(process.hThread);
    CloseHandle(process.hProcess);
    if (waited != WAIT_OBJECT_0 || exit_code != 0)
    {
        currentLogger->LogError2(L"32 位卸载器未能释放 %s（退出码 %lu）", moduleName,
                                 exit_code);
        return false;
    }
    return true;
}

bool TrainerWorkerInternal::InstallVirus()
{
    if (_policyMapping != nullptr)
    {
        CloseHandle(_policyMapping);
        _policyMapping = nullptr;
    }
    _policyMapping = CreateHostPolicy(
        _StudentMainPid, setAllowMonitor, setAllowControl, setProhibitCloseWindow,
        setProhibitKillProcess, setDoNotShowVirusWindow, setAllowAllRunOp,
        setBandAllRunOp, setForceDisableWatchDog, setAutoForceKill);
    HANDLE probe =
        OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, _StudentMainPid);
    if (probe != nullptr)
    {
        BOOL wow64 = FALSE;
        IsWow64Process(probe, &wow64);
        CloseHandle(probe);
        if (wow64)
        {
            // 与上游“对应位数宿主注入”一致：交给 32 位注入器执行。
            const bool injected =
                RunInject32(_StudentMainPid, currentApp->GetPartFullPath(PART_HOOKER));
            if (injected)
            {
                // 注入完成后把主程序路径和 INI 路径发给 DLL，DLL 据此把
                // Guard 日志写到与界面相同的 Data/Log。
                RunOperation(TrainerWorkerOp1);
            }
            return injected;
        }
    }
    const bool injected =
        InjectDll(_StudentMainPid, currentApp->GetPartFullPath(PART_HOOKER)) != FALSE;
    if (injected)
    {
        RunOperation(TrainerWorkerOp1);
    }
    return injected;
}
bool TrainerWorkerInternal::InjectDll(DWORD pid, LPCWSTR dllPath)
{
    HANDLE hRemoteProcess;
    // 打开进程
    NTSTATUS ntStatus = MOpenProcessNt(pid, &hRemoteProcess);
    if (!NT_SUCCESS(ntStatus))
    {
        currentLogger->LogError2(L"注入病毒失败！打开进程失败：0x%08X", ntStatus);
        return FALSE;
    }

    wchar_t* pszLibFileRemote;

    // 使用VirtualAllocEx函数在远程进程的内存地址空间分配DLL文件名空间
    pszLibFileRemote = (wchar_t*)VirtualAllocEx(
        hRemoteProcess, NULL, sizeof(wchar_t) * (lstrlen(dllPath) + 1), MEM_COMMIT,
        PAGE_READWRITE);
    if (pszLibFileRemote == nullptr)
    {
        currentLogger->LogError2(L"注入失败：VirtualAllocEx 返回空，错误：%d",
                                 GetLastError());
        CloseHandle(hRemoteProcess);
        return false;
    }

    // 使用WriteProcessMemory函数将DLL的路径名写入到远程进程的内存空间
    if (!WriteProcessMemory(hRemoteProcess, pszLibFileRemote, (void*)dllPath,
                            sizeof(wchar_t) * (lstrlen(dllPath) + 1), NULL))
    {
        currentLogger->LogError2(L"注入失败：WriteProcessMemory 错误：%d",
                                 GetLastError());
        VirtualFreeEx(hRemoteProcess, pszLibFileRemote, 0, MEM_RELEASE);
        CloseHandle(hRemoteProcess);
        return false;
    }

    // ##############################################################################
    // 计算LoadLibraryA的入口地址
    PTHREAD_START_ROUTINE pfnStartAddr = (PTHREAD_START_ROUTINE)GetProcAddress(
        GetModuleHandle(TEXT("Kernel32")), "LoadLibraryW");
    //(关于GetModuleHandle函数和GetProcAddress函数)

    // 启动远程线程LoadLibraryW，通过远程线程调用创建新的线程
    HANDLE hRemoteThread;
    if ((hRemoteThread = CreateRemoteThread(hRemoteProcess, NULL, 0, pfnStartAddr,
                                            pszLibFileRemote, 0, NULL)) == NULL)
    {
        currentLogger->LogError2(L"注入线程失败! 错误：CreateRemoteThread %d",
                                 GetLastError());
        VirtualFreeEx(hRemoteProcess, pszLibFileRemote, 0, MEM_RELEASE);
        CloseHandle(hRemoteProcess);
        return FALSE;
    }

    // 与 32 位注入器一样等足 30 秒：远程 LoadLibraryW 会在 DllMain 里执行
    // 整套钩子安装，慢机器上可能超过 5 秒；超时会误报失败且同一 PID 不再重试。
    const DWORD waitResult = WaitWithSentMessages(hRemoteThread, 30000);
    DWORD exitCode = 0;
    if (waitResult == WAIT_OBJECT_0)
        GetExitCodeThread(hRemoteThread, &exitCode);
    else
        currentLogger->LogError(L"注入失败：等待远程 LoadLibraryW 超时");

    // 超时说明远程线程可能仍在加载器里读 DLL 路径；这时释放缓冲区会让
    // 目标进程访问违例。宁可留下一个路径大小的远程内存，等进程退出回收。
    if (waitResult == WAIT_OBJECT_0)
        VirtualFreeEx(hRemoteProcess, pszLibFileRemote, 0, MEM_RELEASE);
    else
        currentLogger->LogWarn2(L"注入超时：保留远程路径缓冲区，避免释放后仍被读取");
    CloseHandle(hRemoteProcess);
    CloseHandle(hRemoteThread);

    if (waitResult != WAIT_OBJECT_0)
        return false;
    if (exitCode == 0)
    {
        currentLogger->LogError(L"注入失败：远程 LoadLibraryW 返回空");
        return false;
    }
    return true;
}
// 远程线程退出码是 32 位，x64 下 HMODULE 可能高于 4GB；卸载前用模块快照
// 按名字重新取一次真实基址，避免把截断后的句柄传给 FreeLibrary。
static DWORD_PTR FindRemoteModuleBase(DWORD pid, LPCWSTR moduleName)
{
    HANDLE snapshot =
        CreateToolhelp32Snapshot(TH32CS_SNAPMODULE | TH32CS_SNAPMODULE32, pid);
    if (snapshot == INVALID_HANDLE_VALUE)
        return 0;
    MODULEENTRY32W entry = {};
    entry.dwSize = sizeof(entry);
    DWORD_PTR result = 0;
    if (Module32FirstW(snapshot, &entry))
    {
        do
        {
            if (_wcsicmp(entry.szModule, moduleName) == 0)
            {
                result = (DWORD_PTR)entry.modBaseAddr;
                break;
            }
        } while (Module32NextW(snapshot, &entry));
    }
    CloseHandle(snapshot);
    return result;
}

static HWND FindGuardWindowForProcess(DWORD pid)
{
    HWND window = FindWindowW(L"JiyuGuardStatusWindow", L"NeoJiYuTrainer Guard Window");
    while (window != nullptr)
    {
        DWORD owner = 0;
        GetWindowThreadProcessId(window, &owner);
        if (owner == pid)
            return window;
        window = FindWindowExW(nullptr, window, L"JiyuGuardStatusWindow",
                               L"NeoJiYuTrainer Guard Window");
    }
    return nullptr;
}

// DLL 安装成功时创建 Local\JiyuGuardStatus_<pid>，卸载末尾关闭。模块可能
// 因为“不再释放映射”的新策略继续留在目标里，所以判断是否还装着防护要看
// 状态区，而不是模块是否存在。
static bool IsGuardStatusPresent(DWORD pid)
{
    wchar_t name[64] = {};
    swprintf_s(name, L"Local\\JiyuGuardStatus_%lu", pid);
    HANDLE mapping = OpenFileMappingW(FILE_MAP_READ, FALSE, name);
    if (mapping == nullptr)
    {
        return false;
    }
    CloseHandle(mapping);
    return true;
}

bool TrainerWorkerInternal::RequestVirusUninstall(DWORD pid, LPCWSTR moduleName,
                                                  bool rejected)
{
    if (rejected)
    {
        // 目标自检失败时 DLL 没有创建状态窗/线程，直接进入 FreeLibrary 路径。
        if (pid == _StudentMainPid)
        {
            _StudentMainControlled = false;
            _VirusInstalled = false;
        }
        return true;
    }
    HWND window = FindGuardWindowForProcess(pid);
    if (window == nullptr)
    {
        // 状态窗可能被用户关闭，但钩子仍在；只要 DLL 的状态区还在，就
        // 不能按“无需卸载”放行。这里不再拿模块名判断：32 位目标实际
        // 注入的是 GuardX86.dll，而宿主配置里的 PART_HOOKER 是 GuardX64。
        if (IsGuardStatusPresent(pid))
        {
            currentLogger->LogError(L"注入端状态窗缺失但防护状态区仍在，保留 DLL");
            return false;
        }
        if (pid == _StudentMainPid)
        {
            _StudentMainControlled = false;
            _VirusInstalled = false;
        }
        return true;
    }
    const DWORD guard_thread_id = GetWindowThreadProcessId(window, nullptr);
    HANDLE guard_thread = guard_thread_id != 0
                              ? OpenThread(SYNCHRONIZE, FALSE, guard_thread_id)
                              : nullptr;
    if (guard_thread == nullptr)
    {
        currentLogger->LogError(L"无法打开注入端状态窗线程，保留 DLL");
        return false;
    }
    // 先让注入端在自己的线程里完成清理，再由调用方释放模块；这样
    // DLL_PROCESS_DETACH 不在加载锁下等待工作线程。确认用命名事件，
    // 宿主等待时处理不了窗口消息，用 WM_COPYDATA 回执会互相等。
    wchar_t name[80] = {};
    swprintf_s(name, L"Local\\JiyuGuardUnloadDone_%lu", pid);
    HANDLE done = CreateEventW(nullptr, FALSE, FALSE, name);
    if (done == nullptr)
    {
        CloseHandle(guard_thread);
        currentLogger->LogError(L"创建卸载确认事件失败");
        return false;
    }
    ResetEvent(done);
    if (!MsgCenterSendToVirus(L"hk:ckend", hWndMain))
    {
        // 发送时状态窗已消失：确认状态窗线程已退出才按卸载成功处理。
        const bool exited = WaitForSingleObject(guard_thread, 3000) == WAIT_OBJECT_0;
        CloseHandle(guard_thread);
        CloseHandle(done);
        if (exited)
        {
            if (pid == _StudentMainPid)
            {
                _StudentMainControlled = false;
                _VirusInstalled = false;
            }
            return true;
        }
        currentLogger->LogError(L"注入端状态窗已消失且线程未退出，保留 DLL");
        return false;
    }
    // 注入端可能与桌面端正在进行的安装/卸载串行等待，12 秒在并发时
    // 会过早返回“未确认卸载”，留给生命周期锁更多余量。
    const DWORD waited = WaitForSingleObject(done, 20000);
    CloseHandle(done);
    if (waited != WAIT_OBJECT_0)
    {
        CloseHandle(guard_thread);
        currentLogger->LogError(L"注入端未确认卸载完成，保留 DLL 以免在加载锁下强卸");
        return false;
    }
    // 等状态窗消失、状态窗线程真正退出，确保没有线程还在执行 DLL 里的代码。
    for (int attempt = 0; attempt < 50 && FindGuardWindowForProcess(pid) != nullptr;
         ++attempt)
    {
        Sleep(20);
    }
    const bool exited = WaitForSingleObject(guard_thread, 3000) == WAIT_OBJECT_0;
    CloseHandle(guard_thread);
    if (!exited)
    {
        currentLogger->LogError(L"注入端状态窗线程未退出，保留 DLL");
        return false;
    }
    if (pid == _StudentMainPid)
    {
        _StudentMainControlled = false;
        _VirusInstalled = false;
        UpdateState();
    }
    return true;
}

bool TrainerWorkerInternal::UnInjectDll(DWORD pid, LPCWSTR moduleName, bool rejected)
{
    if (!RequestVirusUninstall(pid, moduleName, rejected))
    {
        return FALSE;
    }
    if (!rejected)
    {
        // 正常卸载时只撤钩子，不释放模块映射：钩子/窗口回调可能仍在别的
        // 线程栈上，FreeLibrary 会把返回地址变成已解除的代码。模块留在
        // 目标进程里到它退出为止，重新启用时 JiyuGuardInstall 会复用。
        currentLogger->Log(L"已撤掉防护钩子，保留 %s 映射到进程退出", moduleName);
        return TRUE;
    }
    if (IsWow64Target(pid))
    {
        // 32 位目标里的 FreeLibrary 必须由同位数代码执行，x64 宿主直接
        // CreateRemoteThread 会失败；交给注入器的卸载模式。
        return RunUnload32(pid, L"GuardX86.dll");
    }
    HANDLE hProcess;
    // 打开进程
    NTSTATUS ntStatus = MOpenProcessNt(pid, &hProcess);
    if (!NT_SUCCESS(ntStatus))
    {
        if (ntStatus == STATUS_INVALID_CID || ntStatus == STATUS_INVALID_HANDLE)
        {
            // 进程已经退出，模块随进程一起消失；与上游 Kill 的处理一致。
            if (pid == _StudentMainPid)
            {
                _StudentMainPid = 0;
                _StudentMainControlled = false;
                _VirusInstalled = false;
            }
            return TRUE;
        }
        currentLogger->LogError2(L"卸载病毒失败！打开进程失败：0x%08X", ntStatus);
        return FALSE;
    }
    DWORD pszLibFileRemoteSize = sizeof(wchar_t) * (lstrlen(moduleName) + 1);
    wchar_t* pszLibFileRemote;
    // 使用VirtualAllocEx函数在远程进程的内存地址空间分配DLL文件名空间
    pszLibFileRemote = (wchar_t*)VirtualAllocEx(hProcess, NULL, pszLibFileRemoteSize,
                                                MEM_COMMIT, PAGE_READWRITE);
    if (pszLibFileRemote == nullptr)
    {
        currentLogger->LogError2(L"卸载病毒失败：VirtualAllocEx 错误：%d",
                                 GetLastError());
        CloseHandle(hProcess);
        return FALSE;
    }
    // 使用WriteProcessMemory函数将DLL的路径名写入到远程进程的内存空间
    if (!WriteProcessMemory(hProcess, pszLibFileRemote, (void*)moduleName,
                            pszLibFileRemoteSize, NULL))
    {
        currentLogger->LogError2(L"卸载病毒失败：WriteProcessMemory 错误：%d",
                                 GetLastError());
        VirtualFreeEx(hProcess, pszLibFileRemote, 0, MEM_RELEASE);
        CloseHandle(hProcess);
        return FALSE;
    }

    DWORD_PTR dwHandle = 0;
    DWORD dwID = 0;
    LPVOID pFunc =
        GetProcAddress(GetModuleHandle(TEXT("Kernel32")), "GetModuleHandleW");
    HANDLE hThread = CreateRemoteThread(
        hProcess, NULL, 0, (LPTHREAD_START_ROUTINE)pFunc, pszLibFileRemote, 0, &dwID);
    if (!hThread)
    {
        currentLogger->LogError2(L"卸载病毒失败！创建远程线程失败：%d", GetLastError());
        VirtualFreeEx(hProcess, pszLibFileRemote, 0, MEM_RELEASE);
        CloseHandle(hProcess);
        return FALSE;
    }

    // 等待GetModuleHandle运行完毕；超时就不要继续用未初始化的返回值。
    if (WaitForSingleObject(hThread, 5000) != WAIT_OBJECT_0)
    {
        currentLogger->LogError2(L"卸载病毒失败：GetModuleHandle 超时");
        CloseHandle(hThread);
        // 远程线程可能仍在读路径，不能在这里释放。
        currentLogger->LogWarn2(L"卸载超时：保留远程路径缓冲区，避免释放后仍被读取");
        CloseHandle(hProcess);
        return FALSE;
    }
    // 获得GetModuleHandle的返回值（32 位退出码）；x64 再按模块名取完整基址。
    DWORD exitCode32 = 0;
    GetExitCodeThread(hThread, &exitCode32);
    dwHandle = (DWORD_PTR)exitCode32;
    const DWORD_PTR snapshotBase = FindRemoteModuleBase(pid, moduleName);
    if (snapshotBase != 0)
        dwHandle = snapshotBase;
    // 释放目标进程中申请的空间
    VirtualFreeEx(hProcess, pszLibFileRemote, 0, MEM_RELEASE);
    CloseHandle(hThread);
    if (dwHandle == 0)
    {
        // 模块已经不在了（例如 Python 先释放过引用）；目标状态已满足。
        currentLogger->Log(L"模块已不在目标进程中：%s", moduleName);
        if (pid == _StudentMainPid)
        {
            _StudentMainControlled = false;
            _VirusInstalled = false;
        }
        CloseHandle(hProcess);
        return TRUE;
    }
    // 使目标进程调用FreeLibrary，卸载DLL
    pFunc = GetProcAddress(GetModuleHandle(TEXT("Kernel32")), "FreeLibrary");
    ;
    hThread = CreateRemoteThread(hProcess, NULL, 0, (LPTHREAD_START_ROUTINE)pFunc,
                                 (LPVOID)dwHandle, 0, &dwID);
    if (!hThread)
    {
        currentLogger->LogError2(L"卸载病毒失败！创建远程线程失败：%d", GetLastError());
        CloseHandle(hProcess);
        return FALSE;
    }

    // 等待FreeLibrary卸载完毕
    const DWORD freeWait = WaitForSingleObject(hThread, 5000);
    if (freeWait != WAIT_OBJECT_0)
    {
        currentLogger->LogError2(L"卸载病毒失败：FreeLibrary 超时");
        CloseHandle(hThread);
        CloseHandle(hProcess);
        return FALSE;
    }
    CloseHandle(hThread);
    CloseHandle(hProcess);

    return true;
}
// 上游这里写死 L"NeoJiYuTrainerHooks.dll"；本项目的 Hook DLL 按位数命名
// （GuardX64.dll / GuardX86.dll），所以从 PART_HOOKER 取文件名，其余不变。
static LPCWSTR JiyuHookerModuleName()
{
    static WCHAR name[MAX_PATH] = {0};
    if (name[0] == L'\0')
    {
        LPCWSTR full = currentApp->GetPartFullPath(PART_HOOKER);
        LPCWSTR base = full ? wcsrchr(full, L'\\') : nullptr;
        wcsncpy_s(name, base ? base + 1 : (full ? full : L""), _TRUNCATE);
    }
    return name;
}

void TrainerWorkerInternal::UnloadRejectedVirus()
{
    const DWORD pid = _RejectedPid;
    _RejectedPid = 0;
    if (pid == 0)
    {
        return;
    }
    if (currentLogger != nullptr)
    {
        currentLogger->Log(L"卸载被拒绝目标中的防护 DLL：PID %lu", pid);
    }
    if (!UnInjectDll(pid, JiyuHookerModuleName(), true) && currentLogger != nullptr)
    {
        currentLogger->LogError(L"卸载被拒绝目标中的防护 DLL 失败：PID %lu", pid);
    }
}

bool TrainerWorkerInternal::UnLoadAllVirus()
{
    bool unloaded = false;
    if (_StudentMainPid > 4)
        if (UnInjectDll(_StudentMainPid, JiyuHookerModuleName()))
        {
            unloaded = true;
            currentLogger->Log(L"已强制卸载 StudentMain 病毒");
        }

    return unloaded;
}
bool TrainerWorkerInternal::UnLoadNetFilterDriver()
{
    // 原先复用上游 DriverLoader.cpp 的 MUnLoadDriverServiceWithMessage；
    // 该文件连同 JKRK 旧驱动层一起删除，这里直接走 SCM 停止并删除服务，
    // 再清掉残留注册表键。失败原因由调用方界面提示。
    SC_HANDLE manager = OpenSCManagerW(nullptr, nullptr, SC_MANAGER_CONNECT);
    if (manager == nullptr)
    {
        currentLogger->LogError(L"解除网络控制失败：打开服务管理器错误 %d",
                                GetLastError());
        return false;
    }
    bool deleted = false;
    bool stopped = false;
    SC_HANDLE service = OpenServiceW(manager, L"TDNetFilter",
                                     SERVICE_STOP | SERVICE_QUERY_STATUS | DELETE);
    if (service != nullptr)
    {
        SERVICE_STATUS state = {};
        stopped = ControlService(service, SERVICE_CONTROL_STOP, &state) != FALSE;
        if (!stopped)
        {
            const DWORD error = GetLastError();
            if (error == ERROR_SERVICE_NOT_ACTIVE)
                stopped = true;
            else
                currentLogger->LogError(L"停止 TDNetFilter 服务失败：错误 %d", error);
        }
        deleted = DeleteService(service) != FALSE;
        CloseServiceHandle(service);
    }
    CloseServiceHandle(manager);
    // DeleteService 只把服务标记为删除，注册表键会在最后句柄关闭后消失；
    // 这里主动清理一次，避免服务管理器残留导致下次安装冲突。
    if (RegDeleteTreeW(HKEY_LOCAL_MACHINE,
                       L"SYSTEM\\CurrentControlSet\\Services\\TDNetFilter") !=
            ERROR_SUCCESS &&
        !deleted)
    {
        currentLogger->LogError(L"删除 TDNetFilter 服务与注册表键均未成功");
    }
    if (!stopped)
    {
        currentLogger->LogError(L"TDNetFilter 已标记删除但未能停止，请重启后确认");
        return false;
    }
    currentLogger->Log(deleted ? L"已停止并删除 TDNetFilter 服务"
                               : L"已停止 TDNetFilter 服务，服务项仍保留");
    return true;
}
bool TrainerWorkerInternal::SwitchFakeFull()
{
    // 与上游 SwitchFakeFull 完全一致：翻转状态，只有极域锁屏/锁键时才允许
    // 从“关”切到“开”。
    if (_FakeFull)
    {
        _FakeFull = false;
        SendMessageToVirus(L"hk:fkfull:false");
        FakeFull(_FakeFull);
    }
    else if (_StudentMainRunningLock)
    {
        _FakeFull = true;
        SendMessageToVirus(L"hk:fkfull:true");
        FakeFull(_FakeFull);
    }
    return _FakeFull;
}

void TrainerWorkerInternal::FakeFull(bool fk)
{
    if (_CurrentBroadcastWnd)
    {
        if (fk)
        {
            SetWindowLong(_CurrentBroadcastWnd, GWL_EXSTYLE,
                          GetWindowLong(_CurrentBroadcastWnd, GWL_EXSTYLE) |
                              WS_EX_TOPMOST);
            // 与上游 FakeFull 一致：异或切换边框位。
            SetWindowLong(_CurrentBroadcastWnd, GWL_STYLE,
                          GetWindowLong(_CurrentBroadcastWnd, GWL_STYLE) ^
                              (WS_BORDER | WS_OVERLAPPEDWINDOW));
            SetWindowPos(_CurrentBroadcastWnd, HWND_TOPMOST, 0, 0, screenWidth,
                         screenHeight, SWP_SHOWWINDOW);
            SendMessage(_CurrentBroadcastWnd, WM_SIZE, 0,
                        MAKEWPARAM(screenWidth, screenHeight));
            /*HWND jiYuGBDeskRdWnd = FindWindowExW(currentGbWnd, NULL, NULL, L"TDDesk
            Render Window"); if (jiYuGBDeskRdWnd != NULL) {

            }*/
            _FakeBroadcastFull = true;
            currentLogger->Log(L"调整广播窗口假装全屏状态");
        }
        else
        {
            _FakeBroadcastFull = false;
            FixWindow(_CurrentBroadcastWnd, (LPWSTR)L"屏幕广播");
            int w = (int)((double)screenWidth * (3.0 / 4.0)),
                h = (int)((double)screenHeight * (double)(4.0 / 5.0));
            SetWindowPos(_CurrentBroadcastWnd, 0, (screenWidth - w) / 2,
                         (screenHeight - h) / 2, w, h, SWP_NOZORDER | SWP_SHOWWINDOW);
            currentLogger->Log(L"取消广播窗口假装全屏状态");
        }
    }
    if (_CurrentBlackScreenWnd)
    {
        if (fk)
        {
            SetWindowLong(_CurrentBlackScreenWnd, GWL_EXSTYLE,
                          GetWindowLong(_CurrentBlackScreenWnd, GWL_EXSTYLE) |
                              WS_EX_TOPMOST);
            SetWindowLong(_CurrentBlackScreenWnd, GWL_STYLE,
                          GetWindowLong(_CurrentBlackScreenWnd, GWL_STYLE) ^
                              (WS_BORDER | WS_OVERLAPPEDWINDOW));
            SetWindowPos(_CurrentBlackScreenWnd, HWND_TOPMOST, 0, 0, screenWidth,
                         screenHeight, SWP_SHOWWINDOW);
            SendMessage(_CurrentBlackScreenWnd, WM_SIZE, 0,
                        MAKEWPARAM(screenWidth, screenHeight));
            _FakeBlackScreenFull = true;
            currentLogger->Log(L"调整黑屏窗口假装全屏状态");
        }
        else
        {
            _FakeBlackScreenFull = false;
            FixWindow(_CurrentBlackScreenWnd, (LPWSTR)L"BlackScreen Window");
            currentLogger->Log(L"取消黑屏窗口假装全屏状态");
        }
    }
    if (!fk && !_CurrentBlackScreenWnd && !_CurrentBroadcastWnd &&
        (_FakeBlackScreenFull || _FakeBroadcastFull))
    {
        _FakeBroadcastFull = false;
        _FakeBlackScreenFull = false;
    }
}
void TrainerWorkerInternal::ManualFull(bool fk)
{
    currentLogger->Log(L"receive ManualFull %s", fk ? L"true" : L"false");
    if (_CurrentBroadcastWnd)
    {
        if (fk)
        {
            SetWindowLong(_CurrentBroadcastWnd, GWL_EXSTYLE,
                          GetWindowLong(_CurrentBroadcastWnd, GWL_EXSTYLE) |
                              WS_EX_TOPMOST);
            SetWindowLong(_CurrentBroadcastWnd, GWL_STYLE,
                          (GetWindowLong(_CurrentBroadcastWnd, GWL_STYLE) ^
                           (WS_BORDER | WS_OVERLAPPEDWINDOW)) |
                              WS_SYSMENU);
            SetWindowPos(_CurrentBroadcastWnd, HWND_TOPMOST, 0, 0, screenWidth,
                         screenHeight, SWP_SHOWWINDOW);
            SendMessage(_CurrentBroadcastWnd, WM_SIZE, 0,
                        MAKEWPARAM(screenWidth, screenHeight));
        }
        else
        {
            FixWindow(_CurrentBroadcastWnd, (LPWSTR)L"屏幕广播");
            int w = (int)((double)screenWidth * (3.0 / 4.0)),
                h = (int)((double)screenHeight * (double)(4.0 / 5.0));
            SetWindowPos(_CurrentBroadcastWnd, 0, (screenWidth - w) / 2,
                         (screenHeight - h) / 2, w, h, SWP_NOZORDER | SWP_SHOWWINDOW);
        }
    }
}
void TrainerWorkerInternal::ManualTop(bool fk)
{
    currentLogger->Log(L"receive ManualTop %s", fk ? L"true" : L"false");
    if (_CurrentBroadcastWnd)
    {
        if (fk)
        {
            SetWindowLong(_CurrentBroadcastWnd, GWL_EXSTYLE,
                          GetWindowLong(_CurrentBroadcastWnd, GWL_EXSTYLE) |
                              WS_EX_TOPMOST);
            SetWindowPos(_CurrentBroadcastWnd, HWND_TOPMOST, 0, 0, 0, 0,
                         SWP_SHOWWINDOW | SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE);
        }
        else
        {
            SetWindowLong(_CurrentBroadcastWnd, GWL_EXSTYLE,
                          GetWindowLong(_CurrentBroadcastWnd, GWL_EXSTYLE) ^
                              WS_EX_TOPMOST);
            SetWindowPos(_CurrentBroadcastWnd, HWND_NOTOPMOST, 0, 0, 0, 0,
                         SWP_SHOWWINDOW | SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE);
        }
    }
}
bool TrainerWorkerInternal::ChecIsJIYuWindow(HWND hWnd, LPDWORD outPid, LPDWORD outTid)
{
    if (_StudentMainPid == 0)
        return false;
    DWORD pid = 0, tid = GetWindowThreadProcessId(hWnd, &pid);
    if (outPid)
        *outPid = pid;
    if (outTid)
        *outTid = tid;
    return pid == _StudentMainPid;
}
bool TrainerWorkerInternal::CheckIsTargetWindow(LPWSTR text, HWND hWnd)
{
    bool b = false;

    if (StrEqual(text, L"BlackScreen Window"))
    {
        b = true;
        if (!_FirstBlackScreenWindow)
        {
            _FirstBlackScreenWindow = true;
            if (_Callback)
                _Callback->OnResolveBlackScreenWindow();
        }
        _CurrentBlackScreenWnd = hWnd;
        if (_FakeBlackScreenFull)
            return false;
    }
    else if (CheckWindowTextIsGb(text))
    {
        b = true;
        _CurrentBroadcastWnd = hWnd;
        if (_FakeBroadcastFull)
            return false;
    }
    return b;
}
void TrainerWorkerInternal::FixWindow(HWND hWnd, LPWSTR text)
{
    _LastResolveWindowCount++;

    LONG oldLong = GetWindowLong(hWnd, GWL_EXSTYLE);

    if (StrEqual(text, L"BlackScreen Window"))
    {
        oldLong = GetWindowLong(hWnd, GWL_EXSTYLE);
        {
            // 与上游 FixWindow 完全一致：黑屏窗切换 APPWINDOW 位、置上
            // NOACTIVATE，缩到角落并隐藏。
            SetWindowLong(hWnd, GWL_EXSTYLE,
                          oldLong ^ WS_EX_APPWINDOW | WS_EX_NOACTIVATE);
            SetWindowPos(hWnd, 0, 20, 20, 90, 150,
                         SWP_NOZORDER | SWP_DRAWFRAME | SWP_NOACTIVATE);
            ShowWindow(hWnd, SW_HIDE);
        }
    }
    // Un top
    if (CheckWindowTextIsGb(text))
    {
        if (!setAllowGbTop && (oldLong & WS_EX_TOPMOST) == WS_EX_TOPMOST)
        {
            SetWindowLong(hWnd, GWL_EXSTYLE, oldLong ^ WS_EX_TOPMOST);
            SetWindowPos(hWnd, HWND_NOTOPMOST, 0, 0, 0, 0,
                         SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE);
        }
        if (!gbFullManual)
        {
            // Set border and sizeable
            SetWindowLong(hWnd, GWL_STYLE,
                          GetWindowLong(hWnd, GWL_STYLE) |
                              (WS_BORDER | WS_OVERLAPPEDWINDOW));
        }
    }
    else if (setAutoIncludeFullWindow)
    {
        if ((oldLong & WS_EX_TOPMOST) == WS_EX_TOPMOST)
        {
            SetWindowLong(hWnd, GWL_EXSTYLE, oldLong ^ WS_EX_TOPMOST);
            SetWindowPos(hWnd, HWND_NOTOPMOST, 0, 0, 0, 0,
                         SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE);
        }

        // Set border and sizeable
        SetWindowLong(hWnd, GWL_STYLE,
                      GetWindowLong(hWnd, GWL_STYLE) |
                          (WS_BORDER | WS_OVERLAPPEDWINDOW));
    }

    SetWindowPos(hWnd, 0, 0, 0, 0, 0,
                 SWP_NOZORDER | SWP_NOSIZE | SWP_NOMOVE | SWP_DRAWFRAME |
                     SWP_NOACTIVATE);
}
bool TrainerWorkerInternal::CheckWindowTextIsGb(const wchar_t* text)
{
    return StringHlp::StrContainsW(text, L"广播", nullptr) ||
           StringHlp::StrContainsW(text, L"演示", nullptr) ||
           StringHlp::StrContainsW(text, L"共享", nullptr) ||
           StringHlp::StrEqualW(text, L"屏幕演播室窗口");
}

BOOL CALLBACK TrainerWorkerInternal::EnumWindowsProc(HWND hWnd, LPARAM lParam)
{
    TrainerWorkerInternal* self = (TrainerWorkerInternal*)lParam;
    if (IsWindowVisible(hWnd) && self->ChecIsJIYuWindow(hWnd, NULL, NULL))
    {
        WCHAR className[64] = {};
        if (GetClassNameW(hWnd, className, 64) > 0 &&
            wcscmp(className, L"JiyuGuardStatusWindow") == 0)
            return TRUE;
        WCHAR text[50];
        GetWindowText(hWnd, text, 50);

        RECT rc;
        GetWindowRect(hWnd, &rc);
        if (self->CheckIsTargetWindow(text, hWnd))
        {
            // JiYu window
            MsgCenteAppendHWND(hWnd);
            self->FixWindow(hWnd, text);
        }
        else if (self->setAutoIncludeFullWindow && rc.top == 0 && rc.left == 0 &&
                 rc.right == self->screenWidth && rc.bottom == self->screenHeight)
        {
            // Full window
            MsgCenteAppendHWND(hWnd);
            self->FixWindow(hWnd, text);
        }
    }
    return TRUE;
}
VOID CALLBACK TrainerWorkerInternal::TimerProc(HWND hWnd, UINT message,
                                               UINT_PTR iTimerID, DWORD dwTime)
{
    if (currentTrainerWorker != nullptr)
    {
        if (iTimerID == TIMER_RESET_PID)
        {
            currentTrainerWorker->RunResetPid();
        }
        else if (iTimerID == TIMER_CK)
        {
            currentTrainerWorker->RunCk();
        }
        else if (iTimerID == TIMER_REJECT_UNLOAD)
        {
            KillTimer(hWnd, TIMER_REJECT_UNLOAD);
            currentTrainerWorker->UnloadRejectedVirus();
        }
    }
}
LRESULT CALLBACK TrainerWorkerInternal::CBTProc(int nCode, WPARAM wParam, LPARAM lParam)
{
    if (nCode < 0)
        return CallNextHookEx(currentTrainerWorker->hMsgBoxHook, nCode, wParam, lParam);
    switch (nCode)
    {
    case HCBT_ACTIVATE:
    {
        // 现在wParam中就是message box的句柄
        HWND hWnd = (HWND)wParam;
        HWND hWndOwner = GetWindow(hWnd, GW_OWNER);

        // 我们已经有了message box的句柄，在这里我们就可以定制message box了!
        if (hWndOwner && hWndOwner == currentTrainerWorker->hWndMain)
        {
            // 窗口在父窗口居中
            RECT rect;
            GetWindowRect(hWnd, &rect);
            RECT rectParent;
            GetWindowRect(hWndOwner, &rectParent);
            rect.left =
                ((rectParent.right - rectParent.left) - (rect.right - rect.left)) / 2 +
                rectParent.left;
            rect.top =
                ((rectParent.bottom - rectParent.top) - (rect.bottom - rect.top)) / 2 +
                rectParent.top;
            SetWindowPos(hWnd, 0, rect.left, rect.top, 0, 0, SWP_NOSIZE | SWP_NOZORDER);
        }
        return 0;
    }
    }
    // Call the next hook, if there is one
    return CallNextHookEx(currentTrainerWorker->hMsgBoxHook, nCode, wParam, lParam);
}

bool UnDecryptJiyuKnock(BYTE* Data, DWORD cbData, WCHAR* ss)
{
    // 反编译的代码
    if (Data == nullptr || ss == nullptr || cbData < 8)
    {
        return false;
    }
    __try
    {
        DWORD v5; // esi
        DWORD v6; // ecx
        BYTE* v7; // eax
        DWORD v8; // edx
        BYTE* i;
        v5 = cbData;
        v6 = cbData >> 2;
        v7 = Data;
        if (cbData >> 2)
        {
            v8 = cbData >> 2;
            do
            {
                *(DWORD*)v7 ^= 0x50434C45u;
                v7 += 4;
                --v8;
            } while (v8);
        }
        for (i = Data; v6; --v6)
        {
            *(DWORD*)i ^= 0x454C4350u;
            i += 4;
        }
        WORD v4[34] = {0};
        const DWORD offset = Data[0];
        if (offset >= cbData)
        {
            return false;
        }
        BYTE* source = &Data[offset];
        for (int index = 0; index < 32; ++index, source += 2)
        {
            if (source + 1 >= Data + cbData)
            {
                break;
            }
            v4[index] = *(WORD*)source;
            if (v4[index] == 0)
            {
                break;
            }
        }
        v4[32] = 0;

        for (int i = 0; i < 32; i++)
            ss[i] = v4[i];
        return true;
    }
    __except (1)
    {
        return false;
    }
}
