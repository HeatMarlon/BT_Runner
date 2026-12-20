# -*- coding: utf-8 -*-
"""BT_Runner（BTR）の中身（tkinter に依存しない部分）。

セッションフォルダ、summary.csv、再開用の状態ファイル、事前チェック、
日付プリセット、銘柄候補、残り時間の目安、S## / N## のペア比較。
標準ライブラリだけで動く。
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import shutil
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

APP_NAME = "BT_Runner"
APP_NAME_SHORT = "BTR"

JOB_FIELDS = ["enabled", "label", "expert", "set", "symbol", "tf", "from", "to", "model", "deposit",
              "currency", "leverage"]
# v2.02: currency / leverage は任意の列（空なら画面・config.ini の値）。古い10列の jobs.csv もそのまま読める。
JOB_FIELDS_V1 = JOB_FIELDS[:10]
JOB_OPTIONAL = ("currency", "leverage")
PACKS_SUBDIR = "packs"  # v2.10: sets/packs/<パック名>/ （パック作成で登録したセット）
EA_INDEX_NAME = "_ea_index.json"  # v2.13: sets/packs/<パック名>/ に置く「セット → EA」の控え
TF_LIST = ["M1", "M5", "M15", "M30", "H1", "H4", "D1"]

# ------------------------------------------------------------------ 状態
ST_WAIT = "wait"
ST_RUN = "run"
ST_DONE = "done"
ST_WARN = "warn"
ST_ERROR = "error"
ST_SKIP = "skip"
ST_STOPPED = "stopped"   # 強制停止などで中断（再開の対象）

STATE_LABEL = {
    ST_WAIT: "待ち", ST_RUN: "実行中", ST_DONE: "完了", ST_WARN: "完了(注意)",
    ST_ERROR: "エラー", ST_SKIP: "スキップ", ST_STOPPED: "中断",
}
UNFINISHED = (ST_WAIT, ST_RUN, ST_STOPPED)

# ------------------------------------------------------------------ エラー
ERR = {
    "EA_EMPTY": "EA名が空です",
    "EA_NOT_FOUND": "MQL5\\Experts の下に {name}.ex5 がありません",
    "EA_DUP": "同じ名前のEAが複数あります: {paths}（どちらかを消すか、EA列をフォルダ付きにしてください）",
    "SET_EMPTY": "セットが空です",
    "SET_NOT_FOUND": "セットがありません: {name}",
    "SET_DUP": "同じ名前のセットがサブフォルダに複数あります: {paths}（set列をフォルダ付きにしてください）",
    "LABEL_EMPTY": "ラベルが空です",
    "LABEL_BAD": "ラベルにファイル名に使えない文字があります: {chars}",
    "LABEL_STYLE": "ラベルは英数字と _ だけを推奨します（このままでも動きます）",
    "LABEL_DUP": "同じラベルが {n} 行あります（結果ファイルが上書きされます）",
    "NON_ASCII_EA": "EA名に英数字以外が入っています。ini を UTF-16 で書きます（MT5 で読めるかは未確認）",
    "DATE_BAD": "日付の書き方が違います: {value}（YYYY.MM.DD）",
    "DATE_ORDER": "From が To より後になっています",
    "TF_BAD": "足の指定が違います: {value}",
    "MODEL_BAD": "モデルの指定が違います: {value}（0/1/2/3/4）",
    "DEPOSIT_BAD": "証拠金が数字ではありません: {value}",
    "CURRENCY_BAD": "通貨の指定が違います: {value}（USD / JPY のような英字3文字。空なら画面の値）",
    "LEVERAGE_BAD": "レバレッジの指定が違います: {value}（100 や 1:100 のような正の整数。空なら画面の値）",
    "SYMBOL_EMPTY": "銘柄が空です",
    "SYMBOL_NO_HISTORY": "この端末に {sym} の履歴フォルダが見つかりません（名前違い・未ダウンロードかも）",
    "TERM_LAUNCH": "MT5 を起動できませんでした: {detail}",
    "REPORT_MISSING": "レポートが作られませんでした（テスターが失敗したかも）。ini: {ini}",
    "REPORT_STALE": "前回の古いレポートしかありません（今回のテストは失敗）。{path}",
    "DEALS_FAIL": "約定CSVを作れませんでした。htm は残っています",
    "PARSE_FAIL": "レポートの集計に失敗しました: {detail}",
    "MT5_RUNNING": "同じ MT5 が起動中です。\n{path}\nこの terminal64.exe を閉じてから実行してください（別フォルダの MT5 はそのままで大丈夫です）",
    "MT5_RUNNING_UNKNOWN": "MT5 が起動中です。どの terminal64.exe か確認できなかったので、全部閉じてから実行してください",
    "FORCE_KILLED": "強制停止しました（このジョブは未完了扱い）",
}


# v2.10: 「どうすればいいか」の一言。エラーのコードと最初の文は v2.02 のまま、うしろに「 → 」で足す
HOWTO = {
    "EA_EMPTY": "左の EA 一覧から選んで「選択を更新」",
    "EA_NOT_FOUND": "ex5 を <データフォルダ>\\MQL5\\Experts に置いて、EA 一覧の「読み直す」。データフォルダが合っているかも確かめる",
    "EA_DUP": "要らないほうの ex5 を消すか、EA 欄を「フォルダ\\名前」にする",
    "SET_EMPTY": "左のセット一覧から選んで「選択を更新」",
    "SET_NOT_FOUND": "セットを［取り込む］で入れるか、セットフォルダが合っているか確かめる",
    "SET_DUP": "セット欄を「フォルダ/名前.set」にする",
    "LABEL_EMPTY": "ラベル欄に英数字と _ で名前を入れる（例 A01_Gold）",
    "LABEL_BAD": "ラベルから \\ / : * ? \" < > | を消す",
    "LABEL_DUP": "どちらかのラベルを変える（例 _2 を付ける）",
    "DATE_BAD": "2024.06.30 の形で入れるか、横のカレンダーで選ぶ",
    "DATE_ORDER": "From を To より前にする",
    "TF_BAD": "足は M1 M5 M15 M30 H1 H4 D1 のどれか",
    "MODEL_BAD": "モデルを一覧から選び直す",
    "DEPOSIT_BAD": "証拠金は 3000 のような数字だけ",
    "CURRENCY_BAD": "USD や JPY と入れるか、空にして全ジョブ共通の値を使う",
    "LEVERAGE_BAD": "100 のような数字を入れるか、空にして全ジョブ共通の値を使う",
    "SYMBOL_EMPTY": "銘柄を一覧から選ぶ",
    "SYMBOL_NO_HISTORY": "MT5 でその銘柄のチャートを一度開いて履歴を入れるか、名前（.raw など）を確かめる",
    "TERM_LAUNCH": "terminal64.exe の場所を確かめる（「最初の設定」で選び直せます）",
    "REPORT_MISSING": "MT5 の「操作ログ」とテスターのログを見る。EA・銘柄・期間が正しいか確かめる",
    "REPORT_STALE": "MT5 を全部閉じてから、この1本だけもう一度回す",
    "DEALS_FAIL": "htm の約定テーブルを確認する。htm は使えます",
    "MT5_RUNNING": "タスクバーとタスクマネージャーで、このパスの terminal64.exe を閉じる",
    "MT5_RUNNING_UNKNOWN": "タスクバーとタスクマネージャーで terminal64.exe をすべて閉じる（場所を確認できなかったため）",
}


def err(code: str, **kw) -> str:
    t = ERR.get(code, code)
    try:
        t = t.format(**kw)
    except (KeyError, IndexError):
        pass
    h = HOWTO.get(code)
    return f"{t} → {h}" if h else t


def err_plain(code: str, **kw) -> str:
    """v2.02 と同じ文（直し方なし）。"""
    t = ERR.get(code, code)
    try:
        return t.format(**kw)
    except (KeyError, IndexError):
        return t


# ------------------------------------------------------------------ 名前
BAD_FILE_CHARS = set('\\/:*?"<>|')
SAFE_LABEL_RE = re.compile(r"^[A-Za-z0-9_]+$")
SAFE_DIR_RE = re.compile(r"[^A-Za-z0-9_\-\u3040-\u30ff\u3400-\u9fff]")


def is_ascii(s: str) -> bool:
    try:
        (s or "").encode("ascii")
        return True
    except UnicodeEncodeError:
        return False


def ascii_alias(label: str, idx: int | None = None) -> str:
    """MT5 の ini とレポート名に使う ASCII 名。英数字と _ だけのラベルはそのまま。"""
    if SAFE_LABEL_RE.match(label or ""):
        return label
    base = re.sub(r"[^A-Za-z0-9_]", "", label or "")[:24] or "job"
    h = hashlib.sha1((label or "").encode("utf-8")).hexdigest()[:8]
    return f"{base}_{h}"


def safe_dir_name(name: str) -> str:
    s = SAFE_DIR_RE.sub("_", (name or "").strip()).strip("._ ")
    return (s or "session")[:60]


def unique_dir(parent: Path, name: str, mode: str = "number", now: datetime | None = None) -> Path:
    """parent/name が無ければそれ。あれば number: _2,_3… / timestamp: _YYYYMMDD_HHMM。"""
    p = parent / name
    if not p.exists():
        return p
    if mode == "timestamp":
        stamp = (now or datetime.now()).strftime("%Y%m%d_%H%M")
        p = parent / f"{name}_{stamp}"
        k = 2
        while p.exists():
            p = parent / f"{name}_{stamp}_{k}"
            k += 1
        return p
    k = 2
    while (parent / f"{name}_{k}").exists():
        k += 1
    return parent / f"{name}_{k}"


# ------------------------------------------------------------------ jobs.csv
def parse_jobs_text(text: str) -> list[dict]:
    rows = list(csv.DictReader(io.StringIO(text)))
    out = []
    for r in rows:
        d = {k: (r.get(k) or "").strip() for k in JOB_FIELDS}
        if not d["label"]:
            continue
        if d["enabled"] not in ("0", "1"):
            d["enabled"] = "1"
        out.append(d)
    return out


def jobs_fields_for(rows: list[dict]) -> list[str]:
    """書き出す列。currency / leverage がどの行でも空なら、今までどおり10列（v2.01 と同じファイル）。"""
    if any((r.get(k) or "").strip() for r in rows for k in JOB_OPTIONAL):
        return list(JOB_FIELDS)
    return list(JOB_FIELDS_V1)


def jobs_to_csv_text(rows: list[dict]) -> str:
    fields = jobs_fields_for(rows)
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=fields, lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow({k: r.get(k, "") for k in fields})
    return buf.getvalue()


def job_key(j: dict) -> str:
    """再開時の「中身が変わったか」判定用。currency / leverage は入っているときだけ足す（v2.01 の記録と同じ値になる）。"""
    key = "|".join((j.get(k) or "") for k in JOB_FIELDS_V1[1:])
    extra = [f"{k}={(j.get(k) or '').strip()}" for k in JOB_OPTIONAL if (j.get(k) or "").strip()]
    return key + ("|" + "|".join(extra) if extra else "")


# ------------------------------------------------------------------ 通貨・レバレッジ（ジョブごと）
CURRENCY_RE = re.compile(r"^[A-Za-z]{3}$")
LEVERAGE_RE = re.compile(r"^(?:1\s*:\s*)?(\d+)$")


def norm_currency(v) -> str | None:
    """'' → ''（画面の値を使う） / 'jpy' → 'JPY' / 英字3文字以外 → None（エラー）。"""
    s = (v or "").strip()
    if not s:
        return ""
    return s.upper() if CURRENCY_RE.match(s) else None


def norm_leverage(v) -> str | None:
    """'' → '' / '100' → '100' / '1:100' → '100' / 0・小数・文字 → None（エラー）。"""
    s = (v or "").strip()
    if not s:
        return ""
    m = LEVERAGE_RE.match(s)
    if not m or int(m.group(1)) <= 0:
        return None
    return str(int(m.group(1)))


def effective_currency(j: dict, default: str) -> str:
    """ジョブの currency（正規化）。空なら default（画面・config の値をそのまま）。不正値はそのまま返す（事前チェックで止める）。"""
    raw = (j.get("currency") or "").strip()
    if not raw:
        return default
    n = norm_currency(raw)
    return n if n else raw


def effective_leverage(j: dict, default: str) -> str:
    raw = (j.get("leverage") or "").strip()
    if not raw:
        return default
    n = norm_leverage(raw)
    return n if n else raw


def jobs_hash(rows: list[dict]) -> str:
    return hashlib.sha1("\n".join(job_key(j) for j in rows).encode("utf-8")).hexdigest()[:12]


# ------------------------------------------------------------------ 日付
def parse_date(s: str) -> date | None:
    s = (s or "").strip()
    for fmt in ("%Y.%m.%d", "%Y-%m-%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    return None


def fmt_date(d: date) -> str:
    return d.strftime("%Y.%m.%d")


def preset_range(kind: str, today: date | None = None) -> tuple[str, str]:
    """2018〜直近 / 直近1年 / 今年。終わりはどれも「昨日」。"""
    t = today or date.today()
    end = t - timedelta(days=1)
    if kind == "since2018":
        start = date(2018, 1, 1)
    elif kind == "last1y":
        try:
            start = end.replace(year=end.year - 1) + timedelta(days=1)
        except ValueError:  # 2/29
            start = end.replace(year=end.year - 1, day=28) + timedelta(days=1)
    elif kind == "thisyear":
        start = date(t.year, 1, 1)
        if start > end:  # 1/1 当日
            start = date(t.year - 1, 1, 1)
    else:
        raise ValueError(kind)
    return fmt_date(start), fmt_date(end)


PRESETS = [("2018〜直近", "since2018"), ("直近1年", "last1y"), ("今年", "thisyear")]


def span_days(j: dict) -> int:
    a, b = parse_date(j.get("from", "")), parse_date(j.get("to", ""))
    if not a or not b:
        return 365
    return max(1, (b - a).days + 1)


# ------------------------------------------------------------------ 銘柄
SYMBOL_GROUPS_DEFAULT = [
    ("メジャー", ["EURUSD", "GBPUSD", "USDJPY", "USDCHF", "AUDUSD", "USDCAD", "NZDUSD"]),
    ("クロス円", ["EURJPY", "GBPJPY", "AUDJPY", "NZDJPY", "CADJPY", "CHFJPY"]),
    ("金・メタル", ["XAUUSD", "XAUJPY", "XAGUSD"]),
    ("インデックス", ["USTEC", "US30", "US500", "DE40", "UK100", "JP225"]),
]


def parse_symbol_groups(s: str) -> list[tuple[str, list[str]]]:
    """config の SymbolGroups= を読む。 例: メジャー:EURUSD,GBPUSD;金:XAUUSD"""
    out = []
    for part in (s or "").split(";"):
        if ":" not in part:
            continue
        name, syms = part.split(":", 1)
        lst = [x.strip() for x in syms.split(",") if x.strip()]
        if name.strip() and lst:
            out.append((name.strip(), lst))
    return out


def dump_symbol_groups(groups) -> str:
    return ";".join(f"{n}:{','.join(s)}" for n, s in groups)


def scan_history_symbols(data_folder: Path) -> list[str]:
    """<データ>\\Bases\\*\\history\\<銘柄> と Tester\\bases\\*\\history\\<銘柄> のフォルダ名。"""
    found = set()
    for base in ("Bases", "bases"):
        for top in (data_folder / base, data_folder / "Tester" / base):
            try:
                if not top.is_dir():
                    continue
                for srv in top.iterdir():
                    if srv.name.lower() in ("default", "custom"):
                        continue
                    for h in ("history", "History"):
                        hd = srv / h
                        if hd.is_dir():
                            for d in hd.iterdir():
                                if d.is_dir():
                                    found.add(d.name)
            except OSError:
                continue
    return sorted(found, key=str.lower)


# ------------------------------------------------------------------ EA / セット
def resolve_expert_ex(data_folder: Path, expert: str, experts_rel: str = ""):
    """(ini用の相対名, ex5パス, code, 日本語メッセージ)。code が ok* なら成功。"""
    raw = (expert or "").strip()
    if raw.lower().endswith(".ex5"):
        raw = raw[:-4]
    raw = raw.replace("/", "\\").strip("\\")
    root = data_folder / "MQL5" / "Experts"
    if not raw:
        return None, None, "EA_EMPTY", err("EA_EMPTY")

    def hit(rel: str):
        p = root.joinpath(*rel.split("\\"))
        c = Path(str(p) + ".ex5")
        return c if c.exists() else None

    def rel_of(p: Path) -> str:
        return p.relative_to(root).with_suffix("").as_posix().replace("/", "\\")

    p = hit(raw)
    if p:
        return rel_of(p), p, "ok", "ok"
    if experts_rel and "\\" not in raw:
        p = hit(experts_rel.strip("\\") + "\\" + raw)
        if p:
            return rel_of(p), p, "ok+rel", "ok+rel"
    name = raw.split("\\")[-1]
    found = list(root.rglob(name + ".ex5")) if root.is_dir() else []
    if len(found) == 1:
        return rel_of(found[0]), found[0], "ok+search", "ok+search"
    if len(found) > 1:
        paths = ", ".join(str(x.relative_to(root)) for x in found[:8])
        return None, None, "EA_DUP", err("EA_DUP", paths=paths)
    return None, None, "EA_NOT_FOUND", err("EA_NOT_FOUND", name=raw)


def ea_base_name(expert: str) -> str:
    """EA の相対名（Solo/SampleTrend.ex5 など）から、フォルダと .ex5 を外した名前（v2.13）。"""
    b = (expert or "").replace("\\", "/").strip().split("/")[-1]
    return b[:-4] if b.lower().endswith(".ex5") else b


def pack_set_rel(raw: str, rels) -> str | None:
    """jobs.csv の set 列 raw に当たる、zip 内のセット（sets の下の相対パス）を rels から探す（v2.13）。
    完全一致（先頭の sets/ は無視・大文字小文字は区別しない）→ ファイル名だけが1件だけ一致、の順。無ければ None。"""
    r = (raw or "").strip().replace("\\", "/")
    if r.lower().startswith("sets/"):
        r = r[5:]
    if not r:
        return None
    low = {x.lower(): x for x in rels}
    if r.lower() in low:
        return low[r.lower()]
    name = r.split("/")[-1].lower()
    hits = [x for x in rels if x.split("/")[-1].lower() == name]
    return hits[0] if len(hits) == 1 else None


def write_ea_index(pack_dir: Path, mapping: dict) -> None:
    """pack_dir/_ea_index.json に {セットの相対名: EA 名} を足して書く（今ある控えは残し、同じ名前は新しい値に）。"""
    pack_dir = Path(pack_dir)
    cur = read_ea_index(pack_dir)
    cur.update({k: v for k, v in mapping.items() if k and v})
    if not cur:
        return
    pack_dir.mkdir(parents=True, exist_ok=True)
    (pack_dir / EA_INDEX_NAME).write_text(
        json.dumps({"version": 1, "ea": cur}, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")


def read_ea_index(pack_dir: Path) -> dict:
    try:
        d = json.loads((Path(pack_dir) / EA_INDEX_NAME).read_text(encoding="utf-8"))
        ea = d.get("ea", {}) if isinstance(d, dict) else {}
        return {str(k): str(v) for k, v in ea.items() if k and v}
    except (OSError, ValueError):
        return {}


def read_all_ea_indexes(sets_dir: Path) -> dict:
    """sets/packs/*/_ea_index.json を全部読んで {sets からの相対パス: EA 名}（v2.13）。"""
    out = {}
    pk = Path(sets_dir) / PACKS_SUBDIR
    try:
        dirs = [d for d in pk.iterdir() if d.is_dir()]
    except OSError:
        return out
    for d in dirs:
        for k, v in read_ea_index(d).items():
            out[f"{PACKS_SUBDIR}/{d.name}/{k}"] = v
    return out


def resolve_set(sets_dir: Path, set_rel: str, extra_dirs=()):
    """(パス, code, メッセージ)。sets/<set列> → sets/<ファイル名> → サブフォルダ検索（1件だけなら採用）。"""
    raw = (set_rel or "").strip().replace("\\", "/")
    if not raw:
        return None, "SET_EMPTY", err("SET_EMPTY")
    cands = [sets_dir / raw, sets_dir / Path(raw).name]
    for c in cands:
        if c.is_file():
            return c, "ok", "ok"
    name = Path(raw).name
    found = [p for p in sets_dir.rglob(name) if p.is_file()] if sets_dir.is_dir() else []
    # v2.10: パック作成で登録したセット（sets/packs/<パック名>/）は、名前だけの検索では探さない。
    # パックのジョブは set 列が packs/<パック名>/<label>.set なので上の完全一致で見つかる。
    # こうすると、ほかのパックの同じ名前の .set とぶつからず、古いジョブの探し方も v2.02 と同じ。
    pk = (sets_dir / PACKS_SUBDIR)
    found = [p for p in found if pk not in p.parents]
    if len(found) == 1:
        return found[0], "ok+search", "ok+search"
    if len(found) > 1:
        paths = ", ".join(p.relative_to(sets_dir).as_posix() for p in found[:6])
        return None, "SET_DUP", err("SET_DUP", paths=paths)
    for d in extra_dirs:
        c = Path(d) / name
        if c.is_file():
            return c, "ok+tester", "ok+tester"
    return None, "SET_NOT_FOUND", err("SET_NOT_FOUND", name=raw)


# ------------------------------------------------------------------ 事前チェック
def preflight(jobs_idx, data_folder: Path, sets_dir: Path, experts_rel: str = "",
              history: set | None = None, extra_set_dirs=()):
    """jobs_idx: [(idx, job)]。戻り値: {idx: [(level, code, msg)]}  level = error|warn"""
    out: dict[int, list] = {}

    def add(i, level, code, msg):
        out.setdefault(i, []).append((level, code, msg))

    counts: dict[str, int] = {}
    for _, j in jobs_idx:
        counts[j.get("label", "")] = counts.get(j.get("label", ""), 0) + 1
    hist_l = {h.lower() for h in history} if history else None
    for i, j in jobs_idx:
        lab = j.get("label", "")
        if not lab:
            add(i, "error", "LABEL_EMPTY", err("LABEL_EMPTY"))
        else:
            bad = sorted({c for c in lab if c in BAD_FILE_CHARS or ord(c) < 32})
            if bad:
                add(i, "error", "LABEL_BAD", err("LABEL_BAD", chars=" ".join(bad)))
            elif not SAFE_LABEL_RE.match(lab):
                add(i, "warn", "LABEL_STYLE", err("LABEL_STYLE"))
            if counts.get(lab, 0) > 1:
                add(i, "warn", "LABEL_DUP", err("LABEL_DUP", n=counts[lab]))
        rel, ex5, code, msg = resolve_expert_ex(data_folder, j.get("expert", ""), experts_rel)
        if not code.startswith("ok"):
            add(i, "error", code, msg)
        elif not is_ascii(rel or ""):
            add(i, "warn", "NON_ASCII_EA", err("NON_ASCII_EA"))
        sp, scode, smsg = resolve_set(sets_dir, j.get("set", ""), extra_set_dirs)
        if not scode.startswith("ok"):
            add(i, "error", scode, smsg)
        a, b = parse_date(j.get("from", "")), parse_date(j.get("to", ""))
        if not a:
            add(i, "error", "DATE_BAD", err("DATE_BAD", value=j.get("from", "")))
        if not b:
            add(i, "error", "DATE_BAD", err("DATE_BAD", value=j.get("to", "")))
        if a and b and a > b:
            add(i, "error", "DATE_ORDER", err("DATE_ORDER"))
        tf = (j.get("tf") or "").strip()
        if tf and tf.upper() not in TF_LIST:
            add(i, "error", "TF_BAD", err("TF_BAD", value=tf))
        m = (j.get("model") or "").strip()
        if m and m not in ("0", "1", "2", "3", "4"):
            add(i, "error", "MODEL_BAD", err("MODEL_BAD", value=m))
        dep = (j.get("deposit") or "").strip()
        if dep:
            try:
                float(dep)
            except ValueError:
                add(i, "error", "DEPOSIT_BAD", err("DEPOSIT_BAD", value=dep))
        cur = (j.get("currency") or "").strip()
        if cur and norm_currency(cur) is None:
            add(i, "error", "CURRENCY_BAD", err("CURRENCY_BAD", value=cur))
        lev = (j.get("leverage") or "").strip()
        if lev and norm_leverage(lev) is None:
            add(i, "error", "LEVERAGE_BAD", err("LEVERAGE_BAD", value=lev))
        sym = (j.get("symbol") or "").strip()
        if not sym:
            add(i, "error", "SYMBOL_EMPTY", err("SYMBOL_EMPTY"))
        elif hist_l is not None and sym.lower() not in hist_l:
            add(i, "warn", "SYMBOL_NO_HISTORY", err("SYMBOL_NO_HISTORY", sym=sym))
    return out


def worst_level(items) -> str | None:
    if not items:
        return None
    return "error" if any(l == "error" for l, _, _ in items) else "warn"


# ------------------------------------------------------------------ ini
def build_tester_ini(expert, set_name, j, model, delay, currency, leverage, report_rel) -> list[str]:
    """currency / leverage は画面・config の値。ジョブに currency / leverage 列があればそちらを使う（v2.02）。"""
    currency = effective_currency(j, currency)
    leverage = effective_leverage(j, leverage)
    return [
        "; BT_Runner generated",
        "; Model 0=tick 1=OHLC 2=open 3=math 4=real",
        "; ExecutionMode 0=no delay",
        "[Tester]",
        f"Expert={expert}",
        f"ExpertParameters={set_name}",
        f"Symbol={j['symbol']}",
        f"Period={j['tf']}",
        f"Model={model}",
        f"ExecutionMode={delay}",
        "Optimization=0",
        f"FromDate={j['from']}",
        f"ToDate={j['to']}",
        "ForwardMode=0",
        f"Deposit={j.get('deposit') or '2000'}",
        f"Currency={currency}",
        f"Leverage=1:{leverage}",
        "Visual=0",
        "ProfitInPips=0",
        f"Report={report_rel}",
        "ReplaceReport=1",
        "ShutdownTerminal=1",
    ]


def write_tester_ini(path: Path, lines: list[str]) -> str:
    """全部 ASCII なら今までどおり ascii。そうでなければ UTF-16LE（BOM付き・CRLF）。"""
    text = "\n".join(lines) + "\n"
    if is_ascii(text):
        path.write_text(text, encoding="ascii")
        return "ascii"
    path.write_bytes(b"\xff\xfe" + text.replace("\n", "\r\n").encode("utf-16-le"))
    return "utf-16"


def report_candidates(report_rel: str, dirs) -> list[Path]:
    out = []
    for d in dirs:
        for ext in (".htm", ".html"):
            out.append(Path(d) / (report_rel.replace("\\", "/") + ext))
    return out


def report_snapshot(report_rel: str, dirs) -> dict:
    """起動前のレポートの更新時刻（古いレポートを見分けるため）。"""
    snap = {}
    for c in report_candidates(report_rel, dirs):
        try:
            snap[str(c)] = c.stat().st_mtime
        except OSError:
            pass
    return snap


def find_report(label_alias: str, report_rel: str, dirs, since: float, before: dict | None = None):
    """(今回のパス or None, 古いパス or None)。

    起動前から同じ時刻で残っていたもの、または since より前のものは「古い」とみなす。
    """
    before = before or {}
    cands = [c for c in report_candidates(report_rel, dirs) if c.exists()]
    if not cands:
        for d in dirs:
            try:
                for ext in (".htm", ".html"):
                    cands += list(Path(d).rglob(label_alias + ext))
            except OSError:
                pass
    if not cands:
        return None, None

    def fresh(p: Path) -> bool:
        return report_is_fresh(p, since, before)

    good = [c for c in cands if fresh(c)]
    if good:
        return max(good, key=lambda p: p.stat().st_mtime), None
    return None, max(cands, key=lambda p: p.stat().st_mtime)


def report_is_fresh(path: Path, since: float, before: dict | None = None) -> bool:
    """起動前から同じ時刻で残っていたもの、または since より前のものは古い。"""
    m = path.stat().st_mtime
    old = (before or {}).get(str(path))
    if old is not None:
        return m != old
    return m >= since - 1.0


def report_image_siblings(htm_path: Path) -> list[Path]:
    """MT5 がレポートと一緒に出す画像。同じ stem の .png と <stem>-*.png（-hst / -holding / -mfemae など）。

    <stem>_something.png のような別レポートは含めない。
    """
    htm_path = Path(htm_path)
    stem = htm_path.stem
    parent = htm_path.parent
    out: list[Path] = []
    seen: set[str] = set()
    candidates = [parent / f"{stem}.png"]
    try:
        candidates.extend(sorted(parent.glob(f"{stem}-*.png")))
    except OSError:
        pass
    for p in candidates:
        try:
            if p.is_file() and p.name not in seen:
                seen.add(p.name)
                out.append(p)
        except OSError:
            continue
    return out


def _htm_codec(raw: bytes) -> tuple[str, bytes, bytes]:
    """(本体の codec, BOM, BOMを除いた本体)。"""
    if raw.startswith(b"\xff\xfe"):
        return "utf-16-le", b"\xff\xfe", raw[2:]
    if raw.startswith(b"\xfe\xff"):
        return "utf-16-be", b"\xfe\xff", raw[2:]
    if raw.startswith(b"\xef\xbb\xbf"):
        return "utf-8", b"\xef\xbb\xbf", raw[3:]
    if raw[:80].count(b"\x00") > 20:
        return "utf-16-le", b"", raw
    return "utf-8", b"", raw


def rewrite_report_img_srcs(raw: bytes, src_stem: str, dst_stem: str) -> bytes:
    """htm の <img src> のうち、src_stem の png を dst_stem に付け替える。符号化と BOM はそのまま。"""
    if not src_stem or src_stem == dst_stem:
        return raw
    enc, bom, body = _htm_codec(raw)
    text = body.decode(enc, errors="replace")
    pat = re.compile(
        r'(src\s*=\s*)(["\']?)(' + re.escape(src_stem) + r'(?:-[\w.-]+)?\.png)(\2)',
        re.I,
    )

    def repl(m: re.Match) -> str:
        name = m.group(3)
        new = dst_stem + name[len(src_stem):]
        return f"{m.group(1)}{m.group(2)}{new}{m.group(4)}"

    return bom + pat.sub(repl, text).encode(enc)


def copy_report_with_images(
    found: Path,
    qa_dir: Path,
    label: str,
    since: float,
    before: dict | None = None,
) -> tuple[Path, list[Path], list[str]]:
    """テスターの htm と兄弟 png を qa_dir へ、ラベルを stem にしてコピーする。

    別名（alias）とラベルが違うときは、コピーした htm の <img src> を書き換える。
    符号化と BOM は元のまま。画像が無い・古い・コピー失敗は警告だけ（例外にしない）。
    """
    found = Path(found)
    qa_dir = Path(qa_dir)
    qa_dir.mkdir(parents=True, exist_ok=True)
    dst = qa_dir / f"{label}.htm"
    alias = found.stem
    raw = found.read_bytes()
    if alias != label:
        dst.write_bytes(rewrite_report_img_srcs(raw, alias, label))
        try:
            shutil.copystat(found, dst)
        except OSError:
            pass
    else:
        shutil.copy2(found, dst)

    copied: list[Path] = []
    warnings: list[str] = []
    for src in report_image_siblings(found):
        try:
            fresh = report_is_fresh(src, since, before)
        except OSError:
            warnings.append(f"画像が読めない  {src.name}")
            continue
        if not fresh:
            warnings.append(f"古い画像をスキップ  {src.name}")
            continue
        dest = qa_dir / (label + src.name[len(alias):])
        try:
            shutil.copy2(src, dest)
            copied.append(dest)
        except OSError as e:
            warnings.append(f"画像をコピーできなかった  {src.name}  {e}")

    have = {p.name for p in copied}
    for suffix in (".png", "-hst.png"):
        if f"{label}{suffix}" not in have:
            warnings.append(f"画像が無い  {label}{suffix}")
    return dst, copied, warnings


# ------------------------------------------------------------------ 実行の記録（再開・summary）
# v2.18: xlsx 列は旧summaryとの互換のため残す（常に空）。新しい列は末尾に足す。
SUMMARY_FIELDS = ["label", "status", "expert", "symbol", "tf", "from", "to", "deposit", "currency", "leverage",
                  "net", "pf", "trades", "win_rate", "maxdd_usd", "maxdd_pct", "rf",
                  "seconds", "htm", "xlsx", "message",
                  "long_n", "long_net", "short_n", "short_net", "deals_csv",
                  "ex5_sha256", "set_sha256"]


def file_evidence(path) -> dict | None:
    """実際に使ったファイルの控え（名前・サイズ・更新時刻・SHA256）。無ければ None。"""
    try:
        p = Path(path)
        st = p.stat()
        h = hashlib.sha256()
        with p.open("rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        return {"name": p.name, "size": st.st_size,
                "mtime": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                "sha256": h.hexdigest()}
    except OSError:
        return None


def atomic_write_text(path: Path, text: str, encoding="utf-8"):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding=encoding)
    os.replace(tmp, path)


class RunRecord:
    """1回の実行（セッション or いつもの場所）の状態。session.json / _last_run.json に書く。"""

    def __init__(self, state_path: Path, meta: dict, jobs: list[dict]):
        self.path = Path(state_path)
        self.meta = dict(meta)
        self.jobs = jobs  # [{idx,label,job,state,message,seconds,htm,xlsx,stats,started,ended}]

    @classmethod
    def new(cls, state_path: Path, meta: dict, batch):
        jobs = [{"idx": i, "label": j["label"], "job": dict(j), "state": ST_WAIT, "message": "",
                 "seconds": None, "htm": "", "xlsx": "", "deals_csv": "", "evidence": {},
                 "stats": {}, "started": "", "ended": ""}
                for i, j in batch]
        m = dict(meta)
        m.setdefault("created", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        m["status"] = "running"
        m["jobs_hash"] = jobs_hash([j for _, j in batch])
        rec = cls(state_path, m, jobs)
        rec.save()
        return rec

    @classmethod
    def load(cls, state_path: Path):
        d = json.loads(Path(state_path).read_text(encoding="utf-8"))
        return cls(state_path, d.get("meta", {}), d.get("jobs", []))

    def save(self):
        self.meta["updated"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        atomic_write_text(self.path, json.dumps({"version": 1, "meta": self.meta, "jobs": self.jobs},
                                                ensure_ascii=False, indent=1))
        if self.meta.get("summary_csv"):
            self.write_summary(Path(self.meta["summary_csv"]))
        self.write_evidence()

    def find(self, label: str):
        for r in self.jobs:
            if r["label"] == label:
                return r
        return None

    def update(self, label: str, **kw):
        r = self.find(label)
        if r is not None:
            r.update(kw)
            self.save()
        return r

    def unfinished(self):
        return [r for r in self.jobs if r.get("state") in UNFINISHED]

    def counts(self):
        c = {}
        for r in self.jobs:
            c[r.get("state")] = c.get(r.get("state"), 0) + 1
        return c

    def finish(self, status: str):
        self.meta["status"] = status
        self.meta["ended"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.save()

    def summary_rows(self):
        rows = []
        for r in self.jobs:
            j, s = r.get("job", {}), r.get("stats") or {}
            def f(k, nd=2):
                v = s.get(k)
                return "" if v is None else (round(v, nd) if isinstance(v, float) else v)
            rows.append({
                "label": r["label"], "status": STATE_LABEL.get(r.get("state"), r.get("state")),
                "expert": j.get("expert", ""), "symbol": j.get("symbol", ""), "tf": j.get("tf", ""),
                "from": j.get("from", ""), "to": j.get("to", ""), "deposit": j.get("deposit", ""),
                # 実際に使った値（実行時の記録 → ジョブの列 → 実行開始時の画面の値）
                "currency": r.get("currency") or effective_currency(j, self.meta.get("currency", "")),
                "leverage": r.get("leverage") or effective_leverage(j, self.meta.get("leverage", "")),
                "net": f("net"), "pf": f("pf", 3), "trades": f("n"), "win_rate": f("wr"),
                "maxdd_usd": f("maxdd"), "maxdd_pct": f("maxdd_pct"), "rf": f("rf", 3),
                "seconds": "" if r.get("seconds") is None else round(r["seconds"], 1),
                "htm": r.get("htm", ""), "xlsx": r.get("xlsx", ""), "message": r.get("message", ""),
                "long_n": f("long_n", 0), "long_net": f("long_p"),
                "short_n": f("short_n", 0), "short_net": f("short_p"),
                "deals_csv": r.get("deals_csv", ""),
                "ex5_sha256": ((r.get("evidence") or {}).get("ex5") or {}).get("sha256", ""),
                "set_sha256": ((r.get("evidence") or {}).get("set") or {}).get("sha256", ""),
            })
        return rows

    def write_summary(self, path: Path):
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=SUMMARY_FIELDS, lineterminator="\r\n")
        w.writeheader()
        for row in self.summary_rows():
            w.writerow(row)
        atomic_write_text(path, "\ufeff" + buf.getvalue(), encoding="utf-8")

    def evidence_doc(self) -> dict:
        """後から作り直せない実行の控え（evidence.json の中身）。"""
        jobs = []
        for r in self.jobs:
            jobs.append({
                "label": r.get("label", ""), "state": r.get("state", ""),
                "job": r.get("job", {}), "started": r.get("started", ""), "ended": r.get("ended", ""),
                "seconds": r.get("seconds"), "message": r.get("message", ""),
                "htm": r.get("htm", ""), "deals_csv": r.get("deals_csv", ""),
                "evidence": r.get("evidence") or {}, "stats": r.get("stats") or {},
            })
        return {"version": 1, "meta": {k: v for k, v in self.meta.items()
                                       if k not in ("evidence_json", "run_info_md")},
                "jobs": jobs}

    def write_evidence(self):
        """meta に evidence_json / run_info_md があれば書く（失敗しても実行は止めない）。"""
        doc = None
        for key, make in (("evidence_json", lambda d: json.dumps(d, ensure_ascii=False, indent=1)),
                          ("run_info_md", run_info_text)):
            path = self.meta.get(key)
            if not path:
                continue
            try:
                if doc is None:
                    doc = self.evidence_doc()
                Path(path).parent.mkdir(parents=True, exist_ok=True)
                atomic_write_text(Path(path), make(doc))
            except OSError:
                pass


def run_info_text(doc: dict) -> str:
    """evidence.json の人が読む版。"""
    m = doc.get("meta", {})
    lines = ["# BT 実行の控え", "",
             f"- BTR: {m.get('btr_version', '')}",
             f"- 実行: {m.get('created', '')} 〜 {m.get('ended', '')}（{m.get('status', '')}）",
             f"- PC: {m.get('pc', '')} / MT5フォルダ: {m.get('terminal_folder', '')}"
             f"（portable={m.get('portable', '')}）",
             f"- 出力先: {m.get('folder') or m.get('qa_dir', '')}", ""]
    for r in doc.get("jobs", []):
        j, ev, s = r.get("job", {}), r.get("evidence") or {}, r.get("stats") or {}
        lines.append(f"## {r.get('label', '')}（{STATE_LABEL.get(r.get('state'), r.get('state', ''))}）")
        lines.append(f"- {j.get('expert', '')} / {j.get('symbol', '')} {j.get('tf', '')} "
                     f"{j.get('from', '')}〜{j.get('to', '')} model={j.get('model', '')} "
                     f"deposit={j.get('deposit', '')}")
        cond = ev.get("conditions") or {}
        if cond:
            lines.append("- 条件: " + " / ".join(f"{k}={v}" for k, v in cond.items()))
        for key, label in (("ex5", "ex5"), ("set", "set"), ("ini", "ini"), ("htm", "htm")):
            e = ev.get(key)
            if e:
                lines.append(f"- {label}: {e.get('name', '')}（{e.get('size', '')} bytes, "
                             f"{e.get('mtime', '')}, sha256={e.get('sha256', '')}）")
        if s.get("net") is not None:
            lines.append(f"- 純益 {s['net']:,.2f} / PF {s.get('pf', 0):.3f} / {s.get('n', 0)}本"
                         f"（long {s.get('long_n', 0)}本 {s.get('long_p', 0):,.2f} / "
                         f"short {s.get('short_n', 0)}本 {s.get('short_p', 0):,.2f}）"
                         f" / 最大DD {s.get('maxdd', 0):,.2f}（{s.get('maxdd_pct', 0):.2f}%）")
            by = s.get("by_year") or {}
            if by:
                lines.append("- 年別: " + " / ".join(
                    f"{y}: {v.get('n', 0)}本 {v.get('pnl', 0):,.2f}" for y, v in sorted(by.items(), key=lambda kv: str(kv[0]))))
        if r.get("deals_csv"):
            lines.append(f"- 約定CSV: {r['deals_csv']}")
        if r.get("message"):
            lines.append(f"- メッセージ: {r['message']}")
        lines.append("")
    return "\n".join(lines)


def read_summary_csv(path: Path) -> list[dict]:
    with Path(path).open("r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def find_unfinished_runs(reports_dir: Path) -> list[Path]:
    """status が running/stopped で、未完了ジョブが残っている状態ファイル（新しい順）。"""
    cands = []
    last = reports_dir / "_last_run.json"
    if last.exists():
        cands.append(last)
    sess = reports_dir / "Sessions"
    if sess.is_dir():
        cands += list(sess.glob("*/session.json"))
    out = []
    for p in cands:
        try:
            rec = RunRecord.load(p)
        except Exception:
            continue
        if rec.meta.get("status") in ("running", "stopped") and rec.unfinished():
            out.append(p)
    return sorted(out, key=lambda p: p.stat().st_mtime, reverse=True)


