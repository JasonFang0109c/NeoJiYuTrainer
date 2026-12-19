# Windows 11 26H2 兼容性

[返回首页](../../README.md) 丨 [构建说明](Build.md) 丨 [原生构建](Native.md) 丨 [GUI 使用说明](../Usage/Gui.md)

26H2（内部版本 26300）收紧了内核驱动与提权相关策略。构建、分发与冒烟时按以下条目核对；程序不会自动修改系统策略，失败原因会写入日志与界面提示。

## Windows Driver Policy

- 26H2 内置 Windows Driver Policy：审核模式只记录事件，累计使用 250 小时并重启 3 次后转强制模式；强制模式只放行 WHCP 认证签名驱动与微软允许列表中的旧驱动，自签名测试驱动会被拒绝加载。
- 查询状态（管理员 PowerShell，依据 Microsoft Support《The Windows Driver Policy》）：

```powershell
$eval = (citool -lp -json | ConvertFrom-Json).Policies | Where-Object { $_.PolicyID -eq "784c4414-79f4-4c32-a6a5-f0fb42a51d0d" }
$enforced = (citool -lp -json | ConvertFrom-Json).Policies | Where-Object { $_.PolicyID -eq "8F9CB695-5D48-48D6-A329-7202B44607E3" }
if ($enforced.IsEnforced -and $enforced.IsAuthorized) { "enforced" } elseif ($eval.IsEnforced -and $eval.IsAuthorized) { "audit" } else { "absent" }
```

- 被拦截时事件日志 `Microsoft-Windows-CodeIntegrity/Operational` 记录 3076（审核）或 3077（阻止），事件中的 Policy ID 对应上述 GUID。程序在驱动启动失败时会查询同一命令并把状态附在提示后。
- 测试机需要关闭强制策略时，管理员执行 `CiTool.exe --remove-policy "{8F9CB695-5D48-48D6-A329-7202B44607E3}"` 后重启；2026 年 7 月以前更新的旧系统需先关闭 Secure Boot，从 EFI 分区删除同名 `.cip` 再恢复。此操作降低系统安全性，只在可丢弃测试机执行。
- 正式分发必须走 WHCP：EV 证书 + HLK 测试 + 硬件开发中心提交并由微软签名；测试签名仅用于隔离环境。

## Memory Integrity（HVCI）

- HVCI 要求内核驱动只从不可执行池分配内存。当前驱动不做内核内存分配；后续若新增分配，必须使用 `NonPagedPoolNx` 或 `ExAllocatePool2(POOL_FLAG_NON_PAGED, ...)`。
- 在开启“内存完整性”的 26H2 上冒烟：加载驱动并执行一次内核强杀；加载失败先看设备管理器与 CodeIntegrity 事件，排除签名与池类型问题。

## Smart App Control 与 Administrator Protection

- Smart App Control 会拦截未签名应用及 PyInstaller 释放的 DLL/PYD；开启 SAC 时双击 EXE 可能无反应，事件查看器有应用控制拦截记录。解决方式是给 EXE 与随包 PE 全量签名，或在测试机确认 SAC 状态后再决定是否关闭（关闭后通常需重置系统才能重新开启）。
- Administrator Protection 用独立管理员账户（SMAA）执行提权，标准用户与提权进程不共享 `%TEMP%` 与用户目录。产品流程不包含隐藏提权助手，需要管理员权限的操作应直接以管理员身份运行；首次提权可能需要 Windows Hello/PIN。
- 单实例键按登录会话 ID（`ProcessIdToSessionId`）生成，同一交互会话中的 SMAA 提权实例与标准用户实例共用同一键；本地套接字使用 `OtherAccessOption` 让另一账户也能唤醒已有窗口，跨会话仍按会话 ID 隔离。

## Qt 与界面

- 界面使用 PySide6 6.x 与 PySide6-Fluent-Widgets 1.11.3；26H2 尚未进入 Qt 官方 CI 矩阵。发布前在 26H2 实机冒烟：启动、切换全部页面、三种窗口材质、深浅主题、最大化/还原、多显示器与 150% 缩放。
- 亚克力由 `WindowEffect.py` 调用 qframelesswindow 的 `setAcrylicEffect`（`SetWindowCompositionAttribute` / `ACCENT_ENABLE_ACRYLICBLURBEHIND`）并配合玻璃区域实现；系统版本不满足时按设置回退纯色。运行期应用材质失败时函数返回 `False`，`WindowService` 记录 `WARNING` 并保持纯色背景。

## 内核特征码

- 未导出例程定位只验证了 19041–26100 的 `ntoskrnl` 形态；26H2 为 26300，若序言变化，`PspTerminateThreadByPointer` 解析可能失败。强杀仍先走进程句柄，只有句柄被拒绝时才依赖线程路径；线程路径不可用或漏扫时以失败结束，Python 侧 `kernel_kill` 得到失败结果。排查用 DebugView 或 WinDbg 查看 `JiyuGuard:` 开头的输出。
- 新增系统版本时先在虚拟机确认特征码解析成功，再更新 `NeoJiYuTrainerDriver/Src/UnExp.c` 注释与测试矩阵。

## 验证命令

本机 IP 报文自测与真实驱动冒烟脚本：

```powershell
.\.venv\Scripts\python.exe -B .\Scripts\TestLocalIp.py
.\.venv\Scripts\python.exe -B .\Scripts\TestDriver.py
```

`TestDriver.py` 安装驱动、验证自保护与内核强杀（含创建时间校验）后卸载；Secure Boot 开启或未开启测试签名时直接拒绝运行，不修改系统设置。只在启用了测试签名、关闭 Secure Boot 的隔离 Windows 机器上以管理员运行。

## 参考来源

- [Windows 11 release information — Microsoft Learn](https://learn.microsoft.com/en-us/windows/release-health/windows11-release-information)
- [The Windows Driver Policy — Microsoft Support](https://support.microsoft.com/en-US/Windows/Hardware/Drivers/the-windows-driver-policy)
- [Managing CI policies and tokens with CiTool — Microsoft Learn](https://learn.microsoft.com/en-us/windows/security/application-security/application-control/app-control-for-business/operations/citool-commands)
- [Implement HVCI-compatible code — Microsoft Learn](https://learn.microsoft.com/en-us/windows-hardware/drivers/driversecurity/implement-hvci-compatible-code)
- [Test App Signatures with Smart App Control — Microsoft Learn](https://learn.microsoft.com/en-us/windows/apps/develop/smart-app-control/test-your-app-with-smart-app-control)
- [Evolving the Windows User Model – Introducing Administrator Protection — Microsoft Community Hub](https://techcommunity.microsoft.com/blog/microsoft-security-blog/evolving-the-windows-user-model-%E2%80%93-introducing-administrator-protection/4370453)
- [Mica material — Microsoft Learn](https://learn.microsoft.com/en-us/windows/apps/design/style/mica) 丨 [DWM_SYSTEMBACKDROP_TYPE — Microsoft Learn](https://learn.microsoft.com/en-us/windows/win32/api/dwmapi/ne-dwmapi-dwm_systembackdrop_type)
