# -*- coding: utf-8 -*-
"""BT_Runner の部品（配色・コンボ・日付ピッカー・通知・ダイアログ）。標準ライブラリだけ。"""
from __future__ import annotations

import base64
import calendar
import os
import subprocess
import sys
import tkinter as tk
import tkinter.font as tkfont
from datetime import date
from tkinter import ttk

# ------------------------------------------------------------------ 配色
THEMES = {
    # 紺のパネル色
    "norn": {
        "bg": "#111722", "panel": "#19212f", "card": "#232d3f", "line": "#34425a",
        "text": "#e6edf6", "muted": "#8fa0b5", "accent": "#3f779e", "accent2": "#2c5878",
        "accent_hi": "#4f8fbd", "accent_fg": "#f3f7fb", "sel_fg": "#f3f7fb",
        "warn": "#e39a3b", "bad": "#e74c3c", "ok": "#2ecc71", "run": "#5dade2",
        "row": "#141820", "head": "#7fb3d9",
    },
    # 今までの配色（ティール）
    "classic": {
        "bg": "#07090d", "panel": "#10151c", "card": "#171e27", "line": "#3a4656",
        "text": "#f3f6fa", "muted": "#a7b4c4", "accent": "#6ee0c4", "accent2": "#2f7a6c",
        "accent_hi": "#9af0da", "accent_fg": "#0c0f14", "sel_fg": "#07090d",
        "warn": "#e8b86d", "bad": "#e07a7a", "ok": "#7dcea0", "run": "#6ab0f3",
        "row": "#0b0f15", "head": "#6ee0c4",
    },
}
THEME_NAMES = {"norn": "紺・青", "classic": "クラシック（ティール）"}

C: dict = dict(THEMES["norn"])
FONTS = {"ui": "Segoe UI", "ui_b": "Segoe UI Semibold", "mono": "Consolas"}


def apply_theme(name: str) -> str:
    name = name if name in THEMES else "norn"
    C.clear()
    C.update(THEMES[name])
    return name


def pick_fonts(root):
    """Consolas→ Cascadia Mono → Courier New。無い環境では Tk の既定。"""
    try:
        fams = {f.lower(): f for f in tkfont.families(root)}
    except tk.TclError:
        return FONTS
    for cand in ("Consolas", "Cascadia Mono", "Courier New", "DejaVu Sans Mono"):
        if cand.lower() in fams:
            FONTS["mono"] = fams[cand.lower()]
            break
    for cand in ("Segoe UI", "Yu Gothic UI", "Meiryo UI", "DejaVu Sans"):
        if cand.lower() in fams:
            FONTS["ui"] = fams[cand.lower()]
            FONTS["ui_b"] = "Segoe UI Semibold" if cand == "Segoe UI" and "segoe ui semibold" in fams else fams[cand.lower()]
            break
    return FONTS


def entry_kw():
    return dict(
        bg=C["row"], fg=C["text"], insertbackground=C["text"],
        disabledbackground=C["row"], disabledforeground=C["muted"], readonlybackground=C["row"],
        relief="flat", highlightthickness=1, highlightbackground=C["line"], highlightcolor=C["accent"],
        font=(FONTS["ui"], 10), bd=0,
    )


def dark_entry(parent, textvariable=None, **kw):
    opt = entry_kw()
    opt.update(kw)
    return tk.Entry(parent, textvariable=textvariable, **opt)


def dark_check(parent, text, variable, bg=None):
    return tk.Checkbutton(
        parent, text=text, variable=variable,
        bg=bg or C["panel"], fg=C["text"], selectcolor=C["row"],
        activebackground=bg or C["panel"], activeforeground=C["text"],
        highlightthickness=0, bd=0, font=(FONTS["ui"], 9),
    )


def dark_radio(parent, text, variable, value, bg=None):
    return tk.Radiobutton(
        parent, text=text, variable=variable, value=value,
        bg=bg or C["panel"], fg=C["text"], selectcolor=C["row"],
        activebackground=bg or C["panel"], activeforeground=C["text"],
        highlightthickness=0, bd=0, font=(FONTS["ui"], 9), anchor="w",
    )


