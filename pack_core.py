# -*- coding: utf-8 -*-
"""パック作成（Pack Builder）の中身。tkinter に依存しない・標準ライブラリだけ（BT_Runner）。

流れ: .set を読む（parse_set）→ EA を判定（detect_ea）→ 条件と期間を付ける（Entry）
     → ジョブに展開（expand_jobs）→ メモリの中でパックを作ってチェック（build_pack）→ packs/<名前>/ と zip に書く。
zip の形は SET_RULES_ja.md のまま（jobs.csv / README_ja.md / sets/*.set）。
"""
from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import re
import sys
import zipfile
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "tools"))
import bt_core as core  # noqa: E402
import check_pack  # noqa: E402

VERSION = "v2.18"
BOM8 = b"\xef\xbb\xbf"
# MT5 が保存した set の2行目:  ; this file contains [last used ]input parameters for testing/optimizing <EA> expert advisor
HEADER_RE = re.compile(r"^\s*;\s*this file contains (?:last used )?input parameters for testing/optimizing (.+?) expert advisor\s*$", re.I)
# 名前=値||開始||刻み||終了||Y/N 。開始・刻み・終了が数字か true/false のときだけ（文字列の値の || は触らない）
_NUM = r"(?:[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?|true|false)"
OPT_RE = re.compile(r"^([^;=\s][^=]*)=(.*)\|\|(" + _NUM + r")\|\|(" + _NUM + r")\|\|(" + _NUM + r")\|\|([YN])\s*$")
SECRET_RE = check_pack.SECRET_RE
LABEL_MAX = 40
PACK_NAME_MAX = 60
PREFIX_RE = re.compile(r"^[A-Z]$")
TF_LIST = core.TF_LIST
MODELS = ("0", "1", "2", "4")


# ------------------------------------------------------------------ .set の読み書き
def decode_set(data: bytes) -> tuple[str, str]:
    """(文字列, 文字コード名)。UTF-16LE（BOM あり/なし）・UTF-16BE・UTF-8（BOM あり/なし）・cp932。"""
    if data[:2] == b"\xff\xfe":
        return data[2:].decode("utf-16-le", errors="replace"), "utf-16le-bom"
    if data[:2] == b"\xfe\xff":
        return data[2:].decode("utf-16-be", errors="replace"), "utf-16be-bom"
    if data[:3] == BOM8:
        return data[3:].decode("utf-8", errors="replace"), "utf-8-bom"
    if len(data) >= 4 and data[1::2].count(0) > len(data) // 4:
        return data.decode("utf-16-le", errors="replace"), "utf-16le"
    try:
        return data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return data.decode("cp932", errors="replace"), "cp932"


def split_lines(text: str) -> list[str]:
    """CRLF / LF / CR のどれでも。最後の改行のうしろの空行は数えない。ほかの文字（\\x0b など）では切らない。"""
    lines = re.split(r"\r\n|\n|\r", text)
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def render_set(lines: list[str]) -> bytes:
    """MT5 と同じ形（UTF-16LE・BOM 付き・CRLF）。"""
    return b"\xff\xfe" + ("\r\n".join(lines) + "\r\n").encode("utf-16-le")


