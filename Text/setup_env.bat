@echo off
chcp 65001 >nul
REM 创建虚拟环境并安装依赖（只依赖 requests + PyYAML，很快）
setlocal
cd /d "%~dp0"
set "PY=%~dp0.venv\Scripts\python.exe"

echo [1/2] 创建虚拟环境...
if not exist "%PY%" (
    python -m venv "%~dp0.venv"
) else (
    echo     已存在，跳过。
)

echo [2/2] 安装依赖...
"%PY%" -m pip install --no-cache-dir -i https://mirrors.aliyun.com/pypi/simple/ -r "%~dp0requirements.txt"

echo.
echo 完成。双击 run.bat 开始提问。
endlocal
pause