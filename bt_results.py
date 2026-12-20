# -*- coding: utf-8 -*-
"""結果一覧ウィンドウ（並べ替え・S## と N## のペア比較）。"""
from __future__ import annotations

import csv
import io
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import bt_core as core
import bt_widgets as W
from bt_widgets import C

LIST_COLS = [
    ("label", "ラベル", 190, "w"), ("status", "状態", 76, "w"), ("net", "純益", 96, "e"), ("pf", "PF", 60, "e"),
    ("trades", "本数", 56, "e"), ("win_rate", "勝率%", 60, "e"), ("maxdd_usd", "最大DD$", 86, "e"),
    ("maxdd_pct", "DD%", 56, "e"), ("rf", "RF", 56, "e"), ("seconds", "秒", 56, "e"), ("message", "メッセージ", 260, "w"),
]
PAIR_COLS = [
    ("no", "#", 36, "center"), ("s_label", "S 側", 170, "w"), ("n_label", "N 側", 190, "w"),
    ("s_net", "純益 S", 90, "e"), ("n_net", "純益 N", 90, "e"), ("d_net", "差", 80, "e"), ("d_net_pct", "差%", 60, "e"),
    ("s_trades", "本数 S", 56, "e"), ("n_trades", "本数 N", 56, "e"), ("d_trades", "差", 46, "e"),
    ("s_pf", "PF S", 56, "e"), ("n_pf", "PF N", 56, "e"), ("s_maxdd_usd", "DD$ S", 76, "e"), ("n_maxdd_usd", "DD$ N", 76, "e"),
]
_cache: dict[str, tuple[float, dict]] = {}


def fmt(v, kind=""):
    if v is None or v == "":
        return ""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    if kind in ("trades", "d_trades", "s_trades", "n_trades"):
        return f"{int(round(f)):+d}" if kind == "d_trades" else f"{int(round(f))}"
    if kind in ("pf", "rf", "s_pf", "n_pf"):
        return f"{f:.3f}"
    if kind.startswith("d_"):
        return f"{f:+,.2f}"
    return f"{f:,.2f}"


def rows_from_qa(qa_dir: Path, progress=None) -> list[dict]:
    """いつもの場所（Reports\\QA）の htm から、結果の表だけを読んで集計する。"""
    import mt5_report
    out = []
    files = sorted(Path(qa_dir).glob("*.htm"))
    n = len(files)
    for i, p in enumerate(files, 1):
        if progress:
            progress(i, n, p.name)
        m = p.stat().st_mtime
        c = _cache.get(str(p))
        if not c or c[0] != m:
            c = (m, mt5_report.summarize_quick(p))
            _cache[str(p)] = c
        s = c[1]
        if s.get("error") and "net" not in s:
            out.append({"label": p.stem, "status": "読めない", "message": s["error"], "htm": str(p)})
            continue
        out.append({
            "label": p.stem, "status": "完了", "net": round(s.get("net", 0), 2), "pf": round(s.get("pf", 0), 3),
            "trades": s.get("n", 0), "win_rate": round(s.get("wr", 0), 2), "maxdd_usd": round(s.get("maxdd", 0), 2),
            "maxdd_pct": round(s.get("maxdd_pct", 0), 2), "rf": round(s.get("rf", 0), 3), "seconds": "",
            "message": "", "htm": str(p),
        })
    return out