@dataclass
class SetFile:
    name: str                 # 元のファイル名
    raw: bytes
    text: str
    encoding: str
    lines: list[str]
    header_ea: str = ""       # 見出しの EA 名（無ければ ""）

    @property
    def sha(self) -> str:
        return hashlib.sha1(self.raw).hexdigest()[:12]

    def normalized(self) -> tuple[list[str], list[str], int]:
        """(|| を外した行, 最適化 Y だった入力, 外した行の数)。ほかの行は1文字も変えない。"""
        out, ys, n = [], [], 0
        for line in self.lines:
            m = OPT_RE.match(line)
            if m:
                out.append(f"{m.group(1)}={m.group(2)}")
                n += 1
                if m.group(6) == "Y":
                    ys.append(m.group(1).strip())
            else:
                out.append(line)
        return out, ys, n

    def inputs(self) -> dict:
        """{入力名: 値}（|| を外したあと）。"""
        d = {}
        for line in self.normalized()[0]:
            if not line.strip() or line.lstrip().startswith(";") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            d[k.strip()] = v
        return d

    def secret_like(self) -> list[str]:
        """秘密情報っぽい入力の名前（値は返さない）。"""
        out = []
        for k, v in self.inputs().items():
            if SECRET_RE.search(k + "=") or SECRET_RE.search(v):
                out.append(k)
        return out

    def comment_secret_words(self) -> list[str]:
        out = []
        for line in self.lines:
            if line.lstrip().startswith(";"):
                m = SECRET_RE.search(line)
                if m:
                    out.append(m.group(1))
        return out


def parse_set(data: bytes, name: str) -> SetFile:
    text, enc = decode_set(data)
    lines = split_lines(text)
    ea = ""
    for line in lines[:6]:
        m = HEADER_RE.match(line)
        if m:
            ea = m.group(1).strip()
            break
    return SetFile(name=name, raw=data, text=text, encoding=enc, lines=lines, header_ea=ea)


def read_set_file(path: Path) -> SetFile:
    path = Path(path)
    return parse_set(path.read_bytes(), path.name)


# ------------------------------------------------------------------ EA の判定
@dataclass
class Detect:
    expert: str | None        # jobs.csv の expert 列に入れる値（フォルダが要るときは a\\Dup）
    how: str                  # header / header_missing / header_dup / name / none
    candidates: list[str] = field(default_factory=list)

    @property
    def label(self) -> str:
        return {"header": "見出し", "header_missing": "見出し（ex5 なし）", "header_dup": "同じ名前が複数",
                "name": "ファイル名（候補）", "none": "不明", "manual": "手で選択"}.get(self.how, self.how)


def _norm(s: str) -> str:
    return re.sub(r"[._\-\s]+", "_", s).lower()


def expert_value(rel: str, experts: list[str]) -> str:
    """名前が1つだけならフォルダなし（手作りパックと同じ）、同じ名前が複数ならフォルダ付き（a\\Dup）。"""
    base = rel.replace("\\", "/").split("/")[-1]
    same = [e for e in experts if e.replace("\\", "/").split("/")[-1].lower() == base.lower()]
    return base if len(same) <= 1 else rel.replace("/", "\\")


def detect_ea(sf: SetFile, experts: list[str]) -> Detect:
    """experts: MQL5\\Experts の下の相対名（拡張子なし、/ 区切り）。空ならデータフォルダが無い。"""
    by_base: dict[str, list[str]] = {}
    for e in experts:
        by_base.setdefault(e.replace("\\", "/").split("/")[-1].lower(), []).append(e)
    if sf.header_ea:
        hits = by_base.get(sf.header_ea.lower(), [])
        if len(hits) == 1:
            return Detect(expert_value(hits[0], experts), "header", hits)
        if len(hits) > 1:
            return Detect(None, "header_dup", hits)
        return Detect(sf.header_ea, "header_missing" if experts else "header", [])
    stem = _norm(Path(sf.name).stem)
    best, best_len = [], 0
    for base, rels in by_base.items():
        b = _norm(base)
        if b and stem.startswith(b) and len(b) >= 3:
            if len(b) > best_len:
                best, best_len = list(rels), len(b)
            elif len(b) == best_len:
                best.extend(rels)
    if len(best) == 1:
        return Detect(expert_value(best[0], experts), "name", best)
    if len(best) > 1:
        return Detect(None, "header_dup", best)
    return Detect(None, "none", [])


def profile_inputs(data_folder: Path | None, expert: str) -> dict | None:
    """端末の MQL5\\Profiles\\Tester\\<EA>.set（最後に使った入力）があれば、その入力。"""
    if not data_folder or not expert:
        return None
    base = expert.replace("\\", "/").split("/")[-1]
    p = Path(data_folder) / "MQL5" / "Profiles" / "Tester" / f"{base}.set"
    if not p.is_file():
        return None
    try:
        return read_set_file(p).inputs()
    except OSError:
        return None


