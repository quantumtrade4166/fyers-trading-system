"""
mcx_terminal/journal.py — the Algo tab's TRADING JOURNAL (owner 3-Dec-2026): one row per LIVE book per traded day
(Kotak), the closed P&L at 15:30, and everything needed to look back on it.

Read straight from the CE/PE engine's saved files (no engine call, no load on the trading processes):
    data/books/{date}/{BOOK}_trades.jsonl   fills   (a book "traded" that day = at least one fill)
    data/books/{date}/{BOOK}.json           positions + realized P&L per contract
    data/books/{date}/{BOOK}_events.jsonl   start / params / stop / exits / faults
    data/history/{date}/{BOOK}.jsonl        ~0.5 s MTM samples -> high / low / intraday curve (digest cached on
                                            disk once per finished day, so the 9 MB file is read only once)
Only *_LIVE books: CE/PE (NIFTY_LIVE, SENSEX_LIVE), Synthetic (*_SYN_LIVE), Premium (*_SYN2_LIVE).
Today's row while the market is open comes from the engine's live numbers (algo.py passes them in).
P&L is the BOOK's (fill prices the engine saw). Charges are an estimate (statutory + Rs 20/order) - not the
contract note. Anything done by hand in the Kotak app is not in the book.
"""
import datetime as dt
import gzip
import json
import os
import re
import threading
from pathlib import Path

from live_trading_options.mcx_terminal import config as C

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
CEPE_DATA = Path(os.getenv("JOURNAL_CEPE_DATA") or (C.ROOT / "live_trading_options" / "cepe_imbalance" / "data"))
CACHE = C.DATA / "journal_cache"
NOTES = C.DATA / "journal_notes.json"
KOTAK = C.DATA / "journal_kotak.json"   # owner-entered Kotak P&L per book-day (contract note / P&L report)
LIVE_BOOK = re.compile(r"^(NIFTY|SENSEX)(_SYN2?)?_LIVE$")
DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
LOT = {"NIFTY": 65, "SENSEX": 20}
CURVE_POINTS = 900
DAY_FINAL = dt.time(15, 35)          # after this the day's files are final (square-off 15:15-15:29:30)
_memo = {}
_lock = threading.Lock()


def strategy_of(book: str) -> str:
    return "Premium" if "_SYN2_" in book else "Synthetic" if "_SYN_" in book else "CE/PE"


def und_of(book: str) -> str:
    return book.split("_")[0]


def _hist(date: str, book: str) -> Path:
    """The day's MTM history file, or its gzipped copy (finished days are compressed by cepe archive.py)."""
    p = CEPE_DATA / "history" / date / f"{book}.jsonl"
    if p.exists():
        return p
    g = p.with_name(p.name + ".gz")
    return g if g.exists() else p


def _jsonl(p: Path) -> list:
    out = []
    try:
        with (gzip.open(p, "rt", encoding="utf-8") if str(p).endswith(".gz") else open(p, encoding="utf-8")) as fh:
            for line in fh:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        pass
    except (OSError, EOFError):
        pass
    return out


def _sig(*paths):
    s = []
    for p in paths:
        try:
            st = os.stat(p)
            s.append((st.st_size, st.st_mtime))
        except OSError:
            s.append(None)
    return tuple(s)


def now_ist():
    return dt.datetime.now(IST)


def book_days() -> list:
    """[(date, book)] oldest first, every LIVE book with at least one fill."""
    out = []
    root = CEPE_DATA / "books"
    if not root.exists():
        return out
    for d in sorted(p for p in root.iterdir() if p.is_dir() and DAY.match(p.name)):
        for f in d.glob("*_LIVE_trades.jsonl"):
            book = f.name[:-len("_trades.jsonl")]
            if LIVE_BOOK.match(book) and f.stat().st_size > 2:
                out.append((d.name, book))
    return out


def charges(trades, lot, date):
    """Statutory charges + Rs 20/order per contract round trip (same estimate as the replays)."""
    try:
        from backtesting.options_pivot_intraday.costs import statutory_costs
    except Exception:
        return None
    by = {}
    for t in trades:
        v = by.setdefault(t.get("symbol"), {"S": [0, 0.0, 0], "B": [0, 0.0, 0]})
        k = "S" if t.get("side") == "SELL" else "B"
        u = int(t.get("lots") or 0) * lot
        v[k][0] += u
        v[k][1] += u * float(t.get("price") or 0)
        v[k][2] += 1
    est = 0.0
    for v in by.values():
        q = max(v["S"][0], v["B"][0])
        if not q:
            continue
        sp = v["S"][1] / v["S"][0] if v["S"][0] else 0.0
        bp = v["B"][1] / v["B"][0] if v["B"][0] else 0.0
        est += statutory_costs(sp, bp, q, date)["total"] + 20.0 * max(0, v["S"][2] + v["B"][2] - 2)
    return round(est, 2)


