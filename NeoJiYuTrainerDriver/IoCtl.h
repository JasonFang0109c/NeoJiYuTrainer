// SPDX-License-Identifier: MIT
// JiyuGuard 驱动与用户态共用的 IOCTL 定义。
//
// 设备名、符号链接与 5 个功能码（0x800–0x804）由用户态与已签名产物依赖，
// 名称与数值都不能改；结构一律按 1 字节对齐，与 ctypes 侧布局保持一致。
#pragma once

/**
 * @file IoCtl.h
 * @brief JiyuGuard 驱动的设备名、功能码与请求结构。
 */

#include <devioctl.h>

#define JIYU_GUARD_DEVICE_NAME L"\\Device\\JiyuGuard"
#define JIYU_GUARD_SYMLINK_NAME L"\\??\\JiyuGuard"
#define JIYU_GUARD_DRIVER_VERSION 2u
#define JIYU_GUARD_STATUS_MONITOR_ACTIVE 0x1u

#define IOCTL_JIYU_GUARD_PROTECT \
    CTL_CODE(FILE_DEVICE_UNKNOWN, 0x800, METHOD_BUFFERED, FILE_ANY_ACCESS)
#define IOCTL_JIYU_GUARD_UNPROTECT \
    CTL_CODE(FILE_DEVICE_UNKNOWN, 0x801, METHOD_BUFFERED, FILE_ANY_ACCESS)
#define IOCTL_JIYU_GUARD_KILL \
    CTL_CODE(FILE_DEVICE_UNKNOWN, 0x802, METHOD_BUFFERED, FILE_ANY_ACCESS)
#define IOCTL_JIYU_GUARD_STATUS \
    CTL_CODE(FILE_DEVICE_UNKNOWN, 0x803, METHOD_BUFFERED, FILE_ANY_ACCESS)
#define IOCTL_JIYU_GUARD_CLEAR \
    CTL_CODE(FILE_DEVICE_UNKNOWN, 0x804, METHOD_BUFFERED, FILE_ANY_ACCESS)

#pragma pack(push, 1)
/** @brief 按进程号强杀的请求。
 *
 * ``create_time`` 是用户态读到的进程创建时间（FILETIME，100ns）；
 * 非 0 时驱动会比对该 PID 当前持有者的创建时间，避免 PID 复用导致误杀。
 * 旧版用户态只发前 8 字节，驱动会因长度不足拒绝；用户态与驱动需同版本。
 */
typedef struct _JIYU_GUARD_KILL_REQUEST
{
    unsigned int process_id;        /**< 目标进程号。 */
    unsigned int exit_code;         /**< 强杀后使用的退出码。 */
    unsigned long long create_time; /**< 进程创建时间；0 表示不校验。 */
} JIYU_GUARD_KILL_REQUEST;

/** @brief 驱动运行状态。 */
typedef struct _JIYU_GUARD_STATUS
{
    unsigned int version;         /**< 驱动协议版本。 */
    unsigned int protected_count; /**< 当前受保护的进程数。 */
    unsigned int callback_active; /**< 回调保护是否生效。 */
    unsigned int flags; /**< 状态标志：bit0 表示进程退出清理回调已生效。 */
} JIYU_GUARD_STATUS;
#pragma pack(pop)
