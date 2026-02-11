# -*- coding: utf-8 -*-
"""
??????????
- ?? Go CTP ????????
- Python ?????????
"""

import sys

from monitor.ui import MonitorApp
from monitor.runtime import (
    quit_running,
    read_pid,
    remove_pid,
    is_running,
    write_pid,
)

def main():
    # 检查命令行参数
    if len(sys.argv) > 1:
        if sys.argv[1] in ("--quit", "-q", "quit"):
            quit_running()
            return
        elif sys.argv[1] in ("--help", "-h", "help"):
            print("期货行情监控托盘程序")
            print("")
            print("用法:")
            print("  python market_monitor.py         # 启动程序")
            print("  python market_monitor.py --quit  # 退出正在运行的程序")
            print("  python market_monitor.py --help  # 显示帮助")
            return

    pid = read_pid()
    if pid and is_running(pid):
        print(f"程序已在运行 (PID: {pid})")
        print("如需重启，请先运行: python market_monitor.py --quit")
        return

    print("=" * 50)
    print("期货行情监控托盘程序")
    print("=" * 50)

    # 写入 PID
    write_pid()

    app = MonitorApp()

    # 注册退出时清理 PID
    def cleanup():
        app.stop_monitoring()
        remove_pid()
        sw = app.status_window
        if sw and sw.is_ready():
            try:
                sw.schedule(sw.destroy)
            except Exception:
                pass

    # 替换原有的 on_quit
    original_on_quit = app.on_quit

    def on_quit_with_cleanup():
        cleanup()
        if app.icon:
            app.icon.stop()

    app.on_quit = on_quit_with_cleanup

    try:
        app.run()
    finally:
        remove_pid()


if __name__ == "__main__":
    main()
