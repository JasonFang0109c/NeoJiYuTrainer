// 与上游 NeoJiYuTrainerHost/AppPublic.h 同名的宿主接口。
//
// 上游这个头把界面、火车头（TrainerWorker）、UDP 攻击全塞进 JTApp，
// 本项目把这些能力拆成各自的 DLL（JiYuTrainer / NeoJiYuTrainerHooks /
// NeoJiYuTrainerNet）， 所以这里只保留课堂助手与路径查询用得到的日志、设置入口。
// 宏名、类名、方法名与上游保持一致，复制过来的 TrainerWorker.cpp
// 可以直接使用。
#pragma once

#include "stdafx.h"
#include "Logger.h"
#include "SettingHlp.h"
// 上游 AppPublic.h 经 TrainerWorker.h 间接带入 SysHlp；这里直接写出来，
// 复制过来的 RegHlp.cpp 才拿得到 SysHlp::Is64BitOS。
#include "SysHlp.h"

#define CURRENT_VERSION "1.7.6.0515"

#define PART_INI -1
#define PART_MAIN 0
#define PART_LOG 1
#define PART_HOOKER 3
#define PART_DRIVER 4
#define PART_SCITER 5

enum AppOperation
{
    AppOperation1,
    AppOperation2,
    AppOperation3,
    AppOperationKShutdown,
    AppOperationKReboot,
    AppOperationUnLoadDriver,
    AppOperationForceLoadDriver,
};

class JTApp
{
public:
    // 取某个部件的位置：驱动、配置文件、日志、Hook DLL。
    virtual LPCWSTR GetPartFullPath(int partId)
    {
        return nullptr;
    }

    // 当前程序完整路径与所在目录。
    virtual LPCWSTR GetFullPath()
    {
        return nullptr;
    }
    virtual LPCWSTR GetCurrentDir()
    {
        return nullptr;
    }

    virtual Logger* GetLogger()
    {
        return nullptr;
    }
    virtual SettingHlp* GetSettings()
    {
        return nullptr;
    }

    // 上游用这个开关决定是否装自保护；本项目由用户显式选择，恒为 true。
    virtual bool GetSelfProtect()
    {
        return true;
    }
};

// 与上游同名同签名：照搬过来的代码直接引用这两个全局对象。
extern JTApp* currentApp;
extern LoggerInternal* currentLogger;
