// 导出实现：只是把照搬过来的上游函数包一层。
#include "JiYuApi.h"

#include "App.h"
#include "DriverLoader.h"
#include "KernelUtils.h"
#include "Logger.h"

void JiyuTrainerCreateHost();
void JiyuTrainerSetDataDir(LPCWSTR dir);

const wchar_t* JiyuTrainerVersion(void)
{
	return L"1.0";
}

int JiyuTrainerInit(const wchar_t* dataDir)
{
	JiyuTrainerCreateHost();
	JiyuTrainerSetDataDir(dataDir);
	return 0;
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
