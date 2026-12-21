// SPDX-License-Identifier: MIT
// 课堂防护 DLL 与 Python 注入端共用的策略结构，必须保持 16 字节定长。
#pragma once

#define JIYU_GUARD_POLICY_MAGIC 0x3150474Au // 'JGP1'
#define JIYU_GUARD_POLICY_VERSION 1u

// 策略位与 NeoJiYuTrainer/Features/Classroom/Data.py 的 GUARD_* 常量一一对应。
enum JiyuGuardFlags
{
    JIYU_GUARD_ANTI_MONITOR = 1u << 0,
    JIYU_GUARD_ANTI_CONTROL = 1u << 1,
    JIYU_GUARD_BLOCK_CLOSE = 1u << 2,
    JIYU_GUARD_BLOCK_TERMINATE = 1u << 3,
};

// reserved 字段的位含义（不占用结构体空间，仍为 16 字节）。
// 对齐上游 NeoJiYuTrainerHooks.cpp 的三个全局开关：forceKill / doNotShowVirusWindow
// / forceDisableWatchDog（上游第 88 行），并补一个"自动失联自杀"位。
enum JiyuGuardReservedFlags
{
    JIYU_GUARD_RESERVED_FORCE_KILL = 1u << 0,
    JIYU_GUARD_RESERVED_NO_VIRUS_WINDOW = 1u << 1,
    JIYU_GUARD_RESERVED_DISABLE_WATCHDOG = 1u << 2,
    // 保留位：显式爆破由 JiyuGuardBoom 导出直接触发，DLL 不再读取该位。
    JIYU_GUARD_RESERVED_AUTO_FORCE_KILL = 1u << 3,
    // 对应上游 AllowAllRunOp：置位后教师发起的进程与命令不再逐条询问。
    JIYU_GUARD_RESERVED_ALLOW_RUN = 1u << 4,
    // 对应上游 BandAllRunOp：置位后除白名单外静默拒绝教师启动的程序。
    JIYU_GUARD_RESERVED_BAND_ALL_RUN = 1u << 5,
    // 用户态自保护：在已注入的极域进程里拦截对本程序的结束操作。
    JIYU_GUARD_RESERVED_SELF_PROTECT = 1u << 6,
    // 仅自保护助手模式：只安装自保护所需的进程结束拦截钩子，不启用助手
    // 进程启动/关机/输入钩子子集，避免宿主自动注入助手时改变教师端行为。
    JIYU_GUARD_RESERVED_HELPER_SELF_PROTECT_ONLY = 1u << 7,
};

#pragma pack(push, 1)
struct JiyuGuardPolicy
{
    unsigned int magic;
    unsigned int version;
    unsigned int flags;
    // bit0 forceKill，bit1 doNotShowVirusWindow，bit2 forceDisableWatchDog，
    // bit3 autoForceKill，见 JiyuGuardReservedFlags。
    unsigned int reserved;
};
#pragma pack(pop)
