# Windows 11 26H2 兼容性

[返回首页](../../README.md) 丨 [构建说明](Build.md) 丨 [原生构建](Native.md) 丨 [GUI 使用说明](../Usage/Gui.md)

26H2（内部版本 26300）收紧了应用控制与提权相关策略。构建、分发与冒烟时按以下条目核对；程序不会自动修改系统策略，失败原因会写入日志与界面提示。

## Smart App Control 与 Administrator Protection

- Smart App Control 会拦截未签名应用及 PyInstaller 释放的 DLL/PYD；开启 SAC 时双击 EXE 可能无反应，事件查看器有应用控制拦截记录。解决方式是给 EXE 与随包 PE 全量签名，或在测试机确认 SAC 状态后再决定是否关闭（关闭后通常需重置系统才能重新开启）。
- Administrator Protection 用独立管理员账户（SMAA）执行提权，标准用户与提权进程不共享 `%TEMP%` 与用户目录。产品流程不包含隐藏提权助手，需要管理员权限的操作应直接以管理员身份运行；首次提权可能需要 Windows Hello/PIN。
- 单实例键按登录会话 ID（`ProcessIdToSessionId`）生成，同一交互会话中的 SMAA 提权实例与标准用户实例共用同一键；本地套接字使用 `OtherAccessOption` 让另一账户也能唤醒已有窗口，跨会话仍按会话 ID 隔离。

## Qt 与界面

- 界面使用 PySide6 6.x 与 PySide6-Fluent-Widgets 1.11.3；26H2 尚未进入 Qt 官方 CI 矩阵。发布前在 26H2 实机冒烟：启动、切换全部页面、三种窗口材质、深浅主题、最大化/还原、多显示器与 150% 缩放。
- 亚克力由 `WindowEffect.py` 调用 qframelesswindow 的 `setAcrylicEffect`（`SetWindowCompositionAttribute` / `ACCENT_ENABLE_ACRYLICBLURBEHIND`）并配合玻璃区域实现；系统版本不满足时按设置回退纯色。运行期应用材质失败时函数返回 `False`，`WindowService` 记录 `WARNING` 并保持纯色背景。

## 验证命令

本机 IP 报文自测：

```powershell
.\.venv\Scripts\python.exe -B .\Scripts\TestLocalIp.py
```

脚本自动选择本机局域网地址，在系统分配的空闲端口依次验证文本消息、远程命令、重启、关机、注销与连续发送，无需安装学生端；可用 `--target 127.0.0.1`、`--repeat`、`--port` 调整。

## 参考来源

- [Windows 11 release information — Microsoft Learn](https://learn.microsoft.com/en-us/windows/release-health/windows11-release-information)
- [Test App Signatures with Smart App Control — Microsoft Learn](https://learn.microsoft.com/en-us/windows/apps/develop/smart-app-control/test-your-app-with-smart-app-control)
- [Evolving the Windows User Model – Introducing Administrator Protection — Microsoft Community Hub](https://techcommunity.microsoft.com/blog/microsoft-security-blog/evolving-the-windows-user-model-%E2%80%93-introducing-administrator-protection/4370453)
- [Mica material — Microsoft Learn](https://learn.microsoft.com/en-us/windows/apps/design/style/mica) 丨 [DWM_SYSTEMBACKDROP_TYPE — Microsoft Learn](https://learn.microsoft.com/en-us/windows/win32/api/dwmapi/ne-dwmapi-dwm_systembackdrop_type)
