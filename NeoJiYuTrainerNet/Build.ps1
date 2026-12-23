#requires -Version 5.1
# SPDX-License-Identifier: MIT
<#
.SYNOPSIS
    在 Windows 容器内用 Rust 构建原生网络 DLL（UDP 批量发送、ARP 扫描与临时服务）。

.DESCRIPTION
    对应 JiYuTrainer 上游的 JyUdpAttack 与 NetUtils。宿主机不安装 MSVC、
    Windows SDK 或 Rust：源码通过容器的 C:\src 绑定装入容器，再调用
    容器内的 Build.bat 调用 Cargo 分别构建 x64 与 x86，产物写入 Build/Native/Net/。

.PARAMETER Container
    Windows 容器名，默认 jiyu-native。

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\NeoJiYuTrainerNet\Build.ps1
#>

param(
    [string]$Container = "jiyu-native"
)

$ErrorActionPreference = "Stop"
$work = "C:\work\net"
$out = "C:\src\Build\Native\Net"

$previousPreference = $ErrorActionPreference
try {
    $ErrorActionPreference = "Continue"
    $running = (& docker inspect -f "{{.State.Running}}" $Container 2>$null)
    $inspectExit = $LASTEXITCODE
}
finally {
    $ErrorActionPreference = $previousPreference
}
if ($inspectExit -ne 0 -or "$running".Trim() -ne "true") {
    throw "容器 $Container 未运行，请先 docker start $Container"
}

docker exec $Container cmd /c "if exist $work rmdir /s /q $work"
docker exec $Container cmd /c "xcopy /E /I /Y C:\src\NeoJiYuTrainerNet $work >nul"
if ($LASTEXITCODE -ne 0) {
    throw "原生网络源码复制失败：$LASTEXITCODE"
}

docker exec $Container cmd /c "call C:\src\NeoJiYuTrainerNet\Build.bat x64 $work $out"
if ($LASTEXITCODE -ne 0) {
    throw "原生网络 x64 构建失败：$LASTEXITCODE"
}
docker exec $Container cmd /c "call C:\src\NeoJiYuTrainerNet\Build.bat x86 $work $out"
if ($LASTEXITCODE -ne 0) {
    throw "原生网络 x86 构建失败：$LASTEXITCODE"
}

$resources = Join-Path $PSScriptRoot "..\NeoJiYuTrainer\Resources\Native"
$outHost = Join-Path $PSScriptRoot "..\Build\Native\Net"
Copy-Item (Join-Path $outHost "NeoJiYuTrainerNetX64.dll") $resources -Force
Copy-Item (Join-Path $outHost "NeoJiYuTrainerNetX86.dll") $resources -Force
Write-Host "构建产物:Build\Native\Net（已同步 Resources\Native）"
