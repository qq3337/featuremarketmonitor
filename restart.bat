@echo off
chcp 65001 >nul
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8

echo 正在退出运行中的程序...
D:\Python\Python311\python.exe market_monitor.py --quit

timeout /t 2 /nobreak >nul

echo 正在启动程序...
D:\Python\Python311\python.exe market_monitor.py
