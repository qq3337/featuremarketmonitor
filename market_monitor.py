# -*- coding: utf-8 -*-
"""
期货行情监控托盘程序
- 使用 Go CTP 程序获取实时行情
- Python 负责托盘图标和通知
"""

import os
import re
import shutil
import sys
import time
import threading
import json
import logging
import signal
import socket
import select
import base64
import ssl
import psutil
from dataclasses import dataclass, asdict
from typing import Dict, Optional, List, Tuple
from datetime import datetime
from pathlib import Path
from subprocess import Popen, PIPE
from urllib.parse import urlparse

import pystray
from PIL import Image, ImageDraw
import tkinter as tk
from tkinter import ttk, messagebox

# 配置文件路径
CONFIG_FILE = "monitor_config.json"
LOG_FILE = "monitor.log"
PID_FILE = "monitor.pid"
GO_CTP_PATH = "../trend_analysis/src/iron_ore_ctp"
GO_EXE_HINTS = [
    r"V:\tools\develop\go\go1.25.6.windows-amd64\go\bin\go.exe",
]
DEFAULT_CTP_FRONTS = [
    "tcp://182.254.243.31:30011",
    "tcp://182.254.243.31:30012",
    "tcp://182.254.243.31:30013",
]
DEFAULT_CTP_FRONT = DEFAULT_CTP_FRONTS[0]
FRONT_CONNECT_TIMEOUT_SEC = 12
DEFAULT_PROXY_SERVER = "http://127.0.0.1:2082"
DEFAULT_OPEN_STATUS_ON_START = False

# 设置日志
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.FileHandler(LOG_FILE, encoding="utf-8"), logging.StreamHandler()],
)
logger = logging.getLogger(__name__)


@dataclass
class AlertRule:
    """提醒规则"""

    symbol: str  # 合约代码，例如 "i2605", "au2606"
    name: str  # 名称
    upper_price: float = 0
    lower_price: float = 0
    upper_change_pct: float = 0
    lower_change_pct: float = 0
    enabled: bool = True


@dataclass
class TickData:
    """Tick 数据"""

    symbol: str
    last_price: float = 0.0
    open_price: float = 0.0
    highest_price: float = 0.0
    lowest_price: float = 0.0
    volume: int = 0
    open_interest: float = 0.0
    update_time: str = ""


class ConfigManager:
    """配置管理器"""

    DEFAULT_RULES = [
        AlertRule(
            symbol="i2605", name="铁矿石2605", upper_change_pct=2, lower_change_pct=2
        ),
        AlertRule(
            symbol="au2606", name="黄金2606", upper_change_pct=1, lower_change_pct=1
        ),
    ]

    def __init__(self):
        self.rules: List[AlertRule] = []
        self.ctp_user = "cnnjly"
        self.ctp_pass = ""
        self.proxy_server = DEFAULT_PROXY_SERVER
        self.preferred_front = DEFAULT_CTP_FRONT
        self.open_status_on_start = DEFAULT_OPEN_STATUS_ON_START
        self.load()

    def load(self):
        if os.path.exists(CONFIG_FILE):
            try:
                with open(CONFIG_FILE, "r", encoding="utf-8-sig") as f:
                    data = json.load(f)
                    self.rules = [AlertRule(**r) for r in data.get("rules", [])]
                    self.ctp_user = data.get("ctp_user", "") or self.ctp_user
                    self.ctp_pass = data.get("ctp_pass", "")
                    self.proxy_server = data.get("proxy_server", DEFAULT_PROXY_SERVER)
                    self.preferred_front = (
                        data.get("preferred_front", DEFAULT_CTP_FRONT)
                        or DEFAULT_CTP_FRONT
                    )
                    self.open_status_on_start = bool(
                        data.get("open_status_on_start", DEFAULT_OPEN_STATUS_ON_START)
                    )
                logger.info(f"配置已加载 {len(self.rules)} 条规则")
            except Exception as e:
                logger.error(f"加载配置失败: {e}")
                self.rules = self.DEFAULT_RULES.copy()
                self.proxy_server = DEFAULT_PROXY_SERVER
                self.preferred_front = DEFAULT_CTP_FRONT
                self.open_status_on_start = DEFAULT_OPEN_STATUS_ON_START
        else:
            self.rules = self.DEFAULT_RULES.copy()
            self.proxy_server = DEFAULT_PROXY_SERVER
            self.preferred_front = DEFAULT_CTP_FRONT
            self.open_status_on_start = DEFAULT_OPEN_STATUS_ON_START
            self.save()

    def save(self):
        try:
            data = {
                "rules": [asdict(r) for r in self.rules],
                "ctp_user": self.ctp_user,
                "ctp_pass": self.ctp_pass,
                "proxy_server": self.proxy_server or "",
                "preferred_front": self.preferred_front or DEFAULT_CTP_FRONT,
                "open_status_on_start": bool(self.open_status_on_start),
            }
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            logger.info("配置已保存")
        except Exception as e:
            logger.error(f"保存配置失败: {e}")

    def add_rule(self, rule: AlertRule):
        for i, r in enumerate(self.rules):
            if r.symbol == rule.symbol:
                self.rules[i] = rule
                return
        self.rules.append(rule)
        self.save()

    def remove_rule(self, symbol: str):
        self.rules = [r for r in self.rules if r.symbol != symbol]
        self.save()

    def get_enabled_symbols(self) -> List[str]:
        return [r.symbol for r in self.rules if r.enabled]

    def get_rule(self, symbol: str) -> Optional[AlertRule]:
        for r in self.rules:
            if r.symbol == symbol:
                return r
        return None


