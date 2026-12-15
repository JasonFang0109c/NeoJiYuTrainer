// 导出实现：只是把照搬过来的上游函数包一层。
#include "JiYuApi.h"

#include "App.h"
#include "Logger.h"
#include "SysHlp.h"
#include "TrainerWorker.h"

void JiyuTrainerCreateHost();
void JiyuTrainerSetDataDir(LPCWSTR dir);
void JiyuTrainerApplyHookerPath(LPCWSTR path);
void JiyuTrainerStartClassroom();
LRESULT JiyuTrainerHostCall(UINT msg, WPARAM wParam, LPARAM lParam);
bool JiyuTrainerHostReady(void);
bool JiyuHotkeyEnsureWindow(void);
int JiyuHotkeyRegisterHost(int id, unsigned int modifiers, unsigned int key);
int JiyuHotkeyUnregisterHost(int id);
int JiyuHotkeyTakeMask(void);
LPCWSTR JiyuTrainerHostPassword();
long JiyuTrainerHostStudentPid();
bool JiyuTrainerHostControlled();
bool JiyuTrainerStopHostWorker();
void JiyuTrainerDestroyHost();
typedef void(__stdcall* HostNotifyCallback)(const wchar_t* text);
void JiyuTrainerSetNotifyCallback(HostNotifyCallback callback);

const wchar_t* __stdcall JiyuTrainerVersion(void)
{
    return L"1.0";
}

int __stdcall JiyuTrainerInit(const wchar_t* dataDir)
{
    JiyuTrainerCreateHost();
    JiyuTrainerSetDataDir(dataDir);
    return currentApp != nullptr ? 1 : 0;
}

void __stdcall JiyuTrainerSetHookerPath(const wchar_t* dllPath)
{
    JiyuTrainerApplyHookerPath(dllPath);
}

int __stdcall JiyuClassroomInit(const wchar_t* dataDir, const wchar_t* hooker)
{
    JiyuTrainerCreateHost();
    if (dataDir != nullptr)
    {
        JiyuTrainerSetDataDir(dataDir);
    }
    if (hooker != nullptr)
    {
        JiyuTrainerApplyHookerPath(hooker);
    }
    JiyuTrainerStartClassroom();
    JiyuTrainerHostCall(WM_APP + 1, 0, 0);
    return JiyuTrainerHostReady() ? 1 : 0;
}

int __stdcall JiyuClassroomStart(void)
{
    JiyuTrainerCreateHost();
    JiyuTrainerStartClassroom();
    JiyuTrainerHostCall(WM_APP + 1, 0, 0);
    JiyuTrainerHostCall(WM_APP + 2, 0, 0);
    return JiyuClassroomRunning();
}

int __stdcall JiyuClassroomAttach(unsigned long pid)
{
    if (!JiyuTrainerHostReady())
    {
        return 0;
    }
    return (int)JiyuTrainerHostCall(WM_APP + 18, (WPARAM)pid, 0);
}

void __stdcall JiyuClassroomDetach(void)
{
    if (JiyuTrainerHostReady())
    {
        JiyuTrainerHostCall(WM_APP + 19, 0, 0);
    }
}

int __stdcall JiyuClassroomAnnounce(void)
{
    if (!JiyuTrainerHostReady())
    {
        return 0;
    }
    return (int)JiyuTrainerHostCall(WM_APP + 17, 0, 0);
}

int __stdcall JiyuClassroomReloadSettings(void)
{
    if (!JiyuTrainerHostReady())
    {
        return 0;
    }
    return (int)JiyuTrainerHostCall(WM_APP + 20, 0, 0);
}

int __stdcall JiyuClassroomStop(void)
{
    JiyuTrainerHostCall(WM_APP + 3, 0, 0);
    return JiyuClassroomRunning();
}

int __stdcall JiyuClassroomRunning(void)
{
    return JiyuTrainerHostCall(WM_APP + 14, 0, 0) ? 1 : 0;
}

long __stdcall JiyuClassroomStudentPid(void)
{
    return JiyuTrainerHostStudentPid();
}

int __stdcall JiyuClassroomControlled(void)
{
    return JiyuTrainerHostControlled() ? 1 : 0;
}

int __stdcall JiyuClassroomKill(void)
{
    return JiyuTrainerHostCall(WM_APP + 4, 0, 0) ? 1 : 0;
}

