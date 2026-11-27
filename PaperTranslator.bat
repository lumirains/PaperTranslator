@echo off
rem 双击启动：用 pythonw 跑，不留命令行窗口（会闪一下黑框，零点几秒）
cd /d "%~dp0"

set "PYW=D:\Tools\Anaconda\envs\translator\pythonw.exe"
if not exist "%PYW%" set "PYW=pythonw"

start "" "%PYW%" "%~dp0run.py"
exit /b
