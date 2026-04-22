# -*- coding: utf-8 -*-
"""期货行情监控托盘界面。"""

import os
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
    LOG_FILE,
    TIMEFRAME_OPTIONS,
    DEFAULT_TIMEFRAME,
    DEFAULT_CTP_FRONT,
    DEFAULT_CTP_FRONTS,
    DEFAULT_CTP_TD_FRONT,
    DEFAULT_PROXY_SERVER,
    logger,
)


def _open_log_file():
    """使用系统默认程序打开日志文件。"""
    path = os.path.abspath(LOG_FILE)
    if not os.path.isfile(path):
        logger.warning(f"日志文件不存在: {path}")
        return
    try:
        os.startfile(path)
    except Exception as e:
        logger.error(f"打开日志文件失败: {e}")


def showerror_with_log(title: str, message: str, parent=None):
    """显示错误对话框，附带"查看日志"按钮。"""
    dlg = tk.Toplevel(parent)
    dlg.title(title)
    dlg.resizable(False, False)
    dlg.grab_set()

    frame = tk.Frame(dlg, padx=16, pady=12)
    frame.pack(fill="both", expand=True)

    tk.Label(frame, text=message, wraplength=360, justify="left").pack(
        anchor="w", pady=(0, 12)
    )

    btn_frame = tk.Frame(frame)
    btn_frame.pack(fill="x")

    tk.Button(
        btn_frame, text="查看日志", width=10,
        command=lambda: _open_log_file(),
    ).pack(side="left")

    tk.Button(
        btn_frame, text="确定", width=10,
        command=dlg.destroy,
    ).pack(side="right")

    dlg.update_idletasks()
    w, h = dlg.winfo_reqwidth(), dlg.winfo_reqheight()
    if parent and parent.winfo_exists():
        px = parent.winfo_rootx() + (parent.winfo_width() - w) // 2
        py = parent.winfo_rooty() + (parent.winfo_height() - h) // 2
    else:
        px = (dlg.winfo_screenwidth() - w) // 2
        py = (dlg.winfo_screenheight() - h) // 2
    dlg.geometry(f"+{px}+{py}")

    dlg.transient(parent)
    dlg.wait_window()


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
    def start_monitoring(self, *_args, silent: bool = False):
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
            if silent:
                logger.warning("自动启动监控失败：请检查网络代理、前置地址或交易时段")
                return

            def _show_error():
                root = tk.Tk()
                root.withdraw()
                showerror_with_log(
                    "错误",
                    "启动 CTP 失败，请检查网络代理、前置地址或交易时段",
                    parent=root,
                )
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
            self.icon.title = f"FM ({status})"

    def open_login(self):
        sw = self.status_window
        if sw and sw.is_ready() and sw.visible:
            sw.schedule(lambda: LoginDialog(self.config, parent=sw.window))
            return
        LoginDialog(self.config)

    def open_status(self):
        if self.status_window is None or not self.status_window.visible:
            if self.status_window is None:
                self.status_window = StatusWindow(
                    self.config,
                    self.ctp_runner,
                    quit_callback=self.try_quit,
                    start_callback=self.start_monitoring,
                    stop_callback=self.stop_monitoring,
                    running_callback=lambda: self.running,
                )
            else:
                self.status_window.ctp_runner = self.ctp_runner
                self.status_window.start_callback = self.start_monitoring
                self.status_window.stop_callback = self.stop_monitoring
                self.status_window.running_callback = lambda: self.running
                self.status_window.show()
        else:
            sw = self.status_window
            sw.ctp_runner = self.ctp_runner
            sw.start_callback = self.start_monitoring
            sw.stop_callback = self.stop_monitoring
            sw.running_callback = lambda: self.running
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
            self.start_monitoring(silent=True)

        if self.icon:
            self.icon.notify(f"已切换前置: {front}", "FM")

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
            self.status_window = None
        if self.icon:
            self.icon.stop()

    def restart_app(self):
        restart_bat = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "restart.bat"
        )
        if not os.path.isfile(restart_bat):
            logger.error(f"restart.bat 不存在: {restart_bat}")
            return
        logger.info(f"通过托盘菜单触发重启: {restart_bat}")
        try:
            os.startfile(restart_bat)
        except Exception as e:
            logger.error(f"启动 restart.bat 失败: {e}")

    def try_quit(self, parent=None):
        if self.config.confirm_exit_on_quit:
            dialog = QuitConfirmDialog(parent)
            if not dialog.confirmed:
                return
            if dialog.disable_confirm:
                self.config.confirm_exit_on_quit = False
                self.config.save()
                logger.info("已关闭退出确认并持久化保存")
        self.on_quit()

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
            pystray.MenuItem("设置", self.open_login),
            pystray.MenuItem(
                "查看状态",
                lambda _icon, _item: self.open_status(),
                default=True,
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("重启应用", lambda _icon, _item: self.restart_app()),
            pystray.MenuItem("退出", lambda _icon, _item: self.try_quit()),
        )

        self.icon = pystray.Icon(
            "futures_monitor", self.create_icon_image("gray"), "FM (已停止)", menu
        )

        logger.info("托盘程序启动")

        if self.config.start_minimized:
            logger.info("配置启用：启动后最小化（仅托盘驻留）")
        else:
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

    def __init__(self, config: ConfigManager, parent=None):
        self.config = config
        self.parent = parent
        self.thread: Optional[threading.Thread] = None

        if self.parent is None:
            self.thread = threading.Thread(target=self._run_dialog, daemon=True)
            self.thread.start()
        else:
            self._run_dialog()

    def _run_dialog(self):
        parent = self.parent
        try:
            if parent is not None and not parent.winfo_exists():
                parent = None
        except Exception:
            parent = None

        if parent is None:
            self.dialog = tk.Tk()
        else:
            self.dialog = tk.Toplevel(parent)
            self.dialog.transient(parent)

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

        ttk.Label(frame, text="交易前置(查合约):").pack(anchor="w")
        self.td_front_entry = ttk.Entry(frame, width=40)
        self.td_front_entry.insert(0, self.config.td_front or DEFAULT_CTP_TD_FRONT)
        self.td_front_entry.pack(pady=5)

        self.start_minimized_var = tk.BooleanVar(value=self.config.start_minimized)
        ttk.Checkbutton(
            frame,
            text="启动后最小化（仅托盘驻留）",
            variable=self.start_minimized_var,
        ).pack(anchor="w", pady=(4, 2))

        self.confirm_exit_var = tk.BooleanVar(value=self.config.confirm_exit_on_quit)
        ttk.Checkbutton(
            frame,
            text="退出程序时二次确认",
            variable=self.confirm_exit_var,
        ).pack(anchor="w", pady=(0, 2))

        self.hide_console_var = tk.BooleanVar(value=self.config.hide_console)
        ttk.Checkbutton(
            frame,
            text="隐藏控制台窗口（重启后生效）",
            variable=self.hide_console_var,
        ).pack(anchor="w", pady=(0, 2))

        btn_frame = ttk.Frame(frame)
        btn_frame.pack(pady=15)

        ttk.Button(btn_frame, text="保存", command=self.save, width=10).pack(
            side="left", padx=5
        )
        ttk.Button(btn_frame, text="取消", command=self.cancel, width=10).pack(
            side="left", padx=5
        )

        # 按控件实际尺寸自适应窗口，避免高 DPI 或新增选项时被截断
        self.dialog.update_idletasks()
        target_width = max(460, self.dialog.winfo_reqwidth() + 24)
        target_height = max(540, self.dialog.winfo_reqheight() + 24)

        # 居中显示
        self.center_window(target_width, target_height)
        self.dialog.after(30, lambda: self.center_window(target_width, target_height))
        self.dialog.after(120, lambda: self.center_window(target_width, target_height))

        # 确保窗口显示在最前面
        self.dialog.attributes("-topmost", True)
        self.dialog.lift()
        self.dialog.focus_force()
        self.dialog.after(200, lambda: self.dialog.attributes("-topmost", False))

        self.dialog.protocol("WM_DELETE_WINDOW", self.cancel)
        if parent is None:
            self.dialog.mainloop()
        else:
            self.dialog.grab_set()
            self.dialog.wait_window()

    def center_window(self, width, height):
        vroot_x = self.dialog.winfo_vrootx()
        vroot_y = self.dialog.winfo_vrooty()
        vroot_w = self.dialog.winfo_vrootwidth()
        vroot_h = self.dialog.winfo_vrootheight()
        if vroot_w <= 0 or vroot_h <= 0:
            vroot_x = 0
            vroot_y = 0
            vroot_w = self.dialog.winfo_screenwidth()
            vroot_h = self.dialog.winfo_screenheight()

        x = vroot_x + (vroot_w - width) // 2
        y = vroot_y + (vroot_h - height) // 2
        placement_mode = "screen"
        parent_geom = "-"

        parent = self.parent
        if parent is not None:
            try:
                if parent.winfo_exists():
                    parent_top = parent.winfo_toplevel()
                    parent_top.update_idletasks()
                    pw = parent_top.winfo_width()
                    ph = parent_top.winfo_height()
                    if pw <= 1:
                        pw = parent_top.winfo_reqwidth()
                    if ph <= 1:
                        ph = parent_top.winfo_reqheight()

                    if pw > 1 and ph > 1:
                        px = parent_top.winfo_rootx()
                        py = parent_top.winfo_rooty()
                        parent_geom = f"{pw}x{ph}+{px}+{py}"
                        x = px + (pw - width) // 2
                        y = py + (ph - height) // 2
                        placement_mode = "parent"
            except Exception:
                pass

        x = max(vroot_x, min(x, vroot_x + vroot_w - width))
        y = max(vroot_y, min(y, vroot_y + vroot_h - height))
        logger.info(
            "设置窗口定位: mode=%s parent=%s target=%sx%s pos=(%s,%s)",
            placement_mode,
            parent_geom,
            width,
            height,
            x,
            y,
        )
        self.dialog.geometry(f"{width}x{height}+{x}+{y}")

    def save(self):
        self.config.ctp_user = self.user_entry.get()
        self.config.ctp_pass = self.pass_entry.get()
        self.config.proxy_server = self.proxy_entry.get().strip()
        self.config.preferred_front = self.front_var.get().strip() or DEFAULT_CTP_FRONT
        self.config.td_front = self.td_front_entry.get().strip() or DEFAULT_CTP_TD_FRONT
        self.config.start_minimized = bool(self.start_minimized_var.get())
        self.config.confirm_exit_on_quit = bool(self.confirm_exit_var.get())
        self.config.hide_console = bool(self.hide_console_var.get())
        self.config.save()
        self.dialog.destroy()

    def cancel(self):
        self.dialog.destroy()