def compare_inputs(sf: SetFile, prof: dict | None) -> tuple[list[str], list[str]]:
    """(この set にあって端末の set に無い入力, 端末の set にあってこの set に無い入力)。"""
    if prof is None:
        return [], []
    mine = sf.inputs()
    return sorted(set(mine) - set(prof)), sorted(set(prof) - set(mine))


# ------------------------------------------------------------------ 名前
def safe_ascii(s: str, keep: str = "") -> str:
    return re.sub(r"[^A-Za-z0-9" + re.escape(keep) + r"]", "", s or "")


def ea_short(name: str, n: int = 12) -> str:
    """EA 名を短く。末尾の版（v2.67 / 2_66 など）は残す: SampleEA_v1.00 → SampleEA100。"""
    base = (name or "").replace("\\", "/").split("/")[-1]
    s = safe_ascii(base)
    if len(s) <= n:
        return s or "EA"
    m = re.match(r"^(.*?)[_ .-]*v?(\d+(?:[._]\d+)*)$", base, re.I)
    if m and safe_ascii(m.group(1)):
        ver = re.sub(r"\D", "", m.group(2))[:4]
        return safe_ascii(m.group(1))[:max(1, n - len(ver))] + ver
    return s[:n]


def sym_short(sym: str) -> str:
    return safe_ascii(sym) or "SYM"


def period_tag(name: str, frm: str, to: str) -> str:
    t = safe_ascii(name)
    if t:
        return t[:12]
    a, b = core.parse_date(frm), core.parse_date(to)
    if a and b:
        return f"{a:%Y%m}_{b:%Y%m}"
    return "P"


def label_number(prefix: str, n: int) -> str:
    """A01…A99 → B01…（100本を超えたら次の文字）。"""
    p = prefix if PREFIX_RE.match(prefix or "") else "A"
    k, num = divmod(n - 1, 99)
    letter = chr(min(ord("Z"), ord(p) + k))
    return f"{letter}{num + 1:02d}"


def make_label(prefix: str, n: int, ea: str, sym: str, ptag: str, extra: str = "") -> str:
    head = label_number(prefix, n)
    e, s = ea_short(ea), sym_short(sym)
    tail = [x for x in (ptag, extra) if x]

    def join(e_, s_):
        return "_".join([head, e_, s_] + tail)

    lab = join(e, s)
    while len(lab) > LABEL_MAX and len(e) > 3:
        e = e[:-1]
        lab = join(e, s)
    while len(lab) > LABEL_MAX and len(s) > 3:
        s = s[:-1]
        lab = join(e, s)
    return lab[:LABEL_MAX].rstrip("_")


def safe_label(text: str) -> str:
    s = re.sub(r"[^A-Za-z0-9_]", "_", (text or "").strip())
    s = re.sub(r"_+", "_", s).strip("_")
    return s[:LABEL_MAX]


def safe_pack_name(text: str) -> str:
    s = re.sub(r"[^A-Za-z0-9_\-]", "_", (text or "").strip())
    s = re.sub(r"_+", "_", s).strip("_-")
    return s[:PACK_NAME_MAX] or "Pack"


def default_pack_name(experts: list[str], today: datetime | None = None) -> str:
    d = (today or datetime.now()).strftime("%Y%m%d")
    names = sorted({ea_short(e, 20) for e in experts if e})
    head = names[0] if len(names) == 1 else ("Mix" if names else "Pack")
    return safe_pack_name(f"{head}_{d}")


def name_taken(name: str, dirs) -> bool:
    for d in dirs:
        if not d:
            continue
        d = Path(d)
        if (d / name).exists() or (d / f"{name}.zip").exists():
            return True
    return False


