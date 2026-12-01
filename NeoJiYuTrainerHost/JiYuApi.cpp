// 导出实现：只是把照搬过来的上游函数包一层。
#include "JiYuApi.h"

#include "App.h"
#include "DriverLoader.h"
#include "KernelUtils.h"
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
void JiyuTrainerStopHostWorker();

const wchar_t* JiyuTrainerVersion(void)
{
	return L"1.0";
}

// 驱动导出可能先于 JiyuTrainerInit 被 Python 调用（例如只强杀、不加载课堂
// 助手）；没有 Logger 时先建宿主，避免 DriverLoader/KernelUtils 空指针。
static void JiyuEnsureHost()
{
	if (currentLogger == nullptr) {
		JiyuTrainerCreateHost();
	}
}

int JiyuTrainerInit(const wchar_t* dataDir)
{
	JiyuTrainerCreateHost();
	JiyuTrainerSetDataDir(dataDir);
	return currentApp != nullptr ? 1 : 0;
}

int JiyuDriverLoad(void)
{
	JiyuEnsureHost();
	return XLoadDriver() ? 1 : 0;
}

int JiyuDriverUnload(void)
{
	JiyuEnsureHost();
	return XUnLoadDriver() ? 1 : 0;
}

int JiyuDriverReady(void)
{
	JiyuEnsureHost();
	return XDriverLoaded() ? 1 : 0;
}

int JiyuDriverSelfProtect(void)
{
	JiyuEnsureHost();
	return KFInstallSelfProtect() ? 1 : 0;
}

int JiyuDriverUnloadSelfProtect(void)
{
	JiyuEnsureHost();
	return KFUnInstallSelfProtect() ? 1 : 0;
}

int JiyuKernelKill(unsigned long pid, long* status)
{
	JiyuEnsureHost();
	NTSTATUS result = 0;
	const BOOL ok = KForceKill((DWORD)pid, &result);
	if (status != nullptr) {
		*status = (long)result;
	}
	return ok ? 1 : 0;
}

void JiyuDriverClose(void)
{
	XCloseDriverHandle();
}

void JiyuTrainerSetHookerPath(const wchar_t* dllPath)
{
	JiyuTrainerApplyHookerPath(dllPath);
}

int JiyuClassroomInit(const wchar_t* dataDir, const wchar_t* hooker)
{
	JiyuTrainerCreateHost();
	if (dataDir != nullptr) {
		JiyuTrainerSetDataDir(dataDir);
	}
	if (hooker != nullptr) {
		JiyuTrainerApplyHookerPath(hooker);
	}
	JiyuTrainerStartClassroom();
	JiyuTrainerHostCall(WM_APP + 1, 0, 0);
	return JiyuTrainerHostReady() ? 1 : 0;
}

int JiyuClassroomStart(void)
{
	JiyuTrainerCreateHost();
	JiyuTrainerStartClassroom();
	JiyuTrainerHostCall(WM_APP + 1, 0, 0);
	JiyuTrainerHostCall(WM_APP + 2, 0, 0);
	return JiyuClassroomRunning();
}

int JiyuClassroomAttach(unsigned long pid)
{
	if (!JiyuTrainerHostReady()) {
		return 0;
	}
	return (int)JiyuTrainerHostCall(WM_APP + 18, (WPARAM)pid, 0);
}

void JiyuClassroomDetach(void)
{
	if (JiyuTrainerHostReady()) {
		JiyuTrainerHostCall(WM_APP + 19, 0, 0);
	}
}

int JiyuClassroomAnnounce(void)
{
	if (!JiyuTrainerHostReady()) {
		return 0;
	}
	return (int)JiyuTrainerHostCall(WM_APP + 17, 0, 0);
}

int JiyuClassroomReloadSettings(void)
{
	if (!JiyuTrainerHostReady()) {
		return 0;
	}
	return (int)JiyuTrainerHostCall(WM_APP + 20, 0, 0);
}

int JiyuClassroomStop(void)
{
	JiyuTrainerHostCall(WM_APP + 3, 0, 0);
	return JiyuClassroomRunning();
}

int JiyuClassroomRunning(void)
{
	return JiyuTrainerHostCall(WM_APP + 14, 0, 0) ? 1 : 0;
}