class ConfigWindow:
    """规则配置窗口（支持内联编辑）"""

    def __init__(self, config: ConfigManager):
        self.config = config
        self.done = threading.Event()
        self.inline_editor: Optional[tk.Entry] = None
        self.config_columns = (
            "symbol",
            "name",
            "upper",
            "lower",
            "upper_pct",
            "lower_pct",
            "enabled",
        )

        self.thread = threading.Thread(target=self._run_window, daemon=True)
        self.thread.start()

    def _run_window(self):
        self.window = tk.Tk()
        self.window.title("配置规则 - 双击内联编辑")

        self.setup_ui()
        self.refresh_list()

        self.center_window(760, 460)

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
        ttk.Button(toolbar, text="删除规则", command=self.remove_rule).pack(side="left", padx=(6, 0))
        ttk.Label(
            toolbar,
            text="双击单元格可直接修改；双击“启用”列可切换监控状态",
        ).pack(side="left", padx=12)

        self.tree = ttk.Treeview(self.window, columns=self.config_columns, show="headings")

        self.tree.heading("symbol", text="合约")
        self.tree.heading("name", text="名称")
        self.tree.heading("upper", text="价格上限")
        self.tree.heading("lower", text="价格下限")
        self.tree.heading("upper_pct", text="涨幅%")
        self.tree.heading("lower_pct", text="跌幅%")
        self.tree.heading("enabled", text="监控")

        self.tree.column("symbol", width=90, anchor="center")
        self.tree.column("name", width=130, anchor="center")
        self.tree.column("upper", width=100, anchor="e")
        self.tree.column("lower", width=100, anchor="e")
        self.tree.column("upper_pct", width=90, anchor="e")
        self.tree.column("lower_pct", width=90, anchor="e")
        self.tree.column("enabled", width=80, anchor="center")

        scrollbar = ttk.Scrollbar(self.window, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)

        self.tree.pack(side="left", fill="both", expand=True, padx=5, pady=5)
        scrollbar.pack(side="right", fill="y")
        self.tree.bind("<Double-1>", self.on_tree_double_click)

    def refresh_list(self):
        self._clear_inline_editor()
        for item in self.tree.get_children():
            self.tree.delete(item)

        for rule in self.config.rules:
            values = (
                rule.symbol,
                rule.name,
                f"{rule.upper_price:.2f}",
                f"{rule.lower_price:.2f}",
                f"{rule.upper_change_pct:.2f}",
                f"{rule.lower_change_pct:.2f}",
                "开启" if rule.enabled else "暂停",
            )
            self.tree.insert("", "end", values=values)

    def add_rule(self):
        RuleDialog(self.window, None, self.on_rule_saved)

    def on_tree_double_click(self, event):
        item_id = self.tree.identify_row(event.y)
        column_ref = self.tree.identify_column(event.x)
        if not item_id or not column_ref:
            return

        try:
            col_index = int(column_ref.lstrip("#")) - 1
        except ValueError:
            return
        if col_index < 0 or col_index >= len(self.config_columns):
            return

        self.tree.selection_set(item_id)
        column_key = self.config_columns[col_index]
        self._begin_inline_edit(item_id, column_key)

    def _clear_inline_editor(self):
        editor = self.inline_editor
        self.inline_editor = None
        if not editor:
            return
        try:
            editor.destroy()
        except Exception:
            pass

    def _begin_inline_edit(self, item_id: str, column_key: str):
        if column_key == "symbol":
            return

        values = self.tree.item(item_id, "values")
        if not values:
            return

        symbol = str(values[0]).strip().lower()
        rule = self.config.get_rule(symbol)
        if not rule:
            return

        if column_key == "enabled":
            rule.enabled = not rule.enabled
            self.config.add_rule(rule)
            self.refresh_list()
            return

        col_index = self.config_columns.index(column_key)
        bbox = self.tree.bbox(item_id, f"#{col_index + 1}")
        if not bbox:
            return
        x, y, width, height = bbox

        current_text = str(values[col_index])
        self._clear_inline_editor()

        editor = tk.Entry(self.tree)
        editor.insert(0, current_text)
        editor.select_range(0, "end")
        editor.focus_set()
        editor.place(x=x, y=y, width=width, height=height)
        editor.bind("<Return>", lambda _e: self._commit_inline_edit(item_id, column_key))
        editor.bind("<Escape>", lambda _e: self._clear_inline_editor())
        editor.bind("<FocusOut>", lambda _e: self._commit_inline_edit(item_id, column_key))
        self.inline_editor = editor

    def _commit_inline_edit(self, item_id: str, column_key: str):
        editor = self.inline_editor
        if not editor:
            return

        raw_text = editor.get().strip()
        self._clear_inline_editor()

        values = self.tree.item(item_id, "values")
        if not values:
            return

        symbol = str(values[0]).strip().lower()
        rule = self.config.get_rule(symbol)
        if not rule:
            return

        try:
            if column_key == "name":
                rule.name = raw_text or rule.symbol
            elif column_key == "upper":
                rule.upper_price = float(raw_text or "0")
            elif column_key == "lower":
                rule.lower_price = float(raw_text or "0")
            elif column_key == "upper_pct":
                rule.upper_change_pct = float(raw_text or "0")
            elif column_key == "lower_pct":
                rule.lower_change_pct = float(raw_text or "0")
            else:
                return
        except ValueError:
            messagebox.showerror("输入错误", "请输入有效的数字")
            return

        self.config.add_rule(rule)
        self.refresh_list()

    def remove_rule(self):
        selection = self.tree.selection()
        if not selection:
            messagebox.showwarning("提示", "请先选择要删除的规则")
            return

        symbol = self.tree.item(selection[0])["values"][0]
        if messagebox.askyesno("确认", f"确认删除规则 {symbol} 吗？"):
            self.config.remove_rule(symbol)
            self.refresh_list()

    def on_rule_saved(self, rule: AlertRule):
        self.config.add_rule(rule)
        self.refresh_list()

    def close(self):
        self._clear_inline_editor()
        self.window.destroy()


