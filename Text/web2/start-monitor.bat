@echo off
chcp 65001 >nul
REM 回放助手监控台：后台常驻（含定时任务调度器）
REM 复用 start-monitor.vbs 的 node 自动探测，不再写死某台机器的路径
cd /d "%~dp0"
start "" /min wscript.exe "%~dp0start-monitor.vbs"
exit /b 0
