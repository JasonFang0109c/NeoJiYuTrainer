param(
    [string]$Container = "jiyu-native"
)

$ErrorActionPreference = "Stop"
$Server = "C:\work\neohost"
$OutDir = "C:\src\Build\Native\NeoJiYuTrainerHost"

function Invoke-Docker([string[]]$Arguments) {
    & docker @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw ("容器命令失败：" + ($Arguments -join " "))
    }
}

$running = & docker inspect -f "{{.State.Running}}" $Container 2>$null
if ($LASTEXITCODE -ne 0 -or $running.Trim() -ne "true") {
    throw ("原生构建容器没有运行，先执行 docker compose up -d：{0}" -f $Container)
}

Invoke-Docker @("exec", $Container, "cmd", "/c", "if exist $Server rmdir /s /q $Server")
Invoke-Docker @("exec", $Container, "cmd", "/c", "if exist C:\work\NeoJiYuTrainerDriver rmdir /s /q C:\work\NeoJiYuTrainerDriver")
Invoke-Docker @("exec", $Container, "cmd", "/c", "xcopy /E /I /Y C:\src\NeoJiYuTrainerDriver C:\work\NeoJiYuTrainerDriver >nul")
Invoke-Docker @("exec", $Container, "cmd", "/c", "xcopy /E /I /Y C:\src\NeoJiYuTrainerHost $Server >nul")

foreach ($Arch in @("x64", "x86")) {
    $Arguments = @(
        "exec", $Container, "cmd", "/c",
        ("call C:\src\NeoJiYuTrainerHost\Build.bat {0} {1} {2}" -f $Arch, $Server, $OutDir)
    )
    & docker @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw ("编译失败：" + $Arch)
    }
}

$resources = Join-Path $PSScriptRoot "..\NeoJiYuTrainer\Resources\Native"
$outHost = Join-Path $PSScriptRoot "..\Build\Native\NeoJiYuTrainerHost"
Copy-Item (Join-Path $outHost "NeoJiYuTrainerHostX64.dll") $resources -Force
Copy-Item (Join-Path $outHost "NeoJiYuTrainerHostX86.dll") $resources -Force
Copy-Item (Join-Path $outHost "NeoJiYuTrainerInject32.exe") $resources -Force
Write-Host "构建产物:Build\Native\NeoJiYuTrainerHost（已同步 Resources\Native）"
