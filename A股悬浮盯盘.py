# -*- coding: utf-8 -*-
"""
A股悬浮盯盘工具
数据源：腾讯行情公开接口（非官方接口，稳定性与实时性不作保证）
"""
import json
import os
import re
import sys
import threading
import time
import urllib.request
import urllib.parse
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog
from pathlib import Path

APP_NAME = "A股悬浮盯盘"
REFRESH_SECONDS = 2
DEFAULT_CODES = ["sh600519", "sz300750", "sz000001"]
BG = "#171a21"
PANEL = "#202631"
FG = "#e8edf5"
MUTED = "#8993a4"
UP = "#ff5b65"
DOWN = "#00c087"
ACCENT = "#4c8bf5"
FONT = ("Microsoft YaHei UI", 9)

def app_dir():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent

DATA_DIR = Path(os.environ.get("APPDATA", str(Path.home()))) / "AStockFloat"
DATA_DIR.mkdir(parents=True, exist_ok=True)
CONFIG_PATH = DATA_DIR / "config.json"

def load_config():
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        if isinstance(data.get("codes"), list):
            return data
    except Exception:
        pass
    return {"codes": DEFAULT_CODES, "refresh": REFRESH_SECONDS, "opacity": 0.96, "startup": True}

def save_config(cfg):
    CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

def normalize_code(value):
    s = value.strip().lower()
    s = re.sub(r"\s+", "", s)
    if re.fullmatch(r"(sh|sz|bj)\d{6}", s):
        return s
    if re.fullmatch(r"\d{6}", s):
        if s.startswith(("6", "9")):
            return "sh" + s
        if s.startswith(("4", "8")):
            return "bj" + s
        return "sz" + s
    raise ValueError("请输入 6 位股票代码，或 sh600000 / sz000001 / bj430047 格式。")

def fetch_quotes(codes):
    if not codes:
        return {}
    query = ",".join("s_" + c for c in codes)
    url = "https://qt.gtimg.cn/q=" + urllib.parse.quote(query, safe=",")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=5) as response:
        raw = response.read().decode("gbk", errors="replace")
    result = {}
    for chunk in raw.split(";"):
        if '="' not in chunk:
            continue
        left, right = chunk.split('="', 1)
        key = left.split("_")[-1].strip()
        fields = right.rstrip('"').split("~")
        if len(fields) < 6:
            continue
        try:
            name = fields[1]
            code = fields[2]
            price = float(fields[3] or 0)
            prev = float(fields[4] or 0)
            change = ((price - prev) / prev * 100) if prev else 0.0
            result[key] = {"name": name, "code": code, "price": price, "change": change}
        except (ValueError, IndexError):
            continue
    return result

def set_startup(enabled):
    if os.name != "nt":
        return
    import winreg
    key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
        value_name = "AStockFloat"
        if enabled:
            if getattr(sys, "frozen", False):
                command = '"' + str(Path(sys.executable).resolve()) + '"'
            else:
                pythonw = Path(sys.executable)
                if pythonw.name.lower() == "python.exe":
                    pythonw = pythonw.with_name("pythonw.exe")
                command = '"' + str(pythonw) + '" "' + str(Path(__file__).resolve()) + '"'
            winreg.SetValueEx(key, value_name, 0, winreg.REG_SZ, command)
        else:
            try:
                winreg.DeleteValue(key, value_name)
            except FileNotFoundError:
                pass

