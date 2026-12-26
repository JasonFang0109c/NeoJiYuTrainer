# 内置原生 DLL

本目录包含 6 个 DLL、1 个辅助程序和上游许可。每组 DLL 各有 x64 和 x86 两个版本。

- `GuardX64.dll` / `GuardX86.dll` 来自 `NeoJiYuTrainerHooks/`（C++），负责课堂防护和广播窗口右键菜单。
- `NeoJiYuTrainerNetX64.dll` / `NeoJiYuTrainerNetX86.dll` 来自 `NeoJiYuTrainerNet/`（Rust），提供网络服务。各功能对原生库的依赖不同，缺失时的处理见[各项目要点](../../../Docs/Dev/Native.md#各项目要点)。
- `NeoJiYuTrainerHostX64.dll` / `NeoJiYuTrainerHostX86.dll` 来自 `NeoJiYuTrainerHost/`（Rust），负责无界面宿主、窗口管理和系统适配。`NeoJiYuTrainerInject32.exe` 是同一项目的 32 位辅助程序。
- [LICENSE-JiYuTrainer.txt](LICENSE-JiYuTrainer.txt) 是上游 JiYuTrainer 的 MIT 许可证原文。

各项目的 `Build.ps1` 将产物同步到本目录，`Pack/Packaging/NeoJiYuTrainer.spec` 负责收集。工具链、依赖和输出位置见[原生构建](../../../Docs/Dev/Native.md)。配置文件位于桌面端的 `Data/NeoJiYuTrainer.ini`。
