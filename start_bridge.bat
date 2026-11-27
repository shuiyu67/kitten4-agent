@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================
echo  Kitten4 Agent Bridge
echo  HTTP  http://127.0.0.1:8766/health
echo  WS    ws://127.0.0.1:8765/ws
echo ============================================
python bridge\kitten_bridge.py
pause
