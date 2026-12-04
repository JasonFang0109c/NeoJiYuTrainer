// 课堂窗口：注入学生端后按上游 NeoJiYuTrainerHooks 的判定改窗口样式与 Z 序。
//
// 与 Hooks.cpp 的分工：那边负责防护（拦截监视、控制、关窗、杀进程），这里
// 负责广播窗口与黑屏窗口的修复、假全屏、置顶，对应上游
// NeoJiYuTrainerHost/TrainerWorker.cpp 的 FixWindow / FakeFull / ManualTop。
//
// 桌面端与 DLL 通过命名共享内存交换数据，名字见 JiyuWindowSharedName()：
// 桌面端先创建映射，DLL 注入后打开同一块内存读写，避免跨进程传结构体指针。
#pragma once

/**
 * @file NeoJiYuTrainerHooks.h
 * @brief 课堂窗口 DLL 的共享内存布局与 C 导出接口。
 */

#include <windows.h>

#ifdef __cplusplus
extern "C"
{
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
/** @brief 一条课堂窗口记录。 */
typedef struct JiyuWindowRecord
{
    unsigned __int64 hwnd;            /**< 窗口句柄。 */
    wchar_t title[JIYU_WINDOW_TITLE]; /**< 窗口标题，含结尾 NUL。 */
    int kind;                         /**< JIYU_WINDOW_KIND_* 类型。 */
    int visible;                      /**< 窗口当前是否可见。 */
    int fullscreen;                   /**< 是否铺满屏幕。 */
    int topmost;                      /**< 是否处于置顶状态。 */
    int sizable;                      /**< 是否允许调整大小。 */
} JiyuWindowRecord;

/** @brief 桌面端与 DLL 共享区的头部。 */
typedef struct JiyuWindowHeader
{
    volatile LONG allow_top;  /**< 1 表示允许广播窗口保持置顶。 */
    volatile LONG hide_black; /**< 1 表示把黑屏窗口缩到角落并隐藏。 */
    volatile LONG topmost;    /**< 手动置顶开关。 */
    volatile LONG fake_full;  /**< 假全屏开关。 */
    volatile LONG include_fullscreen; /**< 1 表示把铺满屏幕的其它窗口一起处理。 */
    volatile LONG count;              /**< DLL 写入的窗口数量。 */
    volatile LONG capacity; /**< 记录区容量，恒为 JIYU_WINDOW_MAX。 */
} JiyuWindowHeader;

// 共享区总长度，桌面端按这个尺寸创建映射。
#define JIYU_WINDOW_SHARED_SIZE \
    (JIYU_WINDOW_HEADER_SIZE + JIYU_WINDOW_MAX * (int)sizeof(JiyuWindowRecord))

/**
 * @brief 拼出当前进程的窗口共享区名字。
 * @param buffer 接收缓冲区。
 * @param length buffer 的字符数。
 * @param pid    学生端进程号。
 * @note 结果形如 Local\\JiyuGuardWindow_<pid>。
 */
void JiyuWindowSharedName(wchar_t* buffer, int length, unsigned long pid);

/**
 * @brief 返回课堂窗口 DLL 的版本号。
 * @return 指向静态字符串的指针，调用方不要释放。
 */
__declspec(dllexport) const char* JiyuWindowVersion(void);

/**
 * @brief 重新枚举窗口并写回共享区。
 * @return 本次处理的窗口数量；0 表示没有可处理的窗口。
 */
__declspec(dllexport) int JiyuWindowRefresh(void);

/**
 * @brief 按共享区的窗口记录修复窗口样式与 Z 序。
 * @return 本次处理的窗口数量；0 表示没有可处理的窗口。
 */
__declspec(dllexport) int JiyuWindowRepair(void);

/**
 * @brief 按共享区开关切换广播窗口置顶。
 * @return 本次处理的窗口数量；0 表示没有可处理的窗口。
 */
__declspec(dllexport) int JiyuWindowSetTopmost(void);

/**
 * @brief 按共享区开关切换假全屏。
 * @return 本次处理的窗口数量；0 表示没有可处理的窗口。
 */
__declspec(dllexport) int JiyuWindowSetFakeFull(void);

// 假全屏状态，Hooks.cpp 的窗口定位钩子按它决定是否放行极域的全屏请求。
extern volatile LONG g_jiyu_fake_full;

// 供窗口子类化与菜单使用：绕过本 DLL 自己的 SetWindowPos/MoveWindow 钩子，
// 直接调用 user32 的原函数；GuardIsLocked 读入 Hooks.cpp 的锁定状态。
bool GuardSendHostMessage(const wchar_t* text);
bool GuardIsLocked();
BOOL GuardTrueSetWindowPos(HWND hwnd, HWND insert_after, int x, int y, int cx, int cy,
                           UINT flags);
BOOL GuardTrueMoveWindow(HWND hwnd, int x, int y, int cx, int cy, BOOL repaint);

#ifdef __cplusplus
}
#endif
