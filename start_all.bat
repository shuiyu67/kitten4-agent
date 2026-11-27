@echo off
chcp 65001 >nul
cd /d "%~dp0"

set "PYEXE=%~dp0_venv\python.exe"
if not exist "%PYEXE%" set "PYEXE=python"

echo [1/3] starting bridge daemon (127.0.0.1:8765/8766) ...
start "kitten4-bridge" /min "%PYEXE%" "%~dp0bridge_daemon.py"

timeout /t 2 /nobreak >nul

echo [2/3] starting Edge with extension (debug port 9222) ...
start "kitten4-edge" /min "%PYEXE%" "%~dp0browser_daemon.py"

echo [3/3] waiting for handshake ...
timeout /t 6 /nobreak >nul

"%PYEXE%" -c "import http.client,json,sys;c=http.client.HTTPConnection('127.0.0.1',8766,timeout=5);c.request('GET','/health');print('  bridge ->',c.getresponse().read().decode())"

echo.
echo Done. Keep this folder. Two minimized windows are the daemons.
echo Close them (or run stop_all.bat) to shut everything down.
echo.
pause