class CTPRunner:
    """CTP Go 程序运行器"""

    def __init__(self, config: ConfigManager):
        self.config = config
        self.process: Optional[Popen] = None
        self.running = False
        self.tick_callbacks: List[callable] = []
        self.tick_data: Dict[str, TickData] = {}
        self.base_prices: Dict[str, float] = {}
        self.reader_thread: Optional[threading.Thread] = None
        self.stderr_thread: Optional[threading.Thread] = None
        self.tick_file_thread: Optional[threading.Thread] = None
        self.stderr_lines: List[str] = []
        self.status: str = "未连接"
        self.last_tick_time: str = "-"
        self.start_timestamp: float = 0.0
        self.proxy_forwarder: Optional["ProxyForwarder"] = None
        self.current_front: str = ""
        self.tick_output_path: str = ""

    def _parse_front_text(self, front_text: str) -> Tuple[str, int]:
        front = (front_text or "").strip()
        if not front:
            raise ValueError("前置地址为空")
        if front.startswith("tcp://"):
            front = front[len("tcp://") :]

        host, port_str = front.split(":", 1)
        return host.strip(), int(port_str.strip())

    def _get_front_candidates(self) -> List[str]:
        env_front = (os.environ.get("CTP_MD_FRONT") or "").strip()
        if env_front:
            parts = [p.strip() for p in env_front.split(",") if p.strip()]
            return parts or [env_front]

        fronts = DEFAULT_CTP_FRONTS.copy()
        preferred = (self.config.preferred_front or "").strip()
        if preferred and preferred in fronts:
            fronts.remove(preferred)
            fronts.insert(0, preferred)
        elif preferred:
            fronts.insert(0, preferred)

        deduped: List[str] = []
        for front in fronts:
            if front and front not in deduped:
                deduped.append(front)
        return deduped

    def _parse_front(self) -> Tuple[str, int]:
        return self._parse_front_text(DEFAULT_CTP_FRONT)

    def _normalize_front(self, host: str, port: int) -> str:
        return f"tcp://{host}:{port}"

    def _build_go_command(self, go_exe: str, front: str, out_path: str) -> List[str]:
        return [
            go_exe,
            "run",
            "./src/iron_ore_ctp",
            "-front",
            front,
            "-out",
            out_path,
            "-user",
            self.config.ctp_user,
            "-pass",
            self.config.ctp_pass,
            "-auto-main",
            "-instruments",
            ",".join(self.config.get_enabled_symbols()),
        ]

    def _cleanup_proxy_forwarder(self):
        if self.proxy_forwarder:
            self.proxy_forwarder.stop()
            self.proxy_forwarder = None

    def _prepare_front_with_proxy(self, front: str) -> str:
        target_host, target_port = self._parse_front_text(front)
        front = self._normalize_front(target_host, target_port)

        proxy_text = (self.config.proxy_server or "").strip()
        if not proxy_text:
            return front

        forwarder = ProxyForwarder(proxy_text, target_host, target_port)
        local_host, local_port = forwarder.start()
        self.proxy_forwarder = forwarder

        proxied_front = self._normalize_front(local_host, local_port)
        logger.info(
            f"已启用外网代理隧道: 前置 {target_host}:{target_port} 经代理 {proxy_text} 出网（本地转发 {local_host}:{local_port}）"
        )
        return proxied_front

    def _start_single_front(self, go_exe: str, front: str) -> bool:
        self._cleanup_proxy_forwarder()
        front_to_use = front
        try:
            front_to_use = self._prepare_front_with_proxy(front)
        except Exception as e:
            logger.error(f"代理配置不可用，回退直连前置: {e}")

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.tick_output_path = str(
            (Path("../trend_analysis/data") / f"monitor_ticks_{timestamp}.jsonl").resolve()
        )
        logger.info(f"Tick 输出文件: {self.tick_output_path}")

        cmd = self._build_go_command(go_exe, front_to_use, self.tick_output_path)
        logger.info(f"启动 CTP: {' '.join(cmd)}")

        try:
            env = os.environ.copy()
            proxy_text = (self.config.proxy_server or "").strip()
            if proxy_text:
                env["HTTP_PROXY"] = proxy_text
                env["HTTPS_PROXY"] = proxy_text
                env["ALL_PROXY"] = proxy_text
                logger.info(f"已设置子进程代理环境: {proxy_text}")

            if not env.get("CC") and Path(r"D:\cygwin64\bin\x86_64-w64-mingw32-gcc.exe").exists():
                env["CC"] = r"D:\cygwin64\bin\x86_64-w64-mingw32-gcc.exe"
            if not env.get("CXX") and Path(r"D:\cygwin64\bin\x86_64-w64-mingw32-g++.exe").exists():
                env["CXX"] = r"D:\cygwin64\bin\x86_64-w64-mingw32-g++.exe"

            mingw_runtime_dir = (
                r"D:\cygwin64\usr\x86_64-w64-mingw32\sys-root\mingw\bin"
            )
            path_items = []
            if Path(mingw_runtime_dir).exists():
                path_items.append(mingw_runtime_dir)

            ctp_dll_dir = self.find_ctp_dll_dir()
            if ctp_dll_dir:
                path_items.append(ctp_dll_dir)
                logger.info(f"使用 CTP DLL 目录: {ctp_dll_dir}")
            if path_items:
                env["PATH"] = ";".join(path_items) + ";" + env.get("PATH", "")

            self.tick_data = {}
            self.base_prices = {}
            self.stderr_lines = []
            self.status = "启动中"
            self.last_tick_time = "-"
            self.start_timestamp = time.time()
            self.current_front = front

            self.process = Popen(
                cmd,
                stdout=PIPE,
                stderr=PIPE,
                text=True,
                bufsize=1,
                cwd="../trend_analysis",
                env=env,
            )
            self.running = True

            self.reader_thread = threading.Thread(target=self._read_output, daemon=True)
            self.reader_thread.start()

            self.stderr_thread = threading.Thread(target=self._read_stderr, daemon=True)
            self.stderr_thread.start()

            self.tick_file_thread = threading.Thread(target=self._read_tick_file, daemon=True)
            self.tick_file_thread.start()

            for _ in range(FRONT_CONNECT_TIMEOUT_SEC * 10):
                time.sleep(0.1)
                exit_code = self.process.poll() if self.process else None
                if exit_code is not None:
                    detail = (
                        " | ".join(self.stderr_lines[-3:])
                        if self.stderr_lines
                        else "无错误输出"
                    )
                    logger.error(f"CTP 进程启动后立即退出 (code={exit_code}): {detail}")
                    self.running = False
                    self.status = "启动失败"
                    self.process = None
                    self._cleanup_proxy_forwarder()
                    return False

                if self._is_connected_status(self.status):
                    logger.info(f"CTP 前置连接成功: {front}")
                    return True

            logger.warning(f"前置连接超时 {FRONT_CONNECT_TIMEOUT_SEC}s: {front}")
            self._stop_process_tree()
            self._cleanup_proxy_forwarder()
            self.running = False
            self.status = "已启动，等待连接"
            return False
        except Exception as e:
            logger.error(f"启动 CTP 失败: {e}")
            self.status = "启动失败"
            self._cleanup_proxy_forwarder()
            self.running = False
            return False

    def _is_connected_status(self, status: str) -> bool:
        status = (status or "").strip()
        if not status:
            return False

        prefixes = (
            "前置已连接",
            "认证成功",
            "登录成功",
            "订阅成功",
            "行情接收中",
        )
        return any(status.startswith(prefix) for prefix in prefixes)

    def cleanup_stale_processes(self):
        """清理可能残留的 CTP/go run 进程，避免僵尸子进程影响新会话"""
        current_pid = os.getpid()
        killed = 0

        for proc in psutil.process_iter(["pid", "name", "cmdline"]):
            try:
                pid = proc.info.get("pid")
                if not pid or pid == current_pid:
                    continue

                name = (proc.info.get("name") or "").lower()
                cmdline = " ".join(proc.info.get("cmdline") or []).lower()

                is_ctp_binary = (
                    name == "iron_ore_ctp.exe" and "iron_ore_ctp" in cmdline
                )
                is_go_run_ctp = (
                    name == "go.exe"
                    and "go" in cmdline
                    and " run " in f" {cmdline} "
                    and "iron_ore_ctp" in cmdline
                )

                if not (is_ctp_binary or is_go_run_ctp):
                    continue

                proc.kill()
                killed += 1
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
            except Exception:
                continue

        if killed:
            logger.warning(f"已清理遗留 CTP 进程 {killed} 个")

    def _stop_process_tree(self):
        if not self.process:
            return

        try:
            parent = psutil.Process(self.process.pid)
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            parent = None

        try:
            if parent:
                children = parent.children(recursive=True)
                for child in children:
                    try:
                        child.terminate()
                    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                        continue

                _, alive_children = psutil.wait_procs(children, timeout=2)
                for child in alive_children:
                    try:
                        child.kill()
                    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                        continue

                try:
                    parent.terminate()
                except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                    pass

                try:
                    parent.wait(timeout=3)
                except (psutil.TimeoutExpired, psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                    try:
                        parent.kill()
                    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                        pass
            else:
                self.process.terminate()
                try:
                    self.process.wait(timeout=3)
                except Exception:
                    self.process.kill()
        finally:
            self.process = None

    def _get_ctp_go_version(self) -> Optional[str]:
        trend_analysis_dir = Path("../trend_analysis")
        go_mod_file = trend_analysis_dir / "go.mod"
        if not go_mod_file.exists():
            return None

        try:
            content = go_mod_file.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return None

        match = re.search(r"github\.com/kkqy/ctp-go\s+(v[^\s]+)", content)
        if not match:
            return None
        return match.group(1)

    def find_ctp_dll_dir(self) -> Optional[str]:
        gopath = os.environ.get("GOPATH") or str(Path.home() / "go")
        base = Path(gopath) / "pkg" / "mod" / "github.com" / "kkqy"
        if not base.exists():
            return None

        candidates: List[Path] = []
        ctp_go_version = self._get_ctp_go_version()
        if ctp_go_version:
            preferred = base / f"ctp-go@{ctp_go_version}" / "windows" / "x64"
            candidates.append(preferred)

        for path in sorted(base.glob("ctp-go@*/windows/x64")):
            if path not in candidates:
                candidates.append(path)

        for path in candidates:
            md = path / "thostmduserapi_se.dll"
            td = path / "thosttraderapi_se.dll"
            if md.exists() and td.exists():
                return str(path)
        return None

    def add_tick_callback(self, callback):
        if callback not in self.tick_callbacks:
            self.tick_callbacks.append(callback)

    def start(self):
        if self.running:
            return

        if not self.config.ctp_user or not self.config.ctp_pass:
            logger.error("未配置 CTP 账号")
            return False

        if not self.find_go_program():
            logger.error("未找到 Go CTP 程序")
            return False

        self.cleanup_stale_processes()
        self._cleanup_proxy_forwarder()

        go_exe = self.find_go_executable()
        if not go_exe:
            logger.error("未找到 go.exe，请安装 Go 或将 go.exe 加入 PATH")
            return False

        fronts = self._get_front_candidates()
        logger.info(f"准备连接前置列表: {', '.join(fronts)}")

        for idx, front in enumerate(fronts, start=1):
            logger.info(f"尝试前置({idx}/{len(fronts)}): {front}")
            if self._start_single_front(go_exe, front):
                return True

        logger.error("所有前置地址连接失败")
        self.status = "启动失败"
        return False

    def _read_output(self):
        while self.running and self.process:
            line = self.process.stdout.readline()
            if not line:
                break

            line = line.strip()
            if not line:
                continue

            if line.startswith("STATUS:"):
                self._handle_status_line(line)
            else:
                logger.info(f"CTP stdout: {line}")

    def _read_tick_file(self):
        tick_file = Path(self.tick_output_path)
        waited = 0.0
        while self.running and waited < 30 and not tick_file.exists():
            time.sleep(0.2)
            waited += 0.2

        if not tick_file.exists():
            logger.warning(f"Tick 文件未创建: {self.tick_output_path}")
            return

        try:
            with open(tick_file, "r", encoding="utf-8", errors="ignore") as f:
                while self.running and self.process:
                    line = f.readline()
                    if not line:
                        if self.process and self.process.poll() is not None:
                            break
                        time.sleep(0.1)
                        continue

                    line = line.strip()
                    if not line:
                        continue

                    try:
                        data = json.loads(line)
                        if "instrument_id" in data:
                            self._handle_tick(data)
                    except json.JSONDecodeError:
                        continue
        except Exception as e:
            logger.error(f"读取 Tick 文件失败: {e}")

    def _handle_status_line(self, line: str):
        logger.info(f"CTP status: {line}")
        payload = line.removeprefix("STATUS:").strip()
        if not payload:
            return

        parts = payload.split(maxsplit=1)
        code = parts[0]
        detail = parts[1] if len(parts) > 1 else ""

        if code == "FRONT_CONNECTED":
            self.status = "前置已连接"
        elif code == "FRONT_DISCONNECTED":
            self.status = "前置连接断开"
        elif code == "AUTH_OK":
            self.status = "认证成功"
        elif code == "AUTH_ERR":
            self.status = f"认证失败: {detail}" if detail else "认证失败"
        elif code == "LOGIN_OK":
            self.status = f"登录成功: {detail}" if detail else "登录成功"
        elif code == "LOGIN_ERR":
            self.status = f"登录失败: {detail}" if detail else "登录失败"
        elif code == "LOGIN_REQ_ERR":
            self.status = f"登录请求失败: {detail}" if detail else "登录请求失败"
        elif code == "SUB_OK":
            self.status = f"订阅成功: {detail}" if detail else "订阅成功"
        elif code == "SUB_ERR":
            self.status = f"订阅失败: {detail}" if detail else "订阅失败"
        elif code == "SUB_EMPTY":
            self.status = "未配置订阅合约"
        elif code == "SUB_REQ_ERR":
            self.status = f"订阅请求失败: {detail}" if detail else "订阅请求失败"
        elif code == "SHUTDOWN":
            self.status = "已停止"
        else:
            self.status = payload

    def _read_stderr(self):
        while self.running and self.process:
            line = self.process.stderr.readline()
            if not line:
                break

            line = line.strip()
            if not line:
                continue

            if line == "exit status 15" and not self.running:
                continue

            self.stderr_lines.append(line)
            self.status = "运行异常（见日志）"
            if len(self.stderr_lines) > 50:
                self.stderr_lines.pop(0)
            logger.error(f"CTP stderr: {line}")

    def _handle_tick(self, data: dict):
        symbol = data.get("instrument_id", "").lower()
        if not symbol:
            return

        # 首次价格作为基准
        last_price = data.get("last_price", 0)
        if symbol not in self.base_prices and last_price > 0:
            self.base_prices[symbol] = last_price
            logger.info(f"{symbol} 基准价: {last_price:.2f}")

        # 更新 Tick 数据
        tick = TickData(
            symbol=symbol,
            last_price=last_price,
            highest_price=data.get("high_price", 0),
            lowest_price=data.get("low_price", 0),
            volume=data.get("volume", 0),
            open_interest=data.get("open_interest", 0),
            update_time=data.get("update_time", ""),
        )
        self.tick_data[symbol] = tick
        self.last_tick_time = tick.update_time or datetime.now().strftime("%H:%M:%S")
        self.status = "行情接收中"

        # 通知回调
        for callback in self.tick_callbacks:
            try:
                callback(tick)
            except Exception as e:
                logger.error(f"Tick 回调错误: {e}")

    def stop(self):
        self.running = False
        self.status = "已停止"
        self._stop_process_tree()
        self._cleanup_proxy_forwarder()

    def get_tick(self, symbol: str) -> Optional[TickData]:
        return self.tick_data.get(symbol.lower())

    def get_change_pct(self, symbol: str) -> float:
        tick = self.tick_data.get(symbol.lower())
        if not tick or tick.last_price == 0:
            return 0.0

        base = self.base_prices.get(symbol.lower(), tick.last_price)
        if base == 0:
            return 0.0
        return ((tick.last_price - base) / base) * 100

    def find_go_program(self) -> bool:
        """检查 Go 程序是否存在"""
        base_path = Path("../trend_analysis")
        src_path = base_path / "src" / "iron_ore_ctp"
        return src_path.exists()

    def find_go_executable(self) -> Optional[str]:
        go_path = shutil.which("go")
        if go_path:
            return go_path

        for candidate in GO_EXE_HINTS:
            if Path(candidate).exists():
                return candidate

        return None


class ProxyForwarder:
    """将本地端口通过 HTTP 代理 CONNECT 转发到目标前置地址"""

    def __init__(self, proxy_url: str, target_host: str, target_port: int):
        self.proxy_url = proxy_url.strip()
        self.target_host = target_host
        self.target_port = target_port

        self.proxy_host = ""
        self.proxy_port = 0
        self.proxy_scheme = "http"
        self.proxy_auth_header = ""

        self.server: Optional[socket.socket] = None
        self.server_thread: Optional[threading.Thread] = None
        self.stop_event = threading.Event()
        self.local_host = "127.0.0.1"
        self.local_port = 0

        self._parse_proxy_url()

    def _parse_proxy_url(self):
        parsed = urlparse(self.proxy_url)
        scheme = parsed.scheme.lower()
        if scheme not in ("http", "https"):
            raise ValueError("代理仅支持 http/https")
        if not parsed.hostname or not parsed.port:
            raise ValueError("代理地址缺少主机或端口")

        self.proxy_scheme = scheme
        self.proxy_host = parsed.hostname
        self.proxy_port = int(parsed.port)

        username = parsed.username
        password = parsed.password
        if username is not None:
            raw = f"{username}:{password or ''}".encode("utf-8")
            token = base64.b64encode(raw).decode("ascii")
            self.proxy_auth_header = f"Proxy-Authorization: Basic {token}\r\n"

    def start(self) -> Tuple[str, int]:
        self.server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.server.bind((self.local_host, 0))
        self.server.listen(8)
        self.server.settimeout(1.0)
        self.local_port = self.server.getsockname()[1]

        self.server_thread = threading.Thread(target=self._serve, daemon=True)
        self.server_thread.start()
        return self.local_host, self.local_port

    def stop(self):
        self.stop_event.set()
        if self.server:
            try:
                self.server.close()
            except Exception:
                pass
            self.server = None

    def _serve(self):
        if not self.server:
            return

        while not self.stop_event.is_set():
            try:
                client_sock, _ = self.server.accept()
            except socket.timeout:
                continue
            except OSError:
                break

            t = threading.Thread(target=self._handle_client, args=(client_sock,), daemon=True)
            t.start()

    def _handle_client(self, client_sock: socket.socket):
        upstream = None
        try:
            client_sock.settimeout(10)
            upstream = socket.create_connection((self.proxy_host, self.proxy_port), timeout=10)
            if self.proxy_scheme == "https":
                context = ssl.create_default_context()
                upstream = context.wrap_socket(upstream, server_hostname=self.proxy_host)
            upstream.settimeout(10)

            connect_req = (
                f"CONNECT {self.target_host}:{self.target_port} HTTP/1.1\r\n"
                f"Host: {self.target_host}:{self.target_port}\r\n"
                f"Proxy-Connection: Keep-Alive\r\n"
                f"{self.proxy_auth_header}"
                f"\r\n"
            )
            upstream.sendall(connect_req.encode("utf-8"))

            response = self._read_http_response(upstream)
            if not response.startswith("HTTP/1.1 200") and not response.startswith("HTTP/1.0 200"):
                raise ConnectionError(f"代理 CONNECT 失败: {response.splitlines()[0] if response else '空响应'}")

            client_sock.settimeout(None)
            upstream.settimeout(None)
            self._relay_bidirectional(client_sock, upstream)
        except Exception as e:
            logger.error(f"代理转发连接失败: {e}")
        finally:
            for sock in (client_sock, upstream):
                if sock is None:
                    continue
                try:
                    sock.close()
                except Exception:
                    pass

    def _read_http_response(self, sock: socket.socket) -> str:
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = sock.recv(4096)
            if not chunk:
                break
            data += chunk
            if len(data) > 65536:
                break
        return data.decode("latin-1", errors="ignore")

    def _relay_bidirectional(self, left: socket.socket, right: socket.socket):
        sockets = [left, right]
        while not self.stop_event.is_set():
            readable, _, exceptional = select.select(sockets, [], sockets, 1.0)
            if exceptional:
                break
            if not readable:
                continue

            for src in readable:
                dst = right if src is left else left
                try:
                    data = src.recv(8192)
                    if not data:
                        return
                    dst.sendall(data)
                except Exception:
                    return

class AlertChecker:
    """提醒检查器"""

    def __init__(self, icon):
        self.icon = icon
        self.last_alert_time: Dict[str, float] = {}
        self.alert_cooldown = 60

    def check_tick(
        self, tick: TickData, rule: AlertRule, change_pct: float
    ) -> Optional[str]:
        if not rule.enabled or tick.last_price == 0:
            return None

        alerts = []

        if rule.upper_price > 0 and tick.last_price >= rule.upper_price:
            alerts.append(
                f"价格突破上限: {tick.last_price:.2f} >= {rule.upper_price:.2f}"
            )

        if rule.lower_price > 0 and tick.last_price <= rule.lower_price:
            alerts.append(f"价格跌破下限: {tick.last_price:.2f} <= {rule.lower_price:.2f}")

        if rule.upper_change_pct > 0 and change_pct >= rule.upper_change_pct:
            alerts.append(f"涨幅达到 {change_pct:.2f}% (阈值 {rule.upper_change_pct}%)")

        if rule.lower_change_pct > 0 and change_pct <= -rule.lower_change_pct:
            alerts.append(
                f"跌幅达到 {abs(change_pct):.2f}% (阈值 {rule.lower_change_pct}%)"
            )

        if alerts:
            now = time.time()
            last_time = self.last_alert_time.get(rule.symbol, 0)
            if now - last_time >= self.alert_cooldown:
                self.last_alert_time[rule.symbol] = now
                msg = (
                    f"{rule.name} ({rule.symbol})\n当前价格: {tick.last_price:.2f}\n涨跌幅: {change_pct:+.2f}%\n\n"
                    + "\n".join(alerts)
                )
                return msg






        return None


class MonitorApp:
    """监控主程序"""

    def __init__(self):
        self.config = ConfigManager()
        self.running = False
        self.ctp_runner: Optional[CTPRunner] = None
        self.icon: Optional[pystray.Icon] = None
        self.checker: Optional[AlertChecker] = None
        self.status_window: Optional["StatusWindow"] = None

    def create_icon_image(self, color="green") -> Image.Image:
        size = 64
        image = Image.new("RGB", (size, size), color)
        draw = ImageDraw.Draw(image)

        line_color = "white" if color == "green" else "red"
        draw.rectangle([16, 30, 24, 44], fill=line_color, outline=line_color)
        draw.line([20, 24, 20, 52], fill=line_color, width=2)
        draw.rectangle([36, 20, 44, 38], fill=line_color, outline=line_color)
        draw.line([40, 14, 40, 46], fill=line_color, width=2)

        return image

    def on_tick(self, tick: TickData):
        """Tick 数据回调（从 CTP 读取线程调用）"""
        rule = self.config.get_rule(tick.symbol)
        if not rule:
            return

        change_pct = self.ctp_runner.get_change_pct(tick.symbol)

        msg = self.checker.check_tick(tick, rule, change_pct)
        if msg:
            logger.info(f"触发提醒: {tick.symbol}")
            self.show_notification(msg)

            sw = self.status_window
            if sw and sw.is_ready() and sw.visible:
                sw.schedule(sw._add_alert_impl, msg)

        # 更新状态窗口（通过 after 调度到 tkinter 线程）
        sw = self.status_window
        if sw and sw.is_ready() and sw.visible:
            pass  # refresh() 定时器会自动刷新
    def start_monitoring(self):
        if self.running:
            return

        if not self.config.ctp_user or not self.config.ctp_pass:
            self.open_login()
            return

        self.ctp_runner = CTPRunner(self.config)
        self.checker = AlertChecker(self.icon)
        self.ctp_runner.add_tick_callback(self.on_tick)
        if self.status_window:
            self.status_window.ctp_runner = self.ctp_runner

        if self.ctp_runner.start():
            self.running = True
            logger.info("监控已启动")
            self.update_icon()
        else:
            def _show_error():
                root = tk.Tk()
                root.withdraw()
                messagebox.showerror("错误", "启动 CTP 失败，请检查 Go 环境和配置", parent=root)
                root.destroy()
            threading.Thread(target=_show_error, daemon=True).start()

    def stop_monitoring(self):
        if not self.running:
            return

        self.running = False
        if self.ctp_runner:
            self.ctp_runner.stop()

        logger.info("监控已停止")
        self.update_icon()

    def update_icon(self):
        if self.icon:
            color = "green" if self.running else "gray"
            self.icon.icon = self.create_icon_image(color)
            status = "运行中" if self.running else "已停止"
            self.icon.title = f"期货监控 ({status})"

    def open_login(self):
        LoginDialog(self.config)

    def open_config(self):
        ConfigWindow(self.config)

    def open_status(self):
        if self.status_window is None or not self.status_window.visible:
            if self.status_window is None:
                self.status_window = StatusWindow(self.config, self.ctp_runner)
            else:
                self.status_window.ctp_runner = self.ctp_runner
                self.status_window.show()
        else:
            sw = self.status_window
            sw.ctp_runner = self.ctp_runner
            if sw.is_ready():
                try:
                    sw.show()
                except Exception:
                    pass

    def build_front_menu(self):
        def _make_switch_action(front_value: str):
            def _action(_icon, _item):
                self.switch_front(front_value)

            return _action

        def _make_checked(front_value: str):
            def _checked(_item):
                return self.config.preferred_front == front_value

            return _checked

        items = []
        for front in DEFAULT_CTP_FRONTS:
            items.append(
                pystray.MenuItem(
                    front,
                    _make_switch_action(front),
                    checked=_make_checked(front),
                )
            )
        return pystray.Menu(*items)

    def switch_front(self, front: str):
        front = (front or "").strip()
        if not front:
            return

        if self.config.preferred_front == front:
            logger.info(f"前置未变化: {front}")
            return

        was_running = self.running
        self.config.preferred_front = front
        self.config.save()
        logger.info(f"已切换首选前置: {front}")

        if was_running:
            self.stop_monitoring()
            time.sleep(0.5)
            self.start_monitoring()

        if self.icon:
            self.icon.notify(f"已切换前置: {front}", "期货监控")

    def show_notification(self, message: str):
        if self.icon:
            self.icon.notify(message, "期货行情提醒")

    def on_quit(self):
        self.stop_monitoring()
        sw = self.status_window
        if sw and sw.is_ready():
            try:
                sw.schedule(sw.destroy)
            except Exception:
                pass
        if self.icon:
            self.icon.stop()

    def run(self):
        menu = pystray.Menu(
            pystray.MenuItem(
                "启动监控", self.start_monitoring, enabled=lambda _: not self.running
            ),
            pystray.MenuItem(
                "停止监控", self.stop_monitoring, enabled=lambda _: self.running
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("切换前置", self.build_front_menu()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("CTP 账号", self.open_login),
            pystray.MenuItem("配置规则", self.open_config),
            pystray.MenuItem("查看状态", self.open_status),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出", self.on_quit),
        )

        self.icon = pystray.Icon(
            "futures_monitor", self.create_icon_image("gray"), "期货监控 (已停止)", menu
        )

        logger.info("托盘程序启动")

        if self.config.open_status_on_start:
            logger.info("配置启用：启动时打开状态窗口")
            self.open_status()

        if self.config.ctp_user and self.config.ctp_pass:
            logger.info("检测到已配置 CTP 账号，启动后自动开始监控")
            self.start_monitoring()
        else:
            logger.info("未配置完整 CTP 账号（账号/密码），保持待机")

        self.icon.run()


class LoginDialog:
    """登录配置对话框"""

    def __init__(self, config: ConfigManager):
        self.config = config

        self.thread = threading.Thread(target=self._run_dialog, daemon=True)
        self.thread.start()

    def _run_dialog(self):
        self.dialog = tk.Tk()
        self.dialog.title("CTP 账号配置")
        self.dialog.resizable(False, False)

        frame = ttk.Frame(self.dialog, padding=20)
        frame.pack(fill="both", expand=True)

        ttk.Label(frame, text="SimNow 测试环境", font=("", 10, "bold")).pack(
            pady=(0, 5)
        )
        ttk.Label(
            frame, text="注册: https://www.simnow.com.cn/", foreground="blue"
        ).pack(pady=(0, 15))

        ttk.Label(frame, text="账号:").pack(anchor="w")
        self.user_entry = ttk.Entry(frame, width=40)
        self.user_entry.insert(0, self.config.ctp_user or "cnnjly")
        self.user_entry.pack(pady=5)

        ttk.Label(frame, text="密码:").pack(anchor="w")
        self.pass_entry = ttk.Entry(frame, show="*", width=40)
        self.pass_entry.insert(0, self.config.ctp_pass)
        self.pass_entry.pack(pady=5)

        ttk.Label(frame, text="网络代理(可留空直连):").pack(anchor="w")
        self.proxy_entry = ttk.Entry(frame, width=40)
        self.proxy_entry.insert(0, self.config.proxy_server or DEFAULT_PROXY_SERVER)
        self.proxy_entry.pack(pady=5)

        ttk.Label(frame, text="首选前置:").pack(anchor="w")
        self.front_var = tk.StringVar(value=self.config.preferred_front or DEFAULT_CTP_FRONT)
        self.front_combo = ttk.Combobox(
            frame,
            width=37,
            textvariable=self.front_var,
            state="readonly",
            values=DEFAULT_CTP_FRONTS,
        )
        self.front_combo.pack(pady=5)

        self.open_status_var = tk.BooleanVar(value=self.config.open_status_on_start)
        ttk.Checkbutton(
            frame,
            text="启动时打开状态窗口",
            variable=self.open_status_var,
        ).pack(anchor="w", pady=(4, 2))

        btn_frame = ttk.Frame(frame)
        btn_frame.pack(pady=15)

        ttk.Button(btn_frame, text="保存", command=self.save, width=10).pack(
            side="left", padx=5
        )
        ttk.Button(btn_frame, text="取消", command=self.cancel, width=10).pack(
            side="left", padx=5
        )

        # 居中显示
        self.center_window(460, 410)

        # 确保窗口显示在最前面
        self.dialog.attributes("-topmost", True)
        self.dialog.lift()
        self.dialog.focus_force()
        self.dialog.after(200, lambda: self.dialog.attributes("-topmost", False))

        self.dialog.protocol("WM_DELETE_WINDOW", self.cancel)
        self.dialog.mainloop()

    def center_window(self, width, height):
        screen_width = self.dialog.winfo_screenwidth()
        screen_height = self.dialog.winfo_screenheight()
        x = (screen_width - width) // 2
        y = (screen_height - height) // 2
        self.dialog.geometry(f"{width}x{height}+{x}+{y}")

    def save(self):
        self.config.ctp_user = self.user_entry.get()
        self.config.ctp_pass = self.pass_entry.get()
        self.config.proxy_server = self.proxy_entry.get().strip()
        self.config.preferred_front = self.front_var.get().strip() or DEFAULT_CTP_FRONT
        self.config.open_status_on_start = bool(self.open_status_var.get())
        self.config.save()
        self.dialog.destroy()

    def cancel(self):
        self.dialog.destroy()


class ConfigWindow:
    """配置窗口"""

    def __init__(self, config: ConfigManager):
        self.config = config
        self.done = threading.Event()

        self.thread = threading.Thread(target=self._run_window, daemon=True)
        self.thread.start()

    def _run_window(self):
        self.window = tk.Tk()
        self.window.title("期货监控 - 配置规则")

        self.setup_ui()
        self.refresh_list()

        # 居中显示
        self.center_window(600, 350)

        # 确保窗口显示在最前面
        self.window.attributes("-topmost", True)
        self.window.lift()
        self.window.focus_force()
        self.window.after(200, lambda: self.window.attributes("-topmost", False))

        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.mainloop()

    def center_window(self, width, height):
        screen_width = self.window.winfo_screenwidth()
        screen_height = self.window.winfo_screenheight()
        x = (screen_width - width) // 2
        y = (screen_height - height) // 2
        self.window.geometry(f"{width}x{height}+{x}+{y}")

    def setup_ui(self):
        toolbar = ttk.Frame(self.window)
        toolbar.pack(fill="x", padx=5, pady=5)

        ttk.Button(toolbar, text="添加规则", command=self.add_rule).pack(side="left")
        ttk.Button(toolbar, text="编辑规则", command=self.edit_rule).pack(
            side="left", padx=5
        )
        ttk.Button(toolbar, text="删除规则", command=self.remove_rule).pack(side="left")

        columns = (
            "symbol",
            "name",
            "upper",
            "lower",
            "upper_pct",
            "lower_pct",
            "enabled",
        )
        self.tree = ttk.Treeview(self.window, columns=columns, show="headings")

        self.tree.heading("symbol", text="合约代码")
        self.tree.heading("name", text="名称")
        self.tree.heading("upper", text="价格上限")
        self.tree.heading("lower", text="价格下限")
        self.tree.heading("upper_pct", text="涨幅%")
        self.tree.heading("lower_pct", text="跌幅%")
        self.tree.heading("enabled", text="状态")

        self.tree.column("symbol", width=80)
        self.tree.column("name", width=120)
        self.tree.column("upper", width=70)
        self.tree.column("lower", width=70)
        self.tree.column("upper_pct", width=60)
        self.tree.column("lower_pct", width=60)
        self.tree.column("enabled", width=50)

        scrollbar = ttk.Scrollbar(
            self.window, orient="vertical", command=self.tree.yview
        )
        self.tree.configure(yscrollcommand=scrollbar.set)

        self.tree.pack(side="left", fill="both", expand=True, padx=5, pady=5)
        scrollbar.pack(side="right", fill="y")

    def refresh_list(self):
        for item in self.tree.get_children():
            self.tree.delete(item)

        for rule in self.config.rules:
            values = (
                rule.symbol,
                rule.name,
                f"{rule.upper_price:.0f}" if rule.upper_price > 0 else "-",
                f"{rule.lower_price:.0f}" if rule.lower_price > 0 else "-",
                f"{rule.upper_change_pct:.0f}%" if rule.upper_change_pct > 0 else "-",
                f"{rule.lower_change_pct:.0f}%" if rule.lower_change_pct > 0 else "-",
                "启用" if rule.enabled else "禁用",
            )
            self.tree.insert("", "end", values=values)

    def add_rule(self):
        RuleDialog(self.window, None, self.on_rule_saved)

    def edit_rule(self):
        selection = self.tree.selection()
        if not selection:
            messagebox.showwarning("提示", "请先选择一条规则")
            return

        symbol = self.tree.item(selection[0])["values"][0]
        rule = self.config.get_rule(symbol)
        if rule:
            RuleDialog(self.window, rule, self.on_rule_saved)

    def remove_rule(self):
        selection = self.tree.selection()
        if not selection:
            messagebox.showwarning("提示", "请先选择一条规则")
            return

        symbol = self.tree.item(selection[0])["values"][0]
        if messagebox.askyesno("确认", f"删除规则 {symbol}?"):
            self.config.remove_rule(symbol)
            self.refresh_list()

    def on_rule_saved(self, rule: AlertRule):
        self.config.add_rule(rule)
        self.refresh_list()

    def close(self):
        self.window.destroy()


class RuleDialog:
    """规则编辑对话框"""

    COMMON_CONTRACTS = [
        ("铁矿石", "i2605"),
        ("铁矿石", "i2609"),
        ("黄金", "au2606"),
        ("黄金", "au2612"),
        ("铜", "cu2605"),
        ("原油", "sc2605"),
    ]

    def __init__(self, parent, rule: Optional[AlertRule], callback):
        self.rule = rule or AlertRule(symbol="", name="")
        self.callback = callback

        self.dialog = tk.Toplevel(parent)
        self.dialog.title("编辑规则" if rule else "添加规则")
        self.dialog.resizable(False, False)
        self.dialog.transient(parent)
        self.dialog.grab_set()

        self.setup_ui()

        # 居中显示
        self.center_dialog(380, 320)

        # 确保显示在最前面
        self.dialog.lift()
        self.dialog.focus_force()

        self.dialog.wait_window()

    def center_dialog(self, width, height):
        screen_width = self.dialog.winfo_screenwidth()
        screen_height = self.dialog.winfo_screenheight()
        x = (screen_width - width) // 2
        y = (screen_height - height) // 2
        self.dialog.geometry(f"{width}x{height}+{x}+{y}")

    def setup_ui(self):
        frame = ttk.Frame(self.dialog, padding=10)
        frame.pack(fill="both", expand=True)

        row = 0

        ttk.Label(frame, text="合约代码:").grid(row=row, column=0, sticky="w", pady=5)
        self.symbol_entry = ttk.Entry(frame, width=20)
        self.symbol_entry.insert(0, self.rule.symbol)
        self.symbol_entry.grid(row=row, column=1, pady=5)
        ttk.Button(frame, text="常用", command=self.show_common).grid(
            row=row, column=2, padx=5
        )
        row += 1

        ttk.Label(frame, text="名称:").grid(row=row, column=0, sticky="w", pady=5)
        self.name_entry = ttk.Entry(frame, width=25)
        self.name_entry.insert(0, self.rule.name)
        self.name_entry.grid(row=row, column=1, columnspan=2, pady=5)
        row += 1

        ttk.Separator(frame, orient="h").grid(
            row=row, column=0, columnspan=3, sticky="ew", pady=10
        )
        row += 1

        ttk.Label(frame, text="价格上限 (0=不设):").grid(
            row=row, column=0, sticky="w", pady=5
        )
        self.upper_price_entry = ttk.Entry(frame, width=20)
        self.upper_price_entry.insert(
            0, str(int(self.rule.upper_price)) if self.rule.upper_price > 0 else "0"
        )
        self.upper_price_entry.grid(row=row, column=1, columnspan=2, pady=5)
        row += 1

        ttk.Label(frame, text="价格下限 (0=不设):").grid(
            row=row, column=0, sticky="w", pady=5
        )
        self.lower_price_entry = ttk.Entry(frame, width=20)
        self.lower_price_entry.insert(
            0, str(int(self.rule.lower_price)) if self.rule.lower_price > 0 else "0"
        )
        self.lower_price_entry.grid(row=row, column=1, columnspan=2, pady=5)
        row += 1

        ttk.Separator(frame, orient="h").grid(
            row=row, column=0, columnspan=3, sticky="ew", pady=10
        )
        row += 1

        ttk.Label(frame, text="涨幅上限 %:").grid(row=row, column=0, sticky="w", pady=5)
        self.upper_pct_entry = ttk.Entry(frame, width=20)
        self.upper_pct_entry.insert(
            0,
            str(self.rule.upper_change_pct) if self.rule.upper_change_pct > 0 else "0",
        )
        self.upper_pct_entry.grid(row=row, column=1, columnspan=2, pady=5)
        row += 1

        ttk.Label(frame, text="跌幅下限 %:").grid(row=row, column=0, sticky="w", pady=5)
        self.lower_pct_entry = ttk.Entry(frame, width=20)
        self.lower_pct_entry.insert(
            0,
            str(self.rule.lower_change_pct) if self.rule.lower_change_pct > 0 else "0",
        )
        self.lower_pct_entry.grid(row=row, column=1, columnspan=2, pady=5)
        row += 1

        self.enabled_check = ttk.Checkbutton(frame, text="启用此规则")
        self.enabled_check.grid(row=row, column=0, columnspan=3, pady=10)
        if self.rule.enabled:
            self.enabled_check.state(["selected"])
        row += 1

        btn_frame = ttk.Frame(frame)
        btn_frame.grid(row=row, column=0, columnspan=3, pady=10)

        ttk.Button(btn_frame, text="确定", command=self.save, width=10).pack(
            side="left", padx=5
        )
        ttk.Button(btn_frame, text="取消", command=self.dialog.destroy, width=10).pack(
            side="left", padx=5
        )

    def show_common(self):
        win = tk.Toplevel(self.dialog)
        win.title("常用合约")
        win.geometry("180x200")

        for name, symbol in self.COMMON_CONTRACTS:
            ttk.Button(
                win,
                text=f"{name} {symbol}",
                command=lambda s=symbol, n=name: self.select(s, n, win),
            ).pack(fill="x", padx=10, pady=2)

    def select(self, symbol: str, name: str, win):
        self.symbol_entry.delete(0, "end")
        self.symbol_entry.insert(0, symbol)
        self.name_entry.delete(0, "end")
        self.name_entry.insert(0, name)
        win.destroy()

    def save(self):
        symbol = self.symbol_entry.get().strip().lower()
        if not symbol:
            messagebox.showerror("错误", "请输入合约代码")
            return

        try:
            upper_price = float(self.upper_price_entry.get())
            lower_price = float(self.lower_price_entry.get())
            upper_pct = float(self.upper_pct_entry.get())
            lower_pct = float(self.lower_pct_entry.get())
        except ValueError:
            messagebox.showerror("错误", "请输入有效的数字")
            return

        name = self.name_entry.get().strip() or symbol

        rule = AlertRule(
            symbol=symbol,
            name=name,
            upper_price=upper_price,
            lower_price=lower_price,
            upper_change_pct=upper_pct,
            lower_change_pct=lower_pct,
            enabled=self.enabled_check.instate(["selected"]),
        )

        self.callback(rule)
        self.dialog.destroy()


class StatusWindow:
    """状态窗口"""

    def __init__(self, config: ConfigManager, ctp_runner: Optional[CTPRunner]):
        self.config = config
        self.ctp_runner = ctp_runner
        self.visible = True
        self.alerts: List[str] = []
        self._ready = threading.Event()

        self.thread = threading.Thread(target=self._run_window, daemon=True)
        self.thread.start()

    def show(self):
        """显示状态窗口（若已创建则复用）"""
        if not self.is_ready():
            return

        def _show():
            was_hidden = not self.visible
            self.visible = True
            self.window.deiconify()
            self.window.lift()
            self.window.focus_force()
            if was_hidden:
                self.refresh()

        self.schedule(_show)

    def is_ready(self) -> bool:
        """窗口是否已初始化完成"""
        return self._ready.is_set()

    def schedule(self, func, *args):
        """线程安全地调度函数到 tkinter 主循环"""
        if self.is_ready():
            try:
                self.window.after(0, func, *args)
            except Exception:
                pass

    def _run_window(self):
        self.window = tk.Tk()
        self.window.title("期货监控 - 实时状态")

        self.setup_ui()
        self.refresh()

        # 居中显示
        self.center_window(500, 380)

        # 确保窗口显示在最前面
        self.window.attributes("-topmost", True)
        self.window.lift()
        self.window.focus_force()
        self.window.after(200, lambda: self.window.attributes("-topmost", False))

        self.window.protocol("WM_DELETE_WINDOW", self.close)

        self._ready.set()

        self.window.mainloop()

    def center_window(self, width, height):
        screen_width = self.window.winfo_screenwidth()
        screen_height = self.window.winfo_screenheight()
        x = (screen_width - width) // 2
        y = (screen_height - height) // 2
        self.window.geometry(f"{width}x{height}+{x}+{y}")

    def setup_ui(self):
        info_frame = ttk.Frame(self.window)
        info_frame.pack(fill="x", padx=5, pady=5)

        self.hint_tooltip = None

        self.current_connection_text = "未连接"
        self.connection_label = ttk.Label(
            info_frame,
            text="连接状态: 未连接",
            foreground="blue",
            cursor="hand2",
        )
        self.connection_label.pack(side="left", padx=(0, 12))
        self.connection_label.bind("<Button-1>", self.copy_connection_status)
        self.connection_label.bind(
            "<Enter>",
            lambda event: self.show_hint_tooltip(event, "点击复制连接状态"),
        )
        self.connection_label.bind("<Leave>", self.hide_hint_tooltip)

        self.current_front_text = "-"
        self.front_label = ttk.Label(
            info_frame,
            text="当前前置: -",
            foreground="blue",
            cursor="hand2",
        )
        self.front_label.pack(side="left", padx=(0, 12))
        self.front_label.bind("<Button-1>", self.copy_current_front)
        self.front_label.bind(
            "<Enter>",
            lambda event: self.show_hint_tooltip(event, "点击复制前置地址"),
        )
        self.front_label.bind("<Leave>", self.hide_hint_tooltip)

        self.last_tick_label = ttk.Label(info_frame, text="最近 Tick: -")
        self.last_tick_label.pack(side="left", padx=(0, 12))

        self.tick_count_label = ttk.Label(info_frame, text="Tick 数: 0")
        self.tick_count_label.pack(side="left")

        ttk.Button(info_frame, text="清空记录", command=self.clear_alerts).pack(
            side="right"
        )

        price_frame = ttk.LabelFrame(self.window, text="实时价格", padding=5)
        price_frame.pack(fill="both", expand=True, padx=5, pady=5)

        columns = ("symbol", "name", "price", "change", "high", "low")
        self.price_tree = ttk.Treeview(price_frame, columns=columns, show="headings")

        self.price_tree.heading("symbol", text="代码")
        self.price_tree.heading("name", text="名称")
        self.price_tree.heading("price", text="最新价")
        self.price_tree.heading("change", text="涨跌幅")
        self.price_tree.heading("high", text="最高")
        self.price_tree.heading("low", text="最低")

        self.price_tree.column("symbol", width=70)
        self.price_tree.column("name", width=80)
        self.price_tree.column("price", width=70)
        self.price_tree.column("change", width=70)
        self.price_tree.column("high", width=60)
        self.price_tree.column("low", width=60)

        self.price_tree.pack(fill="both", expand=True)

        alert_frame = ttk.LabelFrame(self.window, text="提醒记录", padding=5)
        alert_frame.pack(fill="both", expand=True, padx=5, pady=5)

        self.alert_text = tk.Text(alert_frame, height=6, state="disabled")
        self.alert_text.pack(fill="both", expand=True)

    def refresh(self):
        if not self.visible:
            return

        try:
            status = "未连接"
            current_front = self.config.preferred_front or "-"
            last_tick = "-"
            tick_count = 0
            startup_info = ""
            if self.ctp_runner:
                status = self.ctp_runner.status
                current_front = self.ctp_runner.current_front or current_front
                last_tick = self.ctp_runner.last_tick_time
                tick_count = len(self.ctp_runner.tick_data)

                if tick_count == 0 and self.ctp_runner.start_timestamp > 0:
                    waited = int(time.time() - self.ctp_runner.start_timestamp)
                    if waited >= 5 and status in ("启动中", "已启动，等待连接"):
                        startup_info = f"（已等待 {waited}s，可能是网络/交易时段问题）"

            self.current_connection_text = f"{status}{startup_info}"
            self.connection_label.config(text=f"连接状态: {self.current_connection_text}")
            self.current_front_text = current_front
            self.front_label.config(text=f"当前前置: {current_front}")
            self.last_tick_label.config(text=f"最近 Tick: {last_tick}")
            self.tick_count_label.config(text=f"Tick 数: {tick_count}")

            for item in self.price_tree.get_children():
                self.price_tree.delete(item)

            for rule in self.config.rules:
                if not rule.enabled:
                    continue

                inserted = False
                if self.ctp_runner:
                    tick = self.ctp_runner.get_tick(rule.symbol)
                    if tick:
                        change_pct = self.ctp_runner.get_change_pct(rule.symbol)
                        values = (
                            rule.symbol.upper(),
                            rule.name,
                            f"{tick.last_price:.2f}",
                            f"{change_pct:+.2f}%",
                            f"{tick.highest_price:.2f}" if tick.highest_price else "-",
                            f"{tick.lowest_price:.2f}" if tick.lowest_price else "-",
                        )
                        self.price_tree.insert("", "end", values=values)
                        inserted = True

                if not inserted:
                    values = (
                        rule.symbol.upper(),
                        rule.name,
                        "-",
                        "-",
                        "-",
                        "-",
                    )
                    self.price_tree.insert("", "end", values=values)
        except Exception:
            pass  # 窗口可能已关闭
        if self.visible:
            try:
                self.window.after(1000, self.refresh)
            except Exception:
                pass

    def hide(self):
        """隐藏状态窗口，不销毁窗口对象"""
        self.visible = False
        try:
            self.window.withdraw()
        except Exception:
            pass

    def update_price(self, tick: TickData, rule: AlertRule, change_pct: float):
        """更新单个价格（由 tick 回调触发）"""
        pass  # refresh 会定期更新
    def _add_alert_impl(self, message: str):
        """在 tkinter 线程中执行的 add_alert 实际逻辑"""
        self.alerts.append(f"[{datetime.now().strftime('%H:%M:%S')}] {message}\n")
        if len(self.alerts) > 50:
            self.alerts.pop(0)

        try:
            self.alert_text.config(state="normal")
            self.alert_text.delete("1.0", "end")
            self.alert_text.insert("1.0", "".join(self.alerts))
            self.alert_text.config(state="disabled")
        except Exception:
            pass

    def add_alert(self, message: str):
        """线程安全的 add_alert，自动调度到 tkinter 线程"""
        self.schedule(self._add_alert_impl, message)

    def clear_alerts(self):
        self.alerts.clear()
        try:
            self.alert_text.config(state="normal")
            self.alert_text.delete("1.0", "end")
            self.alert_text.config(state="disabled")
        except Exception:
            pass

    def copy_current_front(self, _event=None):
        front = (self.current_front_text or "").strip()
        if not front or front == "-":
            return

        try:
            self.window.clipboard_clear()
            self.window.clipboard_append(front)
            self.window.update()
            logger.info(f"已复制当前前置到剪贴板: {front}")
            self.hide_hint_tooltip()
        except Exception:
            pass

    def copy_connection_status(self, _event=None):
        status = (self.current_connection_text or "").strip()
        if not status:
            return

        try:
            self.window.clipboard_clear()
            self.window.clipboard_append(status)
            self.window.update()
            logger.info(f"已复制连接状态到剪贴板: {status}")
            self.hide_hint_tooltip()
        except Exception:
            pass

    def show_hint_tooltip(self, event, text: str):
        self.hide_hint_tooltip()
        try:
            tip = tk.Toplevel(self.window)
            tip.wm_overrideredirect(True)
            tip.wm_geometry(f"+{event.x_root + 10}+{event.y_root + 12}")

            label = tk.Label(
                tip,
                text=text,
                bg="#FFF9C4",
                fg="#333333",
                relief="solid",
                bd=1,
                padx=6,
                pady=3,
            )
            label.pack()
            self.hint_tooltip = tip
        except Exception:
            self.hint_tooltip = None

    def hide_hint_tooltip(self, _event=None):
        tip = self.hint_tooltip
        self.hint_tooltip = None
        if not tip:
            return
        try:
            tip.destroy()
        except Exception:
            pass

    def close(self):
        self.hide()

    def destroy(self):
        """销毁状态窗口（程序退出时调用）"""
        self.visible = False
        self._ready.clear()
        try:
            self.window.destroy()
        except Exception:
            pass


# ==================== PID 管理 ====================


def write_pid():
    """写入当前进程 PID"""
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
                os.kill(pid, signal.CTRL_C_EVENT)
            else:
                os.kill(pid, signal.SIGTERM)

            print(f"已发送退出信号到进程 {pid}")
            time.sleep(1)

            if is_running(pid):
                psutil.Process(pid).terminate()
                print(f"已强制终止进程 {pid}")

            remove_pid()
            return True
        except Exception as e:
            print(f"退出失败: {e}")
            return False

    print("程序未运行")
    remove_pid()
    return True


# ==================== 主程序 ====================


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