def unique_pack_name(name: str, dirs) -> str:
    """packs\\ か Reports\\Sessions\\ に同じ名前があれば _b, _c …（SET_RULES §2 と同じ。上書きしない）。"""
    name = safe_pack_name(name)
    if not name_taken(name, dirs):
        return name
    for c in "bcdefghijklmnopqrstuvwxyz":
        cand = f"{name[:PACK_NAME_MAX - 2]}_{c}"
        if not name_taken(cand, dirs):
            return cand
    k = 2
    while name_taken(f"{name[:PACK_NAME_MAX - 4]}_{k}", dirs):
        k += 1
    return f"{name[:PACK_NAME_MAX - 4]}_{k}"


# ------------------------------------------------------------------ 条件・期間・ジョブ
@dataclass
class Period:
    name: str
    frm: str
    to: str
    on: bool = True


@dataclass
class Cond:
    symbol: str = ""
    tf: str = "H1"
    model: str = "1"
    deposit: str = "3000"
    currency: str = "USD"
    leverage: str = "100"


@dataclass
class Variation:
    """P4: 入力を1つ選んで値を並べる（値ごとにジョブが増える）。"""
    param: str = ""
    values: list[str] = field(default_factory=list)


@dataclass
class Entry:
    id: str
    set: SetFile
    expert: str | None = None
    how: str = "none"
    cond: Cond | None = None
    periods: list[Period] = field(default_factory=list)
    labels: dict = field(default_factory=dict)      # ジョブのキー → 手で直したラベル
    variation: Variation | None = None
    candidates: list[str] = field(default_factory=list)


def new_entry(sf: SetFile, experts: list[str], idx: int) -> Entry:
    d = detect_ea(sf, experts)
    return Entry(id=f"s{idx:03d}_{sf.sha}", set=sf, expert=d.expert, how=d.how, candidates=d.candidates)


def parse_values(text: str) -> list[str]:
    """「0.1,0.2,0.3」か「開始:終了:刻み」（例 0.1:0.5:0.1）。"""
    t = (text or "").strip()
    if not t:
        return []
    m = re.fullmatch(r"\s*([-+]?[\d.]+)\s*:\s*([-+]?[\d.]+)\s*:\s*([-+]?[\d.]+)\s*", t)
    if m:
        a, b, s = (float(x) for x in m.groups())
        if s <= 0 or b < a:
            return []
        dec = max(len(x.split(".")[1]) if "." in x else 0 for x in m.groups())
        out, v, k = [], a, 0
        while v <= b + 1e-9 and k < 1000:
            out.append(f"{v:.{dec}f}" if dec else str(int(round(v))))
            k += 1
            v = a + s * k
        return out
    return [x.strip() for x in re.split(r"[,、\s]+", t) if x.strip()]


def value_tag(v: str) -> str:
    return safe_ascii(v.replace(".", "p").replace("-", "m"))[:8] or "v"


def expand_jobs(entries: list[Entry], prefix: str = "A") -> list[dict]:
    """セット × ON の期間（× 振る値）でジョブを作る。ラベルは通し番号。手で直したラベルがあればそれ。"""
    jobs, n, used = [], 0, set()
    for e in entries:
        if not e.cond:
            continue
        vals = [None]
        if e.variation and e.variation.param and e.variation.values:
            vals = list(e.variation.values)
        for p in e.periods:
            if not p.on:
                continue
            for v in vals:
                n += 1
                key = f"{p.name}|{p.frm}|{p.to}|{'' if v is None else v}"
                extra = ""
                if v is not None:
                    extra = ea_short(e.variation.param, 6) + value_tag(v)
                lab = e.labels.get(key) or make_label(prefix, n, e.expert or "EA", e.cond.symbol,
                                                      period_tag(p.name, p.frm, p.to), extra)
                base, k = lab, 2
                while lab in used:
                    lab = f"{base[:LABEL_MAX - 3]}_{k}"
                    k += 1
                used.add(lab)
                jobs.append({
                    "enabled": "1", "label": lab, "expert": e.expert or "", "set": f"{lab}.set",
                    "symbol": e.cond.symbol, "tf": e.cond.tf, "from": p.frm, "to": p.to,
                    "model": e.cond.model, "deposit": e.cond.deposit,
                    "currency": core.norm_currency(e.cond.currency) or e.cond.currency,
                    "leverage": core.norm_leverage(e.cond.leverage) or e.cond.leverage,
                    "_entry": e.id, "_key": key, "_period": p.name, "_value": v,
                })
    return jobs


