@echo off
rem Build JiYuTrainer.dll (kernel driver layer).
rem Usage: Build.bat ^<x64^|x86^> [source dir] [output dir]
setlocal enableextensions

if "%~1"=="" goto usage
set "ARCH=%~1"
set "SRC=%~2"
if "%SRC%"=="" set "SRC=%CD%"
set "OUT=%~3"
if "%OUT%"=="" set "OUT=%SRC%\..\Build\Native\JiYuTrainer"

if /I "%ARCH%"=="x64" (
    call "C:\BuildTools\VC\Auxiliary\Build\vcvars64.bat" >nul
) else if /I "%ARCH%"=="x86" (
    call "C:\BuildTools\VC\Auxiliary\Build\vcvarsall.bat" x86 >nul
) else (
    echo Unknown architecture: %ARCH%
    exit /b 2
)
if errorlevel 1 goto failed

pushd "%SRC%"
cl /nologo /LD /MT /O2 /EHsc /D_CRT_SECURE_NO_WARNINGS /D_CRT_NONSTDC_NO_DEPRECATE /DUNICODE /D_UNICODE /DJTEXPORT /utf-8 ^
    App.cpp JiYuApi.cpp TrainerWorker.cpp Logger.cpp NtHlp.cpp RegHlp.cpp ^
    StringHlp.cpp StringSplit.cpp PathHelper.cpp SysHlp.cpp SettingHlp.cpp MsgCenter.cpp ^
    /Fe:JiYuTrainer.dll ^
    /link Ntdll.lib Iphlpapi.lib Shlwapi.lib Shell32.lib Comdlg32.lib Comctl32.lib Advapi32.lib User32.lib Gdi32.lib
if errorlevel 1 goto failed_pop

if not exist "%OUT%" mkdir "%OUT%"
if /I "%ARCH%"=="x86" (
    copy /Y JiYuTrainer.dll "%OUT%\NeoJiYuTrainerHostX86.dll" >nul
    cl /nologo /MT /O2 /EHsc /utf-8 /D_CRT_SECURE_NO_WARNINGS Inject32.cpp ^
        /Fe:NeoJiYuTrainerInject32.exe kernel32.lib
    if errorlevel 1 goto failed_pop
    copy /Y NeoJiYuTrainerInject32.exe "%OUT%\NeoJiYuTrainerInject32.exe" >nul
) else (
    copy /Y JiYuTrainer.dll "%OUT%\NeoJiYuTrainerHostX64.dll" >nul
)
if errorlevel 1 (
    echo COPY_FAILED %ARCH%
    exit /b 1
)
popd
echo BUILD_OK %ARCH%
exit /b 0

:failed_pop
popd
:failed
echo BUILD_FAILED %ARCH%
exit /b 1

:usage
echo Usage: Build.bat ^<x64^|x86^> [source dir] [output dir]
exit /b 2
