"""
charts_terminal/instruments.py — every tradable instrument, from Kite's public instrument lists.

Source: https://api.kite.trade/instruments/<EXCHANGE> (public, no login), downloaded once a day per
exchange and cached in data/master/. If today's download fails the newest cached list is used and
`stale` says so. Nothing here is hard-coded: the NSE F&O stock universe is "every NFO future whose
underlying is an NSE equity", so NSE additions/removals appear the day Kite's list changes.
"""
from __future__ import annotations

import bisect
import csv
import datetime as dt
import io
import logging
import re
import threading
from dataclasses import dataclass, field

from .config import MASTER, ist_now

log = logging.getLogger("charts.instruments")

URL = "https://api.kite.trade/instruments/{}"
EXCHANGES = ("NSE", "NFO", "BSE", "BFO", "MCX")

# Index spot -> the derivative root that trades on it (only where both exist in Kite's lists)
INDEX_ROOT = {"NIFTY 50": "NIFTY", "NIFTY BANK": "BANKNIFTY", "NIFTY FIN SERVICE": "FINNIFTY",
              "NIFTY MID SELECT": "MIDCPNIFTY", "NIFTY NEXT 50": "NIFTYNXT50",
              "SENSEX": "SENSEX", "BANKEX": "BANKEX", "SENSEX50": "SENSEX50"}
KIND_WORDS = {"CE": "CE", "PE": "PE", "CALL": "CE", "PUT": "PE", "FUT": "FUT", "FUTURE": "FUT",
              "FUTURES": "FUT", "EQ": "EQ", "STOCK": "EQ", "INDEX": "INDEX"}
