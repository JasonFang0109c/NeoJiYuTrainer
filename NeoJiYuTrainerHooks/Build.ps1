#requires -Version 5.1
# SPDX-License-Identifier: MIT
<#
.SYNOPSIS
    在 Windows 容器内构建课堂防护 DLL。

.DESCRIPTION
    对应 JiYuTrainer 上游的 JiYuTrainerHooks 工程。宿主机不安装 MSVC 与
    Windows SDK:源码通过容器的 C:\src 绑定装入容器,再调用容器内的
    Build.bat 分别编译 x64 与 x86,产物写入 Build/Native/Hooks/。

.PARAMETER Container
    Windows 容器名,默认 jiyu-native。

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\NeoJiYuTrainerHooks\Build.ps1
#>

param(
    [string]$Container = "jiyu-native"
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "..\Pack\Native\BuildCommon.ps1")
Invoke-NativeBuild -Container $Container -SourceName "NeoJiYuTrainerHooks" `
    -WorkDir "C:\work\hooks" -OutDir "C:\src\Build\Native\Hooks" `
    -Label "课堂防护" -Artifacts @(
    "GuardX64.dll",
    "GuardX86.dll"
)
