@echo off
chcp 65001 >nul
REM 视频 -> 介绍文字（本地 AI）
REM 用法： run.bat 视频路径或目录 [参数]
REM    run.bat demo.mp4
REM    run.bat "C:\Users\me\Desktop" --prefix 10
REM    run.bat "C:\Users\me\Desktop\10*.mp4" --vlm --vlm-4bit
setlocal
cd /d "%~dp0"
set "PY=%~dp0.venv\Scripts\python.exe"
set "PYTHONIOENCODING=utf-8"
if not exist "%PY%" (
    echo [x] 未找到虚拟环境，请先运行 setup_env.bat
    pause
    exit /b 1
)
"%PY%" -m video_describer %*
pause