#requires -Version 5.1
# SPDX-License-Identifier: MIT
<#
.SYNOPSIS
    在 Windows 容器内用 Rust 构建原生宿主 DLL 与 32 位注入辅助程序。

.DESCRIPTION
    对应此前 NeoJiYuTrainerHost 的 App、JiYuApi、TrainerWorker、Inject32 等模块。
    源码通过容器的 C:\src 绑定装入容器，再调用容器内的 Build.bat 用 Cargo
    分别构建 x64 与 x86；产物写入 Build/Native/NeoJiYuTrainerHost/ 并同步到
    NeoJiYuTrainer/Resources/Native/。

.PARAMETER Container
    Windows 容器名，默认 jiyu-native。

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\NeoJiYuTrainerHost\Build.ps1
#>

param(
    [string]$Container = "jiyu-native"
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "..\Pack\Native\BuildCommon.ps1")
Invoke-NativeBuild -Container $Container -SourceName "NeoJiYuTrainerHost" `
    -WorkDir "C:\work\neohost" -OutDir "C:\src\Build\Native\NeoJiYuTrainerHost" `
    -Label "原生宿主" -Artifacts @(
    "NeoJiYuTrainerHostX64.dll",
    "NeoJiYuTrainerHostX86.dll",
    "NeoJiYuTrainerInject32.exe"
)
