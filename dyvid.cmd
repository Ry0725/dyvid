@echo off
rem 命令行处理：dyvid.cmd <抖音链接或本地视频> [参数...]
setlocal
set "HERE=%~dp0"
if not exist "%HERE%data" mkdir "%HERE%data"
set "TEMP=%HERE%data\tmp"
set "TMP=%HERE%data\tmp"
set "HF_ENDPOINT=https://hf-mirror.com"
set "PYTHONIOENCODING=utf-8"
"%HERE%..\pw-venv\Scripts\python.exe" "%HERE%dyvid.py" %*
endlocal