def set_lines_for(e: Entry, job: dict, now: datetime | None = None) -> list[str]:
    lines, _, _ = e.set.normalized()
    v = job.get("_value")
    if v is not None and e.variation and e.variation.param:
        name = e.variation.param
        out = []
        for line in lines:
            if not line.lstrip().startswith(";") and "=" in line and line.split("=", 1)[0].strip() == name:
                out.append(f"{line.split('=', 1)[0]}={v}")
            else:
                out.append(line)
        lines = out
    desc = f"; PackBuilder {VERSION}  {job['label']}  ← {e.set.name}" + (f"  ({e.variation.param}={v})" if v is not None else "")
    return with_mt5_header(lines, core.ea_base_name(e.expert) or e.set.header_ea, [desc], now)


def mt5_header_lines(ea: str, now: datetime | None = None) -> list[str]:
    """MT5 が保存する .set の最初の2行（v2.13）。EA 名はこの2行目から読まれる（HEADER_RE）。"""
    t = (now or datetime.now()).strftime("%Y.%m.%d %H:%M:%S")
    return [f"; saved on {t}", f"; this file contains input parameters for testing/optimizing {ea} expert advisor"]


def with_mt5_header(lines: list[str], ea: str, desc: list[str], now: datetime | None = None) -> list[str]:
    """v2.13: 見出し（; this file contains … <EA> expert advisor）を2行目に置き、そのあとに説明のコメント desc、
    そのあとに入力の行。元に見出しがあれば（EA 名が同じなら）そのまま使い、無ければ MT5 と同じ形で足す。
    入力の行（; で始まらない行）は1文字も変えない。ea が空なら見出しは足さない。"""
    hi = next((i for i, x in enumerate(lines[:6]) if HEADER_RE.match(x)), None)
    if hi is not None:
        m = HEADER_RE.match(lines[hi])
        if ea and m.group(1).strip().lower() != ea.lower():   # 選んだ EA と違う見出しは、選んだ EA に直す
            lines = lines[:hi] + [mt5_header_lines(ea, now)[1]] + lines[hi + 1:]
        return lines[:hi + 1] + desc + lines[hi + 1:]
    if not ea:
        return desc + lines
    return mt5_header_lines(ea, now) + desc + lines


