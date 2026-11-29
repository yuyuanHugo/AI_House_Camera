@echo off
chcp 65001 >nul
REM 创建虚拟环境并安装依赖；模型缓存由 netenv 按剩余空间自动选
setlocal
cd /d "%~dp0"
set "PY=%~dp0.venv\Scripts\python.exe"

echo [1/3] 创建虚拟环境...
if not exist "%PY%" (
    python -m venv "%~dp0.venv"
) else (
    echo     已存在，跳过。
)

echo [2/3] 安装依赖...
"%PY%" -m pip install --no-cache-dir -i https://mirrors.aliyun.com/pypi/simple/ -r "%~dp0requirements.txt"
"%PY%" -m pip install --no-cache-dir -i https://mirrors.aliyun.com/pypi/simple/ torch --index-url https://download.pytorch.org/whl/cpu

echo [3/3] 预下载模型（首次需要联网，国内可先 set HF_ENDPOINT=https://hf-mirror.com）...
"%PY%" -m video_describer.model_download all

echo.
echo 完成。把视频拖到 run.bat 上，或运行 run.bat 视频路径。
endlocal
pause