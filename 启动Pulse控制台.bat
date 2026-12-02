@echo off
rem Pulse Console launcher - start server if needed, then open the console page.
rem ASCII only on purpose: cmd decodes .bat with the console codepage.
setlocal EnableExtensions
cd /d "%~dp0"

set "PORT=8765"
set "URL=http://localhost:%PORT%"
set "PY=%~dp0.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"

call :port_open
if not errorlevel 1 goto open_browser

echo Starting Pulse console server ...
start "Pulse Server (close this window to stop)" /min "%PY%" -u -m pulse.server

set /a tries=0
:wait_ready
call :port_open
if not errorlevel 1 goto open_browser
set /a tries+=1
if %tries% GEQ 20 goto failed
timeout /t 1 /nobreak >nul
goto wait_ready

:failed
echo.
echo Server did not start within 20s. Check the minimized "Pulse Server" window.
pause
exit /b 1

:open_browser
rem Set PULSE_NO_BROWSER=1 when you only want the server (e.g. for a scheduled task).
if not "%PULSE_NO_BROWSER%"=="1" start "" "%URL%"
exit /b 0

:port_open
powershell -NoProfile -Command "$c=New-Object Net.Sockets.TcpClient; try{$c.Connect('127.0.0.1',%PORT%)}catch{exit 1} finally{$c.Dispose()}"
exit /b %errorlevel%
