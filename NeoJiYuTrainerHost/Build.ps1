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
$work = "C:\work\neohost"
$out = "C:\src\Build\Native\NeoJiYuTrainerHost"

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
docker exec $Container cmd /c "xcopy /E /I /Y C:\src\NeoJiYuTrainerHost $work >nul"
if ($LASTEXITCODE -ne 0) {
    throw "原生宿主源码复制失败：$LASTEXITCODE"
}

foreach ($arch in @("x64", "x86")) {
    docker exec $Container cmd /c "call C:\src\NeoJiYuTrainerHost\Build.bat $arch $work $out"
    if ($LASTEXITCODE -ne 0) {
        throw "原生宿主 $arch 构建失败：$LASTEXITCODE"
    }
}

$resources = Join-Path $PSScriptRoot "..\NeoJiYuTrainer\Resources\Native"
$outHost = Join-Path $PSScriptRoot "..\Build\Native\NeoJiYuTrainerHost"
Copy-Item (Join-Path $outHost "NeoJiYuTrainerHostX64.dll") $resources -Force
Copy-Item (Join-Path $outHost "NeoJiYuTrainerHostX86.dll") $resources -Force
Copy-Item (Join-Path $outHost "NeoJiYuTrainerInject32.exe") $resources -Force
Write-Host "构建产物:Build\Native\NeoJiYuTrainerHost（已同步 Resources\Native）"
