# -*- coding: utf-8 -*-
"""パック作成（Pack Builder）の窓 — BT_Runner。

MT5 のテスターで保存した .set をドロップ → BT の条件と期間を付ける → 下見 → パック名を付けて作成
→ 「ランナーに登録して BT しますか？」。中身は pack_core.py。
ランナー（BT_App）の「パック作成…」から開くか、パック作成.bat で単独でも開けます。
"""
from __future__ import annotations

import sys
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "tools"))
import bt_core as core  # noqa: E402
import bt_widgets as W  # noqa: E402
import pack_core as pc  # noqa: E402
from bt_widgets import C, DarkCombo, dark_entry, dark_check  # noqa: E402

MODEL_LABELS = [("1分足OHLC", "1"), ("全ティック", "0"), ("始値のみ", "2"), ("実ティック", "4")]
TIPS = {
    "add": ".set を選んで足します（何個でも）。MT5 のテスターの「入力」タブで右クリック →「保存」したファイル",
    "remove": "選んだセットを外します",
    "ea": "EA が「不明」「同じ名前が複数」のときに、MQL5\\Experts の ex5 から選びます",
    "ea_apply": "上で選んだ EA を、一覧で選んだセットに入れます",
    "symbol": "銘柄（接尾辞のある銘柄は NAS100.raw のように接尾辞まで）",
    "tf": "チャートの足", "model": "ティックの作り方（ふつうは 1分足OHLC）",
    "deposit": "最初の証拠金（口座の通貨の金額。USD なら 3000、JPY なら 450000）",
    "currency": "口座通貨（USD・JPY など）", "leverage": "レバレッジ（100 など）",
    "periods": "期間の一覧。ON の期間ごとにジョブが1本ずつ増えます",
    "p_name": "期間の名前（英数字。ラベルに入ります。例 2025）", "p_from": "開始日 YYYY.MM.DD", "p_to": "終了日 YYYY.MM.DD",
    "p_add": "上の名前・From・To で期間を足します", "p_del": "選んだ期間を消します", "p_toggle": "選んだ期間の ON / OFF",
    "apply_sel": "いまの条件と期間を、一覧で選んだセットに付けます",
    "apply_all": "いまの条件と期間を、全部のセットに付けます",
    "preview": "作られるジョブの下見。ラベルはダブルクリックで直せます",
    "name": "パックの名前＝zip の名前＝結果フォルダの名前。英数字と _ - だけ（同じ名前があれば _b, _c）",
    "prefix": "ラベルの頭文字（A〜Z の1文字）。S/N にするとランナーの結果一覧でペア比較できます",
    "note": "README_ja.md の「メモ」に入ります",
    "local": "セットに秘密情報っぽい入力（ライセンスキーなど）があっても作ります。名前に _LOCAL が付きます。共有しないでください",
    "build": "パックを作ります（jobs.csv / sets / README_ja.md と zip）。先にチェックして、エラーがあれば作りません",
    "open": "前に作ったパックの builder.json を開いて、直して作り直します",
    "folder": "作ったパックのフォルダを開きます",
    "vary_param": "（後で使う機能）振る入力の名前",
    "vary_vals": "振る値。0.1,0.2,0.3 か 開始:終了:刻み（0.1:0.5:0.1）",
}


