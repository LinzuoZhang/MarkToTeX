@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Starting MarkToTeX on http://127.0.0.1:8090/ ...
start "" http://127.0.0.1:8090/
python server.py 8090
pause
