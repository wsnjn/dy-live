@echo off
rem Recreate the "Pulse" desktop shortcut after cloning the repo on a new machine.
setlocal
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0创建桌面快捷方式.ps1"
if errorlevel 1 (
  echo.
  echo Failed. Run this from the repo root or check whether PowerShell is available.
)
pause
