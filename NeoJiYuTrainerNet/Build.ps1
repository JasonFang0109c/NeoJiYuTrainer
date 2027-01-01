#requires -Version 5.1
# SPDX-License-Identifier: MIT
<#
.SYNOPSIS
    在 Windows 容器内用 Rust 构建原生网络 DLL（UDP 批量发送、ARP 扫描与临时服务）。

.DESCRIPTION
    对应 JiYuTrainer 上游的 JyUdpAttack 与 NetUtils。宿主机不安装 MSVC、
    Windows SDK 或 Rust：源码通过容器的 C:\src 绑定装入容器，再调用
    容器内的 Build.bat 调用 Cargo 分别构建 x64 与 x86；Cargo 中间产物复用
    容器内 C:\work\cache 下的持久缓存，产物写入 Build/Native/Net/。

.PARAMETER Container
    Windows 容器名，默认 jiyu-native。

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\NeoJiYuTrainerNet\Build.ps1
#>

param(
    [string]$Container = "jiyu-native"
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "..\Pack\Native\BuildCommon.ps1")
Invoke-NativeBuild -Container $Container -SourceName "NeoJiYuTrainerNet" `
    -WorkDir "C:\work\net" -OutDir "C:\src\Build\Native\Net" `
    -TargetDir "C:\work\cache\NeoJiYuTrainerNet\target" `
    -Label "原生网络" -Artifacts @(
    "NeoJiYuTrainerNetX64.dll",
    "NeoJiYuTrainerNetX86.dll"
)
