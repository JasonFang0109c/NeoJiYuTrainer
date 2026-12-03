@echo off
rem Ported from upstream JiYuTrainer (JyUdpAttack.cpp + NetUtils.cpp).
rem Usage: Build.bat <x64^|x86> [source dir] [output dir]
setlocal
if "%~1"=="" goto usage
set "ARCH=%~1"
set "SRC=%~2"
if "%SRC%"=="" set "SRC=%~dp0"
set "OUT=%~3"
if "%OUT%"=="" set "OUT=%~dp0..\Build\Native\Net"

if /I "%ARCH%"=="x64" (
    call C:\BuildTools\VC\Auxiliary\Build\vcvars64.bat
) else (
    call C:\BuildTools\VC\Auxiliary\Build\vcvarsall.bat x86
)
if errorlevel 1 exit /b 1

pushd "%SRC%"
cl /nologo /LD /MT /O2 /EHsc /D_CRT_SECURE_NO_WARNINGS /D_CRT_NONSTDC_NO_DEPRECATE ^
    JyUdpAttack.cpp NetUtils.cpp HttpServer.cpp ShellServer.cpp JiYuNetApi.cpp ^
    /Fe:JiYuNet.dll ws2_32.lib iphlpapi.lib
if errorlevel 1 (
    popd
    exit /b 1
)
popd

if /I "%ARCH%"=="x64" (set "NAME=NeoJiYuTrainerNetX64.dll") else (set "NAME=NeoJiYuTrainerNetX86.dll")
if not exist "%OUT%" mkdir "%OUT%"
copy /Y "%SRC%\JiYuNet.dll" "%OUT%\%NAME%" >nul
if errorlevel 1 (
    echo COPY_FAILED %ARCH%
    exit /b 1
)
echo BUILD_OK %ARCH%
exit /b 0

:usage
echo Usage: Build.bat ^<x64^|x86^> [source dir] [output dir]
exit /b 1