def _ts(date, hhmmss):
    try:
        t = dt.time.fromisoformat(str(hhmmss)[:8])
        return dt.datetime.combine(dt.date.fromisoformat(date), t, IST).timestamp()
    except ValueError:
        return None


def digest(date: str, book: str):
    """MTM high / low (+ when) / last and a <=900-point curve from the day's history. None if no history or the
    day is still running (today before 15:35: the file is growing - the engine's live numbers are used)."""
    src = _hist(date, book)
    sig = _sig(src)
    if sig[0] is None:
        return None
    n = now_ist()
    if date == n.date().isoformat() and n.time() < DAY_FINAL:
        return None
    key = ("dig", date, book)
    hit = _memo.get(key)
    if hit and hit[0] == sig:
        return hit[1]
    cp = CACHE / f"{date}_{book}.json"
    try:
        doc = json.loads(cp.read_text(encoding="utf-8"))
        if tuple(doc.get("sig") or ()) == tuple(sig[0]):
            _memo[key] = (sig, doc)
            return doc
    except (OSError, ValueError):
        pass
    rows = [r for r in _jsonl(src) if r.get("mtm") is not None and r.get("t")]
    if not rows:
        return None
    hi = max(rows, key=lambda r: r["mtm"])
    lo = min(rows, key=lambda r: r["mtm"])
    # curve: one point per time bucket (the bucket's last), first + last kept, extremes kept
    t0, t1 = rows[0]["t"], rows[-1]["t"]
    width = max((t1 - t0) / CURVE_POINTS, 1.0)
    curve, last_b = [], None
    for r in rows:
        b = int((r["t"] - t0) / width)
        p = [round(r["t"], 1), round(r["mtm"], 1)]
        if b == last_b:
            curve[-1] = p
        else:
            curve.append(p)
            last_b = b
    for r in (rows[0], hi, lo):
        curve.append([round(r["t"], 1), round(r["mtm"], 1)])
    curve = sorted({p[0]: p for p in curve}.values())
    doc = {"sig": list(sig[0]), "hi": round(hi["mtm"], 2), "hi_t": hi["t"], "lo": round(lo["mtm"], 2), "lo_t": lo["t"],
           "last": round(rows[-1]["mtm"], 2), "curve": curve}
    try:
        CACHE.mkdir(parents=True, exist_ok=True)
        tmp = cp.with_suffix(".tmp")
        tmp.write_text(json.dumps(doc, separators=(",", ":")), encoding="utf-8")
        os.replace(tmp, cp)
    except OSError:
        pass
    _memo[key] = (sig, doc)
    return doc


EXIT_NAMES = {
    "stop_loss": "MTM stop", "profit_exit": "target / lock", "exit_time": "exit time", "live_halted": "fault halt",
    "session_end_square_off": "session end", "live_eod_square_off": "EOD square-off",
}


def kotak_check(date: str, book: str, trades: list, realized: float) -> dict:
    """Rebuild the day's P&L from Kotak's OWN order book (filled qty x Kotak avg per order, saved by the live engine)
    and compare with the book. verified = every leg opened and closed through Kotak orders and the totals agree.
    Not verified when legs were closed outside the engine (Kotak app) and written off at screen prices, or when
    Kotak's fills leave legs open (3-Dec owner: "does it match Kotak EOD P&L?" - 25-Nov is the case)."""
    try:
        orders = json.loads((CEPE_DATA / "books" / date / f"{book}_live.json").read_text(encoding="utf-8")).get("orders") or []
    except (OSError, ValueError):
        return {"verified": False, "kotak_gross": None, "why": "no Kotak order record saved for this day"}
    cash, qty = {}, {}
    for o in orders:
        fq = int(o.get("filled") or 0)
        if fq <= 0:
            continue
        s = 1 if o.get("side") == "SELL" else -1
        sym = o.get("symbol")
        cash[sym] = cash.get(sym, 0.0) + s * fq * float(o.get("avg") or 0)
        qty[sym] = qty.get(sym, 0) - s * fq
    open_legs = sorted(k for k, v in qty.items() if v)
    outside = [t for t in trades if not t.get("order_ids") and t.get("live", True)
               and re.search(r"written off|outside the book|not at Kotak", str(t.get("reason", "")))]
    kg = None if open_legs else round(sum(cash.values()), 2)
    why = []
    if outside:
        why.append(f"{len(outside)} leg(s) closed outside the engine (Kotak app?) - written off at screen prices")
    if open_legs:
        why.append(f"Kotak's fills leave {len(open_legs)} leg(s) open: {', '.join(open_legs[:4])}")
    if kg is not None and abs(kg - realized) >= 1:
        why.append(f"Kotak fills {kg:,.2f} vs book {realized:,.2f}")
    return {"verified": not why, "kotak_gross": kg, "why": "; ".join(why) or f"matches Kotak's fills ({len(orders)} orders)"}


