# -*- coding: utf-8 -*-
"""
??????????
- ?? Go CTP ????????
- Python ?????????
"""

import signal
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
    cleaned = False

    # 注册退出时清理 PID
    def cleanup(remove_pid_file: bool = False):
        nonlocal cleaned
        if cleaned:
            if remove_pid_file:
                remove_pid()
            return
        cleaned = True

        app.stop_monitoring()
        sw = app.status_window
        if sw:
            try:
                sw.shutdown()
            except Exception:
                pass
            app.status_window = None
        if remove_pid_file:
            remove_pid()

    # 替换原有的 on_quit
    def on_quit_with_cleanup(*_args):
        cleanup()
        if app.icon:
            app.icon.stop()

    app.on_quit = on_quit_with_cleanup

    if hasattr(signal, "SIGINT"):
        signal.signal(signal.SIGINT, on_quit_with_cleanup)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, on_quit_with_cleanup)

    try:
        app.run()
    except KeyboardInterrupt:
        on_quit_with_cleanup()
    finally:
        cleanup(remove_pid_file=True)


if __name__ == "__main__":
    main()
