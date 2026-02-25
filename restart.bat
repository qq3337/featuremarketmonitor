@echo off
chcp 65001 >nul
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
cd /d "%~dp0"

echo 正在退出运行中的程序...
D:\Python\Python311\python.exe market_monitor.py --quit

rem wait for old process to fully exit
set /a tries=0
:wait_loop
if %tries% geq 10 goto start_app
timeout /t 1 /nobreak >nul
set /a tries+=1
if not exist tmp\monitor.pid goto start_app
goto wait_loop

:start_app
if exist tmp\monitor.pid del /f tmp\monitor.pid

echo 正在启动程序...
start "" D:\Python\Python311\python.exe market_monitor.py
timeout /t 3 /nobreak >nul