def small_button(parent, text, command, width=2):
    return tk.Button(
        parent, text=text, command=command, bg=C["card"], fg=C["text"],
        activebackground=C["accent2"], activeforeground=C["sel_fg"],
        relief="flat", bd=0, width=width, font=(FONTS["ui"], 9), cursor="hand2",
    )


class IconButton(tk.Canvas):
    """フォントに頼らず図形で描く小さいボタン（▾ / カレンダー）。"""

    def __init__(self, parent, kind, command, size=20):
        super().__init__(parent, width=size, height=size, bg=C["card"],
                         highlightthickness=0, bd=0, cursor="hand2")
        self.kind, self.command, self.size = kind, command, size
        self._state = "normal"
        self.bind("<Configure>", lambda e: self._draw())
        self.bind("<Enter>", lambda e: self._hover(True))
        self.bind("<Leave>", lambda e: self._hover(False))
        self.bind("<ButtonRelease-1>", lambda e: self.invoke())
        self._draw()

    def _hover(self, on):
        if self._state == "normal":
            self.configure(bg=C["accent2"] if on else C["card"])

    def invoke(self):
        if self._state == "normal" and self.command:
            self.command()

    def configure(self, cnf=None, **kw):
        if "state" in kw:
            self._state = kw.pop("state")
            self._draw()
        return super().configure(cnf, **kw)

    config = configure

    def _draw(self):
        self.delete("all")
        w = max(self.winfo_width(), self.size)
        h = max(self.winfo_height(), self.size)
        col = C["text"] if self._state == "normal" else C["line"]
        cx, cy = w / 2, h / 2
        if self.kind == "down":
            self.create_polygon(cx - 4, cy - 2, cx + 4, cy - 2, cx, cy + 3, fill=col, outline=col)
        else:  # cal
            self.create_rectangle(cx - 6, cy - 5, cx + 6, cy + 6, outline=col)
            self.create_rectangle(cx - 6, cy - 5, cx + 6, cy - 2, outline=col, fill=col)
            for dx in (-3, 0, 3):
                for dy in (1, 4):
                    self.create_rectangle(cx + dx - 1, cy + dy - 1, cx + dx, cy + dy, outline=col, fill=col)


# ------------------------------------------------------------------ コンボ
class DarkCombo(tk.Frame):
    """色を合わせたコンボ。state="normal" なら手入力もできる。"""

    HEADER_PREFIX = "── "

    def __init__(self, parent, textvariable, values=(), width=14, state="readonly"):
        super().__init__(parent, bg=C["panel"])
        self.var = textvariable
        self._values = list(values)
        self._cb = None
        self.ent = dark_entry(self, textvariable=textvariable, width=width)
        if state == "readonly":
            self.ent.configure(state="readonly")
        self.ent.pack(side="left", fill="x", expand=True)
        self.btn = IconButton(self, "down", self._open)
        self.btn.pack(side="left", fill="y")
        self.pop = None

    def __setitem__(self, key, val):
        if key == "values":
            self._values = list(val)

    def __getitem__(self, key):
        if key == "values":
            return list(self._values)
        return super().__getitem__(key)

    def bind(self, seq, fn, add=None):
        self._cb = fn
        return super().bind(seq, fn, add)

    def is_header(self, v: str) -> bool:
        return str(v).startswith(self.HEADER_PREFIX)

    def _open(self):
        if self.pop is not None:
            try:
                self.pop.destroy()
            except tk.TclError:
                pass
        pop = tk.Toplevel(self)
        self.pop = pop
        pop.overrideredirect(True)
        pop.configure(bg=C["line"])
        x = self.winfo_rootx()
        y = self.winfo_rooty() + self.winfo_height()
        pop.geometry(f"+{x}+{y}")
        n = len(self._values)
        lb = tk.Listbox(
            pop, bg=C["row"], fg=C["text"], selectbackground=C["accent2"],
            selectforeground=C["sel_fg"], relief="flat", activestyle="none",
            font=(FONTS["ui"], 10), highlightthickness=0, height=min(self.max_rows(), max(3, n)),
            width=max(14, max((len(str(v)) for v in self._values), default=10) + 2),
        )
        sb = None
        if n > self.max_rows():
            sb = ttk.Scrollbar(pop, orient="vertical", command=lb.yview)
            lb.configure(yscrollcommand=sb.set)
        lb.pack(side="left", padx=1, pady=1)
        if sb:
            sb.pack(side="left", fill="y")
        for k, v in enumerate(self._values):
            lb.insert("end", v)
            if self.is_header(v):
                lb.itemconfigure(k, fg=C["head"], selectbackground=C["row"], selectforeground=C["head"])
        cur = self.var.get()
        if cur in self._values:
            k = self._values.index(cur)
            lb.see(k)
            lb.selection_set(k)
        self.lb = lb

        def pick(_=None):
            s = lb.curselection()
            if s:
                v = lb.get(s[0])
                if self.is_header(v):
                    lb.selection_clear(0, "end")
                    return
                self.var.set(v)
                if self._cb:
                    self._cb()
            pop.destroy()
            self.pop = None

        lb.bind("<ButtonRelease-1>", pick)
        lb.bind("<Return>", pick)
        lb.bind("<Escape>", lambda e: (pop.destroy(), setattr(self, "pop", None)))
        pop.bind("<FocusOut>", lambda e: self._maybe_close(pop))
        pop.focus_set()
        lb.focus_set()

    def _maybe_close(self, pop):
        def chk():
            try:
                f = pop.focus_get()
            except (KeyError, tk.TclError):
                f = None
            if f is None or not str(f).startswith(str(pop)):
                try:
                    pop.destroy()
                except tk.TclError:
                    pass
                self.pop = None
        self.after(60, chk)

    def max_rows(self):
        return 12