def discard_unfinished_run(state_path: Path) -> RunRecord:
    """再開の対象から外す（v2.17）。結果ファイルや summary.csv は消さない。

    状態ファイルの status を "discarded" にするだけなので、記録自体は残る。
    find_unfinished_runs は running/stopped だけを拾うため、一覧と起動時の
    確認からは消える。
    """
    rec = RunRecord.load(state_path)
    rec.meta["status"] = "discarded"
    rec.meta["discarded"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    rec.save()
    return rec


def session_folder_for_run(reports_dir: Path, state_path: Path) -> Path | None:
    """結果フォルダごと消してよい実行なら、そのフォルダを返す（v2.17）。

    消してよいのは Reports\\Sessions\\<名前>\\session.json の形だけ。
    「いつもの場所」（Reports\\_last_run.json）は QA / deals をほかの実行と
    共有しているので、フォルダごと削除の対象にしない（None を返す）。
    """
    state_path = Path(state_path)
    if state_path.name != "session.json":
        return None
    folder = state_path.parent
    if folder.is_symlink():
        return None
    try:
        sess_dir = (Path(reports_dir) / "Sessions").resolve()
        folder_resolved = folder.resolve()
    except OSError:
        return None
    if folder_resolved.parent != sess_dir or folder_resolved == sess_dir:
        return None
    if not (folder_resolved / "session.json").is_file():
        return None
    return folder_resolved


def folder_stats(folder: Path) -> tuple[int, int]:
    """フォルダの中のファイル数と合計バイト数（削除の確認表示用）。"""
    n = 0
    total = 0
    for p in Path(folder).rglob("*"):
        try:
            if p.is_file() and not p.is_symlink():
                n += 1
                total += p.stat().st_size
        except OSError:
            continue
    return n, total


def delete_session_run(reports_dir: Path, state_path: Path) -> Path:
    """セッションの結果フォルダを丸ごと消す（v2.17）。消したフォルダを返す。

    session_folder_for_run の安全確認を通ったものだけを消す。
    通らなければ ValueError（何も消さない）。
    """
    folder = session_folder_for_run(reports_dir, state_path)
    if folder is None:
        raise ValueError("結果フォルダごと消せる実行ではありません（いつもの場所、または場所が確認できません）")
    shutil.rmtree(folder)
    return folder


# ------------------------------------------------------------------ 残り時間の目安
class Eta:
    """終わったジョブの「秒 / 期間日数」をモデルごとに平均し、残りに掛ける。"""

    def __init__(self):
        self.done: dict[str, list[float]] = {}

    def add(self, days: int, model: str, seconds: float):
        if seconds is None or days <= 0:
            return
        self.done.setdefault(model or "1", []).append(seconds / days)

    def rate(self, model: str):
        m = model or "1"
        if m in self.done and self.done[m]:
            v = self.done[m]
            return sum(v) / len(v)
        allv = [x for v in self.done.values() for x in v]
        return (sum(allv) / len(allv)) if allv else None

    def estimate(self, remaining, running_elapsed: float = 0.0, running_job=None):
        """remaining: [(days, model)]。running_job: (days, model) 実行中のもの。秒 or None。"""
        total = 0.0
        for d, m in remaining:
            r = self.rate(m)
            if r is None:
                return None
            total += r * d
        if running_job:
            r = self.rate(running_job[1])
            if r is None:
                return None
            total += max(0.0, r * running_job[0] - running_elapsed)
        return total


def fmt_secs(s) -> str:
    if s is None:
        return "—"
    s = int(round(s))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    if h:
        return f"{h}時間{m:02d}分"
    if m:
        return f"{m}分{sec:02d}秒"
    return f"{sec}秒"


# ------------------------------------------------------------------ ペア比較
PAIR_RE = re.compile(r"^([SN])(\d{2})_", re.I)


def _f(v):
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None


def pair_rows(rows: list[dict]) -> list[dict]:
    """summary 形式の行から S## と N## を組にする。"""
    s, n = {}, {}
    for r in rows:
        m = PAIR_RE.match(r.get("label", ""))
        if not m:
            continue
        (s if m.group(1).upper() == "S" else n)[m.group(2)] = r
    out = []
    for k in sorted(set(s) | set(n)):
        a, b = s.get(k), n.get(k)
        row = {"no": k, "s_label": a["label"] if a else "（相手なし）",
               "n_label": b["label"] if b else "（相手なし）", "paired": bool(a and b)}
        for key in ("net", "trades", "pf", "maxdd_usd"):
            va = _f(a.get(key)) if a else None
            vb = _f(b.get(key)) if b else None
            row[f"s_{key}"], row[f"n_{key}"] = va, vb
            row[f"d_{key}"] = (vb - va) if (va is not None and vb is not None) else None
        sn, dn = row["s_net"], row["d_net"]
        row["d_net_pct"] = (dn / abs(sn) * 100.0) if (dn is not None and sn) else None
        row["same"] = bool(a and b and row["d_net"] is not None and abs(row["d_net"]) < 0.005
                           and row["d_trades"] == 0)
        out.append(row)
    return out


def sort_key(v):
    f = _f(v)
    return (0, f, "") if f is not None else (1, 0.0, str(v or "").lower())


# ------------------------------------------------------------------ テスターログのヒント
HINT_RE = re.compile(r"(error|failed|cannot|no history|not found|invalid|stopped|エラー|失敗)", re.I)


def tester_log_hint(data_folder: Path, since: float, max_lines: int = 2) -> str:
    """<データ>\\Tester\\logs\\*.log のうち since 以降に更新されたものから、それっぽい行を拾う。"""
    logs = data_folder / "Tester" / "logs"
    try:
        files = [p for p in logs.glob("*.log") if p.stat().st_mtime >= since - 2]
    except OSError:
        return ""
    hits = []
    for p in sorted(files, key=lambda x: x.stat().st_mtime)[-2:]:
        try:
            raw = p.read_bytes()[-200_000:]
            txt = raw.decode("utf-16-le", errors="ignore") if raw[:200].count(b"\x00") > 40 else raw.decode("utf-8", errors="ignore")
        except OSError:
            continue
        for line in txt.splitlines()[-400:]:
            if HINT_RE.search(line):
                hits.append(re.sub(r"\s+", " ", line.strip())[-160:])
    return " / ".join(hits[-max_lines:])
