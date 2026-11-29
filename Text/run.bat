@echo off
chcp 65001 >nul
REM 交互式问答：读取视频报告 + 声音转写，随便问
setlocal
cd /d "%~dp0"
set "PY=%~dp0.venv\Scripts\python.exe"
set "PYTHONIOENCODING=utf-8"
if not exist "%PY%" (
    echo [x] 未找到虚拟环境，请先运行 setup_env.bat
    pause
    exit /b 1
)
"%PY%" -m text_agent %*
pause