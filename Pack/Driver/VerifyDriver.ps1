#requires -Version 5.1
# SPDX-License-Identifier: MIT
<#
.SYNOPSIS
    打包前校验随包内核驱动。

.DESCRIPTION
    CI 不重新编译驱动，直接打包仓库里已签名的 SYS；这里校验它是 x64、
    Authenticode 签名有效，并与 Driver Build.ps1 写下的 SHA256 清单一致，
    防止源码、产物与清单之间出现漂移。

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\Pack\Driver\VerifyDriver.ps1
#>
[CmdletBinding()]
param(
    [string]$Driver = "",
    [string]$Manifest = ""
)

$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
if (-not $Driver) {
    $Driver = Join-Path $repo "NeoJiYuTrainer\Resources\Native\Driver\JiYuGuardDriver.sys"
}
if (-not $Manifest) {
    $Manifest = $Driver + ".sha256"
}
if (-not (Test-Path -LiteralPath $Driver -PathType Leaf)) {
    throw "找不到随包驱动：$Driver"
}
if (-not (Test-Path -LiteralPath $Manifest -PathType Leaf)) {
    throw "找不到驱动哈希清单：$Manifest（请先运行 NeoJiYuTrainerDriver/Build.ps1）"
}

$stream = [System.IO.File]::OpenRead($Driver)
try {
    $reader = New-Object System.IO.BinaryReader($stream)
    $stream.Position = 0x3C
    $peOffset = $reader.ReadInt32()
    if ($peOffset -le 0 -or $peOffset -gt 0x1000) {
        throw "驱动 PE 头偏移不合法：$peOffset"
    }
    $stream.Position = $peOffset
    if ($reader.ReadUInt32() -ne 0x00004550) {
        throw "驱动不是 PE 文件：$Driver"
    }
    $machine = $reader.ReadUInt16()
    if ($machine -ne 0x8664) {
        throw ("驱动不是 x64（Machine=0x{0:X4}）：$Driver" -f $machine)
    }
} finally {
    $stream.Dispose()
}

$signature = Get-AuthenticodeSignature -LiteralPath $Driver
$subject = if ($signature.SignerCertificate) { $signature.SignerCertificate.Subject } else { "" }
if ($signature.Status -ne "Valid") {
    # CI 构建机不导入测试证书，自签名会因根不受信任返回 UnknownError；
    # 只要签名者仍是测试证书就接受，哈希不匹配等真正的签名损坏仍会失败。
    if ($signature.Status -eq "UnknownError" -and $subject -eq "CN=JiYuGuard Test") {
        Write-Warning "构建机未信任测试证书（$($signature.StatusMessage)）；签名存在，按测试签名继续。"
    } else {
        throw "驱动签名状态不是 Valid：$($signature.Status)（$subject）"
    }
}

$expected = ((Get-Content -LiteralPath $Manifest -Raw) -split "\s+")[0].ToLowerInvariant()
if ($expected -notmatch "^[0-9a-f]{64}$") {
    throw "驱动哈希清单格式不正确：$Manifest"
}
$actual = (Get-FileHash -LiteralPath $Driver -Algorithm SHA256).Hash.ToLowerInvariant()
if ($actual -ne $expected) {
    throw "驱动哈希与清单不一致：期望 $expected，实际 $actual"
}
Write-Host "驱动校验通过：x64 / 签名 $($signature.Status) / SHA256 $actual"
