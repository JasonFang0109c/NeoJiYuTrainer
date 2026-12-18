// SPDX-License-Identifier: MIT
//! 与上游 `AppPublic.h` 对应的宿主公共定义。
//!
//! Python 取代上游主程序后，宿主只保留课堂助手真正需要的路径编号与回调接口。

use windows_sys::Win32::Foundation::HWND;

/// 配置文件部件编号，与上游 `PART_*` 保持一致。
pub const PART_INI: i32 = -1;
/// 主程序部件编号，对应完整路径。
pub const PART_MAIN: i32 = 0;
/// 日支部件编号，对应 `Log\Host.log`。
pub const PART_LOG: i32 = 1;
/// 注入端 DLL 部件编号。
pub const PART_HOOKER: i32 = 3;
/// 驱动部件编号。
pub const PART_DRIVER: i32 = 4;

/// 课堂助手向宿主回传事件的最小回调接口。
///
/// 上游通过界面对象分发窗口状态；本项目没有界面线程，只保留对 Python
/// 可见的 PID、置顶、黑屏与简单消息四类事件。
pub trait WorkerCallbacks {
    /// 宿主隐藏窗口句柄，定时器与消息通道都依附于它。
    fn main_hwnd(&self) -> HWND;
    /// 学生端进程号发生变化时更新全局缓存。
    fn on_update_student_pid(&self, pid: u32);
    /// 注入端请求保持广播窗口置顶。
    fn on_allow_gb_top(&self);
    /// 发现黑屏窗口时通知界面。
    fn on_resolve_black_screen(&self);
    /// 转发注入成功/失败与解锁结果等简单文本。
    fn on_simple_message(&self, text: &[u16]);
}
