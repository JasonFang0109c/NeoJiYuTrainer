// 课堂窗口：注入学生端后按上游 NeoJiYuTrainerHooks 的判定改窗口样式与 Z 序。
//
// 与 Hooks.cpp 的分工：那边负责防护（拦截监视、控制、关窗、杀进程），这里
// 负责广播窗口与黑屏窗口的修复、假全屏、置顶，对应上游
// NeoJiYuTrainerHost/TrainerWorker.cpp 的 FixWindow / FakeFull / ManualTop。
//
// 桌面端与 DLL 通过命名共享内存交换数据，名字见 JiyuWindowSharedName()：
// 桌面端先创建映射，DLL 注入后打开同一块内存读写，避免跨进程传结构体指针。
#pragma once

#include <windows.h>

#ifdef __cplusplus
extern "C" {
#endif

// 一次最多记录多少个窗口；上游只关心广播与黑屏窗口，这个上限足够。
#define JIYU_WINDOW_MAX 32
// 窗口标题缓冲，与上游 MAX_PATH 级别的长度一致。
#define JIYU_WINDOW_TITLE 128
// 共享区头长度，保持 8 字节对齐，后面的记录可以直接按结构体读取。
#define JIYU_WINDOW_HEADER_SIZE 28

// 窗口种类，取值与桌面端 Windows.py 的 KIND_* 常量一致。
#define JIYU_WINDOW_KIND_OTHER 0
#define JIYU_WINDOW_KIND_BROADCAST 1
#define JIYU_WINDOW_KIND_BLACK 2
#define JIYU_WINDOW_KIND_FULLSCREEN 3

// 单条窗口记录。字段顺序改动必须同步 Windows.py 的 _WindowRecord。
typedef struct JiyuWindowRecord {
    unsigned __int64 hwnd;
    wchar_t title[JIYU_WINDOW_TITLE];
    int kind;
    int visible;
    int fullscreen;
    int topmost;
    int sizable;
} JiyuWindowRecord;

// 共享区头。命令字段由桌面端写，count 由 DLL 写。
typedef struct JiyuWindowHeader {
    volatile LONG allow_top;   // 1 表示允许广播窗口保持置顶
    volatile LONG hide_black;  // 1 表示把黑屏窗口缩到角落并隐藏
    volatile LONG topmost;     // 手动置顶的开关，供 JiyuWindowSetTopmost 读取
    volatile LONG fake_full;   // 假全屏开关，供 JiyuWindowSetFakeFull 读取
    volatile LONG include_fullscreen;  // 1 表示把铺满屏幕的其它窗口一起处理
    volatile LONG count;       // DLL 写入的窗口数量
    volatile LONG capacity;    // 记录区容量，恒为 JIYU_WINDOW_MAX
} JiyuWindowHeader;

// 共享区总长度，桌面端按这个尺寸创建映射。
#define JIYU_WINDOW_SHARED_SIZE \
    (JIYU_WINDOW_HEADER_SIZE + JIYU_WINDOW_MAX * (int)sizeof(JiyuWindowRecord))

// 共享区名字：Local\JiyuGuardWindow_<pid>。
void JiyuWindowSharedName(wchar_t* buffer, int length, unsigned long pid);

// 以下导出都返回本次处理的窗口数量，0 表示没有可处理的窗口。
__declspec(dllexport) const char* JiyuWindowVersion(void);
__declspec(dllexport) int JiyuWindowRefresh(void);
__declspec(dllexport) int JiyuWindowRepair(void);
__declspec(dllexport) int JiyuWindowSetTopmost(void);
__declspec(dllexport) int JiyuWindowSetFakeFull(void);

// 假全屏状态，Hooks.cpp 的窗口定位钩子按它决定是否放行极域的全屏请求。
extern volatile LONG g_jiyu_fake_full;

// 供窗口子类化与菜单使用：绕过本 DLL 自己的 SetWindowPos/MoveWindow 钩子，
// 直接调用 user32 的原函数；GuardIsLocked 读入 Hooks.cpp 的锁定状态。
bool GuardSendHostMessage(const wchar_t* text);
bool GuardIsLocked();
BOOL GuardTrueSetWindowPos(HWND hwnd, HWND insert_after, int x, int y, int cx,
                           int cy, UINT flags);
BOOL GuardTrueMoveWindow(HWND hwnd, int x, int y, int cx, int cy, BOOL repaint);

#ifdef __cplusplus
}
#endif
