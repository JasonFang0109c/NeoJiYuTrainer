// 无界面的宿主实现：上游 App.cpp 里与内核驱动有关的那一小部分。
//
// 上游 App.cpp 同时负责 Sciter 界面、资源解压与自安装，这里只保留
// currentApp / currentLogger 两个全局对象和路径查询，供照搬过来的
// DriverLoader.cpp、KernelUtils.cpp 使用。
#pragma once

#include "stdafx.h"
#include "AppPublic.h"

#include <string>

class JTAppInternal : public JTApp
{
public:
	JTAppInternal();

	// 设定数据目录；驱动、配置文件、日志都放在这里。
	void SetDataDir(LPCWSTR dir);

	LPCWSTR GetPartFullPath(int partId) override;
	LPCWSTR GetFullPath() override { return fullPath.c_str(); }
	LPCWSTR GetCurrentDir() override { return fullDir.c_str(); }

	Logger* GetLogger() override { return appLogger; }
	SettingHlp* GetSettings() override { return appSetting; }

private:
	void RefreshPaths();

	std::wstring fullPath;
	std::wstring fullDir;
	std::wstring partIni;
	std::wstring partLog;
	std::wstring partHooker;
	std::wstring partDriver;
	LoggerInternal* appLogger;
	SettingHlpInternal* appSetting;
};
