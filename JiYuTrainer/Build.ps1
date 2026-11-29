param(
    [string]$Container = "jiyu-native"
)

$ErrorActionPreference = "Stop"
$Server = "C:\work\jiyutrainer"
$OutDir = "C:\src\Build\Native\JiYuTrainer"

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
Invoke-Docker @("exec", $Container, "cmd", "/c", "if exist C:\work\JiYuTrainerDriver rmdir /s /q C:\work\JiYuTrainerDriver")
Invoke-Docker @("exec", $Container, "cmd", "/c", "xcopy /E /I /Y C:\src\JiYuTrainerDriver C:\work\JiYuTrainerDriver >nul")
Invoke-Docker @("exec", $Container, "cmd", "/c", "xcopy /E /I /Y C:\src\JiYuTrainer $Server >nul")

foreach ($Arch in @("x64", "x86")) {
    $Arguments = @(
        "exec", $Container, "cmd", "/c",
        ("call C:\src\JiYuTrainer\Build.bat {0} {1} {2}" -f $Arch, $Server, $OutDir)
    )
    & docker @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw ("编译失败：" + $Arch)
    }
}

Write-Host "构建产物:Build\Native\JiYuTrainer"