class PackBuilder(tk.Toplevel):
    def __init__(self, master, runner=None, packs_dir: Path | None = None):
        super().__init__(master)
        self.runner = runner
        self.mod = sys.modules[type(runner).__module__] if runner is not None else _bt_app_module()
        self.root_dir = Path(self.mod.ROOT)
        self.packs_dir = Path(packs_dir or self.root_dir / "packs")
        self.sessions_dir = Path(self.mod.SESS_DIR)
        self.cfg = runner.cfg if runner is not None else self.mod.read_ini(self.mod.CONFIG)
        self.title("パック作成 — " + self.mod.APP_NAME + " " + self.mod.APP_VERSION)
        self.configure(bg=C["bg"])
        if master is not None and master.winfo_ismapped():
            W.place_over(self, master, 1240, 780, 30, 30)
        else:
            self.geometry("1240x780")
        self.minsize(1100, 700)
        self.entries: list[pc.Entry] = []
        self.jobs: list[dict] = []
        self.last: pc.BuildResult | None = None
        self.tips: dict = {}
        self.ask_register = self._ask_register   # 試験で差し替える
        self._n = 0
        self._build()
        self.refresh_experts()
        self._load_presets()
        self.refresh()
        try:
            W.dark_titlebar(self)
        except Exception:
            pass

    # ------------------------------------------------------------------ 画面
    def _tip(self, w, key):
        t = TIPS.get(key, "")
        if t:
            W.tip(w, t)
            self.tips[key] = w
        return w

    def _lbl(self, parent, text, **kw):
        return tk.Label(parent, text=text, bg=C["panel"], fg=C["muted"], font=(W.FONTS["ui"], 9), **kw)

    def _head(self, parent, text):
        return tk.Label(parent, text=text, bg=C["panel"], fg=C["head"], font=(W.FONTS["ui_b"], 11))

    def _tree(self, parent, cols, heads, widths, height):
        f = tk.Frame(parent, bg=C["panel"])
        t = ttk.Treeview(f, columns=cols, show="headings", height=height, selectmode="extended")
        for c in cols:
            t.heading(c, text=heads[c], anchor="w")
            t.column(c, width=widths[c], anchor="w", stretch=(c == cols[-1]))
        ys = ttk.Scrollbar(f, orient="vertical", command=t.yview)
        t.configure(yscrollcommand=ys.set)
        t.grid(row=0, column=0, sticky="nsew")
        ys.grid(row=0, column=1, sticky="ns")
        f.rowconfigure(0, weight=1)
        f.columnconfigure(0, weight=1)
        for k, v in (("error", C["bad"]), ("warn", C["warn"]), ("ok", C["ok"]), ("info", C["muted"])):
            t.tag_configure(k, foreground=v)
        return f, t

    def _build(self):
        top = tk.Frame(self, bg=C["bg"])
        top.pack(fill="x", padx=16, pady=(12, 6))
        tk.Label(top, text="パック作成", bg=C["bg"], fg=C["head"], font=(W.FONTS["ui_b"], 15)).pack(side="left")
        tk.Label(top, text="  MT5 で保存した .set → 条件を付ける → パック（zip）を作る → ランナーで回す",
                 bg=C["bg"], fg=C["muted"], font=(W.FONTS["ui"], 9)).pack(side="left", pady=(6, 0))
        self._tip(ttk.Button(top, text="開く…（builder.json）", command=self.open_state), "open").pack(side="right")

        body = tk.Frame(self, bg=C["bg"])
        body.pack(fill="both", expand=True, padx=12, pady=(0, 10))
        body.columnconfigure(0, weight=10, uniform="b")
        body.columnconfigure(1, weight=13, uniform="b")
        body.rowconfigure(0, weight=1)
        left = tk.Frame(body, bg=C["panel"])
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        right = tk.Frame(body, bg=C["panel"])
        right.grid(row=0, column=1, sticky="nsew")

        # 1. セット
        self._head(left, "1. セット").pack(anchor="w", padx=12, pady=(10, 0))
        has_dnd = bool(getattr(self.mod, "HAS_DND", False))
        self.drop_label = self._lbl(left, ("ここ（この窓のどこでも）に .set をドロップ（複数可）" if has_dnd
                                           else "ドロップは使えません（pip install tkinterdnd2）→［追加…］で選んでください"))
        self.drop_label.pack(anchor="w", padx=12)
        sf, self.set_tree = self._tree(left, ("no", "file", "ea", "how", "y", "cond"),
                                       {"no": "#", "file": "ファイル", "ea": "EA", "how": "判定", "y": "最適化Y", "cond": "条件"},
                                       {"no": 28, "file": 150, "ea": 130, "how": 92, "y": 54, "cond": 150}, 6)
        sf.pack(fill="both", expand=True, padx=12, pady=4)
        self.set_empty = tk.Label(sf, text="まだセットがありません。\n\nMT5 のテスターの「入力」タブで右クリック →「保存」した .set を\n"
                                           + ("ここにドロップするか、" if has_dnd else "") + "［追加…］で選んでください",
                                  bg=C["row"], fg=C["muted"], font=(W.FONTS["ui"], 9), justify="center")
        b = tk.Frame(left, bg=C["panel"])
        b.pack(fill="x", padx=12)
        self._tip(ttk.Button(b, text="追加…", command=self.pick_files), "add").pack(side="left")
        self._tip(ttk.Button(b, text="外す", command=self.remove_selected), "remove").pack(side="left", padx=4)
        self._lbl(b, "EA").pack(side="left", padx=(12, 3))
        self.v_ea = tk.StringVar()
        self.cb_ea = DarkCombo(b, self.v_ea, width=22)
        self.cb_ea.pack(side="left")
        self._tip(self.cb_ea, "ea")
        self._tip(ttk.Button(b, text="選んだセットに入れる", command=self.apply_ea), "ea_apply").pack(side="left", padx=4)

        # 2. 条件
        self._head(left, "2. 条件（選んだセットに付ける）").pack(anchor="w", padx=12, pady=(12, 0))
        g = tk.Frame(left, bg=C["panel"])
        g.pack(fill="x", padx=12)
        self.v_sym = tk.StringVar(value=self.cfg.get("builder.Symbol") or self.cfg.get("ui.LastSymbol") or "XAUUSD")
        self.v_tf = tk.StringVar(value=self.cfg.get("builder.TF") or self.cfg.get("ui.LastTF") or "H1")
        self.v_model = tk.StringVar(value=_model_label(self.cfg.get("builder.Model") or self.cfg.get("tester.Model", "1")))
        self.v_dep = tk.StringVar(value=self.cfg.get("builder.Deposit") or self.cfg.get("tester.Deposit", "3000"))
        self.v_cur = tk.StringVar(value=self.cfg.get("builder.Currency") or self.cfg.get("tester.Currency", "USD"))
        self.v_lev = tk.StringVar(value=self.cfg.get("builder.Leverage") or self.cfg.get("tester.Leverage", "100"))
        groups = self.runner._symbol_groups() if self.runner is not None else list(core.SYMBOL_GROUPS_DEFAULT)
        specs = [("銘柄", "symbol", lambda f: W.SymbolCombo(f, self.v_sym, groups, width=10)),
                 ("足", "tf", lambda f: DarkCombo(f, self.v_tf, values=core.TF_LIST, width=6)),
                 ("モデル", "model", lambda f: DarkCombo(f, self.v_model, values=[x[0] for x in MODEL_LABELS], width=11)),
                 ("証拠金", "deposit", lambda f: dark_entry(f, self.v_dep, width=9)),
                 ("通貨", "currency", lambda f: dark_entry(f, self.v_cur, width=5)),
                 ("レバ", "leverage", lambda f: dark_entry(f, self.v_lev, width=5))]
        for i, (title, key, mk) in enumerate(specs):
            f = tk.Frame(g, bg=C["panel"])
            f.grid(row=0, column=i, sticky="ew", padx=3)
            g.columnconfigure(i, weight=1)
            self._lbl(f, title).pack(anchor="w")
            w = mk(f)
            w.pack(fill="x")
            self._tip(w, key)
        self._lbl(left, "期間（ON の期間ごとにジョブが増えます）").pack(anchor="w", padx=12, pady=(8, 0))
        pf, self.per_tree = self._tree(left, ("on", "name", "from", "to"),
                                       {"on": "ON", "name": "名前", "from": "From", "to": "To"},
                                       {"on": 34, "name": 90, "from": 90, "to": 90}, 4)
        pf.pack(fill="x", padx=12, pady=2)
        self._tip(self.per_tree, "periods")
        pr = tk.Frame(left, bg=C["panel"])
        pr.pack(fill="x", padx=12)
        self.v_pname, self.v_pfrom, self.v_pto = tk.StringVar(), tk.StringVar(), tk.StringVar()
        a, bb = core.preset_range("last1y")
        self.v_pfrom.set(a)
        self.v_pto.set(bb)
        for title, var, w, key in (("名前", self.v_pname, 8, "p_name"), ("From", self.v_pfrom, 10, "p_from"), ("To", self.v_pto, 10, "p_to")):
            self._lbl(pr, title).pack(side="left", padx=(0, 2))
            self._tip(dark_entry(pr, var, width=w), key).pack(side="left", padx=(0, 6))
        self._tip(ttk.Button(pr, text="期間を追加", command=self.add_period_from_form), "p_add").pack(side="left")
        pr2 = tk.Frame(left, bg=C["panel"])
        pr2.pack(fill="x", padx=12, pady=(2, 0))
        for text, kind in core.PRESETS:
            ttk.Button(pr2, text=text, command=lambda k=kind: self.preset_to_form(k)).pack(side="left", padx=(0, 4))
        pr3 = tk.Frame(left, bg=C["panel"])
        pr3.pack(fill="x", padx=12, pady=(2, 0))
        self._lbl(pr3, "一覧で選んだ期間を").pack(side="left")
        self._tip(ttk.Button(pr3, text="ON / OFF 切替", command=self.toggle_period), "p_toggle").pack(side="left", padx=4)
        self._tip(ttk.Button(pr3, text="消す", command=self.del_period), "p_del").pack(side="left")
        self.periods: list[pc.Period] = []
        ab = tk.Frame(left, bg=C["panel"])
        ab.pack(fill="x", padx=12, pady=(10, 4))
        self._tip(ttk.Button(ab, text="選んだセットに付ける", style="Accent.TButton", command=lambda: self.apply_cond(False)), "apply_sel").pack(side="left")
        self._tip(ttk.Button(ab, text="全部のセットに付ける", command=lambda: self.apply_cond(True)), "apply_all").pack(side="left", padx=6)
        # 振る（P4）
        vr = tk.Frame(left, bg=C["panel"])
        vr.pack(fill="x", padx=12, pady=(4, 2))
        self._lbl(vr, "入力を振る（任意）").pack(side="left")
        self.v_vparam, self.v_vvals = tk.StringVar(), tk.StringVar()
        self.cb_vparam = DarkCombo(vr, self.v_vparam, width=16, state="normal")
        self.cb_vparam.pack(side="left", padx=4)
        self._tip(self.cb_vparam, "vary_param")
        self._lbl(vr, "値").pack(side="left", padx=(4, 0))
        self._tip(dark_entry(vr, self.v_vvals, width=16), "vary_vals").pack(side="left", padx=4)
        vr2 = tk.Frame(left, bg=C["panel"])
        vr2.pack(fill="x", padx=12, pady=(0, 10))
        ttk.Button(vr2, text="選んだセットに振る", command=self.apply_variation).pack(side="left")
        ttk.Button(vr2, text="振るのをやめる", command=lambda: self.apply_variation(clear=True)).pack(side="left", padx=4)

        # ③ 下見
        self._head(right, "3. ジョブの下見").pack(anchor="w", padx=12, pady=(10, 0))
        self.prev_info = self._lbl(right, "")
        self.prev_info.pack(anchor="w", padx=12)
        vf, self.prev = self._tree(right, ("label", "ea", "set", "sym", "tf", "per", "dep", "cur", "lev", "chk"),
                                   {"label": "ラベル（ダブルクリックで直す）", "ea": "EA", "set": "元のセット", "sym": "銘柄", "tf": "足",
                                    "per": "期間", "dep": "証拠金", "cur": "通貨", "lev": "レバ", "chk": "チェック"},
                                   {"label": 210, "ea": 110, "set": 110, "sym": 74, "tf": 34, "per": 150, "dep": 62,
                                    "cur": 40, "lev": 38, "chk": 90}, 12)
        vf.pack(fill="both", expand=True, padx=12, pady=4)
        self._tip(self.prev, "preview")
        self.prev.bind("<Double-1>", self._edit_label)

        # ④ 作成
        self._head(right, "4. パックを作る").pack(anchor="w", padx=12, pady=(8, 0))
        nr = tk.Frame(right, bg=C["panel"])
        nr.pack(fill="x", padx=12)
        self.v_name = tk.StringVar()
        self.v_prefix = tk.StringVar(value=(self.cfg.get("builder.Prefix") or "A")[:1])
        self.v_note = tk.StringVar()
        self.v_local = tk.BooleanVar(value=False)
        self._lbl(nr, "パック名").pack(side="left")
        self._tip(dark_entry(nr, self.v_name, width=30), "name").pack(side="left", padx=4)
        self._lbl(nr, "頭文字").pack(side="left", padx=(8, 2))
        self._tip(dark_entry(nr, self.v_prefix, width=3), "prefix").pack(side="left")
        self._lbl(nr, "メモ").pack(side="left", padx=(8, 2))
        self._tip(dark_entry(nr, self.v_note, width=22), "note").pack(side="left", fill="x", expand=True)
        nr2 = tk.Frame(right, bg=C["panel"])
        nr2.pack(fill="x", padx=12, pady=(4, 0))
        self._tip(dark_check(nr2, "このPCだけで回す（_LOCAL・共有しない）", self.v_local), "local").pack(side="left")
        self.btn_folder = ttk.Button(nr2, text="フォルダを開く", command=self.open_folder, state="disabled")
        self.btn_folder.pack(side="right")
        self._tip(self.btn_folder, "folder")
        self.btn_build = ttk.Button(nr2, text="作成", style="Accent.TButton", command=self.build)
        self.btn_build.pack(side="right", padx=6)
        self._tip(self.btn_build, "build")
        self.v_prefix.trace_add("write", lambda *_: self.refresh_preview())
        self.result = tk.Text(right, height=7, bg=C["row"], fg=C["text"], relief="flat", wrap="word",
                              font=(W.FONTS["ui"], 9), padx=8, pady=6)
        self.result.pack(fill="x", padx=12, pady=(6, 10))
        for k, v in (("error", C["bad"]), ("warn", C["warn"]), ("ok", C["ok"]), ("info", C["muted"])):
            self.result.tag_configure(k, foreground=v)
        self._say([("info", "セットを入れて、条件と期間を付けてから［作成］を押してください。")])

        if has_dnd:
            for w in (self, self.set_tree, self.set_empty, self.drop_label, left, right):
                try:
                    w.drop_target_register(self.mod.DND_FILES)
                    w.dnd_bind("<<Drop>>", self._on_drop)
                except Exception:
                    pass

    # ------------------------------------------------------------------ セット
    def refresh_experts(self):
        if self.runner is not None:
            self.experts = list(getattr(self.runner, "_all_eas", []) or self.mod.scan_experts(self.runner.data_folder()))
            self.data_folder = self.runner.data_folder()
        else:
            d = self.cfg.get("paths.DataFolder", "")
            self.data_folder = Path(d) if d else None
            self.experts = self.mod.scan_experts(self.data_folder) if self.data_folder else []
        # v2.11: 名前を先に、フォルダは後ろに短く（長いパスで名前が見えなくならないように）。選んだら本当の相対名に戻す
        exps = sorted(self.experts, key=lambda x: (x.replace("\\", "/").split("/")[-1].lower(), x.lower()))
        self._ea_disp = {self.mod.list_label(x, ""): x for x in exps}
        self.cb_ea["values"] = list(self._ea_disp)

    def _on_drop(self, event):
        try:
            files = self.tk.splitlist(event.data)
        except Exception:
            files = [event.data]
        self.add_files([Path(f) for f in files])
        return "copy"

    def pick_files(self):
        ps = filedialog.askopenfilenames(parent=self, title="MT5 で保存した .set を選ぶ（複数可）",
                                         filetypes=[("Set", "*.set"), ("All", "*.*")])
        if ps:
            self.add_files([Path(p) for p in ps])

    def add_files(self, paths) -> list[pc.Entry]:
        added, msgs = [], []
        shas = {e.set.sha for e in self.entries}
        for p in paths:
            p = Path(p)
            if p.is_dir():
                self.add_files(sorted(p.glob("*.set")))
                continue
            if p.suffix.lower() != ".set":
                msgs.append(("warn", f"{p.name}: .set ではないので外しました"))
                continue
            try:
                sf = pc.read_set_file(p)
            except OSError as e:
                msgs.append(("error", f"{p.name}: 読めません（{e}）"))
                continue
            if sf.sha in shas:
                msgs.append(("info", f"{p.name}: 同じ中身のセットはもう登録してあります（1つにまとめました）"))
                continue
            if any(e.set.name == sf.name for e in self.entries):
                msgs.append(("info", f"{p.name}: 同じファイル名で中身の違うセットがあります（両方使います）"))
            self._n += 1
            e = pc.new_entry(sf, self.experts, self._n)
            shas.add(sf.sha)
            self.entries.append(e)
            added.append(e)
            add, rem = pc.compare_inputs(sf, pc.profile_inputs(self.data_folder, e.expert or ""))
            if add or rem:
                msgs.append(("warn", f"{p.name}: 端末の最後の入力と名前が違います（増えた {len(add)}・無い {len(rem)}）。EA の版が違うかも"))
        if added and not self.v_name.get().strip():
            self.v_name.set(pc.default_pack_name([e.expert or "" for e in self.entries]))
        self.refresh()
        if msgs:
            self._say(msgs)
        return added

    def selected_entries(self) -> list[pc.Entry]:
        ids = set(self.set_tree.selection())
        return [e for e in self.entries if e.id in ids]

    def remove_selected(self):
        ids = set(self.set_tree.selection())
        self.entries = [e for e in self.entries if e.id not in ids]
        self.refresh()

    def apply_ea(self):
        v = self.v_ea.get().strip()
        v = getattr(self, "_ea_disp", {}).get(self.v_ea.get(), v)
        if not v:
            return
        for e in self.selected_entries():
            e.expert = pc.expert_value(v, self.experts) if v in self.experts else v
            e.how = "manual"
        self.refresh()

    # ------------------------------------------------------------------ 期間・条件
    def _load_presets(self):
        ps = pc.parse_periods(self.cfg.get("builder.Periods", ""))
        if not ps:
            a, b = core.preset_range("last1y")
            ps = [pc.Period("Y1", a, b)]
        self.periods = ps
        self.refresh_periods()

    def preset_to_form(self, kind):
        a, b = core.preset_range(kind)
        self.v_pfrom.set(a)
        self.v_pto.set(b)
        self.v_pname.set({"since2018": "Since2018", "last1y": "Y1", "thisyear": a[:4]}.get(kind, ""))

    def add_period_from_form(self):
        return self.add_period(self.v_pname.get(), self.v_pfrom.get(), self.v_pto.get())

    def add_period(self, name, frm, to) -> bool:
        a, b = core.parse_date(frm), core.parse_date(to)
        if not a or not b or a > b:
            self._say([("error", "期間は From ≦ To で、YYYY.MM.DD の形にしてください（例 2025.01.01）")])
            return False
        nm = pc.safe_ascii(name) or pc.period_tag("", core.fmt_date(a), core.fmt_date(b))
        if any(p.name == nm for p in self.periods):
            self._say([("error", f"同じ名前の期間「{nm}」があります。名前を変えてください")])
            return False
        self.periods.append(pc.Period(nm, core.fmt_date(a), core.fmt_date(b)))
        self.refresh_periods()
        return True

    def _sel_periods(self):
        return [int(i) for i in self.per_tree.selection()]

    def del_period(self):
        s = set(self._sel_periods())
        self.periods = [p for i, p in enumerate(self.periods) if i not in s]
        self.refresh_periods()

    def toggle_period(self):
        for i in self._sel_periods():
            self.periods[i].on = not self.periods[i].on
        self.refresh_periods()

    def refresh_periods(self):
        self.per_tree.delete(*self.per_tree.get_children())
        for i, p in enumerate(self.periods):
            self.per_tree.insert("", "end", iid=str(i), values=("ON" if p.on else "OFF", p.name, p.frm, p.to))

    def form_cond(self) -> pc.Cond:
        return pc.Cond(symbol=self.v_sym.get().strip(), tf=self.v_tf.get().strip().upper(),
                       model=_model_code(self.v_model.get()), deposit=self.v_dep.get().strip(),
                       currency=(core.norm_currency(self.v_cur.get()) or self.v_cur.get().strip()),
                       leverage=(core.norm_leverage(self.v_lev.get()) or self.v_lev.get().strip()))

    def apply_cond(self, to_all: bool):
        targets = self.entries if to_all else self.selected_entries()
        if not targets:
            self._say([("error", "条件を付けるセットを、1. の一覧でクリックして選んでください（または［全部のセットに付ける］）")])
            return 0
        if not any(p.on for p in self.periods):
            self._say([("error", "ON の期間がありません。期間を足すか、［ON / OFF 切替］で ON にしてください")])
            return 0
        c = self.form_cond()
        for e in targets:
            e.cond = pc.Cond(**vars(c))
            e.periods = [pc.Period(p.name, p.frm, p.to, p.on) for p in self.periods]
        self._save_presets()
        self.refresh()
        self._say([("ok", f"{len(targets)} 個のセットに条件を付けました（{c.symbol} {c.tf}・期間 {sum(p.on for p in self.periods)}）")])
        return len(targets)

    def apply_variation(self, clear=False):
        targets = self.selected_entries()
        if not targets:
            self._say([("error", "振るセットを、1. の一覧でクリックして選んでください")])
            return 0
        if clear:
            for e in targets:
                e.variation = None
            self.refresh()
            self._say([("ok", f"{len(targets)} 個のセットで、振るのをやめました")])
            return len(targets)
        name, vals = self.v_vparam.get().strip(), pc.parse_values(self.v_vvals.get())
        if not name or not vals:
            self._say([("error", "振る入力の名前と値（例 0.1,0.2,0.3 か 0.1:0.3:0.1）を入れてください")])
            return 0
        miss = [e.set.name for e in targets if name not in e.set.inputs()]
        if miss:
            self._say([("error", f"{name} という入力がないセットがあります: {', '.join(miss[:4])}")])
            return 0
        for e in targets:
            e.variation = pc.Variation(name, vals)
        self.refresh()
        self._say([("ok", f"{len(targets)} 個のセットで {name} を {len(vals)} 通りに振ります")])
        return len(targets)

    def _save_presets(self):
        c = self.form_cond()
        self.cfg.update({"builder.Prefix": (self.v_prefix.get() or "A")[:1], "builder.Periods": pc.dump_periods(self.periods),
                         "builder.Symbol": c.symbol, "builder.TF": c.tf, "builder.Model": c.model,
                         "builder.Deposit": c.deposit, "builder.Currency": c.currency, "builder.Leverage": c.leverage})
        try:
            if self.runner is not None:
                self.runner.save_config()
            elif self.mod.CONFIG.exists():
                self.mod.write_ini_file(self.mod.CONFIG, self.cfg)
        except Exception:
            pass

    # ------------------------------------------------------------------ 下見
    def refresh(self):
        keep = set(self.set_tree.selection())   # 選んでいたセットは作り直したあとも選んだまま
        self.set_tree.delete(*self.set_tree.get_children())
        for i, e in enumerate(self.entries, start=1):
            _, ys, _ = e.set.normalized()
            cond = (f"{e.cond.symbol} {e.cond.tf} ×{sum(p.on for p in e.periods)}" if e.cond else "まだ")
            if e.variation and e.variation.param:
                cond += f" 振る {e.variation.param}×{len(e.variation.values)}"
            lvl = "error" if not e.expert or not e.cond else ("warn" if ys or e.how in ("header_missing", "name") else "ok")
            self.set_tree.insert("", "end", iid=e.id, tags=(lvl,),
                                 values=(i, e.set.name, e.expert or "（選んでください）", pc.Detect(e.expert, e.how).label,
                                         len(ys), cond))
        still = [i for i in keep if self.set_tree.exists(i)]
        if still:
            self.set_tree.selection_set(still)
        if self.entries:
            self.set_empty.place_forget()
            names = set()
            for e in self.entries:
                names.update(e.set.inputs().keys())
            self.cb_vparam["values"] = sorted(names, key=str.lower)
        else:
            self.set_empty.place(relx=0.5, rely=0.5, anchor="center")
        self.refresh_preview()

    def refresh_preview(self):
        prefix = (self.v_prefix.get() or "A").strip()[:1].upper()
        self.jobs = pc.expand_jobs(self.entries, prefix if pc.PREFIX_RE.match(prefix) else "A")
        issues = {e.id: pc.entry_issues(e, self.v_local.get()) for e in self.entries}
        by_id = {e.id: e for e in self.entries}
        self.prev.delete(*self.prev.get_children())
        for k, j in enumerate(self.jobs):
            its = issues.get(j["_entry"], [])
            lvl = "error" if any(l == "error" for l, _ in its) else ("warn" if any(l == "warn" for l, _ in its) else "ok")
            self.prev.insert("", "end", iid=str(k), tags=(lvl,), values=(
                j["label"], j["expert"], by_id[j["_entry"]].set.name, j["symbol"], j["tf"],
                f"{j['_period']} {j['from']}〜{j['to']}", j["deposit"], j["currency"], j["leverage"],
                {"error": "エラー", "warn": "注意", "ok": "OK"}[lvl]))
        n_no = sum(1 for e in self.entries if not e.cond)
        self.prev_info.configure(text=f"ジョブ {len(self.jobs)} 本" + (f"・条件がまだのセット {n_no} 個" if n_no else ""))

    def rename_job(self, k: int, new_label: str) -> bool:
        lab = pc.safe_label(new_label)
        if not lab:
            return False
        if any(j["label"] == lab for i, j in enumerate(self.jobs) if i != k):
            self._say([("error", f"ラベル「{lab}」はもう使っています")])
            return False
        j = self.jobs[k]
        e = next(e for e in self.entries if e.id == j["_entry"])
        e.labels[j["_key"]] = lab
        self.refresh_preview()
        return True

    def _edit_label(self, event=None):
        s = self.prev.selection()
        if not s:
            return
        k = int(s[0])
        win = tk.Toplevel(self)
        win.title("ラベルを直す")
        win.configure(bg=C["panel"])
        win.transient(self)
        v = tk.StringVar(value=self.jobs[k]["label"])
        self._lbl(win, "英数字と _ だけ・40文字まで（結果ファイルの名前になります）").pack(padx=14, pady=(12, 4), anchor="w")
        e = dark_entry(win, v, width=44)
        e.pack(padx=14)
        e.focus_set()

        def ok(_=None):
            if self.rename_job(k, v.get()):
                win.destroy()

        win.bind("<Return>", ok)
        ttk.Button(win, text="OK", style="Accent.TButton", command=ok).pack(pady=10)

    # ------------------------------------------------------------------ 作成・登録
    def _say(self, items):
        self.result.configure(state="normal")
        self.result.delete("1.0", "end")
        for lvl, msg in items:
            mark = {"error": "エラー  ", "warn": "注意    ", "ok": "OK      ", "info": "        "}[lvl]
            self.result.insert("end", mark + msg + "\n", lvl)
        self.result.configure(state="disabled")
        self.messages = list(items)

    def build(self) -> pc.BuildResult:
        name = self.v_name.get().strip() or pc.default_pack_name([e.expert or "" for e in self.entries])
        if not name.isascii() or pc.safe_pack_name(name) != name:
            self._say([("info", f"パック名を「{pc.safe_pack_name(name)}」にします（英数字と _ - だけ）")])
        prefix = (self.v_prefix.get() or "A").strip()[:1].upper()
        self._save_presets()
        r = pc.build_pack(self.packs_dir, name, self.entries, prefix, self.v_note.get(), self.v_local.get(),
                          taken_dirs=[self.sessions_dir])
        self.last = r
        items = [("error", e) for e in r.errors] + [("warn", w) for w in r.warns] + [("info", i) for i in r.infos]
        if r.ok:
            items.insert(0, ("ok", f"作りました: {r.zip}（{len(r.jobs)} 本）  エラー 0・注意 {len(r.warns)}"))
            self.v_name.set(r.name)
            self.btn_folder.configure(state="normal")
        else:
            items.insert(0, ("error", f"作れませんでした（エラー {len(r.errors)}）。直してからもう一度［作成］を押してください"))
        self._say(items)
        if r.ok:
            self.after(50, self._after_build)
        return r

    def _after_build(self):
        r = self.last
        if not r or not r.ok:
            return
        if self.runner is None:
            messagebox.showinfo("パック作成", f"作りました。\n{r.zip}\n\nランナー（起動.bat）で、この zip を取り込むかドロップしてください。", parent=self)
            return
        v = self.ask_register(r)
        if v in ("run", "register"):
            ok = self.runner.load_pack(r.zip, r.name, autorun=(v == "run"))
            if ok:
                self._say(self.messages + [("ok", "ランナーに登録しました" + ("。BT を始めます" if v == "run" else ""))])

    def _ask_register(self, r) -> str | None:
        return W.choice_dialog(self, "パック作成",
                               f"パック「{r.name}」を作りました（{len(r.jobs)} 本）。\n\nランナーに登録して BT しますか？\n"
                               f"結果は Reports\\Sessions\\{r.name}\\ に出ます。",
                               [("run", "登録して開始", True), ("register", "登録だけ", False), (None, "あとで", False)],
                               default="run")

    def open_folder(self):
        if self.last and self.last.folder:
            p = self.last.folder
            if self.runner is not None:
                self.runner._open_path(p)
            else:
                import os
                import subprocess
                (os.startfile(p) if os.name == "nt" else subprocess.run(["xdg-open", str(p)]))  # type: ignore

    def open_state(self, path: Path | None = None):
        if path is None:
            p = filedialog.askopenfilename(parent=self, title="builder.json を開く", initialdir=str(self.packs_dir),
                                           filetypes=[("builder.json", "builder.json"), ("JSON", "*.json")])
            if not p:
                return
            path = Path(p)
        d = pc.load_state(path)
        self.entries = d["entries"]
        self._n = len(self.entries) + 1
        self.v_prefix.set(d.get("prefix", "A"))
        self.v_note.set(d.get("note", ""))
        self.v_local.set(bool(d.get("local")))
        nm = d.get("name", "")
        if nm.endswith("_LOCAL"):
            nm = nm[:-6]
        self.v_name.set(nm)
        if self.entries and self.entries[0].periods:
            self.periods = [pc.Period(p.name, p.frm, p.to, p.on) for p in self.entries[0].periods]
            self.refresh_periods()
        self.refresh()
        self._say([("info", f"開きました: {path}（作り直すと新しい名前になります。前のパックは上書きしません）")])


