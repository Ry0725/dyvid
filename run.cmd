@echo off
rem 启动图形界面（不弹控制台）
setlocal
set "HERE=%~dp0"
if not exist "%HERE%data" mkdir "%HERE%data"
set "TEMP=%HERE%data\tmp"
set "TMP=%HERE%data\tmp"
set "PYTHONIOENCODING=utf-8"
set "HF_ENDPOINT=https://hf-mirror.com"
start "" "%HERE%..\pw-venv\Scripts\pythonw.exe" "%HERE%app.py"
endlocal
