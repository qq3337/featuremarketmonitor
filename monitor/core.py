# -*- coding: utf-8 -*-
"""????????CTP ????????"""

import os
import ast
import re
import shutil
import time
import threading
import json
import logging
import socket
import select
import base64
import ssl
import psutil
from concurrent.futures import ThreadPoolExecutor, as_completed
from collections import deque
from dataclasses import dataclass, asdict
from typing import Dict, Optional, List, Tuple, Deque, Any
from datetime import datetime, timedelta
from pathlib import Path
from subprocess import Popen, PIPE, TimeoutExpired
from urllib.parse import urlparse
from urllib.request import build_opener, ProxyHandler, Request
from urllib.error import URLError

CONFIG_FILE = "monitor_config.json"
LOG_FILE = "monitor.log"
PID_FILE = "tmp/monitor.pid"
GO_CTP_PATH = "../trend_analysis/src/iron_ore_ctp"
GO_EXE_HINTS = [
    r"V:\tools\develop\go\go1.25.6.windows-amd64\go\bin\go.exe",
]
BUNDLED_CTP_EXE = "bin/iron_ore_ctp.exe"
FALLBACK_CTP_EXE = "../trend_analysis/src/iron_ore_ctp/iron_ore_ctp.exe"
TREND_ANALYSIS_ROOT = "../trend_analysis"
CTP_FLOW_PREFIX = "tmp/ctp_flow"
CTP_QUERY_FLOW_PREFIX = "tmp/ctp_flow_query"
DEFAULT_CTP_TD_FRONTS = [
    "tcp://182.254.243.31:30001",
    "tcp://182.254.243.31:30002",
    "tcp://182.254.243.31:30003",
]
DEFAULT_CTP_TD_FRONT = DEFAULT_CTP_TD_FRONTS[0]
DEFAULT_CTP_FRONTS = [
    "tcp://182.254.243.31:30011",
    "tcp://182.254.243.31:30012",
    "tcp://182.254.243.31:30013",
]
DEFAULT_CTP_FRONT = DEFAULT_CTP_FRONTS[0]
FRONT_CONNECT_TIMEOUT_SEC = 12
DEFAULT_PROXY_SERVER = "http://127.0.0.1:2082"
DEFAULT_OPEN_STATUS_ON_START = False
DEFAULT_CONFIRM_EXIT_ON_QUIT = True
DEFAULT_START_MINIMIZED = False
DEFAULT_HIDE_CONSOLE = True
DATA_DIR = "data"
TICK_HISTORY_MAXLEN = 120000
TIMEFRAME_OPTIONS = [
    ("1m", "1分钟"),
    ("3m", "3分钟"),
    ("5m", "5分钟"),
    ("15m", "15分钟"),
    ("30m", "30分钟"),
    ("1h", "1小时"),
    ("1d", "日"),
    ("1w", "周"),
]
DEFAULT_TIMEFRAME = "1d"
EXTERNAL_HISTORY_LIMIT = 240
EXTERNAL_HISTORY_TIMEOUT_SEC = 6
CONTRACT_LIST_TIMEOUT_SEC = 8
CONTRACT_LIST_PROBE_TIMEOUT_SEC = 2
CONTRACT_LIST_CTP_TIMEOUT_SEC = 12
FRONT_DISCONNECT_LOG_INTERVAL_SEC = 15
FRONT_DIAG_TIMEOUT_SEC = 2.5
FRONT_DIAG_MAX_WORKERS = 6
CONTRACT_FETCH_PRODUCT_HINTS = [
    "i",
    "j",
    "jm",
    "a",
    "c",
    "m",
    "y",
    "p",
    "pp",
    "rb",
    "hc",
    "ru",
    "cu",
    "al",
    "zn",
    "sn",
    "ni",
    "ag",
    "au",
    "sc",
    "fu",
]

