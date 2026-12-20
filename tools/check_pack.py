#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""BT_Runner 取り込み zip のチェック（SET_RULES_ja.md v1.2 / BT_Runner v2.10）。標準ライブラリだけ。

使い方:
  python tools/check_pack.py <zip> [--secrets <フォルダ>] [--strict]
    --secrets  .env などのファイルが入ったフォルダ。中の値（KEY=VALUE の VALUE）が
               zip のどこかに入っていないかを照合する。値そのものは表示しない。
    --strict   推奨ルール（ラベルの頭文字など）の注意もエラーとして数える
終了コード: 0 = 問題なし / 1 = エラーあり / 2 = 使い方の間違い

v2.10: 中身を check_members()（ファイル名の一覧 + 読む関数）に切り出した。zip でもフォルダでも同じルールで
チェックできる（check() / check_dir()）。CLI の使い方と出力は v2.02 と同じ。
"""
from __future__ import annotations

import argparse
import csv
import io
import re
import sys
import zipfile
from datetime import datetime
from pathlib import Path

FIELDS = ["enabled", "label", "expert", "set", "symbol", "tf", "from", "to", "model", "deposit"]
# BT_Runner v2.02: 任意の2列（空なら画面の値）。見出しは10列か、この2列を最後に足した12列のどちらか
OPT_FIELDS = ["currency", "leverage"]
FIELDS_V2 = FIELDS + OPT_FIELDS
CUR_RE = re.compile(r"^[A-Za-z]{3}$")
LEV_RE = re.compile(r"^(?:1\s*:\s*)?(\d+)$")
TF = {"M1", "M5", "M15", "M30", "H1", "H4", "D1"}
LABEL_RE = re.compile(r"^[A-Za-z0-9_]{1,40}$")
STYLE_RE = re.compile(r"^[A-Z]\d{2}_[A-Za-z0-9_]+$")
NAME_RE = re.compile(r"^[A-Za-z0-9_\-]{1,60}$")
SECRET_RE = re.compile(r"(password|passwd|pwd\s*=|login\s*=|investor|token|secret|apikey|api_key)", re.I)
SEED_KEYS = ("InpRbSeed", "InpSeed")


class Report:
    def __init__(self):
        self.errors, self.warns, self.infos = [], [], []

    def e(self, msg):
        self.errors.append(msg)

    def w(self, msg):
        self.warns.append(msg)

    def i(self, msg):
        self.infos.append(msg)  # 数えない（エラー・注意には入れない）


def check_dates(r, row, lab):
    ds = []
    for k in ("from", "to"):
        try:
            ds.append(datetime.strptime(row[k], "%Y.%m.%d"))
        except ValueError:
            r.e(f"{lab}: {k} の書き方が違う（YYYY.MM.DD）: {row[k]!r}")
            ds.append(None)
    if ds[0] and ds[1] and ds[0] > ds[1]:
        r.e(f"{lab}: from が to より後")


def secret_values(folder: Path) -> list[str]:
    vals = []
    for p in folder.rglob("*"):
        if not p.is_file():
            continue
        try:
            for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
                if "=" in line and not line.strip().startswith("#"):
                    v = line.split("=", 1)[1].strip().strip('"').strip("'")
                    if len(v) >= 4:
                        vals.append(v)
        except OSError:
            continue
    return vals


def check(zpath: Path, secrets: Path | None = None, strict: bool = False, local: bool = False) -> Report:
    with zipfile.ZipFile(zpath) as z:
        names = [n for n in z.namelist() if not n.endswith("/")]
        return check_members(names, z.read, zpath.stem, zpath.stat().st_size,
                             secret_values(secrets) if secrets else [], strict, local)


def check_dir(folder: Path, stem: str | None = None, secrets: Path | None = None, strict: bool = False,
              local: bool = False) -> Report:
    """zip にする前のフォルダ（jobs.csv / README_ja.md / sets/）をチェックする。サイズは中身の合計。"""
    folder = Path(folder)
    files = [p for p in sorted(folder.rglob("*")) if p.is_file()]
    names = [p.relative_to(folder).as_posix() for p in files]
    size = sum(p.stat().st_size for p in files)
    return check_members(names, lambda n: (folder / n).read_bytes(), stem or folder.name, size,
                         secret_values(secrets) if secrets else [], strict, local)


def check_members(names, read, stem: str, size: int, sec_vals=(), strict: bool = False, local: bool = False) -> Report:
    """names: zip の中の名前（/ 区切り）。read(name) -> bytes。
    local=True（パック作成の「このPCだけで回す」）: 秘密情報っぽい語はエラーではなく注意にする（値は出さない）。"""
    r = Report()
    if not NAME_RE.match(stem):
        r.w(f"zip 名「{stem}」は [A-Za-z0-9_-] 60文字以内にしてください（結果フォルダの名前になります）")
    if size >= 25 * 1024 * 1024:
        r.e("zip が 25MB 以上")
    names = list(names)
    if "jobs.csv" not in names:
        nested = [n for n in names if n.endswith("/jobs.csv")]
        r.e("zip のいちばん上に jobs.csv がない" + (f"（{nested[0]} にある＝余分な親フォルダ）" if nested else ""))
        return r
    for n in names:
        if not n.isascii():
            r.e(f"ファイル名に英数字以外: {n}")
        top = n.split("/")[0]
        if n not in ("jobs.csv", "README_ja.md") and top != "sets":
            r.e(f"入れてはいけないもの: {n}（jobs.csv / README_ja.md / sets/*.set だけ）")
        if n.startswith("sets/") and (n.count("/") > 1 or not n.lower().endswith(".set")):
            r.e(f"sets/ の中はフラットな .set だけ: {n}")
    if "README_ja.md" not in names:
        r.e("README_ja.md がない")
    else:
        first = read("README_ja.md").decode("utf-8-sig", errors="replace").splitlines()[:1]
        if not first or not first[0].startswith("# "):
            r.w("README_ja.md の1行目は「# <セッション名> — <中身>」にしてください")
        elif stem not in first[0]:
            r.w(f"README の1行目にセッション名（{stem}）が入っていない")
    raw = read("jobs.csv")
    if not raw.startswith(b"\xef\xbb\xbf"):
        r.e("jobs.csv に BOM がない（UTF-8 BOM 付きにする）")
    if b"\r\n" in raw:
        r.e("jobs.csv の改行が CRLF（LF にする）")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        r.e("jobs.csv が UTF-8 ではない")
        return r
    rows = list(csv.reader(io.StringIO(text)))
    if not rows or rows[0] not in (FIELDS, FIELDS_V2):
        r.e(f"jobs.csv の見出しが違う: {rows[0] if rows else '(空)'}（{','.join(FIELDS)}"
            f" または 最後に ,{','.join(OPT_FIELDS)} を足した12列）")
        return r
    head = rows[0]
    ncol = len(head)
    if ncol == len(FIELDS_V2):
        r.i("jobs.csv に currency / leverage 列があります（BT_Runner v2.02 以降で有効。v2.01 では無視され、画面の値で回ります）")
    sets_in_zip = {n[5:] for n in names if n.startswith("sets/")}
    used, labels = set(), {}
    for k, row in enumerate(rows[1:], start=2):
        if not any(row):
            continue
        if len(row) != ncol:
            r.e(f"jobs.csv {k}行目: 列が {len(row)} 個（{ncol}個）")
            continue
        d = dict(zip(head, [c.strip() for c in row]))
        lab = d["label"] or f"{k}行目"
        for f in FIELDS:
            if not d[f]:
                r.e(f"{lab}: {f} が空")
        if d["enabled"] not in ("0", "1"):
            r.e(f"{lab}: enabled は 0/1")
        if not LABEL_RE.match(d["label"]):
            r.e(f"{lab}: ラベルは [A-Za-z0-9_] 40文字以内")
        elif not STYLE_RE.match(d["label"]):
            (r.e if strict else r.w)(f"{lab}: ラベルは <頭文字><2桁>_… の形を推奨（S01_SampleEA_USTEC など）")
        labels[d["label"]] = labels.get(d["label"], 0) + 1
        for f in ("expert", "set", "symbol"):
            if d[f] and not d[f].isascii():
                r.e(f"{lab}: {f} に英数字以外")
        if d["tf"] and d["tf"] not in TF:
            r.e(f"{lab}: tf が違う: {d['tf']}")
        if d["model"] and d["model"] not in ("0", "1", "2", "4"):
            r.e(f"{lab}: model は 0/1/2/4")
        if d["deposit"] and not d["deposit"].isdigit():
            r.e(f"{lab}: deposit は整数")
        cur = d.get("currency", "")
        if cur:
            if not CUR_RE.match(cur):
                r.e(f"{lab}: currency は英字3文字（USD / JPY など。空なら画面の値）: {cur!r}")
            elif cur != cur.upper():
                r.w(f"{lab}: currency は大文字を推奨（{cur} → {cur.upper()} として扱います）")
        lev = d.get("leverage", "")
        if lev:
            m = LEV_RE.match(lev)
            if not m or int(m.group(1)) <= 0:
                r.e(f"{lab}: leverage は正の整数（100 など。空なら画面の値）: {lev!r}")
            elif lev != str(int(m.group(1))):
                r.w(f"{lab}: leverage は数字だけを推奨（{lev} → {int(m.group(1))} として扱います）")
        check_dates(r, d, lab)
        if d["set"]:
            if d["set"] not in sets_in_zip:
                r.e(f"{lab}: set「{d['set']}」が zip の sets/ にない")
            used.add(d["set"])
            if d["set"] != d["label"] + ".set":
                r.w(f"{lab}: セットのファイル名は <label>.set を推奨（いま {d['set']}）")
    for lab, n in labels.items():
        if n > 1:
            r.e(f"ラベル {lab} が {n} 行（結果が上書きされます）")
    for s in sorted(sets_in_zip - used):
        r.w(f"使われていないセット: sets/{s}")
    for n in names:
        data = read(n)
        if n.startswith("sets/"):
            if not data.startswith(b"\xff\xfe"):
                r.e(f"{n}: UTF-16LE の BOM がない")
                txt = data.decode("utf-8", errors="replace")
            else:
                txt = data[2:].decode("utf-16-le", errors="replace")
                if "\n" in txt.replace("\r\n", ""):
                    r.e(f"{n}: 改行が CRLF ではない")
            for ln, line in enumerate(txt.splitlines(), start=1):
                if not line.strip() or line.startswith(";"):
                    continue
                if "=" not in line:
                    r.e(f"{n} {ln}行目: Name=Value の形ではない")
                elif "||" in line:
                    r.e(f"{n} {ln}行目: 最適化の || は使わない")
            kv = dict(l.split("=", 1) for l in txt.splitlines() if "=" in l and not l.startswith(";"))
            for key in SEED_KEYS:
                if key in kv and kv[key].strip() in ("0", "0.0", ""):
                    r.e(f"{n}: {key}=0（シードを固定する。例 12345）")
        else:
            txt = data.decode("utf-8-sig", errors="replace")
        m = SECRET_RE.search(txt)
        if m:
            if local:
                r.w(f"{n}: 秘密情報っぽい語「{m.group(1)}」が入っている（このPCだけで回すパックなので注意だけ。共有しないこと）")
            else:
                r.e(f"{n}: 秘密情報っぽい語「{m.group(1)}」が入っている")
        for v in sec_vals:
            if v in txt:
                r.e(f"{n}: --secrets のフォルダにある値が入っている（値は表示しません）")
                break
    return r


def main(argv=None):
    ap = argparse.ArgumentParser(description="BT_Runner 取り込み zip のチェック")
    ap.add_argument("zip")
    ap.add_argument("--secrets", default=None)
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--local", action="store_true",
                    help="自分の PC だけで回すパック（_LOCAL）: 秘密っぽい入力名を注意にする（.env の値の照合はそのまま）")
    a = ap.parse_args(argv)
    zp = Path(a.zip)
    if not zp.is_file():
        print(f"zip がない: {zp}")
        return 2
    r = check(zp, Path(a.secrets) if a.secrets else None, a.strict, a.local)
    for m in r.errors:
        print("エラー  " + m)
    for m in r.warns:
        print("注意    " + m)
    for m in r.infos:
        print("情報    " + m)
    print(f"結果: エラー {len(r.errors)}  注意 {len(r.warns)}  （{zp.name}）")
    return 1 if r.errors else 0


if __name__ == "__main__":
    sys.exit(main())
