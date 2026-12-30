# Windows 11 26H2 兼容性

[返回首页](../../README.md) 丨 [构建说明](Build.md) 丨 [原生构建](Native.md) 丨 [GUI 使用说明](../Usage/Gui.md)

在 Windows 11 26H2（内部版本 26300）上验证时，先记录系统版本和已启用的安全功能。若程序在启动前就被系统拦截，应用日志可能为空。

## Smart App Control 与 Administrator Protection

- **智能应用控制（SAC）** 可能拦截 EXE 或 PyInstaller 解包的 DLL、PYD。双击无响应时，先查 Windows 安全中心和事件查看器中的应用控制记录。分发前核对主程序及随包二进制文件的签名。
- **SAC 恢复条件** 已安装近期 Windows 更新且设备支持时，可在 Windows 安全中心重新启用 SAC。具体以设备可用选项和[微软常见问题](https://support.microsoft.com/en-us/windows/security/threat-malware-protection/smart-app-control-frequently-asked-questions)为准。
- **管理员保护** 启用后，系统通过独立的系统管理管理员账户（SMAA）执行提权操作，可能要求 Windows Hello 或 PIN。两个账户的用户目录和 `%TEMP%` 可能不同。
- **单实例** `Gui/Application.py` 用 `ProcessIdToSessionId` 生成会话键，通过 `OtherAccessOption` 允许跨账户唤醒。同一登录会话共用窗口，切换运行权限前先退出原实例。不同会话彼此独立。

## Qt 与界面

- PySide6 和 Fluent Widgets 的版本见 [`uv.lock`](../../uv.lock)。发布前在 26H2 实机检查启动、各页面、深浅主题、最大化与还原、多显示器及 150% 缩放。
- 分别检查云母、亚克力和纯色。`Gui/WindowEffect.py` 通过 qframelesswindow 的 `setMicaEffect` 和 `setAcrylicEffect` 应用材质。
- 云母和亚克力仅在 Windows 11（build 22000+）提供；Windows 10 上两项置灰并回退纯色。亚克力在 Windows 10 依赖未公开的 `SetWindowCompositionAttribute`，存在窗口表面不透明和拖动卡顿问题，不再启用。
- 系统不支持的选项会置灰。运行时应用失败返回 `False` 时，`WindowService` 记录 `WARNING`，清除材质并恢复不透明底色。

## 验证命令

本机 IP 报文自测见[开发与验证](Contributing.md#本机-ip-自测)。

## 参考来源

- [Windows 11 release information — Microsoft Learn](https://learn.microsoft.com/en-us/windows/release-health/windows11-release-information)
- [Test App Signatures with Smart App Control — Microsoft Learn](https://learn.microsoft.com/en-us/windows/apps/develop/smart-app-control/test-your-app-with-smart-app-control)
- [Evolving the Windows User Model – Introducing Administrator Protection — Microsoft Community Hub](https://techcommunity.microsoft.com/blog/microsoft-security-blog/evolving-the-windows-user-model-%E2%80%93-introducing-administrator-protection/4370453)
- [Mica material — Microsoft Learn](https://learn.microsoft.com/en-us/windows/apps/design/style/mica) 丨 [DWM_SYSTEMBACKDROP_TYPE — Microsoft Learn](https://learn.microsoft.com/en-us/windows/win32/api/dwmapi/ne-dwmapi-dwm_systembackdrop_type)
