// 无界面宿主：实现上游 App.cpp 里与内核驱动相关的这部分。
#include "App.h"

#include "DriverLoader.h"
#include "TrainerWorker.h"

#include <vector>

// 课堂助手需要窗口所属线程有消息循环，否则 SetTimer 的两个定时器不会触发。
// 上游主窗口由 App.cpp 创建，这里在独立线程上建一个 message-only 窗口代替。
static HWND g_hostWindow = nullptr;
static HANDLE g_hostReady = nullptr;
static TrainerWorkerInternal* g_hostWorker = nullptr;
static WCHAR g_hostPassword[512] = { 0 };
static volatile LONG g_hostPid = 0;

class JiyuHostCallback : public TrainerWorkerCallback
{
public:
	void OnUpdateStudentMainInfo(bool running, LPCWSTR fullPath, DWORD pid, bool byuser) override
	{
		InterlockedExchange(&g_hostPid, (LONG)pid);
	}
	HWND GetMainHWND() override { return g_hostWindow; }
};

static JiyuHostCallback g_hostCallback;

static LRESULT CALLBACK JiyuHostProc(HWND hWnd, UINT msg, WPARAM wParam, LPARAM lParam)
{
	switch (msg) {
	case WM_APP + 1:
		if (g_hostWorker) g_hostWorker->Init();
		return 1;
	case WM_APP + 2:
		if (g_hostWorker) g_hostWorker->Start();
		return 1;
	case WM_APP + 3:
		if (g_hostWorker) g_hostWorker->Stop();
		return 1;
	case WM_APP + 4:
		return (g_hostWorker && g_hostWorker->Kill(true)) ? 1 : 0;
	case WM_APP + 5:
		return (g_hostWorker && g_hostWorker->Rerun(true)) ? 1 : 0;
	case WM_APP + 6:
		return (g_hostWorker && g_hostWorker->ResolveWindows()) ? 1 : 0;
	case WM_APP + 15:
		if (g_hostWorker) g_hostWorker->SetCheckInterval((int)lParam);
		return 1;
	case WM_APP + 16:
		return g_hostWorker ? g_hostWorker->TakeWindowCount() : 0;
	case WM_APP + 7:
		if (g_hostWorker) g_hostWorker->ApplyFakeFull(wParam != 0);
		return 1;
	case WM_APP + 8:
		if (g_hostWorker) g_hostWorker->ApplyTopmost(wParam != 0);
		return 1;
	case WM_APP + 9: {
		if (!g_hostWorker) return 0;
		void* value = g_hostWorker->RunOperation(wParam ? TrainerWorkerOp3 : TrainerWorkerOp2);
		if (value == nullptr) return 0;
		wcsncpy_s(g_hostPassword, (LPCWSTR)value, _TRUNCATE);
		return 1;
	}
	case WM_APP + 10:
		return (g_hostWorker && g_hostWorker->AppointStudentMainLocation((LPCWSTR)lParam)) ? 1 : 0;
	case WM_APP + 11:
		if (g_hostWorker) g_hostWorker->RunOperation(TrainerWorkerOpForceUnLoadVirus);
		return 1;
	case WM_APP + 12:
		if (g_hostWorker) g_hostWorker->RunOperation(TrainerWorkerOp5);
		return 1;
	case WM_APP + 13:
		PostQuitMessage(0);
		return 1;
	case WM_APP + 14:
		return (g_hostWorker && g_hostWorker->Running()) ? 1 : 0;
	default:
		return DefWindowProcW(hWnd, msg, wParam, lParam);
	}
}

static DWORD WINAPI JiyuHostThread(LPVOID)
{
	WNDCLASSEXW wc = { 0 };
	wc.cbSize = sizeof(wc);
	wc.lpfnWndProc = JiyuHostProc;
	wc.hInstance = GetModuleHandleW(nullptr);
	wc.lpszClassName = L"NeoJiYuTrainerHostWindow";
	RegisterClassExW(&wc);

	g_hostWindow = CreateWindowExW(0, wc.lpszClassName, L"", 0, 0, 0, 0, 0,
		HWND_MESSAGE, nullptr, wc.hInstance, nullptr);

	g_hostWorker = new TrainerWorkerInternal();
	g_hostWorker->SetUpdateInfoCallback(&g_hostCallback);
	SetEvent(g_hostReady);

	MSG msg;
	while (GetMessageW(&msg, nullptr, 0, 0)) {
		TranslateMessage(&msg);
		DispatchMessageW(&msg);
	}

	delete g_hostWorker;
	g_hostWorker = nullptr;
	return 0;
}

void JTAppInternal::StartHostWorker()
{
	if (g_hostWindow != nullptr) {
		return;
	}
	g_hostReady = CreateEventW(nullptr, TRUE, FALSE, nullptr);
	HANDLE thread = CreateThread(nullptr, 0, JiyuHostThread, nullptr, 0, nullptr);
	if (thread != nullptr) {
		WaitForSingleObject(g_hostReady, 5000);
		CloseHandle(thread);
	}
	CloseHandle(g_hostReady);
	g_hostReady = nullptr;
}

// 由 JiYuApi.cpp 的课堂助手导出调用：把请求转给宿主线程执行。
bool JiyuTrainerHostReady(void)
{
	return g_hostWindow != nullptr;
}

LRESULT JiyuTrainerHostCall(UINT msg, WPARAM wParam, LPARAM lParam)
{
	if (g_hostWindow == nullptr) {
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

void JiyuTrainerStopHostWorker()
{
	if (g_hostWindow != nullptr) {
		SendMessageW(g_hostWindow, WM_APP + 13, 0, 0);
	}
}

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
	: worker(nullptr), appLogger(nullptr), appSetting(nullptr)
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

void JTAppInternal::SetHookerPath(LPCWSTR path)
{
	if (path != nullptr && path[0] != L'\0') {
		partHooker.assign(path);
	}
}

void JTAppInternal::RefreshPaths()
{
	partIni = JoinPath(fullDir, L"NeoJiYuTrainer.ini");
	partLog = JoinPath(fullDir, L"NeoJiYuTrainer.log");
	partHooker = JoinPath(fullDir, L"NeoJiYuTrainerHooks.dll");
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

// 由 JiYuApi.cpp 的课堂助手导出使用：把请求转给宿主线程，取密码与 PID。
LRESULT JiyuTrainerHostCall(UINT msg, WPARAM wParam, LPARAM lParam);
LPCWSTR JiyuTrainerHostPassword();
long JiyuTrainerHostStudentPid();
void JiyuTrainerStopHostWorker();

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

void JiyuTrainerApplyHookerPath(LPCWSTR path)
{
	if (currentApp == nullptr) {
		JiyuTrainerCreateHost();
	}
	static_cast<JTAppInternal*>(currentApp)->SetHookerPath(path);
}

void JiyuTrainerStartClassroom()
{
	if (currentApp == nullptr) {
		JiyuTrainerCreateHost();
	}
	static_cast<JTAppInternal*>(currentApp)->StartHostWorker();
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
