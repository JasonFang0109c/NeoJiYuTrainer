// 无界面宿主：实现上游 App.cpp 里与内核驱动相关的这部分。
#include "App.h"

#include "DriverLoader.h"

#include <vector>

JTApp * currentApp = nullptr;
LoggerInternal * currentLogger = nullptr;

static std::wstring JoinPath(const std::wstring& dir, LPCWSTR name)
{
	std::wstring path = dir;
	if (!path.empty() && path.back() != L'\\') {
		path.push_back(L'\\');
	}
	path.append(name);
	return path;
}

JTAppInternal::JTAppInternal()
	: appLogger(nullptr), appSetting(nullptr)
{
	WCHAR module[MAX_PATH] = { 0 };
	if (GetModuleFileNameW(nullptr, module, MAX_PATH) != 0) {
		fullPath.assign(module);
	}
	const size_t slash = fullPath.find_last_of(L'\\');
	fullDir = slash == std::wstring::npos ? std::wstring() : fullPath.substr(0, slash);
	RefreshPaths();
}

void JTAppInternal::SetDataDir(LPCWSTR dir)
{
	if (dir != nullptr && dir[0] != L'\0') {
		fullDir.assign(dir);
	} else {
		RefreshPaths();
	}
	RefreshPaths();

	if (appSetting != nullptr) {
		delete appSetting;
		appSetting = nullptr;
	}
	appSetting = new SettingHlpInternal(partIni.c_str());

	if (appLogger != nullptr) {
		appLogger->SetLogOutPut(LogOutPutFile);
		appLogger->SetLogOutPutFile(partLog.c_str());
	}
}

void JTAppInternal::RefreshPaths()
{
	partIni = JoinPath(fullDir, L"JiYuTrainer.ini");
	partLog = JoinPath(fullDir, L"JiYuTrainer.log");
	partHooker = JoinPath(fullDir, L"JiYuTrainerHooks.dll");
	partDriver = JoinPath(fullDir, L"JiYuGuardDriver.sys");
}

LPCWSTR JTAppInternal::GetPartFullPath(int partId)
{
	switch (partId) {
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

// 由 JiYuApi.cpp 在初始化时调用一次。
void JiyuTrainerCreateHost()
{
	if (currentApp != nullptr) {
		return;
	}
	JTAppInternal* host = new JTAppInternal();
	currentApp = host;

	LoggerInternal* logger = new LoggerInternal();
	logger->SetLogLevel(LogLevelInfo);
	currentLogger = logger;
}

void JiyuTrainerSetDataDir(LPCWSTR dir)
{
	if (currentApp == nullptr) {
		JiyuTrainerCreateHost();
	}
	static_cast<JTAppInternal*>(currentApp)->SetDataDir(dir);
}

void JiyuTrainerDestroyHost()
{
	if (currentApp != nullptr) {
		delete currentApp;
		currentApp = nullptr;
	}
	if (currentLogger != nullptr) {
		delete currentLogger;
		currentLogger = nullptr;
	}
}
