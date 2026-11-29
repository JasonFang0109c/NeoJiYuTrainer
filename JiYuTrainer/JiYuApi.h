// 内核驱动层的对外接口：与上游 JiYuTrainer 主程序里同名的一组函数一一对应。
//
// 上游把 DriverLoader.cpp / KernelUtils.cpp 直接编进主程序；
// 本项目主程序是 Python，所以把这层编成 DLL（JiYuTrainerX64.dll），
// 由 NeoJiYuTrainer/System/Windows/Kernel.py 用 ctypes 调用。
// 函数名、参数顺序与上游一致，只是加了 Jiyu 前缀并导出成 C 接口。
#pragma once

#ifdef __cplusplus
extern "C" {
#endif

// 返回 "1.0"。
__declspec(dllexport) const wchar_t* JiyuTrainerVersion(void);

// 指定驱动、ini、日志所在的目录；不调用时用 DLL 自身所在目录。
__declspec(dllexport) int JiyuTrainerInit(const wchar_t* dataDir);

// 对应 XLoadDriver：创建服务、启动驱动、打开设备句柄。
__declspec(dllexport) int JiyuDriverLoad(void);

// 对应 XUnLoadDriver：停止并删除服务。
__declspec(dllexport) int JiyuDriverUnload(void);

// 对应 XDriverLoaded：设备句柄是否已经打开。
__declspec(dllexport) int JiyuDriverReady(void);

// 对应 KFInstallSelfProtect。
__declspec(dllexport) int JiyuDriverSelfProtect(void);

// 对应 KFUnInstallSelfProtect。
__declspec(dllexport) int JiyuDriverUnloadSelfProtect(void);

// 对应 KForceKill：从内核结束进程，status 收 NTSTATUS。
__declspec(dllexport) int JiyuKernelKill(unsigned long pid, long* status);

// 对应 KFShutdown / KFReboot。
__declspec(dllexport) int JiyuKernelShutdown(void);
__declspec(dllexport) int JiyuKernelReboot(void);

// 关闭设备句柄，等价上游 XCloseDriverHandle。
__declspec(dllexport) void JiyuDriverClose(void);

#ifdef __cplusplus
}
#endif
