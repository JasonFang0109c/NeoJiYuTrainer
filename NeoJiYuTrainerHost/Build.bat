@echo off
@REM SPDX-License-Identifier: MIT
rem Build the Rust native host DLL and 32-bit injector inside a Windows container.
rem Usage: Build.bat <x64|x86> [source dir] [output dir] [target dir]
setlocal
if "%~1"=="" goto usage
set "ARCH=%~1"
set "SRC=%~2"
if "%SRC%"=="" set "SRC=%~dp0"
set "OUT=%~3"
if "%OUT%"=="" set "OUT=%~dp0..\Build\Native\NeoJiYuTrainerHost"

rem VsDevCmd 默认在后台启动遥测 PowerShell；无控制台容器里它会崩溃并让
rem docker exec 多等约 8 秒，这里直接跳过遥测。
set "VSCMD_SKIP_SENDTELEMETRY=1"
if /I "%ARCH%"=="x64" (
    set "TARGET=x86_64-pc-windows-msvc"
    set "DLL_NAME=NeoJiYuTrainerHostX64.dll"
    call C:\BuildTools\VC\Auxiliary\Build\vcvars64.bat >nul
) else if /I "%ARCH%"=="x86" (
    set "TARGET=i686-pc-windows-msvc"
    set "DLL_NAME=NeoJiYuTrainerHostX86.dll"
    call C:\BuildTools\VC\Auxiliary\Build\vcvarsall.bat x86 >nul
) else (
    echo Unknown architecture: %ARCH%
    exit /b 2
)
if errorlevel 1 exit /b 1

set "RUSTUP_HOME=C:\Rust\rustup"
set "CARGO_HOME=C:\Rust\cargo"
set "CARGO=C:\Rust\cargo\bin\cargo.exe"
if not exist "%CARGO%" (
    echo MISSING_RUST "%CARGO%"
    exit /b 1
)
rem 默认 target 放在工作目录；传入第 4 个参数时复用容器内的持久缓存。
set "TARGET_DIR=%~4"
if "%TARGET_DIR%"=="" set "TARGET_DIR=%SRC%\target"
pushd "%SRC%"
if /I "%ARCH%"=="x86" (
    "%CARGO%" build --locked --release --lib --bin neojy_inject32 --target %TARGET% --target-dir "%TARGET_DIR%"
) else (
    "%CARGO%" build --locked --release --lib --target %TARGET% --target-dir "%TARGET_DIR%"
)
if errorlevel 1 goto failed_pop
popd

if not exist "%OUT%" mkdir "%OUT%"
copy /Y "%TARGET_DIR%\%TARGET%\release\neojy_host.dll" "%OUT%\%DLL_NAME%" >nul
if errorlevel 1 (
    echo COPY_FAILED %ARCH%
    exit /b 1
)
if /I "%ARCH%"=="x86" (
    copy /Y "%TARGET_DIR%\%TARGET%\release\neojy_inject32.exe" "%OUT%\NeoJiYuTrainerInject32.exe" >nul
    if errorlevel 1 (
        echo COPY_FAILED Inject32
        exit /b 1
    )
)
echo BUILD_OK %ARCH%
exit /b 0

:failed_pop
popd
echo BUILD_FAILED %ARCH%
exit /b 1

:usage
echo Usage: Build.bat ^<x64^|x86^> [source dir] [output dir] [target dir]
exit /b 1