# ------------------------------------------------------------------ 作成前のチェック（パック作成だけの項目）
def entry_issues(e: Entry, local: bool = False) -> list[tuple[str, str]]:
    """[(error|warn|info, 文)]。値は出さない。"""
    out = []
    nm = e.set.name
    if not e.expert:
        out.append(("error", f"{nm}: EA が決まっていません → 一覧から ex5 を選んでください"
                    + (f"（候補: {', '.join(e.candidates[:4])}）" if e.candidates else "")))
    elif e.how == "header_missing":
        out.append(("warn", f"{nm}: 見出しの EA「{e.expert}」が MQL5\\Experts にありません（回す前に ex5 を置いてください）"))
    elif e.how == "name":
        out.append(("info", f"{nm}: EA はファイル名から推測しました（{e.expert}）。違っていたら選び直してください"))
    if not e.cond:
        out.append(("error", f"{nm}: 条件（銘柄・足・期間など）がまだ付いていません"))
    else:
        c = e.cond
        if not c.symbol.strip():
            out.append(("error", f"{nm}: 銘柄が空です"))
        elif not c.symbol.isascii():
            out.append(("error", f"{nm}: 銘柄に英数字以外が入っています"))
        if c.tf not in TF_LIST:
            out.append(("error", f"{nm}: 足が違います: {c.tf}"))
        if c.model not in MODELS:
            out.append(("error", f"{nm}: モデルは 0/1/2/4"))
        if not str(c.deposit).isdigit():
            out.append(("error", f"{nm}: 証拠金は整数: {c.deposit}"))
        if c.currency and core.norm_currency(c.currency) is None:
            out.append(("error", f"{nm}: 通貨は英字3文字: {c.currency}"))
        if c.leverage and core.norm_leverage(c.leverage) is None:
            out.append(("error", f"{nm}: レバは正の整数: {c.leverage}"))
        on = [p for p in e.periods if p.on]
        if not on:
            out.append(("error", f"{nm}: ON の期間がありません"))
        for p in on:
            a, b = core.parse_date(p.frm), core.parse_date(p.to)
            if not a or not b:
                out.append(("error", f"{nm}: 期間「{p.name}」の日付の書き方が違います（YYYY.MM.DD）"))
            elif a > b:
                out.append(("error", f"{nm}: 期間「{p.name}」の From が To より後です"))
    _, ys, _ = e.set.normalized()
    if ys:
        out.append(("warn", f"{nm}: 最適化 ON（Y）だった入力 {len(ys)} 個は、いまの値で回します: {', '.join(ys[:8])}"
                    + (" …" if len(ys) > 8 else "")))
    sec = e.set.secret_like()
    if sec:
        if local:
            out.append(("warn", f"{nm}: 秘密情報っぽい入力 {', '.join(sec[:6])}（値は表示しません）。このPCだけで回すパックなので作れますが、共有しないでください"))
        else:
            out.append(("error", f"{nm}: 秘密情報っぽい入力 {', '.join(sec[:6])} があります（値は表示しません）"
                        " → その入力を空にして保存し直すか、「このPCだけで回す」を ON にしてください"))
    if e.variation and e.variation.param:
        if e.variation.param not in e.set.inputs():
            out.append(("error", f"{nm}: 振る入力「{e.variation.param}」がセットにありません"))
        if not e.variation.values:
            out.append(("error", f"{nm}: 振る値がありません"))
    return out


# ------------------------------------------------------------------ README
MODEL_NAME = {"0": "全ティック", "1": "1分足OHLC", "2": "始値のみ", "4": "実ティック"}