def day_row(date: str, book: str) -> dict:
    d = CEPE_DATA / "books" / date
    ft, fp, fe = d / f"{book}_trades.jsonl", d / f"{book}.json", d / f"{book}_events.jsonl"
    hist = _hist(date, book)
    sig = _sig(ft, fp, fe, hist, d / f"{book}_live.json")
    key = ("row", date, book)
    hit = _memo.get(key)
    if hit and hit[0] == sig:
        return dict(hit[1])
    trades = _jsonl(ft)
    events = _jsonl(fe)
    try:
        pos = list(json.loads(fp.read_text(encoding="utf-8")).get("positions", {}).values())
    except (OSError, ValueError):
        pos = []
    und = und_of(book)
    lot = int((pos[0].get("unit_value") if pos else 0) or LOT.get(und, 1))
    realized = sum(float(p.get("realized") or 0) for p in pos)
    open_lots = sum(abs(int(p.get("lots") or 0)) for p in pos)
    first, last = trades[0].get("time", "")[:8], trades[-1].get("time", "")[:8]
    sells = [t for t in trades if t.get("side") == "SELL"]
    entry = []                                            # the FIRST entry only (a re-entry later is not more strikes)
    for t in trades:
        if not str(t.get("reason", "")).startswith("entry"):
            if entry:
                break
            continue
        entry.append(t)
    lots = max((int(t.get("lots") or 0) for t in (entry or sells)), default=0)
    exp = next((t.get("expiry") for t in trades if t.get("expiry")), None)
    try:
        dte = (dt.date.fromisoformat(exp) - dt.date.fromisoformat(date)).days if exp else None
    except ValueError:
        dte = None
    # settings in force at the first fill (the last params event before it)
    params = {}
    for e in events:
        if e.get("event") == "params" and str(e.get("time", "")) <= first:
            params = {k: v for k, v in e.items() if k not in ("ts", "time", "event")}
    exits, starts, faults, adjust = [], 0, [], 0
    for e in events:
        ev, tm = e.get("event"), str(e.get("time", ""))[:8]
        if tm < first:
            continue
        if ev == "start":
            starts += 1
        elif ev == "adjust" and not str(e.get("action", "")).startswith("entry"):
            adjust += 1
        elif ev in ("live_fault", "order_failed"):
            what = str(e.get("fault") or e.get("error") or "")[:160]
            if not any(f["what"] == what for f in faults):    # order_failed + live_fault repeat the same text
                faults.append({"time": tm, "what": what})
        if ev in EXIT_NAMES:
            if ev == "session_end_square_off" and exits:
                continue                                  # the engine's own end-of-day mark after a real exit
            if exits and exits[-1]["why"] == EXIT_NAMES[ev]:
                continue
            exits.append({"time": tm, "why": EXIT_NAMES[ev], "mtm": e.get("mtm")})
        elif ev == "stop" and e.get("exit_positions"):
            exits.append({"time": tm, "why": "manual stop + exit", "mtm": e.get("mtm")})
    buys_exit = [t for t in trades if t.get("side") == "BUY" and "manual" in str(t.get("reason", "")).lower()]
    if buys_exit and not any(x["why"].startswith("manual") for x in exits):
        exits.append({"time": buys_exit[0].get("time", "")[:8], "why": "manual exit", "mtm": None})
    g = digest(date, book)
    ch = charges(trades, lot, date)
    gross = round(realized if not open_lots else (g["last"] if g else realized), 2)
    row = {
        "date": date, "book": book, "und": und, "strategy": strategy_of(book),
        "weekday": dt.date.fromisoformat(date).strftime("%a"), "expiry": exp, "dte": dte,
        "lots": lots, "lot_size": lot, "strikes": len({(t.get("kind"), t.get("strike")) for t in entry}) // 2 or None,
        "first": first, "last": last, "fills": len(trades), "orders_sell": len(sells), "adjustments": adjust,
        "restarts": max(0, starts - 1) if starts else 0,
        "gross": gross, "charges": ch, "net": round(gross - (ch or 0), 2), "open_lots": open_lots,
        "mtm_high": g["hi"] if g else None, "mtm_low": g["lo"] if g else None,
        "high_at": dt.datetime.fromtimestamp(g["hi_t"], IST).strftime("%H:%M:%S") if g else None,
        "low_at": dt.datetime.fromtimestamp(g["lo_t"], IST).strftime("%H:%M:%S") if g else None,
        "exits": exits, "faults": faults[:6],
        "params": {k: params.get(k) for k in ("lots", "mtm_stop", "profit_target", "lock_start", "keep_pct",
                                               "profit_floor", "strike_gap", "strikes", "start_otm", "step",
                                               "exit_time", "band", "exit_leg_below") if k in params},
        "live": False,
        "check": kotak_check(date, book, trades, realized),
    }
    _memo[key] = (sig, row)
    return dict(row)


