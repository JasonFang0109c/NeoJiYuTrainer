# SPDX-License-Identifier: MIT
[CmdletBinding()]
param(
    [string]$Python = ".\.venv\Scripts\python.exe",
    [string]$Version = "",
    # 提交哈希：产物文件名与版本资源都带它；留空时自动取当前提交。
    [string]$Commit = "",
    # 版本类别：all/both 同时产出 release 与 debug，也可只选一种。
    [ValidateSet("all", "both", "release", "debug")]
    [string]$Variant = "all",
    # 产物形态：all 同时产出完整版与纯 CLI 版，也可只选一种。
    [ValidateSet("all", "full", "cli")]
    [string]$Edition = "all",
    [switch]$Clean
)

$ErrorActionPreference = "Stop"
$projectRoot = (Get-Item -LiteralPath $PSScriptRoot).Parent.FullName
Push-Location -LiteralPath $projectRoot
try {
    if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
        throw "未找到解释器，请先创建 .venv 或使用 -Python 指定解释器。"
    }
    $pythonExe = (Resolve-Path -LiteralPath $Python).Path
    $buildRoot = Join-Path $projectRoot "Build"
    $outputRoot = Join-Path $projectRoot "Output"
    # 四种产物：完整版 / 纯 CLI 版各自分正常与调试版本。
    # 文件名在显示版本前加 v 前缀，调试版在显示版本后追加 _debug 后缀。
    $allTargets = @(
        @{ Edition = "full"; Variant = "release"; Dir = "FullRelease"; Name = "NeoJiYuTrainer"; Suffix = "" },
        @{ Edition = "full"; Variant = "debug"; Dir = "FullDebug"; Name = "NeoJiYuTrainer"; Suffix = "_debug" },
        @{ Edition = "cli"; Variant = "release"; Dir = "CliRelease"; Name = "NeoJiYuTrainer_Cli"; Suffix = "" },
        @{ Edition = "cli"; Variant = "debug"; Dir = "CliDebug"; Name = "NeoJiYuTrainer_Cli"; Suffix = "_debug" }
    )
    $variantFilter = if ($Variant -eq "all" -or $Variant -eq "both") { @("release", "debug") } else { @($Variant) }
    $editionFilter = if ($Edition -eq "all") { @("full", "cli") } else { @($Edition) }
    $targets = @(
        $allTargets | Where-Object {
            ($variantFilter -contains $_.Variant) -and ($editionFilter -contains $_.Edition)
        }
    )
    $needsQt = @($targets | Where-Object { $_.Edition -ne "cli" }).Count -gt 0
    $importCheck = if ($needsQt) {
        "import PySide6.QtWidgets, qfluentwidgets, PyInstaller"
    } else {
        "import PyInstaller"
    }
    & $pythonExe -X utf8 -c $importCheck
    if ($LASTEXITCODE -ne 0) {
        throw "缺少构建依赖，请先执行：uv sync"
    }

    if (-not $Version) {
        $Version = (& $pythonExe -X utf8 -c "import NeoJiYuTrainer; print(NeoJiYuTrainer.__version__)").Trim()
        if ($LASTEXITCODE -ne 0 -or -not $Version) {
            throw "无法从 NeoJiYuTrainer/Shared/Version.py 读取版本号，请使用 -Version 指定。"
        }
    }
    $versionPattern = '^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(-[0-9A-Za-z.-]+)?(\+[0-9A-Za-z.-]+)?$'
    if ($Version -notmatch $versionPattern) {
        throw "版本号不符合语义化版本格式（如 0.4.0 或 0.4.0-rc.1）：$Version"
    }

    # 产物名与版本资源都带提交哈希，同一个版本号的不同构建才能区分开。
    # 没传 -Commit 时自动取当前提交；显式传空字符串表示不要哈希，正式版用它。
    $autoCommit = -not $PSBoundParameters.ContainsKey("Commit")
    if ($autoCommit -and -not $Commit) {
        # Windows PowerShell 5.1 在 Stop 偏好下重定向原生命令 stderr 会抛异常，
        # 这里临时放宽偏好并显式检查退出码，无 Git 时走降级提示。
        $previousPreference = $ErrorActionPreference
        try {
            $ErrorActionPreference = "Continue"
            $gitCommand = Get-Command git -ErrorAction SilentlyContinue
            if ($gitCommand) {
                $Commit = (& $gitCommand.Source rev-parse --short=7 HEAD 2>$null)
                if ($LASTEXITCODE -ne 0) {
                    $Commit = ""
                }
            }
        }
        finally {
            $ErrorActionPreference = $previousPreference
        }
        if (-not $Commit) {
            $Commit = ""
            Write-Warning "不在 Git 仓库内，产物名与版本资源不带提交哈希。"
        } else {
            $Commit = $Commit.Trim()
        }
    }
    if ($Commit -and $Commit -notmatch '^[0-9A-Za-z]+$') {
        throw "提交哈希只能包含字母与数字：$Commit"
    }
    $displayVersion = $Version
    if ($Commit -and -not $Version.EndsWith("-" + $Commit)) {
        $displayVersion = "$Version-$Commit"
    }
    # 文件名统一带 v 前缀与调试后缀；version.txt 与版本资源仍写不带 v 的显示版本。
    $fileNameVersion = "v$displayVersion"

    # 产物名带显示版本，重建同一版本时才会写到已存在（可能正在运行）的文件上。
    # 进程名不含扩展名；带 .exe 会让 -Name 匹配不到任何进程，导致保护形同虚设。
    foreach ($target in $targets) {
        $exeName = $target.Name + "-" + $fileNameVersion + $target.Suffix
        $runningPath = Join-Path $outputRoot ($exeName + ".exe")
        # 读取不到 Path（例如提权进程）时按进程名保守判断为正在运行。
        $runningApp = Get-Process -Name $exeName -ErrorAction SilentlyContinue |
            Where-Object { (-not $_.Path) -or ($_.Path -eq $runningPath) }
        if ($runningApp) {
            throw ("请关闭正在运行的 " + $exeName + ".exe 后再构建。")
        }
    }

    $cleanupScript = Join-Path $PSScriptRoot "CleanBuild.ps1"
    & $cleanupScript -ProjectRoot $projectRoot

    New-Item -ItemType Directory -Path (Join-Path $buildRoot "Assets") -Force | Out-Null
    $licenseDirectory = Join-Path $buildRoot "Assets\Licenses"
    $licenseEditions = @($targets.Edition | Select-Object -Unique)
    & $pythonExe -X utf8 (Join-Path $PSScriptRoot "Packaging\PrepareLicenses.py") $licenseDirectory @licenseEditions
    if ($LASTEXITCODE -ne 0) {
        throw "发布许可文件整理失败，退出码：$LASTEXITCODE"
    }
    $buildTimeScript ="from NeoJiYuTrainer.Shared.BuildInfo import write_build_time; write_build_time('Build/Assets/build_time.txt')"
    & $pythonExe -X utf8 -c $buildTimeScript
    if ($LASTEXITCODE -ne 0) {
        throw "构建时间写入失败，退出码：$LASTEXITCODE"
    }
    $versionScript = "from NeoJiYuTrainer.Shared.Version import write_version; write_version('Build/Assets/version.txt', '$displayVersion')"
    & $pythonExe -X utf8 -c $versionScript
    if ($LASTEXITCODE -ne 0) {
        throw "版本号写入失败，退出码：$LASTEXITCODE"
    }

    $variantPath = Join-Path $buildRoot "Assets\variant.txt"
    $editionPath = Join-Path $buildRoot "Assets\edition.txt"
    foreach ($target in $targets) {
        # 变体与形态标记随产物一起打包，运行时据此决定日志等级和入口能力；
        # 不带 BOM，免得读回来的文本多出不可见字符导致判定失败。
        [System.IO.File]::WriteAllText($variantPath, $target.Variant)
        [System.IO.File]::WriteAllText($editionPath, $target.Edition)
        $env:JY_BUILD_VARIANT = $target.Variant
        $env:JY_BUILD_EDITION = $target.Edition
        # 版本资源随产物形态区分许可与原始文件名。
        & $pythonExe -X utf8 (Join-Path $PSScriptRoot "Packaging\GenVersionInfo.py") $displayVersion (Join-Path $buildRoot "Assets\version_info.txt") $target.Edition
        if ($LASTEXITCODE -ne 0) {
            throw "版本资源生成失败，退出码：$LASTEXITCODE"
        }
        # 产物名带上版本号，PyInstaller 直接写出最终文件名，不再另存固定名副本。
        $exeName = $target.Name + "-" + $fileNameVersion + $target.Suffix
        $env:JY_BUILD_NAME = $exeName
        # 每个目标用独立 workpath：共用会命中上一次的缓存，产物名字与形态对不上。
        $buildArguments = @(
            "-m", "PyInstaller", "--noconfirm",
            "--distpath", $outputRoot,
            "--workpath", (Join-Path $buildRoot $target.Dir)
        )
        if ($Clean) {
            $buildArguments += "--clean"
        }
        $buildArguments += (Join-Path $PSScriptRoot "Packaging\NeoJiYuTrainer.spec")
        & $pythonExe @buildArguments
        if ($LASTEXITCODE -ne 0) {
            throw ("PyInstaller 构建 " + $target.Edition + "/" + $target.Variant + " 版本失败，退出码：" + $LASTEXITCODE)
        }
        $exePath = Join-Path $outputRoot ($exeName + ".exe")
        if (-not (Test-Path -LiteralPath $exePath -PathType Leaf)) {
            throw "未找到构建产物：$exePath"
        }
        Write-Host ("构建完成：" + $exePath + "（版本 " + $displayVersion + "，" + $target.Edition + "/" + $target.Variant + "）") -ForegroundColor Green
    }
}
finally {
    Remove-Item Env:\JY_BUILD_VARIANT -ErrorAction SilentlyContinue
    Remove-Item Env:\JY_BUILD_EDITION -ErrorAction SilentlyContinue
    Remove-Item Env:\JY_BUILD_NAME -ErrorAction SilentlyContinue
    Pop-Location
}
