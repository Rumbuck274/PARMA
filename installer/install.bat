@echo off
setlocal
REM PARMA Windows Installer Launcher
REM Invokes Install.ps1 with ExecutionPolicy Bypass so double-clicking works cleanly.

set "SCRIPT_DIR=%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%SCRIPT_DIR%Install.ps1" %*
set "EXIT_CODE=%ERRORLEVEL%"

if not "%EXIT_CODE%"=="0" (
    echo.
    echo PARMA installation failed with exit code %EXIT_CODE%.
    pause
)
exit /b %EXIT_CODE%