class SymbolCombo(DarkCombo):
    """銘柄。グループの見出しは選べない。手入力（サフィックス付きなど）もできる。"""

    def __init__(self, parent, textvariable, groups=(), width=10):
        super().__init__(parent, textvariable, values=(), width=width, state="normal")
        self.set_groups(groups)

    def set_groups(self, groups):
        vals = []
        for name, syms in groups:
            if not syms:
                continue
            vals.append(f"{self.HEADER_PREFIX}{name} ──")
            vals.extend(syms)
        self._values = vals

    def max_rows(self):
        return 20


# ------------------------------------------------------------------ 日付ピッカー
class DatePopup(tk.Toplevel):
    """カレンダーで日付を選ぶ。書式は YYYY.MM.DD。"""

    WD = ["月", "火", "水", "木", "金", "土", "日"]

    def __init__(self, parent, var: tk.StringVar, anchor=None, parse=None, fmt=None, on_pick=None):
        super().__init__(parent)
        self.var, self.parse, self.fmt, self.on_pick = var, parse, fmt, on_pick
        self.title("日付を選ぶ")
        self.configure(bg=C["line"])
        self.resizable(False, False)
        self.transient(parent.winfo_toplevel())
        d = parse(var.get()) if parse else None
        self.sel = d
        self.cur = (d or date.today()).replace(day=1)
        body = tk.Frame(self, bg=C["panel"])
        body.pack(padx=1, pady=1)
        self.body = body
        hdr = tk.Frame(body, bg=C["panel"])
        hdr.pack(fill="x", padx=6, pady=(6, 2))
        small_button(hdr, "<<", lambda: self.shift(-12), width=3).pack(side="left")
        small_button(hdr, "<", lambda: self.shift(-1), width=3).pack(side="left", padx=2)
        self.title_lbl = tk.Label(hdr, text="", bg=C["panel"], fg=C["text"], font=(FONTS["ui_b"], 11), width=12)
        self.title_lbl.pack(side="left", expand=True)
        small_button(hdr, ">", lambda: self.shift(1), width=3).pack(side="left", padx=2)
        small_button(hdr, ">>", lambda: self.shift(12), width=3).pack(side="left")
        self.grid_f = tk.Frame(body, bg=C["panel"])
        self.grid_f.pack(padx=6, pady=2)
        ft = tk.Frame(body, bg=C["panel"])
        ft.pack(fill="x", padx=6, pady=(2, 6))
        small_button(ft, "今日", lambda: self.pick(date.today()), width=5).pack(side="left")
        small_button(ft, "昨日", lambda: self.pick(date.fromordinal(date.today().toordinal() - 1)), width=5).pack(side="left", padx=4)
        small_button(ft, "閉じる", self.destroy, width=6).pack(side="right")
        self.bind("<Escape>", lambda e: self.destroy())
        self.draw()
        if anchor is not None:
            self.update_idletasks()
            x = anchor.winfo_rootx()
            y = anchor.winfo_rooty() + anchor.winfo_height() + 2
            self.geometry(f"+{x}+{y}")
        try:
            self.grab_set()
        except tk.TclError:
            pass
        self.focus_set()

    def shift(self, months: int):
        y, m = self.cur.year, self.cur.month - 1 + months
        y += m // 12
        m = m % 12 + 1
        self.cur = date(y, m, 1)
        self.draw()

    def draw(self):
        for w in self.grid_f.winfo_children():
            w.destroy()
        self.title_lbl.configure(text=f"{self.cur.year}年 {self.cur.month}月")
        for c, w in enumerate(self.WD):
            fg = C["bad"] if c == 6 else (C["head"] if c == 5 else C["muted"])
            tk.Label(self.grid_f, text=w, bg=C["panel"], fg=fg, font=(FONTS["ui"], 9), width=3).grid(row=0, column=c)
        today = date.today()
        cal = calendar.Calendar(firstweekday=0)
        for r, week in enumerate(cal.monthdatescalendar(self.cur.year, self.cur.month), start=1):
            for c, d in enumerate(week):
                other = d.month != self.cur.month
                fg = C["muted"] if other else (C["bad"] if c == 6 else (C["head"] if c == 5 else C["text"]))
                bg = C["card"]
                if self.sel and d == self.sel:
                    bg, fg = C["accent"], C["accent_fg"]
                elif d == today:
                    bg = C["accent2"]
                b = tk.Button(self.grid_f, text=str(d.day), width=3, relief="flat", bd=0,
                              bg=bg, fg=fg, activebackground=C["accent_hi"], activeforeground=C["accent_fg"],
                              font=(FONTS["ui"], 9), cursor="hand2", command=lambda d=d: self.pick(d))
                b.grid(row=r, column=c, padx=1, pady=1)

    def pick(self, d: date):
        self.var.set(self.fmt(d) if self.fmt else d.strftime("%Y.%m.%d"))
        if self.on_pick:
            self.on_pick(d)
        self.destroy()


