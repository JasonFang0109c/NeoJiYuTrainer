// 与上游 NeoJiYuTrainerDriver/IoStructs.h 同名的 IOCTL 入参结构。
//
// 布局照上游原样：不打包，按自然对齐排布，sizeof 为 8 字节
// （BOOLEAN + BOOLEAN + 2 字节填充 + ULONG）。用户态 ctypes 侧对应
// c_ubyte, c_ubyte, c_uint 且不做紧凑打包，否则 systemVersion 会错位。
//
// 上游这个头会为 C 用户态准备 Windows.h；本项目的用户态是 Python ctypes，
// 没有 C 侧包含者，所以这里只依赖内核自带的 ntdef.h，不引入 Windows.h，
// 避免内核编译时被用户态头污染。
#pragma once

// 用户态（DriverLoader/KernelUtils）也会包含这个头。winnt.h 已经定义过
// 同一批类型时不能再引 ntdef.h，否则会撞出 _LARGE_INTEGER 之类的重定义。
#if !defined(_WINNT_)
#include <ntdef.h>
#endif

typedef struct tag_JDRV_INITPARAM
{
    BOOLEAN IsWin7;
    BOOLEAN IsWinXP;
    ULONG systemVersion;
} JDRV_INITPARAM, *PJDRV_INITPARAM;