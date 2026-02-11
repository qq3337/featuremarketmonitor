# -*- coding: utf-8 -*-
"""???????PID ??????"""

import os
import signal
import sys
import time
from typing import Optional

import psutil

from .core import PID_FILE

def write_pid():
    """写入当前进程 PID"""
    pid_dir = os.path.dirname(PID_FILE)
    if pid_dir:
        os.makedirs(pid_dir, exist_ok=True)
    with open(PID_FILE, "w") as f:
        f.write(str(os.getpid()))


def read_pid() -> Optional[int]:
    """读取 PID 文件"""
    if os.path.exists(PID_FILE):
        try:
            with open(PID_FILE, "r") as f:
                return int(f.read().strip())
        except:
            return None
    return None


def remove_pid():
    """删除 PID 文件"""
    if os.path.exists(PID_FILE):
        os.remove(PID_FILE)


def is_running(pid: int) -> bool:
    """检查进程是否运行"""
    try:
        return psutil.pid_exists(pid)
    except:
        return False


def quit_running():
    """退出正在运行的程序"""
    pid = read_pid()
    if pid and is_running(pid):
        try:
            if sys.platform == "win32":
                os.kill(pid, signal.SIGINT)
            else:
                os.kill(pid, signal.SIGTERM)

            print(f"已发送退出信号到进程 {pid}")
            time.sleep(1.2)

            if is_running(pid):
                proc = psutil.Process(pid)
                children = proc.children(recursive=True)
                for child in children:
                    try:
                        child.terminate()
                    except Exception:
                        pass
                proc.terminate()
                print(f"已强制终止进程 {pid}")

                time.sleep(1.0)
                if is_running(pid):
                    for child in children:
                        try:
                            child.kill()
                        except Exception:
                            pass
                    proc.kill()
                    print(f"已强制杀死进程 {pid}")

            # 最后兜底：仍存活则使用 taskkill 强制结束整棵进程树
            if is_running(pid) and sys.platform == "win32":
                os.system(f"taskkill /PID {pid} /T /F >nul 2>&1")
                if not is_running(pid):
                    print(f"已通过 taskkill 强制结束进程树 {pid}")

            remove_pid()
            return True
        except Exception as e:
            print(f"退出失败: {e}")
            return False

    print("程序未运行")
    remove_pid()
    return True


# ==================== 主程序 ====================