def readme_text(name: str, entries: list[Entry], jobs: list[dict], note: str = "", local: bool = False,
                warn_lines=()) -> str:
    eas = sorted({j["expert"] for j in jobs})
    by_id = {e.id: e for e in entries}
    L = [f"# {name} — {', '.join(eas) or 'EA'} のバックテスト（{len(jobs)} 本）", ""]
    L.append(f"BT_Runner {VERSION} の「パック作成」で作りました（{datetime.now():%Y-%m-%d %H:%M}）。"
             "BT_Runner の「取り込む」やドロップ、またはパック作成の「ランナーに登録」でそのまま回せます。")
    if local:
        L += ["", "> **このPCだけで回すパック（_LOCAL）です。** セットに秘密情報っぽい入力があります。ルームなどに共有しないでください。"]
    L += ["", "## 共通の条件", "- 遅延（ExecutionMode）はランナーの設定（全ジョブ共通）の値で回ります。",
          "- 通貨・レバは jobs.csv の `currency` / `leverage` 列に書いてあります（BT_Runner v2.02 以降で有効。v2.01 では画面の値）。", "",
          "| セット | 銘柄 | 足 | モデル | 証拠金 | 通貨 | レバ | 期間 |", "|---|---|---|---|---|---|---|---|"]
    for e in entries:
        if not e.cond:
            continue
        ps = " / ".join(f"{p.name} {p.frm}〜{p.to}" for p in e.periods if p.on)
        c = e.cond
        L.append(f"| {e.set.name} | {c.symbol} | {c.tf} | {MODEL_NAME.get(c.model, c.model)} | {c.deposit} | "
                 f"{c.currency} | {c.leverage} | {ps} |")
    L += ["", "## ロットの扱い・変えた入力",
          "- セットは MT5 のテスターで保存したものを、そのまま使っています。変えたのは、最適化の書き方（`||開始||刻み||終了||Y/N`）を外したことだけです。",
          "- ロット（単利・複利）は、元のセットの値のままです。"]
    for e in entries:
        _, ys, n = e.set.normalized()
        if ys:
            L.append(f"- {e.set.name}: 最適化 ON（Y）だった入力は、いまの値で回します: {', '.join(ys)}")
        if e.variation and e.variation.param:
            L.append(f"- {e.set.name}: 入力 `{e.variation.param}` を {', '.join(e.variation.values)} に振っています（値ごとに1本）")
    L += ["", "## 準備",
          "- 必要な ex5 を `MQL5\\Experts`（またはそのサブフォルダ）に置いてください。同じ名前の ex5 を2つ置かないこと。"]
    for ea in eas:
        L.append(f"  - `{ea}.ex5`")
    syms = sorted({j["symbol"] for j in jobs})
    L.append(f"- 銘柄の履歴: {', '.join(syms)}（MT5 で一度チャートを開くと入ります）")
    L += ["", "## ジョブの一覧", "", "| ラベル | EA | 元のセット | 銘柄 | 足 | 期間 | 証拠金 | 通貨 | レバ |",
          "|---|---|---|---|---|---|---|---|---|"]
    for j in jobs:
        e = by_id.get(j["_entry"])
        L.append(f"| {j['label']} | {j['expert']} | {e.set.name if e else ''} | {j['symbol']} | {j['tf']} | "
                 f"{j['from']}〜{j['to']} | {j['deposit']} | {j['currency']} | {j['leverage']} |")
    L += ["", "## 合わないことがわかっている点・注意"]
    if warn_lines:
        L += [f"- {w}" for w in warn_lines]
    else:
        L.append("- とくになし")
    L += ["", "## 確かめたことと、確かめていないこと",
          "- 作ったときに check_pack と同じチェックをかけました（エラー 0）。",
          "- まだ BT は回していません（短い期間で1〜2本試して、レポートの Inputs にセットの値が出ているか確かめてください）。"]
    if note.strip():
        L += ["", "## メモ", note.strip()]
    return "\n".join(L) + "\n"


# ------------------------------------------------------------------ 作成
@dataclass
class BuildResult:
    ok: bool
    name: str
    folder: Path | None
    zip: Path | None
    errors: list[str]
    warns: list[str]
    infos: list[str]
    jobs: list[dict]


def jobs_csv_bytes(jobs: list[dict]) -> bytes:
    rows = [{k: j.get(k, "") for k in core.JOB_FIELDS} for j in jobs]
    return BOM8 + core.jobs_to_csv_text(rows).encode("utf-8")


