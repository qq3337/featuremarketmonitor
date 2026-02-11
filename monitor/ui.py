# -*- coding: utf-8 -*-
"""??????????"""

import time
import threading
from datetime import datetime
from typing import Optional, List

import pystray
from PIL import Image, ImageDraw
import tkinter as tk
from tkinter import ttk, messagebox

from .core import (
    AlertChecker,
    AlertRule,
    ConfigManager,
    CTPRunner,
    TickData,
    TIMEFRAME_OPTIONS,
    DEFAULT_TIMEFRAME,
    DEFAULT_CTP_FRONT,
    DEFAULT_CTP_FRONTS,
    DEFAULT_PROXY_SERVER,
    logger,
)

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
        if sw:
            try:
                sw.shutdown()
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
        self._closed = threading.Event()
        self._thread_id: Optional[int] = None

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
        self._thread_id = threading.get_ident()
        self.window = tk.Tk()
        self.window.title("期货监控 - 实时状态")

        self.setup_ui()
        self.refresh()

        self.window.resizable(True, True)
        self.window.minsize(720, 460)

        # 居中显示
        self.center_window(840, 560)

        # 确保窗口显示在最前面
        self.window.attributes("-topmost", True)
        self.window.lift()
        self.window.focus_force()
        self.window.after(200, lambda: self.window.attributes("-topmost", False))

        self.window.protocol("WM_DELETE_WINDOW", self.close)

        self._ready.set()

        try:
            self.window.mainloop()
        finally:
            self._ready.clear()
            self._closed.set()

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
        self.timeframe_options = list(TIMEFRAME_OPTIONS)
        self.timeframe_label_to_key = {
            label: key for key, label in self.timeframe_options
        }
        self.selected_timeframe = DEFAULT_TIMEFRAME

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

        period_frame = ttk.Frame(info_frame)
        period_frame.pack(side="right", padx=(8, 0))
        ttk.Label(period_frame, text="周期:").pack(side="left", padx=(0, 4))
        default_label = next(
            (
                label
                for key, label in self.timeframe_options
                if key == self.selected_timeframe
            ),
            self.timeframe_options[0][1],
        )
        self.timeframe_var = tk.StringVar(value=default_label)
        self.timeframe_combo = ttk.Combobox(
            period_frame,
            textvariable=self.timeframe_var,
            values=[label for _, label in self.timeframe_options],
            state="readonly",
            width=8,
        )
        self.timeframe_combo.pack(side="left")
        self.timeframe_combo.bind("<<ComboboxSelected>>", self.on_timeframe_changed)

        ttk.Button(info_frame, text="清空记录", command=self.clear_alerts).pack(
            side="right"
        )
        ttk.Button(info_frame, text="配置规则", command=self.open_rule_config).pack(
            side="right", padx=(0, 6)
        )

        price_frame = ttk.LabelFrame(self.window, text="实时价格", padding=5)
        price_frame.pack(fill="both", expand=True, padx=5, pady=5)

        columns = (
            "symbol",
            "name",
            "monitor_state",
            "rule_upper",
            "rule_lower",
            "price",
            "change",
            "pre_close",
            "open",
            "high",
            "low",
        )
        tree_container = ttk.Frame(price_frame)
        tree_container.pack(fill="both", expand=True)
        tree_container.columnconfigure(0, weight=1)
        tree_container.rowconfigure(0, weight=1)

        self.price_tree = ttk.Treeview(tree_container, columns=columns, show="headings")
        self.price_tree.tag_configure("rule_inactive", foreground="#888888")
        self.price_tree.tag_configure("rule_active", foreground="#111111")

        self.price_tree.heading("symbol", text="代码")
        self.price_tree.heading("name", text="名称")
        self.price_tree.heading("monitor_state", text="监控状态")
        self.price_tree.heading("rule_upper", text="上限")
        self.price_tree.heading("rule_lower", text="下限")
        self.price_tree.heading("price", text="最新价")
        self.price_tree.heading("change", text="涨跌幅")
        self.price_tree.heading("pre_close", text="昨收")
        self.price_tree.heading("open", text="今开")
        self.price_tree.heading("high", text="最高")
        self.price_tree.heading("low", text="最低")

        self.price_tree.column("symbol", width=70)
        self.price_tree.column("name", width=80)
        self.price_tree.column("monitor_state", width=90)
        self.price_tree.column("rule_upper", width=70)
        self.price_tree.column("rule_lower", width=70)
        self.price_tree.column("price", width=70)
        self.price_tree.column("change", width=70)
        self.price_tree.column("pre_close", width=70)
        self.price_tree.column("open", width=70)
        self.price_tree.column("high", width=60)
        self.price_tree.column("low", width=60)

        y_scroll = ttk.Scrollbar(
            tree_container, orient="vertical", command=self.price_tree.yview
        )
        x_scroll = ttk.Scrollbar(
            tree_container, orient="horizontal", command=self.price_tree.xview
        )
        self.price_tree.configure(
            yscrollcommand=y_scroll.set,
            xscrollcommand=x_scroll.set,
        )

        self.price_tree.grid(row=0, column=0, sticky="nsew")
        y_scroll.grid(row=0, column=1, sticky="ns")
        x_scroll.grid(row=1, column=0, sticky="ew")
        self.price_tree.bind("<Double-1>", self.on_price_tree_double_click)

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
                inserted = False
                if self.ctp_runner:
                    tick = self.ctp_runner.get_period_snapshot(
                        rule.symbol, self.selected_timeframe
                    )
                    if tick:
                        change_pct = self.ctp_runner.get_change_pct_by_timeframe(
                            rule.symbol, self.selected_timeframe
                        )
                        values = (
                            rule.symbol.upper(),
                            rule.name,
                            "监控中" if rule.enabled else "已暂停",
                            f"{rule.upper_price:.2f}",
                            f"{rule.lower_price:.2f}",
                            f"{tick.last_price:.2f}",
                            f"{change_pct:+.2f}%",
                            f"{tick.pre_close_price:.2f}" if tick.pre_close_price else "-",
                            f"{tick.open_price:.2f}" if tick.open_price else "-",
                            f"{tick.highest_price:.2f}" if tick.highest_price else "-",
                            f"{tick.lowest_price:.2f}" if tick.lowest_price else "-",
                        )
                        has_rule_price = (rule.upper_price > 0) or (rule.lower_price > 0)
                        self.price_tree.insert(
                            "",
                            "end",
                            values=values,
                            tags=("rule_active" if has_rule_price else "rule_inactive",),
                        )
                        inserted = True

                if not inserted:
                    values = (
                        rule.symbol.upper(),
                        rule.name,
                        "监控中" if rule.enabled else "已暂停",
                        f"{rule.upper_price:.2f}",
                        f"{rule.lower_price:.2f}",
                        "-",
                        "-",
                        "-",
                        "-",
                        "-",
                        "-",
                    )
                    has_rule_price = (rule.upper_price > 0) or (rule.lower_price > 0)
                    self.price_tree.insert(
                        "",
                        "end",
                        values=values,
                        tags=("rule_active" if has_rule_price else "rule_inactive",),
                    )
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

    def on_timeframe_changed(self, _event=None):
        label = (self.timeframe_var.get() or "").strip()
        timeframe = self.timeframe_label_to_key.get(label)
        if timeframe:
            self.selected_timeframe = timeframe
        if self.visible:
            self.refresh()

    def open_rule_config(self):
        def _open():
            try:
                ConfigWindow(self.config)
            except Exception as e:
                logger.error(f"打开规则配置窗口失败: {e}")

        threading.Thread(target=_open, daemon=True).start()

    def on_price_tree_double_click(self, event):
        item_id = self.price_tree.identify_row(event.y)
        column = self.price_tree.identify_column(event.x)
        if not item_id:
            return
        if column != "#3":
            return

        values = self.price_tree.item(item_id, "values")
        if not values:
            return
        symbol = (values[0] or "").strip().lower()
        if not symbol:
            return

        rule = self.config.get_rule(symbol)
        if not rule:
            return

        rule.enabled = not rule.enabled
        self.config.add_rule(rule)
        state_text = "监控中" if rule.enabled else "已暂停"
        logger.info(f"状态窗口切换监控状态: {symbol} -> {state_text}")
        self.refresh()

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
        if self._thread_id is not None and threading.get_ident() != self._thread_id:
            self.schedule(self.destroy)
            return

        self.visible = False
        self._ready.clear()
        try:
            self.hide_hint_tooltip()
            self.window.quit()
        except Exception:
            pass
        try:
            self.window.destroy()
        except Exception:
            pass

    def shutdown(self, timeout: float = 2.0):
        """线程安全关闭状态窗口，并等待 UI 线程结束。"""
        if self.is_ready():
            self.destroy()

        self._closed.wait(timeout)
        if self.thread.is_alive():
            self.thread.join(0.2)


# ==================== PID 管理 ====================
