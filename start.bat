@echo off
chcp 65001 >nul
cd /d "%~dp0"

rem 优先使用本机已配置的 conda 环境，找不到就退回 PATH 里的 python
set "PY=D:\Tools\Anaconda\envs\translator\python.exe"
if not exist "%PY%" set "PY=python"

"%PY%" run.py
if errorlevel 1 (
    echo.
    echo 程序异常退出，错误信息见上方。
    pause
)
