#requires -Version 5.1
# SPDX-License-Identifier: MIT

function Assert-NativeContainer {
    param(
        [Parameter(Mandatory = $true)][string]$Container
    )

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
}

function Invoke-NativeBuild {
    param(
        [Parameter(Mandatory = $true)][string]$Container,
        [Parameter(Mandatory = $true)][string]$SourceName,
        [Parameter(Mandatory = $true)][string]$WorkDir,
        [Parameter(Mandatory = $true)][string]$OutDir,
        [Parameter(Mandatory = $true)][string]$Label,
        [Parameter(Mandatory = $true)][string[]]$Artifacts,
        # 容器内的 Cargo 持久缓存目录；留空时沿用项目默认的 workdir\target。
        [string]$TargetDir = ""
    )

    Assert-NativeContainer -Container $Container

    docker exec $Container cmd /c "if exist $WorkDir rmdir /s /q $WorkDir"
    # 不复制宿主机 target 缓存：绑定目录写入可能留下截断产物，且缓存会掩盖源码变化。
    # Rust 项目通过 -TargetDir 指定容器内持久缓存，源码仍每次重新拷贝。
    docker exec $Container cmd /c "robocopy C:\src\$SourceName $WorkDir /E /XD target /NFL /NDL /NJH /NJS /NP /NC /NS >nul"
    if ($LASTEXITCODE -ge 8) {
        throw "${Label}源码复制失败：$LASTEXITCODE"
    }

    $targetArgument = if ($TargetDir) { " " + $TargetDir } else { "" }
    foreach ($arch in @("x64", "x86")) {
        docker exec $Container cmd /c "call C:\src\$SourceName\Build.bat $arch $WorkDir ${OutDir}${targetArgument}"
        if ($LASTEXITCODE -ne 0) {
            throw "${Label} $arch 构建失败：$LASTEXITCODE"
        }
    }

    $outputName = Split-Path $OutDir -Leaf
    $repoRoot = Join-Path $PSScriptRoot "..\.."
    $resources = Join-Path $repoRoot "NeoJiYuTrainer\Resources\Native"
    $hostOut = Join-Path $repoRoot "Build\Native\$outputName"
    foreach ($artifact in $Artifacts) {
        Copy-Item (Join-Path $hostOut $artifact) $resources -Force
    }
    Write-Host "构建产物:Build\Native\$outputName（已同步 Resources\Native）"
}
