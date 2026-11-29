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
LPCWSTR JiyuTrainerHostPassword();
long JiyuTrainerHostStudentPid();
void JiyuTrainerStopHostWorker();

const wchar_t* JiyuTrainerVersion(void)
{
	return L"1.0";
}

int JiyuTrainerInit(const wchar_t* dataDir)
{
	JiyuTrainerCreateHost();
	JiyuTrainerSetDataDir(dataDir);
	return currentApp != nullptr ? 1 : 0;
}

int JiyuDriverLoad(void)
{
	return XLoadDriver() ? 1 : 0;
}

int JiyuDriverUnload(void)
{
	return XUnLoadDriver() ? 1 : 0;
}

int JiyuDriverReady(void)
{
	return XDriverLoaded() ? 1 : 0;
}

int JiyuDriverSelfProtect(void)
{
	return KFInstallSelfProtect() ? 1 : 0;
}

int JiyuDriverUnloadSelfProtect(void)
{
	return KFUnInstallSelfProtect() ? 1 : 0;
}

int JiyuKernelKill(unsigned long pid, long* status)
{
	NTSTATUS result = 0;
	const BOOL ok = KForceKill((DWORD)pid, &result);
	if (status != nullptr) {
		*status = (long)result;
	}
	return ok ? 1 : 0;
}

int JiyuKernelShutdown(void)
{
	return KFShutdown() ? 1 : 0;
}

int JiyuKernelReboot(void)
{
	return KFReboot() ? 1 : 0;
}

void JiyuDriverClose(void)
{
	XCloseDriverHandle();
}

void JiyuTrainerSetHookerPath(const wchar_t* dllPath)
{
	JiyuTrainerApplyHookerPath(dllPath);
}

int JiyuClassroomStart(void)
{
	JiyuTrainerCreateHost();
	JiyuTrainerStartClassroom();
	JiyuTrainerHostCall(WM_APP + 1, 0, 0);
	JiyuTrainerHostCall(WM_APP + 2, 0, 0);
	return JiyuClassroomRunning();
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

int JiyuClassroomRepairWindows(void)
{
	return JiyuTrainerHostCall(WM_APP + 6, 0, 0) ? 1 : 0;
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
	return JiyuTrainerHostCall(WM_APP + 12, 0, 0) ? 1 : 0;
}

int JiyuClassroomPassword(int force, wchar_t* buffer, int capacity)
{
	if (buffer == nullptr || capacity <= 0) {
		return 0;
	}
	buffer[0] = L'\0';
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

int JiyuClassroomRefreshSettings(void)
{
	return JiyuTrainerHostCall(WM_APP + 15, 0, 0) ? 1 : 0;
}

int JiyuSettingGetInt(const wchar_t* name, int defaultValue)
{
	if (currentApp == nullptr || name == nullptr) {
		return defaultValue;
	}
	return currentApp->GetSettings()->GetSettingInt(name, defaultValue);
}

int JiyuSettingSetInt(const wchar_t* name, int value)
{
	if (currentApp == nullptr || name == nullptr) {
		return 0;
	}
	return currentApp->GetSettings()->SetSettingInt(name, value) ? 1 : 0;
}

int JiyuSettingGetBool(const wchar_t* name, int defaultValue)
{
	if (currentApp == nullptr || name == nullptr) {
		return defaultValue != 0 ? 1 : 0;
	}
	bool value = currentApp->GetSettings()->GetSettingBool(name, defaultValue != 0);
	return value ? 1 : 0;
}

int JiyuSettingSetBool(const wchar_t* name, int value)
{
	if (currentApp == nullptr || name == nullptr) {
		return 0;
	}
	return currentApp->GetSettings()->SetSettingBool(name, value != 0) ? 1 : 0;
}

int JiyuSettingGetStr(const wchar_t* name, wchar_t* buffer, int capacity)
{
	if (buffer == nullptr || capacity <= 0) {
		return 0;
	}
	buffer[0] = L'\0';
	if (currentApp == nullptr || name == nullptr) {
		return 0;
	}
	std::wstring value =
		currentApp->GetSettings()->GetSettingStr(name, L"", (size_t)capacity);
	if (value.empty()) {
		return 0;
	}
	wcsncpy_s(buffer, (size_t)capacity, value.c_str(), _TRUNCATE);
	return 1;
}

int JiyuSettingSetStr(const wchar_t* name, const wchar_t* value)
{
	if (currentApp == nullptr || name == nullptr) {
		return 0;
	}
	return currentApp->GetSettings()->SetSettingStr(name, value == nullptr ? L"" : value)
			   ? 1
			   : 0;
}

int JiyuSettingHas(const wchar_t* name)
{
	if (currentApp == nullptr || name == nullptr) {
		return 0;
	}
	WCHAR buffer[8] = {0};
	GetPrivateProfileStringW(L"JTSettings", name, L"\x01", buffer, 8,
							 currentApp->GetPartFullPath(PART_INI));
	return buffer[0] == L'\x01' && buffer[1] == L'\0' ? 0 : 1;
}

int JiyuHotkeyToKeyCode(int code, unsigned int* modifiers, unsigned int* key)
{
	UINT modifier = 0;
	UINT virtualKey = 0;
	bool ok = SysHlp::HotKeyCtlToKeyCode(code, &modifier, &virtualKey);
	if (modifiers != nullptr) {
		*modifiers = modifier;
	}
	if (key != nullptr) {
		*key = virtualKey;
	}
	return ok ? 1 : 0;
}