class ResultsWindow(tk.Toplevel):
    def __init__(self, app, sessions_dir: Path, qa_dir: Path, select: str | None = None):
        super().__init__(app)
        self.app, self.sessions_dir, self.qa_dir = app, Path(sessions_dir), Path(qa_dir)
        self.title(f"結果一覧 — {core.APP_NAME}")
        self.configure(bg=C["bg"])
        self.geometry("1240x640")
        self.minsize(900, 420)
        W.dark_titlebar(self)
        self.rows: list[dict] = []
        self.pairs: list[dict] = []
        self.sort_state = {}
        self._load_seq = 0
        self._loading = False
        self._load_error = ""
        top = ttk.Frame(self)
        top.pack(fill="x", padx=12, pady=(10, 4))
        ttk.Label(top, text="結果一覧", style="Head.TLabel").pack(side="left")
        self.v_src = tk.StringVar()
        self.cb_src = W.DarkCombo(top, self.v_src, width=36)
        self.cb_src.pack(side="left", padx=(16, 6))
        self.cb_src.bind("<<ComboboxSelected>>", lambda e=None: self.load())
        ttk.Button(top, text="更新", command=self.reload_sources).pack(side="left")
        ttk.Button(top, text="CSVに書き出す", command=self.export_dialog).pack(side="right")
        ttk.Button(top, text="フォルダを開く", command=self.open_folder).pack(side="right", padx=6)
        ttk.Button(top, text="分析ツールで開く", command=self.open_in_analysis_tool).pack(side="right", padx=6)
        self.info = ttk.Label(self, text="読み込み中…", style="Sub.TLabel")
        self.info.pack(fill="x", padx=14)
        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True, padx=12, pady=(4, 12))
        self.tv_list = self._make_tree(self.nb, LIST_COLS, "一覧")
        self.tv_pair = self._make_tree(self.nb, PAIR_COLS, "ペア比較（S## ↔ N##）")
        self.tv_list.bind("<Double-1>", self._open_row)
        for tv in (self.tv_list, self.tv_pair):
            tv.tag_configure("bad", foreground=C["bad"])
            tv.tag_configure("neg", foreground=C["bad"])
            tv.tag_configure("warn", foreground=C["warn"])
            tv.tag_configure("same", foreground=C["ok"])
            tv.tag_configure("diff", foreground=C["warn"])
            tv.tag_configure("lone", foreground=C["muted"])
        # 窓を先に出してから読む（UI スレッドを止めない）
        self.update_idletasks()
        self.after(1, lambda: self.reload_sources(select))

    def _make_tree(self, nb, cols, title):
        f = ttk.Frame(nb, style="Panel.TFrame")
        nb.add(f, text=title)
        tv = ttk.Treeview(f, columns=[c[0] for c in cols], show="headings", selectmode="extended")
        for key, head, w, anc in cols:
            tv.heading(key, text=head, command=lambda k=key, t=tv: self.sort_by(t, k))
            tv.column(key, width=w, anchor=anc, stretch=(key in ("message",)))
        ys = ttk.Scrollbar(f, orient="vertical", command=tv.yview)
        xs = ttk.Scrollbar(f, orient="horizontal", command=tv.xview)
        tv.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        tv.grid(row=0, column=0, sticky="nsew")
        ys.grid(row=0, column=1, sticky="ns")
        xs.grid(row=1, column=0, sticky="ew")
        f.rowconfigure(0, weight=1)
        f.columnconfigure(0, weight=1)
        tv._cols = cols
        return tv

    # ---- 結果の出どころ
    def sources(self):
        out = [("いつもの場所（Reports\\QA）", None)]
        if self.sessions_dir.is_dir():
            ss = sorted((p for p in self.sessions_dir.iterdir() if (p / "summary.csv").exists()),
                        key=lambda p: p.stat().st_mtime, reverse=True)
            out += [(f"セッション: {p.name}", p) for p in ss]
        return out

    def reload_sources(self, select=None):
        self._sources = self.sources()
        names = [n for n, _ in self._sources]
        self.cb_src["values"] = names
        want = None
        if select:
            for n, p in self._sources:
                if p is not None and p.name == select:
                    want = n
        if want is None:
            if self.v_src.get() in names:
                want = self.v_src.get()
            elif len(names) > 1:
                # ボタンから開いたときは、いちばん新しいセッションを出す（QA の htm を全部読み直さない）
                want = names[1]
            else:
                want = names[0]
        self.v_src.set(want)
        self.load()

    def current(self):
        for n, p in getattr(self, "_sources", []):
            if n == self.v_src.get():
                return p
        return None

    def load(self):
        """読み込みを始める。htm が多いときは別スレッド。終わったら wait_load() で待てる。"""
        self._load_seq += 1
        seq = self._load_seq
        folder = self.current()
        self._loading = True
        self._load_error = ""
        n_htm = 0
        if folder is None:
            try:
                n_htm = len(list(Path(self.qa_dir).glob("*.htm"))) if Path(self.qa_dir).is_dir() else 0
            except OSError:
                n_htm = 0
        cheap = folder is not None or n_htm <= 2
        self.info.configure(text="読み込み中…")

        def progress(i, n, name, seq=seq):
            if seq != self._load_seq:
                return
            def _upd(i=i, n=n, name=name):
                if seq != self._load_seq:
                    return
                self.info.configure(text=f"読み込み中…  {i}/{n}  {name}")
            try:
                self.after(0, _upd)
            except tk.TclError:
                pass

        def work(seq=seq, folder=folder):
            err, rows, where = "", [], ""
            try:
                if folder is None:
                    rows = rows_from_qa(self.qa_dir, progress=progress if not cheap else None)
                    where = str(self.qa_dir)
                else:
                    rows = core.read_summary_csv(folder / "summary.csv")
                    where = str(folder)
            except Exception as e:  # noqa: BLE001
                err = str(e)
                rows, where = [], str(folder or self.qa_dir)
            def done(err=err, rows=rows, where=where):
                self._on_loaded(seq, rows, where, err)
            try:
                if cheap:
                    done()
                else:
                    self.after(0, done)
            except tk.TclError:
                pass

        if cheap:
            work()
        else:
            threading.Thread(target=work, daemon=True, name="btr-results").start()

    def _on_loaded(self, seq, rows, where, err):
        if seq != self._load_seq:
            return
        self._loading = False
        self._load_error = err or ""
        if err:
            self.rows, self.pairs = [], []
            self.fill()
            self.info.configure(text=f"{where}    読み込みに失敗しました: {err}")
            return
        self.rows = rows
        self.pairs = core.pair_rows(self.rows)
        self.fill()
        n_err = sum(1 for r in self.rows if r.get("status") in ("エラー", "スキップ", "読めない"))
        paired = [p for p in self.pairs if p["paired"]]
        same = sum(1 for p in paired if p["same"])
        lone = len(self.pairs) - len(paired)
        self.info.configure(text=f"{where}    {len(self.rows)} 本（エラー {n_err}）    "
                                 f"ペア {len(paired)}（一致 {same}・差あり {len(paired) - same}・相手なし {lone}）")

    def wait_load(self, timeout=60):
        """テスト用。読み込みが終わるまでイベントを回す。"""
        end = time.time() + timeout
        while self._loading and time.time() < end:
            self.update()
            time.sleep(0.01)
        # after(1) でまだ始まっていない最初の読み込みも待つ
        if not hasattr(self, "_sources"):
            while time.time() < end and not hasattr(self, "_sources"):
                self.update()
                time.sleep(0.01)
            while self._loading and time.time() < end:
                self.update()
                time.sleep(0.01)
        if self._loading:
            raise TimeoutError("結果一覧の読み込みが終わりませんでした")
        return not self._load_error

    def fill(self):
        tv = self.tv_list
        tv.delete(*tv.get_children())
        for k, r in enumerate(self.rows):
            tags = []
            if r.get("status") in ("エラー", "スキップ", "読めない"):
                tags.append("bad")
            elif r.get("status") == "完了(注意)":
                tags.append("warn")
            elif (core._f(r.get("net")) or 0) < 0:
                tags.append("neg")
            tv.insert("", "end", iid=f"r{k}", tags=tags, values=[fmt(r.get(c[0]), c[0]) if c[0] not in ("label", "status", "message") else r.get(c[0], "") for c in LIST_COLS])
        tv = self.tv_pair
        tv.delete(*tv.get_children())
        for k, p in enumerate(self.pairs):
            tag = "lone" if not p["paired"] else ("same" if p["same"] else "diff")
            tv.insert("", "end", iid=f"p{k}", tags=(tag,), values=[
                fmt(p.get(c[0]), c[0]) if c[0] not in ("no", "s_label", "n_label") else p.get(c[0], "") for c in PAIR_COLS])

    def sort_by(self, tv, key):
        rev = self.sort_state.get((id(tv), key), False)
        items = [(tv.set(i, key), i) for i in tv.get_children("")]

        def k(x):
            v = x[0].replace(",", "").replace("+", "")
            return core.sort_key(v)
        items.sort(key=k, reverse=rev)
        for n, (_, i) in enumerate(items):
            tv.move(i, "", n)
        self.sort_state[(id(tv), key)] = not rev
        for c in tv._cols:
            mark = (" ▼" if rev else " ▲") if c[0] == key else ""
            tv.heading(c[0], text=c[1] + mark)

    def _open_row(self, _=None):
        sel = self.tv_list.selection()
        if not sel:
            return
        r = self.rows[int(sel[0][1:])]
        p = r.get("htm")
        if p and Path(p).exists():
            self.app._open_path(Path(p))

    # ---- 外部の分析ツール連携（任意。無くても BT 実行と結果確認はできる）
    def _analysis_tool_setting(self) -> str:
        """config.ini の [tools] AnalysisTool（設定画面でも指定できる）。"""
        cfg = getattr(self.app, "cfg", None)
        if isinstance(cfg, dict) and (cfg.get("tools.AnalysisTool") or "").strip():
            return cfg["tools.AnalysisTool"].strip()
        ini = Path(__file__).resolve().parent / "config.ini"
        try:
            sec = ""
            for raw in ini.read_text(encoding="utf-8-sig", errors="replace").splitlines():
                line = raw.strip()
                if line.startswith("[") and line.endswith("]"):
                    sec = line[1:-1]
                elif sec == "tools" and "=" in line:
                    k, v = line.split("=", 1)
                    if k.strip() == "AnalysisTool":
                        return v.strip()
        except OSError:
            pass
        return ""

    def _save_analysis_tool_setting(self, value: str):
        """選んだ場所を config.ini の [tools] AnalysisTool に控える（他の行はそのまま）。"""
        cfg = getattr(self.app, "cfg", None)
        if isinstance(cfg, dict):
            cfg["tools.AnalysisTool"] = value
        ini = Path(__file__).resolve().parent / "config.ini"
        try:
            lines = ini.read_text(encoding="utf-8-sig", errors="replace").splitlines() if ini.exists() else []
        except OSError:
            lines = []
        out, sec, done = [], "", False
        for raw in lines:
            line = raw.strip()
            if line.startswith("[") and line.endswith("]"):
                if sec == "tools" and not done:
                    out.append(f"AnalysisTool={value}")
                    done = True
                sec = line[1:-1]
            elif sec == "tools" and "=" in line and line.split("=", 1)[0].strip() == "AnalysisTool":
                if not done:
                    out.append(f"AnalysisTool={value}")
                    done = True
                continue
            out.append(raw)
        if not done:
            if sec != "tools":
                out += ["", "[tools]"]
            out.append(f"AnalysisTool={value}")
        try:
            ini.write_text("\n".join(out) + "\n", encoding="utf-8")
        except OSError:
            pass

    @staticmethod
    def _resolve_analysis_tool(cand: Path):
        """ファイル（.py / .exe など）でもフォルダでも受け付ける。
        フォルダのときは中の *_App.py を探す（無ければ .py が1つだけのときそれ）。"""
        try:
            if cand.is_file():
                return cand
            if cand.is_dir():
                apps = sorted(cand.glob("*_App.py"))
                if apps:
                    return apps[0]
                pys = sorted(cand.glob("*.py"))
                if len(pys) == 1:
                    return pys[0]
        except OSError:
            pass
        return None

    def _analysis_tool(self):
        """分析ツールの場所。設定 → 環境変数 → 前回の控え → 隣/中のフォルダの順。
        旧版の環境変数・控えファイル・フォルダ名も互換のため黙って見る。"""
        here = Path(__file__).resolve().parent
        cands = []
        setting = self._analysis_tool_setting()
        if setting:
            cands.append(Path(setting))
        for name in ("ANALYSIS_TOOL", "RUMILYZER_DIR"):  # 後者は旧版互換
            env = os.environ.get(name)
            if env:
                cands.append(Path(env))
        for marker_name in ("analysis_tool_path.txt", "rumilyzer_path.txt"):  # 後者は旧版互換
            marker = here / marker_name
            if marker.exists():
                try:
                    saved = marker.read_text(encoding="utf-8").strip()
                    if saved:
                        cands.append(Path(saved))
                except OSError:
                    pass
        cands += [here.parent / "AnalysisTool", here / "AnalysisTool",
                  here.parent / "Rumilyzer", here / "Rumilyzer"]  # 後2つは旧版互換
        for d in cands:
            app = self._resolve_analysis_tool(d)
            if app is not None:
                return app
        if setting:
            messagebox.showerror(
                "分析ツール",
                f"設定された分析ツールが見つかりません:\n{setting}\n\n"
                "メイン画面の［設定…］か、config.ini の [tools] AnalysisTool で"
                "場所（実行ファイル .py / .exe、またはフォルダ）を直してください。",
                parent=self)
            return None
        if not messagebox.askyesno(
                "分析ツール",
                "外部の分析ツールがまだ設定されていません。\n\n"
                "分析ツールは任意です。無くても BT 実行と結果確認はできます。\n"
                "使う場合は、メイン画面の［設定…］か config.ini の [tools] AnalysisTool で"
                "場所を指定してください（.py / .exe、またはフォルダ）。\n\n"
                "今、場所を選びますか？",
                parent=self):
            return None
        picked = filedialog.askopenfilename(
            parent=self, title="分析ツールの実行ファイルを選んでください（.py / .exe）",
            filetypes=[("分析ツール", "*.py *.exe"), ("すべて", "*.*")])
        if not picked:
            return None
        app = Path(picked)
        self._save_analysis_tool_setting(str(app))
        return app

    def open_in_analysis_tool(self):
        """選択行（無ければ全行）の htm を外部の分析ツールで開く（任意機能）。"""
        sel = self.tv_list.selection()
        idxs = [int(s[1:]) for s in sel] if sel else list(range(len(self.rows)))
        folder = self.current()
        paths = []
        for i in idxs:
            if i >= len(self.rows):
                continue
            h = (self.rows[i].get("htm") or "").strip()
            if not h:
                continue
            hp = Path(h)
            if not hp.is_absolute():
                hp = (folder / "QA" / hp.name) if folder else hp
            if not hp.exists() and folder is not None:
                alt = folder / "QA" / hp.name
                if alt.exists():
                    hp = alt
            if hp.exists() and hp not in paths:
                paths.append(hp)
        if not paths:
            messagebox.showinfo("分析ツール", "開けるレポート（htm）がありません。", parent=self)
            return
        app = self._analysis_tool()
        if app is None:
            return
        cmd = [sys.executable, str(app)] if app.suffix.lower() == ".py" else [str(app)]
        try:
            subprocess.Popen([*cmd, *[str(p) for p in paths]], cwd=str(app.parent))
        except OSError as e:
            messagebox.showerror("分析ツール", f"起動できませんでした: {e}", parent=self)

    def open_folder(self):
        f = self.current() or self.qa_dir
        self.app._open_path(f)

    def export_csv(self, path: Path, which: str = "list"):
        buf = io.StringIO()
        if which == "pair":
            keys = [c[0] for c in PAIR_COLS]
            w = csv.DictWriter(buf, fieldnames=keys, extrasaction="ignore", lineterminator="\r\n")
            w.writeheader()
            for p in self.pairs:
                w.writerow({k: p.get(k) for k in keys})
        else:
            w = csv.DictWriter(buf, fieldnames=core.SUMMARY_FIELDS, extrasaction="ignore", lineterminator="\r\n")
            w.writeheader()
            for r in self.rows:
                w.writerow({k: r.get(k, "") for k in core.SUMMARY_FIELDS})
        Path(path).write_text("\ufeff" + buf.getvalue(), encoding="utf-8")
        return path

    def export_dialog(self):
        which = "pair" if self.nb.index(self.nb.select()) == 1 else "list"
        p = filedialog.asksaveasfilename(parent=self, defaultextension=".csv",
                                         initialfile=("pairs.csv" if which == "pair" else "results.csv"),
                                         filetypes=[("CSV", "*.csv")])
        if p:
            self.export_csv(Path(p), which)