def _model_code(s: str) -> str:
    t = (s or "").strip()
    for label, code in MODEL_LABELS:
        if t in (label, code):
            return code
    return t[:1] if t[:1].isdigit() else "1"


def _model_label(s: str) -> str:
    c = _model_code(s)
    return next((lab for lab, code in MODEL_LABELS if code == c), "1分足OHLC")


def _bt_app_module():
    import importlib
    return sys.modules.get("BT_App") or importlib.import_module("BT_App")


def main():
    mod = _bt_app_module()
    W.apply_theme(mod.read_ini(mod.CONFIG).get("ui.Theme", "norn"))
    root = (mod.TkinterDnD.Tk() if mod.HAS_DND else tk.Tk())
    W.pick_fonts(root)
    root.withdraw()
    st = ttk.Style(root)
    try:
        st.theme_use("clam")
    except tk.TclError:
        pass
    st.configure("TButton", background=C["card"], foreground=C["text"], padding=(10, 5), borderwidth=0)
    st.configure("Accent.TButton", background=C["accent"], foreground=C["accent_fg"], padding=(14, 6))
    st.configure("Treeview", background=C["row"], foreground=C["text"], fieldbackground=C["row"], rowheight=24)
    st.configure("Treeview.Heading", background=C["card"], foreground=C["muted"])
    w = PackBuilder(root)
    w.protocol("WM_DELETE_WINDOW", root.destroy)
    root.mainloop()


if __name__ == "__main__":
    main()
