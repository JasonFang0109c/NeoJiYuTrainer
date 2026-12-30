# CLI 使用说明

[返回首页](../../README.md) 丨 [GUI 使用说明](Gui.md) 丨 [使用示例](#使用示例)

完整版和纯 CLI 版都支持本文命令。无参数时，完整版打开图形界面，纯 CLI 版显示帮助。

- 完整版文件名为 `NeoJiYuTrainer-v<显示版本>.exe`，纯 CLI 版为 `NeoJiYuTrainer_Cli-v<显示版本>.exe`。
- 正式版另提供 `NeoJiYuTrainer.exe` 和 `NeoJiYuTrainer_Cli.exe`。调试版在 `.exe` 前加 `_debug`，固定从 `DEBUG` 级别开始记录日志。

> 仅用于已获授权的教学环境测试与安全研究。CLI 不显示须知，GUI 首次启动需确认[使用须知](Gui.md#快速开始)。

## 运行环境与终端

- 在 Windows 10/11 上直接运行 EXE。运行源码时，先[准备环境](../Dev/Build.md#环境准备)，再用 `uv run python -m NeoJiYuTrainer ...`。
- 在 EXE 所在目录打开终端。PowerShell 在文件名前加 `.\`，cmd 可直接写文件名。首次启动可能需要几秒。
- 程序默认以普通权限运行。权限不足时按提示处理。
- 完整版带参数时把输出写回原终端、管道或文件。提示符可能提前返回。要等程序结束，可在 cmd 中用 `start /wait NeoJiYuTrainer.exe --help`，或直接使用纯 CLI 版。
- 在程序名、分组或子命令后加 `-h` 查看用法。参数有误时，标准错误会显示“参数错误”，退出码为 `2`。
- 支持彩色输出的交互终端会显示彩色帮助。重定向或接入管道时，表格改用 ASCII 边框，中文仍会输出。`--json` 格式不受影响。
- `NO_COLOR` 非空或 `TERM` 为 `dumb`、`unknown` 时，程序关闭颜色和动画。旧版 Windows 控制台和非 UTF 终端也会停用动态进度条。

运行示例时，将文件名和目标地址换成实际值，并确保目标已获授权。

```powershell
.\NeoJiYuTrainer.exe -h
.\NeoJiYuTrainer.exe --version
.\NeoJiYuTrainer.exe remote message -ip 10.49.151.29 -msg "Hello"
```

## 命令总表

格式为 `程序 分组 子命令 参数`。

| 子命令 | 对应页面 | 说明 |
| --- | --- | --- |
| `remote message` | 文本消息 | 发送文字，支持文件输入 |
| `remote command` | 远程命令 | 让目标执行一条命令（`-c`），以 SYSTEM 身份运行，输出不回传 |
| `remote file` | 文件传送 | 传送文件或文件夹到目标桌面（`--file`） |
| `remote device` | 设备操作 | `--reboot` / `--shutdown` / `--logoff` / `--bluescreen` 四选一 |
| `remote shell` | 反弹终端 | 本机监听、目标连回的交互会话（仅单目标） |
| `remote scan` | 局域网扫描 | 扫描同网段在线主机的 IP 与 MAC |
| `classroom student` | 启停学生端 | 查看、启动或结束本机极域学生端，管理 4705 端口 |
| `classroom guard` | 课堂防护 | 启动/停止/查看防护，调整策略位 |
| `classroom window` | 课堂窗口 | 窗口配置与假全屏 |
| `classroom password` | 破解密码 | 读取本机极域解锁/卸载密码 |
| `names list / add / update / remove / resolve` | 设备备注 | 设备名称与地址 |
| `logs tail / export / clear / delete` | 运行日志 | 查看、导出或清理日志 |
| `settings show / set / appearance / hotkey / log-level / clear-data / uninstall` | 设置 | 配置与本地数据 |
| `debug <命令>` | 调试 | [本机维护命令](#debug调试) |

### 通用参数

| 参数 | 说明 |
| --- | --- |
| `-h` / `--help` | 放在程序、分组或子命令后，显示用法并退出，不创建数据目录或日志 |
| `-V` / `--version` | 查看版本后退出，仅根级可用 |
| `--licenses` | 输出当前发行版随附的完整许可证和版权声明，仅根级可用 |
| `-ip ADDRESS` | 单个 IPv4、末段范围、`/24` 网段或设备备注名 |
| `-p PORT` | 目标 UDP 端口，默认 `4705`，仅支持连接参数的子命令可用 |

地址可写为 `-ip 10.49.151.29`（单台）、`-ip 10.49.151.1-10`（末段 1 至 10）或 `-ip 10.49.151.0/24`（末段 1 至 254）。仅支持 `/24` 网段，范围右端只写末段数字。

`remote message`、`remote command`、`remote device` 和 `remote file` 使用范围或 `/24` 目标时，会先筛出范围内在线设备再执行，全部离线会直接报错。单个地址跳过预扫描。

### 查看许可证

在 EXE 所在目录打开 PowerShell，按下载的版本任选一条命令。请将示例中的文件名换成实际文件名。

```powershell
.\NeoJiYuTrainer.exe --licenses
.\NeoJiYuTrainer_Cli.exe --licenses
```

要保存为 UTF-8 文本，在 PowerShell 中通过 cmd 重定向输出。生成的 `licenses.txt` 位于当前目录。

```powershell
cmd /d /c '.\NeoJiYuTrainer.exe --licenses > licenses.txt'
```

运行源码时，`uv run python -m NeoJiYuTrainer --licenses` 列出仓库中的许可文件。查看某个发行版随附的完整声明，请运行该版 EXE。

## 分组参数参考

### remote message（文本消息）

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `-msg TEXT` | 无 | 发送文本，保留换行 |
| `--msg-file PATH` | 无 | 读取 UTF-8 文件，`-` 表示标准输入。与 `-msg` 二选一 |
| `-l N` | `1` | 发送轮数 |
| `-t N` | `22` | 轮间秒数，可用小数（如 `0.5`） |

单条上限约 448 个 UTF-16 单元，中英文通常占 1 个，部分字符占 2 个，换行计入。超长会分条，无回执，合并和顺序以接收端为准。空白消息不发送，正文不能含空字符（NUL）。

### remote command（远程命令）

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `-c TEXT` | 无 | 待执行命令，支持长命令 |
| `-l N` | `1` | 发送轮数 |
| `-t N` | `22` | 轮次间隔秒数（可小数） |

命令以系统权限（SYSTEM）执行，不受单条消息容量限制。目标需允许远程命令，学生端以管理员或 SYSTEM 身份运行，并能访问发送端 IP 和临时端口。多个目标可同时获取命令。输出不回传；需交互时使用 `remote shell`。

### remote file（文件传送）

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `--file PATH [PATH ...]` | 无 | 传送一个或多个文件、文件夹到目标桌面，文件夹按原结构递归，重复路径只保留一次 |
| `--file-ip ADDRESS` | 自动检测 | 写入下载命令的本机 IPv4，多网卡或检测异常时手动指定 |
| `--file-timeout SECONDS` | `120` | 目标开始下载后等待其完成的秒数，须大于 0 |

目标使用系统自带的 `curl.exe` 将文件下载到当前用户桌面。目标无需开放入站端口，但需允许远程命令并能访问发送端 IP 和临时 TCP 端口；发送端防火墙需允许本程序入站。最多同时向 64 个目标传送；单台失败后继续处理。目标无响应时约 5 秒快速失败；取消或超时会关闭临时服务。路径不存在或文件夹为空时直接报错。

### remote device（设备操作）

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `--reboot` / `--shutdown` / `--logoff` / `--bluescreen` | 无 | 四种动作每次选一个，注销与蓝屏需要远程命令可用 |
| `-l N` | `1` | 发送轮数 |
| `-t N` | `22` | 轮次间隔秒数（可小数） |

重启和关机不提供倒计时或额外提示。`--logoff` 注销当前登录用户。注销和蓝屏要求远程命令可用。蓝屏发送后等待 15–90 秒，目标超过 15 台时，每多一台增加 1 秒，最多等待 90 秒。操作前保存目标数据；蓝屏仅在可弃用的测试设备上验证。

### remote shell（反弹终端）

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `--keep-listening` | 关 | 目标断开后继续监听等待重新连回，Ctrl+C 结束 |
| `--retry-command N` | `1` | 连接命令最多下发次数，UDP 丢包时可重试 |
| `--retry-interval SECONDS` | `2` | 两次重发连接命令的间隔秒数 |

程序在本机随机空闲端口监听，按目标地址选择网卡并发送连接命令。目标需允许远程命令，且能访问本机 IP 和临时端口。连接后逐条输入命令；输入 `exit` 或 `quit` 结束会话。

从管道或重定向读入时，输入结束（EOF）后仍会显示目标输出，直到目标断开或按 Ctrl+C。**一次只能连接一个目标**，多目标会报错。完整版 EXE 无法读取标准输入时只显示目标输出。目标重复连接会替换旧连接。

### remote scan（局域网扫描）

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `--start ADDRESS` | 按 `-ip` 目标或本机地址推导 | 起始地址，例如 `192.168.1.1`，不写时按目标（无 `-ip` 则本机）所属 `/24` 补全前三段、末段从 1 开始 |
| `--end ADDRESS` | 同范围末段 254 | 结束地址，与起始地址前三段必须相同 |
| `-ip ADDRESS` | 无 | 目标地址或备注名，用于推导扫描网段（配合起止地址时按显式范围） |

扫描使用 ARP，即向同网段设备查询网络地址，只能发现同一局域网内能响应 ARP 的设备。跨路由或关闭 ARP 应答的设备不会出现。交互终端显示扫描进度条，发现的设备以“地址 / 物理地址”表格列出，末尾以结果面板显示扫描总数和在线台数；重定向时保留逐行进度文本与 ASCII 表格。扫描会保留目标原有设置。

### classroom student（启停学生端）

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| 不带参数 | — | 按状态切换：存在可操作学生端时结束，否则启动 |
| `--list` | 关 | 仅列出进程号、进程名、端口和路径 |
| `--path` | 关 | 仅显示学生端程序路径 |
| `--start` | 关 | 强制启动学生端，路径留空时自动查找 |
| `--exe PATH` | 无 | 配合 `--start` 指定主程序完整路径 |
| `--set-exe PATH` | 无 | 仅保存学生端程序路径 |
| `--ports` | 关 | 仅显示学生端在 `127.0.0.1` 上的监听端口 |
| `--pid PID` | 无 | 只结束指定进程，可重复 |
| `--no-guardian` | 关 | 结束后不等待 2 秒复查，直接返回 |

课堂防护已接管学生端时，交互终端会询问是否爆破注入端；通过管道或脚本运行时自动允许。权限不足时会以管理员身份重试。常规结束失败后会尝试让目标自行退出，关键系统进程不会结束。默认等待 2 秒，复查学生端是否被守护服务重启。

### classroom guard（课堂防护）

使用前确认学生端正在运行，且与本程序权限一致。每次只能指定一个动作。无动作参数时直接输出 JSON 状态。`--start` 返回后防护继续运行；使用 `--stop` 停止。

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `--start` | — | 启用课堂防护，学生端刚启动、尚未准备好时会自动重试 |
| `--stop` | — | 停止课堂防护，学生端继续运行，可再次启用 |
| `--status` | — | 查看学生端进程号、防护加载与连接状态、失败项目和策略来源 |
| `--boom` | — | 触发防护失联处理 |
| `--force-stop` | — | 强制卸载注入端 |
| `--unlock-keyboard` | — | 解锁被锁定的键盘和鼠标 |
| `--unload-netfilter` | — | 停止并删除极域网络过滤驱动 `TDNetFilter` |
| `--flags MASK` | 已保存值 | 直接指定防护位掩码 |
| `--allow-monitor on/off`、`--allow-control on/off` | 不改 | 允许屏幕监视（位 1 取反）、允许输入控制（位 2 取反） |
| `--block-close on/off`、`--block-terminate on/off` | 不改 | 阻止关闭学生端窗口（位 4）、阻止结束学生端进程（位 8） |
| `--monitor-run on/off` | 不改 | 是否监控极域的运行程序操作，`off` 时全部放行 |
| `--band-all on/off` | 不改 | 是否直接拒绝全部运行程序操作 |
| `--auto-repair on/off` | 不改 | 是否自动修复课堂窗口，`off` 时停止扫描 |
| `--hide-window on/off` | 不改 | 是否隐藏学生端防护状态窗口 |
| `--json` | 关 | 以 JSON 输出结果 |

### classroom window（课堂窗口）

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| 无修改选项 | — | 显示当前窗口设置 |
| `--auto-repair on/off` | 不改 | 自动修复课堂窗口，`off` 停止扫描 |
| `--interval SECONDS` | 不改 | 扫描间隔为 1–10 秒，须为整数。越界报错且不保存 |
| `--allow-top on/off` | 不改 | 允许广播窗口置顶 |
| `--include-fullscreen on/off` | 不改 | 将其他全屏窗口按广播窗口处理 |
| `--fake-full` | 关 | 切换假全屏，不可同时修改窗口设置 |
| `--json` | 关 | 以 JSON 输出当前配置或假全屏结果 |

窗口设置保存到 `Data/NeoJiYuTrainer.ini`，新启动的课堂助手会立即读取。GUI 的课堂助手已运行时，CLI 修改不会即时通知它，需重启程序或在界面修改。持续修复期间需保持 GUI 课堂助手运行。

`--fake-full` 要求负责该学生端的课堂助手正在运行，且极域已锁屏或锁键。一次性 CLI 进程通常无法获取锁屏状态；条件不满足时返回非零退出码。

### classroom password（破解密码）

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `--force-knock` | 关 | 跳过明文，强制按 Knock1 解密 |

默认先读取本机保存的明文密码，遇到加密保存的内容时自动解码。结果仅在本机显示。

### names（设备备注）

| 子命令 | 参数 | 说明 |
| --- | --- | --- |
| `names list` | `--json` | 默认按“备注名 / 地址”列出，指定 `--json` 后输出 JSON |
| `names add` | `备注名 地址` | 新增备注，地址为单个 IPv4、末段范围或 `/24` |
| `names update` | `原名 新名 新地址` | 修改备注 |
| `names remove` | `备注名` | 删除备注 |
| `names resolve` | `备注名或地址` | 显示实际地址 |

备注名最多 64 个字符，忽略大小写，须唯一。完整限制见[设备备注](Gui.md#设备备注)。

### logs（运行日志）

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `-n N` / `--lines N` | `50` | `logs tail` 显示筛选后最后 N 条记录，最少 1 条。多行堆栈随所属记录显示 |
| `--source runtime/cli/host/net/guard/fatal/all` | `runtime` | 按来源查看界面、命令行、宿主、网络库、课堂防护、硬崩溃堆栈记录，或 `all` 汇总 |
| `--level LEVEL` | 全部 | `DEBUG` / `INFO` / `WARNING` / `ERROR` |
| `--category NAME` | 全部 | 功能分类，如 `重放攻击`、`课堂防护` |
| `--grep TEXT` | 无 | 关键词过滤 |
| `--include-backups` | 关 | 读取匹配来源的轮转备份；默认仅读当前日志文件 |
| `--file PATH` | 必填 | `logs export` 的输出路径。请选择其他文件；源日志、备份、锁文件和链接不能用作输出。保存失败时保留原文件 |
| `--format text/jsonl` | `text` | `logs export` 选择可读文本或结构化 JSONL |
| `--yes` | 关 | `logs clear` 和 `logs delete` 的必填确认项 |

- `logs tail` 和 `logs export` 默认只读取当前文件；`fatal` 是从原始硬崩溃文本中抽取的只读记录。交互终端按等级和来源着色，重定向时保留完整记录和异常详情。
- `logs delete` 可加 `--include-backups` 检查轮转备份。至少指定 `--level`、`--category`、`--grep` 中的一项。活动写入文件无法安全锁定时，删除或清空会拒绝执行。
- `logs clear --yes` 会清空所选来源中可以安全独占的日志及备份；来源 `all` 仅供查看和导出，不支持清空或删除。删除前请另存一份，事后只能从自行保存的副本恢复。文件位置见[运行日志](Gui.md#运行日志)。

### settings（设置）

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `--json` | 关 | `settings show` 默认分组显示核心设置、课堂助手、日志、界面与快捷键。加此项输出 JSON |
| `settings set KEY VALUE` | — | 从 `settings show` 的 `core` 配置选键名。`gui/*` 用专用子命令 |
| `settings set --kill-mode terminate/nt` | 不改 | 结束进程方式 |
| `settings set --inject-mode auto/remote/nt/apc` | 不改 | 连接已有防护会话时的调用方式，学生端防护的首次加载方式保持固定 |
| `settings set --auto-guard/--disable-watchdog/--auto-force-kill/--user-self-protect on/off` | 不改 | 对应高级配置与调试开关，`--user-self-protect` 开启用户态自保护与看门狗 |
| `settings appearance --accent system/orange/blue` | 不改 | 主题色，默认橙色 |
| `settings appearance --material mica/acrylic/solid` | 不改 | 窗口材质；Windows 10 上仅纯色可用 |
| `settings appearance --close-behavior tray/quit` | 不改 | 关闭窗口行为 |
| `settings appearance --top-most on/off` | 不改 | 主窗口置顶 |
| `settings hotkey --show-hide TEXT` / `--fake-full TEXT` | 不改 | 设置全局热键，传空字符串禁用 |
| `settings log-level LEVEL` | 不改 | 设置各来源新写入的日志等级。调试版固定为 `DEBUG`，无法修改 |
| `settings clear-data --yes` / `settings uninstall --yes` | 关 | 删除本地数据或卸载软件的确认开关 |

通过 CLI 修改主题色、窗口材质或快捷键后，下次启动 GUI 时生效。CLI 修改的日志等级由后续启动的 CLI 与原生组件读取；已记录的日志不会被改写。GUI 内设置的等级会立即影响当前 GUI 及已支持热更新的原生组件。

| 命令 | 前提条件 | 可能影响 | 怎么恢复 |
| --- | --- | --- | --- |
| `settings clear-data --yes` | 先备份设置、备注和日志 | 删除 `Data/`，恢复默认设置 | 只能从备份恢复 |
| `settings uninstall --yes` | 确认停止课堂防护并退出 | 仅删除当前 EXE，保留 `Data/`。源码运行保留解释器 | 重新下载 EXE |

GUI 与 CLI 共用配置，见[运行数据](Gui.md#运行数据)。

### debug（调试）

调试命令在本机执行，运行前核对操作。标注“需要图形界面”的命令会提示改用 GUI。

| 子命令 | 作用 |
| --- | --- |
| `debug help [命令]` | 列出命令或查看指定命令的用法，未知命令返回非零退出码 |
| `debug killst` / `rerunst` | 结束 / 重新运行极域学生端 |
| `debug kill <pid>` | 结束指定进程，常规方式失败后尝试让目标自行退出，关键系统进程会被拒绝 |
| `debug findps <进程名>` | 按进程名查找 PID |
| `debug ss` / `ckend` / `uj` | 爆破注入端 / 分离本程序与极域 / 爆破并强制卸载防护 |
| `debug ukt` | 解锁被锁定的键盘和鼠标 |
| `debug sss` / `ssr` | 立即关机 / 重启（先尝试停止防护） |
| `debug sst <秒>`、`debug sst --cancel` | 定时关机 / 取消 |
| `debug fuljydrv` | 停止并删除极域保护驱动 `TDFileFilter` |
| `debug unload-netfilter` | 停止并删除极域网络驱动 `TDNetFilter` |
| `debug jypasswd [--force-knock]` | 读取极域解锁密码 |
| `debug attack` / `config` / `hide` | 打开重放攻击页 / 设置页 / 隐藏主界面（需要图形界面） |
| `debug exit` | 结束本次命令行进程 |
| `debug version` / `whereisi` / `testupdate` / `crash` | 版本、程序目录、打印 Releases 页面地址、记录一条模拟异常事件 |

## 行为与限制

- 当前命令结束后再执行下一条。
- 仅文本消息、远程命令和设备操作可用 `-l` 设轮数、`-t` 设轮间等待秒数（可用小数）。每轮覆盖全部目标，最后一轮无需等待。
- “已送达/成功”表示网络未拒绝发送且目标在线，执行结果以目标端为准。
- 使用设备备注时，显示并使用备注对应的地址。

## 使用示例

在 EXE 所在目录打开 PowerShell。

### 文本消息

```powershell
.\NeoJiYuTrainer.exe remote message -ip 10.49.151.29 -msg "Hello"
```

#### 发送多行文本

多行字符串保留换行、空行和缩进。直接写 `\n` 不会换行。

```powershell
$message = @'
第一行通知
第二行通知

第四行通知
'@
.\NeoJiYuTrainer.exe remote message -ip 10.49.151.29 -msg $message
```

#### 从文件或标准输入读取长文本

```powershell
.\NeoJiYuTrainer.exe remote message -ip 10.49.151.29 --msg-file "notice.txt"
Get-Content -Raw "notice.txt" -Encoding UTF8 | .\NeoJiYuTrainer.exe remote message -ip 10.49.151.29 --msg-file -
```

UTF-8 文件可带 BOM。见[文本消息限制](#remote-message文本消息)。

#### 指定端口、轮次与间隔

```powershell
.\NeoJiYuTrainer.exe remote message -ip 10.49.151.29 -p 4705 -msg "Test message"
.\NeoJiYuTrainer.exe remote message -ip 10.49.151.29 -msg "Test message" -l 3 -t 10
```

### 远程命令

```powershell
.\NeoJiYuTrainer.exe remote command -ip 10.49.151.29 -c "cmd.exe /c ipconfig"
```

目标以系统权限执行，结果不回传。运行条件见[远程命令参数](#remote-command远程命令)，需要交互和输出时使用 `remote shell`。

#### 包含空格的路径

在 PowerShell 中，用外层单引号包裹整条命令，内层双引号包裹带空格的路径。

```powershell
.\NeoJiYuTrainer.exe remote command -ip 10.49.151.29 -c 'cmd.exe /c dir "C:\Program Files"'
```

### 文件传送

```powershell
.\NeoJiYuTrainer.exe remote file -ip 10.49.151.1-10 --file "D:\资料\实验报告.pdf" --file-timeout 180
```

一次可传多个文件和文件夹，文件夹会保留目录结构。

```powershell
.\NeoJiYuTrainer.exe remote file -ip 10.49.151.29 --file "D:\资料\实验报告.pdf" "D:\课件" "readme.txt"
```

自动检测发送端地址时会忽略 `198.18.0.0/15` 等虚拟网段，检测异常可加 `--file-ip 10.49.151.20` 指定目标能访问的本机地址。下载中的 `.part` 临时文件会在完成或中断后清理，其他条件见[文件传送参数](#remote-file文件传送)。

### 设备操作

```powershell
# 重启 / 关机（固定报文）
.\NeoJiYuTrainer.exe remote device -ip 10.49.151.29 --reboot
.\NeoJiYuTrainer.exe remote device -ip 10.49.151.29 --shutdown

# 注销当前登录用户 / 触发蓝屏（走远程命令通道）
.\NeoJiYuTrainer.exe remote device -ip 10.49.151.29 --logoff
.\NeoJiYuTrainer.exe remote device -ip 10.49.151.29 --bluescreen
```

四个动作每次选一个，执行前保存目标数据，蓝屏验证请使用可弃用测试设备。

### 反弹终端

```powershell
# 本机随机端口监听并下发连接命令
.\NeoJiYuTrainer.exe remote shell -ip 10.49.151.29

# 目标学生端端口不是 4705 时
.\NeoJiYuTrainer.exe remote shell -ip 10.49.151.29 -p 4800

# 目标断开后继续等待重新连接，UDP 丢包时重发连接命令
.\NeoJiYuTrainer.exe remote shell -ip 10.49.151.29 --keep-listening --retry-command 3 --retry-interval 2
```

启动后终端显示会话和连接脚本服务的端口，连上后逐条输入命令，`exit` 或 `quit` 结束。连接限制和输入处理见[反弹终端参数](#remote-shell反弹终端)。

### 局域网扫描

```powershell
# 不写地址：按本机地址默认所在 /24 扫描
.\NeoJiYuTrainer.exe remote scan

# 按指定目标推导 /24，或显式给出起止地址
.\NeoJiYuTrainer.exe remote scan -ip 192.168.1.10
.\NeoJiYuTrainer.exe remote scan --start 192.168.1.1 --end 192.168.1.50
```

### 启停本机学生端

```powershell
# 只查看进程、端口与路径
.\NeoJiYuTrainer.exe classroom student --list
.\NeoJiYuTrainer.exe classroom student --path
.\NeoJiYuTrainer.exe classroom student --ports

# 按当前状态切换（有可操作学生端就结束，否则启动）
.\NeoJiYuTrainer.exe classroom student

# 只结束指定进程、不等待 2 秒复查
.\NeoJiYuTrainer.exe classroom student --pid 17600 --no-guardian

# 启动时自动查找安装位置，或指定程序路径、记住路径
.\NeoJiYuTrainer.exe classroom student --start
.\NeoJiYuTrainer.exe classroom student --start --exe "C:\Program Files\TopDomain\e-Learning Class Standard\1.00\StudentMain.exe"
.\NeoJiYuTrainer.exe classroom student --set-exe "C:\Program Files\TopDomain\e-Learning Class Standard\1.00\StudentMain.exe"
```

### 课堂防护与密码

```powershell
# 启动、查看、停止防护
.\NeoJiYuTrainer.exe classroom guard --start
.\NeoJiYuTrainer.exe classroom guard --status
.\NeoJiYuTrainer.exe classroom guard --stop

# 不带动作时直接输出 JSON 状态
.\NeoJiYuTrainer.exe classroom guard

# 调整防护位与策略
.\NeoJiYuTrainer.exe classroom guard --block-terminate on
.\NeoJiYuTrainer.exe classroom guard --allow-control off --band-all on

# 读取密码，强制按 Knock1 解密
.\NeoJiYuTrainer.exe classroom password
.\NeoJiYuTrainer.exe classroom password --force-knock
```

### 本机 IP 测试

用本机 IPv4 测试时，学生端须监听指定端口。

```powershell
.\NeoJiYuTrainer.exe remote message -ip 192.168.1.20 -msg "本机测试"
```

源码环境可用[本机 IP 自测脚本](../Dev/Contributing.md#本机-ip-自测)，无需启动学生端。

```powershell
.\.venv\Scripts\python.exe -B .\Scripts\TestLocalIp.py
```

### 设备备注、日志与设置

```powershell
# 设备备注
.\NeoJiYuTrainer.exe names add 讲台机 192.168.1.10
.\NeoJiYuTrainer.exe names resolve 讲台机
.\NeoJiYuTrainer.exe remote message -ip 讲台机 -msg "下课了"
.\NeoJiYuTrainer.exe names list --json

# 日志
.\NeoJiYuTrainer.exe logs tail -n 50 --level ERROR
.\NeoJiYuTrainer.exe logs export --file out.log
.\NeoJiYuTrainer.exe logs delete --level ERROR --grep "超时" --yes
.\NeoJiYuTrainer.exe logs clear --yes

# 设置
.\NeoJiYuTrainer.exe settings show --json
.\NeoJiYuTrainer.exe settings set --kill-mode nt
.\NeoJiYuTrainer.exe settings set core/classroom/interval 5
.\NeoJiYuTrainer.exe classroom window --interval 5 --allow-top on --json
.\NeoJiYuTrainer.exe classroom window --fake-full
.\NeoJiYuTrainer.exe settings appearance --material acrylic --accent orange --close-behavior tray
.\NeoJiYuTrainer.exe settings hotkey --show-hide "Ctrl+Alt+D" --fake-full "Ctrl+Alt+F"
.\NeoJiYuTrainer.exe settings clear-data --yes
```

执行 `clear-data --yes` 前备份，见[设置](#settings设置)。

### 调试命令

```powershell
.\NeoJiYuTrainer.exe debug help
.\NeoJiYuTrainer.exe debug help kill
.\NeoJiYuTrainer.exe debug killst
.\NeoJiYuTrainer.exe debug findps StudentMain.exe
.\NeoJiYuTrainer.exe debug ss
.\NeoJiYuTrainer.exe debug jypasswd --force-knock
.\NeoJiYuTrainer.exe debug fuljydrv
.\NeoJiYuTrainer.exe debug unload-netfilter
```

见[调试命令参考](#debug调试)。

## 问题排查

| 现象 | 可能原因 | 检查建议 |
| --- | --- | --- |
| 找不到命令或程序 | 目录、文件名或前缀错误 | 核对[终端用法](#运行环境与终端)与实际文件名 |
| 双击后只打开 GUI | 完整版无参数启动 | 按[命令总表](#命令总表)带参数运行 |
| 提示“已送达/成功”，目标无响应 | 地址或端口不匹配、报文被拦截、学生端未监听、目标未执行指令 | 核对目标地址、UDP 端口、学生端状态及目标端实际结果 |
| 包含空格的路径或命令处理失败 | 参数引号层级或终端转义问题 | 使用外层单引号包裹整个命令、内层双引号包裹路径，见[示例](#包含空格的路径) |
| 只有 IP、没有子命令时无法发送 | 没有生成待发送报文 | 补上分组与子命令，例如 `remote message -msg ...`、`remote command -c ...` |
| 长消息缺失或乱序 | [长文本被拆成多条](#remote-message文本消息) | 在目标端核对 |
| `--msg-file` 无法读取 | 文件不存在或编码不符 | 核对路径并保存为 UTF-8 |
| 命令/蓝屏/文件/终端在目标端不生效 | 目标端无法访问发送端 IP 或临时端口，或学生端权限不足、不允许远程命令 | 核对日志中的发送端地址与端口、目标端能否访问，命令与终端需目标端管理员/SYSTEM，文件传送需 `curl.exe` 且发送端防火墙允许本程序入站 |
| 只有一台机器，想验证发送流程 | — | 见[本机 IP 测试](#本机-ip-测试) |