MONTHS = {m: i for i, m in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"], 1)}


@dataclass
class Inst:
    token: int
    symbol: str          # Kite tradingsymbol
    exchange: str        # NSE / NFO / BSE / BFO / MCX
    kind: str            # EQ / INDEX / FUT / CE / PE
    name: str            # company name (EQ), index name, or underlying root (derivatives)
    root: str            # search root: EQ symbol, index root, or derivative underlying
    expiry: str = ""     # YYYY-MM-DD
    strike: float = 0.0
    lot: int = 1
    tick: float = 0.05
    segment: str = ""

    def public(self) -> dict:
        d = {"token": self.token, "symbol": self.symbol, "exchange": self.exchange,
             "kind": self.kind, "name": self.name, "root": self.root, "lot": self.lot,
             "tick": self.tick}
        if self.expiry:
            d["expiry"] = self.expiry
        if self.kind in ("CE", "PE"):
            d["strike"] = self.strike
        return d


@dataclass
class Master:
    by_token: dict = field(default_factory=dict)
    roots: list = field(default_factory=list)          # sorted search roots
    by_root: dict = field(default_factory=dict)        # root -> [Inst]
    equity: dict = field(default_factory=dict)         # NSE symbol -> Inst
    indices: list = field(default_factory=list)        # [Inst]
    fno_stocks: list = field(default_factory=list)     # NSE symbols with stock F&O, sorted
    derivs: dict = field(default_factory=dict)         # root -> {"fut": [...], "opt": {expiry: {...}}}
    loaded_at: str = ""
    files: dict = field(default_factory=dict)          # exchange -> (date, stale)


def _download(exchange: str, day: str) -> tuple[str, str, bool]:
    """(csv text, date of the list, stale?) — today's list, else the newest cached one."""
    cache = MASTER / f"kite_{exchange}_{day}.csv"
    if cache.exists() and cache.stat().st_size > 5_000:
        return cache.read_text(encoding="utf-8"), day, False
    try:
        import requests
        text = requests.get(URL.format(exchange), timeout=90).text
        if "instrument_token" not in text[:200]:
            raise RuntimeError(f"unexpected reply {text[:100]!r}")
        tmp = cache.with_suffix(".tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(cache)
        for old in sorted(MASTER.glob(f"kite_{exchange}_*.csv"))[:-3]:   # keep 3 days
            old.unlink(missing_ok=True)
        return text, day, False
    except Exception as e:
        olds = sorted(MASTER.glob(f"kite_{exchange}_*.csv"))
        if not olds:
            raise RuntimeError(f"Kite {exchange} instrument list unavailable: {e}") from e
        log.warning("Kite %s list download failed (%s) — using %s", exchange, e, olds[-1].name)
        return olds[-1].read_text(encoding="utf-8"), olds[-1].stem.split("_")[-1], True


def _f(v, default=0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def build(texts: dict, today: str) -> Master:
    """Build the master from {exchange: csv text}. Pure — used by tests with small CSVs."""
    m = Master()
    nse_eq: dict[str, Inst] = {}
    rows_by_ex = {ex: list(csv.DictReader(io.StringIO(t))) for ex, t in texts.items()}

    def add(i: Inst):
        m.by_token[i.token] = i
        m.by_root.setdefault(i.root, []).append(i)

    for ex in ("NSE", "BSE"):
        for r in rows_by_ex.get(ex, []):
            seg, typ = r.get("segment", ""), r.get("instrument_type", "")
            tok = int(r["instrument_token"])
            if seg == "INDICES":
                nm = r.get("tradingsymbol") or r.get("name")
                i = Inst(tok, nm, ex, "INDEX", nm, INDEX_ROOT.get(nm, nm.replace(" ", "")),
                         tick=_f(r.get("tick_size"), 0.05) or 0.05, segment=seg)   # Kite lists 0 for indices
                add(i)
                m.indices.append(i)
            elif typ == "EQ" and seg in ("NSE", "BSE"):
                sym = r["tradingsymbol"]
                i = Inst(tok, sym, ex, "EQ", (r.get("name") or sym).strip(), sym,
                         lot=int(_f(r.get("lot_size"), 1)) or 1, tick=_f(r.get("tick_size"), 0.05),
                         segment=seg)
                add(i)
                if ex == "NSE":
                    nse_eq[sym] = i

    for ex in ("NFO", "BFO", "MCX"):
        for r in rows_by_ex.get(ex, []):
            typ = r.get("instrument_type", "")
            if typ not in ("FUT", "CE", "PE"):
                continue
            exp = (r.get("expiry") or "")[:10]
            if exp and exp < today:                # Kite lists only live contracts; belt and braces
                continue
            root = (r.get("name") or "").strip().strip('"')
            i = Inst(int(r["instrument_token"]), r["tradingsymbol"], ex, typ, root, root,
                     expiry=exp, strike=round(_f(r.get("strike")), 2),
                     lot=int(_f(r.get("lot_size"), 1)) or 1, tick=_f(r.get("tick_size"), 0.05),
                     segment=r.get("segment", ""))
            add(i)
            d = m.derivs.setdefault(root, {"fut": [], "opt": {}, "exchange": ex})
            if typ == "FUT":
                d["fut"].append(i)
            else:
                e = d["opt"].setdefault(exp, {})
                e.setdefault(i.strike, {})[typ] = i

    for d in m.derivs.values():
        d["fut"].sort(key=lambda i: i.expiry)
    m.equity = nse_eq
    m.fno_stocks = sorted(r for r, d in m.derivs.items()
                          if d["exchange"] == "NFO" and d["fut"] and r in nse_eq)
    m.indices.sort(key=lambda i: (i.exchange, i.symbol))
    m.roots = sorted(m.by_root)
    m.loaded_at = ist_now().isoformat(timespec="seconds")
    return m


# ── search ────────────────────────────────────────────────────────────────────

_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_DDMON_RE = re.compile(r"^(\d{1,2})([A-Z]{3})(\d{2,4})?$")


def _word_filter(w: str):
    """A predicate for one query word that is not the root (kind, strike, expiry)."""
    if w in KIND_WORDS:
        k = KIND_WORDS[w]
        return lambda i: i.kind == k
    if re.fullmatch(r"\d+(\.\d+)?", w):
        v = float(w)
        return lambda i: (i.kind in ("CE", "PE") and abs(i.strike - v) < 1e-6) or i.symbol.find(w) >= 0
    mm = _DATE_RE.match(w)
    if mm:
        return lambda i: i.expiry == w
    mm = _DDMON_RE.match(w)
    if mm and mm.group(2) in MONTHS:
        dd, mon = int(mm.group(1)), MONTHS[mm.group(2)]
        return lambda i: bool(i.expiry) and int(i.expiry[5:7]) == mon and int(i.expiry[8:10]) == dd
    if w in MONTHS:
        mon = MONTHS[w]
        return lambda i: bool(i.expiry) and int(i.expiry[5:7]) == mon
    return lambda i: w in i.symbol or w in i.name.upper()


_KIND_RANK = {"INDEX": 0, "EQ": 1, "FUT": 2, "CE": 3, "PE": 3}
_EX_RANK = {"NSE": 0, "NFO": 0, "BSE": 1, "BFO": 1, "MCX": 2}


def search(m: Master, query: str, limit: int = 60, kinds: set | None = None,
           exchange: str | None = None) -> list[Inst]:
    q = query.strip().upper()
    if not q:
        return []
    words = q.split()
    first, rest = words[0], words[1:]
    if first in KIND_WORDS and rest:            # "FUT RELIANCE" -> root first
        first, rest = rest[0], [first] + rest[1:]

    # candidate roots: prefix match on the root; plus company-name match for equities
    lo = bisect.bisect_left(m.roots, first)
    cand_roots = []
    for r in m.roots[lo:]:
        if not r.startswith(first):
            break
        cand_roots.append(r)
    pool: list[Inst] = [i for r in cand_roots for i in m.by_root[r]]
    if len(first) >= 3:
        seen = {i.token for i in pool}
        for i in m.equity.values():
            if i.token not in seen and first in i.name.upper():
                pool.append(i)
        for i in m.indices:
            if i.token not in seen and first in i.symbol.upper().replace(" ", ""):
                pool.append(i)
    preds = [_word_filter(w) for w in rest]
    out = []
    for i in pool:
        if kinds and i.kind not in kinds:
            continue
        if exchange and i.exchange != exchange:
            continue
        if all(p(i) for p in preds):
            out.append(i)

    def rank(i: Inst):
        exact = 0 if (i.symbol == q or i.root == first) else 1
        return (exact if i.kind in ("EQ", "INDEX") else 1, not i.root.startswith(first),
                _KIND_RANK.get(i.kind, 9), _EX_RANK.get(i.exchange, 9), i.root != first,
                "-" in i.symbol, i.expiry or "", i.strike, i.symbol)
    out.sort(key=rank)
    return out[:limit]


# ── the live master (reloads itself once a day) ───────────────────────────────

class InstrumentStore:
    def __init__(self, exchanges=EXCHANGES):
        self.exchanges = exchanges
        self._m: Master | None = None
        self._day = ""
        self._lock = threading.Lock()

    def master(self) -> Master:
        day = ist_now().date().isoformat()
        if self._m is not None and self._day == day:
            return self._m
        with self._lock:
            if self._m is None or self._day != day:
                texts, files = {}, {}
                for ex in self.exchanges:
                    try:
                        texts[ex], d, stale = _download(ex, day)
                        files[ex] = {"date": d, "stale": stale}
                    except Exception as e:
                        log.error("%s", e)
                        files[ex] = {"date": None, "stale": True, "error": str(e)}
                m = build(texts, day)
                m.files = files
                self._m, self._day = m, day
                log.info("instruments: %d tokens, %d F&O stocks, %d indices",
                         len(m.by_token), len(m.fno_stocks), len(m.indices))
        return self._m

    def get(self, token: int) -> Inst | None:
        return self.master().by_token.get(int(token))

    def underlying_of(self, i: Inst) -> Inst | None:
        """The spot instrument a derivative (or the equity itself) belongs to."""
        m = self.master()
        if i.kind in ("EQ", "INDEX"):
            return i
        if i.root in m.equity:
            return m.equity[i.root]
        for idx in m.indices:
            if idx.root == i.root:
                return idx
        return None

    def derivatives(self, root: str) -> dict:
        m = self.master()
        d = m.derivs.get(root.upper())
        if not d:
            return {"root": root.upper(), "futures": [], "expiries": [], "lot": None}
        expiries = sorted(d["opt"])
        lot = d["fut"][0].lot if d["fut"] else None
        if lot is None and expiries:
            any_opt = next(iter(next(iter(d["opt"][expiries[0]].values())).values()))
            lot = any_opt.lot
        return {"root": root.upper(), "exchange": d["exchange"], "lot": lot,
                "futures": [f.public() for f in d["fut"]],
                "expiries": [{"expiry": e, "strikes": len(d["opt"][e]),
                              "weekly": not _is_monthly(e, expiries)} for e in expiries]}

    def chain(self, root: str, expiry: str) -> list[dict]:
        """Every strike of one expiry: [{strike, CE: inst, PE: inst}] ascending."""
        d = self.master().derivs.get(root.upper(), {}).get("opt", {}).get(expiry)
        if not d:
            return []
        return [{"strike": k, "CE": v.get("CE").public() if v.get("CE") else None,
                 "PE": v.get("PE").public() if v.get("PE") else None} for k, v in sorted(d.items())]


def _is_monthly(expiry: str, all_expiries: list[str]) -> bool:
    """A monthly expiry is the last listed expiry of its calendar month."""
    ym = expiry[:7]
    return expiry == max(e for e in all_expiries if e[:7] == ym)
