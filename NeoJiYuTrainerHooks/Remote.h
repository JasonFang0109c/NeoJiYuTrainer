// 远程命令逐条允许：DLL 与 Python 共用的共享内存布局。
//
// 学生端进程里的 CreateProcessW/A、WinExec 钩子把命令写入空闲槽位，状态置为
// PENDING；桌面端轮询后写 ALLOW 或 DENY。钩子最多等待 30 秒，超时按拒绝处理。
#pragma once

#include <windows.h>

#define JIYU_GUARD_REMOTE_MAGIC 0x3152474Au  // 'JGR1'
#define JIYU_GUARD_REMOTE_VERSION 2u
#define JIYU_GUARD_REMOTE_SLOTS 32u
#define JIYU_GUARD_REMOTE_COMMAND_CHARS 1024u

enum JiyuGuardRemoteState {
    JIYU_GUARD_REMOTE_EMPTY = 0,
    JIYU_GUARD_REMOTE_PENDING = 1,
    JIYU_GUARD_REMOTE_ALLOW = 2,
    JIYU_GUARD_REMOTE_DENY = 3,
    // 写入命令内容的过渡态：先占槽，写完再发布 PENDING，避免桌面端读到
    // 上一条命令或半截内容。
    JIYU_GUARD_REMOTE_RESERVED = 4,
};

#pragma pack(push, 1)
struct JiyuGuardRemoteHeader {
    unsigned int magic;
    unsigned int version;
    unsigned int slots;
    unsigned int reserved;
};

struct JiyuGuardRemoteEntry {
    volatile LONG state;
    unsigned int process_id;
    unsigned int command_length;
    wchar_t command[JIYU_GUARD_REMOTE_COMMAND_CHARS];
    // 请求代号：桌面端写回的允许/拒绝必须与当前代号一致，避免超时复用
    // 槽位后把旧对话框的决定写给新命令。
    unsigned int generation;
    // 桌面端回写决定时一并写入的代号；DLL 只接受与当前 generation 相同的
    // ALLOW/DENY，防止旧对话框的决定落到新请求上。
    unsigned int resolve_generation;
};
#pragma pack(pop)

inline unsigned int JiyuGuardRemoteSize() {
    return static_cast<unsigned int>(sizeof(JiyuGuardRemoteHeader) +
                                     sizeof(JiyuGuardRemoteEntry) *
                                         JIYU_GUARD_REMOTE_SLOTS);
}

// 看门狗心跳：名字 Local\JiyuGuardHeartbeat_<pid>，16 字节定长。
//
// DLL 安装时 counter 置 1，此后每 6666 ms 加一（对齐上游 TIMER_WATCH_DOG_SRV 的
// wcd 计数节奏），到 32768 回到 1；0 只表示心跳已停止（卸载或看门狗被关闭）。
// Python 侧轮询 counter 是否在变，即可判断 DLL 是否还活着。
// reserved 由 Python 写：0 正常，1 已判定失联（DLL 看到 1 且在 forceKill 位
// 有效时自杀，见 JiyuGuardBoom）。
#define JIYU_GUARD_HEARTBEAT_MAGIC 0x3148474Au  // 'JGH1'
#define JIYU_GUARD_HEARTBEAT_VERSION 1u
#define JIYU_GUARD_HEARTBEAT_OK 0u
#define JIYU_GUARD_HEARTBEAT_LOST 1u

#pragma pack(push, 1)
struct JiyuGuardHeartbeat {
    unsigned int magic;
    unsigned int version;
    volatile LONG counter;
    unsigned int reserved;
};
#pragma pack(pop)

// 旧名保留，避免改到已有调用点。
typedef JiyuGuardHeartbeat JiyuGuardHeartbeatHeader;
