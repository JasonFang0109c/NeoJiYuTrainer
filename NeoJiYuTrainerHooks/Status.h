// 课堂防护 DLL 的运行状态快照：钩子安装结果与当前生效策略。
// 由 DLL 写入命名共享内存，Python 侧只读打开，用于界面和命令行诊断。
#pragma once

#define JIYU_GUARD_STATUS_MAGIC 0x3153474Au // 'JGS1'
#define JIYU_GUARD_STATUS_VERSION 1u
// 策略来源：DLL 优先读 INI，读不到时退回注入方写入的共享内存。
#define JIYU_GUARD_POLICY_SOURCE_NONE 0u
#define JIYU_GUARD_POLICY_SOURCE_SHARED 1u
#define JIYU_GUARD_POLICY_SOURCE_INI 2u

#pragma pack(push, 1)
struct JiyuGuardStatus
{
    unsigned int magic;
    unsigned int version;
    // 已安装与安装失败的钩子位图，位定义见 Hooks.cpp 的 HookAll。
    unsigned int hooked_low;
    unsigned int hooked_high;
    unsigned int failed_low;
    unsigned int failed_high;
    unsigned int flags;
    unsigned int reserved;
    // 见 JIYU_GUARD_POLICY_SOURCE_*。
    unsigned int source;
};
#pragma pack(pop)