def build_pack(packs_dir: Path, name: str, entries: list[Entry], prefix: str = "A", note: str = "",
               local: bool = False, taken_dirs=(), secrets: Path | None = None) -> BuildResult:
    """メモリの中で作ってチェックし、エラーが無いときだけ packs_dir/<名前>/ と packs_dir/<名前>.zip に書く。"""
    packs_dir = Path(packs_dir)
    errors, warns, infos = [], [], []
    base = safe_pack_name(name)
    if local and not base.endswith("_LOCAL"):
        base = safe_pack_name(base[:PACK_NAME_MAX - 6] + "_LOCAL")
    final = unique_pack_name(base, [packs_dir, *taken_dirs])
    if final != base:
        infos.append(f"同じ名前があるので「{final}」にしました（上書きしません）")
    if not PREFIX_RE.match(prefix or ""):
        errors.append(f"頭文字は A〜Z の1文字: {prefix!r}")
    for e in entries:
        for lvl, msg in entry_issues(e, local):
            (errors if lvl == "error" else warns if lvl == "warn" else infos).append(msg)
    jobs = expand_jobs(entries, prefix if PREFIX_RE.match(prefix or "") else "A")
    if not jobs and not errors:
        errors.append("ジョブが0本です（条件と ON の期間を付けてください）")
    if errors:
        return BuildResult(False, final, None, None, errors, warns, infos, jobs)
    files: dict[str, bytes] = {}
    by_id = {e.id: e for e in entries}
    for j in jobs:
        files[f"sets/{j['set']}"] = render_set(set_lines_for(by_id[j["_entry"]], j))
    files["jobs.csv"] = jobs_csv_bytes(jobs)
    files["README_ja.md"] = readme_text(final, entries, jobs, note, local, warns).encode("utf-8")
    size = sum(len(v) for v in files.values())
    sec_vals = check_pack.secret_values(secrets) if secrets else []
    rep = check_pack.check_members(sorted(files), files.__getitem__, final, size, sec_vals, False, local)
    errors += rep.errors
    warns += [w for w in rep.warns if w not in warns]
    infos += rep.infos
    if errors:
        return BuildResult(False, final, None, None, errors, warns, infos, jobs)
    folder = packs_dir / final
    folder.mkdir(parents=True, exist_ok=False)
    (folder / "sets").mkdir()
    for n, data in files.items():
        (folder / n).write_bytes(data)
    zp = packs_dir / f"{final}.zip"
    with zipfile.ZipFile(zp, "x", zipfile.ZIP_DEFLATED) as z:
        for n in ["jobs.csv", "README_ja.md"] + sorted(k for k in files if k.startswith("sets/")):
            z.writestr(n, files[n])
    rep2 = check_pack.check(zp, secrets, False, local)   # 書いた zip でもう一度
    errors += [e for e in rep2.errors if e not in errors]
    save_state(folder / "builder.json", final, entries, prefix, note, local)
    return BuildResult(not errors, final, folder, zp, errors, warns, infos, jobs)


# ------------------------------------------------------------------ 保存・開き直し（builder.json。zip には入れない）
def save_state(path: Path, name: str, entries: list[Entry], prefix: str, note: str, local: bool):
    d = {"version": VERSION, "name": name, "saved": datetime.now().isoformat(timespec="seconds"),
         "prefix": prefix, "note": note, "local": local, "entries": []}
    for e in entries:
        d["entries"].append({
            "id": e.id, "file": e.set.name, "raw_b64": base64.b64encode(e.set.raw).decode("ascii"),
            "expert": e.expert, "how": e.how, "cond": asdict(e.cond) if e.cond else None,
            "periods": [asdict(p) for p in e.periods], "labels": e.labels,
            "variation": asdict(e.variation) if e.variation else None, "candidates": e.candidates,
        })
    Path(path).write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def load_state(path: Path) -> dict:
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    ents = []
    for x in d.get("entries", []):
        sf = parse_set(base64.b64decode(x["raw_b64"]), x["file"])
        ents.append(Entry(id=x["id"], set=sf, expert=x.get("expert"), how=x.get("how", "manual"),
                          cond=Cond(**x["cond"]) if x.get("cond") else None,
                          periods=[Period(**p) for p in x.get("periods", [])], labels=x.get("labels", {}),
                          variation=Variation(**x["variation"]) if x.get("variation") else None,
                          candidates=x.get("candidates", [])))
    d["entries"] = ents
    return d


# ------------------------------------------------------------------ 期間のプリセット（config.ini [builder] Periods）
def parse_periods(s: str) -> list[Period]:
    out = []
    for part in (s or "").split(";"):
        bits = [b.strip() for b in part.split("|")]
        if len(bits) == 3 and all(bits):
            out.append(Period(bits[0], bits[1], bits[2]))
    return out


def dump_periods(ps: list[Period]) -> str:
    return ";".join(f"{p.name}|{p.frm}|{p.to}" for p in ps)
