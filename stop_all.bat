@echo off
chcp 65001 >nul
cd /d "%~dp0"

set "PYEXE=%~dp0_venv\python.exe"
if not exist "%PYEXE%" set "PYEXE=python"

echo stopping bridge daemon ...
type nul > "%~dp0probe\bridge_stop.flag"
echo stopping edge daemon ...
type nul > "%~dp0probe\browser_stop.flag"

timeout /t 8 /nobreak >nul

del /q "%~dp0probe\bridge_stop.flag" 2>nul
del /q "%~dp0probe\browser_stop.flag" 2>nul

echo killing project Edge processes ...
powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name='msedge.exe'\" | Where-Object { $_.CommandLine -like '*edge_live*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"

echo killed.
pause
