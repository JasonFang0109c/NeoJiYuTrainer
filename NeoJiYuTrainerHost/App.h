// 无界面的宿主实现：提供课堂助手需要的消息循环、路径与日志。
//
// 上游 App.cpp 同时负责 Sciter 界面、资源解压与自安装，这里只保留
// currentApp / currentLogger 两个全局对象和路径查询，供
// TrainerWorker.cpp 与 JiYuApi.cpp 使用。
#pragma once

#include "stdafx.h"
#include "AppPublic.h"

#include <string>

class TrainerWorkerInternal;

class JTAppInternal : public JTApp
{
public:
    JTAppInternal();

    // 设定数据目录；驱动、配置文件、日志都放在这里。
    void SetDataDir(LPCWSTR dir);

    // 指定注入学生端用的 Hook DLL（GuardX64.dll / GuardX86.dll）。
    void SetHookerPath(LPCWSTR path);

    // 绑定原生日志器；JiyuTrainerCreateHost 在创建 Logger 后调用。
    void SetLogger(LoggerInternal* logger)
    {
        appLogger = logger;
    }

    LPCWSTR GetPartFullPath(int partId) override;
    LPCWSTR GetFullPath() override
    {
        return fullPath.c_str();
    }
    LPCWSTR GetCurrentDir() override
    {
        return fullDir.c_str();
    }

    Logger* GetLogger() override
    {
        return appLogger;
    }
    SettingHlp* GetSettings() override
    {
        // 密码/解除网络控制可能在课堂助手还没 Init 过时就按需建宿主；
        // 这时 appSetting 还是空的，Init() 里的 InitSettings 会解引用空指针。
        // 这里按宿主自己的 INI 路径懒建一份，保证任何入口拿到非空设置对象。
        if (appSetting == nullptr)
        {
            appSetting = new SettingHlpInternal(partIni.c_str());
        }
        return appSetting;
    }

    // 课堂助手宿主：消息窗口的线程与上游 TrainerWorkerInternal 实例。
    void StartHostWorker();
    TrainerWorkerInternal* Worker()
    {
        return worker;
    }

private:
    void RefreshPaths();

    TrainerWorkerInternal* worker;

    std::wstring fullPath;
    std::wstring fullDir;
    std::wstring partIni;
    std::wstring partLog;
    std::wstring partHooker;
    std::wstring partDriver;
    LoggerInternal* appLogger;
    SettingHlpInternal* appSetting;
};