# ------------------------------------------------------------------ ダイアログ
def ask_session_dialog(parent, zip_name: str, n_jobs: int, default_choice: str, sessions_rel: str):
    """zip を取り込んだあとに出す。戻り値 {"choice": "session"|"default", "name": str, "remember": bool}"""
    win = tk.Toplevel(parent)
    win.title("出力先を選ぶ")
    win.configure(bg=C["panel"])
    win.transient(parent)
    win.resizable(False, False)
    out = {"choice": "default", "name": zip_name, "remember": False, "cancel": True}
    v_choice = tk.StringVar(value=default_choice if default_choice in ("session", "default") else "session")
    v_name = tk.StringVar(value=zip_name)
    v_rem = tk.BooleanVar(value=False)
    pad = dict(padx=16, anchor="w")
    tk.Label(win, text=f"zip を取り込みました（{n_jobs} ジョブ）", bg=C["panel"], fg=C["text"],
             font=(FONTS["ui_b"], 11)).pack(pady=(14, 2), **pad)
    tk.Label(win, text="このジョブの結果（htm・グラフ・約定CSV）をどこに出しますか？", bg=C["panel"], fg=C["muted"],
             font=(FONTS["ui"], 9)).pack(pady=(0, 8), **pad)
    dark_radio(win, "パックの結果フォルダに出す（おすすめ）", v_choice, "session").pack(**pad)
    row = tk.Frame(win, bg=C["panel"])
    row.pack(fill="x", padx=36, pady=(2, 6))
    tk.Label(row, text=sessions_rel + "\\", bg=C["panel"], fg=C["muted"], font=(FONTS["ui"], 9)).pack(side="left")
    ent = dark_entry(row, v_name, width=34)
    ent.pack(side="left", fill="x", expand=True)
    tk.Label(win, text="同じ名前があれば _2, _3…（設定で日時にもできます）", bg=C["panel"], fg=C["muted"],
             font=(FONTS["ui"], 8)).pack(padx=36, anchor="w")
    dark_radio(win, "いつもの場所に出す（Reports\\QA / Reports\\deals）", v_choice, "default").pack(pady=(8, 0), **pad)
    dark_check(win, "次から聞かない（この選び方を使う。設定でもどせます）", v_rem).pack(pady=(10, 0), **pad)
    bar = tk.Frame(win, bg=C["panel"])
    bar.pack(fill="x", padx=16, pady=12)

    def ok():
        out.update(choice=v_choice.get(), name=v_name.get().strip() or zip_name, remember=bool(v_rem.get()), cancel=False)
        win.destroy()

    ttk.Button(bar, text="OK", style="Accent.TButton", command=ok).pack(side="right")
    ttk.Button(bar, text="いつもの場所で", command=lambda: (out.update(cancel=False), win.destroy())).pack(side="right", padx=6)
    win.bind("<Return>", lambda e: ok())
    win.update_idletasks()
    try:
        px, py = parent.winfo_rootx(), parent.winfo_rooty()
        win.geometry(f"+{px + 220}+{py + 160}")
        win.grab_set()
    except tk.TclError:
        pass
    win.wait_window()
    return out


