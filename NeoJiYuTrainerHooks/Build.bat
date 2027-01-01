@echo off
@REM SPDX-License-Identifier: MIT
rem Build the classroom guard DLL inside a Windows container.
rem Usage: Build.bat ^<x86^|x64^> ^<work-dir^> ^<out-dir^>
setlocal
if "%1"=="" exit /b 2
if "%2"=="" exit /b 2
if "%3"=="" exit /b 2
rem VsDevCmd 默认在后台启动遥测 PowerShell；无控制台容器里它会崩溃并让
rem docker exec 多等约 8 秒，这里直接跳过遥测。
set "VSCMD_SKIP_SENDTELEMETRY=1"
call C:\BuildTools\VC\Auxiliary\Build\vcvarsall.bat %1 >nul || exit /b 1
cd /d "%~2" || exit /b 1
set "GUARD_NAME=GuardX64.dll"
if /I "%1"=="x86" set "GUARD_NAME=GuardX86.dll"
cl /nologo /LD /MT /O2 /EHsc /utf-8 /D_CRT_SECURE_NO_WARNINGS /I. Src\Hooks.cpp Src\Menu.cpp Mhook\mhook.cpp DisasmLib\cpu.c DisasmLib\disasm.c DisasmLib\disasm_x86.c DisasmLib\misc.c /Fe:Hooks.dll user32.lib gdi32.lib advapi32.lib version.lib shell32.lib || exit /b 1
if not exist "%~3" mkdir "%~3"
copy /y Hooks.dll "%~3\%GUARD_NAME%" >nul || exit /b 1
echo BUILD_OK %1