class FloatApp:
    def __init__(self, root):
        self.root = root
        self.cfg = load_config()
        self.codes = list(dict.fromkeys(self.cfg.get("codes", DEFAULT_CODES)))
        self.refresh_ms = max(2, int(self.cfg.get("refresh", 2))) * 1000
        self.busy = False
        self.closing = False
        self.last_update = "等待行情"
        self.root.title(APP_NAME)
        self.root.configure(bg=BG)
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", float(self.cfg.get("opacity", 0.96)))
        self.root.resizable(False, False)
        self.root.geometry("330x310+80+100")
        self.root.protocol("WM_DELETE_WINDOW", self.hide_to_tray_hint)
        self._build()
        self.root.bind("<Escape>", lambda e: self.root.withdraw())
        self.root.bind("<Control-q>", lambda e: self.root.destroy())
        self.root.bind("<Button-3>", self._context_menu)
        if self.cfg.get("startup", True):
            try:
                set_startup(True)
            except Exception:
                pass
        self.refresh()
        self.root.after(self.refresh_ms, self._tick)

    def _build(self):
        header = tk.Frame(self.root, bg=PANEL, padx=10, pady=8)
        header.pack(fill="x")
        tk.Label(header, text="●", fg=DOWN, bg=PANEL, font=("Arial", 9)).pack(side="left")
        tk.Label(header, text="A股自选盯盘", fg=FG, bg=PANEL, font=("Microsoft YaHei UI", 10, "bold")).pack(side="left", padx=(5, 0))
        tk.Button(header, text="＋", command=self.add_stock, bg=PANEL, fg=FG, relief="flat", bd=0, font=("Arial", 14), activebackground=ACCENT, activeforeground="white").pack(side="right")
        tk.Button(header, text="⚙", command=self.settings, bg=PANEL, fg=FG, relief="flat", bd=0, font=("Arial", 12), activebackground=ACCENT, activeforeground="white").pack(side="right", padx=5)

        table = tk.Frame(self.root, bg=BG, padx=10, pady=8)
        table.pack(fill="both", expand=True)
        self.table = table
        for col, (label, anchor, width) in enumerate([("股票名称", "w", 130), ("现价", "e", 75), ("涨跌幅", "e", 75)]):
            tk.Label(table, text=label, bg=BG, fg=MUTED, font=FONT, anchor=anchor, width=max(1, width//8)).grid(row=0, column=col, sticky="ew", pady=(0, 6))
        table.grid_columnconfigure(0, weight=2)
        table.grid_columnconfigure(1, weight=1)
        table.grid_columnconfigure(2, weight=1)
        self.rows = {}
        self.status = tk.Label(self.root, text=self.last_update, bg=PANEL, fg=MUTED, font=("Microsoft YaHei UI", 8), anchor="w", padx=10, pady=6)
        self.status.pack(fill="x")
        footer = tk.Frame(self.root, bg=PANEL, padx=8, pady=5)
        footer.pack(fill="x")
        tk.Button(footer, text="删除选中", command=self.remove_selected, bg="#303846", fg=FG, relief="flat", padx=7).pack(side="left")
        tk.Button(footer, text="立即刷新", command=self.refresh, bg="#303846", fg=FG, relief="flat", padx=7).pack(side="left", padx=5)
        tk.Label(footer, text="右键打开菜单", bg=PANEL, fg=MUTED, font=("Microsoft YaHei UI", 8)).pack(side="right")
        self.selected = None
        self._render_rows()

    def _render_rows(self):
        for widget in self.table.grid_slaves():
            if int(widget.grid_info().get("row", 0)) > 0:
                widget.destroy()
        self.rows.clear()
        for i, code in enumerate(self.codes, start=1):
            name = tk.Label(self.table, text=code, bg=BG, fg=FG, font=FONT, anchor="w", cursor="hand2")
            price = tk.Label(self.table, text="--", bg=BG, fg=FG, font=FONT, anchor="e")
            change = tk.Label(self.table, text="--", bg=BG, fg=MUTED, font=FONT, anchor="e")
            for w in (name, price, change):
                w.grid(row=i, column=(name, price, change).index(w), sticky="ew", pady=5)
                w.bind("<Button-1>", lambda e, c=code: self.select(c))
            self.rows[code] = (name, price, change)

    def select(self, code):
        self.selected = code
        for c, widgets in self.rows.items():
            for w in widgets:
                w.configure(bg="#303846" if c == code else BG)

    def refresh(self):
        if self.busy or self.closing:
            return
        self.busy = True
        codes = list(self.codes)
        def worker():
            try:
                quotes = fetch_quotes(codes)
                err = None
            except Exception as exc:
                quotes, err = {}, str(exc)
            def update():
                self.busy = False
                if self.closing:
                    return
                if err:
                    self.status.configure(text="行情获取失败，稍后重试：" + err[:55], fg=UP)
                else:
                    for code in codes:
                        if code not in self.rows:
                            continue
                        row = self.rows[code]
                        q = quotes.get(code)
                        if q:
                            row[0].configure(text=q["name"])
                            row[1].configure(text=f'{q["price"]:.2f}')
                            color = UP if q["change"] > 0 else DOWN if q["change"] < 0 else MUTED
                            row[2].configure(text=f'{q["change"]:+.2f}%', fg=color)
                        else:
                            row[1].configure(text="--")
                            row[2].configure(text="--")
                    self.status.configure(text="行情刷新 " + time.strftime("%H:%M:%S") + "  |  双击股票可复制代码", fg=MUTED)
            self.root.after(0, update)
        threading.Thread(target=worker, daemon=True).start()

    def _tick(self):
        if not self.closing:
            self.refresh()
            self.root.after(self.refresh_ms, self._tick)

    def add_stock(self):
        value = simpledialog.askstring("添加自选股", "输入 6 位股票代码（如 600519）或 sh600519：", parent=self.root)
        if not value:
            return
        try:
            code = normalize_code(value)
        except ValueError as exc:
            messagebox.showerror("代码格式错误", str(exc), parent=self.root)
            return
        if code not in self.codes:
            self.codes.append(code)
            self._save()
            self._render_rows()
            self.refresh()

    def remove_selected(self):
        if not self.selected:
            messagebox.showinfo("提示", "请先点击选中一只股票。", parent=self.root)
            return
        code = self.selected
        if messagebox.askyesno("删除自选股", f"确定删除 {code}？", parent=self.root):
            self.codes.remove(code)
            self.selected = None
            self._save()
            self._render_rows()
            self.refresh()

    def settings(self):
        win = tk.Toplevel(self.root)
        win.title("设置")
        win.configure(bg=BG)
        win.attributes("-topmost", True)
        win.resizable(False, False)
        win.geometry("270x190")
        tk.Label(win, text="刷新间隔（秒，最小 2 秒）", bg=BG, fg=FG).pack(anchor="w", padx=14, pady=(14, 4))
        interval = tk.StringVar(value=str(self.refresh_ms // 1000))
        tk.Entry(win, textvariable=interval, bg=PANEL, fg=FG, insertbackground=FG, relief="flat").pack(fill="x", padx=14)
        tk.Label(win, text="窗口透明度", bg=BG, fg=FG).pack(anchor="w", padx=14, pady=(12, 4))
        opacity = tk.DoubleVar(value=float(self.cfg.get("opacity", .96)))
        tk.Scale(win, from_=0.65, to=1.0, resolution=.01, orient="horizontal", variable=opacity, bg=BG, fg=FG, highlightthickness=0, troughcolor=PANEL).pack(fill="x", padx=10)
        startup = tk.BooleanVar(value=bool(self.cfg.get("startup", True)))
        tk.Checkbutton(win, text="Windows 开机自动启动", variable=startup, bg=BG, fg=FG, selectcolor=PANEL, activebackground=BG, activeforeground=FG).pack(anchor="w", padx=14, pady=5)
        def apply():
            try:
                sec = max(2, min(300, int(interval.get())))
            except ValueError:
                messagebox.showerror("设置错误", "刷新间隔请输入整数。", parent=win)
                return
            self.refresh_ms = sec * 1000
            self.root.attributes("-alpha", opacity.get())
            self.cfg.update({"refresh": sec, "opacity": opacity.get(), "startup": startup.get(), "codes": self.codes})
            try:
                set_startup(startup.get())
            except Exception as exc:
                messagebox.showwarning("开机启动设置失败", str(exc), parent=win)
            save_config(self.cfg)
            win.destroy()
        tk.Button(win, text="保存设置", command=apply, bg=ACCENT, fg="white", relief="flat", padx=12, pady=5).pack(pady=8)

    def _save(self):
        self.cfg["codes"] = self.codes
        self.cfg["refresh"] = self.refresh_ms // 1000
        save_config(self.cfg)

    def _context_menu(self, event):
        menu = tk.Menu(self.root, tearoff=0)
        menu.add_command(label="添加股票", command=self.add_stock)
        menu.add_command(label="删除选中", command=self.remove_selected)
        menu.add_command(label="设置", command=self.settings)
        menu.add_separator()
        menu.add_command(label="隐藏窗口（Esc）", command=self.root.withdraw)
        menu.add_command(label="退出程序（Ctrl+Q）", command=self.root.destroy)
        menu.tk_popup(event.x_root, event.y_root)

    def hide_to_tray_hint(self):
        self.root.withdraw()
        # 无第三方托盘依赖；可通过任务栏/启动项重新打开程序。

def main():
    root = tk.Tk()
    app = FloatApp(root)
    root.mainloop()

if __name__ == "__main__":
    main()