# ------------------------------------------------------------------ ツールチップ（v2.10）
class Tooltip:
    """マウスを乗せて少し待つと、説明の小窓を出す。widget._bt_tip に文を持つ（試験で数える）。"""
    DELAY = 450

    def __init__(self, widget, text: str, wrap: int = 360):
        self.widget, self.text, self.wrap = widget, text, wrap
        self.tip = None
        self._after = None
        widget._bt_tip = text
        widget._bt_tooltip = self
        for w in self._targets(widget):
            w.bind("<Enter>", self._enter, add="+")
            w.bind("<Leave>", self._leave, add="+")
            w.bind("<ButtonPress>", self._leave, add="+")

    @staticmethod
    def _targets(widget):
        out = [widget]
        try:
            out.extend(widget.winfo_children())
        except tk.TclError:
            pass
        return out

    def _enter(self, _=None):
        self._cancel()
        # 予約はルート（Tk）に付ける: 閉じるときの after_cancel（ルートから全部消す）と食い違わないように
        self._after = self.widget._root().after(self.DELAY, self.show)

    def _leave(self, _=None):
        self._cancel()
        self.hide()

    def _cancel(self):
        if self._after:
            try:
                self.widget._root().after_cancel(self._after)
            except tk.TclError:
                pass
            self._after = None

    def show(self):
        self._after = None
        if self.tip or not self.text:
            return
        try:
            if not self.widget.winfo_exists() or not self.widget.winfo_viewable():
                return
            x = self.widget.winfo_rootx() + 12
            y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
        except tk.TclError:
            return
        self.tip = tw = tk.Toplevel(self.widget)
        tw.wm_overrideredirect(True)
        tw.configure(bg=C["line"])
        tk.Label(tw, text=self.text, justify="left", wraplength=self.wrap, bg=C["card"], fg=C["text"],
                 font=(FONTS["ui"], 9), padx=8, pady=5).pack(padx=1, pady=1)
        tw.wm_geometry(f"+{x}+{y}")

    def hide(self):
        if self.tip:
            try:
                self.tip.destroy()
            except tk.TclError:
                pass
            self.tip = None


def tip(widget, text: str):
    Tooltip(widget, text)
    return widget


def choice_dialog(parent, title: str, message: str, buttons, default=None):
    """ボタンを並べて選ばせる。buttons = [(値, 文字, 目立たせる?)]。閉じたら None。"""
    win = tk.Toplevel(parent)
    win.title(title)
    win.configure(bg=C["panel"])
    win.transient(parent)
    win.resizable(False, False)
    out = {"v": None}
    tk.Label(win, text=message, bg=C["panel"], fg=C["text"], justify="left", wraplength=460,
             font=(FONTS["ui"], 10)).pack(padx=18, pady=(16, 10), anchor="w")
    bar = tk.Frame(win, bg=C["panel"])
    bar.pack(fill="x", padx=16, pady=(0, 14))

    def pick(v):
        out["v"] = v
        win.destroy()

    for v, text, accent in reversed(list(buttons)):
        ttk.Button(bar, text=text, style="Accent.TButton" if accent else "TButton",
                   command=lambda v=v: pick(v)).pack(side="right", padx=4)
    if default is not None:
        win.bind("<Return>", lambda e: pick(default))
    win.bind("<Escape>", lambda e: pick(None))
    win.update_idletasks()
    try:
        win.geometry(f"+{parent.winfo_rootx() + 200}+{parent.winfo_rooty() + 160}")
        win.grab_set()
    except tk.TclError:
        pass
    win.wait_window()
    return out["v"]


