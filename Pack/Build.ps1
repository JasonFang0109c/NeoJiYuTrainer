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
$jobs = @()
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

    if ($Clean) {
        # --clean 会清空共享的 PyInstaller 缓存目录；并发构建前统一清理一次。
        $cleanCacheScript = "import shutil; from PyInstaller.configure import get_config; shutil.rmtree(get_config()['cachedir'], ignore_errors=True)"
        & $pythonExe -X utf8 -c $cleanCacheScript
        if ($LASTEXITCODE -ne 0) {
            throw "清理 PyInstaller 缓存失败，退出码：$LASTEXITCODE"
        }
    }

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

    $specPath = Join-Path $PSScriptRoot "Packaging\NeoJiYuTrainer.spec"
    $workerScript = {
        param(
            $ProjectRoot, $PythonExe, $DistPath, $WorkPath, $SpecPath,
            $AssetDirectory, $Variant, $Edition, $BuildName, $LogPath
        )
        Set-Location -LiteralPath $ProjectRoot
        $env:JY_BUILD_VARIANT = $Variant
        $env:JY_BUILD_EDITION = $Edition
        $env:JY_BUILD_NAME = $BuildName
        $env:JY_BUILD_ASSET_DIR = $AssetDirectory
        # Windows PowerShell 5.1 在 Stop 偏好下合并原生命令 stderr 会抛异常。
        $ErrorActionPreference = "Continue"
        & $PythonExe -m PyInstaller --noconfirm --distpath $DistPath --workpath $WorkPath $SpecPath 2>&1 |
            ForEach-Object { $_.ToString() } |
            Out-File -FilePath $LogPath -Encoding utf8
        [pscustomobject]@{ ExitCode = $LASTEXITCODE }
    }
    $receiveResult = {
        param($Job)
        $null = Wait-Job -Job $Job
        $exitCode = -1
        try {
            $workerResult = @(Receive-Job -Job $Job -ErrorAction Stop)
            if ($workerResult.Count -gt 0 -and $null -ne $workerResult[-1].ExitCode) {
                $exitCode = $workerResult[-1].ExitCode
            }
        } catch {
            $exitCode = -1
        }
        Remove-Job -Job $Job -Force -ErrorAction SilentlyContinue
        return $exitCode
    }
    $startJob = {
        param($Entry)
        Start-Job -Name $Entry.Target.Dir -ScriptBlock $workerScript -ArgumentList @(
            $projectRoot, $pythonExe, $outputRoot, (Join-Path $buildRoot $Entry.Target.Dir),
            $specPath, $Entry.AssetDirectory, $Entry.Target.Variant, $Entry.Target.Edition,
            $Entry.ExeName, $Entry.LogPath
        )
    }
    foreach ($target in $targets) {
        # 每个目标使用独立的资源目录，避免并发构建互相覆盖变体与形态标记。
        $assetDirectory = Join-Path $buildRoot ("Assets\" + $target.Dir)
        New-Item -ItemType Directory -Path $assetDirectory -Force | Out-Null
        # 变体与形态标记随产物一起打包，运行时据此决定日志等级和入口能力；
        # 不带 BOM，免得读回来的文本多出不可见字符导致判定失败。
        [System.IO.File]::WriteAllText((Join-Path $assetDirectory "variant.txt"), $target.Variant)
        [System.IO.File]::WriteAllText((Join-Path $assetDirectory "edition.txt"), $target.Edition)
        # 版本资源随产物形态区分许可与原始文件名。
        & $pythonExe -X utf8 (Join-Path $PSScriptRoot "Packaging\GenVersionInfo.py") $displayVersion (Join-Path $assetDirectory "version_info.txt") $target.Edition
        if ($LASTEXITCODE -ne 0) {
            throw "版本资源生成失败，退出码：$LASTEXITCODE"
        }
        # 产物名带上版本号，PyInstaller 直接写出最终文件名，不再另存固定名副本。
        $exeName = $target.Name + "-" + $fileNameVersion + $target.Suffix
        $jobs += [pscustomobject]@{
            Job = $null
            Target = $target
            AssetDirectory = $assetDirectory
            ExeName = $exeName
            ExePath = Join-Path $outputRoot ($exeName + ".exe")
            LogPath = Join-Path $buildRoot ($target.Dir + ".log")
            Retried = $false
        }
    }
    # 每个目标用独立 workpath：共用会命中上一次的缓存，产物名字与形态对不上。
    foreach ($entry in $jobs) {
        $entry.Job = & $startJob $entry
    }

    $failures = @()
    $retryQueue = @()
    foreach ($entry in $jobs) {
        $exitCode = & $receiveResult $entry.Job
        if ($exitCode -eq 0 -and (Test-Path -LiteralPath $entry.ExePath -PathType Leaf)) {
            Write-Host ("构建完成：" + $entry.ExePath + "（版本 " + $displayVersion + "，" + $entry.Target.Edition + "/" + $entry.Target.Variant + "）") -ForegroundColor Green
            continue
        }
        if ($exitCode -ne 0) {
            if (-not $entry.Retried) {
                # 并发时 PyInstaller 进程偶发异常退出；其余目标结束后串行重试一次。
                $entry.Retried = $true
                Write-Warning ("目标构建失败（退出码：" + $exitCode + "），清理工作目录后单独重试一次：" + $entry.Target.Edition + "/" + $entry.Target.Variant)
                $entry.LogPath = Join-Path $buildRoot ($entry.Target.Dir + ".retry.log")
                Remove-Item -LiteralPath (Join-Path $buildRoot $entry.Target.Dir) -Recurse -Force -ErrorAction SilentlyContinue
                $entry.Job = & $startJob $entry
                $retryQueue += $entry
                continue
            }
            $failures += ("PyInstaller 构建 " + $entry.Target.Edition + "/" + $entry.Target.Variant + " 版本失败，退出码：" + $exitCode + "（日志：" + $entry.LogPath + "）")
            continue
        }
        $failures += ("未找到构建产物：" + $entry.ExePath + "（日志：" + $entry.LogPath + "）")
    }
    foreach ($entry in $retryQueue) {
        $exitCode = & $receiveResult $entry.Job
        if ($exitCode -eq 0 -and (Test-Path -LiteralPath $entry.ExePath -PathType Leaf)) {
            Write-Host ("构建完成：" + $entry.ExePath + "（版本 " + $displayVersion + "，" + $entry.Target.Edition + "/" + $entry.Target.Variant + "）") -ForegroundColor Green
            continue
        }
        if ($exitCode -ne 0) {
            $failures += ("PyInstaller 构建 " + $entry.Target.Edition + "/" + $entry.Target.Variant + " 重试后仍失败，退出码：" + $exitCode + "（日志：" + $entry.LogPath + "）")
        } else {
            $failures += ("未找到构建产物：" + $entry.ExePath + "（日志：" + $entry.LogPath + "）")
        }
    }
    if ($failures.Count -gt 0) {
        throw ($failures -join "；")
    }
}
finally {
    foreach ($entry in $jobs) {
        if ($entry.Job -and ($entry.Job.State -eq "Running" -or $entry.Job.State -eq "NotStarted")) {
            Stop-Job -Job $entry.Job -ErrorAction SilentlyContinue
            Remove-Job -Job $entry.Job -Force -ErrorAction SilentlyContinue
        }
    }
    Pop-Location
}
