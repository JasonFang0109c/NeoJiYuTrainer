// 无界面原生宿主的对外接口：与上游 JiYuTrainer 主程序里的课堂助手函数对应。
//
// 上游把 TrainerWorker.cpp 直接编进主程序；本项目主程序是 Python，所以把这层
// 编成 DLL（NeoJiYuTrainerHostX64.dll），由 Features/Classroom/Native.py 调用。
// 函数名、参数顺序与上游一致，只是加了 Jiyu 前缀并导出成 C 接口。
// 上游的 DriverLoader.cpp / KernelUtils.cpp（旧设备名 JKRK、只支持 32 位）
// 已删除；内核强杀统一走本项目 DriverLoader.py 的 JiyuGuard 设备。
#pragma once

#ifdef __cplusplus
extern "C"
{
#endif

// 返回 "1.0"。
__declspec(dllexport) const wchar_t* __stdcall JiyuTrainerVersion(void);

// 指定 ini、日志所在的目录；不调用时用 DLL 自身所在目录。
__declspec(dllexport) int __stdcall JiyuTrainerInit(const wchar_t* dataDir);

// 指定注入学生端用的 Hook DLL，必须是完整路径。
__declspec(dllexport) void __stdcall JiyuTrainerSetHookerPath(const wchar_t* dllPath);

// 课堂助手：对应上游 TrainerWorkerInternal。Init 只建宿主并初始化，
// Start 才开始两秒一次的探测与注入；Python 用自己的注入方式时先 Init，
// 注入成功后 Attach 登记 PID，再 Start，避免宿主重复注入。
__declspec(dllexport) int __stdcall JiyuClassroomInit(const wchar_t* dataDir,
                                                      const wchar_t* hooker);
__declspec(dllexport) int __stdcall JiyuClassroomStart(void);
__declspec(dllexport) int __stdcall JiyuClassroomAttach(unsigned long pid);
__declspec(dllexport) void __stdcall JiyuClassroomDetach(void);
// 把主程序路径与 INI 路径发给注入端，对应上游 hk:path / hk:inipath。
__declspec(dllexport) int __stdcall JiyuClassroomAnnounce(void);
// 重新读取 Data/NeoJiYuTrainer.ini 里的课堂助手设置。
__declspec(dllexport) int __stdcall JiyuClassroomReloadSettings(void);
__declspec(dllexport) int __stdcall JiyuClassroomStop(void);
__declspec(dllexport) int __stdcall JiyuClassroomRunning(void);
__declspec(dllexport) long __stdcall JiyuClassroomStudentPid(void);
// 对应上游 currentControlled：宿主是否已经控制学生端（注入端回报成功）。
__declspec(dllexport) int __stdcall JiyuClassroomControlled(void);
__declspec(dllexport) int __stdcall JiyuClassroomKill(void);
__declspec(dllexport) int __stdcall JiyuClassroomRerun(void);
// 对应上游 SwitchFakeFull：翻转假全屏，返回翻转后的状态。
__declspec(dllexport) int __stdcall JiyuClassroomFakeFull(void);
__declspec(dllexport) int __stdcall JiyuHotkeyToKeyCode(int code,
                                                        unsigned int* modifiers,
                                                        unsigned int* key);
__declspec(dllexport) int __stdcall JiyuHotkeyRegister(int id, unsigned int modifiers,
                                                       unsigned int key);
__declspec(dllexport) int __stdcall JiyuHotkeyUnregister(int id);
__declspec(dllexport) int __stdcall JiyuHotkeyTake(void);
// 启动上游窗口扫描/修复，并按 AutoGuard 自动注入学生端；AutoGuard 关闭时
// 仅保留窗口扫描与修复。窗口修复因此不依赖课堂防护是否开启。
__declspec(dllexport) int __stdcall JiyuClassroomWatch(void);
// 把 Python 的通知回调交给宿主；黑屏提示与右键菜单置顶通知直接在当前
// 进程内调用，对应上游宿主直接回调主窗口。
__declspec(dllexport) int __stdcall JiyuClassroomSetNotifyCallback(void* callback);
__declspec(dllexport) int __stdcall JiyuClassroomSetInterval(int ms);
__declspec(dllexport) int __stdcall JiyuClassroomStudentPath(const wchar_t* fullPath);
__declspec(dllexport) int __stdcall JiyuClassroomUnloadVirus(void);
__declspec(dllexport) int __stdcall JiyuClassroomUnloadNetFilter(void);
// force 为 0 时读 UninstallPasswd，为 1 时按上游 Knock1 重新解密。
__declspec(dllexport) int __stdcall JiyuClassroomPassword(int force, wchar_t* buffer,
                                                          int capacity);
__declspec(dllexport) void __stdcall JiyuClassroomClose(void);

#ifdef __cplusplus
}
#endif