# ------------------------------------------------------------------ 通知
def toast_script(title: str, body: str) -> str:
    """Windows PowerShell 5.1 の WinRT でトーストを出すスクリプト（モジュール不要）。"""
    def esc(s):
        return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                 .replace('"', "&quot;").replace("'", "''"))
    xml = ('<toast><visual><binding template="ToastGeneric">'
           f'<text>{esc(title)}</text><text>{esc(body)}</text></binding></visual></toast>')
    app_id = r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"
    return (
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null\n"
        "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] > $null\n"
        "$x = New-Object Windows.Data.Xml.Dom.XmlDocument\n"
        f"$x.LoadXml('{xml}')\n"
        "$t = [Windows.UI.Notifications.ToastNotification]::new($x)\n"
        f"[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{app_id}').Show($t)\n"
    )


def toast_command(title: str, body: str) -> list[str]:
    enc = base64.b64encode(toast_script(title, body).encode("utf-16-le")).decode("ascii")
    return ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-EncodedCommand", enc]


def _hwnd(root):
    import ctypes
    return ctypes.windll.user32.GetParent(root.winfo_id()) or root.winfo_id()


def flash_window(root, count=5) -> bool:
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        class FLASHWINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("hwnd", wintypes.HWND), ("dwFlags", wintypes.DWORD),
                        ("uCount", wintypes.UINT), ("dwTimeout", wintypes.DWORD)]
        fi = FLASHWINFO(ctypes.sizeof(FLASHWINFO), _hwnd(root), 0x3 | 0xC, count, 0)  # ALL | TIMERNOFG
        ctypes.windll.user32.FlashWindowEx(ctypes.byref(fi))
        return True
    except Exception:
        return False


def notify(root, title: str, body: str, ok: bool = True, sound=True, toast=True, flash=True, runner=None) -> list[str]:
    """終わったことを知らせる。使えた方法の名前を返す。runner はテスト用（コマンドを受け取る）。"""
    used = []
    if os.name != "nt" and runner is None:
        try:
            root.bell()
            used.append("bell")
        except tk.TclError:
            pass
        return used
    if sound:
        try:
            import winsound  # type: ignore
            winsound.MessageBeep(winsound.MB_OK if ok else winsound.MB_ICONHAND)
            used.append("sound")
        except Exception:
            pass
    shown = False
    if toast:
        cmd = toast_command(title, body)
        try:
            if runner is not None:
                runner(cmd)
            else:
                flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
                subprocess.Popen(cmd, creationflags=flags, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            used.append("toast")
            shown = True
        except Exception:
            shown = False
    if flash and flash_window(root):
        used.append("flash")
    if not used or (not shown and "flash" not in used and "sound" not in used):
        try:
            root.bell()
            used.append("bell")
        except tk.TclError:
            pass
    return used


def dark_titlebar(win) -> bool:
    """Windows 10 1809+ / 11 のタイトルバーを暗くする。失敗したら何もしない。"""
    if os.name != "nt":
        return False
    try:
        import ctypes
        hwnd = _hwnd(win)
        val = ctypes.c_int(1)
        for attr in (20, 19):
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), ctypes.sizeof(val)) == 0:
                return True
    except Exception:
        pass
    return False


def place_over(win, master, w: int, h: int, dx=None, dy=None):
    """v2.10: 子窓を親窓の上（中央。dx/dy 指定時は左上からずらす）に置く。画面からはみ出さない。"""
    try:
        master.update_idletasks()
        mx, my = master.winfo_rootx(), master.winfo_rooty()
        mw, mh = master.winfo_width(), master.winfo_height()
        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        w, h = min(w, sw), min(h, sh - 40)
        x = mx + (dx if dx is not None else (mw - w) // 2)
        y = my + (dy if dy is not None else (mh - h) // 3)
        x = max(0, min(x, sw - w))
        y = max(0, min(y, sh - h - 40))
        win.geometry(f"{w}x{h}+{x}+{y}")
    except tk.TclError:
        win.geometry(f"{w}x{h}")
