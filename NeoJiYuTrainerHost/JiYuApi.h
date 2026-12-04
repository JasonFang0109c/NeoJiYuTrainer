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
__declspec(dllexport) const wchar_t* JiyuTrainerVersion(void);

// 指定 ini、日志所在的目录；不调用时用 DLL 自身所在目录。
__declspec(dllexport) int JiyuTrainerInit(const wchar_t* dataDir);

// 指定注入学生端用的 Hook DLL，必须是完整路径。
__declspec(dllexport) void JiyuTrainerSetHookerPath(const wchar_t* dllPath);

// 课堂助手：对应上游 TrainerWorkerInternal。Init 只建宿主并初始化，
// Start 才开始两秒一次的探测与注入；Python 用自己的注入方式时先 Init，
// 注入成功后 Attach 登记 PID，再 Start，避免宿主重复注入。
__declspec(dllexport) int JiyuClassroomInit(const wchar_t* dataDir,
                                            const wchar_t* hooker);
__declspec(dllexport) int JiyuClassroomStart(void);
__declspec(dllexport) int JiyuClassroomAttach(unsigned long pid);
__declspec(dllexport) void JiyuClassroomDetach(void);
// 把主程序路径与 INI 路径发给注入端，对应上游 hk:path / hk:inipath。
__declspec(dllexport) int JiyuClassroomAnnounce(void);
// 重新读取 Data/NeoJiYuTrainer.ini 里的课堂助手设置。
__declspec(dllexport) int JiyuClassroomReloadSettings(void);
__declspec(dllexport) int JiyuClassroomStop(void);
__declspec(dllexport) int JiyuClassroomRunning(void);
__declspec(dllexport) long JiyuClassroomStudentPid(void);
__declspec(dllexport) int JiyuClassroomKill(void);
__declspec(dllexport) int JiyuClassroomRerun(void);
__declspec(dllexport) int JiyuClassroomFakeFull(int enable);
__declspec(dllexport) int JiyuHotkeyToKeyCode(int code, unsigned int* modifiers,
                                              unsigned int* key);
__declspec(dllexport) int JiyuHotkeyRegister(int id, unsigned int modifiers,
                                             unsigned int key);
__declspec(dllexport) int JiyuHotkeyUnregister(int id);
__declspec(dllexport) int JiyuHotkeyTake(void);
__declspec(dllexport) int JiyuClassroomRepairWindows(void);
__declspec(dllexport) int JiyuClassroomSetInterval(int ms);
__declspec(dllexport) int JiyuClassroomTakeWindowCount(void);
__declspec(dllexport) int JiyuClassroomTopmost(int enable);
__declspec(dllexport) int JiyuClassroomStudentPath(const wchar_t* fullPath);
__declspec(dllexport) int JiyuClassroomUnloadVirus(void);
__declspec(dllexport) int JiyuClassroomUnloadNetFilter(void);
// force 为 0 时读 UninstallPasswd，为 1 时按上游 Knock1 重新解密。
__declspec(dllexport) int JiyuClassroomPassword(int force, wchar_t* buffer,
                                                int capacity);
__declspec(dllexport) void JiyuClassroomClose(void);

#ifdef __cplusplus
}
#endif
