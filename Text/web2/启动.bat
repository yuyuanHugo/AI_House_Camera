@echo off
chcp 65001 >nul
REM 回放助手监控台：启动服务并打开浏览器
REM node 自动探测：PATH -> 本文件夹 node.exe -> 标准安装目录
setlocal
cd /d "%~dp0"

set "NODE_EXE="
where node >nul 2>nul && set "NODE_EXE=node"
if not defined NODE_EXE if exist "%~dp0node.exe" set "NODE_EXE=%~dp0node.exe"
if not defined NODE_EXE if exist "%ProgramFiles%\nodejs\node.exe" set "NODE_EXE=%ProgramFiles%\nodejs\node.exe"
if not defined NODE_EXE if exist "%ProgramFiles(x86)%\nodejs\node.exe" set "NODE_EXE=%ProgramFiles(x86)%\nodejs\node.exe"
if not defined NODE_EXE if exist "%LOCALAPPDATA%\Programs\nodejs\node.exe" set "NODE_EXE=%LOCALAPPDATA%\Programs\nodejs\node.exe"
if not defined NODE_EXE (
    echo [x] 没找到 Node.js，请先安装 18 以上版本： https://nodejs.org
    echo     或者把 node.exe 放到本文件夹里。
    pause
    exit /b 1
)

echo 正在启动 http://127.0.0.1:8793 ...
start "" http://127.0.0.1:8793
"%NODE_EXE%" server.js 8793
pause
