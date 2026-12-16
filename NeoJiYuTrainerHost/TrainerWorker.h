#pragma once
#include "stdafx.h"
#include <string>
#include <list>
#include "SysHlp.h"

enum TrainerWorkerOp
{
    TrainerWorkerOp1,
    TrainerWorkerOpForceUnLoadVirus,
    TrainerWorkerOp2,
    TrainerWorkerOp3,
    TrainerWorkerOp5,
};

class TrainerWorkerCallback
{
public:
    enum TrainerStatus
    {
        TrainerStatusNotFound,
        TrainerStatusNotRunning,
        TrainerStatusUnknowProblem,
        TrainerStatusControllFailed,
        TrainerStatusControlled,
        TrainerStatusControlledAndUnLocked,
        TrainerStatusStopped
    };

    virtual void OnUpdateStudentMainInfo(bool running, LPCWSTR fullPath, DWORD pid,
                                         bool byuser)
    {
    }
    virtual void OnUpdateState(TrainerStatus status, LPCWSTR textMain, LPCWSTR textMore)
    {
    }
    virtual void OnResolveBlackScreenWindow()
    {
    }
    virtual void OnSimpleMessageCallback(LPCWSTR text)
    {
    }
    virtual void OnBeforeSendStartConf()
    {
    }
    virtual void OnAllowGbTop()
    {
    }
    virtual void OnSwitchLockStatus(bool locked)
    {
    }
    virtual HWND GetMainHWND()
    {
        return NULL;
    }
};
#ifdef JTEXPORT

class TrainerWorkerInternal
{
public:
    TrainerWorkerInternal();
    ~TrainerWorkerInternal();

    void Init();
    void InitSettings();

    void UpdateScreenSize();

    void Start();
    void Stop();
    void StopInternal();
    bool Running()
    {
        return _Running;
    }
    // 对应上游 currentControlled：注入端回报成功或界面登记过受控 PID。
    bool Controlled()
    {
        return _StudentMainControlled;
    }
    // 注入等待期间宿主会继续分发注入端的确认消息；界面线程的其它
    // 控制消息必须延后，避免卸载/结束命令重入到安装过程。
    bool Injecting()
    {
        return InterlockedCompareExchange(&_injecting, 0, 0) != 0;
    }
    // 当前受控目标进程号，宿主用来校验注入端消息来源。
    DWORD StudentMainPid() const
    {
        return _StudentMainPid;
    }
    void* RunOperation(TrainerWorkerOp op);
    // 被拒绝的目标（DLL 返回 -2）没有状态窗和线程，定时器到点后用
    // 直接 FreeLibrary 路径卸载，避免宿主注入路径留下已加载模块。
    void UnloadRejectedVirus();

    void SetUpdateInfoCallback(TrainerWorkerCallback* callback);
    void HandleMessageFromVirus(LPCWSTR buf);
    void SendMessageToVirus(LPCWSTR buf);
    bool AppointStudentMainLocation(LPCWSTR fullPath);
    bool Kill(bool autoWork = false);
    bool Rerun(bool autoWork = false);

    // 本项目新增的访问器：上游由界面直接调用下面这几个私有实现，
    // 主程序换成 Python 后需要一个公开入口，实现本身没有改动。
    bool SwitchFakeFull();
    void SetCheckInterval(int ms);
    // Python 用自己的三种注入方式装好 Hook DLL 后，把 PID 登记给宿主，
    // 宿主的 RunResetPid 就不会再注入一次；PID 变化时仍按上游自动补注入。
    void AttachInjectedStudent(DWORD pid);
    void DetachInjectedStudent();
    // 注入端菜单发 hkb:algbtop 时调用，对应上游 OnAllowGbTop。
    void SetAllowGbTop(bool allow)
    {
        setAllowGbTop = allow;
    }
    // Python 保存课堂助手设置后重读 INI，对应上游 hk:reset 的 InitSettings。
    void ReloadSettings()
    {
        InitSettings();
    }

private:
    TrainerWorkerCallback* _Callback = nullptr;
    bool _Running = false;
    HDESK hDesktop = NULL;