# 设置日志
from logging.handlers import RotatingFileHandler

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        RotatingFileHandler(
            LOG_FILE, maxBytes=10 * 1024 * 1024, backupCount=3, encoding="utf-8"
        ),
        logging.StreamHandler(),
    ],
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
    pre_close_price: float = 0.0
    open_price: float = 0.0
    highest_price: float = 0.0
    lowest_price: float = 0.0
    volume: int = 0
    open_interest: float = 0.0
    update_time: str = ""
    update_datetime: Optional[datetime] = None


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
        self.td_front = DEFAULT_CTP_TD_FRONT
        self.open_status_on_start = DEFAULT_OPEN_STATUS_ON_START
        self.confirm_exit_on_quit = DEFAULT_CONFIRM_EXIT_ON_QUIT
        self.start_minimized = DEFAULT_START_MINIMIZED
        self.hide_console = DEFAULT_HIDE_CONSOLE
        self.enable_external_history = True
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
                    self.td_front = (
                        data.get("td_front", DEFAULT_CTP_TD_FRONT)
                        or DEFAULT_CTP_TD_FRONT
                    )
                    self.open_status_on_start = bool(
                        data.get("open_status_on_start", DEFAULT_OPEN_STATUS_ON_START)
                    )
                    self.confirm_exit_on_quit = bool(
                        data.get("confirm_exit_on_quit", DEFAULT_CONFIRM_EXIT_ON_QUIT)
                    )
                    self.start_minimized = bool(
                        data.get("start_minimized", DEFAULT_START_MINIMIZED)
                    )
                    self.hide_console = bool(
                        data.get("hide_console", DEFAULT_HIDE_CONSOLE)
                    )
                    self.enable_external_history = bool(
                        data.get("enable_external_history", True)
                    )

                migrated = False

                preferred = (self.preferred_front or "").strip()
                if preferred and not preferred.startswith("tcp://"):
                    preferred = f"tcp://{preferred}"
                if preferred not in DEFAULT_CTP_FRONTS:
                    preferred = DEFAULT_CTP_FRONT
                    migrated = True

                td_front = (self.td_front or "").strip()
                if td_front and not td_front.startswith("tcp://"):
                    td_front = f"tcp://{td_front}"
                if td_front not in DEFAULT_CTP_TD_FRONTS:
                    td_front = DEFAULT_CTP_TD_FRONT
                    migrated = True

                self.preferred_front = preferred
                self.td_front = td_front
                self.open_status_on_start = False

                if migrated:
                    logger.info("检测到旧前置配置，已自动迁移到当前可用前置")
                    self.save()
                logger.info(f"配置已加载 {len(self.rules)} 条规则")
            except Exception as e:
                logger.error(f"加载配置失败: {e}")
                self.rules = self.DEFAULT_RULES.copy()
                self.proxy_server = DEFAULT_PROXY_SERVER
                self.preferred_front = DEFAULT_CTP_FRONT
                self.td_front = DEFAULT_CTP_TD_FRONT
                self.open_status_on_start = DEFAULT_OPEN_STATUS_ON_START
                self.confirm_exit_on_quit = DEFAULT_CONFIRM_EXIT_ON_QUIT
                self.start_minimized = DEFAULT_START_MINIMIZED
                self.hide_console = DEFAULT_HIDE_CONSOLE
                self.enable_external_history = True
        else:
            self.rules = self.DEFAULT_RULES.copy()
            self.proxy_server = DEFAULT_PROXY_SERVER
            self.preferred_front = DEFAULT_CTP_FRONT
            self.td_front = DEFAULT_CTP_TD_FRONT
            self.open_status_on_start = DEFAULT_OPEN_STATUS_ON_START
            self.confirm_exit_on_quit = DEFAULT_CONFIRM_EXIT_ON_QUIT
            self.start_minimized = DEFAULT_START_MINIMIZED
            self.hide_console = DEFAULT_HIDE_CONSOLE
            self.enable_external_history = True
            self.save()

    def save(self):
        try:
            data = {
                "rules": [asdict(r) for r in self.rules],
                "ctp_user": self.ctp_user,
                "ctp_pass": self.ctp_pass,
                "proxy_server": self.proxy_server or "",
                "preferred_front": self.preferred_front or DEFAULT_CTP_FRONT,
                "td_front": self.td_front or DEFAULT_CTP_TD_FRONT,
                "confirm_exit_on_quit": bool(self.confirm_exit_on_quit),
                "start_minimized": bool(self.start_minimized),
                "hide_console": bool(self.hide_console),
                "enable_external_history": bool(self.enable_external_history),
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
                self.save()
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
        self.tick_history: Dict[str, Deque[TickData]] = {}
        self.external_history_loaded: Dict[str, bool] = {}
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
        self._front_disconnect_last_log_ts = 0.0
        self._front_disconnect_suppressed = 0
        self.last_contract_query_diag: str = ""

    def _sina_symbol(self, symbol: str) -> str:
        s = (symbol or "").strip().lower()
        if not s:
            return ""
        if s.startswith("nf_"):
            s = s[3:]
        return s

    def _build_history_opener(self):
        proxy = (self.config.proxy_server or "").strip()
        if not proxy:
            return build_opener()
        return build_opener(ProxyHandler({"http": proxy, "https": proxy}))

    @staticmethod
    def _shift_year_month(year: int, month: int, offset: int) -> Tuple[int, int]:
        total = year * 12 + (month - 1) + offset
        return total // 12, (total % 12) + 1

    def _build_contract_candidates(
        self, months_back: int = 1, months_ahead: int = 14
    ) -> List[str]:
        prefixes = list(CONTRACT_FETCH_PRODUCT_HINTS)

        for rule in self.config.rules:
            m = re.match(r"^([a-zA-Z]+)\d{3,4}$", (rule.symbol or "").strip())
            if not m:
                continue
            prefix = m.group(1).lower()
            if prefix and prefix not in prefixes:
                prefixes.append(prefix)

        now = datetime.now()
        output: List[str] = []
        for prefix in prefixes:
            for offset in range(-months_back, months_ahead + 1):
                yy, mm = self._shift_year_month(now.year, now.month, offset)
                output.append(f"{prefix}{yy % 100:02d}{mm:02d}")
        return output

    def fetch_contract_list(self, months_ahead: int = 14) -> List[Tuple[str, str]]:
        ctp_items = self._fetch_contract_list_via_ctp()
        if ctp_items:
            return ctp_items

        logger.warning("CTP 合约查询未返回结果，回退外部接口")
        return self._fetch_contract_list_external(months_ahead=months_ahead)

    def _fetch_contract_list_external(self, months_ahead: int = 14) -> List[Tuple[str, str]]:
        prefixes: List[str] = []
        for rule in self.config.rules:
            m = re.match(r"^([a-zA-Z]+)\d{3,4}$", (rule.symbol or "").strip())
            if not m:
                continue
            p = m.group(1).lower()
            if p and p not in prefixes:
                prefixes.append(p)

        for p in ["i", "au", "rb", "cu", "ag", "sc", "m", "c"]:
            if p not in prefixes:
                prefixes.append(p)

        months_ahead = max(1, min(int(months_ahead), 8))
        now = datetime.now()
        candidates: List[str] = []
        for prefix in prefixes:
            for offset in range(-1, months_ahead + 1):
                yy, mm = self._shift_year_month(now.year, now.month, offset)
                candidates.append(f"{prefix}{yy % 100:02d}{mm:02d}")

        candidates = list(dict.fromkeys(candidates))
        if not candidates:
            return []

        opener = self._build_history_opener()
        headers = {
            "User-Agent": "Mozilla/5.0",
            "Referer": "https://finance.sina.com.cn/",
        }

        def _probe(symbol: str) -> Optional[Tuple[str, str]]:
            url = (
                "https://stock2.finance.sina.com.cn/futures/api/json.php/"
                "InnerFuturesNewService.getFewMinLine"
                f"?symbol={symbol}&type=5"
            )
            req = Request(url, headers=headers)
            try:
                with opener.open(req, timeout=CONTRACT_LIST_PROBE_TIMEOUT_SEC) as resp:
                    text = resp.read().decode("utf-8", errors="ignore").strip()
            except Exception:
                return None
            if not text or text in ("[]", "null"):
                return None
            try:
                rows = ast.literal_eval(text)
            except Exception:
                return None
            if isinstance(rows, list) and rows:
                return symbol.lower(), symbol.upper()
            return None

        found: Dict[str, str] = {}
        with ThreadPoolExecutor(max_workers=6) as executor:
            futures = [executor.submit(_probe, symbol) for symbol in candidates]
            for future in as_completed(futures):
                result = future.result()
                if not result:
                    continue
                found[result[0]] = result[1]

        if not found:
            logger.warning("外部接口兜底查询无结果")
            return []

        sorted_symbols = sorted(found.keys(), key=lambda x: (re.sub(r"\d+$", "", x), x))
        logger.info(f"外部接口兜底查询成功: {len(sorted_symbols)} 条")
        return [(symbol, found[symbol]) for symbol in sorted_symbols]

    def _build_child_env(self) -> Dict[str, str]:
        env = os.environ.copy()
        proxy_text = (self.config.proxy_server or "").strip()
        if proxy_text:
            env["HTTP_PROXY"] = proxy_text
            env["HTTPS_PROXY"] = proxy_text
            env["ALL_PROXY"] = proxy_text

        if not env.get("CC") and Path(r"D:\cygwin64\bin\x86_64-w64-mingw32-gcc.exe").exists():
            env["CC"] = r"D:\cygwin64\bin\x86_64-w64-mingw32-gcc.exe"
        if not env.get("CXX") and Path(r"D:\cygwin64\bin\x86_64-w64-mingw32-g++.exe").exists():
            env["CXX"] = r"D:\cygwin64\bin\x86_64-w64-mingw32-g++.exe"

        mingw_runtime_dir = r"D:\cygwin64\usr\x86_64-w64-mingw32\sys-root\mingw\bin"
        path_items = []
        if Path(mingw_runtime_dir).exists():
            path_items.append(mingw_runtime_dir)

        ctp_dll_dir = self.find_ctp_dll_dir()
        if ctp_dll_dir:
            path_items.append(ctp_dll_dir)

        if path_items:
            env["PATH"] = ";".join(path_items) + ";" + env.get("PATH", "")
        return env

    def _build_contract_query_command(self, exe_path: str, out_path: str) -> List[str]:
        td_front = (self.config.td_front or "").strip() or DEFAULT_CTP_TD_FRONT
        return [
            exe_path,
            "-list-instruments",
            "-td-front",
            td_front,
            "-broker",
            "9999",
            "-user",
            self.config.ctp_user,
            "-pass",
            self.config.ctp_pass,
            "-app-id",
            "simnow_client_test",
            "-auth-code",
            "0000000000000000",
            "-list-out",
            out_path,
            "-flow-path",
            CTP_QUERY_FLOW_PREFIX,
        ]

    @staticmethod
    def _extract_td_query_diag(stdout: str, stderr: str) -> str:
        combined = "\n".join([(stdout or ""), (stderr or "")]).strip()
        if not combined:
            return ""

        status_lines = [
            ln.strip()
            for ln in combined.replace("\r", "\n").split("\n")
            if ln.strip().startswith("STATUS:")
        ]
        if not status_lines:
            return ""

        td_lines = [ln for ln in status_lines if "TD_" in ln or "INSTRUMENT" in ln]
        if not td_lines:
            td_lines = status_lines

        if len(td_lines) > 6:
            td_lines = td_lines[-6:]
        return " | ".join(td_lines)

    def _fetch_contract_list_via_ctp(self) -> List[Tuple[str, str]]:
        self.last_contract_query_diag = ""

        if not self.config.ctp_user or not self.config.ctp_pass:
            logger.warning("CTP 账号未配置，跳过 CTP 合约查询")
            return []

        exe_path = self.find_ctp_executable()
        if not exe_path:
            logger.warning("未找到 CTP 可执行文件，跳过 CTP 合约查询")
            return []

        flow_dir = Path(CTP_QUERY_FLOW_PREFIX)
        flow_dir.mkdir(parents=True, exist_ok=True)
        out_path = flow_dir / f"ctp_instruments_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"

        preferred = (self.config.td_front or "").strip() or DEFAULT_CTP_TD_FRONT
        td_fronts = [preferred] + [f for f in DEFAULT_CTP_TD_FRONTS if f != preferred]

        for idx, td_front in enumerate(td_fronts, start=1):
            query_front = td_front
            query_proxy = None
            proxy_text = (self.config.proxy_server or "").strip()
            if proxy_text:
                try:
                    host, port = self._parse_front_text(query_front)
                    query_proxy = ProxyForwarder(proxy_text, host, port)
                    local_host, local_port = query_proxy.start()
                    query_front = self._normalize_front(local_host, local_port)
                    logger.info(
                        f"CTP 合约查询前置({idx}/{len(td_fronts)}): {td_front} 经代理 {proxy_text} -> {query_front}"
                    )
                except Exception as e:
                    logger.warning(f"CTP 合约查询代理不可用，回退直连: {e}")

            try:
                cmd = self._build_contract_query_command(str(exe_path), str(out_path))
                cmd[cmd.index("-td-front") + 1] = query_front
                logger.info(f"查询 CTP 合约列表: {' '.join(cmd)}")

                process = Popen(
                    cmd,
                    stdout=PIPE,
                    stderr=PIPE,
                    text=False,
                    cwd=str(Path(exe_path).resolve().parent),
                    env=self._build_child_env(),
                )

                try:
                    stdout_raw, stderr_raw = process.communicate(timeout=CONTRACT_LIST_CTP_TIMEOUT_SEC)
                except TimeoutExpired as te:
                    process.kill()
                    out2, err2 = process.communicate()

                    stdout_raw = (te.output or b"") + (out2 or b"")
                    stderr_raw = (te.stderr or b"") + (err2 or b"")
                    stdout = (stdout_raw or b"").decode("utf-8", errors="ignore")
                    if not stdout.strip():
                        stdout = (stdout_raw or b"").decode("gbk", errors="ignore")
                    stderr = (stderr_raw or b"").decode("utf-8", errors="ignore")
                    if not stderr.strip():
                        stderr = (stderr_raw or b"").decode("gbk", errors="ignore")

                    diag = self._extract_td_query_diag(stdout, stderr)
                    if diag:
                        self.last_contract_query_diag = diag
                        logger.info(
                            f"CTP 合约查询阶段超时({idx}/{len(td_fronts)}): {td_front} {diag}"
                        )

                    logger.warning(
                        f"CTP 合约查询前置超时({idx}/{len(td_fronts)}): {td_front}"
                    )
                    continue

                stdout = (stdout_raw or b"").decode("utf-8", errors="ignore")
                if not stdout.strip():
                    stdout = (stdout_raw or b"").decode("gbk", errors="ignore")
                stderr = (stderr_raw or b"").decode("utf-8", errors="ignore")
                if not stderr.strip():
                    stderr = (stderr_raw or b"").decode("gbk", errors="ignore")

                diag = self._extract_td_query_diag(stdout, stderr)
                if diag:
                    self.last_contract_query_diag = diag
                    logger.info(
                        f"CTP 合约查询阶段({idx}/{len(td_fronts)}): {td_front} {diag}"
                    )

                if process.returncode != 0:
                    brief = (stderr or stdout or "").strip().replace("\r", " ").replace("\n", " ")
                    if len(brief) > 180:
                        brief = brief[:180] + "..."
                    logger.warning(
                        f"CTP 合约查询前置失败({idx}/{len(td_fronts)}) code={process.returncode}: {td_front} {brief}"
                    )
                    continue

                if not out_path.exists():
                    logger.warning(f"CTP 合约查询输出缺失({idx}/{len(td_fronts)}): {td_front}")
                    continue

                with open(out_path, "r", encoding="utf-8") as f:
                    payload = json.load(f)

                rows = payload.get("instruments") or []
                found: Dict[str, str] = {}
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    symbol = str(row.get("instrument_id") or "").strip().lower()
                    if not re.match(r"^[a-z]+\d{3,4}$", symbol):
                        continue
                    name = str(row.get("instrument_name") or "").strip() or symbol.upper()
                    found[symbol] = name

                if not found:
                    logger.warning(f"CTP 合约查询无结果({idx}/{len(td_fronts)}): {td_front}")
                    continue

                sorted_symbols = sorted(found.keys(), key=lambda x: (re.sub(r"\d+$", "", x), x))
                logger.info(f"CTP 合约查询成功({idx}/{len(td_fronts)}): {td_front} {len(sorted_symbols)} 条")
                return [(symbol, found[symbol]) for symbol in sorted_symbols]
            except Exception as e:
                logger.warning(f"CTP 合约查询异常({idx}/{len(td_fronts)}): {td_front} {e}")
            finally:
                if query_proxy:
                    query_proxy.stop()
                try:
                    if out_path.exists():
                        out_path.unlink()
                except Exception:
                    pass

        return []

    def _fetch_sina_lines(self, symbol: str, minutes: int) -> List[Tuple[datetime, float]]:
        if minutes not in (1, 3, 5, 15, 30, 60):
            return []

        sina_symbol = self._sina_symbol(symbol)
        if not sina_symbol:
            return []

        url = (
            "https://stock2.finance.sina.com.cn/futures/api/json.php/"
            "InnerFuturesNewService.getFewMinLine"
            f"?symbol={sina_symbol}&type={minutes}"
        )

        opener = self._build_history_opener()
        req = Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with opener.open(req, timeout=EXTERNAL_HISTORY_TIMEOUT_SEC) as resp:
            content = resp.read().decode("utf-8", errors="ignore").strip()

        if not content:
            return []

        try:
            rows = ast.literal_eval(content)
        except Exception:
            return []

        output: List[Tuple[datetime, float]] = []
        for row in rows[-EXTERNAL_HISTORY_LIMIT:]:
            if not isinstance(row, dict):
                continue
            if "d" not in row or "c" not in row:
                continue
            try:
                ts = datetime.strptime(str(row["d"]).strip(), "%Y-%m-%d %H:%M:%S")
                close_price = float(row["c"])
            except Exception:
                continue
            output.append((ts, close_price))
        return output

    def _maybe_load_external_history(self, symbol: str):
        symbol = (symbol or "").lower()
        if not symbol:
            return
        if self.external_history_loaded.get(symbol):
            return
        if not self.config.enable_external_history:
            self.external_history_loaded[symbol] = True
            return

        history = self.tick_history.setdefault(symbol, deque(maxlen=TICK_HISTORY_MAXLEN))
        try:
            loaded = 0
            for minutes in (60, 30, 15, 5, 3, 1):
                lines = self._fetch_sina_lines(symbol, minutes)
                for ts, close_price in lines:
                    history.append(
                        TickData(
                            symbol=symbol,
                            last_price=close_price,
                            update_time=ts.strftime("%H:%M:%S"),
                            update_datetime=ts,
                        )
                    )
                    loaded += 1
            if loaded:
                logger.info(f"外部历史已加载: {symbol} ({loaded}条)")
        except URLError as e:
            logger.warning(f"外部历史网络请求失败: {symbol}, {e}")
        except Exception as e:
            logger.warning(f"外部历史加载失败: {symbol}, {e}")
        finally:
            self.external_history_loaded[symbol] = True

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

    def _get_td_front_candidates(self) -> List[str]:
        preferred = (self.config.td_front or "").strip() or DEFAULT_CTP_TD_FRONT
        fronts = [preferred] + [f for f in DEFAULT_CTP_TD_FRONTS if f != preferred]
        deduped: List[str] = []
        for front in fronts:
            if front and front not in deduped:
                deduped.append(front)
        return deduped

    def _probe_tcp_endpoint(self, host: str, port: int, timeout_sec: float) -> Tuple[bool, str]:
        started = time.perf_counter()
        try:
            with socket.create_connection((host, port), timeout=timeout_sec):
                pass
            cost_ms = int((time.perf_counter() - started) * 1000)
            return True, f"可达 ({cost_ms}ms)"
        except Exception as e:
            return False, f"不可达 ({e})"

    def _read_http_response_head(self, sock: socket.socket, max_bytes: int = 65536) -> str:
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = sock.recv(4096)
            if not chunk:
                break
            data += chunk
            if len(data) >= max_bytes:
                break
        return data.decode("latin-1", errors="ignore")

    def _probe_front_via_proxy(
        self, proxy_text: str, target_host: str, target_port: int, timeout_sec: float
    ) -> Tuple[bool, str]:
        started = time.perf_counter()
        upstream = None
        try:
            parsed = urlparse(proxy_text)
            scheme = (parsed.scheme or "").lower()
            if scheme not in ("http", "https"):
                return False, "不可达 (代理协议仅支持 http/https)"
            if not parsed.hostname or not parsed.port:
                return False, "不可达 (代理地址缺少主机或端口)"

            auth_header = ""
            if parsed.username is not None:
                raw = f"{parsed.username}:{parsed.password or ''}".encode("utf-8")
                token = base64.b64encode(raw).decode("ascii")
                auth_header = f"Proxy-Authorization: Basic {token}\r\n"

            upstream = socket.create_connection((parsed.hostname, int(parsed.port)), timeout=timeout_sec)
            if scheme == "https":
                context = ssl.create_default_context()
                upstream = context.wrap_socket(upstream, server_hostname=parsed.hostname)

            upstream.settimeout(timeout_sec)
            connect_req = (
                f"CONNECT {target_host}:{target_port} HTTP/1.1\r\n"
                f"Host: {target_host}:{target_port}\r\n"
                f"Proxy-Connection: Keep-Alive\r\n"
                f"{auth_header}"
                "\r\n"
            )
            upstream.sendall(connect_req.encode("utf-8"))
            response = self._read_http_response_head(upstream)
            first_line = response.splitlines()[0] if response else "空响应"
            if not first_line.startswith("HTTP/1.1 200") and not first_line.startswith(
                "HTTP/1.0 200"
            ):
                return False, f"不可达 (代理 CONNECT 失败: {first_line})"

            cost_ms = int((time.perf_counter() - started) * 1000)
            return True, f"可达 ({cost_ms}ms)"
        except Exception as e:
            return False, f"不可达 ({e})"
        finally:
            if upstream:
                try:
                    upstream.close()
                except Exception:
                    pass

    def diagnose_front_connectivity(self, timeout_sec: float = FRONT_DIAG_TIMEOUT_SEC) -> Dict[str, Any]:
        timeout_sec = max(0.5, float(timeout_sec or FRONT_DIAG_TIMEOUT_SEC))
        proxy_text = (self.config.proxy_server or "").strip()

        targets: List[Tuple[str, str]] = []
        for front in self._get_front_candidates():
            targets.append(("行情前置", front))
        for front in self._get_td_front_candidates():
            targets.append(("交易前置", front))

        if not targets:
            return {
                "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "timeout_sec": timeout_sec,
                "proxy": proxy_text,
                "total": 0,
                "direct_ok_count": 0,
                "proxy_ok_count": 0,
                "items": [],
            }

        def _probe_item(target: Tuple[str, str]) -> Dict[str, Any]:
            front_type, front = target
            item: Dict[str, Any] = {
                "type": front_type,
                "front": front,
                "direct_ok": False,
                "direct_msg": "",
                "proxy_ok": None,
                "proxy_msg": "未配置代理",
            }

            try:
                host, port = self._parse_front_text(front)
            except Exception as e:
                item["direct_msg"] = f"地址格式错误 ({e})"
                if proxy_text:
                    item["proxy_ok"] = False
                    item["proxy_msg"] = "不可达 (地址格式错误)"
                return item

            direct_ok, direct_msg = self._probe_tcp_endpoint(host, port, timeout_sec)
            item["direct_ok"] = direct_ok
            item["direct_msg"] = direct_msg

            if proxy_text:
                proxy_ok, proxy_msg = self._probe_front_via_proxy(
                    proxy_text, host, port, timeout_sec
                )
                item["proxy_ok"] = proxy_ok
                item["proxy_msg"] = proxy_msg

            return item

        ordered_results: Dict[Tuple[str, str], Dict[str, Any]] = {}
        max_workers = max(1, min(FRONT_DIAG_MAX_WORKERS, len(targets)))
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            future_to_target = {
                executor.submit(_probe_item, target): target for target in targets
            }
            for future in as_completed(future_to_target):
                target = future_to_target[future]
                try:
                    ordered_results[target] = future.result()
                except Exception as e:
                    front_type, front = target
                    ordered_results[target] = {
                        "type": front_type,
                        "front": front,
                        "direct_ok": False,
                        "direct_msg": f"诊断异常 ({e})",
                        "proxy_ok": False if proxy_text else None,
                        "proxy_msg": f"诊断异常 ({e})" if proxy_text else "未配置代理",
                    }

        items = [ordered_results[target] for target in targets]
        direct_ok_count = sum(1 for item in items if item.get("direct_ok"))
        proxy_ok_count = sum(1 for item in items if item.get("proxy_ok") is True)

        return {
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "timeout_sec": timeout_sec,
            "proxy": proxy_text,
            "total": len(items),
            "direct_ok_count": direct_ok_count,
            "proxy_ok_count": proxy_ok_count,
            "items": items,
        }

    def _parse_front(self) -> Tuple[str, int]:
        return self._parse_front_text(DEFAULT_CTP_FRONT)

    def _normalize_front(self, host: str, port: int) -> str:
        return f"tcp://{host}:{port}"

    def _build_ctp_args(self, front: str, out_path: str) -> List[str]:
        return [
            "-front",
            front,
            "-out",
            out_path,
            "-user",
            self.config.ctp_user,
            "-pass",
            self.config.ctp_pass,
            "-instruments",
            ",".join(self.config.get_enabled_symbols()),
            "-flow-path",
            CTP_FLOW_PREFIX,
        ]

    def _build_go_command(self, go_exe: str, front: str, out_path: str) -> List[str]:
        return [
            go_exe,
            "run",
            "./src/iron_ore_ctp",
            *self._build_ctp_args(front, out_path),
        ]

    def _build_exe_command(self, exe_path: str, front: str, out_path: str) -> List[str]:
        return [exe_path, *self._build_ctp_args(front, out_path)]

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

    def _start_single_front(
        self, runner: str, front: str, use_go_run: bool, runner_cwd: str
    ) -> bool:
        self._cleanup_proxy_forwarder()
        front_to_use = front
        try:
            front_to_use = self._prepare_front_with_proxy(front)
        except Exception as e:
            logger.error(f"代理配置不可用，回退直连前置: {e}")

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        Path(DATA_DIR).mkdir(parents=True, exist_ok=True)
        self.tick_output_path = str(
            (Path(DATA_DIR) / f"monitor_ticks_{timestamp}.jsonl").resolve()
        )
        logger.info(f"Tick 输出文件: {self.tick_output_path}")

        cmd = (
            self._build_go_command(runner, front_to_use, self.tick_output_path)
            if use_go_run
            else self._build_exe_command(runner, front_to_use, self.tick_output_path)
        )
        logger.info(f"启动 CTP: {' '.join(cmd)}")

        try:
            env = self._build_child_env()
            proxy_text = (self.config.proxy_server or "").strip()
            if proxy_text:
                logger.info(f"已设置子进程代理环境: {proxy_text}")

            ctp_dll_dir = self.find_ctp_dll_dir()
            if ctp_dll_dir:
                logger.info(f"使用 CTP DLL 目录: {ctp_dll_dir}")

            self.tick_data = {}
            self.tick_history = {}
            self.external_history_loaded = {}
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
                cwd=runner_cwd,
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

        self._front_disconnect_last_log_ts = 0.0
        self._front_disconnect_suppressed = 0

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

        use_go_run = go_exe.lower().endswith("go.exe")
        runner_cwd = (
            str(Path(TREND_ANALYSIS_ROOT).resolve())
            if use_go_run
            else str(Path(".").resolve())
        )

        fronts = self._get_front_candidates()
        logger.info(f"准备连接前置列表: {', '.join(fronts)}")

        for idx, front in enumerate(fronts, start=1):
            logger.info(f"尝试前置({idx}/{len(fronts)}): {front}")
            if self._start_single_front(go_exe, front, use_go_run, runner_cwd):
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
        payload = line.removeprefix("STATUS:").strip()
        if not payload:
            return

        parts = payload.split(maxsplit=1)
        code = parts[0]
        detail = parts[1] if len(parts) > 1 else ""

        if code == "FRONT_DISCONNECTED" and detail.startswith("4097"):
            now = time.time()
            elapsed = now - self._front_disconnect_last_log_ts
            if (
                self._front_disconnect_last_log_ts > 0
                and elapsed < FRONT_DISCONNECT_LOG_INTERVAL_SEC
            ):
                self._front_disconnect_suppressed += 1
            else:
                if self._front_disconnect_suppressed > 0:
                    logger.info(
                        "CTP status: FRONT_DISCONNECTED 4097 "
                        f"（{int(elapsed)}s 内重复 {self._front_disconnect_suppressed} 次已省略）"
                    )
                    self._front_disconnect_suppressed = 0
                logger.info(f"CTP status: {line}")
                self._front_disconnect_last_log_ts = now
        else:
            if self._front_disconnect_suppressed > 0:
                logger.info(
                    "CTP status: FRONT_DISCONNECTED 4097 "
                    f"（重复 {self._front_disconnect_suppressed} 次已省略）"
                )
                self._front_disconnect_suppressed = 0
            logger.info(f"CTP status: {line}")

        if code == "FRONT_CONNECTED":
            self.status = "前置已连接"
        elif code == "FRONT_DISCONNECTED":
            self.status = f"前置连接断开: {detail}" if detail else "前置连接断开"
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
            pre_close_price=data.get("pre_close_price", 0),
            open_price=data.get("open_price", 0),
            highest_price=data.get("high_price", 0),
            lowest_price=data.get("low_price", 0),
            volume=data.get("volume", 0),
            open_interest=data.get("open_interest", 0),
            update_time=data.get("update_time", ""),
            update_datetime=datetime.now(),
        )
        self.tick_data[symbol] = tick
        history = self.tick_history.setdefault(
            symbol, deque(maxlen=TICK_HISTORY_MAXLEN)
        )
        history.append(tick)
        date_str = (tick.update_datetime or datetime.now()).strftime("%Y-%m-%d")
        self.last_tick_time = (
            f"{date_str} {tick.update_time}" if tick.update_time
            else (tick.update_datetime or datetime.now()).strftime("%Y-%m-%d %H:%M:%S")
        )
        self.status = "行情接收中"

        # 通知回调
        for callback in self.tick_callbacks:
            try:
                callback(tick)
            except Exception as e:
                logger.error(f"Tick 回调错误: {e}")

    def stop(self):
        if self._front_disconnect_suppressed > 0:
            logger.info(
                "CTP status: FRONT_DISCONNECTED 4097 "
                f"（停止前累计省略 {self._front_disconnect_suppressed} 次）"
            )
            self._front_disconnect_suppressed = 0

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

        # 涨跌幅优先按昨收计算；若昨收不可用则回退到启动后首个有效价
        base = tick.pre_close_price if tick.pre_close_price > 0 else 0.0
        if base <= 0:
            base = self.base_prices.get(symbol.lower(), tick.last_price)
        if base == 0:
            return 0.0
        return ((tick.last_price - base) / base) * 100

    def _timeframe_start(self, ts: datetime, timeframe: str) -> datetime:
        timeframe = (timeframe or DEFAULT_TIMEFRAME).lower()
        minute = ts.minute

        if timeframe == "1m":
            return ts.replace(second=0, microsecond=0)
        if timeframe == "3m":
            return ts.replace(minute=(minute // 3) * 3, second=0, microsecond=0)
        if timeframe == "5m":
            return ts.replace(minute=(minute // 5) * 5, second=0, microsecond=0)
        if timeframe == "15m":
            return ts.replace(minute=(minute // 15) * 15, second=0, microsecond=0)
        if timeframe == "30m":
            return ts.replace(minute=(minute // 30) * 30, second=0, microsecond=0)
        if timeframe == "1h":
            return ts.replace(minute=0, second=0, microsecond=0)
        if timeframe == "1d":
            return ts.replace(hour=0, minute=0, second=0, microsecond=0)
        if timeframe == "1w":
            day_start = ts.replace(hour=0, minute=0, second=0, microsecond=0)
            return day_start - timedelta(days=day_start.weekday())

        return ts.replace(second=0, microsecond=0)

    def get_period_snapshot(self, symbol: str, timeframe: str) -> Optional[TickData]:
        symbol = (symbol or "").lower()
        current = self.tick_data.get(symbol)
        if not current:
            return None

        timeframe = (timeframe or DEFAULT_TIMEFRAME).lower()
        if timeframe == "1d":
            return current

        self._maybe_load_external_history(symbol)

        history = self.tick_history.get(symbol)
        if not history:
            return current

        now_ts = current.update_datetime or datetime.now()
        current_period_start = self._timeframe_start(now_ts, timeframe)
        previous_period_start = None
        previous_close_price = 0.0
        period_open_price = current.last_price

        for item in reversed(history):
            item_ts = item.update_datetime
            if item_ts is None:
                continue

            item_period_start = self._timeframe_start(item_ts, timeframe)
            if item_period_start == current_period_start:
                period_open_price = item.last_price
                continue

            if previous_period_start is None:
                previous_period_start = item_period_start
                previous_close_price = item.last_price
                continue

            if item_period_start != previous_period_start:
                break

        return TickData(
            symbol=current.symbol,
            last_price=current.last_price,
            pre_close_price=(
                previous_close_price
                if previous_close_price > 0
                else current.pre_close_price
            ),
            open_price=period_open_price if period_open_price > 0 else current.open_price,
            highest_price=current.highest_price,
            lowest_price=current.lowest_price,
            volume=current.volume,
            open_interest=current.open_interest,
            update_time=current.update_time,
            update_datetime=current.update_datetime,
        )

    def get_change_pct_by_timeframe(self, symbol: str, timeframe: str) -> float:
        tick = self.get_period_snapshot(symbol, timeframe)
        if not tick or tick.last_price == 0:
            return 0.0

        base = tick.pre_close_price if tick.pre_close_price > 0 else 0.0
        if base <= 0:
            base = tick.open_price if tick.open_price > 0 else 0.0
        if base <= 0:
            base = self.base_prices.get(symbol.lower(), tick.last_price)
        if base == 0:
            return 0.0

        return ((tick.last_price - base) / base) * 100

    def find_go_program(self) -> bool:
        """检查 Go 程序是否存在"""
        if self.find_ctp_executable():
            return True
        base_path = Path(TREND_ANALYSIS_ROOT)
        src_path = base_path / "src" / "iron_ore_ctp"
        return src_path.exists()

    def find_go_executable(self) -> Optional[str]:
        ctp_exe = self.find_ctp_executable()
        if ctp_exe:
            return ctp_exe

        go_path = shutil.which("go")
        if go_path:
            return go_path

        for candidate in GO_EXE_HINTS:
            if Path(candidate).exists():
                return candidate

        return None

    def find_ctp_executable(self) -> Optional[str]:
        candidates = [
            Path(BUNDLED_CTP_EXE),
            Path(FALLBACK_CTP_EXE),
        ]
        for candidate in candidates:
            if candidate.exists():
                return str(candidate.resolve())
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
