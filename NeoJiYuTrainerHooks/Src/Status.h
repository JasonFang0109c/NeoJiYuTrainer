// SPDX-License-Identifier: MIT
// 课堂防护 DLL 的运行状态快照：钩子安装结果与当前生效策略。
// 由 DLL 写入命名共享内存，Python 侧只读打开，用于界面和命令行诊断。
#pragma once

#define JIYU_GUARD_STATUS_MAGIC 0x3153474Au // 'JGS1'
#define JIYU_GUARD_STATUS_VERSION 1u
// 模块身份标记：DLL 一加载就创建，卸载钩子后仍保留到进程退出。桌面端
// 用它确认“LibTDAjust.dll”确实是本项目副本，而不是极域原组件。
#define JIYU_GUARD_MODULE_MAGIC 0x314D474Au // 'JGM1'
#define JIYU_GUARD_MODULE_VERSION 1u
// 策略来源：DLL 优先读 INI，读不到时退回注入方写入的共享内存。
#define JIYU_GUARD_POLICY_SOURCE_NONE 0u
#define JIYU_GUARD_POLICY_SOURCE_SHARED 1u
#define JIYU_GUARD_POLICY_SOURCE_INI 2u

#pragma pack(push, 1)
struct JiyuGuardModule
{
    unsigned int magic;
    unsigned int version;
    unsigned int pid;
    unsigned int reserved;
    // 我们 DLL 的实际加载基址。极域自己也有 LibTDAjust.dll，桌面端必须
    // 按基址确认“这个模块”是本项目副本，不能只看进程里有没有标记。
    unsigned int module_base_low;
    unsigned int module_base_high;
};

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
