@echo off
chcp 65001 >nul
REM 声音识别：默认从麦克风实时转写；加 --input 文件.mp4 可直接识别视频里的声音
setlocal
cd /d "%~dp0"
set "PY=%~dp0.venv\Scripts\python.exe"
set "PYTHONIOENCODING=utf-8"
if not exist "%PY%" (
    echo [x] 未找到虚拟环境，请先运行 setup_env.bat
    pause
    exit /b 1
)
"%PY%" -m sounds_recorder %*
pause