    bool _VirusInstalled = false;
    HANDLE _policyMapping = nullptr;
    DWORD _StudentMainPid = 0;
    DWORD _RejectedPid = 0;
    volatile LONG _injecting = 0;
    // 自动注入关闭后，如果用户在运行期间重新打开开关，下个探测周期要
    // 对已经在运行的学生端补一次注入，不能等 PID 再变化。
    bool _AutoInjectPending = false;
    std::wstring _StudentMainPath;
    bool _StudentMainFileLocated = false;
    bool _StudentMainFileLocatedByProcess = false;
    bool _StudentMainControlled = false;
    bool _StudentMainRunningLock = false;
    std::wstring _StatusTextMain;
    std::wstring _StatusTextMore;
    std::wstring _TopDomainPassword;

    std::list<DWORD> incorrectStudentMainPids;

    HHOOK hMsgBoxHook;
    HWND hWndMain;

    bool setAllowGbTop = false;
    bool setAutoGuard = true;
    bool setAutoIncludeFullWindow = false;
    bool setAllowMonitor = true;
    bool setAllowControl = false;
    bool setProhibitCloseWindow = true;
    bool setProhibitKillProcess = true;
    bool setDoNotShowVirusWindow = true;
    bool setAllowAllRunOp = false;
    bool setBandAllRunOp = true;
    bool setForceDisableWatchDog = false;
    bool setAutoForceKill = false;
    int setCkInterval = 3100;
    int screenWidth, screenHeight;
    bool gbFullManual = false;

    bool _NextLoopGetCkStat = false;

    bool _FakeFull = false;
    bool _FirstBlackScreenWindow = false;
    int _LastResolveWindowCount = 0;
    bool _FakeBroadcastFull = false, _FakeBlackScreenFull = false;
    HWND _CurrentBroadcastWnd = nullptr, _CurrentBlackScreenWnd = nullptr;

    bool RunCk();
    void RunResetPid();

    /* Locate and found*/

    bool FlushProcess();
    void ClearProcess();
    bool ReadTopDomanPassword(BOOL forceKnock);
    bool LocateStudentMainLocation();
    bool LocateStudentMain(DWORD* outFirstPid);
    bool CheckPidFilterd(DWORD pid);
    void AddFilterdPid(DWORD pid);
    void ClearFilterdPid();

    /* Update ui*/

    void UpdateStudentMainInfo(bool byuser);
    void UpdateState();

    /*Virus*/

    bool InstallVirus();
    bool InjectDll(DWORD pid, LPCWSTR dllPath);
    bool UnInjectDll(DWORD pid, LPCWSTR moduleName, bool rejected = false);
    bool RequestVirusUninstall(DWORD pid, LPCWSTR moduleName, bool rejected = false);
    bool UnLoadAllVirus();
    bool UnLoadNetFilterDriver();
    // 设置重读后按当前 INI 值重写策略共享内存；DLL 也自己读 INI，
    // 这一步保证旧版本 DLL 与状态查看方看到的是同一份策略。
    void RefreshHostPolicy();

    /*Window resolver*/

    void FakeFull(bool fk);
    void ManualFull(bool fk);
    void ManualTop(bool fk);
    bool ChecIsJIYuWindow(HWND hWnd, LPDWORD outPid, LPDWORD outTid);
    bool CheckIsTargetWindow(LPWSTR text, HWND hWnd);
    bool CheckWindowTextIsGb(const wchar_t* text);
    void FixWindow(HWND hWnd, LPWSTR text);

    static TrainerWorkerInternal* currentTrainerWorker;

    static BOOL CALLBACK EnumWindowsProc(HWND hWnd, LPARAM lParam);
    static VOID CALLBACK TimerProc(HWND, UINT, UINT_PTR, DWORD);
    static LRESULT CALLBACK CBTProc(int nCode, WPARAM wParam, LPARAM lParam);
};

#endif

bool UnDecryptJiyuKnock(BYTE* Data, DWORD cbData, WCHAR* ss);
