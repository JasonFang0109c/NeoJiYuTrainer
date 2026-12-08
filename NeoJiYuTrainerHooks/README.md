# 课堂防护原生组件(NeoJiYuTrainerHooks)

本目录对应 JiYuTrainer 上游的 `NeoJiYuTrainerHooks` 工程,是独立的原生项目边界:只放课堂防护 DLL、课堂窗口修复、广播窗口菜单的 C++ 源码,不依赖 Python 代码即可编译。

`Hooks.dll` 是课堂助手的可选进程内防护模块，提供五类窄接口拦截与一个广播窗口菜单：

- 阻止屏幕监视：伪造桌面窗口、桌面 DC 与显示 DC，拒绝 JPEG 编码、桌面切换与关闭桌面合成。
- 阻止远程控制：拦截低级鼠标、键盘、CBT 钩子与 `SendInput`/`mouse_event`，拒绝极域键鼠与网络过滤驱动句柄。
- 禁止关闭窗口：拒绝其它进程发来的 `WM_CLOSE` / `WM_DESTROY`，并拦截关闭菜单与 `CS_NOCLOSE` 清除。
- 禁止结束进程：拒绝其它进程对本进程调用 `TerminateProcess`。
- 监控远程命令：拦截 `CreateProcessW/A`、`WinExec` 与 `ExitWindowsEx`，在被控进程内弹出确认窗口；同一时刻只显示一个对话框，30 秒无人处理会自动按拒绝收尾。
- 运行白名单：确认窗口的“允许全部运行”会写入主程序目录的 `JiYuKillerOpWhiteList.txt`（拿不到主程序路径时退回 DLL 同目录），下次启动自动放行。
- 广播窗口右键菜单：在注入进程内子类化标题含“广播/演示/共享”的窗口，提供全屏、还原、置顶与关闭。
- 课堂窗口：`NeoJiYuTrainerHooks.cpp` 在注入进程内枚举窗口，按上游 `FixWindow` 的规则取消置顶、补上标题栏与边框、把黑屏窗口挪走并隐藏，以及 `FakeFull` 的铺满屏幕与恢复，并把结果写进 `Local\JiyuGuardWindow_<pid>` 共享内存，供桌面端读取；共享内存头里的五个开关（允许置顶、隐藏黑屏、置顶、假全屏、把铺满屏幕的其它窗口一起处理）也由 DLL 读走，桌面端只负责写。

策略通过命名共享内存 `Local\JiyuGuardPolicy_<pid>` 传递，Python 侧见
`NeoJiYuTrainer/System/Windows/Guard.py`；窗口记录与开关放在
`Local\JiyuGuardWindow_<pid>`，布局见 `NeoJiYuTrainerHooks.h`，Python 侧见
`NeoJiYuTrainer/Features/Classroom/Windows.py`。DLL 不安装驱动、不写注册表、不改系统设置，
卸载时恢复全部钩子并释放自身。

## 注入目标与模式

- 允许的宿主映像名：`StudentMain.exe`、`StudentMain64.exe`、`MasterHelper.exe`、`ProcHelper64.exe`。四者都要求可执行文件同目录存在 `LibTDMaster.dll`，否则安装返回 `-2`。
- 学生端模式安装完整防护、状态窗、右键菜单、看门狗与窗口扫描；助手模式只安装上游 `VirusModeMaster` 对应的关机、进程启动与输入钩子子集，不创建状态窗、菜单、看门狗或伪桌面。
- 助手模式卸载时不发送 `hkb:quit`，`JiyuGuardBoom` 返回 0，避免杀掉教师的 `MasterHelper.exe`/`ProcHelper64.exe`。
- 修改本目录源码后必须重新编译 x86/x64 并同步到 `NeoJiYuTrainer/Resources/Native/`；只改 Python 不会让助手模式生效。

## 构建

需要 Windows x64 环境中的 MSVC 与 Windows SDK。仓库开发环境把这些编译器放在容器里，宿主机不安装，容器名固定为 `jiyu-native`：

```powershell
powershell -ExecutionPolicy Bypass -File .\NeoJiYuTrainerHooks\Build.ps1
```

容器怎么来：镜像由 `Pack/Dockerfile.native` 定义，容器参数写在根目录 `compose.yaml`。第一次要先构建镜像，15–20 分钟；之后每次只需 `docker compose up -d`，再跑上面的构建命令：

```powershell
$env:DOCKER_BUILDKIT='0'
docker build --isolation hyperv -t jiyu/native-build:ltsc2022 -f Pack/Dockerfile.native .
docker compose up -d
```

镜像里没有 Python，构建脚本仍由宿主机的 PowerShell 执行，进容器只为调用 `Build.bat`。

脚本在容器 `jiyu-native` 内分别执行 `Build.bat x64` 与 `Build.bat x86`，产物
写入 `Build/Native/Hooks/`。把 `GuardX64.dll` 与 `GuardX86.dll` 复制到
`NeoJiYuTrainer/Resources/Native/` 后重新打包 EXE。

构建脚本只产出两个 DLL，不再编译自测程序。

## 第三方代码

- `Mhook/`：Copyright 2007-2008 Marton Anka，MIT 许可证。
- `DisasmLib/`：Copyright 2004 Matt Conover，随 JiYuTrainer 以 MIT 许可证分发。
- 上游项目：JiYuTrainer，Copyright 2019 Mengyu，MIT 许可证，见
  `NeoJiYuTrainer/Resources/Native/LICENSE-JiYuTrainer.txt`。