class QuitConfirmDialog:
    """退出确认对话框（支持关闭后续确认）"""

    def __init__(self, parent=None):
        self.confirmed = False
        self.disable_confirm = False
        self._temp_root = None

        if parent is not None:
            self.dialog = tk.Toplevel(parent)
        else:
            self._temp_root = tk.Tk()
            self._temp_root.withdraw()
            self.dialog = tk.Toplevel(self._temp_root)
        self.dialog.title("退出确认")
        self.dialog.resizable(False, False)

        frame = ttk.Frame(self.dialog, padding=14)
        frame.pack(fill="both", expand=True)

        ttk.Label(frame, text="确定要退出整个程序吗？").pack(anchor="w", pady=(0, 8))

        self.disable_var = tk.BooleanVar(master=self.dialog, value=False)
        ttk.Checkbutton(
            frame,
            text="以后不要退出确认",
            variable=self.disable_var,
        ).pack(anchor="w", pady=(0, 12))

        btn_frame = ttk.Frame(frame)
        btn_frame.pack(anchor="e")
        ttk.Button(btn_frame, text="取消", width=10, command=self._cancel).pack(
            side="left", padx=4
        )
        ttk.Button(btn_frame, text="确定", width=10, command=self._ok).pack(
            side="left", padx=4
        )

        self._center_window(300, 145)
        self.dialog.attributes("-topmost", True)
        self.dialog.lift()
        self.dialog.focus_force()
        self.dialog.after(200, lambda: self.dialog.attributes("-topmost", False))

        self.dialog.protocol("WM_DELETE_WINDOW", self._cancel)
        self.dialog.grab_set()
        self.dialog.wait_window()

    def _center_window(self, width, height):
        self.dialog.update_idletasks()
        screen_width = self.dialog.winfo_screenwidth()
        screen_height = self.dialog.winfo_screenheight()
        x = (screen_width - width) // 2
        y = (screen_height - height) // 2
        self.dialog.geometry(f"{width}x{height}+{x}+{y}")

    def _ok(self):
        self.confirmed = True
        self.disable_confirm = bool(self.disable_var.get())
        self._close()

    def _cancel(self):
        self.confirmed = False
        self.disable_confirm = False
        self._close()

    def _close(self):
        var = getattr(self, "disable_var", None)
        self.disable_var = None
        if var is not None:
            try:
                del var
            except Exception:
                pass
        try:
            self.dialog.destroy()
        except Exception:
            pass
        if self._temp_root is not None:
            try:
                self._temp_root.destroy()
            except Exception:
                pass
            self._temp_root = None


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

    def __init__(
        self,
        config: ConfigManager,
        ctp_runner: Optional[CTPRunner],
        quit_callback=None,
        start_callback=None,
        stop_callback=None,
        running_callback=None,
    ):
        self.config = config
        self.ctp_runner = ctp_runner
        self.quit_callback = quit_callback
        self.start_callback = start_callback
        self.stop_callback = stop_callback
        self.running_callback = running_callback
        self.visible = True
        self.alerts: List[str] = []
        self.price_inline_editor: Optional[tk.Entry] = None
        self.fetch_contract_button: Optional[ttk.Button] = None
        self.diagnose_button: Optional[ttk.Button] = None
        self.contract_fetching = False
        self.connection_diagnosing = False
        self.add_row_iid = "__add_contract_row__"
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
        self.window.title("FM - 实时状态")

        self.setup_ui()
        self.refresh()

        self.window.resizable(True, True)
        self.window.minsize(980, 480)

        # 居中显示
        self.center_window(1100, 560)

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
        top_frame = ttk.Frame(self.window)
        top_frame.pack(fill="x", padx=5, pady=5)

        info_frame = ttk.Frame(top_frame)
        info_frame.pack(fill="x")

        self.hint_tooltip = None
        self.timeframe_options = list(TIMEFRAME_OPTIONS)
        self.timeframe_label_to_key = {
            label: key for key, label in self.timeframe_options
        }
        self.selected_timeframe = DEFAULT_TIMEFRAME

        self.current_connection_text = "未连接"
        self.connection_label = ttk.Label(
            info_frame,
            text="连接: 未连接",
            foreground="blue",
            cursor="hand2",
            width=34,
            anchor="w",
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
            text="前置: -",
            foreground="blue",
            cursor="hand2",
            width=28,
            anchor="w",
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

        action_frame = ttk.Frame(top_frame)
        action_frame.pack(fill="x", pady=(6, 0))

        ttk.Button(action_frame, text="删除合约", command=self.delete_selected_contract).pack(
            side="left"
        )
        ttk.Button(action_frame, text="设置", command=self.open_settings).pack(
            side="left", padx=(6, 0)
        )
        self.fetch_contract_button = ttk.Button(
            action_frame,
            text="获取合约列表",
            command=self.fetch_contract_list,
        )
        self.fetch_contract_button.pack(side="left", padx=(6, 0))
        self.diagnose_button = ttk.Button(
            action_frame,
            text="连接诊断",
            command=self.run_connection_diagnosis,
        )
        self.diagnose_button.pack(side="left", padx=(6, 0))
        ttk.Button(action_frame, text="清空记录", command=self.clear_alerts).pack(
            side="left", padx=(6, 0)
        )
        self.monitor_button = ttk.Button(
            action_frame,
            text="开始监控",
            command=self.toggle_monitoring,
        )
        self.monitor_button.pack(
            side="left", padx=(6, 0)
        )
        ttk.Button(action_frame, text="退出程序", command=self.exit_program).pack(
            side="left", padx=(6, 0)
        )

        price_frame = ttk.LabelFrame(self.window, text="实时价格", padding=5)
        price_frame.pack(fill="both", expand=True, padx=5, pady=5)

        columns = (
            "symbol",
            "name",
            "monitor_state",
            "rule_upper",
            "rule_lower",
            "rule_upper_pct",
            "rule_lower_pct",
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
        self.price_tree.tag_configure("add_row", foreground="#1f6feb")

        self.price_tree.heading("symbol", text="代码")
        self.price_tree.heading("name", text="名称")
        self.price_tree.heading("monitor_state", text="监控状态")
        self.price_tree.heading("rule_upper", text="上限")
        self.price_tree.heading("rule_lower", text="下限")
        self.price_tree.heading("rule_upper_pct", text="涨幅%")
        self.price_tree.heading("rule_lower_pct", text="跌幅%")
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
        self.price_tree.column("rule_upper_pct", width=60)
        self.price_tree.column("rule_lower_pct", width=60)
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
        self.price_tree.bind("<Button-1>", self.on_price_tree_click)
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
            conn_text = self._shorten_text(self.current_connection_text, 28)
            self.connection_label.config(text=f"连接: {conn_text}")
            self.current_front_text = current_front
            front_text = self._shorten_text(current_front, 24)
            self.front_label.config(text=f"前置: {front_text}")
            self.last_tick_label.config(text=f"最近 Tick: {last_tick}")
            self.tick_count_label.config(text=f"Tick 数: {tick_count}")

            is_running = self._is_monitor_running()
            if is_running:
                self.monitor_button.config(text="停止监控")
            else:
                self.monitor_button.config(text="开始监控")

            if self.price_inline_editor is None:
                selected_symbol, selected_add_row, yview_top = self._capture_price_tree_state()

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
                                f"{rule.upper_change_pct:.2f}",
                                f"{rule.lower_change_pct:.2f}",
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
                            f"{rule.upper_change_pct:.2f}",
                            f"{rule.lower_change_pct:.2f}",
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

                self.price_tree.insert(
                    "",
                    "end",
                    iid=self.add_row_iid,
                    values=("新增", "", "", "", "", "", "", "-", "-", "-", "-", "-", "-"),
                    tags=("add_row",),
                )

                self._restore_price_tree_state(
                    selected_symbol=selected_symbol,
                    selected_add_row=selected_add_row,
                    yview_top=yview_top,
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
        self._clear_price_inline_editor()
        try:
            self.window.withdraw()
        except Exception:
            pass

    @staticmethod
    def _shorten_text(text: str, max_len: int) -> str:
        text = str(text or "").strip()
        if max_len <= 1 or len(text) <= max_len:
            return text
        return text[: max_len - 1] + "…"

    def _capture_price_tree_state(self):
        selected_symbol = None
        selected_add_row = False
        yview_top = 0.0

        try:
            yview = self.price_tree.yview()
            if yview:
                yview_top = float(yview[0])
        except Exception:
            yview_top = 0.0

        selection = self.price_tree.selection()
        if selection:
            item_id = selection[0]
            if item_id == self.add_row_iid:
                selected_add_row = True
            else:
                values = self.price_tree.item(item_id, "values")
                if values:
                    selected_symbol = str(values[0]).strip().lower()

        return selected_symbol, selected_add_row, yview_top

    def _restore_price_tree_state(
        self,
        selected_symbol: Optional[str],
        selected_add_row: bool,
        yview_top: float,
    ):
        try:
            y = max(0.0, min(1.0, float(yview_top)))
            self.price_tree.yview_moveto(y)
        except Exception:
            pass

        target_item_id = None
        if selected_add_row and self.price_tree.exists(self.add_row_iid):
            target_item_id = self.add_row_iid
        elif selected_symbol:
            for item_id in self.price_tree.get_children():
                if item_id == self.add_row_iid:
                    continue
                values = self.price_tree.item(item_id, "values")
                if values and str(values[0]).strip().lower() == selected_symbol:
                    target_item_id = item_id
                    break

        if target_item_id:
            try:
                self.price_tree.selection_set(target_item_id)
                self.price_tree.focus(target_item_id)
            except Exception:
                pass

    def _release_tk_refs(self):
        var = getattr(self, "timeframe_var", None)
        self.timeframe_var = None
        if var is not None:
            try:
                del var
            except Exception:
                pass

    def on_timeframe_changed(self, _event=None):
        label = (self.timeframe_var.get() or "").strip()
        timeframe = self.timeframe_label_to_key.get(label)
        if timeframe:
            self.selected_timeframe = timeframe
        if self.visible:
            self.refresh()

    def delete_selected_contract(self):
        selection = self.price_tree.selection()
        if not selection:
            messagebox.showwarning("提示", "请先选中要删除的合约", parent=self.window)
            return

        if selection[0] == self.add_row_iid:
            messagebox.showwarning("提示", "“新增”行不能删除", parent=self.window)
            return

        values = self.price_tree.item(selection[0], "values")
        if not values:
            return
        symbol = (values[0] or "").strip().lower()
        if not symbol:
            return

        if not messagebox.askyesno(
            "确认删除",
            f"确认删除合约 {symbol.upper()} 吗？",
            parent=self.window,
        ):
            return

        self.config.remove_rule(symbol)
        logger.info(f"已删除合约规则: {symbol}")
        self.refresh()

    def fetch_contract_list(self):
        if self.contract_fetching:
            return

        if self.ctp_runner is None:
            self.ctp_runner = CTPRunner(self.config)

        runner = self.ctp_runner
        was_running = self._is_monitor_running()
        pre_status = self._get_runner_status_text(runner)
        pre_issue = self._is_connection_issue_status(pre_status)

        self.contract_fetching = True
        if self.fetch_contract_button:
            try:
                self.fetch_contract_button.config(state="disabled")
            except Exception:
                pass

        def _finish_fetch_state():
            self.contract_fetching = False
            if self.fetch_contract_button:
                try:
                    self.fetch_contract_button.config(state="normal")
                except Exception:
                    pass

        def _worker():
            reconnect_reason = ""
            try:
                contracts = runner.fetch_contract_list(months_ahead=14)
            except Exception as e:
                post_status = self._get_runner_status_text(runner)
                reconnect_reason = self._build_reconnect_reason(
                    runner=runner,
                    was_running=was_running,
                    pre_issue=pre_issue,
                    pre_status=pre_status,
                    post_status=post_status,
                )
                logger.error(f"获取合约列表失败: {e}")
                self.schedule(
                    lambda: showerror_with_log(
                        "错误",
                        f"获取合约列表失败：{e}",
                        parent=self.window,
                    )
                )
                if reconnect_reason:
                    self.schedule(
                        lambda reason=reconnect_reason: self._prompt_reconnect_after_contract_query(
                            reason
                        )
                    )
                self.schedule(_finish_fetch_state)
                return

            post_status = self._get_runner_status_text(runner)
            reconnect_reason = self._build_reconnect_reason(
                runner=runner,
                was_running=was_running,
                pre_issue=pre_issue,
                pre_status=pre_status,
                post_status=post_status,
            )
            query_diag = str(getattr(runner, "last_contract_query_diag", "") or "").strip()

            def _show_dialog():
                if reconnect_reason:
                    self._prompt_reconnect_after_contract_query(reconnect_reason)

                if not contracts:
                    detail = ""
                    if query_diag:
                        detail = f"\n\n查询阶段信息：\n{query_diag}"
                    messagebox.showwarning(
                        "提示",
                        "未获取到可用合约，当前交易前置可能未返回登录/查询回报，请检查连接诊断或稍后重试。"
                        + detail,
                        parent=self.window,
                    )
                    return

                win = tk.Toplevel(self.window)
                win.title("合约列表")
                win.geometry("620x560")
                win.transient(self.window)
                win.grab_set()

                filter_frame = ttk.Frame(win, padding=(8, 8, 8, 4))
                filter_frame.pack(fill="x")

                ttk.Label(filter_frame, text="筛选:").pack(side="left")
                search_var = tk.StringVar(master=win, value="")
                search_entry = ttk.Entry(filter_frame, textvariable=search_var, width=24)
                search_entry.pack(side="left", padx=(4, 6))

                only_addable_var = tk.BooleanVar(master=win, value=False)
                ttk.Checkbutton(
                    filter_frame,
                    text="仅显示可添加",
                    variable=only_addable_var,
                ).pack(side="left")

                summary_label = ttk.Label(filter_frame, text="")
                summary_label.pack(side="right")

                help_frame = ttk.Frame(win, padding=(8, 0, 8, 6))
                help_frame.pack(fill="x")
                ttk.Label(
                    help_frame,
                    text="说明：可按代码或名称筛选；勾选“仅显示可添加”可隐藏已添加项；支持 Ctrl/Shift 多选后点击“添加选中合约”。",
                    foreground="#666666",
                    wraplength=590,
                ).pack(anchor="w")

                frame = ttk.Frame(win, padding=(8, 0, 8, 8))
                frame.pack(fill="both", expand=True)

                tree = ttk.Treeview(frame, columns=("symbol", "name", "status"), show="headings")
                tree.heading("symbol", text="代码")
                tree.heading("name", text="名称")
                tree.heading("status", text="状态")
                tree.column("symbol", width=110, anchor="center")
                tree.column("name", width=320, anchor="w")
                tree.column("status", width=120, anchor="center")

                y_scroll = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
                tree.configure(yscrollcommand=y_scroll.set)
                tree.pack(side="left", fill="both", expand=True)
                y_scroll.pack(side="right", fill="y")

                def _refresh_contract_tree():
                    keyword = (search_var.get() or "").strip().lower()
                    only_addable = bool(only_addable_var.get())
                    exists = {r.symbol.lower() for r in self.config.rules}

                    for item_id in tree.get_children():
                        tree.delete(item_id)

                    visible = 0
                    addable = 0
                    for symbol, name in contracts:
                        sym = symbol.lower()
                        nm = (name or "").strip()
                        status_text = "已添加" if sym in exists else "可添加"

                        if only_addable and status_text != "可添加":
                            continue

                        if keyword and keyword not in sym and keyword not in nm.lower():
                            continue

                        tree.insert("", "end", values=(sym.upper(), nm, status_text))
                        visible += 1
                        if status_text == "可添加":
                            addable += 1

                    summary_label.config(text=f"显示 {visible} 条，可添加 {addable} 条")

                search_entry.bind("<KeyRelease>", lambda _e: _refresh_contract_tree())
                only_addable_var.trace_add("write", lambda *_: _refresh_contract_tree())
                _refresh_contract_tree()

                def _add_selected():
                    selection = tree.selection()
                    if not selection:
                        messagebox.showwarning("提示", "请先选择要添加的合约", parent=win)
                        return

                    added = 0
                    for item_id in selection:
                        values = tree.item(item_id, "values")
                        if not values:
                            continue
                        symbol = str(values[0]).strip().lower()
                        name = str(values[1]).strip() or symbol.upper()
                        if not symbol or self.config.get_rule(symbol):
                            continue

                        self.config.add_rule(AlertRule(symbol=symbol, name=name))
                        added += 1

                    if added > 0:
                        logger.info(f"从合约列表新增 {added} 个合约")
                        self.refresh()
                        _refresh_contract_tree()
                        messagebox.showinfo("完成", f"已新增 {added} 个合约", parent=win)
                    else:
                        messagebox.showinfo("提示", "没有新增合约", parent=win)

                btn_frame = ttk.Frame(win)
                btn_frame.pack(fill="x", padx=8, pady=(0, 8))
                ttk.Button(btn_frame, text="添加选中合约", command=_add_selected).pack(
                    side="left"
                )
                ttk.Button(btn_frame, text="关闭", command=win.destroy).pack(
                    side="right"
                )

            self.schedule(_show_dialog)
            self.schedule(_finish_fetch_state)

        threading.Thread(target=_worker, daemon=True).start()

    def _get_runner_status_text(self, runner: Optional[CTPRunner]) -> str:
        if not runner:
            return ""
        return str(getattr(runner, "status", "")).strip()

    def _is_connection_issue_status(self, status: str) -> bool:
        text = (status or "").strip()
        if not text:
            return False
        issue_prefixes = (
            "前置连接断开",
            "启动失败",
            "运行异常",
            "认证失败",
            "登录失败",
            "登录请求失败",
            "订阅失败",
            "订阅请求失败",
        )
        return any(text.startswith(prefix) for prefix in issue_prefixes)

    def _runner_process_exited(self, runner: Optional[CTPRunner]) -> bool:
        if not runner:
            return False
        process = getattr(runner, "process", None)
        if process is None:
            return False
        try:
            return process.poll() is not None
        except Exception:
            return False

    def _build_reconnect_reason(
        self,
        runner: Optional[CTPRunner],
        was_running: bool,
        pre_issue: bool,
        pre_status: str,
        post_status: str,
    ) -> str:
        if not was_running:
            return ""

        process_exited = self._runner_process_exited(runner)
        post_issue = self._is_connection_issue_status(post_status)
        if not process_exited and (pre_issue or not post_issue):
            return ""

        if process_exited:
            return "检测到行情进程已退出"
        if post_status and post_status != pre_status:
            return f"检测到连接状态变为：{post_status}"
        return "检测到行情连接异常"

    def _prompt_reconnect_after_contract_query(self, reason: str):
        reason_text = (reason or "").strip() or "检测到行情连接异常"

        if not self.start_callback or not self.stop_callback:
            messagebox.showwarning(
                "连接提示",
                f"{reason_text}\n可在托盘菜单中手动停止并重启监控。",
                parent=self.window,
            )
            return

        if not messagebox.askyesno(
            "连接提示",
            f"{reason_text}\n可能受合约查询影响，是否立即尝试重连行情？",
            parent=self.window,
        ):
            return

        def _reconnect_worker():
            try:
                self.stop_callback()
            except Exception as e:
                logger.error(f"自动重连前停止监控失败: {e}")
            time.sleep(0.5)
            try:
                try:
                    self.start_callback(silent=True)
                except TypeError:
                    self.start_callback()
            except Exception as e:
                logger.error(f"自动重连启动监控失败: {e}")

        threading.Thread(target=_reconnect_worker, daemon=True).start()

    def run_connection_diagnosis(self):
        if self.connection_diagnosing:
            return

        if self.ctp_runner is None:
            self.ctp_runner = CTPRunner(self.config)

        self.connection_diagnosing = True
        if self.diagnose_button:
            try:
                self.diagnose_button.config(state="disabled")
            except Exception:
                pass

        def _finish_diag_state():
            self.connection_diagnosing = False
            if self.diagnose_button:
                try:
                    self.diagnose_button.config(state="normal")
                except Exception:
                    pass

        def _worker():
            try:
                report = self.ctp_runner.diagnose_front_connectivity()
            except Exception as e:
                logger.error(f"连接诊断失败: {e}")
                self.schedule(
                    lambda: showerror_with_log(
                        "错误",
                        f"连接诊断失败：{e}",
                        parent=self.window,
                    )
                )
                self.schedule(_finish_diag_state)
                return

            def _show_report_dialog():
                generated_at = report.get("generated_at", "-")
                timeout_sec = report.get("timeout_sec", "-")
                proxy_text = (report.get("proxy") or "").strip() or "(未配置)"
                total = int(report.get("total", 0) or 0)
                direct_ok = int(report.get("direct_ok_count", 0) or 0)
                proxy_ok = int(report.get("proxy_ok_count", 0) or 0)
                items = report.get("items") or []

                lines = [
                    f"生成时间: {generated_at}",
                    f"探测超时: {timeout_sec}s",
                    f"代理配置: {proxy_text}",
                    f"直连可达: {direct_ok}/{total}",
                ]
                if proxy_text != "(未配置)":
                    lines.append(f"代理可达: {proxy_ok}/{total}")
                lines.append("")

                for item in items:
                    front_type = item.get("type", "-")
                    front = item.get("front", "-")
                    direct_ok_mark = "✅" if item.get("direct_ok") else "❌"
                    direct_msg = item.get("direct_msg", "-")
                    lines.append(f"[{front_type}] {front}")
                    lines.append(f"  直连: {direct_ok_mark} {direct_msg}")

                    proxy_ok_val = item.get("proxy_ok")
                    proxy_msg = item.get("proxy_msg", "-")
                    if proxy_ok_val is None:
                        lines.append(f"  代理: - {proxy_msg}")
                    else:
                        proxy_ok_mark = "✅" if proxy_ok_val else "❌"
                        lines.append(f"  代理: {proxy_ok_mark} {proxy_msg}")
                    lines.append("")

                dialog = tk.Toplevel(self.window)
                dialog.title("连接诊断结果")
                dialog.geometry("760x520")
                dialog.transient(self.window)

                frame = ttk.Frame(dialog, padding=8)
                frame.pack(fill="both", expand=True)

                text = tk.Text(frame, wrap="word")
                text.pack(side="left", fill="both", expand=True)
                scrollbar = ttk.Scrollbar(frame, orient="vertical", command=text.yview)
                scrollbar.pack(side="right", fill="y")
                text.configure(yscrollcommand=scrollbar.set)

                text.insert("1.0", "\n".join(lines).strip() + "\n")
                text.config(state="disabled")

                bottom = ttk.Frame(dialog, padding=(8, 0, 8, 8))
                bottom.pack(fill="x")
                ttk.Button(bottom, text="关闭", command=dialog.destroy).pack(side="right")

            self.schedule(_show_report_dialog)
            self.schedule(_finish_diag_state)

        threading.Thread(target=_worker, daemon=True).start()

    def _is_monitor_running(self) -> bool:
        if callable(self.running_callback):
            try:
                return bool(self.running_callback())
            except Exception:
                return False
        if not self.ctp_runner:
            return False
        return str(getattr(self.ctp_runner, "status", "")).strip() not in (
            "",
            "未启动",
            "已停止",
        )

    def toggle_monitoring(self):
        if self._is_monitor_running():
            if not self.stop_callback:
                return
            threading.Thread(target=self.stop_callback, daemon=True).start()
            return

        if not self.start_callback:
            return
        threading.Thread(target=self.start_callback, daemon=True).start()

    def exit_program(self):
        if not self.quit_callback:
            return
        self.quit_callback(parent=self.window)

    def open_settings(self):
        LoginDialog(self.config, parent=self.window)

    def _clear_price_inline_editor(self):
        editor = self.price_inline_editor
        self.price_inline_editor = None
        if not editor:
            return
        try:
            editor.destroy()
        except Exception:
            pass

    def _begin_price_limit_inline_edit(self, item_id: str, column: str):
        values = self.price_tree.item(item_id, "values")
        if not values or len(values) < 8:
            return

        col_map = {"#4": 3, "#5": 4, "#6": 5, "#7": 6}
        col_index = col_map.get(column)
        if col_index is None:
            return
        bbox = self.price_tree.bbox(item_id, column)
        if not bbox:
            return
        x, y, width, height = bbox

        current_text = str(values[col_index]).strip()
        self._clear_price_inline_editor()

        editor = tk.Entry(self.price_tree)
        editor.insert(0, current_text)
        editor.select_range(0, "end")
        editor.focus_set()
        editor.place(x=x, y=y, width=width, height=height)
        editor.bind("<Return>", lambda _e: self._commit_price_limit_inline_edit(item_id, column))
        editor.bind("<Escape>", lambda _e: self._clear_price_inline_editor())
        editor.bind("<FocusOut>", lambda _e: self._commit_price_limit_inline_edit(item_id, column))
        self.price_inline_editor = editor

    def _commit_price_limit_inline_edit(self, item_id: str, column: str):
        editor = self.price_inline_editor
        if not editor:
            return

        raw_text = editor.get().strip()
        self._clear_price_inline_editor()

        values = self.price_tree.item(item_id, "values")
        if not values:
            return

        symbol = (values[0] or "").strip().lower()
        if not symbol:
            return

        rule = self.config.get_rule(symbol)
        if not rule:
            return

        try:
            value = float(raw_text or "0")
        except ValueError:
            messagebox.showerror("输入错误", "请输入有效数字", parent=self.window)
            return

        if column == "#4":
            rule.upper_price = value
            logger.info(f"状态窗口更新上限: {symbol} -> {value:.2f}")
        elif column == "#5":
            rule.lower_price = value
            logger.info(f"状态窗口更新下限: {symbol} -> {value:.2f}")
        elif column == "#6":
            rule.upper_change_pct = value
            logger.info(f"状态窗口更新涨幅阈值: {symbol} -> {value:.2f}%")
        elif column == "#7":
            rule.lower_change_pct = value
            logger.info(f"状态窗口更新跌幅阈值: {symbol} -> {value:.2f}%")
        else:
            return

        self.config.add_rule(rule)
        self.refresh()

    def _begin_add_contract_inline_edit(self, item_id: str, column: str):
        if item_id != self.add_row_iid or column != "#1":
            return

        bbox = self.price_tree.bbox(item_id, column)
        if not bbox:
            return
        x, y, width, height = bbox

        self._clear_price_inline_editor()
        editor = tk.Entry(self.price_tree)
        editor.insert(0, "")
        editor.focus_set()
        editor.place(x=x, y=y, width=width, height=height)
        editor.bind("<Return>", lambda _e: self._commit_add_contract_inline_edit(item_id))
        editor.bind("<Escape>", lambda _e: self._clear_price_inline_editor())
        editor.bind("<FocusOut>", lambda _e: self._commit_add_contract_inline_edit(item_id))
        self.price_inline_editor = editor

    def _commit_add_contract_inline_edit(self, item_id: str):
        editor = self.price_inline_editor
        if not editor:
            return

        raw_text = editor.get().strip()
        self._clear_price_inline_editor()

        if item_id != self.add_row_iid:
            return

        symbol = "".join(raw_text.split()).lower()
        if not symbol:
            self.refresh()
            return

        if self.config.get_rule(symbol):
            messagebox.showwarning(
                "提示",
                f"合约 {symbol.upper()} 已存在",
                parent=self.window,
            )
            return

        self.config.add_rule(AlertRule(symbol=symbol, name=symbol.upper()))
        logger.info(f"状态窗口新增合约: {symbol}")
        self.refresh()

    def on_price_tree_click(self, event):
        item_id = self.price_tree.identify_row(event.y)
        column = self.price_tree.identify_column(event.x)
        if item_id != self.add_row_iid or column != "#1":
            return None

        self.price_tree.selection_set(item_id)
        self.window.after(0, lambda: self._begin_add_contract_inline_edit(item_id, column))
        return "break"

    def on_price_tree_double_click(self, event):
        item_id = self.price_tree.identify_row(event.y)
        column = self.price_tree.identify_column(event.x)
        if not item_id:
            return

        if item_id == self.add_row_iid:
            if column == "#1":
                self._begin_add_contract_inline_edit(item_id, column)
            return

        if column in ("#4", "#5", "#6", "#7"):
            self._begin_price_limit_inline_edit(item_id, column)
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
        self._clear_price_inline_editor()
        self.hide()

    def destroy(self):
        """销毁状态窗口（程序退出时调用）"""
        if self._thread_id is not None and threading.get_ident() != self._thread_id:
            self.schedule(self.destroy)
            return

        self.visible = False
        self._ready.clear()
        try:
            self._clear_price_inline_editor()
            self.hide_hint_tooltip()
            self._release_tk_refs()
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
