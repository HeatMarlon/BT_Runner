# -*- coding: utf-8 -*-
"""BT_Runner（BTR）— MT5 連続バックテスト（Windows / Portable対応）

部品: bt_core.py（中身）/ bt_widgets.py（配色・部品）/ bt_results.py（結果一覧）/ tools/mt5_report.py（集計）
      bt_help.py（説明文）/ pack_core.py・pack_builder.py（パック作成。v2.10）
"""
from __future__ import annotations

import csv
import io
import platform
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from datetime import datetime
from pathlib import Path

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent / "tools"))
import bt_core as core  # noqa: E402
import bt_widgets as W  # noqa: E402
from bt_widgets import C, DarkCombo, dark_entry, dark_check  # noqa: E402,F401
import mt5_report  # noqa: E402,F401
import bt_results  # noqa: E402
import bt_help  # noqa: E402

try:
    from tkinterdnd2 import TkinterDnD, DND_FILES
    HAS_DND = True
except ImportError:
    HAS_DND = False
    TkinterDnD = None
    DND_FILES = None

APP_VERSION = "v2.18"
APP_NAME = core.APP_NAME
APP_NAME_SHORT = core.APP_NAME_SHORT
ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "config.ini"
JOBS = ROOT / "jobs.csv"
SETS = ROOT / "sets"
ARCHIVE = ROOT / "archive"
INI_DIR = ROOT / "ini"
QA_DIR = ROOT / "Reports" / "QA"
DEALS_DIR = ROOT / "Reports" / "deals"

TF_LIST = core.TF_LIST
MODEL_LABELS = [
    ("1分足OHLC", "1"),
    ("全ティック", "0"),
    ("始値のみ", "2"),
    ("実ティック", "4"),
    ("計算のみ", "3"),
]


# v2.10: 遅延は選択肢（中身は今までどおりの数字。config.ini の ExecutionMode も同じ）
DELAY_LABELS = [("0（遅延なし）", "0"), ("-1（ランダム）", "-1"), ("50（固定ミリ秒）", "50"),
                ("100（固定ミリ秒）", "100"), ("200（固定ミリ秒）", "200")]
ALL = "すべて"          # 一覧の絞り込み（v2.02 までは "(all)"）
ROOT_FOLDER = "（直下）"  # サブフォルダに入っていないもの（v2.02 までは "(root)"）


def delay_to_code(s: str) -> str:
    m = re.match(r"\s*(-?\d+)", s or "")
    return m.group(1) if m else "0"


def delay_to_label(s: str) -> str:
    code = delay_to_code(s)
    for label, c in DELAY_LABELS:
        if c == code:
            return label
    return f"{code}（固定ミリ秒）"


def delay_values(current: str = "") -> list[str]:
    vals = [x[0] for x in DELAY_LABELS]
    cur = delay_to_label(current)
    if cur not in vals:
        vals.append(cur)
    return vals


def model_to_code(s: str) -> str:
    t = (s or "").strip()
    if not t:
        return "1"
    for label, code in MODEL_LABELS:
        if t == label or t == code:
            return code
    if t[0].isdigit():
        return t[0]
    return "1"


def model_to_label(s: str) -> str:
    code = model_to_code(s)
    for label, c in MODEL_LABELS:
        if c == code:
            return label
    return "1分足OHLC"
JOB_FIELDS = core.JOB_FIELDS
MSG_COL = 13  # ジョブ表の「メッセージ」列の位置（v2.02 で 通貨・レバ → 11、v2.10 で モデル・証拠金 → 13）
JOBS_BACKUP = ROOT / "jobs_backup"
REPORTS = ROOT / "Reports"
LAST_RUN = REPORTS / "_last_run.json"
SESS_DIR = REPORTS / "Sessions"


def ensure_dirs():
    for p in (SETS, ARCHIVE, INI_DIR, QA_DIR, DEALS_DIR, ROOT / "Reports", ROOT / "Reports" / "Sessions"):
        p.mkdir(parents=True, exist_ok=True)
    # v2.10: 配る zip に jobs.csv は入れない（上書きコピーで自分のジョブ表を消さないように）。無ければ見出しだけで作る
    if not JOBS.exists():
        try:
            save_jobs([])
        except OSError:
            pass


def read_ini(path: Path) -> dict:
    out, sec = {}, ""
    if not path.exists():
        return out
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(";") or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            sec = line[1:-1]
            continue
        if "=" in line:
            k, v = line.split("=", 1)
            out[f"{sec}.{k.strip()}"] = v.strip()
    return out