def build(live_rows=None) -> dict:
    """Every LIVE book-day, oldest first. live_rows: the engine's /day/live rows (today's running MTM)."""
    with _lock:
        rows = [day_row(d, b) for d, b in book_days()]
    today = now_ist().date().isoformat()
    for lr in live_rows or []:
        nm = str(lr.get("name", ""))
        if not LIVE_BOOK.match(nm) or lr.get("date") != today or not lr.get("traded"):
            continue
        r = next((x for x in rows if x["date"] == today and x["book"] == nm), None)
        if r is None:
            continue
        if now_ist().time() < DAY_FINAL or lr.get("open_lots"):
            r.update(gross=round(float(lr.get("pnl") or 0), 2), live=bool(lr.get("open_lots") or lr.get("running")),
                     mtm_high=lr.get("mtm_high"), mtm_low=lr.get("mtm_low"), open_lots=lr.get("open_lots") or 0)
            r["net"] = round(r["gross"] - (r["charges"] or 0), 2)
    notes = load_notes()
    entered = load_kotak()
    for r in rows:
        r["note"] = notes.get(r["date"], "")
        r["book_gross"], r["book_net"] = r["gross"], r["net"]
        k = entered.get(f"{r['date']}|{r['book']}")
        r["kotak"] = k
        if k and k.get("gross") is not None:            # the owner's Kotak figure wins over the book
            r["gross"] = round(float(k["gross"]), 2)
            r["net"] = round(float(k["net"]), 2) if k.get("net") is not None else round(r["gross"] - (r["charges"] or 0), 2)
    return {"today": today, "rows": rows, "generated": now_ist().strftime("%H:%M:%S")}


def curve(date: str, book: str):
    if not DAY.match(date or "") or not LIVE_BOOK.match(book or ""):
        return None
    g = digest(date, book)
    if g:
        return {"date": date, "book": book, "points": g["curve"], "final": True}
    src = _hist(date, book)   # today, still running: sample the growing file
    rows = [r for r in _jsonl(src) if r.get("mtm") is not None and r.get("t")]
    step = max(1, len(rows) // CURVE_POINTS)
    pts = [[round(r["t"], 1), round(r["mtm"], 1)] for r in rows[::step]]
    if rows and (not pts or pts[-1][0] != round(rows[-1]["t"], 1)):
        pts.append([round(rows[-1]["t"], 1), round(rows[-1]["mtm"], 1)])
    return {"date": date, "book": book, "points": pts, "final": False}


def fills(date: str, book: str):
    if not DAY.match(date or "") or not LIVE_BOOK.match(book or ""):
        return None
    keep = ("time", "side", "kind", "strike", "lots", "price", "reason")
    return [{k: t.get(k) for k in keep} for t in _jsonl(CEPE_DATA / "books" / date / f"{book}_trades.jsonl")]


def load_kotak() -> dict:
    try:
        return json.loads(KOTAK.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_kotak(date: str, book: str, gross, net) -> dict:
    """Owner's Kotak P&L for one book-day (gross = before charges, net = after; both blank = remove)."""
    if not DAY.match(date or "") or not LIVE_BOOK.match(book or ""):
        raise ValueError("bad date or book")
    num = lambda v: None if v in (None, "") else round(float(str(v).replace(",", "").replace("₹", "")), 2)
    g, n = num(gross), num(net)
    with _lock:
        doc = load_kotak()
        key = f"{date}|{book}"
        if g is None and n is None:
            doc.pop(key, None)
        else:
            if g is None:
                raise ValueError("enter Kotak's gross P&L (before charges)")
            doc[key] = {"gross": g, "net": n, "at": now_ist().strftime("%Y-%m-%d %H:%M")}
        KOTAK.parent.mkdir(parents=True, exist_ok=True)
        tmp = KOTAK.with_suffix(".tmp")
        tmp.write_text(json.dumps(doc, indent=1), encoding="utf-8")
        os.replace(tmp, KOTAK)
    return {"ok": True, "date": date, "book": book, "kotak": doc.get(key)}


def load_notes() -> dict:
    try:
        return json.loads(NOTES.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_note(date: str, text: str) -> dict:
    if not DAY.match(date or ""):
        raise ValueError("bad date")
    with _lock:
        notes = load_notes()
        text = str(text or "").strip()[:2000]
        if text:
            notes[date] = text
        else:
            notes.pop(date, None)
        NOTES.parent.mkdir(parents=True, exist_ok=True)
        tmp = NOTES.with_suffix(".tmp")
        tmp.write_text(json.dumps(notes, indent=1, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, NOTES)
    return {"ok": True, "date": date, "note": text}
