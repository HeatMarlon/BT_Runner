#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MT5 テスターの HTML レポートを読む（標準ライブラリのみ）。
summarize() の数字は HTML のサマリーではなく、約定テーブルから計算し直す。
最大DD は約定ベース（残高）で、有効証拠金の DD ではない。
結果一覧用の summarize_quick() は、設定・結果の表だけを読む（約定テーブルは見ない）。
"""
import re, html
from pathlib import Path
from datetime import datetime


def decode(path: Path) -> str:
    raw = path.read_bytes()
    if raw.startswith(b"\xff\xfe"):
        return raw.decode("utf-16-le", errors="replace")
    if raw.startswith(b"\xfe\xff"):
        return raw.decode("utf-16-be", errors="replace")
    if raw[:80].count(b"\x00") > 20:
        return raw.decode("utf-16-le", errors="replace")
    for enc in ("utf-8-sig", "utf-8", "cp932"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def strip_tags(s: str) -> str:
    s = re.sub(r"<br\s*/?>", " ", s, flags=re.I)
    s = re.sub(r"<[^>]+>", "", s)
    s = html.unescape(s)
    s = s.replace("\xa0", " ").replace("\u3000", " ")
    return re.sub(r"\s+", " ", s).strip()


def tables(text: str):
    out = []
    for m in re.finditer(r"<table\b[^>]*>(.*?)</table>", text, re.I | re.S):
        rows = []
        for tr in re.finditer(r"<tr\b[^>]*>(.*?)</tr>", m.group(1), re.I | re.S):
            inner = tr.group(1)
            cells = [strip_tags(c) for c in re.findall(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", inner, re.I | re.S)]
            if not cells:
                cells = [strip_tags(c) for c in re.findall(r"<t[dh]\b[^>]*>(.*?)(?=<t[dh]\b|$)", inner, re.I | re.S)]
            if any(cells):
                rows.append(cells)
        if rows:
            out.append(rows)
    return out


def header_score(row, kind="deal"):
    h = " ".join(str(c) for c in row)
    hl = h.lower()
    score = 0
    if kind == "deal":
        pairs = [
            ("時間", 2), ("time", 2), ("約定", 3), ("deal", 3),
            ("損益", 3), ("profit", 3), ("残高", 3), ("balance", 3),
            ("新規", 2), ("direction", 2), ("手数料", 1), ("commission", 1),
            ("スワップ", 1), ("swap", 1), ("コメント", 1), ("comment", 1),
        ]
    else:
        pairs = [
            ("時間", 2), ("time", 2), ("注文", 3), ("order", 3),
            ("状況", 2), ("state", 2), ("タイプ", 1), ("type", 1),
        ]
    for k, w in pairs:
        if k in h or k in hl:
            score += w
    if kind == "deal":
        if ("状況" in h or "state" in hl) and ("注文" in h or "order" in hl) and "損益" not in h and "profit" not in hl:
            score -= 6
    return score


def find_table(tabs, kind="deal", need=5):
    best, best_s, best_i = None, 0, 0
    for rows in tabs:
        for i, row in enumerate(rows):
            s = header_score(row, kind)
            if s > best_s:
                best_s, best, best_i = s, rows, i
    if best is None or best_s < need:
        return None, best_s
    return best[best_i:], best_s


def kv_from_settings(tables_):
    pairs = []
    skip_keys = set()
    for rows in tables_:
        if header_score(rows[0], "deal") >= 5 or header_score(rows[0], "order") >= 6:
            continue
        for row in rows:
            compact = [c for c in row if c]
            if len(compact) == 2:
                pairs.append((compact[0].rstrip(":："), compact[1]))
            elif len(row) >= 4 and row[0] and row[3]:
                pairs.append((row[0].rstrip(":："), row[3]))
            elif len(compact) >= 4:
                for i in range(0, len(compact) - 1, 2):
                    pairs.append((compact[i].rstrip(":："), compact[i + 1]))
    # drop obvious garbage duplicates later
    return pairs


def num(v):
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).replace(",", "").replace(" ", "").replace("%", "")
    s = s.replace("\u2212", "-")
    try:
        return float(s)
    except ValueError:
        return None


def parse_time(v):
    if not v:
        return None
    s = str(v).strip()
    for fmt in ("%Y.%m.%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y.%m.%d %H:%M"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            pass
    return None


def colmap(header):
    m = {}
    for i, c in enumerate(header):
        k = str(c or "").lower()
        if "時間" in k or k == "time":
            m["time"] = i
        elif "約定" in k or k == "deal":
            m["deal"] = i
        elif "銘柄" in k or k == "symbol":
            m["symbol"] = i
        elif "タイプ" in k or k == "type":
            m["type"] = i
        elif "新規" in k or "direction" in k or "entry" in k:
            m["dir"] = i
        elif "数量" in k or "volume" in k:
            m["vol"] = i
        elif "価格" in k or k == "price":
            m["price"] = i
        elif "手数料" in k or "commission" in k:
            m["fee"] = i
        elif "スワップ" in k or k == "swap":
            m["swap"] = i
        elif "損益" in k or k == "profit":
            m["pnl"] = i
        elif "残高" in k or k == "balance":
            m["bal"] = i
        elif "コメント" in k or k == "comment":
            m["cmt"] = i
    return m


def analyze_deals(deals):
    if not deals or len(deals) < 2:
        return {}, []
    header, rows = deals[0], deals[1:]
    cm = colmap(header)
    curve = []
    trades = []
    start = None
    last_bal = None
    # 建玉ごとの新規手数料（銘柄ごとの FIFO）。htm に建玉IDが無いので、
    # 決済と反対向き・同じ数量の建玉を優先して取り、部分決済は数量比で按分する。
    open_pos = {}
    other = 0.0   # 決済に結び付かない手数料・損益（最後まで残った建玉の新規手数料など）
    for r in rows:
        if not any(r):
            continue
        typ = str(r[cm["type"]] if "type" in cm and cm["type"] < len(r) else "").lower()
        side = str(r[cm["dir"]] if "dir" in cm and cm["dir"] < len(r) else "").lower()
        t = parse_time(r[cm["time"]]) if "time" in cm and cm["time"] < len(r) else None
        pnl = num(r[cm["pnl"]]) if "pnl" in cm and cm["pnl"] < len(r) else 0.0
        fee = num(r[cm["fee"]]) if "fee" in cm and cm["fee"] < len(r) else 0.0
        swap = num(r[cm["swap"]]) if "swap" in cm and cm["swap"] < len(r) else 0.0
        bal = num(r[cm["bal"]]) if "bal" in cm and cm["bal"] < len(r) else None
        cmt = str(r[cm["cmt"]]) if "cmt" in cm and cm["cmt"] < len(r) else ""
        pnl = pnl or 0.0
        fee = fee or 0.0
        swap = swap or 0.0
        if typ == "balance":
            if bal is not None:
                start = bal
                last_bal = bal
                curve.append((t or datetime(2000, 1, 1), bal, 0.0))
            continue
        if bal is not None:
            last_bal = bal
            curve.append((t or datetime(2000, 1, 1), bal, pnl + fee + swap))
        sym = str(r[cm["symbol"]] if "symbol" in cm and cm["symbol"] < len(r) else "")
        vol = (num(r[cm["vol"]]) if "vol" in cm and cm["vol"] < len(r) else None) or 0.0
        if side == "in":
            open_pos.setdefault(sym, []).append([typ, vol, fee])
            continue
        if side in ("out", "in/out", "out by"):
            q = open_pos.get(sym, [])
            cands = [p for p in q if p[0] != typ] or q
            exact = [p for p in cands if abs(p[1] - vol) < 1e-9]
            entry_fee = 0.0
            etyp = ""
            if exact:
                p = exact[0]
                etyp = p[0]
                entry_fee = p[2]
                q.remove(p)
            elif cands:
                p = cands[0]
                etyp = p[0]
                if p[1] > 0 and vol < p[1] - 1e-9:      # 部分決済
                    part = p[2] * vol / p[1]
                    entry_fee = part
                    p[1] -= vol
                    p[2] -= part
                else:
                    entry_fee = p[2]
                    q.remove(p)
            net = pnl + fee + swap + entry_fee
            # 決済の約定は建玉と逆向き（sell の決済＝買い建玉）。建玉が見つかればその向きを使う
            dirc = {"buy": "long", "sell": "short"}.get(etyp) or ("long" if typ == "sell" else ("short" if typ == "buy" else typ))
            # out type is opposite of entry; use comment
            if "LONG" in cmt.upper() or "BUY" in cmt.upper():
                dirc = "long"
            elif "SHORT" in cmt.upper() or "SELL" in cmt.upper():
                dirc = "short"
            trades.append({"net": net, "dir": dirc, "t": t, "cmt": cmt})
            continue
        other += pnl + fee + swap
    if start is None:
        start = 2000.0
    if last_bal is None:
        last_bal = start
    n = len(trades)
    gp = sum(x["net"] for x in trades if x["net"] > 0)
    gl = sum(x["net"] for x in trades if x["net"] <= 0)
    net = sum(x["net"] for x in trades)
    # 残った建玉の新規手数料なども含めて、htm の総損益（残高の増分）と同じにする
    net += other + sum(p[2] for q in open_pos.values() for p in q)
    wins = sum(1 for x in trades if x["net"] > 0)
    pf = (gp / abs(gl)) if gl < 0 else (999.0 if gp > 0 else 0.0)
    peak = start
    maxdd = 0.0
    maxdd_pct = 0.0
    for _, bal, _ in curve:
        if bal > peak:
            peak = bal
        dd = peak - bal
        if dd > maxdd:
            maxdd = dd
        if peak > 0:
            maxdd_pct = max(maxdd_pct, dd / peak * 100.0)
    rf = net / maxdd if maxdd > 0 else 0.0
    long_n = sum(1 for x in trades if x["dir"] == "long")
    short_n = sum(1 for x in trades if x["dir"] == "short")
    long_p = sum(x["net"] for x in trades if x["dir"] == "long")
    short_p = sum(x["net"] for x in trades if x["dir"] == "short")
    by_year = {}
    for x in trades:
        y = x["t"].year if x["t"] else 0
        rec = by_year.setdefault(y, {"n": 0, "pnl": 0.0})
        rec["n"] += 1
        rec["pnl"] += x["net"]
    stats = {
        "start": start,
        "end": last_bal,
        "net": net,
        "gp": gp,
        "gl": gl,
        "pf": pf,
        "n": n,
        "wins": wins,
        "wr": (wins / n * 100.0) if n else 0.0,
        "maxdd": maxdd,
        "maxdd_pct": maxdd_pct,
        "rf": rf,
        "long_n": long_n,
        "long_p": long_p,
        "short_n": short_n,
        "short_p": short_p,
        "by_year": by_year,
    }
    return stats, curve


def summarize(path) -> dict:
    """htm を読んで、summary.csv 用の数字を返す。読めなければ {"error": 理由}。"""
    p = Path(path)
    try:
        text = decode(p)
    except Exception as e:  # noqa: BLE001
        return {"error": f"読み込み失敗: {e}"}
    tabs = tables(text)
    deals, _ = find_table(tabs, "deal", 5)
    if not deals:
        return {"error": "約定テーブルが見つからない"}
    stats, _curve = analyze_deals(deals)
    if not stats:
        return {"error": "約定が0件", "net": 0.0, "pf": 0.0, "n": 0, "wins": 0, "wr": 0.0,
                "maxdd": 0.0, "maxdd_pct": 0.0, "rf": 0.0}
    return stats


# ---- 結果一覧用（設定・結果の表だけ。大きな約定テーブルは読まない） ----
HEAD_BYTES = 524288  # 先頭 512KB。結果の表は通常 15〜30KB 以内

_RESULT_NET = ("総損益", "total net profit")
_RESULT_PF = ("プロフィットファクター", "profit factor")
_RESULT_RF = ("リカバリファクター", "recovery factor")
_RESULT_N = ("取引数", "total trades")
_RESULT_WIN = ("勝ちトレード (勝率 %)", "勝ちトレード", "profit trades (% of total)", "profit trades")
_RESULT_DD = ("残高最大ドローダウン", "balance drawdown maximal")


def decode_head(path: Path, max_bytes: int = HEAD_BYTES) -> str:
    """htm の先頭だけを読む（UTF-16 でも途中で切れないようにする）。"""
    p = Path(path)
    with p.open("rb") as f:
        raw = f.read(max(max_bytes, 8))
    if raw.startswith(b"\xff\xfe"):
        raw = raw[: 2 + ((len(raw) - 2) // 2) * 2]
        return raw.decode("utf-16-le", errors="replace")
    if raw.startswith(b"\xfe\xff"):
        raw = raw[: 2 + ((len(raw) - 2) // 2) * 2]
        return raw.decode("utf-16-be", errors="replace")
    if raw[:80].count(b"\x00") > 20:
        raw = raw[: (len(raw) // 2) * 2]
        return raw.decode("utf-16-le", errors="replace")
    for enc in ("utf-8-sig", "utf-8", "cp932"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _norm_key(k: str) -> str:
    return re.sub(r"\s+", " ", str(k or "")).rstrip(":：").strip().lower()


def _pairs_from_tables(tabs) -> list[tuple[str, str]]:
    pairs = []
    for rows in tabs:
        if not rows:
            continue
        if header_score(rows[0], "deal") >= 5 or header_score(rows[0], "order") >= 6:
            continue
        for row in rows:
            compact = [c for c in row if c]
            if len(compact) >= 2:
                for i in range(0, len(compact) - 1, 2):
                    k, v = compact[i], compact[i + 1]
                    if k:
                        pairs.append((k, v))
    return pairs


def _find_pair(pairs, names) -> str | None:
    want = [_norm_key(n) for n in names]
    for k, v in pairs:
        nk = _norm_key(k)
        if nk in want:
            return v
    return None


def _pct_pair(text: str):
    """'91.05 (3.01%)' や '1099 (60.12%)' から (本体, 括弧内%) を取る。"""
    if text is None or text == "":
        return None, None
    s = str(text).strip()
    m = re.search(r"^\s*([^\s(]+(?:\s+[^\s(]+)*)\s*(?:\(([\d.,]+)\s*%\))?\s*$", s)
    if not m:
        return num(s), None
    return num(m.group(1)), (num(m.group(2)) if m.group(2) else None)


def extract_results_stats(tabs) -> dict | None:
    """設定・結果の表から一覧用の数字を取る。総損益が無ければ None。"""
    pairs = _pairs_from_tables(tabs)
    if not pairs:
        return None
    net = num(_find_pair(pairs, _RESULT_NET))
    if net is None:
        return None
    pf = num(_find_pair(pairs, _RESULT_PF)) or 0.0
    rf = num(_find_pair(pairs, _RESULT_RF)) or 0.0
    n = num(_find_pair(pairs, _RESULT_N))
    n = int(round(n)) if n is not None else 0
    wins_s = _find_pair(pairs, _RESULT_WIN)
    wins, wr = _pct_pair(wins_s) if wins_s is not None else (None, None)
    if wr is None and n and wins is not None:
        wr = wins / n * 100.0
    dd_s = _find_pair(pairs, _RESULT_DD)
    maxdd, maxdd_pct = _pct_pair(dd_s) if dd_s is not None else (None, None)
    return {
        "net": net,
        "pf": pf,
        "n": n,
        "wins": int(round(wins)) if wins is not None else 0,
        "wr": wr or 0.0,
        "maxdd": maxdd or 0.0,
        "maxdd_pct": maxdd_pct or 0.0,
        "rf": rf,
        "source": "html_results",
    }


def summarize_quick(path) -> dict:
    """結果の表だけを読んで一覧用の数字を返す。取れなければ summarize() に回す。"""
    p = Path(path)
    try:
        text = decode_head(p)
    except Exception as e:  # noqa: BLE001
        return {"error": f"読み込み失敗: {e}"}
    # 先頭だけだと結果の表が途中で切れていることがある
    low = text.lower()
    has_results = ("総損益" in text) or ("total net profit" in low)
    if has_results:
        # 約定／注文の表は捨てる（テーブル正規表現が重いので、最初の </table> まででも可）
        end = None
        for mark in ("<b>注文</b>", ">注文<", "<b>約定</b>", ">Deals<", ">Orders<", ">約定<"):
            i = low.find(mark.lower()) if mark.startswith(">") else text.find(mark)
            if i < 0:
                i = low.find(mark.lower())
            if i >= 0:
                end = i if end is None else min(end, i)
        head = text[:end] if end else text
        # 最後の未閉じ table を閉じる
        if head.lower().count("<table") > head.lower().count("</table>"):
            head = head + "</table>"
        tabs = tables(head)
        stats = extract_results_stats(tabs)
        if stats:
            return stats
    if "総損益" in text or "total net profit" in low:
        # 先頭バッファが足りないだけ、かもしれないのでファイル全体はまだ見ない
        # （巨大なパラメータ表）。フル読みに回す。
        pass
    return summarize(p)


def deals_rows(path):
    """htm の約定テーブルをそのまま行のリストで返す。見つからなければ None。"""
    try:
        text = decode(Path(path))
    except Exception:  # noqa: BLE001
        return None
    deals, _ = find_table(tables(text), "deal", 5)
    return deals


def write_deals_csv(htm_path, out_path) -> int:
    """約定テーブルを CSV（UTF-8 BOM / CRLF）に書く。書いた行数（見出し除く）を返す。"""
    import csv as _csv
    rows = deals_rows(htm_path)
    if not rows:
        raise ValueError("約定テーブルが見つからない")
    width = max(len(r) for r in rows)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8-sig", newline="") as f:
        w = _csv.writer(f, lineterminator="\r\n")
        for r in rows:
            w.writerow(list(r) + [""] * (width - len(r)))
    return len(rows) - 1


if __name__ == "__main__":
    import sys
    if len(sys.argv) == 4 and sys.argv[1] == "deals":
        print(write_deals_csv(sys.argv[2], sys.argv[3]))
    else:
        print("usage: mt5_report.py deals <report.htm> <out.csv>", file=sys.stderr)
        raise SystemExit(2)
