@echo off
REM Builds the Windows app (dist\iNeuron-NetSync.exe) with the compiler that is part of Windows.
REM Nothing has to be installed. Double-click, or run from a command window.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0build_windows.ps1"
set BUILD_RESULT=%errorlevel%
echo.
pause
exit /b %BUILD_RESULT%
