# SPDX-License-Identifier: MIT
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [string]$ProjectRoot = "",
    # 收尾清理时保留 Output 下最近一轮的 EXE。
    [switch]$KeepExecutables
)

$ErrorActionPreference = "Stop"
if (-not $ProjectRoot) {
    $ProjectRoot = Split-Path -Parent $PSScriptRoot
}
$root = (Resolve-Path -LiteralPath $ProjectRoot).Path
if (
    -not (Test-Path -LiteralPath (Join-Path $root "Pack/Build.ps1") -PathType Leaf) -or
    -not (Test-Path -LiteralPath (Join-Path $root "NeoJiYuTrainer") -PathType Container)
) {
    throw "ProjectRoot 必须指向包含 Pack/Build.ps1 与 NeoJiYuTrainer/ 的项目根目录。"
}
$outputRoot = Join-Path $root "Output"

function Remove-CleanupTarget {
    [CmdletBinding(SupportsShouldProcess = $true)]
    param(
        [Parameter(Mandatory)]
        [string]$LiteralPath
    )

    if (-not (Test-Path -LiteralPath $LiteralPath)) {
        return
    }
    if ($PSCmdlet.ShouldProcess($LiteralPath, "删除构建残留")) {
        try {
            Remove-Item -LiteralPath $LiteralPath -Recurse -Force -ErrorAction Stop
            Write-Host ("Cleaned: " + $LiteralPath)
        } catch [System.IO.IOException] {
            # 运行中的程序会占用日志文件：跳过该项继续清理，而不是清理到一半中止。
            Write-Warning ("跳过（正在被占用）：" + $LiteralPath)
        }
    }
}

# 先检查全部旧 EXE 再开始删除，避免有进程占用时四种产物只清理了一半。
if (-not $KeepExecutables -and (Test-Path -LiteralPath $outputRoot -PathType Container)) {
    $oldExecutables = @(
        Get-ChildItem -LiteralPath $outputRoot -File -Filter "NeoJiYuTrainer*.exe"
    )
    $runningPaths = @{}
    $unknownPathNames = @{}
    foreach ($process in @(Get-Process -ErrorAction SilentlyContinue)) {
        try {
            if ($process.Path) {
                $runningPaths[$process.Path] = $true
            } else {
                $unknownPathNames[$process.ProcessName] = $true
            }
        } catch {
            # 提权进程等无法读取 Path 时按进程名保守判断。
            if ($process.ProcessName) {
                $unknownPathNames[$process.ProcessName] = $true
            }
        }
    }
    $runningExecutables = @(
        $oldExecutables | Where-Object {
            $runningPaths.ContainsKey($_.FullName) -or
            $unknownPathNames.ContainsKey($_.BaseName)
        }
    )
    if ($runningExecutables.Count -gt 0) {
        throw ("Close the running executable first: " + (($runningExecutables | ForEach-Object { $_.FullName }) -join ", "))
    }
    foreach ($executable in $oldExecutables) {
        Remove-CleanupTarget -LiteralPath $executable.FullName
    }
}

# Build 目录整体都是生成物：PyInstaller 工作目录、生成资源、测试临时目录与截图；
# 整体删除不会漏掉以后新增的目标。
Remove-CleanupTarget -LiteralPath (Join-Path $root "Build")

# 只删除日志，保留 NeoJiYuTrainer.ini 与其他全部用户数据。
foreach ($dataDirectory in @(
    (Join-Path $root "Data"),
    (Join-Path $outputRoot "Data")
)) {
    # Log 存放 Runtime.log、Cli.log 与崩溃报告；设置文件保留不动。
    Remove-CleanupTarget -LiteralPath (Join-Path $dataDirectory "Log")
    # 只存过日志的数据目录此时已为空，一并删除，避免项目根目录留下运行残留。
    if (
        (Test-Path -LiteralPath $dataDirectory -PathType Container) -and
        @(Get-ChildItem -LiteralPath $dataDirectory -Force).Count -eq 0
    ) {
        Remove-CleanupTarget -LiteralPath $dataDirectory
    }
}

# 清理常见工具缓存，不遍历 .venv 或用户数据目录。
foreach ($relativePath in @(
    ".ruff_cache",
    ".pytest_cache",
    ".mypy_cache",
    ".coverage",
    "htmlcov"
)) {
    Remove-CleanupTarget -LiteralPath (Join-Path $root $relativePath)
}
foreach ($sourceDirectory in @("NeoJiYuTrainer", "NeoJiYuTrainerUI", "Pack", "Scripts", "NeoJiYuTrainerTests", "NeoJiYuTrainerUITests")) {
    $sourceRoot = Join-Path $root $sourceDirectory
    if (-not (Test-Path -LiteralPath $sourceRoot -PathType Container)) {
        continue
    }
    Get-ChildItem -LiteralPath $sourceRoot -Directory -Filter "__pycache__" -Recurse -Force |
        ForEach-Object { Remove-CleanupTarget -LiteralPath $_.FullName }
}

Write-Host "Build cleanup completed; NeoJiYuTrainer.ini and user data were preserved." -ForegroundColor Green
