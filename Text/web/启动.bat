@echo off
chcp 65001 >nul
REM Text Agent 网页版：本地服务 + 浏览器
setlocal
cd /d "%~dp0"

set "NODE_EXE=node"
where node >nul 2>nul
if errorlevel 1 (
    if exist "C:\Users\hugoy\nodejs-rea\node.exe" (
        set "NODE_EXE=C:\Users\hugoy\nodejs-rea\node.exe"
    ) else (
        echo [x] 没找到 Node.js，请先安装： https://nodejs.org
        pause
        exit /b 1
    )
)

echo 正在启动 http://127.0.0.1:8790 ...
start "" http://127.0.0.1:8790
"%NODE_EXE%" server.js 8790
pause