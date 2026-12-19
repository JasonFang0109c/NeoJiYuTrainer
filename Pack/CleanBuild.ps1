# SPDX-License-Identifier: MIT
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [string]$ProjectRoot = "",
    # 收尾清理时保留 Output 下最近一轮的 EXE，只清中间目录与缓存。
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
    if ($PSCmdlet.ShouldProcess($LiteralPath, "remove build residue")) {
        try {
            Remove-Item -LiteralPath $LiteralPath -Recurse -Force -ErrorAction Stop
            Write-Host ("Cleaned: " + $LiteralPath)
        } catch [System.IO.IOException] {
            # A running program keeps its log file open; skip it and keep going
            # instead of aborting the whole cleanup half way through.
            Write-Warning ("跳过（正在被占用）：" + $LiteralPath)
        }
    }
}

# Check all old executables before removing any of them, so six-product builds
# cannot be left half cleaned when one of them is still running.
if (-not $KeepExecutables -and (Test-Path -LiteralPath $outputRoot -PathType Container)) {
    $oldExecutables = @(
        Get-ChildItem -LiteralPath $outputRoot -File -Filter "NeoJiYuTrainer*.exe"
    )
    $runningPaths = @{}
    foreach ($process in @(Get-Process -ErrorAction SilentlyContinue)) {
        try {
            if ($process.Path) {
                $runningPaths[$process.Path] = $true
            }
        } catch {
            # Some system processes deny access to Path; they are skipped.
        }
    }
    $runningExecutables = @(
        $oldExecutables | Where-Object { $runningPaths.ContainsKey($_.FullName) }
    )
    if ($runningExecutables.Count -gt 0) {
        throw ("Close the running executable first: " + (($runningExecutables | ForEach-Object { $_.FullName }) -join ", "))
    }
    foreach ($executable in $oldExecutables) {
        Remove-CleanupTarget -LiteralPath $executable.FullName
    }
}

# The whole Build directory is generated: PyInstaller work directories, generated
# assets, test scratch space, screenshots and the driver signing scratch files.
# Removing it as a whole cannot miss a new target added later.
Remove-CleanupTarget -LiteralPath (Join-Path $root "Build")

# Remove logs while preserving NeoJiYuTrainer.ini and all other user data.
foreach ($dataDirectory in @(
    (Join-Path $root "Data"),
    (Join-Path $outputRoot "Data")
)) {
    # Log holds Runtime.log, Cli.log and the crash reports; settings stay put.
    Remove-CleanupTarget -LiteralPath (Join-Path $dataDirectory "Log")
    # A data directory that only ever held logs is empty now; removing it keeps
    # the project root from looking like it still has runtime residue.
    if (
        (Test-Path -LiteralPath $dataDirectory -PathType Container) -and
        @(Get-ChildItem -LiteralPath $dataDirectory -Force).Count -eq 0
    ) {
        Remove-CleanupTarget -LiteralPath $dataDirectory
    }
}

# Remove common tool caches without traversing .venv or user data directories.
foreach ($relativePath in @(
    ".ruff_cache",
    ".pytest_cache",
    ".mypy_cache",
    ".coverage",
    "htmlcov"
)) {
    Remove-CleanupTarget -LiteralPath (Join-Path $root $relativePath)
}
foreach ($sourceDirectory in @("NeoJiYuTrainer", "NeoJiYuTrainerUI", "Pack", "Scripts", "NeoJiYuTrainerTests")) {
    $sourceRoot = Join-Path $root $sourceDirectory
    if (-not (Test-Path -LiteralPath $sourceRoot -PathType Container)) {
        continue
    }
    Get-ChildItem -LiteralPath $sourceRoot -Directory -Filter "__pycache__" -Recurse -Force |
        ForEach-Object { Remove-CleanupTarget -LiteralPath $_.FullName }
}

Write-Host "Build cleanup completed; NeoJiYuTrainer.ini and user data were preserved." -ForegroundColor Green