long JiyuClassroomStudentPid(void)
{
	return JiyuTrainerHostStudentPid();
}

int JiyuClassroomKill(void)
{
	return JiyuTrainerHostCall(WM_APP + 4, 0, 0) ? 1 : 0;
}

int JiyuClassroomRerun(void)
{
	return JiyuTrainerHostCall(WM_APP + 5, 0, 0) ? 1 : 0;
}

int JiyuHotkeyToKeyCode(int code, unsigned int* modifiers, unsigned int* key)
{
	UINT mode = 0;
	UINT vk = 0;
	if (!SysHlp::HotKeyCtlToKeyCode(code, &mode, &vk)) return 0;
	if (modifiers != nullptr) *modifiers = mode;
	if (key != nullptr) *key = vk;
	return 1;
}
int JiyuHotkeyRegister(int id, unsigned int modifiers, unsigned int key)
{
	return JiyuHotkeyRegisterHost(id, modifiers, key);
}
int JiyuHotkeyUnregister(int id)
{
	return JiyuHotkeyUnregisterHost(id);
}
int JiyuHotkeyTake(void)
{
	return JiyuHotkeyTakeMask();
}
int JiyuClassroomRepairWindows(void)
{
	if (!JiyuTrainerHostReady()) return -1;
	const LRESULT result = JiyuTrainerHostCall(WM_APP + 6, 0, 0);
	const int count = (int)JiyuTrainerHostCall(WM_APP + 16, 0, 0);
	return result ? count : 0;
}
int JiyuClassroomSetInterval(int ms)
{
	if (!JiyuTrainerHostReady()) return 0;
	return (int)JiyuTrainerHostCall(WM_APP + 15, 0, (LPARAM)ms);
}
int JiyuClassroomTakeWindowCount(void)
{
	if (!JiyuTrainerHostReady()) return 0;
	return (int)JiyuTrainerHostCall(WM_APP + 16, 0, 0);
}
int JiyuClassroomFakeFull(int enable)
{
	return JiyuTrainerHostCall(WM_APP + 7, enable != 0 ? 1 : 0, 0) ? 1 : 0;
}

int JiyuClassroomTopmost(int enable)
{
	return JiyuTrainerHostCall(WM_APP + 8, enable != 0 ? 1 : 0, 0) ? 1 : 0;
}

int JiyuClassroomStudentPath(const wchar_t* fullPath)
{
	return JiyuTrainerHostCall(WM_APP + 10, 0, (LPARAM)fullPath) ? 1 : 0;
}

int JiyuClassroomUnloadVirus(void)
{
	return JiyuTrainerHostCall(WM_APP + 11, 0, 0) ? 1 : 0;
}

int JiyuClassroomUnloadNetFilter(void)
{
	// 上游在主程序启动时就建好 TrainerWorker，这里按需补建宿主线程，
	// 不启动定时器；这样没开课堂防护也能执行“解除网络控制”。
	if (!JiyuTrainerHostReady()) {
		JiyuTrainerCreateHost();
		JiyuTrainerStartClassroom();
		JiyuTrainerHostCall(WM_APP + 1, 0, 0);
	}
	return JiyuTrainerHostCall(WM_APP + 12, 0, 0) ? 1 : 0;
}

int JiyuClassroomPassword(int force, wchar_t* buffer, int capacity)
{
	if (buffer == nullptr || capacity <= 0) {
		return 0;
	}
	buffer[0] = L'\0';
	// 与“解除网络控制”相同：只建宿主并初始化，不启动看护定时器。
	if (!JiyuTrainerHostReady()) {
		JiyuTrainerCreateHost();
		JiyuTrainerStartClassroom();
		JiyuTrainerHostCall(WM_APP + 1, 0, 0);
	}
	if (!JiyuTrainerHostCall(WM_APP + 9, force != 0 ? 1 : 0, 0)) {
		return 0;
	}
	wcsncpy_s(buffer, (size_t)capacity, JiyuTrainerHostPassword(), _TRUNCATE);
	return 1;
}

void JiyuClassroomClose(void)
{
	JiyuTrainerStopHostWorker();
}