int __stdcall JiyuClassroomRerun(void)
{
    return JiyuTrainerHostCall(WM_APP + 5, 0, 0) ? 1 : 0;
}

int __stdcall JiyuHotkeyToKeyCode(int code, unsigned int* modifiers, unsigned int* key)
{
    UINT mode = 0;
    UINT vk = 0;
    if (!SysHlp::HotKeyCtlToKeyCode(code, &mode, &vk))
        return 0;
    if (modifiers != nullptr)
        *modifiers = mode;
    if (key != nullptr)
        *key = vk;
    return 1;
}
int __stdcall JiyuHotkeyRegister(int id, unsigned int modifiers, unsigned int key)
{
    return JiyuHotkeyRegisterHost(id, modifiers, key);
}
int __stdcall JiyuHotkeyUnregister(int id)
{
    return JiyuHotkeyUnregisterHost(id);
}
int __stdcall JiyuHotkeyTake(void)
{
    return JiyuHotkeyTakeMask();
}
int __stdcall JiyuClassroomWatch(void)
{
    JiyuTrainerCreateHost();
    JiyuTrainerStartClassroom();
    JiyuTrainerHostCall(WM_APP + 1, 0, 0);
    JiyuTrainerHostCall(WM_APP + 2, 0, 0);
    return JiyuClassroomRunning();
}
int __stdcall JiyuClassroomSetNotifyCallback(void* callback)
{
    JiyuTrainerSetNotifyCallback(reinterpret_cast<HostNotifyCallback>(callback));
    return 1;
}
int __stdcall JiyuClassroomSetInterval(int ms)
{
    if (!JiyuTrainerHostReady())
        return 0;
    return (int)JiyuTrainerHostCall(WM_APP + 15, 0, (LPARAM)ms);
}
int __stdcall JiyuClassroomFakeFull(void)
{
    return JiyuTrainerHostCall(WM_APP + 7, 0, 0) ? 1 : 0;
}

int __stdcall JiyuClassroomStudentPath(const wchar_t* fullPath)
{
    return JiyuTrainerHostCall(WM_APP + 10, 0, (LPARAM)fullPath) ? 1 : 0;
}

int __stdcall JiyuClassroomUnloadVirus(void)
{
    return JiyuTrainerHostCall(WM_APP + 11, 0, 0) ? 1 : 0;
}

int __stdcall JiyuClassroomUnloadNetFilter(void)
{
    // 上游在主程序启动时就建好 TrainerWorker，这里按需补建宿主线程，
    // 不启动定时器；这样没开课堂防护也能执行“解除网络控制”。
    if (!JiyuTrainerHostReady())
    {
        JiyuTrainerCreateHost();
        JiyuTrainerStartClassroom();
        JiyuTrainerHostCall(WM_APP + 1, 0, 0);
    }
    return JiyuTrainerHostCall(WM_APP + 12, 0, 0) ? 1 : 0;
}

int __stdcall JiyuClassroomPassword(int force, wchar_t* buffer, int capacity)
{
    if (buffer == nullptr || capacity <= 0)
    {
        return 0;
    }
    buffer[0] = L'\0';
    // 与“解除网络控制”相同：只建宿主并初始化，不启动看护定时器。
    if (!JiyuTrainerHostReady())
    {
        JiyuTrainerCreateHost();
        JiyuTrainerStartClassroom();
        JiyuTrainerHostCall(WM_APP + 1, 0, 0);
    }
    if (!JiyuTrainerHostCall(WM_APP + 9, force != 0 ? 1 : 0, 0))
    {
        return 0;
    }
    wcsncpy_s(buffer, (size_t)capacity, JiyuTrainerHostPassword(), _TRUNCATE);
    return 1;
}

void __stdcall JiyuClassroomClose(void)
{
    // 宿主线程 60 秒内没有退出时不要销毁 currentApp/currentLogger，
    // 否则仍在运行的宿主线程会访问已释放对象；保留对象等待进程回收。
    if (!JiyuTrainerStopHostWorker())
    {
        return;
    }
    // 关闭 currentApp 与日志文件；否则 Host.log 句柄会挡住清除数据时的
    // 目录删除。下次 watch/start 会重新 CreateHost。
    JiyuTrainerDestroyHost();
}