def write_ini_file(path: Path, data: dict):
    # keep comments from template-ish structure
    lines = [
        "; BT_Runner / BTR",
        "",
        "[paths]",
        f"TerminalExe={data.get('paths.TerminalExe', '')}",
        f"Portable={data.get('paths.Portable', '1')}",
        f"DataFolder={data.get('paths.DataFolder', '')}",
        f"ExpertsRel={data.get('paths.ExpertsRel', '')}",
        f"SetsFolder={data.get('paths.SetsFolder', '')}",
        f"Terminals={data.get('paths.Terminals', '')}",
        "",
        "[tester]",
        f"Currency={data.get('tester.Currency', 'USD')}",
        f"Leverage={data.get('tester.Leverage', '100')}",
        f"Deposit={data.get('tester.Deposit', '2000')}",
        f"Model={data.get('tester.Model', '1')}",
        f"ExecutionMode={data.get('tester.ExecutionMode', '0')}",
        "Visual=0",
        "Optimization=0",
        "ShutdownTerminal=1",
        "ReplaceReport=1",
        "",
        "; ---- zip ごとの出力フォルダ（BT_Runner） ----",
        "; Collision  同じ名前のフォルダがあるとき  number=_2,_3…  timestamp=_YYYYMMDD_HHMM",
        "; AskSession zip を取り込んだときに出力先を聞く 1/0   LastChoice  session / default",
        "[output]",
        f"Collision={data.get('output.Collision', 'number')}",
        f"AskSession={data.get('output.AskSession', '1')}",
        f"LastChoice={data.get('output.LastChoice', 'session')}",
        f"AutoOpenResults={data.get('output.AutoOpenResults', '1')}",
        "",
        "; ---- 画面（前回の値など。BT_Runner） ----",
        "; SymbolGroups  銘柄リストを上書き  例  メジャー:EURUSD,GBPUSD;金:XAUUSD   空なら既定",
        "[ui]",
        f"Theme={data.get('ui.Theme', 'norn')}",
        f"LastFrom={data.get('ui.LastFrom', '')}",
        f"LastTo={data.get('ui.LastTo', '')}",
        f"LastTF={data.get('ui.LastTF', '')}",
        f"LastSymbol={data.get('ui.LastSymbol', '')}",
        f"Geometry={data.get('ui.Geometry', '')}",
        f"SymbolGroups={data.get('ui.SymbolGroups', '')}",
        "",
        "; ---- パック作成（BT_Runner）。Periods  名前|From|To;… ----",
        "[builder]",
        f"Prefix={data.get('builder.Prefix', 'A')}",
        f"Periods={data.get('builder.Periods', '')}",
        f"Symbol={data.get('builder.Symbol', '')}",
        f"TF={data.get('builder.TF', '')}",
        f"Model={data.get('builder.Model', '')}",
        f"Deposit={data.get('builder.Deposit', '')}",
        f"Currency={data.get('builder.Currency', '')}",
        f"Leverage={data.get('builder.Leverage', '')}",
        "",
        "; ---- 外部ツール（BT_Runner）。AnalysisTool は任意: 結果一覧の［分析ツールで開く］で使う",
        ";      実行ファイル（.py / .exe）かフォルダ。空なら未設定（無くても BT 実行と結果確認はできる）",
        "[tools]",
        f"PythonExe={data.get('tools.PythonExe', '')}",
        f"AnalysisTool={data.get('tools.AnalysisTool', '')}",
        "",
        "; ---- 終わったときの通知（BT_Runner） ----",
        "[notify]",
        f"Sound={data.get('notify.Sound', '1')}",
        f"Toast={data.get('notify.Toast', '1')}",
        f"Flash={data.get('notify.Flash', '1')}",
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")



def scan_experts(data_folder: Path) -> list[str]:
    root = data_folder / "MQL5" / "Experts"
    if not root.is_dir():
        return []
    out = []
    for p in root.rglob("*.ex5"):
        rel = p.relative_to(root).as_posix()
        out.append(rel[:-4] if rel.lower().endswith(".ex5") else rel)
    return sorted(out, key=str.lower)


def scan_sets(folder: Path) -> list[str]:
    if not folder.is_dir():
        return []
    out = []
    for p in folder.rglob("*.set"):
        rel = p.relative_to(folder).as_posix()
        out.append(rel)
    return sorted(set(out), key=str.lower)


def first_folder(rel: str) -> str:
    parts = rel.replace("\\", "/").split("/")
    return parts[0] if len(parts) > 1 else ROOT_FOLDER


def pass_filter(name: str, folder: str, needle: str) -> bool:
    """folder: すべて / （直下）/ フォルダの相対パス（v2.11: どの深さでもよい。そのフォルダと、その下を全部）。
    v2.10 までの「いちばん上のフォルダ名」もそのまま使える（それも相対パスなので）。"""
    n = name.replace("\\", "/")
    f = (folder or "").replace("\\", "/").strip("/")
    if f and f not in ("(all)", ALL):
        if f in (ROOT_FOLDER, "(root)"):
            if "/" in n:
                return False
        elif not n.startswith(f + "/"):
            return False
    if needle and needle.lower() not in n.lower():
        return False
    return True


def all_folders(items: list[str]) -> list[str]:
    """一覧の相対名から、すべての深さのフォルダ（a, a/b, a/b/c …）を並べる（v2.11）。"""
    out = set()
    for x in items:
        parts = x.replace("\\", "/").split("/")[:-1]
        for k in range(1, len(parts) + 1):
            out.add("/".join(parts[:k]))
    return sorted(out, key=lambda s: [q.lower() for q in s.split("/")])


def folder_choices(items: list[str]) -> list[tuple[str, str]]:
    """[(コンボに出す文字, 絞り込みに使う値)]。すべて → （直下） → フォルダを木の形に字下げして並べる（v2.11）。"""
    out = [(ALL, ALL)]
    if any("/" not in x.replace("\\", "/") for x in items):
        out.append((ROOT_FOLDER, ROOT_FOLDER))
    folders = all_folders(items)
    leaf_count: dict[str, int] = {}
    for f in folders:
        leaf_count[f.split("/")[-1]] = leaf_count.get(f.split("/")[-1], 0) + 1
    seen = set()
    for f in folders:
        parts = f.split("/")
        disp = ("　" * (len(parts) - 1) + "└ " if len(parts) > 1 else "") + parts[-1]
        if leaf_count[parts[-1]] > 1 and len(parts) > 1:
            disp += f"（{parts[-2]}）"
        while disp in seen:            # 念のため（同じ字が並ばないように）
            disp += " "
        seen.add(disp)
        out.append((disp, f))
    return out


def short_folder(folder: str, keep: int = 2) -> str:
    """長いフォルダは後ろの keep 段だけ（…/Solo/SampleTrend）。"""
    parts = [x for x in folder.split("/") if x]
    if len(parts) <= keep:
        return "/".join(parts)
    return ".../" + "/".join(parts[-keep:])


def list_label(rel: str, folder: str, pad: int = 0) -> str:
    """一覧の1行: 名前を先に、フォルダ（選んだフォルダから下の部分）を後ろに短く（v2.11）。
    例: SampleTrend_USTEC_v1.00   (Solo/SampleTrend)。pad: 等幅の一覧で、名前をその幅にそろえる
    （区切りは ASCII のかっこ。小さい字で — が出ない環境があるため）"""
    n = rel.replace("\\", "/")
    f = (folder or "").replace("\\", "/").strip("/")
    if f and f not in (ALL, "(all)", ROOT_FOLDER, "(root)") and n.startswith(f + "/"):
        n = n[len(f) + 1:]
    name, _, where = n.rpartition("/")[2], None, n.rpartition("/")[0]
    return f"{name.ljust(pad)}  ({short_folder(where)})" if where else name


def set_ea_match(rel: str, header_ea: str, ea_base: str, ea_parent: str, all_bases: list[str],
                 index_ea: str = "") -> str:
    """セット1つが、選んだ EA のものか（v2.11）。
    'match'   … 見出しの EA 名が同じ。見出しが無ければ、パックの控え（_ea_index.json）か jobs.csv の expert 列（v2.13）、
                それも無ければ、ファイル名の頭か、フォルダ名が EA 名（または EA のフォルダ名）
    'unknown' … 見出しが無く、ファイル名・フォルダからもどの EA か分からない
    'other'   … ほかの EA のもの"""
    def nz(s):
        return re.sub(r"[._\-\s]+", "_", s or "").lower().strip("_")
    b = nz(ea_base)
    if header_ea:
        return "match" if nz(header_ea) == b else "other"
    if index_ea:   # v2.13: 取り込んだパックの控え / ジョブの expert 列
        return "match" if nz(core.ea_base_name(index_ea)) == b else "other"
    n = rel.replace("\\", "/")
    leaf = n.split("/")[-1]
    stem = nz(leaf[:-4] if leaf.lower().endswith(".set") else leaf)
    dirs = [nz(x) for x in n.split("/")[:-1]]
    bases = {nz(x) for x in all_bases if len(nz(x)) >= 3} | ({b} if len(b) >= 3 else set())
    # 1) ファイル名の頭がいちばん長く合う EA（SampleEA_v1.00_fix → SampleEA_v1.00）
    def head(x):   # Sample が SampleEA… に合わないように、続きは区切りか数字（EA 名が数字で終わるなら何でも）
        return stem == x or (stem.startswith(x) and (x[-1].isdigit() or not stem[len(x)].isalpha()))
    name_hits = [x for x in bases if head(x)]
    if name_hits:
        best = max(len(x) for x in name_hits)
        return "match" if (b in name_hits and len(b) == best) else "other"
    # 2) フォルダ名（sets/SampleTrend/… → SampleTrend のフォルダの EA）
    pp = nz(ea_parent)
    if b in dirs or (len(pp) >= 3 and pp in dirs):
        return "match"
    if any(x in dirs for x in bases):
        return "other"
    return "unknown"


def parse_terminals(s: str) -> list[tuple[str, str]]:
    out = []
    for part in (s or "").split("|"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        name, path = part.split("=", 1)
        name, path = name.strip(), path.strip()
        if name and path:
            out.append((name, path))
    return out


def dump_terminals(items: list[tuple[str, str]]) -> str:
    return "|".join(f"{n}={p}" for n, p in items)


def find_terminal64(start: Path) -> Path | None:
    start = start.resolve() if start.exists() else start
    cands = []
    if start.is_file() and start.name.lower() == "terminal64.exe":
        return start
    roots = [start]
    if start.is_file():
        roots = [start.parent]
    for root in roots:
        direct = root / "terminal64.exe"
        if direct.exists():
            return direct
        for p in root.rglob("terminal64.exe"):
            cands.append(p)
            if len(cands) > 12:
                break
    return cands[0] if cands else None


def resolve_data_folder(exe: Path) -> tuple[Path, bool]:
    """Return (data_folder, portable)."""
    exe_dir = exe.parent
    if (exe_dir / "MQL5").is_dir():
        return exe_dir, True
    origin = exe_dir / "origin.txt"
    if origin.exists():
        h = origin.read_text(encoding="utf-8", errors="replace").strip().splitlines()
        if h:
            app = Path(os.environ.get("APPDATA", "")) / "MetaQuotes" / "Terminal" / h[0].strip()
            if app.exists():
                return app, False
    appdata = Path(os.environ.get("APPDATA", "")) / "MetaQuotes" / "Terminal"
    if appdata.is_dir():
        for d in appdata.iterdir():
            if (d / "MQL5").is_dir() and (d / "origin.txt").exists():
                return d, False
    return exe_dir, (exe_dir / "MQL5").is_dir()


def common_mt5_folders() -> list[Path]:
    homes = [
        Path(os.environ.get("USERPROFILE", "")),
        Path(os.environ.get("SystemDrive", "C:") + "\\"),
    ]
    extras = [
        Path(r"C:\Program Files\MetaTrader 5"),
        Path(r"C:\Program Files (x86)\MetaTrader 5"),
        Path(os.environ.get("APPDATA", "")) / "MetaQuotes" / "Terminal",
    ]
    desk = Path(os.environ.get("USERPROFILE", "")) / "Desktop"
    if desk.is_dir():
        extras.extend(list(desk.glob("*")))
    onedrive = Path(os.environ.get("USERPROFILE", "")) / "OneDrive" / "Desktop"
    if onedrive.is_dir():
        extras.extend(list(onedrive.glob("*")))
    found = []
    seen = set()
    for p in extras:
        try:
            if not p.exists():
                continue
            exe = find_terminal64(p) if p.is_dir() else (p if p.name.lower() == "terminal64.exe" else None)
            if exe:
                key = str(exe.parent).lower()
                if key not in seen:
                    seen.add(key)
                    found.append(exe.parent)
        except Exception:
            continue
    return found


def load_jobs() -> list[dict]:
    if not JOBS.exists():
        return []
    with JOBS.open("r", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    out = []
    for r in rows:
        d = {k: (r.get(k) or "").strip() for k in JOB_FIELDS}
        if not d["label"]:
            continue
        if d["enabled"] not in ("0", "1"):
            d["enabled"] = "1"
        out.append(d)
    return out


def save_jobs(rows: list[dict], path: Path | None = None):
    # v2.02: currency / leverage がどの行でも空なら今までどおり10列で書く
    fields = core.jobs_fields_for(rows)
    with (path or JOBS).open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in fields})


def backup_jobs(rows: list[dict], why: str = "") -> Path | None:
    """置き換え・全部削除の前に、いまのジョブ表を jobs_backup/jobs_YYYYMMDD_HHMMSS.csv に残す（v2.10）。"""
    if not rows:
        return None
    JOBS_BACKUP.mkdir(parents=True, exist_ok=True)
    stem = "jobs_" + datetime.now().strftime("%Y%m%d_%H%M%S")
    p = JOBS_BACKUP / f"{stem}.csv"
    n = 2
    while p.exists():
        p = JOBS_BACKUP / f"{stem}_{n}.csv"
        n += 1
    save_jobs(rows, p)
    return p


def parse_job_rows(text: str) -> list[dict]:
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


# CREATE_NO_WINDOW: 確認用の powershell / wmic の黒い窓を出さない（Windows のみ）
_CREATE_NO_WINDOW = 0x08000000

# v2.15: 設定した terminal64.exe だけを「起動中」と見る（複数の端末を同時に回せるように）
_PS_LIST_TERMINAL64 = (
    "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
    "Get-CimInstance -ClassName Win32_Process -Filter \"Name='terminal64.exe'\" | "
    "ForEach-Object { '{0}\t{1}' -f $_.ProcessId, $_.ExecutablePath }"
)
_WMIC_LIST_TERMINAL64 = [
    "wmic", "process", "where", "name='terminal64.exe'",
    "get", "ProcessId,ExecutablePath", "/FORMAT:LIST",
]
_TASKLIST_TERMINAL64 = ["tasklist", "/FI", "IMAGENAME eq terminal64.exe"]


def _win_normpath(s: str) -> str:
    """Windows のパスを比較用に整える（区切りを \\、. と .. を解消）。存在チェックはしない。"""
    s = (s or "").strip().strip('"').strip("'")
    if not s:
        return ""
    s = s.replace("/", "\\")
    unc = s.startswith("\\\\")
    parts = s.split("\\")
    out: list[str] = []
    for part in parts:
        if part in ("", "."):
            continue
        if part == ".." and out and out[-1] != "..":
            out.pop()
            continue
        out.append(part)
    if unc:
        return "\\\\" + "\\".join(out)
    if len(out) == 1 and out[0].endswith(":"):
        return out[0] + "\\"
    return "\\".join(out)


def norm_term_path(p: str | Path | None) -> str:
    """terminal64.exe のパスを比較用に正規化する（大小無視、区切り統一、あるときは resolve）。"""
    s = str(p or "").strip().strip('"').strip("'")
    if not s:
        return ""
    try:
        path = Path(s)
        if path.exists():
            s = str(path.resolve())
    except Exception:
        pass
    return _win_normpath(s).casefold()


def _decode_proc_out(raw: bytes) -> str:
    if not raw:
        return ""
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        return raw.decode("utf-16", errors="replace")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig", errors="replace")
    return raw.decode("utf-8", errors="replace")


def _run_capture(args: list[str], timeout: int) -> tuple[bool, str]:
    kw: dict = {"capture_output": True, "timeout": timeout}
    if os.name == "nt":
        kw["creationflags"] = _CREATE_NO_WINDOW
    try:
        r = subprocess.run(args, **kw)
    except Exception:
        return False, ""
    return r.returncode == 0, _decode_proc_out(r.stdout or b"")


def parse_cim_proc_lines(text: str) -> list[tuple[str, str]]:
    """Get-CimInstance の 'pid\\tpath' 行 → (pid, path)。path は空のことがある。"""
    rows: list[tuple[str, str]] = []
    for line in (text or "").splitlines():
        s = line.rstrip("\r\n").strip(" ")
        if not s:
            continue
        if "\t" in s:
            pid, path = s.split("\t", 1)
        elif "," in s and s.split(",", 1)[0].strip().isdigit():
            pid, path = s.split(",", 1)
        else:
            # パスだけ（Select ExecutablePath のとき）
            low = s.casefold()
            if low in ("executablepath", "processid") or set(s) <= set("-"):
                continue
            pid, path = "", s
        rows.append((pid.strip(), path.strip().strip('"')))
    return rows


def parse_wmic_proc_lines(text: str) -> list[tuple[str, str]]:
    """wmic /FORMAT:LIST の ExecutablePath / ProcessId ブロック。"""
    rows: list[tuple[str, str]] = []
    cur_pid, cur_path = "", ""
    saw = False

    def flush():
        nonlocal cur_pid, cur_path, saw
        if saw:
            rows.append((cur_pid, cur_path))
        cur_pid, cur_path, saw = "", "", False

    for raw in (text or "").splitlines():
        s = raw.strip()
        if not s:
            flush()
            continue
        if "=" not in s:
            continue
        k, v = s.split("=", 1)
        key = k.strip().casefold()
        val = v.strip().strip('"')
        if key == "processid":
            cur_pid, saw = val, True
        elif key == "executablepath":
            cur_path, saw = val, True
    flush()
    return rows


def same_term_status(term: str | Path | None, rows: list[tuple[str, str]]) -> str:
    """rows は (pid, path)。戻り値: 'same' / 'other' / 'unknown'。
    unknown は、設定パスと違うと断言できないとき（パスが読めない、設定パスが空 など）。"""
    want = norm_term_path(term)
    if not rows:
        return "other"
    if not want:
        return "unknown"
    unreadable = False
    for _pid, path in rows:
        if not (path or "").strip():
            unreadable = True
            continue
        if norm_term_path(path) == want:
            return "same"
    return "unknown" if unreadable else "other"


def list_terminal64_procs() -> tuple[list[tuple[str, str]] | None, str]:
    """起動中の terminal64.exe を (pid, ExecutablePath) で返す。
    取得そのものが失敗したら (None, 'fail')。"""
    ok, text = _run_capture(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", _PS_LIST_TERMINAL64], 10)
    if ok:
        return parse_cim_proc_lines(text), "cim"
    ok, text = _run_capture(_WMIC_LIST_TERMINAL64, 10)
    if ok:
        return parse_wmic_proc_lines(text), "wmic"
    return None, "fail"


def _tasklist_any_terminal() -> bool:
    ok, text = _run_capture(_TASKLIST_TERMINAL64, 8)
    return "terminal64.exe" in (text or "").lower()


def mt5_running_info(term: str | Path | None = None) -> tuple[bool, str]:
    """設定した terminal64.exe が起動中か。
    戻り値: (起動中か, 理由)。理由は 'same'（同じパス）/ 'fallback'（場所が取れず、どれか1つでも起動中）/ ''。
    パス照会に全部失敗したときは、以前どおり「どれか1つでも起動中なら止める」（安全側）。"""
    if os.name != "nt":
        return False, ""
    rows, _src = list_terminal64_procs()
    if rows is not None:
        st = same_term_status(term, rows)
        if st == "same":
            return True, "same"
        if st == "other":
            return False, ""
        # unknown → 安全のため tasklist に任せる
    if _tasklist_any_terminal():
        return True, "fallback"
    return False, ""


def mt5_running(term: str | Path | None = None) -> bool:
    return mt5_running_info(term)[0]




def resolve_expert(data_folder: Path, expert: str, experts_rel: str = "") -> tuple[str | None, Path | None, str]:
    """Return (ini_expert, ex5_path, note). 中身は bt_core.resolve_expert_ex。"""
    rel, p, code, msg = core.resolve_expert_ex(data_folder, expert, experts_rel)
    return rel, p, (code if code.startswith("ok") else msg)


STATE_TEXT = dict(core.STATE_LABEL)
STATE_TEXT.update({"chk_ok": "OK", "chk_warn": "注意"})


class App(TkinterDnD.Tk if HAS_DND else tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"{APP_NAME} {APP_VERSION}")
        self.geometry("1280x780")
        self.cfg_geom = read_ini(CONFIG).get("ui.Geometry", "")
        if self.cfg_geom:
            try:
                self.geometry(self.cfg_geom)
            except tk.TclError:
                pass
        self.minsize(1080, 680)
        ensure_dirs()
        self.cfg = read_ini(CONFIG)
        self.theme = W.apply_theme(self.cfg.get("ui.Theme", "norn"))
        W.pick_fonts(self)
        self.configure(bg=C["bg"])
        self._closing = False
        self.notify_runner = None   # テスト用（通知のコマンドを受け取る）
        self.jobs: list[dict] = load_jobs()
        self.log_q: queue.Queue = queue.Queue()
        self.busy = False
        self.job_state: dict[int, tuple[str, str]] = {}
        self.session = None      # 取り込んだ zip（出力フォルダ用）
        self.run_log_path = None
        self.result_dir = SESS_DIR
        self._res_paths: list[Path] = []
        self.ask_session = W.ask_session_dialog   # テストで差し替えられるように
        self.run = None          # 実行中の情報（batch, eta, 開始時刻など）
        self.stop_evt = threading.Event()
        self.tips: dict = {}       # v2.10: ツールチップを付けた部品（試験で数える）
        self.last_output_dir = None
        self.builder_win = None
        self.first_run = not CONFIG.exists()
        self._style()
        self._build()
        self._reload_profiles()
        self.refresh_experts()
        self.refresh_sets()
        self.refresh_jobs()
        self.refresh_results()
        self.after(200, self._pump_log)
        self.after(1000, self._tick)
        self.after(900, self._check_resume_on_start)
        self.after(700, self._maybe_first_run)
        self.after(1200, self._update_resume_button)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(50, lambda: W.dark_titlebar(self))

    def _style(self):
        st = ttk.Style(self)
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        st.configure(".", background=C["bg"], foreground=C["text"], fieldbackground=C["card"],
                     bordercolor=C["line"], darkcolor=C["panel"], lightcolor=C["panel"])
        st.configure("TFrame", background=C["bg"])
        st.configure("Panel.TFrame", background=C["panel"])
        st.configure("Card.TFrame", background=C["card"])
        st.configure("TLabel", background=C["bg"], foreground=C["text"], font=(W.FONTS["ui"], 10))
        st.configure("Muted.TLabel", background=C["panel"], foreground=C["muted"], font=(W.FONTS["ui"], 9))
        st.configure("Head.TLabel", background=C["bg"], foreground=C["head"], font=(W.FONTS["ui_b"], 16))
        st.configure("Sub.TLabel", background=C["bg"], foreground=C["muted"], font=(W.FONTS["ui"], 9))
        st.configure("Panel.TLabel", background=C["panel"], foreground=C["text"], font=(W.FONTS["ui"], 10))
        st.configure("TButton", background=C["card"], foreground=C["text"], padding=(12, 6),
                     font=(W.FONTS["ui"], 9), borderwidth=0)
        st.configure("Accent.TButton", background=C["accent"], foreground=C["accent_fg"],
                     font=(W.FONTS["ui_b"], 10), padding=(16, 8))
        st.map("Accent.TButton", background=[("active", C["accent_hi"]), ("disabled", C["card"])],
               foreground=[("disabled", C["muted"])])
        st.map("TButton", background=[("active", C["accent2"]), ("disabled", C["panel"])],
               foreground=[("active", C["sel_fg"]), ("disabled", C["line"])])
        st.configure("Ghost.TButton", background=C["panel"], foreground=C["text"])
        st.configure("TEntry", fieldbackground=C["card"], foreground=C["text"], insertcolor=C["text"])
        st.configure("TCombobox", fieldbackground=C["card"], foreground=C["text"], background=C["card"])
        st.configure("Treeview", background=C["row"], foreground=C["text"], fieldbackground=C["row"],
                     rowheight=26, font=(W.FONTS["ui"], 9), borderwidth=0)
        st.configure("Treeview.Heading", background=C["card"], foreground=C["muted"],
                     font=(W.FONTS["ui_b"], 8), relief="flat")
        st.map("Treeview", background=[("selected", C["accent2"])], foreground=[("selected", C["sel_fg"])])
        st.configure("Vertical.TScrollbar", background=C["card"], troughcolor=C["panel"])
        st.configure("TNotebook", background=C["bg"], tabmargins=(4, 4, 4, 0))
        st.configure("TNotebook.Tab", background=C["card"], foreground=C["muted"], padding=(14, 6))
        st.map("TNotebook.Tab", background=[("selected", C["panel"])], foreground=[("selected", C["accent"])])
        st.configure("TCheckbutton", background=C["panel"], foreground=C["text"])
        st.configure("Bt.Horizontal.TProgressbar", troughcolor=C["row"], background=C["accent"],
                     bordercolor=C["line"], lightcolor=C["accent"], darkcolor=C["accent"])
        st.configure("Prog.TLabel", background=C["bg"], foreground=C["text"], font=(W.FONTS["ui"], 9))
        self.option_add("*TCombobox*Listbox.background", C["card"])
        self.option_add("*TCombobox*Listbox.foreground", C["text"])

    def _var(self, key, default=""):
        return tk.StringVar(value=self.cfg.get(key, default))

    def _tip(self, widget, key):
        """ツールチップを付けて、試験用に self.tips に覚える。"""
        text = bt_help.TIPS.get(key, "")
        if text:
            W.tip(widget, text)
            self.tips[key] = widget
        return widget

    def _build(self):
        top = ttk.Frame(self)
        top.pack(fill="x", padx=18, pady=(14, 8))
        ttk.Label(top, text=f"{APP_NAME} {APP_VERSION}", style="Head.TLabel").pack(side="left")
        ttk.Label(top, text="  MT5 の連続バックテスト  ·  結果は htm・グラフ・約定CSV・証拠情報",
                  style="Sub.TLabel").pack(side="left", pady=(8, 0))
        self.status = ttk.Label(top, text="待機", style="Sub.TLabel")
        self.status.pack(side="right", pady=(8, 0))
        self._tip(ttk.Button(top, text="？使い方", command=self.help_dialog), "help").pack(side="right", padx=(0, 10))
        self._tip(ttk.Button(top, text="パック作成…", command=self.open_pack_builder), "builder").pack(side="right", padx=(0, 6))

        prog = ttk.Frame(self)
        prog.pack(fill="x", padx=18, pady=(0, 6))
        self.prog_frame = prog
        self.pbar = ttk.Progressbar(prog, mode="determinate", length=280, style="Bt.Horizontal.TProgressbar")
        self.pbar.pack(side="left")
        self.prog_lbl = ttk.Label(prog, text="待機中", style="Prog.TLabel")
        self.prog_lbl.pack(side="left", padx=10)
        self.btn_kill = ttk.Button(prog, text="強制停止", command=self.force_stop, state="disabled")
        self.btn_kill.pack(side="right")
        self._tip(self.btn_kill, "kill")
        self.btn_stop = ttk.Button(prog, text="停止（この1本で）", command=self.request_stop, state="disabled")
        self.btn_stop.pack(side="right", padx=6)
        self._tip(self.btn_stop, "stop")
        self.btn_resume = ttk.Button(prog, text="再開…", command=self.resume_dialog)
        self.btn_resume.pack(side="right")
        self._tip(self.btn_resume, "resume")
        self._tip(ttk.Button(prog, text="設定…", command=self.settings_dialog), "settings").pack(side="right", padx=6)
        self._tip(ttk.Button(prog, text="最初の設定…", command=self.setup_dialog), "setup").pack(side="right")
        self._tip(ttk.Button(prog, text="結果フォルダを開く", command=self.open_output_dir), "open_out").pack(side="right", padx=6)

        body = ttk.Frame(self)
        body.pack(fill="both", expand=True, padx=14, pady=(0, 8))
        # uniform: ジョブ表の列が広くても、左右の幅の比を保つ
        body.columnconfigure(0, weight=11, uniform="body")
        body.columnconfigure(1, weight=14, uniform="body")
        body.rowconfigure(0, weight=1)

        left = ttk.Frame(body, style="Panel.TFrame")
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        right = ttk.Frame(body, style="Panel.TFrame")
        right.grid(row=0, column=1, sticky="nsew")

        self._build_left(left)
        self._build_right(right)

        logf = ttk.Frame(self, style="Panel.TFrame")
        logf.pack(side="bottom", fill="x", padx=14, pady=(0, 12), before=body)
        ttk.Label(logf, text="ログ", style="Muted.TLabel").pack(anchor="w", padx=10, pady=(6, 0))
        self.log = tk.Text(logf, height=6, bg=C["row"], fg=C["muted"], insertbackground=C["text"],
                           relief="flat", font=(W.FONTS["mono"], 8), wrap="word", bd=0)
        self.log.pack(fill="x", padx=10, pady=(4, 10))
        self.log.configure(state="disabled")
        # v2.10: 縦が狭い画面（1366x768 のノートなど）ではログを3行にして、EA・セットの一覧が消えないようにする
        self._log_lines = 6

        def _fit_log(e=None):
            if e is not None and e.widget is not self:
                return
            h = self.winfo_height()
            want = 3 if h < 860 else 6
            if want != self._log_lines:
                self._log_lines = want
                self.log.configure(height=want)
            compact = h < 860   # v2.11: 1280x800 でも EA・セットの一覧を広く
            if compact != getattr(self, "_compact", False):
                self._compact = compact
                for lab, nxt in getattr(self, "_compact_heads", []):
                    if compact:
                        lab.pack_forget()
                    else:
                        lab.pack(anchor="w", before=nxt)
        self.bind("<Configure>", _fit_log, add="+")

    def _build_left(self, p):
        pad = dict(padx=12, pady=3)
        # v2.10: 既定のパスは空（v2.02 までは作者の D:\ic_BT が入っていた）
        self.v_term = self._var("paths.TerminalExe", "")
        self.v_data = self._var("paths.DataFolder", "")
        self.v_sets = self._var("paths.SetsFolder", str(SETS))
        self.v_port = tk.BooleanVar(value=self.cfg.get("paths.Portable", "1") == "1")
        self.v_profile = tk.StringVar(value="")

        prof = ttk.Frame(p, style="Panel.TFrame")
        prof.pack(fill="x", **pad)
        ttk.Label(prof, text="MT5（端末）", style="Muted.TLabel").pack(anchor="w")
        pr = ttk.Frame(prof, style="Panel.TFrame")
        pr.pack(fill="x")
        self.cb_prof = DarkCombo(pr, self.v_profile, width=14)
        self.cb_prof.pack(side="left")
        self.cb_prof.bind("<<ComboboxSelected>>", self._on_profile)
        self._tip(self.cb_prof, "profile")
        self._tip(ttk.Button(pr, text="MT5フォルダを選ぶ", command=self.pick_mt5_folder), "pick_mt5").pack(side="left", padx=6)
        self._tip(ttk.Button(pr, text="探す", command=self.scan_common), "scan").pack(side="left")
        self._tip(ttk.Button(pr, text="端末を保存", command=self.save_profile), "save_profile").pack(side="left", padx=6)

        row = ttk.Frame(p, style="Panel.TFrame")
        row.pack(fill="x", **pad)
        l1 = ttk.Label(row, text="terminal64.exe（MT5 本体）", style="Muted.TLabel")
        l1.pack(anchor="w")
        r2 = ttk.Frame(row, style="Panel.TFrame")
        r2.pack(fill="x")
        self.ent_term = self._tip(dark_entry(r2, self.v_term), "term")
        self.ent_term.pack(side="left", fill="x", expand=True)
        ttk.Button(r2, text="...", width=3, command=self._pick_term).pack(side="left", padx=4)

        r3 = ttk.Frame(p, style="Panel.TFrame")
        r3.pack(fill="x", **pad)
        l2 = ttk.Label(r3, text="データフォルダ（MQL5 がある場所）", style="Muted.TLabel")
        l2.pack(anchor="w")
        r4 = ttk.Frame(r3, style="Panel.TFrame")
        r4.pack(fill="x")
        self._tip(dark_entry(r4, self.v_data), "data").pack(side="left", fill="x", expand=True)
        ttk.Button(r4, text="...", width=3, command=self._pick_data).pack(side="left", padx=4)
        self._tip(dark_check(r4, "Portable", self.v_port), "portable").pack(side="left", padx=6)

        r5 = ttk.Frame(p, style="Panel.TFrame")
        r5.pack(fill="x", **pad)
        l3 = ttk.Label(r5, text="セットフォルダ（.set の置き場所）", style="Muted.TLabel")
        l3.pack(anchor="w")
        r6 = ttk.Frame(r5, style="Panel.TFrame")
        r6.pack(fill="x")
        # v2.10: 縦が狭いときは3つの見出しを隠す（欄にマウスを乗せると説明が出る）
        self._compact_heads = [(l1, r2), (l2, r4), (l3, r6)]
        self._tip(dark_entry(r6, self.v_sets), "sets_dir").pack(side="left", fill="x", expand=True)
        ttk.Button(r6, text="...", width=3, command=self._pick_sets).pack(side="left", padx=4)

        d_from, d_to = core.preset_range("since2018")
        self.v_from = tk.StringVar(value=self.cfg.get("ui.LastFrom") or d_from)
        self.v_to = tk.StringVar(value=self.cfg.get("ui.LastTo") or d_to)
        self.v_tf = tk.StringVar(value=self.cfg.get("ui.LastTF") or "H1")
        self.v_model = tk.StringVar(value=model_to_label(self.cfg.get("tester.Model", "1")))
        self.v_delay = tk.StringVar(value=delay_to_label(self.cfg.get("tester.ExecutionMode", "0")))
        self.v_dep = tk.StringVar(value=self.cfg.get("tester.Deposit", "2000"))
        self.v_cur = tk.StringVar(value=self.cfg.get("tester.Currency", "USD"))
        self.v_lev = tk.StringVar(value=self.cfg.get("tester.Leverage", "100"))
        # v2.02: ジョブごとの通貨・レバ（空 = 全ジョブ共通の「通貨」「レバ」を使う）
        self.v_jcur = tk.StringVar(value="")
        self.v_jlev = tk.StringVar(value="")
        self.v_sym = tk.StringVar(value=self.cfg.get("ui.LastSymbol") or "XAUUSD")
        self.v_label = tk.StringVar(value="")
        self.v_expert = tk.StringVar(value="")
        self.v_set = tk.StringVar(value="")
        self.v_on = tk.BooleanVar(value=True)

        # ---- 全ジョブ共通（空欄のジョブに使う）
        cm = ttk.Frame(p, style="Panel.TFrame")
        cm.pack(fill="x", padx=12, pady=(6, 0))
        ttk.Label(cm, text="全ジョブ共通（ジョブ側が空のときに使う）", style="Muted.TLabel").pack(anchor="w")
        cmr = ttk.Frame(cm, style="Panel.TFrame")
        cmr.pack(fill="x")
        for title, key, var, kind, w in (("遅延", "delay", self.v_delay, "delay", 14),
                                         ("通貨（共通）", "cur", self.v_cur, "entry", 6),
                                         ("レバ（共通）", "lev", self.v_lev, "entry", 6)):
            ttk.Label(cmr, text=title, style="Muted.TLabel").pack(side="left", padx=(0, 3))
            if kind == "delay":
                self.cb_delay = DarkCombo(cmr, var, values=delay_values(var.get()), width=w)
                self.cb_delay.pack(side="left", padx=(0, 10))
                self._tip(self.cb_delay, key)
            else:
                self._tip(dark_entry(cmr, var, width=w), key).pack(side="left", padx=(0, 10))

        # ---- ジョブの条件（追加・更新に使う）
        ttk.Label(p, text="ジョブの条件（「ジョブへ追加」「選択を更新」に使う）", style="Muted.TLabel").pack(anchor="w", padx=12, pady=(6, 0))
        grid = ttk.Frame(p, style="Panel.TFrame")
        grid.pack(fill="x", padx=12, pady=(0, 2))
        for i in range(6):
            grid.columnconfigure(i, weight=(3 if i < 2 else 2), uniform="g")
        specs = [
            (0, 0, "From", "date", self.v_from, "from"),
            (0, 1, "To", "date", self.v_to, "to"),
            (0, 2, "足", "tf", self.v_tf, "tf"),
            (0, 3, "モデル", "model", self.v_model, "model"),
            (0, 4, "証拠金", "entry", self.v_dep, "deposit"),
            (0, 5, "銘柄", "symbol", self.v_sym, "symbol"),
            (1, 0, "ラベル（結果の名前）", "entry2", self.v_label, "label"),
            (1, 2, "通貨（このジョブだけ）", "entry2", self.v_jcur, "jcur"),
            (1, 4, "レバ（このジョブだけ）", "entry2", self.v_jlev, "jlev"),
        ]
        self.cb_tf = None
        self.cb_model = None
        self.cb_sym = None
        self.date_entries = {}
        for r, c, title, kind, var, key in specs:
            f = ttk.Frame(grid, style="Panel.TFrame")
            f.grid(row=r, column=c, columnspan=(2 if kind == "entry2" else 1), sticky="ew", padx=3, pady=2)
            ttk.Label(f, text=title, style="Muted.TLabel").pack(anchor="w")
            if kind == "tf":
                self.cb_tf = DarkCombo(f, var, values=TF_LIST, width=8)
                self.cb_tf.pack(fill="x")
                self._tip(self.cb_tf, key)
            elif kind == "model":
                self.cb_model = DarkCombo(f, var, values=[x[0] for x in MODEL_LABELS], width=12)
                self.cb_model.pack(fill="x")
                self._tip(self.cb_model, key)
            elif kind == "date":
                row = tk.Frame(f, bg=C["panel"])
                row.pack(fill="x")
                e = dark_entry(row, var, width=10)
                e.pack(side="left", fill="x", expand=True)
                self._tip(e, key)
                b = W.IconButton(row, "cal", lambda v=var, w=e: self.pick_date(v, w))
                b.pack(side="left", fill="y")
                e.bind("<FocusOut>", lambda ev, w=e, v=var: self._validate_date(w, v))
                self.date_entries[title] = (e, b)
            elif kind == "symbol":
                self.cb_sym = W.SymbolCombo(f, var, self._symbol_groups(), width=8)
                self.cb_sym.pack(fill="x")
                self._tip(self.cb_sym, key)
            else:
                self._tip(dark_entry(f, var), key).pack(fill="x")

        pr = ttk.Frame(p, style="Panel.TFrame")
        pr.pack(fill="x", padx=15, pady=(0, 2))
        ttk.Label(pr, text="期間", style="Muted.TLabel").grid(row=0, column=0, padx=(0, 6))
        for i, (text, kind) in enumerate(core.PRESETS, start=1):
            self._tip(ttk.Button(pr, text=text, width=1, command=lambda k=kind: self.apply_preset(k)), "preset").grid(
                row=0, column=i, sticky="ew", padx=(0, 4))
            pr.columnconfigure(i, weight=2, uniform="pr")
        self._tip(ttk.Button(pr, text="選んだジョブに反映", width=1, command=self.apply_period_to_selected), "apply_period").grid(
            row=0, column=len(core.PRESETS) + 1, sticky="ew")
        pr.columnconfigure(len(core.PRESETS) + 1, weight=3, uniform="pr")

        bar = ttk.Frame(p, style="Panel.TFrame")
        bar.pack(side="bottom", fill="x", padx=12, pady=(2, 10))
        info = ttk.Frame(p, style="Panel.TFrame")
        info.pack(side="bottom", fill="x", padx=12, pady=(2, 0))

        ea = ttk.Frame(p, style="Panel.TFrame")
        ea.pack(fill="both", expand=True, padx=12, pady=4)
        ea.columnconfigure(0, weight=1, uniform="easet")   # v2.11: 長い名前があっても左右は同じ幅
        ea.columnconfigure(1, weight=1, uniform="easet")
        ea.rowconfigure(2, weight=1, minsize=54)

        h1 = ttk.Frame(ea, style="Panel.TFrame")
        h1.grid(row=0, column=0, sticky="ew")
        ttk.Label(h1, text="EA（MQL5\\Experts の ex5）", style="Muted.TLabel").pack(side="left")
        self._tip(ttk.Button(h1, text="読み直す", command=self.refresh_experts), "ea_reload").pack(side="right")

        h2 = ttk.Frame(ea, style="Panel.TFrame")
        h2.grid(row=0, column=1, sticky="ew", padx=(8, 0))
        ttk.Label(h2, text="セット（.set）", style="Muted.TLabel").pack(side="left")
        self._tip(ttk.Button(h2, text="読み直す", command=self.refresh_sets), "set_reload").pack(side="right")

        self.v_ea_folder = tk.StringVar(value=ALL)
        self.v_ea_q = tk.StringVar(value="")
        self.v_set_folder = tk.StringVar(value=ALL)
        self.v_set_q = tk.StringVar(value="")

        f1 = ttk.Frame(ea, style="Panel.TFrame")
        f1.grid(row=1, column=0, sticky="ew", pady=(2, 0))
        self.cb_ea_folder = DarkCombo(f1, self.v_ea_folder, width=13)
        self.cb_ea_folder.pack(side="left")
        self.cb_ea_folder.bind("<<ComboboxSelected>>", lambda e=None: self._on_folder_pick("ea"))
        self._tip(self.cb_ea_folder, "ea_folder")
        self._tip(dark_entry(f1, self.v_ea_q, width=6), "ea_q").pack(side="left", fill="x", expand=True, padx=(4, 0))
        self.v_ea_q.trace_add("write", lambda *_: self.apply_ea_filter())

        f2 = ttk.Frame(ea, style="Panel.TFrame")
        f2.grid(row=1, column=1, sticky="ew", padx=(8, 0), pady=(2, 0))
        self.cb_set_folder = DarkCombo(f2, self.v_set_folder, width=13)
        self.cb_set_folder.pack(side="left")
        self.cb_set_folder.bind("<<ComboboxSelected>>", lambda e=None: self._on_folder_pick("set"))
        self._tip(self.cb_set_folder, "set_folder")
        self._tip(dark_entry(f2, self.v_set_q, width=6), "set_q").pack(side="left", fill="x", expand=True, padx=(4, 0))
        self.v_set_q.trace_add("write", lambda *_: self.apply_set_filter())

        self.ea_list = tk.Listbox(ea, bg=C["row"], fg=C["text"], selectbackground=C["accent2"],
                                  selectforeground=C["sel_fg"], relief="flat", activestyle="none",
                                  font=(W.FONTS["mono"], 9), highlightthickness=0, height=4, exportselection=False)
        self.ea_list.grid(row=2, column=0, sticky="nsew", pady=4)
        self.ea_list.bind("<<ListboxSelect>>", self._on_ea)
        self._tip(self.ea_list, "ea_list")
        self.ea_empty = tk.Label(ea, text="", bg=C["row"], fg=C["muted"], font=(W.FONTS["ui"], 9),
                                 justify="left", wraplength=220)

        self.set_list = tk.Listbox(ea, bg=C["row"], fg=C["text"], selectbackground=C["accent2"],
                                   selectforeground=C["sel_fg"], relief="flat", activestyle="none",
                                   font=(W.FONTS["ui"], 9), highlightthickness=0, height=4, exportselection=False)
        self.set_list.grid(row=2, column=1, sticky="nsew", padx=(8, 0), pady=4)
        self.set_list.bind("<<ListboxSelect>>", self._on_set)
        self._tip(self.set_list, "set_list")
        self.set_empty = tk.Label(ea, text="", bg=C["row"], fg=C["muted"], font=(W.FONTS["ui"], 9),
                                  justify="left", wraplength=220)
        self._all_eas = []
        self._all_sets = []
        # v2.11: 一覧の行 → 本当の相対名（jobs の expert / set 列に入る値。表示とは別に持つ）
        self._ea_rows: list[str | None] = []
        self._set_rows: list[str | None] = []
        self._folder_map = {"ea": {}, "set": {}}
        self._set_head_cache: dict = {}
        self._set_filter_ea = ""          # セットを絞る EA（相対名）。空なら絞らない
        self.v_set_all = tk.BooleanVar(value=False)
        self.ea_where = ttk.Label(ea, text="", style="Muted.TLabel")
        self.ea_where.grid(row=3, column=0, sticky="w")
        sf = ttk.Frame(ea, style="Panel.TFrame")
        sf.grid(row=3, column=1, sticky="ew", padx=(8, 0))
        self.set_where = ttk.Label(sf, text="", style="Muted.TLabel")
        self.set_where.pack(side="left")
        self.btn_set_all = ttk.Button(sf, text="全部のセットを表示", command=self.toggle_set_all)
        self._tip(self.btn_set_all, "set_all")
        for lb, kind in ((self.ea_list, "ea"), (self.set_list, "set")):
            lb.bind("<Motion>", lambda e, k=kind: self._list_hover(k, e), add="+")

        self._tip(dark_check(bar, "この行をON", self.v_on), "on").pack(side="left")
        self.pick_info = ttk.Label(info, text="選んだ EA: —  セット: —", style="Muted.TLabel")
        self.pick_info.pack(side="left")
        self._tip(ttk.Button(bar, text="ジョブへ追加", command=self.add_job), "add").pack(side="left", padx=4)
        self._tip(ttk.Button(bar, text="選択を更新", command=self.update_job), "update").pack(side="left")
        self._tip(ttk.Button(bar, text="画面の値を保存", command=self.save_config), "save").pack(side="right")

    def _build_right(self, p):
        ttk.Label(p, text="ジョブ（Ctrl+クリックで複数 / Ctrl+A で全部）", style="Muted.TLabel").pack(anchor="w", padx=12, pady=(10, 2))

        # ドロップエリア（tkinterdnd2 があるときだけ有効。登録はジョブ表の直後）
        drop_txt = ("ここ（ジョブ表のどこでも）に zip / jobs.csv / .set をドロップできます" if HAS_DND
                    else "ドロップは使えません（pip install tkinterdnd2 で使えます）。下の［取り込む］を使ってください")
        self.drop_label = ttk.Label(p, text=drop_txt, style="Muted.TLabel")
        self.drop_label.pack(anchor="w", padx=12, pady=(0, 2))

        so = ttk.Frame(p, style="Panel.TFrame")
        so.pack(fill="x", padx=12, pady=(0, 2))
        self.sess_lbl = ttk.Label(so, text="", style="Muted.TLabel")
        self.sess_lbl.pack(side="left")
        self.btn_sess_clear = ttk.Button(so, text="解除", command=self.clear_session)
        self._tip(self.btn_sess_clear, "sess_clear")
        self._update_session_label()

        # v2.10: モデル・証拠金 列を足した（メッセージ列の前。通貨・レバの位置は v2.02 のまま）
        cols = ("on", "st", "label", "expert", "set", "symbol", "tf", "from", "to", "cur", "lev", "model", "dep", "msg")
        tf_ = ttk.Frame(p, style="Panel.TFrame")
        tf_.pack(fill="both", expand=True, padx=12, pady=4)
        self.tree_frame = tf_
        self.tree = ttk.Treeview(tf_, columns=cols, show="headings", selectmode="extended", height=10)
        heads = {"on": "ON", "st": "状態", "label": "ラベル", "expert": "EA", "set": "セット",
                 "symbol": "銘柄", "tf": "足", "from": "From", "to": "To", "cur": "通貨", "lev": "レバ",
                 "model": "モデル", "dep": "証拠金", "msg": "メッセージ"}
        widths = {"on": 30, "st": 70, "label": 150, "expert": 120, "set": 120, "symbol": 70, "tf": 36,
                  "from": 76, "to": 76, "cur": 42, "lev": 40, "model": 70, "dep": 64, "msg": 320}
        for c in cols:
            self.tree.heading(c, text=heads[c])
            self.tree.column(c, width=widths[c], anchor="w", stretch=(c == "msg"))
        xs = ttk.Scrollbar(tf_, orient="horizontal", command=self.tree.xview)
        ys = ttk.Scrollbar(tf_, orient="vertical", command=self.tree.yview)
        self.tree.configure(xscrollcommand=xs.set, yscrollcommand=ys.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        ys.grid(row=0, column=1, sticky="ns")
        xs.grid(row=1, column=0, sticky="ew")
        tf_.rowconfigure(0, weight=1)
        tf_.columnconfigure(0, weight=1)
        self._tip(self.tree, "tree")
        self._tag_colors()
        self.tree.bind("<<TreeviewSelect>>", self._on_job_sel)
        self.tree.bind("<Control-a>", self.select_all_jobs)
        self.tree.bind("<Delete>", lambda e: self.del_job())
        # 空のときの案内（ジョブ表の上に重ねる）
        self.jobs_empty = tk.Label(tf_, bg=C["row"], fg=C["muted"], font=(W.FONTS["ui"], 10), justify="center",
                                   text=("ジョブがまだありません。\n\n"
                                         + ("ここに zip（パック）/ jobs.csv / .set をドロップするか、\n" if HAS_DND else "")
                                         + "下の［取り込む］、上の［パック作成…］、\n"
                                           "または左で EA とセットを選んで［ジョブへ追加］"))
        # 選んだ行のメッセージ全文（長いメッセージが列で切れても読めるように）
        self.msg_detail = tk.Label(p, text="", bg=C["panel"], fg=C["muted"], font=(W.FONTS["ui"], 9),
                                   anchor="w", justify="left", wraplength=640)
        self.msg_detail.pack(fill="x", padx=12)

        # ドロップはラベルだけでなく、ジョブ表と右側パネル全体でも受け付ける
        if HAS_DND:
            try:
                self._bind_drop_target(self.drop_label)
                self._bind_drop_target(self.tree)
                self._bind_drop_target(self.jobs_empty)
                self._bind_drop_target(p)
            except Exception as e:
                self._log(f"DnD登録失敗  {e}")

        jb = ttk.Frame(p, style="Panel.TFrame")
        jb.pack(fill="x", padx=12, pady=(0, 6))
        # v2.10: 幅が狭くても文字が切れないよう、6つを同じ幅で並べる
        for i, (text, cmd, key) in enumerate((("ON切替", self.toggle_on, "toggle"), ("複製", self.dup_job, "dup"),
                                              ("選択削除", self.del_job, "del"), ("全部削除", self.del_all_jobs, "del_all"),
                                              ("取り込む", self.import_pack, "import"), ("事前チェック", self.check_jobs, "check"))):
            self._tip(ttk.Button(jb, text=text, command=cmd, width=1), key).grid(row=0, column=i, sticky="ew",
                                                                              padx=(0 if i == 0 else 3, 0))
            jb.columnconfigure(i, weight=1, uniform="jb")
        jb2 = ttk.Frame(p, style="Panel.TFrame")
        jb2.pack(fill="x", padx=12, pady=(0, 6))
        ttk.Label(jb2, text="実行の前に事前チェックが自動で走ります", style="Muted.TLabel").pack(side="left")
        self._tip(ttk.Button(jb2, text="選択を実行", style="Accent.TButton", command=lambda: self.run_jobs(False)), "run_sel").pack(side="right")
        self._tip(ttk.Button(jb2, text="ONを全部実行", style="Accent.TButton", command=lambda: self.run_jobs(True)), "run_on").pack(side="right", padx=6)

        self.res_lbl = ttk.Label(p, text="最近の結果（セッション）", style="Muted.TLabel")
        self.res_lbl.pack(anchor="w", padx=12, pady=(6, 2))
        self.res = tk.Listbox(p, bg=C["row"], fg=C["text"], selectbackground=C["accent2"],
                              selectforeground=C["sel_fg"], relief="flat", activestyle="none",
                              font=(W.FONTS["ui"], 9), highlightthickness=0, selectmode="extended", height=4)
        self.res.pack(fill="both", expand=False, padx=12, pady=4)
        self._tip(self.res, "res_list")
        self.res.bind("<Double-Button-1>", self._open_selected_session)

        rb = ttk.Frame(p, style="Panel.TFrame")
        rb.pack(fill="x", padx=12, pady=(0, 10))
        self._tip(ttk.Button(rb, text="読み直す", command=self.refresh_results), "res_reload").pack(side="left")
        self._tip(ttk.Button(rb, text="フォルダ", command=self.open_result_dir), "res_dir").pack(side="left", padx=4)
        self._tip(ttk.Button(rb, text="選択を表示", command=self.reveal_selected), "res_reveal").pack(side="left")
        self._tip(ttk.Button(rb, text="結果一覧", style="Accent.TButton", command=self.open_results), "res_window").pack(side="left", padx=8)
        self._tip(ttk.Button(rb, text="選択をzip", command=self.zip_selected), "res_zip").pack(side="right")
        # v2.10: 縦が狭くても下のボタン（実行・結果一覧など）が消えないよう、ジョブ表より下の部品を先に場所取りする。
        # 足りないときに縮むのはジョブ表だけ（見た目の並びは同じ）。
        slaves = p.pack_slaves()
        holder = next((w for w in slaves if str(self.tree).startswith(str(w) + ".")), None)
        if holder is not None:
            below = slaves[slaves.index(holder) + 1:]
            infos = []
            for w in below:
                info = w.pack_info()
                info.pop("in", None)
                infos.append((w, info))
                w.pack_forget()
            anchor_w = slaves[0]
            for w, info in reversed(infos):
                info["side"] = "bottom"
                w.pack(before=anchor_w, **info)

    # ---------- data ----------
    def data_folder(self) -> Path:
        v = self.v_data.get().strip()
        # v2.10: 未設定なら存在しないパス（v2.02 までは作者の D:\ic_BT を仮に使っていた）
        return Path(v) if v else ROOT / "_データフォルダ未設定_"

    def _set_folder_values(self, kind: str, items: list[str]):
        """v2.11: どの深さのフォルダも選べる。コンボには字下げした名前、絞り込みには相対パスを使う。"""
        cb, var = (self.cb_ea_folder, self.v_ea_folder) if kind == "ea" else (self.cb_set_folder, self.v_set_folder)
        old = self._folder_value(kind)
        choices = folder_choices(items)
        m = {}
        for disp, val in choices:
            m[disp] = val
        for disp, val in choices:        # 選んだあとの短い表示（字下げなし）でも引けるように
            short = disp.replace("　", "").replace("└ ", "")
            m.setdefault(short, val)
        self._folder_map[kind] = m
        cb["values"] = [d for d, _ in choices]
        vals = {v for _, v in choices}
        if old in vals:
            self._show_folder(kind, old)
        else:
            var.set(ALL)

    def _folder_value(self, kind: str) -> str:
        var = self.v_ea_folder if kind == "ea" else self.v_set_folder
        v = var.get()
        return self._folder_map.get(kind, {}).get(v, v)

    def _show_folder(self, kind: str, folder: str):
        var = self.v_ea_folder if kind == "ea" else self.v_set_folder
        disp = next((d for d, v in self._folder_map[kind].items() if v == folder and "└" not in d and "　" not in d), folder)
        var.set(disp)

    def _on_folder_pick(self, kind: str):
        f = self._folder_value(kind)
        self._show_folder(kind, f)       # 字下げを外して、入る幅で見せる
        cb = self.cb_ea_folder if kind == "ea" else self.cb_set_folder
        tipw = getattr(cb, "_bt_tooltip", None)
        if tipw is not None:
            tipw.text = bt_help.TIPS.get(kind + "_folder", "") + (f"\n\nいま: {f}" if f not in (ALL, ROOT_FOLDER) else "")
        (self.apply_ea_filter if kind == "ea" else self.apply_set_filter)()

    def refresh_experts(self):
        items = scan_experts(self.data_folder())
        self._all_eas = items
        self._set_folder_values("ea", items)
        self.apply_ea_filter()
        if self.v_data.get().strip():
            self._log(f"EA {len(items)} 件  {self.data_folder() / 'MQL5' / 'Experts'}")
        else:
            self._log("EA 0 件（データフォルダが未設定です → 上の［最初の設定…］か［MT5フォルダを選ぶ］）")
        self._update_empty_hints()
        if getattr(self, "cb_sym", None) is not None:
            self.cb_sym.set_groups(self._symbol_groups())

    def _symbol_groups(self):
        groups = core.parse_symbol_groups(self.cfg.get("ui.SymbolGroups", "")) or list(core.SYMBOL_GROUPS_DEFAULT)
        try:
            hist = core.scan_history_symbols(self.data_folder())
        except Exception:
            hist = []
        if hist:
            groups = groups + [("履歴あり（この端末）", hist)]
        return groups

    def pick_date(self, var, widget):
        self._date_pop = W.DatePopup(self, var, anchor=widget, parse=core.parse_date, fmt=core.fmt_date,
                                     on_pick=lambda d: self._validate_date(widget, var))
        return self._date_pop

    def _validate_date(self, widget, var) -> bool:
        txt = var.get().strip()
        d = core.parse_date(txt)
        if d:
            if txt != core.fmt_date(d):
                var.set(core.fmt_date(d))
            widget.configure(highlightbackground=C["line"])
            return True
        widget.configure(highlightbackground=C["bad"])
        if txt:
            self._log(f"日付の書き方が違います: {txt}（YYYY.MM.DD）")
        return False

    def apply_preset(self, kind: str):
        a, b = core.preset_range(kind)
        self.v_from.set(a)
        self.v_to.set(b)
        for e, _ in self.date_entries.values():
            e.configure(highlightbackground=C["line"])
        self._log(f"期間  {a} 〜 {b}")

    def apply_period_to_selected(self):
        if self._guard_busy():
            return
        ids = self.selected_job_indices()
        if not ids:
            messagebox.showinfo(APP_NAME, "期間を変えたいジョブを、ジョブ表でクリックして選んでください（Ctrl+クリックで複数）")
            return
        a, b = core.parse_date(self.v_from.get()), core.parse_date(self.v_to.get())
        if not a or not b or a > b:
            messagebox.showerror(APP_NAME, "From / To を YYYY.MM.DD で、From ≦ To にしてください")
            return
        for i in ids:
            self.jobs[i]["from"], self.jobs[i]["to"] = core.fmt_date(a), core.fmt_date(b)
        save_jobs(self.jobs)
        self.refresh_jobs()
        self.tree.selection_set(*[str(i) for i in ids])
        self._log(f"期間を反映  {len(ids)} 件  {core.fmt_date(a)} 〜 {core.fmt_date(b)}")

    def apply_ea_filter(self):
        """v2.11: 名前を先に、フォルダは後ろに短く出す（名前が切れないように）。本当の相対名は _ea_rows に持つ。"""
        self.ea_list.delete(0, "end")
        folder = self._folder_value("ea")
        shown = [x for x in getattr(self, "_all_eas", []) if pass_filter(x, folder, self.v_ea_q.get())]
        shown.sort(key=lambda x: (x.replace("\\", "/").split("/")[-1].lower(), x.lower()))
        self._ea_rows = list(shown)
        pad = min(32, max((len(x.replace("\\", "/").split("/")[-1]) for x in shown), default=0))
        for x in shown:
            self.ea_list.insert("end", list_label(x, folder, pad))
            if x == self.v_expert.get():
                self.ea_list.selection_set("end")
        if hasattr(self, "ea_where"):
            _sf = short_folder(folder, 1)
            _sf = _sf if len(_sf) <= 18 else _sf[:15] + "..."
            where = "" if folder in (ALL, ROOT_FOLDER) else f"{_sf} の中  "
            self.ea_where.configure(text=f"{where}{len(shown)} / {len(self._all_eas)} 件")

    def sets_folder(self) -> Path:
        p = Path(self.v_sets.get().strip() or str(SETS))
        return p if p.is_dir() else SETS

    def refresh_sets(self):
        items = sorted(scan_sets(self.sets_folder()), key=str.lower)
        self._all_sets = items
        self._set_folder_values("set", items)
        self.apply_set_filter()
        self._log(f"セット {len(items)} 件  {self.sets_folder()}")
        self._update_empty_hints()

    def set_header_ea(self, rel: str) -> str:
        """.set の2行目の見出し（… for testing/optimizing <EA> expert advisor）の EA 名。日付つきで覚えておく。"""
        p = self.sets_folder() / rel
        try:
            st = p.stat()
        except OSError:
            return ""
        key = (str(p), st.st_mtime, st.st_size)
        hit = self._set_head_cache.get(rel)
        if hit and hit[0] == key:
            return hit[1]
        try:
            import pack_core
            with p.open("rb") as f:
                head = f.read(4096)      # 見出しは最初の数行だけ
            ea = pack_core.parse_set(head, p.name).header_ea
        except Exception:
            ea = ""
        self._set_head_cache[rel] = (key, ea)
        return ea

    def set_ea_map(self) -> dict:
        """{セットの相対パス: EA 名}（v2.13）。見出しに EA が無いセット用。
        ① jobs.csv の expert 列（set 列が指すセット。同じセットを違う EA に使っていたら使わない）
        ② sets/packs/<パック名>/_ea_index.json（取り込み・登録のときに書く）。①より優先。"""
        sets_dir = self.sets_folder()
        all_sets = list(getattr(self, "_all_sets", []))
        low = {x.lower(): x for x in all_sets}
        by_name: dict[str, list[str]] = {}
        for x in all_sets:
            if not x.startswith(core.PACKS_SUBDIR + "/"):
                by_name.setdefault(x.split("/")[-1].lower(), []).append(x)
        seen: dict[str, set] = {}
        for j in getattr(self, "jobs", []):
            ex = core.ea_base_name(j.get("expert", ""))
            raw = (j.get("set", "") or "").strip().replace("\\", "/")
            if not ex or not raw:
                continue
            rel = low.get(raw.lower())
            if rel is None:
                hit = by_name.get(raw.split("/")[-1].lower(), [])
                rel = hit[0] if len(hit) == 1 else None   # resolve_set と同じ: 名前だけは1件のときだけ
            if rel:
                seen.setdefault(rel, set()).add(j.get("expert", "").strip())
        out = {k: next(iter(v)) for k, v in seen.items() if len(v) == 1}
        out.update(core.read_all_ea_indexes(sets_dir))
        return out

    def sets_for_ea(self, expert: str, items: list[str]) -> tuple[list[str], list[str], list[str]]:
        """(この EA のセット, どの EA か分からないセット, ほかの EA のセット)（v2.11）。"""
        e = (expert or "").replace("\\", "/")
        base = e.split("/")[-1]
        parent = e.split("/")[-2] if "/" in e else ""
        bases = set()
        for x in getattr(self, "_all_eas", []):
            parts = x.replace("\\", "/").split("/")
            bases.add(parts[-1])
            if len(parts) > 1:
                bases.add(parts[-2])
        mine, unknown, other = [], [], []
        ea_map = self.set_ea_map()
        for x in items:
            r = set_ea_match(x, self.set_header_ea(x), base, parent, sorted(bases), ea_map.get(x, ""))
            (mine if r == "match" else unknown if r == "unknown" else other).append(x)
        return mine, unknown, other

    def apply_set_filter(self):
        """v2.11: EA を選ぶと、その EA のセットだけ（見出し → ファイル名・フォルダ名で判定）。
        どの EA か分からないセットは、下に「EA が分からないセット」として薄く出す（ほかの EA のものは隠す）。
        ［全部のセットを表示］で絞り込みをやめる。"""
        self.set_list.delete(0, "end")
        folder = self._folder_value("set")
        shown = [x for x in getattr(self, "_all_sets", []) if pass_filter(x, folder, self.v_set_q.get())]
        shown.sort(key=lambda x: (x.replace("\\", "/").split("/")[-1].lower(), x.lower()))
        ea = self._set_filter_ea
        rows: list[str | None] = []
        if ea and not self.v_set_all.get():
            mine, unknown, other = self.sets_for_ea(ea, shown)
            for x in mine:
                rows.append(x)
                self.set_list.insert("end", list_label(x, folder))
            if unknown:
                rows.append(None)
                self.set_list.insert("end", f"── EA が分からないセット（{len(unknown)}）──")
                self.set_list.itemconfigure("end", fg=C["head"], selectbackground=C["row"], selectforeground=C["head"])
                for x in unknown:
                    rows.append(x)
                    self.set_list.insert("end", list_label(x, folder))
                    self.set_list.itemconfigure("end", fg=C["muted"])
            if other:   # 隠したことが分かるように、いちばん下に1行（選べない）
                rows.append(None)
                self.set_list.insert("end", f"（ほかの EA のセット {len(other)} 件は隠しています）")
                self.set_list.itemconfigure("end", fg=C["muted"], selectbackground=C["row"], selectforeground=C["muted"])
            msg = f"この EA {len(mine)} 件"
            btn = "全部のセットを表示"
        else:
            for x in shown:
                rows.append(x)
                self.set_list.insert("end", list_label(x, folder))
            msg = f"{len(shown)} / {len(getattr(self, '_all_sets', []))} 件"
            btn = "この EA のセットだけ" if ea else ""
        self._set_rows = rows
        for k, x in enumerate(rows):
            if x is not None and x == self.v_set.get():
                self.set_list.selection_set(k)
        if hasattr(self, "set_where"):
            self.set_where.configure(text=msg)
            if btn:
                self.btn_set_all.configure(text=btn)
                if not self.btn_set_all.winfo_manager():
                    self.btn_set_all.pack(side="right", before=self.set_where)   # 文が長くてもボタンが先に場所を取る
            else:
                self.btn_set_all.pack_forget()

    def toggle_set_all(self):
        self.v_set_all.set(not self.v_set_all.get())
        self.apply_set_filter()

    def filter_sets_for(self, expert: str):
        """セットの一覧を、この EA のものに絞る（空なら絞らない）。"""
        self._set_filter_ea = expert or ""
        self.apply_set_filter()

    def _list_hover(self, kind: str, event):
        """一覧の行にマウスを乗せると、説明の小窓に本当の場所（相対パス）を出す。"""
        lb = self.ea_list if kind == "ea" else self.set_list
        rows = self._ea_rows if kind == "ea" else self._set_rows
        tipw = getattr(lb, "_bt_tooltip", None)
        if tipw is None:
            return
        k = lb.nearest(event.y)
        if k < 0 or k >= len(rows) or getattr(lb, "_hover_k", None) == k:
            return
        lb._hover_k = k
        rel = rows[k]
        base = bt_help.TIPS.get(kind + "_list", "")
        if rel is None:
            tipw.text = "見出しも名前もフォルダも、どの EA のものか分からないセットです。この EA に使えるかもしれないので残しています"
        elif kind == "ea":
            tipw.text = f"MQL5\\Experts\\{rel.replace('/', chr(92))}.ex5\n\n{base}"
        else:
            head = self.set_header_ea(rel)
            tipw.text = f"{rel.replace('/', chr(92))}" + (f"\n見出しの EA: {head}" if head else "\n見出しに EA 名なし") + f"\n\n{base}"
        tipw.hide()
        tipw._enter()

    def _tag_colors(self):
        col = {core.ST_WAIT: C["muted"], core.ST_RUN: C["run"], core.ST_DONE: C["ok"], core.ST_WARN: C["warn"],
               core.ST_ERROR: C["bad"], core.ST_SKIP: C["bad"], core.ST_STOPPED: C["warn"], "chk_ok": C["ok"],
               "chk_warn": C["warn"]}
        for k, v in col.items():
            self.tree.tag_configure(k, foreground=v)
        self.tree.tag_configure(core.ST_RUN, foreground=C["run"], background=C["card"])

    def refresh_jobs(self):
        sel = self.tree.selection()
        for i in self.tree.get_children():
            self.tree.delete(i)
        for idx, j in enumerate(self.jobs):
            st, msg = self.job_state.get(idx, ("", ""))
            self.tree.insert("", "end", iid=str(idx), tags=(st,) if st else (), values=(
                "●" if j.get("enabled") == "1" else "○",
                STATE_TEXT.get(st, st),
                j.get("label", ""),
                j.get("expert", ""),
                j.get("set", ""),
                j.get("symbol", ""),
                j.get("tf", ""),
                j.get("from", ""),
                j.get("to", ""),
                j.get("currency", "") or "共通",
                j.get("leverage", "") or "共通",
                model_to_label(j.get("model", "1")) if j.get("model") else "",
                j.get("deposit", ""),
                msg,
            ))
        keep = [x for x in sel if self.tree.exists(x)]
        if keep:
            self.tree.selection_set(*keep)
        self._update_empty_hints()

    def _update_empty_hints(self):
        """空の表・一覧の上に、何をすればいいかを重ねて出す（v2.10）。"""
        jl = getattr(self, "jobs_empty", None)
        if jl is not None:
            if self.jobs:
                jl.place_forget()
            else:
                jl.place(relx=0.5, rely=0.45, anchor="center")
        el = getattr(self, "ea_empty", None)
        if el is not None:
            if getattr(self, "_all_eas", None):
                el.place_forget()
            else:
                if not self.v_data.get().strip():
                    el.configure(text="EA が 0 件です。\nデータフォルダが未設定です。\n上の［最初の設定…］で MT5 を選んでください")
                else:
                    el.configure(text="EA が 0 件です。\nex5 を <データフォルダ>\\MQL5\\Experts に\n置いて［読み直す］")
                el.place(in_=self.ea_list, relx=0.5, rely=0.5, anchor="center")
        sl = getattr(self, "set_empty", None)
        if sl is not None:
            if getattr(self, "_all_sets", None):
                sl.place_forget()
            else:
                sl.configure(text="セットが 0 件です。\n.set を［取り込む］か、\nセットフォルダに置いて［読み直す］")
                sl.place(in_=self.set_list, relx=0.5, rely=0.5, anchor="center")

    def _set_state(self, idx, st, msg=""):
        if idx is None:
            return
        self.job_state[idx] = (st, msg)
        if self.tree.exists(str(idx)):
            vals = list(self.tree.item(str(idx), "values"))
            vals[1] = STATE_TEXT.get(st, st)
            vals[MSG_COL] = msg
            self.tree.item(str(idx), values=vals, tags=(st,) if st else ())
            if st == core.ST_RUN:
                self.tree.see(str(idx))

    def _guard_busy(self) -> bool:
        if self.busy:
            messagebox.showinfo(APP_NAME, "実行中はジョブを変えられません。\n終わるまで待つか、上の［停止（この1本で）］で止めてからにしてください")
            return True
        return False

    def refresh_results(self):
        """最近のセッション（新しい順）＋いつもの場所を一覧に出す。"""
        self.res.delete(0, "end")
        self._res_paths = []
        if hasattr(self, "res_lbl"):
            self.res_lbl.configure(text="最近の結果（セッション。ダブルクリックで結果一覧）")
        entries = []
        if SESS_DIR.is_dir():
            entries = sorted((d for d in SESS_DIR.iterdir() if d.is_dir()),
                             key=lambda d: d.stat().st_mtime, reverse=True)
        for d in entries[:50]:
            ts = datetime.fromtimestamp(d.stat().st_mtime).strftime("%m-%d %H:%M")
            self.res.insert("end", f"{d.name}    {ts}")
            self._res_paths.append(d)
        self.res.insert("end", "いつもの場所（Reports\\QA）")
        self._res_paths.append(QA_DIR)

    def _open_selected_session(self, _=None):
        sel = self._selected_sessions()
        if sel and sel[0].parent == SESS_DIR:
            self.open_results(sel[0].name)
        else:
            self.open_results(None)

    def _rel(self, p: Path) -> str:
        try:
            return str(Path(p).resolve().relative_to(ROOT.resolve()))
        except ValueError:
            return str(p)

    def selected_job_index(self) -> int | None:
        ids = self.selected_job_indices()
        return ids[0] if ids else None

    def selected_job_indices(self) -> list[int]:
        out = []
        for s in self.tree.selection():
            try:
                out.append(int(s))
            except ValueError:
                continue
        return sorted(set(out))

    def select_all_jobs(self, _=None):
        self.tree.selection_set(self.tree.get_children())
        return "break"

    def _on_ea(self, _=None):
        s = self.ea_list.curselection()
        if s and s[0] < len(self._ea_rows):
            self.v_expert.set(self._ea_rows[s[0]])     # 表示ではなく本当の相対名（v2.10 と同じ値）
            self._sync_pick_label()
            self.filter_sets_for(self._ea_rows[s[0]])

    def _on_set(self, _=None):
        s = self.set_list.curselection()
        if s and s[0] < len(self._set_rows) and self._set_rows[s[0]] is None:   # 区切りの行
            self.set_list.selection_clear(0, "end")
            return
        if s and s[0] < len(self._set_rows):
            self.v_set.set(self._set_rows[s[0]])
            stem = Path(self.v_set.get()).name
            if stem.lower().endswith(".set"):
                stem = stem[:-4]
            self.v_label.set(stem.replace(" ", "_"))
            self._sync_pick_label()

    def _sync_pick_label(self):
        ea = Path(str(self.v_expert.get()).replace("\\", "/")).name or "—"
        st = Path(str(self.v_set.get()).replace("\\", "/")).name or "—"
        if hasattr(self, "pick_info"):
            self.pick_info.configure(text=f"選んだ EA: {ea}  セット: {st}")

    def _on_job_sel(self, _=None):
        i = self.selected_job_index()
        if i is None or i >= len(self.jobs):
            return
        j = self.jobs[i]
        # v2.10: 一覧の選択は消す（前に選んだ EA・セットで「選択を更新」が書き換えないように）
        try:
            self.ea_list.selection_clear(0, "end")
            self.set_list.selection_clear(0, "end")
        except tk.TclError:
            pass
        st, msg = self.job_state.get(i, ("", ""))
        if hasattr(self, "msg_detail"):
            self.msg_detail.configure(text=(f"{j.get('label', '')}: {msg}" if msg else ""),
                                      foreground=C["bad"] if st in (core.ST_ERROR, core.ST_SKIP) else C["muted"])
        self.v_on.set(j.get("enabled") == "1")
        self.v_label.set(j.get("label", ""))
        self.v_expert.set(j.get("expert", ""))
        self.v_set.set(j.get("set", ""))
        self.v_sym.set(j.get("symbol", ""))
        self.v_tf.set(j.get("tf", "H1"))
        self.v_from.set(j.get("from", ""))
        self.v_to.set(j.get("to", ""))
        self.v_model.set(model_to_label(j.get("model", "1")))
        self.v_dep.set(j.get("deposit", "2000"))
        self.v_jcur.set(j.get("currency", ""))
        self.v_jlev.set(j.get("leverage", ""))
        self._sync_pick_label()

    def _job_from_form(self) -> dict:
        # v2.10: 一覧のクリック（_on_ea / _on_set）で欄に入れたものだけを使う。
        # v2.02 は、ここで一覧に残っていた選択を読み直してラベルまで書き換えていた。
        expert = self.v_expert.get().strip()
        if expert.lower().endswith(".ex5"):
            expert = expert[:-4]
        expert = expert.replace("/", "\\")
        return {
            "enabled": "1" if self.v_on.get() else "0",
            "label": self.v_label.get().strip().replace(" ", "_"),
            "expert": expert,
            "set": self.v_set.get().strip(),
            "symbol": self.v_sym.get().strip(),
            "tf": self.v_tf.get().strip() or "H1",
            "from": self.v_from.get().strip(),
            "to": self.v_to.get().strip(),
            "model": model_to_code(self.v_model.get()),
            "deposit": self.v_dep.get().strip() or "2000",
            # 空なら空のまま（画面の既定）。jpy → JPY、1:100 → 100 に整える。変な値はそのまま残して事前チェックで赤くする
            "currency": core.norm_currency(self.v_jcur.get()) or self.v_jcur.get().strip(),
            "leverage": core.norm_leverage(self.v_jlev.get()) or self.v_jlev.get().strip(),
        }

    def add_job(self):
        if self._guard_busy():
            return
        j = self._job_from_form()
        if not j["label"] or not j["expert"] or not j["set"]:
            miss = [n for n, v in (("ラベル", j["label"]), ("EA", j["expert"]), ("セット", j["set"])) if not v]
            messagebox.showinfo(APP_NAME, f"{'・'.join(miss)} が空です。\n左の EA 一覧とセット一覧をクリックして選んでください"
                                           "（セットを選ぶとラベルの候補も入ります）")
            return
        self.jobs.append(j)
        save_jobs(self.jobs)
        self.refresh_jobs()
        self._log(f"追加  {j['label']}")

    def update_job(self):
        if self._guard_busy():
            return
        i = self.selected_job_index()
        if i is None:
            return
        old = dict(self.jobs[i])
        new = self._job_from_form()
        self.jobs[i] = new
        save_jobs(self.jobs)
        self.refresh_jobs()
        self.tree.selection_set(str(i))
        diff = [f"{k} {old.get(k, '') or '空'}→{new.get(k, '') or '空'}" for k in JOB_FIELDS
                if (old.get(k, "") or "") != (new.get(k, "") or "")]
        self._log(f"更新  {new['label']}  " + (" / ".join(diff) if diff else "（変わった項目なし）"))

    def toggle_on(self):
        if self._guard_busy():
            return
        ids = self.selected_job_indices()
        if not ids:
            return
        for i in ids:
            self.jobs[i]["enabled"] = "0" if self.jobs[i].get("enabled") == "1" else "1"
        save_jobs(self.jobs)
        self.refresh_jobs()
        self.tree.selection_set(*[str(i) for i in ids])

    def dup_job(self):
        if self._guard_busy():
            return
        i = self.selected_job_index()
        if i is None:
            return
        j = dict(self.jobs[i])
        j["label"] = j["label"] + "_copy"
        self.jobs.insert(i + 1, j)
        save_jobs(self.jobs)
        self.refresh_jobs()

    def del_job(self):
        if self._guard_busy():
            return
        ids = self.selected_job_indices()
        if not ids:
            return
        names = [self.jobs[i]["label"] for i in ids]
        if len(ids) > 1:
            if not messagebox.askyesno(APP_NAME, f"{len(ids)} 件消す？"):
                return
        for i in reversed(ids):
            del self.jobs[i]
        self.job_state = {}
        save_jobs(self.jobs)
        self.refresh_jobs()
        self._log("削除  " + ", ".join(names[:8]) + ("…" if len(names) > 8 else ""))

    def del_all_jobs(self):
        if self._guard_busy():
            return
        if not self.jobs:
            return
        if not messagebox.askyesno(APP_NAME, f"ジョブ {len(self.jobs)} 本を全部消しますか？\n（消す前のジョブ表は jobs_backup に残します）"):
            return
        n = len(self.jobs)
        bk = backup_jobs(self.jobs, "del_all")
        self.jobs = []
        self.job_state = {}
        save_jobs(self.jobs)
        self.refresh_jobs()
        self._log(f"全部削除  {n} 件" + (f"（前のジョブ表は {self._rel(bk)}）" if bk else ""))

    def _confirm_replace(self, new_rows: list[dict], source: str) -> bool:
        """ジョブ表を置き換える前に確認して、いまのジョブ表を jobs_backup に残す（v2.10）。"""
        if not self.jobs or not new_rows:
            return True
        same = [{k: j.get(k, "") for k in JOB_FIELDS} for j in self.jobs] == \
               [{k: j.get(k, "") for k in JOB_FIELDS} for j in new_rows]
        if same:
            return True
        if not messagebox.askyesno(
                APP_NAME,
                f"いまのジョブ表（{len(self.jobs)} 本）を、{source} の {len(new_rows)} 本に置き換えます。\n"
                "前のジョブ表は jobs_backup フォルダに残します（戻したいときは「取り込む」で読み込めます）。\n\n"
                "置き換えますか？"):
            self._log(f"置き換えをやめました  {source}")
            return False
        bk = backup_jobs(self.jobs, "replace")
        if bk:
            self._log(f"前のジョブ表を残しました  {self._rel(bk)}")
        return True

    def import_pack(self):
        """jobs.csv / .set / zip を取り込む。zipは archive/ にコピーして残す。"""
        if self._guard_busy():
            return
        paths = filedialog.askopenfilenames(
            title="ジョブとセットを取り込む（zip / jobs.csv / .set）",
            filetypes=[
                ("Pack", "*.zip *.csv *.set"),
                ("Zip", "*.zip"),
                ("CSV", "*.csv"),
                ("Set", "*.set"),
                ("All", "*.*"),
            ],
        )
        if not paths:
            return
        for raw in paths:
            self._import_one(Path(raw))
        self.refresh_jobs()
        self.refresh_sets()
        self._log("取り込み完了")

    def _bind_drop_target(self, widget):
        """同じハンドラでドロップを受け付ける（Enter/Leave はラベルの色だけ変える）。"""
        widget.drop_target_register(DND_FILES)
        widget.dnd_bind("<<Drop>>", self._on_drop)
        widget.dnd_bind("<<DropEnter>>", lambda e: self.drop_label.configure(foreground=C["accent"]))
        widget.dnd_bind("<<DropLeave>>", lambda e: self.drop_label.configure(foreground=C["muted"]))

    def _on_drop(self, event):
        """ドロップされたファイルを取り込む。"""
        if not event.data:
            return
        # 親子どちらも受け付けるので、同じドロップが二重に来たら1回だけ処理する
        now = time.time()
        last = getattr(self, "_last_drop", None)
        if last and last[1] == event.data and now - last[0] < 0.3:
            return "copy"
        self._last_drop = (now, event.data)
        if self.busy:
            self._log("実行中なのでドロップは無視しました")
            return "copy"
        try:
            files = self.tk.splitlist(event.data)
        except Exception:
            files = [event.data]
        self._log(f"ドロップ  {len(files)} 件")
        for raw in files:
            p = Path(raw)
            if p.exists():
                self._import_one(p)
            else:
                self._log(f"存在しない  {raw}")
        self.refresh_jobs()
        self.refresh_sets()
        self._log("ドロップ取り込み完了")
        # 色を戻す
        try:
            self.drop_label.configure(foreground=C["muted"])
        except Exception:
            pass
        return "copy"

    def _import_one(self, path: Path):
        suf = path.suffix.lower()
        if suf == ".zip":
            self._import_zip(path)
        elif suf == ".csv":
            self._import_jobs_csv(path)
        elif suf == ".set":
            self._import_set_file(path)
        else:
            self._log(f"未対応  {path.name}")

    def _import_zip(self, zpath: Path):
        ARCHIVE.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        dest = ARCHIVE / f"{zpath.stem}_{stamp}.zip"
        try:
            shutil.copy2(zpath, dest)
            self._log(f"保管  {dest.name}")
        except Exception as e:
            dest = None
            self._log(f"保管失敗  {e}")

        try:
            with zipfile.ZipFile(zpath) as z:
                names = z.namelist()
                jobs_name = None
                set_names = []
                for name in names:
                    base = Path(name).name.lower()
                    if base == "jobs.csv" and not name.endswith("/"):
                        # いちばん浅い jobs.csv を使う
                        if jobs_name is None or name.count("/") < jobs_name.count("/"):
                            jobs_name = name
                    elif base.endswith(".set") and not name.endswith("/"):
                        set_names.append(name)

                if jobs_name:
                    pre = parse_job_rows(z.read(jobs_name).decode("utf-8-sig", errors="replace"))
                    if not self._confirm_replace(pre, zpath.name):
                        return
                sets_dir = self.sets_folder()
                sets_dir.mkdir(parents=True, exist_ok=True)
                # v2.13: jobs.csv つきの zip（パック）は、セットを sets/packs/<パック名>/ に置く（load_pack と同じ）。
                # jobs.csv が無い zip（セットだけ）は今までどおり sets/ に展開する
                pack_name = core.safe_dir_name(zpath.stem) if jobs_name else ""
                base_dir = sets_dir / core.PACKS_SUBDIR / pack_name if pack_name else sets_dir
                jdir = Path(jobs_name).parent.as_posix() if jobs_name else "."
                plan = []
                for name in set_names:
                    # zip内の相対パスを保って展開。先頭のフォルダが sets ならそれを削る
                    rel = Path(name)
                    if pack_name and jdir != "." and name.startswith(jdir + "/"):
                        rel = Path(name[len(jdir) + 1:])   # パック: jobs.csv があるフォルダの中を基準にする
                    parts = rel.parts
                    if parts and parts[0].lower() == "sets":
                        rel = Path(*parts[1:]) if len(parts) > 1 else Path(rel.name)
                    plan.append((name, rel, base_dir / rel))
                # 中身の違う同じ名前のファイルがあれば確認する
                conflicts = []
                for name, rel, out in plan:
                    if out.exists():
                        try:
                            if out.read_bytes() != z.read(name):
                                conflicts.append(rel.as_posix())
                        except OSError:
                            conflicts.append(rel.as_posix())
                overwrite = True
                if conflicts:
                    shown = "\n".join(conflicts[:10]) + ("\n…" if len(conflicts) > 10 else "")
                    ans = messagebox.askyesnocancel(
                        APP_NAME,
                        f"{'sets/packs/' + pack_name if pack_name else 'sets'} に同じ名前で中身の違う .set が {len(conflicts)} 件あります。\n{shown}\n\n"
                        "はい＝上書きする／いいえ＝今のファイルを残す／キャンセル＝取り込みをやめる")
                    if ans is None:
                        self._log("取り込みをやめた（.set の上書き確認でキャンセル）")
                        return
                    overwrite = bool(ans)
                conflict_set = set(conflicts)
                for name, rel, out in plan:
                    if not overwrite and rel.as_posix() in conflict_set:
                        self._log(f"セット  {rel.as_posix()}  今のファイルを残した")
                        continue
                    out.parent.mkdir(parents=True, exist_ok=True)
                    with z.open(name) as src, open(out, "wb") as dst:
                        dst.write(src.read())
                    self._log(f"セット  {rel.as_posix()}")

                if jobs_name:
                    with z.open(jobs_name) as f:
                        raw = f.read().decode("utf-8-sig", errors="replace")
                    self._load_jobs_from_text(raw, source=zpath.name)
                    if self.jobs:
                        raw = self._pack_rewrite_jobs(pack_name, base_dir, [r.as_posix() for _, r, _ in plan], raw)
                        self._after_zip_jobs(zpath, raw, dest)
                        self.refresh_sets()
                else:
                    self._log("zip内に jobs.csv なし（セットのみ取り込み）")
        except Exception as e:
            self._log(f"zip読込失敗  {e}")
            messagebox.showerror(APP_NAME, f"zipの読み込みに失敗した\n{e}")

    def _pack_rewrite_jobs(self, pack_name: str, pack_dir: Path, rels: list[str], raw: str) -> str:
        """v2.13: zip のパックを sets/packs/<パック名>/ に置いたので、ジョブの set 列を packs/<パック名>/<相対パス> に
        直す。zip の中に無いセット（今ある sets/ のもの）の行は触らない。EA の控え（_ea_index.json）も書く。
        戻り値: セッションに残す jobs.csv の文字列（直したあとのもの。直した行が無ければ元のまま）。"""
        ea_map, changed = {}, 0
        for j in self.jobs:
            rel = core.pack_set_rel(j.get("set", ""), rels)
            if rel is None:
                continue
            j["set"] = f"{core.PACKS_SUBDIR}/{pack_name}/{rel}"
            changed += 1
            if j.get("expert", "").strip():
                ea_map.setdefault(rel, set()).add(j["expert"].strip())
        try:
            core.write_ea_index(pack_dir, {k: next(iter(v)) for k, v in ea_map.items() if len(v) == 1})
        except OSError as e:
            self._log(f"EA の控えを書けなかった  {e}")
        if not changed:
            return raw
        save_jobs(self.jobs)
        self._log(f"set 列を packs/{pack_name}/… に直した  {changed} 本")
        return core.jobs_to_csv_text(self.jobs)

    def _after_zip_jobs(self, zpath: Path, jobs_text: str, archived):
        """zip のジョブを読み込んだあと、出力先（セッションフォルダ）を決める。"""
        name = core.safe_dir_name(zpath.stem)
        choice = self.cfg.get("output.LastChoice", "session")
        if self.cfg.get("output.AskSession", "1") == "1":
            r = self.ask_session(self, name, len(self.jobs), choice, self._rel(SESS_DIR))
            choice = r.get("choice", "default")
            name = core.safe_dir_name(r.get("name") or name)
            if not r.get("cancel"):
                self.cfg["output.LastChoice"] = choice
                if r.get("remember"):
                    self.cfg["output.AskSession"] = "0"
                self.save_config()
        if choice == "session":
            self.session = {"name": name, "zip": str(zpath), "archived": str(archived or ""), "jobs_text": jobs_text}
            self._log(f"出力先  {self._rel(SESS_DIR / name)}（実行したときに作ります）")
        else:
            self.session = None
            self._log("出力先  いつもの場所（Reports\\QA / deals）")
        self._update_session_label()

    def _import_jobs_csv(self, path: Path):
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
            if not self._confirm_replace(parse_job_rows(text), path.name):
                return
            self._load_jobs_from_text(text, source=path.name)
            if self.session:
                self._log("jobs.csv を取り込んだので、zip の出力先は解除しました")
                self.clear_session()
        except Exception as e:
            self._log(f"CSV失敗  {e}")

    def _import_set_file(self, path: Path):
        sets_dir = self.sets_folder()
        sets_dir.mkdir(parents=True, exist_ok=True)
        dest = sets_dir / path.name
        try:
            if dest.exists() and dest.read_bytes() != path.read_bytes():
                if not messagebox.askyesno(APP_NAME, f"{path.name} はもうあって、中身が違います。上書きしますか？"):
                    self._log(f"セット  {path.name}  上書きしなかった")
                    return
            shutil.copy2(path, dest)
            self._log(f"セット  {path.name}")
        except Exception as e:
            self._log(f"セットコピー失敗  {e}")

    def _load_jobs_from_text(self, text: str, source: str = ""):
        import io
        f = io.StringIO(text)
        rows = list(csv.DictReader(f))
        out = []
        for r in rows:
            d = {k: (r.get(k) or "").strip() for k in JOB_FIELDS}
            if not d["label"]:
                continue
            if d["enabled"] not in ("0", "1"):
                d["enabled"] = "1"
            out.append(d)
        if not out:
            self._log(f"ジョブ0件  {source}")
            return
        # 置き換え
        self.jobs = out
        self.job_state = {}
        save_jobs(self.jobs)
        self._log(f"ジョブ読込  {len(out)} 件  ({source})")

    def save_config(self):
        self.cfg["paths.TerminalExe"] = self.v_term.get().strip()
        self.cfg["paths.DataFolder"] = self.v_data.get().strip()
        self.cfg["paths.SetsFolder"] = self.v_sets.get().strip()
        self.cfg["paths.Portable"] = "1" if self.v_port.get() else "0"
        self.cfg["tester.Model"] = model_to_code(self.v_model.get())
        self.cfg["tester.ExecutionMode"] = delay_to_code(self.v_delay.get())
        self.cfg["tester.Deposit"] = self.v_dep.get().strip()
        self.cfg["tester.Currency"] = self.v_cur.get().strip()
        self.cfg["tester.Leverage"] = self.v_lev.get().strip()
        if core.parse_date(self.v_from.get()):
            self.cfg["ui.LastFrom"] = self.v_from.get().strip()
        if core.parse_date(self.v_to.get()):
            self.cfg["ui.LastTo"] = self.v_to.get().strip()
        self.cfg["ui.LastTF"] = self.v_tf.get().strip()
        self.cfg["ui.LastSymbol"] = self.v_sym.get().strip()
        try:
            if self.state() == "normal":
                self.cfg["ui.Geometry"] = self.geometry()
        except tk.TclError:
            pass
        write_ini_file(CONFIG, self.cfg)
        save_jobs(self.jobs)
        self._log("config.ini / jobs.csv を保存した")

    # ---------- run ----------
    # ---------- run ----------
    def _batch_from_ui(self, all_on: bool):
        if all_on:
            return [(i, j) for i, j in enumerate(self.jobs) if j.get("enabled") == "1"]
        return [(i, self.jobs[i]) for i in self.selected_job_indices()]

    def _run_context(self) -> dict:
        """ワーカーに渡す設定（ワーカーからは Tk の変数を読まない）。"""
        term = Path(self.v_term.get().strip())
        data = self.data_folder()
        return {
            "term": term,
            "data": data,
            "portable": bool(self.v_port.get()),
            "sets_dir": self.sets_folder(),
            "delay": delay_to_code(self.v_delay.get()),
            "currency": self.v_cur.get().strip() or "USD",
            "leverage": self.v_lev.get().strip() or "100",
            "experts_rel": self.cfg.get("paths.ExpertsRel", ""),
            "tester_profiles": data / "MQL5" / "Profiles" / "Tester",
            "qa_dir": QA_DIR,
            "deals_dir": DEALS_DIR,
            "ini_copy": REPORTS / "ini",
            "sets_copy": None,
        }

    def _preflight(self, batch, ctx) -> dict:
        hist = set(core.scan_history_symbols(ctx["data"])) or None
        return core.preflight(batch, ctx["data"], ctx["sets_dir"], ctx["experts_rel"], hist,
                              extra_set_dirs=[ctx["tester_profiles"]])

    def check_jobs(self):
        """事前チェックだけ（実行はしない）。"""
        if self._guard_busy():
            return
        batch = [(i, j) for i, j in enumerate(self.jobs)]
        if not batch:
            return
        ctx = self._run_context()
        res = self._preflight(batch, ctx)
        ne = nw = 0
        for i, _ in batch:
            items = res.get(i, [])
            lv = core.worst_level(items)
            msg = " / ".join(m for _, _, m in items)
            if lv == "error":
                ne += 1
                self.job_state[i] = (core.ST_ERROR, msg)
            elif lv == "warn":
                nw += 1
                self.job_state[i] = ("chk_warn", msg)
            else:
                self.job_state[i] = ("chk_ok", "")
        self.refresh_jobs()
        txt = f"事前チェック  {len(batch)} 件  エラー {ne}  注意 {nw}"
        self._log(txt)
        self.prog_lbl.configure(text=txt)

    def run_jobs(self, all_on: bool):
        if self.busy:
            return
        self.save_config()
        batch = self._batch_from_ui(all_on)
        if not batch:
            if all_on:
                messagebox.showinfo(APP_NAME, "ON のジョブがありません。\nジョブ表で行を選んで［ON切替］を押すか、［選択を実行］を使ってください")
            else:
                messagebox.showinfo(APP_NAME, "回すジョブが選ばれていません。\nジョブ表で行をクリックして選ぶか、［ONを全部実行］を使ってください")
            return
        term = Path(self.v_term.get().strip())
        if not term.exists():
            messagebox.showerror(APP_NAME, f"terminal64.exe が見つかりません。\n{term or '（未設定）'}\n\n"
                                            "上の［最初の設定…］か左の［MT5フォルダを選ぶ］で MT5 の場所を選んでください")
            return
        running, how = mt5_running_info(term)
        if running:
            code = "MT5_RUNNING_UNKNOWN" if how == "fallback" else "MT5_RUNNING"
            messagebox.showerror(APP_NAME, core.err(code, path=term))
            return
        ctx = self._run_context()
        res = self._preflight(batch, ctx)
        bad = [i for i, _ in batch if core.worst_level(res.get(i)) == "error"]
        good = [(i, j) for i, j in batch if i not in bad]
        for i, _ in batch:
            items = res.get(i, [])
            msg = " / ".join(m for _, _, m in items)
            self.job_state[i] = (core.ST_SKIP if i in bad else core.ST_WAIT, msg)
        self.refresh_jobs()
        if bad:
            self._log(f"事前チェック  エラー {len(bad)} 件（赤い行）")
            if not good:
                messagebox.showerror(APP_NAME, f"全部の行にエラーがあります（{len(bad)} 件）。メッセージ列を見てください")
                return
            if not messagebox.askyesno(
                    APP_NAME,
                    f"{len(bad)} 件にエラーがあります（メッセージ列）。\nエラーの行を飛ばして、残り {len(good)} 本を実行しますか？"):
                for i in bad:
                    self.job_state[i] = (core.ST_ERROR, self.job_state[i][1])
                self.refresh_jobs()
                return
        ctx["warns"] = {j["label"]: self.job_state[i][1] for i, j in good if self.job_state[i][1]}
        meta = self._prepare_output(ctx, [j for _, j in batch])
        self._start_run(good, ctx, skipped=[(i, j) for i, j in batch if i in bad], meta=meta)

    def _start_run(self, batch, ctx, skipped=(), meta=None, record=None):
        if record is None:
            m = {"name": "", "mode": "default", "qa_dir": str(ctx["qa_dir"]),
                 "deals_dir": str(ctx.get("deals_dir") or DEALS_DIR),
                 "evidence_json": str(REPORTS / "evidence_last.json"),
                 "run_info_md": str(REPORTS / "run_info_last.md"),
                 "currency": ctx.get("currency", ""), "leverage": ctx.get("leverage", "")}
            m.update(meta or {})
            state_path = Path(m.pop("state_path", LAST_RUN))
            record = core.RunRecord.new(state_path, m, list(batch) + list(skipped))
            for i, j in skipped:
                msg = self.job_state.get(i, ("", ""))[1]
                record.update(j["label"], state=core.ST_SKIP, message=msg)
        record.meta.setdefault("btr_version", APP_VERSION)
        record.meta.setdefault("pc", platform.node())
        record.meta.setdefault("terminal_folder", Path(ctx["term"]).parent.name)
        record.meta.setdefault("portable", bool(ctx.get("portable")))
        record.meta.setdefault("delay", ctx.get("delay", ""))
        self.stop_evt.clear()
        self.run = {
            "batch": list(batch), "record": record, "eta": core.Eta(), "cur": None, "cur_t0": None,
            "t0": time.time(), "done": 0, "ng": 0, "total": len(batch), "ctx": ctx, "killed": False,
            "proc": None,
        }
        self.busy = True
        self.run_log_path = Path(record.meta["run_log"]) if record.meta.get("run_log") else None
        self.result_dir = Path(record.meta.get("folder") or SESS_DIR)
        self.status.configure(text="実行中…")
        self.btn_stop.configure(state="normal")
        self.btn_kill.configure(state="normal")
        self.btn_resume.configure(state="disabled")
        self.pbar.configure(maximum=max(1, len(batch)), value=0)
        if record.meta.get("folder"):
            self._log(f"出力先  {record.meta['folder']}")
        threading.Thread(target=self._worker, args=(list(batch), ctx, record), daemon=True).start()

    def _worker(self, batch, ctx, record):
        try:
            self._run_batch(batch, ctx, record)
        except Exception as e:
            import traceback
            self.log_q.put(f"ERROR  {e}")
            self.log_q.put(traceback.format_exc().strip().splitlines()[-1])
            try:
                record.finish("crashed")
            except Exception:
                pass
        finally:
            self.log_q.put(("done",))

    def _emit(self, idx, label, st, msg="", **extra):
        self.log_q.put(("state", idx, label, st, msg, extra))

    def _run_batch(self, batch, ctx, record=None):
        if record is None:  # 旧来の呼び方（ジョブの dict だけ）にも対応
            ctx = ctx if isinstance(ctx, dict) else self._run_context()
            batch = [(None, j) if isinstance(j, dict) else j for j in batch]
            record = core.RunRecord.new(LAST_RUN, {"mode": "default"}, batch)
        term, data = ctx["term"], ctx["data"]
        tester_profiles = ctx["tester_profiles"]
        tester_profiles.mkdir(parents=True, exist_ok=True)
        (term.parent / "Reports" / "QA").mkdir(parents=True, exist_ok=True)
        qa_dir = Path(ctx["qa_dir"])
        deals_dir = Path(ctx.get("deals_dir") or DEALS_DIR)
        ini_copy = Path(ctx.get("ini_copy") or (REPORTS / "ini"))
        qa_dir.mkdir(parents=True, exist_ok=True)
        deals_dir.mkdir(parents=True, exist_ok=True)
        ini_copy.mkdir(parents=True, exist_ok=True)
        INI_DIR.mkdir(parents=True, exist_ok=True)
        self.log_q.put(f"start  n={len(batch)}  terminal={term}  portable={ctx['portable']}")
        ok = ng = 0
        stopped = False
        for idx, j in batch:
            label = j["label"]
            if self.stop_evt.is_set():
                stopped = True
                break
            t0 = time.time()
            self._emit(idx, label, core.ST_RUN, "", t0=t0, days=core.span_days(j), model=j.get("model") or "1")
            record.update(label, state=core.ST_RUN, started=datetime.now().strftime("%Y-%m-%d %H:%M:%S"), message="")

            ev: dict = {}

            def fail(code_msg, st=core.ST_ERROR):
                record.update(label, state=st, message=code_msg, seconds=time.time() - t0,
                              evidence=ev, ended=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
                self._emit(idx, label, st, code_msg, seconds=time.time() - t0)

            expert, ex5, code, emsg = core.resolve_expert_ex(data, j.get("expert", ""), ctx["experts_rel"])
            if not code.startswith("ok"):
                self.log_q.put(f"SKIP {label}  {emsg}")
                fail(emsg)
                ng += 1
                continue
            self.log_q.put(f"EA  {expert}  file={ex5.name}  ({code})")
            ev["expert_resolved"] = expert
            ev["ex5"] = core.file_evidence(ex5)
            src_set, scode, smsg = core.resolve_set(ctx["sets_dir"], j.get("set", ""), [tester_profiles])
            if not src_set:
                self.log_q.put(f"SKIP {label}  {smsg}")
                fail(smsg)
                ng += 1
                continue
            set_for_mt5 = src_set.name
            if not core.is_ascii(set_for_mt5):
                set_for_mt5 = core.ascii_alias(src_set.stem) + ".set"
            dest_set = tester_profiles / set_for_mt5
            if src_set.resolve() != dest_set.resolve():
                shutil.copy2(src_set, dest_set)
            if ctx.get("sets_copy"):
                Path(ctx["sets_copy"]).mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_set, Path(ctx["sets_copy"]) / src_set.name)
            ev["set"] = core.file_evidence(src_set)
            ev["set_name"] = j.get("set", "")
            alias = core.ascii_alias(label)
            report_rel = f"Reports\\QA\\{alias}"
            ini = INI_DIR / f"{alias}.ini"
            lines = core.build_tester_ini(expert, set_for_mt5, j, model_to_code(j.get("model") or "1"),
                                          ctx["delay"], ctx["currency"], ctx["leverage"], report_rel)
            cur_eff = core.effective_currency(j, ctx["currency"])
            lev_eff = core.effective_leverage(j, ctx["leverage"])
            record.update(label, currency=cur_eff, leverage=lev_eff)
            enc = core.write_tester_ini(ini, lines)
            try:
                ini_dst = ini_copy / f"{label}.ini"
                shutil.copy2(ini, ini_dst)
                ev["ini"] = core.file_evidence(ini_dst)
            except OSError:
                ev["ini"] = core.file_evidence(ini)
            ev["conditions"] = {"model": model_to_code(j.get("model") or "1"),
                                "delay": ctx["delay"], "currency": cur_eff, "leverage": lev_eff,
                                "deposit": j.get("deposit", ""), "portable": bool(ctx["portable"]),
                                "terminal_folder": term.parent.name}
            if enc != "ascii":
                self.log_q.put(f"WARN  {label}  ini を UTF-16 で書いた（英数字以外を含むため）")
            self.log_q.put(f"==== {label}  {expert}  {j['symbol']} {j['tf']}  {j['from']}-{j['to']}  {cur_eff} 1:{lev_eff}")
            args = []
            if ctx["portable"]:
                args.append("/portable")
            args.append(f"/config:{ini}")
            before = core.report_snapshot(report_rel, [term.parent, data])
            t_launch = time.time()
            try:
                proc = subprocess.Popen([str(term), *args])
                if self.run is not None:
                    self.run["proc"] = proc
                rc = proc.wait()
                self.log_q.put(f"exit={rc}")
            except Exception as e:
                self.log_q.put(f"NG launch {e}")
                fail(core.err("TERM_LAUNCH", detail=e))
                ng += 1
                continue
            finally:
                if self.run is not None:
                    self.run["proc"] = None
            if self.run is not None and self.run.get("killed"):
                msg = core.err("FORCE_KILLED")
                record.update(label, state=core.ST_STOPPED, message=msg, seconds=time.time() - t0)
                self._emit(idx, label, core.ST_STOPPED, msg)
                stopped = True
                break
            found, stale = core.find_report(alias, report_rel, [term.parent, data], t_launch, before)
            if not found:
                hint = core.tester_log_hint(data, t_launch)
                if stale:
                    msg = core.err("REPORT_STALE", path=stale)
                else:
                    msg = core.err("REPORT_MISSING", ini=ini)
                if hint:
                    msg += "  ログ: " + hint
                self.log_q.put(f"NG  {label}  {msg}")
                fail(msg)
                ng += 1
                continue
            dst, imgs, img_warns = core.copy_report_with_images(
                found, qa_dir, label, t_launch, before)
            self.log_q.put(f"HTML  {dst}")
            for img in imgs:
                self.log_q.put(f"PNG   {img}")
            for w in img_warns:
                self.log_q.put(f"WARN  {label}  {w}")
            warn = []
            stats = mt5_report.summarize(dst)
            if stats.get("error"):
                warn.append(core.err("PARSE_FAIL", detail=stats["error"]))
            ev["htm"] = core.file_evidence(dst)
            deals_dst = deals_dir / f"{label}.csv"
            try:
                n_deals = mt5_report.write_deals_csv(dst, deals_dst)
                self.log_q.put(f"DEALS  {deals_dst}  ({n_deals} rows)")
            except Exception as e:  # noqa: BLE001
                self.log_q.put(f"WARN  {label}  約定CSV失敗（HTMLは残した）  {e}")
                warn.append(core.err("DEALS_FAIL"))
                deals_dst = None
            secs = time.time() - t0
            st = core.ST_WARN if warn else core.ST_DONE
            pre = (ctx.get("warns") or {}).get(label)
            keep = stats
            msg = " / ".join(warn) if warn else (
                f"純益 {stats.get('net', 0):,.2f}  PF {stats.get('pf', 0):.2f}  {stats.get('n', 0)}本" if "net" in stats else "")
            if pre:
                msg = (msg + "  ／注意: " + pre).strip()
            record.update(label, state=st, message=msg, seconds=secs, htm=str(dst), xlsx="",
                          deals_csv=str(deals_dst or ""), evidence=ev,
                          stats=keep, ended=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
            self._emit(idx, label, st, msg, seconds=secs, days=core.span_days(j), model=j.get("model") or "1")
            ok += 1
        record.finish("stopped" if stopped else "finished")
        self.log_q.put(f"done  ok={ok} ng={ng}" + ("  （途中で止めた）" if stopped else ""))

    def _on_state(self, idx, label, st, msg, extra):
        r = self.run
        if r is not None:
            if st == core.ST_RUN:
                r["cur"] = (extra.get("days", 365), extra.get("model", "1"), label)
                r["cur_t0"] = extra.get("t0", time.time())
            elif st in (core.ST_DONE, core.ST_WARN, core.ST_ERROR, core.ST_STOPPED):
                if st in (core.ST_DONE, core.ST_WARN):
                    r["eta"].add(extra.get("days", 365), extra.get("model", "1"), extra.get("seconds"))
                if st == core.ST_ERROR:
                    r["ng"] += 1
                if st != core.ST_STOPPED:
                    r["done"] += 1
                r["cur"] = None
                self.pbar.configure(value=r["done"])
        if idx is None:
            for k, j in enumerate(self.jobs):
                if j.get("label") == label:
                    idx = k
                    break
        self._set_state(idx, st, msg)
        self._update_progress()

    def _update_progress(self):
        r = self.run
        if r is None:
            return
        done, total = r["done"], r["total"]
        parts = [f"{done}/{total} 完了"]
        if r["ng"]:
            parts.append(f"エラー {r['ng']}")
        remaining = []
        cur = r.get("cur")
        started = {cur[2]} if cur else set()
        rec = r["record"]
        for _, j in r["batch"]:
            row = rec.find(j["label"])
            if row and row.get("state") == core.ST_WAIT and j["label"] not in started:
                remaining.append((core.span_days(j), j.get("model") or "1"))
        elapsed = time.time() - r["cur_t0"] if (cur and r.get("cur_t0")) else 0.0
        if cur:
            parts.append(f"実行中 {cur[2]} {core.fmt_secs(elapsed)}")
        eta = r["eta"].estimate(remaining, elapsed, (cur[0], cur[1]) if cur else None)
        parts.append(("残り目安 " + core.fmt_secs(eta)) if eta is not None else "残りの目安は1本目が終わってから出ます")
        if self.stop_evt.is_set():
            parts.append("（この1本で止めます）")
        self.prog_lbl.configure(text="・".join(parts))

    def _tick(self):
        try:
            if self.busy:
                self._update_progress()
        finally:
            if not self._closing:
                self.after(1000, self._tick)

    def _pump_log(self):
        try:
            while True:
                msg = self.log_q.get_nowait()
                if isinstance(msg, tuple):
                    kind = msg[0]
                    if kind == "state":
                        _, idx, label, st, text, extra = msg
                        self._on_state(idx, label, st, text, extra)
                    elif kind == "done":
                        self._on_done()
                    elif kind == "log":
                        self._log(msg[1])
                elif msg == "__DONE__":
                    self._on_done()
                else:
                    self._log(msg)
        except queue.Empty:
            pass
        if not self._closing:
            self.after(200, self._pump_log)

    def _on_done(self):
        self.busy = False
        self.status.configure(text="待機")
        self.btn_stop.configure(state="disabled")
        self.btn_kill.configure(state="disabled")
        self.btn_resume.configure(state="normal")
        self._update_resume_button()
        rr = self.run
        if rr is not None and self.cfg.get("output.AutoOpenResults", "1") == "1":
            m = rr["record"].meta
            if any(r.get("state") in (core.ST_DONE, core.ST_WARN) for r in rr["record"].jobs):
                self.after(300, lambda: self.open_results(m.get("name") if m.get("mode") == "session" else None))
        r = self.run
        if r is not None:
            c = r["record"].counts()
            fin = c.get(core.ST_DONE, 0) + c.get(core.ST_WARN, 0)
            left = sum(c.get(s, 0) for s in core.UNFINISHED)
            txt = f"終了  完了 {fin}/{r['total']}"
            if c.get(core.ST_ERROR):
                txt += f"・エラー {c[core.ST_ERROR]}"
            if c.get(core.ST_WARN):
                txt += f"・注意 {c[core.ST_WARN]}"
            if left:
                txt += f"・未完了 {left}（再開できます）"
            txt += f"・所要 {core.fmt_secs(time.time() - r['t0'])}"
            self.prog_lbl.configure(text=txt)
            self._notify_done(r, c, fin, left)
            self.pbar.configure(value=r["done"])
        self.refresh_results()

    def _notify_done(self, r, c, fin, left):
        if r.get("_notified"):
            return
        r["_notified"] = True
        name = r["record"].meta.get("name") or "いつもの場所"
        nerr = c.get(core.ST_ERROR, 0) + c.get(core.ST_SKIP, 0)
        title = f"{APP_NAME} 完了" if not left else f"{APP_NAME} 停止"
        body = f"{name}  完了 {fin}/{r['total']}" + (f"・エラー {nerr}" if nerr else "") + (f"・未完了 {left}" if left else "")
        try:
            used = W.notify(self, title, body, ok=(nerr == 0 and not left),
                            sound=self.cfg.get("notify.Sound", "1") == "1",
                            toast=self.cfg.get("notify.Toast", "1") == "1",
                            flash=self.cfg.get("notify.Flash", "1") == "1",
                            runner=self.notify_runner)
            self.last_notify = (title, body, used)
            self._log("通知  " + (", ".join(used) if used else "なし"))
        except Exception as e:
            self._log(f"通知に失敗  {e}")

    def _results_select(self, select=None):
        """結果一覧で最初に出すセッション名。指定がなければ、いまの／直前のセッション。"""
        if select:
            return select
        d = getattr(self, "last_output_dir", None)
        if d:
            p = Path(d)
            if (p / "summary.csv").exists() and p.parent == SESS_DIR:
                return p.name
            if p.name.lower() == "qa" and (p.parent / "summary.csv").exists() and p.parent.parent == SESS_DIR:
                return p.parent.name
        if getattr(self, "session", None):
            name = self.session.get("name")
            if name and (SESS_DIR / name / "summary.csv").exists():
                return name
        rr = getattr(self, "run", None)
        if rr is not None:
            m = rr["record"].meta
            if m.get("mode") == "session" and m.get("name"):
                return m.get("name")
        return None

    def open_results(self, select=None):
        select = self._results_select(select)
        w = getattr(self, "results_win", None)
        try:
            if w is not None and w.winfo_exists():
                w.reload_sources(select)
                w.lift()
                return w
        except tk.TclError:
            pass
        self.results_win = bt_results.ResultsWindow(self, SESS_DIR, QA_DIR, select)
        return self.results_win

    # ---------- セッション（zip ごとの出力フォルダ） ----------
    def _update_session_label(self):
        if not hasattr(self, "sess_lbl"):
            return
        if self.session:
            self.sess_lbl.configure(text=f"出力先: パックの結果フォルダ {self._rel(SESS_DIR)}\\{self.session['name']}\\（実行したときに作ります）",
                                    foreground=C["accent_hi"])
            self.btn_sess_clear.pack(side="left", padx=6)
        else:
            self.sess_lbl.configure(text="出力先: いつもの場所（Reports\\QA / Reports\\deals）", foreground=C["muted"])

            self.btn_sess_clear.pack_forget()

    def clear_session(self):
        self.session = None
        self._update_session_label()

    def _prepare_output(self, ctx, batch_jobs) -> dict:
        """セッションならフォルダを作って中身をコピーし、ctx の出力先を差し替える。"""
        if not self.session:
            self.last_output_dir = QA_DIR
            return {"mode": "default", "state_path": str(LAST_RUN)}
        SESS_DIR.mkdir(parents=True, exist_ok=True)
        folder = core.unique_dir(SESS_DIR, self.session["name"], self.cfg.get("output.Collision", "number"))
        (folder / "QA").mkdir(parents=True)
        (folder / "deals").mkdir()
        (folder / "ini").mkdir()
        (folder / "sets").mkdir()
        try:
            (folder / "jobs.csv").write_text(self.session.get("jobs_text", ""), encoding="utf-8-sig")
            (folder / "jobs_run.csv").write_text(core.jobs_to_csv_text(batch_jobs), encoding="utf-8-sig")
            src_zip = self.session.get("archived") or self.session.get("zip")
            if src_zip and Path(src_zip).exists():
                shutil.copy2(src_zip, folder / Path(self.session.get("zip") or src_zip).name)
        except OSError as e:
            self._log(f"WARN  セッションへのコピー失敗  {e}")
        ctx["qa_dir"], ctx["deals_dir"] = folder / "QA", folder / "deals"
        ctx["ini_copy"], ctx["sets_copy"] = folder / "ini", folder / "sets"
        self.last_output_dir = folder
        return {
            "mode": "session", "name": folder.name, "folder": str(folder), "zip": self.session.get("zip", ""),
            "qa_dir": str(folder / "QA"), "deals_dir": str(folder / "deals"),
            "ini_copy": str(folder / "ini"), "sets_copy": str(folder / "sets"),
            "evidence_json": str(folder / "evidence.json"), "run_info_md": str(folder / "run_info.md"),
            "state_path": str(folder / "session.json"), "summary_csv": str(folder / "summary.csv"),
            "run_log": str(folder / "run.log"),
        }

    # ---------- v2.10: 最初の設定・使い方・結果フォルダ・パック作成 ----------
    def terminal_ok(self) -> bool:
        t = self.v_term.get().strip()
        return bool(t) and Path(t).exists()

    def _maybe_first_run(self):
        """config.ini が無い、または terminal64.exe が見つからないときだけ「最初の設定」を出す。"""
        if self.busy or self._closing:
            return
        if self.first_run or not self.terminal_ok():
            self.setup_dialog()

    def setup_checks(self) -> list[tuple[str, str, str]]:
        """[(level ok|warn|bad, 見出し, 説明)]。窓と試験の両方で使う。"""
        out = []
        term = self.v_term.get().strip()
        if term and Path(term).exists():
            out.append(("ok", "terminal64.exe", term))
        else:
            out.append(("bad", "terminal64.exe", "見つかりません → 下の［よくある場所を探す］か［フォルダを選ぶ…］"))
        data = self.v_data.get().strip()
        dpath = Path(data) if data else None
        if dpath and (dpath / "MQL5").is_dir():
            out.append(("ok", "データフォルダ", f"{data}（{'Portable' if self.v_port.get() else 'AppData'}）"))
            n_ea = len(scan_experts(dpath))
            out.append(("ok" if n_ea else "warn", "EA（ex5）",
                        f"MQL5\\Experts に {n_ea} 個" if n_ea else "0 個 → 回す ex5 を MQL5\\Experts に置いてください"))
            hist = core.scan_history_symbols(dpath)
            out.append(("ok" if hist else "warn", "履歴のある銘柄",
                        (f"{len(hist)} 個（{', '.join(hist[:4])}{' …' if len(hist) > 4 else ''}）") if hist
                        else "見つかりません → MT5 で回す銘柄のチャートを一度開いて履歴を入れてください"))
        else:
            out.append(("bad", "データフォルダ", "MQL5 フォルダが見つかりません → MT5 の「ファイル → データフォルダを開く」の場所"))
        if HAS_DND:
            out.append(("ok", "ドロップ（tkinterdnd2）", "使えます"))
        else:
            out.append(("warn", "ドロップ（tkinterdnd2）", "ありません → ドロップの代わりに［取り込む］を使います。入れるなら pip install tkinterdnd2"))
        return out

    def setup_dialog(self):
        """最初の設定（端末を選ぶ → 確かめる → 名前を付けて保存）。モーダルにはしない。"""
        w = getattr(self, "setup_win", None)
        try:
            if w is not None and w.winfo_exists():
                w.lift()
                return w
        except tk.TclError:
            pass
        win = tk.Toplevel(self)
        self.setup_win = win
        win.title(f"最初の設定 — {APP_NAME}")
        win.configure(bg=C["panel"])
        win.transient(self)
        W.place_over(win, self, 660, 520)
        pad = dict(padx=16, anchor="w")

        def head(text):
            tk.Label(win, text=text, bg=C["panel"], fg=C["head"], font=(W.FONTS["ui_b"], 11)).pack(pady=(12, 2), **pad)

        tk.Label(win, text="バックテストに使う MT5 を選んで、足りないものがないか確かめます。",
                 bg=C["panel"], fg=C["muted"], font=(W.FONTS["ui"], 9)).pack(pady=(12, 0), **pad)
        head("1. MT5 を選ぶ")
        b1 = tk.Frame(win, bg=C["panel"])
        b1.pack(fill="x", padx=16)
        self.setup_found = tk.Listbox(win, bg=C["row"], fg=C["text"], selectbackground=C["accent2"],
                                      font=(W.FONTS["mono"], 9), relief="flat", height=3, exportselection=False)

        def scan():
            found = common_mt5_folders()
            self.setup_found.delete(0, "end")
            for f in found:
                self.setup_found.insert("end", str(f))
            if not found:
                self.setup_found.insert("end", "（見つかりませんでした → ［フォルダを選ぶ…］）")
            self.setup_found.pack(fill="x", padx=16, pady=(4, 0), after=b1)

        def use_found(_=None):
            s = self.setup_found.curselection()
            if s:
                exe = find_terminal64(Path(self.setup_found.get(s[0])))
                if exe:
                    self.apply_terminal(exe)
                    redraw()

        def pick():
            p = filedialog.askdirectory(title="MT5 のフォルダ（terminal64.exe がある場所）", parent=win)
            if p:
                exe = find_terminal64(Path(p))
                if exe:
                    self.apply_terminal(exe)
                else:
                    messagebox.showerror(APP_NAME, f"このフォルダに terminal64.exe が見つかりません。\n{p}", parent=win)
                redraw()

        self.setup_found.bind("<<ListboxSelect>>", use_found)
        ttk.Button(b1, text="よくある場所を探す", command=scan).pack(side="left")
        ttk.Button(b1, text="フォルダを選ぶ…", command=pick).pack(side="left", padx=6)
        head("2. 確かめる")
        box = tk.Frame(win, bg=C["panel"])
        box.pack(fill="x", padx=16)
        head("3. 名前を付けて保存")
        b3 = tk.Frame(win, bg=C["panel"])
        b3.pack(fill="x", padx=16, pady=(0, 14))
        guess = Path(self.v_term.get().strip()).parent.name if self.v_term.get().strip() else ""
        v_name = tk.StringVar(value=(guess or "MT5")[:16])
        tk.Label(b3, text="端末の名前（口座A・口座B など）", bg=C["panel"], fg=C["muted"], font=(W.FONTS["ui"], 9)).pack(side="left")
        dark_entry(b3, v_name, width=14).pack(side="left", padx=6)
        self.setup_rows = []

        def redraw():
            for c in box.winfo_children():
                c.destroy()
            self.setup_rows = self.setup_checks()
            mark = {"ok": ("OK", C["ok"]), "warn": ("注意", C["warn"]), "bad": ("NG", C["bad"])}
            for lvl, title, desc in self.setup_rows:
                r = tk.Frame(box, bg=C["panel"])
                r.pack(fill="x", pady=1)
                m, col = mark[lvl]
                tk.Label(r, text=m, bg=C["panel"], fg=col, font=(W.FONTS["ui_b"], 9), width=4).pack(side="left")
                tk.Label(r, text=title, bg=C["panel"], fg=C["text"], font=(W.FONTS["ui"], 9), width=22, anchor="w").pack(side="left")
                tk.Label(r, text=desc, bg=C["panel"], fg=C["muted"], font=(W.FONTS["ui"], 9), anchor="w",
                         justify="left", wraplength=400).pack(side="left", fill="x")
            btn_save.configure(state=("normal" if self.terminal_ok() else "disabled"))

        def save_and_start():
            self.setup_save(v_name.get())
            win.destroy()

        btn_save = ttk.Button(b3, text="保存して始める", style="Accent.TButton", command=save_and_start)
        btn_save.pack(side="right")
        ttk.Button(b3, text="あとで", command=win.destroy).pack(side="right", padx=6)
        win.redraw = redraw
        win.save_and_start = save_and_start
        redraw()
        return win

    def setup_save(self, name: str):
        name = (name or "").strip() or "MT5"
        folder = str(Path(self.v_term.get()).parent) if self.v_term.get().strip() else self.v_data.get()
        items = [(n, p) for n, p in parse_terminals(self.cfg.get("paths.Terminals", "")) if n != name]
        if folder:
            items.append((name, folder))
        self.cfg["paths.Terminals"] = dump_terminals(items)
        self.first_run = False
        self.save_config()
        self._reload_profiles()
        self._log(f"最初の設定を保存しました  端末「{name}」")

    def help_dialog(self):
        """はじめに.md と用語を、アプリの中で読めるようにする。"""
        w = getattr(self, "help_win", None)
        try:
            if w is not None and w.winfo_exists():
                w.lift()
                return w
        except tk.TclError:
            pass
        win = tk.Toplevel(self)
        self.help_win = win
        win.title(f"使い方 — {APP_NAME}")
        win.configure(bg=C["panel"])
        W.place_over(win, self, 760, 600)
        txt = tk.Text(win, bg=C["row"], fg=C["text"], relief="flat", wrap="word", font=(W.FONTS["ui"], 10),
                      padx=12, pady=10)
        doc = ROOT / "はじめに.md"
        try:
            body = doc.read_text(encoding="utf-8")
        except OSError:
            body = "（はじめに.md が見つかりません）"
        body = re.sub(r"!\[[^\]]*\]\([^)]*\)", "（画面の写真は はじめに.md をブラウザやエディタで開くと見られます）", body)
        txt.insert("1.0", body + "\n\n" + bt_help.help_text())
        txt.configure(state="disabled")
        bar = tk.Frame(win, bg=C["panel"])
        bar.pack(side="bottom", fill="x", padx=10, pady=8)
        ttk.Button(bar, text="はじめに.md を開く", command=lambda: self._open_path(doc)).pack(side="left")
        ttk.Button(bar, text="使い方.txt（くわしい説明）", command=lambda: self._open_path(ROOT / "使い方.txt")).pack(side="left", padx=6)
        ttk.Button(bar, text="閉じる", command=win.destroy).pack(side="right")
        txt.pack(fill="both", expand=True, padx=10, pady=(10, 0))
        win.text = txt
        return win

    def output_dir(self) -> Path:
        """いまの出力先（パックの結果フォルダ・最後に回したフォルダ・いつもの場所）。"""
        if self.session:
            p = SESS_DIR / self.session["name"]
            if p.exists():
                return p
        if self.last_output_dir and Path(self.last_output_dir).exists():
            return Path(self.last_output_dir)
        return QA_DIR

    def open_output_dir(self):
        d = self.output_dir()
        d.mkdir(parents=True, exist_ok=True)
        self._open_path(d)

    def _update_resume_button(self):
        try:
            n = len(core.find_unfinished_runs(REPORTS))
        except Exception:
            n = 0
        if hasattr(self, "btn_resume"):
            self.btn_resume.configure(text=(f"再開（{n} 件）" if n else "再開…"),
                                      style=("Accent.TButton" if n else "TButton"))

    def open_pack_builder(self):
        import pack_builder
        w = self.builder_win
        try:
            if w is not None and w.winfo_exists():
                w.lift()
                return w
        except tk.TclError:
            pass
        self.builder_win = pack_builder.PackBuilder(self, runner=self)
        return self.builder_win

    def load_pack(self, zpath: Path, pack_name: str | None = None, autorun: bool = False) -> bool:
        """パック作成から受け取る（v2.10）。いつもの取り込みとの違い:
        セッションは聞かずに必ずパックの結果フォルダ、セットは sets/packs/<パック名>/ に置き、
        set 列を packs/<パック名>/<ファイル名> にする。"""
        if self._guard_busy():
            return False
        zpath = Path(zpath)
        name = core.safe_dir_name(pack_name or zpath.stem)
        with zipfile.ZipFile(zpath) as z:
            names = z.namelist()
            if "jobs.csv" not in names:
                messagebox.showerror(APP_NAME, f"パックの中に jobs.csv がありません\n{zpath}")
                return False
            jobs_text = z.read("jobs.csv").decode("utf-8-sig", errors="replace")
            rows = parse_job_rows(jobs_text)
            if not rows:
                messagebox.showerror(APP_NAME, f"パックの jobs.csv にジョブがありません\n{zpath}")
                return False
            if not self._confirm_replace(rows, zpath.name):
                return False
            dest = self.sets_folder() / core.PACKS_SUBDIR / name
            dest.mkdir(parents=True, exist_ok=True)
            for n in names:
                if n.startswith("sets/") and n.lower().endswith(".set") and n.count("/") == 1:
                    (dest / n[5:]).write_bytes(z.read(n))
        ARCHIVE.mkdir(parents=True, exist_ok=True)
        archived = ARCHIVE / f"{zpath.stem}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.zip"
        try:
            shutil.copy2(zpath, archived)
        except OSError:
            archived = None
        ea_map = {}
        for r in rows:
            r["set"] = f"{core.PACKS_SUBDIR}/{name}/{Path(r['set'].replace(chr(92), '/')).name}"
            if r.get("expert", "").strip():
                ea_map.setdefault(Path(r["set"]).name, set()).add(r["expert"].strip())
        try:   # v2.13: セット → EA の控え（見出しに EA 名が無いセットも、その EA で絞り込めるように）
            core.write_ea_index(dest, {k: next(iter(v)) for k, v in ea_map.items() if len(v) == 1})
        except OSError as e:
            self._log(f"EA の控えを書けなかった  {e}")
        self.jobs = rows
        self.job_state = {}
        save_jobs(self.jobs)
        self.session = {"name": name, "zip": str(zpath), "archived": str(archived or ""),
                        "jobs_text": core.jobs_to_csv_text(rows)}   # v2.13: set 列を直したあとの jobs.csv を残す
        self._update_session_label()
        self.refresh_jobs()
        self.refresh_sets()
        self._log(f"パックを登録  {zpath.name}  {len(rows)} 本  セット → {self._rel(dest)}")
        self._log(f"出力先  {self._rel(SESS_DIR / name)}（実行したときに作ります）")
        if autorun:
            self.lift()
            self.run_jobs(True)
        return True

    # ---------- 停止・再開 ----------
    def request_stop(self):
        if not self.busy:
            return
        self.stop_evt.set()
        self._log("停止を受け付けました（いまの1本が終わったら止めます）")
        self._update_progress()

    def force_stop(self):
        if not self.busy or self.run is None:
            return
        if not messagebox.askyesno(APP_NAME, "いま動いている MT5 を強制終了します。\n"
                                   "このジョブは未完了として残り、あとで「再開」できます。\n本当に止めますか？"):
            return
        self.run["killed"] = True
        self.stop_evt.set()
        proc = self.run.get("proc")
        if proc is not None:
            try:
                if os.name == "nt":
                    subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, timeout=15)
                else:
                    proc.kill()
            except Exception as e:
                self._log(f"強制停止に失敗  {e}")
        self._log("強制停止しました")

    def _check_resume_on_start(self):
        if self.busy:
            return
        try:
            found = core.find_unfinished_runs(REPORTS)
        except Exception:
            return
        if not found:
            return
        rec = core.RunRecord.load(found[0])
        n = len(rec.unfinished())
        where = rec.meta.get("name") or "いつもの場所"
        ans = messagebox.askyesnocancel(
            APP_NAME,
            f"前回の実行が途中で終わっています（{where}・残り {n} 本）。\n\n"
            "はい: 続きを回す\n"
            "いいえ: 再開の一覧を開く（再開から外す／結果フォルダごと削除もここ）\n"
            "キャンセル: あとで（上の［再開］ボタンからいつでも開けます）")
        if ans:
            self.resume_run(found[0])
        elif ans is False:
            self.resume_dialog()

    def resume_dialog(self):
        if self._guard_busy():
            return
        found = core.find_unfinished_runs(REPORTS)
        if not found:
            messagebox.showinfo(APP_NAME, "続きのある（途中で止まった）実行はありません")
            return
        win = tk.Toplevel(self)
        win.title("再開する実行を選ぶ")
        win.configure(bg=C["bg"])
        win.geometry("660x360")
        win.transient(self)
        tk.Label(win, text="途中で止まった実行の一覧です。再開するか、再開から外すか、結果フォルダごと消すか選べます。\n"
                           "「再開から外す／削除」は Ctrl+クリックで複数選べます（再開は1件だけ）。",
                 bg=C["bg"], fg=C["muted"], font=(W.FONTS["ui"], 9), justify="left").pack(
                     anchor="w", padx=10, pady=(10, 0))
        lb = tk.Listbox(win, bg=C["row"], fg=C["text"], selectbackground=C["accent2"],
                        font=(W.FONTS["ui"], 9), relief="flat", selectmode="extended",
                        exportselection=False)
        lb.pack(fill="both", expand=True, padx=10, pady=10)
        state = {"found": [], "recs": []}

        def refresh(select_first=True):
            state["found"] = core.find_unfinished_runs(REPORTS)
            state["recs"] = [core.RunRecord.load(p) for p in state["found"]]
            lb.delete(0, "end")
            for p, r in zip(state["found"], state["recs"]):
                folder = core.session_folder_for_run(REPORTS, p)
                kind = "結果フォルダあり" if folder else "いつもの場所（フォルダ削除不可）"
                lb.insert("end", f"{r.meta.get('name') or 'いつもの場所'}   残り {len(r.unfinished())} 本   "
                                 f"{r.meta.get('updated', '')}   {kind}")
            if select_first and state["found"]:
                lb.selection_set(0)
            self._update_resume_button()
            return bool(state["found"])

        def selected():
            return [(state["found"][i], state["recs"][i]) for i in lb.curselection()]

        def names(pairs):
            return "\n".join(f"・{r.meta.get('name') or 'いつもの場所'}（残り {len(r.unfinished())} 本）"
                             for _, r in pairs)

        def use():
            pairs = selected()
            if len(pairs) != 1:
                messagebox.showinfo(APP_NAME, "再開する実行を1件だけ選んでください", parent=win)
                return
            path = pairs[0][0]
            win.destroy()
            self.resume_run(path)

        def discard():
            pairs = selected()
            if not pairs:
                messagebox.showinfo(APP_NAME, "再開から外す実行を選んでください", parent=win)
                return
            if not messagebox.askyesno(
                    APP_NAME,
                    f"次の実行を再開の対象から外しますか？\n\n{names(pairs)}\n\n"
                    "結果ファイルや summary.csv は消えません。\n"
                    "この一覧と、起動時の「続きを回しますか？」には出なくなります。",
                    parent=win):
                return
            for path, rec in pairs:
                try:
                    core.discard_unfinished_run(path)
                    self._log(f"再開から外した  {rec.meta.get('name') or 'いつもの場所'}")
                except Exception as e:
                    messagebox.showerror(APP_NAME, f"外せませんでした\n{path}\n{e}", parent=win)
            if not refresh():
                win.destroy()

        def delete_folder():
            pairs = selected()
            if not pairs:
                messagebox.showinfo(APP_NAME, "消す実行を選んでください", parent=win)
                return
            deletable = [(p, r, core.session_folder_for_run(REPORTS, p)) for p, r in pairs]
            targets = [(p, r, f) for p, r, f in deletable if f is not None]
            skipped = [(p, r) for p, r, f in deletable if f is None]
            if not targets:
                messagebox.showinfo(
                    APP_NAME,
                    "「いつもの場所」の実行は、結果フォルダ（Reports\\QA / deals）をほかの実行と共有しているため、\n"
                    "フォルダごと削除はできません。［再開から外す］を使ってください。",
                    parent=win)
                return
            lines = []
            for _, rec, folder in targets:
                nfiles, nbytes = core.folder_stats(folder)
                lines.append(f"・{rec.meta.get('name') or folder.name}（残り {len(rec.unfinished())} 本、"
                             f"{nfiles} ファイル、約 {nbytes / 1024 / 1024:.1f} MB）\n  {folder}")
            extra = ""
            if skipped:
                extra = ("\n\n「いつもの場所」の分は消しません（共有フォルダのため）。"
                         "そちらは［再開から外す］で消してください。")
            if not messagebox.askyesno(
                    APP_NAME,
                    "次の結果フォルダを丸ごと削除しますか？\n\n" + "\n".join(lines) +
                    "\n\n終わった分の htm / 約定CSV / summary.csv も一緒に消え、元に戻せません。\n"
                    "最初から回し直す場合は、同じ名前のフォルダが新しく作られます。" + extra,
                    parent=win):
                return
            for path, rec, folder in targets:
                try:
                    core.delete_session_run(REPORTS, path)
                    self._log(f"結果フォルダを削除  {folder}")
                except Exception as e:
                    messagebox.showerror(APP_NAME, f"削除できませんでした\n{folder}\n{e}", parent=win)
            if not refresh():
                win.destroy()

        btns = tk.Frame(win, bg=C["bg"])
        btns.pack(pady=(0, 10))
        ttk.Button(btns, text="これを再開", style="Accent.TButton", command=use).pack(side="left", padx=4)
        ttk.Button(btns, text="再開から外す", command=discard).pack(side="left", padx=4)
        ttk.Button(btns, text="結果フォルダごと削除", command=delete_folder).pack(side="left", padx=4)
        ttk.Button(btns, text="閉じる", command=win.destroy).pack(side="left", padx=4)
        lb.bind("<Double-Button-1>", lambda _e: use())
        refresh()
        lb.focus_set()
        return win

    def resume_run(self, state_path: Path):
        if self.busy:
            return
        rec = core.RunRecord.load(state_path)
        rows = rec.unfinished()
        if not rows:
            return
        term = Path(self.v_term.get().strip())
        if not term.exists():
            messagebox.showerror(APP_NAME, f"terminal64.exe が見つかりません。\n{term or '（未設定）'}\n\n"
                                            "上の［最初の設定…］か左の［MT5フォルダを選ぶ］で MT5 の場所を選んでください")
            return
        running, how = mt5_running_info(term)
        if running:
            code = "MT5_RUNNING_UNKNOWN" if how == "fallback" else "MT5_RUNNING"
            messagebox.showerror(APP_NAME, core.err(code, path=term))
            return
        by_label = {j.get("label"): k for k, j in enumerate(self.jobs)}
        batch, changed = [], []
        for r in rows:
            k = by_label.get(r["label"])
            if k is not None and core.job_key(self.jobs[k]) != core.job_key(r["job"]):
                changed.append(r["label"])
            batch.append((k, r["job"]))
            r["state"] = core.ST_WAIT
            r["message"] = ""
        if changed:
            self._log("注意  jobs.csv の中身が前回と違うジョブ: " + ", ".join(changed[:6]) + "（前回の内容で回します）")
        ctx = self._run_context()
        m = rec.meta
        ctx["qa_dir"] = Path(m.get("qa_dir") or QA_DIR)
        folder = Path(m["folder"]) if m.get("folder") else None
        ctx["deals_dir"] = Path(m.get("deals_dir") or (folder / "deals" if folder else DEALS_DIR))
        ctx["ini_copy"] = Path(m.get("ini_copy") or (folder / "ini" if folder else REPORTS / "ini"))
        ctx["sets_copy"] = Path(m["sets_copy"]) if m.get("sets_copy") else None
        if folder and not m.get("evidence_json"):
            m["evidence_json"] = str(folder / "evidence.json")
            m["run_info_md"] = str(folder / "run_info.md")
        m["status"] = "running"
        m["resumed"] = int(m.get("resumed", 0)) + 1
        rec.save()
        for k, j in batch:
            if k is not None:
                self.job_state[k] = (core.ST_WAIT, "再開")
        self.refresh_jobs()
        self._log(f"再開  {m.get('name') or 'いつもの場所'}  残り {len(batch)} 本")
        self._start_run(batch, ctx, record=rec)

    # ---------- 設定 ----------
    def settings_dialog(self):
        win = tk.Toplevel(self)
        win.title(f"{APP_NAME} の設定")
        win.configure(bg=C["panel"])
        win.transient(self)
        win.resizable(False, False)
        self._settings_win = win
        v_col = tk.StringVar(value=self.cfg.get("output.Collision", "number"))
        v_ask = tk.BooleanVar(value=self.cfg.get("output.AskSession", "1") == "1")
        v_last = tk.StringVar(value=self.cfg.get("output.LastChoice", "session"))
        v_auto = tk.BooleanVar(value=self.cfg.get("output.AutoOpenResults", "1") == "1")
        pad = dict(padx=16, anchor="w")

        def head(t):
            tk.Label(win, text=t, bg=C["panel"], fg=C["head"], font=(W.FONTS["ui_b"], 10)).pack(pady=(12, 2), **pad)

        head("zip ごとの出力フォルダ")
        W.dark_check(win, "zip を取り込んだときに出力先を聞く", v_ask).pack(**pad)
        tk.Label(win, text="聞かないときの出力先", bg=C["panel"], fg=C["muted"], font=(W.FONTS["ui"], 9)).pack(pady=(6, 0), **pad)
        W.dark_radio(win, "新しいフォルダ（Reports\\Sessions\\<zip名>）", v_last, "session").pack(padx=28, anchor="w")
        W.dark_radio(win, "いつもの場所（Reports\\QA / deals）", v_last, "default").pack(padx=28, anchor="w")
        tk.Label(win, text="同じ名前のフォルダがあるとき", bg=C["panel"], fg=C["muted"], font=(W.FONTS["ui"], 9)).pack(pady=(6, 0), **pad)
        W.dark_radio(win, "番号を付ける（_2, _3 …）", v_col, "number").pack(padx=28, anchor="w")
        W.dark_radio(win, "日時を付ける（_YYYYMMDD_HHMM）", v_col, "timestamp").pack(padx=28, anchor="w")
        head("終わったとき")
        W.dark_check(win, "結果一覧を自動で開く", v_auto).pack(**pad)
        self._settings_extra(win)
        bar = tk.Frame(win, bg=C["panel"])
        bar.pack(fill="x", padx=16, pady=14)

        def ok():
            self.cfg["output.Collision"] = v_col.get()
            self.cfg["output.AskSession"] = "1" if v_ask.get() else "0"
            self.cfg["output.LastChoice"] = v_last.get()
            self.cfg["output.AutoOpenResults"] = "1" if v_auto.get() else "0"
            self._settings_apply_extra()
            self.save_config()
            win.destroy()

        ttk.Button(bar, text="保存", style="Accent.TButton", command=ok).pack(side="right")
        ttk.Button(bar, text="閉じる", command=win.destroy).pack(side="right", padx=6)
        return win

    def _settings_extra(self, win):
        pad = dict(padx=16, anchor="w")
        self._extra_vars = {
            "theme": tk.StringVar(value=self.cfg.get("ui.Theme", "norn")),
            "sound": tk.BooleanVar(value=self.cfg.get("notify.Sound", "1") == "1"),
            "toast": tk.BooleanVar(value=self.cfg.get("notify.Toast", "1") == "1"),
            "flash": tk.BooleanVar(value=self.cfg.get("notify.Flash", "1") == "1"),
            "analysis_tool": tk.StringVar(value=self.cfg.get("tools.AnalysisTool", "")),
        }
        v = self._extra_vars
        tk.Label(win, text="外部の分析ツール（任意）", bg=C["panel"], fg=C["head"],
                 font=(W.FONTS["ui_b"], 10)).pack(pady=(12, 2), **pad)
        tk.Label(win, text="結果一覧の［分析ツールで開く］で使う実行ファイル（.py / .exe）かフォルダ。"
                           "空でも BT 実行と結果確認はできます。",
                 bg=C["panel"], fg=C["muted"], font=(W.FONTS["ui"], 9),
                 wraplength=420, justify="left").pack(**pad)
        row = tk.Frame(win, bg=C["panel"])
        row.pack(fill="x", padx=16, pady=(4, 0))
        ttk.Entry(row, textvariable=v["analysis_tool"]).pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="選ぶ…", command=lambda: self._pick_analysis_tool(win)).pack(side="left", padx=(6, 0))
        W.dark_check(win, "音を鳴らす", v["sound"]).pack(**pad)
        W.dark_check(win, "Windows の通知（トースト）を出す", v["toast"]).pack(**pad)
        W.dark_check(win, "タスクバーを点滅させる", v["flash"]).pack(**pad)
        tk.Label(win, text="配色（次に開いたときに切り替わります）", bg=C["panel"], fg=C["head"],
                 font=(W.FONTS["ui_b"], 10)).pack(pady=(12, 2), **pad)
        for key, label in W.THEME_NAMES.items():
            W.dark_radio(win, label, v["theme"], key).pack(padx=28, anchor="w")

    def _settings_apply_extra(self):
        v = getattr(self, "_extra_vars", {})
        if not v:
            return
        if v["theme"].get() != self.cfg.get("ui.Theme", "norn"):
            self._log("配色は次に開いたときに切り替わります")
        self.cfg["ui.Theme"] = v["theme"].get()
        self.cfg["notify.Sound"] = "1" if v["sound"].get() else "0"
        self.cfg["notify.Toast"] = "1" if v["toast"].get() else "0"
        self.cfg["notify.Flash"] = "1" if v["flash"].get() else "0"
        if "analysis_tool" in v:
            self.cfg["tools.AnalysisTool"] = v["analysis_tool"].get().strip()

    def _pick_analysis_tool(self, win):
        from tkinter import filedialog
        picked = filedialog.askopenfilename(
            parent=win, title="分析ツールの実行ファイルを選んでください（.py / .exe）",
            filetypes=[("分析ツール", "*.py *.exe"), ("すべて", "*.*")])
        if picked and "analysis_tool" in getattr(self, "_extra_vars", {}):
            self._extra_vars["analysis_tool"].set(picked)

    def _log(self, msg: str):
        line = datetime.now().strftime("%H:%M:%S") + "  " + msg
        self.log.configure(state="normal")
        self.log.insert("end", line + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")
        if self.busy and self.run_log_path:
            try:
                with open(self.run_log_path, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
            except OSError:
                pass

    # ---------- results ----------
    def _selected_sessions(self) -> list[Path]:
        return [self._res_paths[i] for i in self.res.curselection()
                if i < len(getattr(self, "_res_paths", [])) and self._res_paths[i].exists()]

    def open_result_dir(self):
        sel = self._selected_sessions()
        d = sel[0] if sel else Path(getattr(self, "result_dir", SESS_DIR) or SESS_DIR)
        d.mkdir(parents=True, exist_ok=True)
        self._open_path(d)

    def reveal_selected(self):
        sel = self._selected_sessions()
        if not sel:
            self.open_result_dir()
            return
        p = sel[0]
        if os.name == "nt":
            subprocess.run(["explorer", "/select,", str(p)])
        else:
            self._open_path(p.parent)

    def zip_selected(self):
        """選んだセッションフォルダを丸ごと zip（中の zip は除く）。"""
        sel = [p for p in self._selected_sessions() if p.parent == SESS_DIR]
        if not sel:
            messagebox.showinfo(APP_NAME, "zip にしたいセッションを、最近の結果の一覧でクリックして選んでください（Ctrl+クリックで複数）")
            return
        stamp = datetime.now().strftime("%Y%m%d_%H%M")
        zpath = ROOT / "Reports" / f"results_{stamp}.zip"
        n = 0
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
            for folder in sel:
                for f in sorted(folder.rglob("*")):
                    if f.is_file() and f.suffix.lower() != ".zip":
                        z.write(f, f.relative_to(folder.parent))
                        n += 1
        self._log(f"zip  {zpath}  ({len(sel)} sessions, {n} files)")
        self._open_path(zpath.parent)
        if os.name == "nt":
            try:
                subprocess.run(["explorer", "/select,", str(zpath)])
            except Exception:
                pass

    def _open_path(self, path: Path):
        path = Path(path)
        if os.name == "nt":
            os.startfile(path)  # type: ignore
        elif sys.platform == "darwin":
            subprocess.run(["open", str(path)])
        else:
            subprocess.run(["xdg-open", str(path)])

    def _pick_term(self):
        p = filedialog.askopenfilename(title="terminal64.exe", filetypes=[("exe", "*.exe"), ("all", "*.*")])
        if p:
            self.apply_terminal(Path(p))

    def _pick_data(self):
        p = filedialog.askdirectory(title="データフォルダ（MQL5がある場所）")
        if p:
            self.v_data.set(p)
            self.refresh_experts()
            self.refresh_sets()

    def _pick_sets(self):
        p = filedialog.askdirectory(title="セットフォルダ")
        if p:
            self.v_sets.set(p)
            self.refresh_sets()

    def pick_mt5_folder(self):
        p = filedialog.askdirectory(title="MT5フォルダ（terminal64.exe がある場所）")
        if not p:
            return
        self.apply_mt5_folder(Path(p))

    def apply_mt5_folder(self, folder: Path):
        exe = find_terminal64(folder)
        if not exe:
            messagebox.showerror(APP_NAME, f"このフォルダに terminal64.exe が見つかりません。\n{folder}\n\nMT5 を入れたフォルダ（terminal64.exe があるところ）を選んでください")
            return
        self.apply_terminal(exe)

    def apply_terminal(self, exe: Path):
        data, portable = resolve_data_folder(exe)
        self.v_term.set(str(exe))
        self.v_data.set(str(data))
        self.v_port.set(portable)
        self._log(f"端末  {exe}")
        self._log(f"データ {data}  portable={portable}")
        self.refresh_experts()
        self.refresh_sets()
        self.save_config()

    def scan_common(self):
        found = common_mt5_folders()
        if not found:
            messagebox.showinfo(APP_NAME, "よくある場所には MT5 が見つかりませんでした。\n［MT5フォルダを選ぶ］で terminal64.exe があるフォルダを選んでください")
            return
        names = [str(p) for p in found]
        win = tk.Toplevel(self)
        win.title("見つかったMT5")
        win.configure(bg=C["bg"])
        win.geometry("560x280")
        lb = tk.Listbox(win, bg=C["row"], fg=C["text"], selectbackground=C["accent2"],
                        font=(W.FONTS["mono"], 9), relief="flat")
        lb.pack(fill="both", expand=True, padx=10, pady=10)
        for n in names:
            lb.insert("end", n)

        def use():
            s = lb.curselection()
            if not s:
                return
            self.apply_mt5_folder(Path(lb.get(s[0])))
            win.destroy()

        ttk.Button(win, text="これを使う", style="Accent.TButton", command=use).pack(pady=(0, 10))

    def _reload_profiles(self):
        items = parse_terminals(self.cfg.get("paths.Terminals", ""))
        if not items:
            # seed from current
            cur = self.v_data.get().strip() or self.v_term.get().strip()
            if cur:
                items = [("いまの端末", str(Path(self.v_term.get()).parent if self.v_term.get() else cur))]
        self._profiles = items
        self.cb_prof["values"] = [n for n, _ in items]
        if items and not self.v_profile.get():
            self.v_profile.set(items[0][0])

    def _on_profile(self, _=None):
        name = self.v_profile.get()
        for n, p in getattr(self, "_profiles", []):
            if n == name:
                self.apply_mt5_folder(Path(p))
                return

    def save_profile(self):
        folder = str(Path(self.v_term.get()).parent) if self.v_term.get() else self.v_data.get()
        if not folder:
            return
        name = simple_ask(self, "端末の名前", "口座A や 口座B など")
        if not name:
            return
        items = parse_terminals(self.cfg.get("paths.Terminals", ""))
        items = [(n, p) for n, p in items if n != name]
        items.append((name, folder))
        self.cfg["paths.Terminals"] = dump_terminals(items)
        self.save_config()
        self._reload_profiles()
        self.v_profile.set(name)
        self._log(f"端末を保存  {name} = {folder}")

    def _on_close(self):
        if self.busy:
            if not messagebox.askokcancel(APP_NAME, "実行中です。閉じますか？\n（MT5 は動いたまま残ります。次に開いたとき「再開」できます）"):
                return
        try:
            self.save_config()
        except Exception:
            pass
        self._closing = True
        try:
            for aid in self.tk.call("after", "info"):
                self.after_cancel(aid)
        except tk.TclError:
            pass
        self.destroy()


def simple_ask(parent, title: str, hint: str) -> str:
    win = tk.Toplevel(parent)
    win.title(title)
    win.configure(bg=C["bg"])
    win.geometry("360x140")
    win.transient(parent)
    ttk.Label(win, text=hint, style="Muted.TLabel").pack(pady=(12, 4))
    var = tk.StringVar()
    dark_entry(win, var).pack(fill="x", padx=16)
    out = {"v": ""}

    def ok():
        out["v"] = var.get().strip()
        win.destroy()

    ttk.Button(win, text="保存", style="Accent.TButton", command=ok).pack(pady=12)
    win.wait_window()
    return out["v"]


def main():
    ensure_dirs()
    try:
        import tkinter  # noqa: F401
    except ImportError:
        print("tkinter が無い。Microsoft Store版のPythonだと欠けやすい。")
        print("python.org の Windowsインストーラ（Add python.exe to PATH）を入れて。")
        input("Enter で閉じる...")
        return
    app = App()
    app.mainloop()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        import traceback
        err = traceback.format_exc()
        print(err)
        try:
            Path(__file__).resolve().parent.joinpath("launch_error.txt").write_text(err, encoding="utf-8")
        except Exception:
            pass
        input("エラー。Enter で閉じる...")
