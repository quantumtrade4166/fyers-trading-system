"""
cepe_imbalance/hedge.py — owner 7-Dec-2026: HEDGES for the Synthetic / Premium books (ALGO tab, under the chain).

The owner used to buy ~Rs 1 far-OTM hedges by hand. Per book he sets: price (Rs), lots, time, CE / PE.
  * at that time (Mon-Fri, once a day) the engine BUYS, on each ticked side, the OTM strike whose price is
    CLOSEST to the price he typed. "Deploy now" does the same at once.
  * once held, the hedges follow his settings (owner 7-Dec):
      Save with fewer lots  -> the extra lots are sold          Save with more lots -> more of the same strike
      a side unticked + Save -> that side is sold
      Deploy with hedges held -> each side moves to the strike closest to the (new) price: the NEW strike is
                                 bought first, then the old one sold (the shorts are never left unhedged)
      Exit hedges            -> every hedge sold
  * nothing else ever sells them: they are NOT book positions, so the book's MTM stop / target / exits /
    15:15 square-off never touch them. Their orders live in books/{date}/{NAME}_hedge.json (not in the
    book's order list), so the book's own Kotak checks and the journal's Kotak check are unchanged.

LIVE: real marketable LIMIT orders on Kotak D. BUYS only while the book is ARMED; a buy limit never goes above
max(2 x price, price + Rs 1). A SELL is never bigger than what Kotak holds LONG in that contract (read fresh
just before) - a hedge already closed in the Kotak app can never turn into a short. An order Kotak cannot
confirm is never re-sent (status UNKNOWN - check Kotak).
PAPER: filled at once at the ask (buy) / bid (sell).
"""
import datetime as dt
import json
import logging
import threading
import time

from live_trading_options.cepe_imbalance import config as C
from live_trading_options.cepe_imbalance.book import IST, atomic_write

log = logging.getLogger("cepe.hedge")

DEFAULTS = {"on": False, "price": 1.0, "lots": 1, "time": "09:15:05", "ce": True, "pe": True}
SPAN_PTS = {"NIFTY": 3000.0, "SENSEX": 9000.0}     # OTM distance searched for the closest-price strike
MAX_PER_SIDE = 70                                  # strikes watched per side while hedges may be (re)bought
LATE_S = 300                                       # engine down at hedge time: still buy up to 5 min late
FRESH_S = 30.0                                     # a candidate's quote must be this fresh
RECHECK_S = 10.0                                   # an UNKNOWN hedge order is looked up in Kotak's book this often
ATTEMPTS = {"BUY": 3, "SELL": 5}
WAIT_S = 2.0


def clean_settings(d: dict, old: dict | None = None) -> dict:
    s = {**DEFAULTS, **(old or {})}
    for k in ("on", "ce", "pe"):
        if k in d:
            s[k] = bool(d[k])
    if "price" in d:
        p = float(d["price"])
        if not 0.05 <= p <= 500:
            raise ValueError("price must be between 0.05 and 500")
        s["price"] = round(p, 2)
    if "lots" in d:
        n = int(d["lots"])
        if not 1 <= n <= 500:
            raise ValueError("lots must be 1 to 500 (use Exit hedges to sell them all)")
        s["lots"] = n
    if "time" in d:
        t = str(d["time"]).strip()
        tm = dt.time.fromisoformat(t if len(t) > 5 else t + ":00")
        s["time"] = tm.strftime("%H:%M:%S")
    if not (s["ce"] or s["pe"]):
        raise ValueError("tick CE, PE or both")
    return s


def price_of(q, side="BUY"):
    """What a hedge trades at: the ask to buy / the bid to sell, else the last price."""
    if not q:
        return None
    px = q.ask if side == "BUY" else q.bid
    return px if px and px > 0 else (q.ltp if q.ltp and q.ltp > 0 else None)


class Hedge:
    """One book's hedges for one day."""

    def __init__(self, runner, engine):
        self.r = runner
        self.E = engine
        self.name = runner.name
        self.lock = threading.RLock()
        self.busy = False
        self._rechk_at = 0.0
        self.doc = {"date": runner.date, "status": "waiting", "msg": "", "legs": [], "orders": [], "done_at": None}
        self._load()

    # ── files / settings ────────────────────────────────────────────────────
    def _path(self):
        return C.DATA / "books" / self.r.date / f"{self.name}_hedge.json"

    def _load(self):
        if not self.r.persist:
            return
        p = self._path()
        if p.exists():
            try:
                self.doc.update(json.loads(p.read_text(encoding="utf-8")))
            except ValueError:
                log.exception("%s hedge file unreadable", self.name)
        if self.doc["status"] == "working":                    # engine restarted mid-job
            self.doc["status"] = "unknown" if any(o.get("status") not in ("COMPLETE", "CANCELLED", "REJECTED")
                                                  for o in self.doc["orders"]) else self._settled_status()

    def _save(self):
        if self.r.persist:
            p = self._path()
            p.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(p, json.dumps(self.doc, default=str))

    def settings(self) -> dict:
        """Read from settings(_live).json once, then kept in memory (the timer asks twice a second)."""
        if not hasattr(self, "_s"):
            saved = {}
            if self.r.persist:
                from live_trading_options.cepe_imbalance.engine import load_settings
                saved = load_settings(self.name).get(self.name, {}).get("hedge") or {}
            self._s = {**DEFAULTS, **saved}
        return dict(self._s)

    def save(self, d: dict, wait=False) -> dict:
        """Save the settings. Hedges held -> lots / sides follow at once (the strikes stay; Deploy moves them)."""
        old = self.settings()
        s = clean_settings(d, old)
        if self.r.persist:
            from live_trading_options.cepe_imbalance.engine import save_settings
            save_settings(self.name, hedge=s)
        self._s = s
        self.r.event("hedge_settings", **s)
        out = {"ok": True, "settings": s}
        if self.held() and (s["lots"] != old["lots"] or s["ce"] != old["ce"] or s["pe"] != old["pe"]
                            or self._off_setting(s)):           # 8-Dec: also when an earlier resize never happened
            out["job"] = self._start("resize", wait=wait)
            if not out["job"].get("ok"):
                out.update(ok=False, error="settings saved, but the held hedges were NOT changed: "
                                           + out["job"].get("error", ""))
        return out

    def _off_setting(self, s) -> bool:
        """A held hedge whose size / side does not match the settings (e.g. a Save refused while UNKNOWN)."""
        return any(not s[x["kind"].lower()] or x["units"] != s["lots"] * x["lot"] for x in self.held())

    save_settings = save                                   # old name

    # ── market ──────────────────────────────────────────────────────────────
    def expiry(self):
        return self.E.market.expiry(self.r.und, self.r.expiry_n)

    def candidates(self, kind):
        """OTM contracts on one side, nearest ATM first."""
        m, u = self.E.market, self.r.und
        e = self.expiry()
        atm = m.atm(u, e) if e else None
        if atm is None:
            return []
        span = SPAN_PTS.get(u, 3000.0)
        strikes = m.u.underlyings[u].strikes(e)
        if kind == "CE":
            ks = [s for s in strikes if atm < s <= atm + span]
        else:
            ks = sorted((s for s in strikes if atm - span <= s < atm), reverse=True)
        out = []
        for s in ks[:MAX_PER_SIDE]:
            c = m.contract(u, e, s, kind)
            if c:
                out.append(c)
        return out

    def held(self) -> list:
        return [x for x in self.doc["legs"] if x.get("units")]

    def watch_keys(self) -> list:
        """Feed keys: every hedge leg today + the candidates while the hedges are switched on."""
        keys = [x["key"] for x in self.doc["legs"] if x.get("key")]
        s = self.settings()
        if s["on"] and self.doc["status"] not in ("unknown",):
            for kind in ("CE", "PE"):
                if s[kind.lower()]:
                    keys += [c.key for c in self.candidates(kind)]
        return list(dict.fromkeys(keys))

    def pick(self, kind, target):
        """The OTM strike whose buy price is closest to target (tie: the cheaper / further one)."""
        held = {p.key for p in self.r.book.positions.values() if p.lots}
        best = None
        for c in self.candidates(kind):
            if c.key in held:
                continue
            q = self.E.market.quote(c.key)
            px = price_of(q)
            if px is None or not q.recv_ts or time.time() - q.recv_ts > FRESH_S:
                continue
            score = (abs(px - target), px)
            if best is None or score < best[0]:
                best = (score, c, px)
        return (best[1], best[2]) if best else (None, None)

    # ── timer ───────────────────────────────────────────────────────────────
    def due(self, now: dt.datetime) -> bool:
        s = self.settings()
        if not s["on"] or self.busy or self.doc["status"] != "waiting" or now.weekday() >= 5:
            return False
        at = dt.datetime.combine(now.date(), dt.time.fromisoformat(s["time"]), IST)
        if now < at:
            return False
        if (now - at).total_seconds() > LATE_S:
            with self.lock:
                self.doc.update(status="missed", msg=f"hedge time {s['time']} passed while the engine was not running"
                                                    " - press Deploy now if you still want them")
                self._save()
            self.r.event("hedge_missed", time=s["time"])
            return False
        return True

    def tick(self, now: dt.datetime):
        if (self.r.live and self.doc["status"] == "unknown" and not self.busy
                and time.time() - self._rechk_at > RECHECK_S):        # owner 8-Dec: heal itself, off the timer
            self._rechk_at = time.time()
            threading.Thread(target=self.recheck, daemon=True, name=f"CepeHedgeChk-{self.name}").start()
            return
        if self.due(now):
            self.deploy(how="time")

    def recheck(self) -> dict:
        """Owner 8-Dec: at 09:15 Kotak kept both hedge buys in 'validation pending' ~8 s and refused the cancel,
        so they were marked UNKNOWN with 0 held - but Kotak filled them in full. That locked every lot change
        (UNKNOWN), Clear (Kotak holds them) and Exit (record holds none). Now such an order is looked up again
        in Kotak's order book (by its order id); its fill is booked, and once every order has a final state the
        UNKNOWN is cleared. Nothing is sent to Kotak here."""
        if not self.r.live:
            return {"ok": True, "status": self.doc["status"]}
        from live_trading_options.cepe_imbalance import live as LV
        with self.lock:
            if self.busy:
                return {"ok": False, "error": "hedge orders are being sent"}
            if self.doc["status"] != "unknown":
                return {"ok": True, "status": self.doc["status"]}
            self.busy = True
        try:
            b = self.r.book
            for o in [o for o in self.doc["orders"] if o.get("status") not in LV.TERMINAL]:
                if not b._refresh(o) or o.get("read_error"):
                    o.pop("read_error", None)
                    return {"ok": False, "error": "cannot read Kotak's order book - try again"}
                got = o["filled"] - o.get("booked", 0)
                leg = next((x for x in self.doc["legs"] if x["key"] == o["key"]), None)
                if got > 0 and leg is not None:
                    self._fill(leg, o["side"], got, o["avg"] or float(o["limit"]))
                    o["booked"] = o["filled"]
            with self.lock:
                left = [o for o in self.doc["orders"] if o.get("status") not in LV.TERMINAL]
                if not left:
                    done = []
                    for x in self.doc["legs"]:
                        if x.pop("unknown", None):
                            x["msg"] = (f"Kotak confirmed it later: {x.get('lots', 0):g} lots held @ {x['avg']:g}"
                                        if x["units"] else "Kotak confirmed it later: nothing filled")
                            done.append(f"{x['kind']} {x['strike']:g}: {x['msg']}")
                    self.doc.update(status=self._settled_status(),
                                    msg="record fixed from Kotak's order book - " + ("; ".join(done) or "all final"))
                self._save()
                st = self.doc["status"]
        finally:
            with self.lock:
                self.busy = False
        if st != "unknown":
            self.r.event("hedge_recheck", status=st, msg=self.doc["msg"][:300])
            log.warning("%s HEDGE recheck -> %s: %s", self.name, st, self.doc["msg"])
        return {"ok": st != "unknown", "status": st,
                **({} if st != "unknown" else {"error": "Kotak still shows an earlier hedge order as not final"})}

    # ── owner actions ───────────────────────────────────────────────────────
    def deploy(self, how="now", wait=False) -> dict:
        """Buy the hedges (nothing held) or move them to the strikes closest to the price (hedges held)."""
        if self.r.live and not self.E.live.control.armed(self.name):
            if how == "time":
                with self.lock:
                    self.doc.update(status="skipped", msg="hedge time came but LIVE is not armed - nothing bought")
                    self._save()
                self.r.event("hedge_skipped", why="not armed")
            return {"ok": False, "error": "LIVE is not armed - hedges are real orders"}
        return self._start("shift" if self.held() else "buy", how=how, wait=wait)

    def exit(self, wait=False) -> dict:
        if not self.held():
            return {"ok": False, "error": "no hedges held"}
        return self._start("exit", wait=wait)

    def clear(self) -> dict:
        """Forget today's hedge record (to buy again at the time). Only when nothing is held."""
        if self.doc["status"] == "unknown" and not self.busy:
            self.recheck()
        with self.lock:
            if self.busy:
                return {"ok": False, "error": "hedge orders are being sent"}
            if self.r.live:
                at = [x["symbol"] for x in self.doc["legs"] if (self._kotak(x["key"]) or 0) > 0]
                if at:
                    return {"ok": False, "error": "Kotak still holds " + ", ".join(at) + " - Exit hedges or close them in Kotak first"}
            elif self.held():
                return {"ok": False, "error": "hedges are held - Exit hedges first"}
            self.doc.update(status="waiting", msg="", legs=[], done_at=None)
            self._save()
        self.r.event("hedge_cleared")
        return {"ok": True}

    # ── jobs ────────────────────────────────────────────────────────────────
    def _start(self, job, how="now", wait=False) -> dict:
        if self.doc["status"] == "unknown" and not self.busy:
            self.recheck()                                    # Kotak may have answered by now
        with self.lock:
            if self.busy:
                return {"ok": False, "error": "hedge orders are being sent already"}
            if self.doc["status"] == "unknown" and job != "exit":
                return {"ok": False, "error": "an earlier hedge order's state is UNKNOWN - check Kotak, then Clear"}
            self.busy = True
            self.doc.update(status="working", msg="")
            self._save()
        th = threading.Thread(target=self._run, args=(job, how), daemon=True, name=f"CepeHedge-{self.name}")
        th.start()
        if wait:
            th.join()
        return {"ok": True, "job": job}

    def _settled_status(self):
        if self.held():
            return "holding"
        return "exited" if any(x.get("bought") for x in self.doc["legs"]) else "failed"

    def _run(self, job, how):
        msgs = []
        try:
            self._sync(job, msgs)
        except Exception as e:                                  # never leaves the panel stuck on "working"
            log.exception("%s hedge %s", self.name, job)
            msgs.append(f"error {type(e).__name__}: {e}")
        with self.lock:
            st = "unknown" if any(x.get("unknown") for x in self.doc["legs"]) else self._settled_status()
            self.doc.update(status=st, msg="; ".join(msgs) or "nothing to do",
                            done_at=dt.datetime.now(IST).strftime("%H:%M:%S"))
            self._save()
            self.busy = False
        self.r.event(f"hedge_{job}", how=how, status=st, msg=self.doc["msg"][:300])
        log.warning("%s HEDGE %s (%s) -> %s: %s", self.name, job, how, st, self.doc["msg"])

    def _sync(self, job, msgs):
        """job: buy / shift (re-pick the strikes) | resize (same strikes, new lots / sides) | exit (sell all)."""
        s = self.settings()
        for kind in ("CE", "PE"):
            act = [x for x in self.held() if x["kind"] == kind]
            want_lots = s["lots"] if s[kind.lower()] and job != "exit" else 0
            if not want_lots:
                for x in act:
                    self._trade(x, "SELL", x["units"], s["price"], msgs)
                continue
            if job == "resize":                             # same strikes, new lots
                for x in act:
                    self._trade(x, "BUY" if want_lots * x["lot"] > x["units"] else "SELL",
                                abs(want_lots * x["lot"] - x["units"]), s["price"], msgs)
                continue
            c, _px = self.pick(kind, s["price"])
            if c is None:
                kept = ", ".join("%g" % x["strike"] for x in act)
                msgs.append(f"{kind}: no OTM strike with a fresh price - " + (f"kept {kept}" if act else "not bought"))
                continue
            same = [x for x in act if x["key"] == c.key]
            if same:                                        # already the closest strike: just the lots
                x = same[0]
                diff = want_lots * x["lot"] - x["units"]
                if diff:
                    self._trade(x, "BUY" if diff > 0 else "SELL", abs(diff), s["price"], msgs)
                else:
                    msgs.append(f"{kind} {c.strike:g}: already held")
                act = [y for y in act if y is not x]
                for y in act:
                    self._trade(y, "SELL", y["units"], s["price"], msgs)
                continue
            new = self._leg(c, kind)
            self._trade(new, "BUY", int(want_lots * c.lot), s["price"], msgs)
            if not new["units"]:                            # new one not bought: the old hedge stays
                if not new.get("bought") and not new.get("unknown"):
                    with self.lock:                         # never bought: not a hedge of today (msg kept above)
                        self.doc["legs"] = [y for y in self.doc["legs"] if y is not new]
                if act:
                    msgs.append(f"{kind}: kept " + ", ".join("%g" % x["strike"] for x in act))
                continue
            for x in act:                                   # new one bought first, then the old one sold
                self._trade(x, "SELL", x["units"], s["price"], msgs)

    def _leg(self, c, kind):
        for x in self.doc["legs"]:
            if x["key"] == c.key:
                return x
        x = {"key": c.key, "symbol": c.symbol, "kind": kind, "strike": c.strike, "expiry": c.expiry,
             "lot": c.lot, "unit_value": c.lot * c.mult, "units": 0, "avg": 0.0, "realized": 0.0, "msg": ""}
        with self.lock:
            self.doc["legs"].append(x)
        return x

    def _fill(self, leg, side, units, px):
        mult = leg["unit_value"] / leg["lot"] if leg["lot"] else 1
        with self.lock:
            if side == "BUY":
                leg["bought"] = True
                tot = leg["units"] + units
                leg["avg"] = round((leg["avg"] * leg["units"] + px * units) / tot, 4)
                leg["units"] = tot
            else:
                units = min(units, leg["units"])
                leg["realized"] = round(leg.get("realized", 0.0) + (px - leg["avg"]) * units * mult, 2)
                leg["units"] -= units
            leg["lots"] = round(leg["units"] / leg["lot"], 4) if leg["lot"] else leg["units"]
            leg["fill_ts"] = time.time()
            self._save()

    def _kotak(self, key):
        """Units Kotak holds in key (whole account; + = long), None when not known."""
        if not self.r.live:
            return None
        a = self.E.live.account
        with a.lock:
            if not a.pos_at:
                return None
            return a.pos.get(key, 0)

    def _kotak_long_now(self, leg):
        """Fresh read of what Kotak holds LONG in a hedge (after our last fill on it). None = cannot tell."""
        from live_trading_options.cepe_imbalance import live as LV
        a = self.E.live.account
        lag = leg.get("fill_ts", 0) + LV.POS_AFTER_FILL_S - time.time()
        if lag > 0:
            time.sleep(min(lag, LV.POS_AFTER_FILL_S))
        if not a.read_positions():
            return None
        n = self._kotak(leg["key"])
        return None if n is None else max(n, 0)

    def _trade(self, leg, side, units, target, msgs):
        units = int(units)
        lots = units / leg["lot"] if leg["lot"] else units
        tag = f"{side} {lots:g} {leg['kind']} {leg['strike']:g}"
        if units <= 0:
            return
        if side == "BUY" and self.r.live and not self.E.live.control.armed(self.name):
            msgs.append(f"{tag}: LIVE not armed - not bought")
            return
        c = self.E.market.u.by_key.get(leg["key"])
        if c is None:
            msgs.append(f"{tag}: unknown contract")
            return
        if not self.r.live:
            px = price_of(self.E.market.quote(c.key), side)
            if px is None:
                msgs.append(f"{tag}: no price")
                return
            self._fill(leg, side, units, px)
            leg["msg"] = f"paper {side.lower()} {lots:g} lots @ {px:g}"
            msgs.append(f"{tag} @ {px:g}")
            return
        if side == "SELL":
            long_ = self._kotak_long_now(leg)
            if long_ is None:
                msgs.append(f"{tag}: cannot read Kotak positions - not sold")
                return
            if long_ < units:
                if long_ <= 0:                              # closed in the Kotak app already
                    self._fill(leg, "SELL", units, price_of(self.E.market.quote(c.key), "SELL") or 0.0)
                    leg["msg"] = "Kotak holds none - closed outside (taken off the record at the screen price)"
                    msgs.append(f"{tag}: Kotak holds none - taken off the record")
                    return
                gone = min(units - long_, leg["units"] - long_)
                if gone > 0:                                # the part closed in the Kotak app: off the record
                    self._fill(leg, "SELL", gone, price_of(self.E.market.quote(c.key), "SELL") or 0.0)
                msgs.append(f"{tag}: Kotak holds only {long_} units (rest closed outside) - selling {long_}")
                units = long_
        got = self._live(c, leg, side, units, target)
        msgs.append(f"{tag}: {leg['msg']}" if got < units else f"{tag} @ {leg['last_px']:g}")

    def _live(self, c, leg, side, units, target):
        b = self.r.book
        from live_trading_options.cepe_imbalance import live as LV
        cap = max(2 * target, target + 1.0)
        freeze = LV.FREEZE.get(self.r.und, 10 ** 9)
        filled, value = 0, 0.0
        leg["msg"] = ""
        for a in range(1, ATTEMPTS[side] + 1):
            rem = units - filled
            if rem <= 0:
                break
            chunk = min(rem, freeze - freeze % max(1, c.lot) or c.lot)
            px, src = b._first_price(c, side) if a == 1 else (None, "")
            if px is None:
                px, src = b._depth_price(c, side, chunk, a)
            if px is None:
                leg["msg"] = f"no price ({src})"
                b.ctx.sleep(0.3)
                continue
            if side == "BUY" and px > cap:
                leg["msg"] = f"price {px:g} is above the limit {cap:g} for a Rs {target:g} hedge - not bought"
                break
            o = self._send(c, side, chunk, px, src, a)
            if o["status"] != "REJECTED":
                b._wait(o, WAIT_S)
                if o["status"] not in LV.TERMINAL:
                    b._cancel(o)
                    b._wait(o, LV.CONFIRM_S)
                if o["status"] not in LV.TERMINAL and not o.get("oid"):
                    b._wait(o, LV.LOST_WAIT_S)
            got = o["filled"] - o.get("booked", 0)
            if got > 0:
                self._fill(leg, side, got, o["avg"] or px)
                o["booked"] = o["filled"]
                filled += got
                value += got * (o["avg"] or px)
            with self.lock:
                self._save()
            if o["status"] not in LV.TERMINAL:
                leg["unknown"] = True
                leg["msg"] = (f"order {o.get('oid') or o['tag']}: Kotak did not confirm fill / cancel - CHECK KOTAK"
                              " (not re-sent)")
                break
            if o["status"] == "REJECTED":
                leg["msg"] = o.get("reason") or "rejected"
                if LV.is_margin(leg["msg"]):
                    break
                continue
        if filled:
            leg["last_px"] = round(value / filled, 2)
        if filled >= units:
            leg["msg"] = f"{side.lower()} {units / c.lot:g} lots @ {leg['last_px']:g}"
        elif filled and not leg.get("unknown"):
            leg["msg"] = f"only {filled}/{units} @ {leg['last_px']:g} - " + (leg["msg"] or "not filled")
        elif not leg["msg"]:
            leg["msg"] = "not filled"
        self.E.live.account.kick()
        return filled

    def _send(self, c, side, qty, px, src, attempt):
        b = self.r.book
        from live_trading_options.cepe_imbalance import live as LV
        o = {"t0": time.time(), "time": dt.datetime.now(IST).strftime("%H:%M:%S.%f")[:-3], "key": c.key,
             "symbol": c.symbol, "kind": c.kind, "strike": c.strike, "side": side, "qty": int(qty), "limit": px,
             "price_src": src, "attempt": attempt, "reason": "hedge", "tag": b._tag(), "oid": None,
             "status": "SENDING", "filled": 0, "avg": 0.0, "booked": 0}
        with self.lock:
            self.doc["orders"].append(o)
            self._save()                                       # on disk BEFORE it goes to Kotak
        t = time.time()
        r = b.account.call("place_order", exchange_segment=c.seg, product=LV.PRODUCT, price=f"{px:.2f}",
                           order_type="L", quantity=str(int(qty)), validity="DAY", trading_symbol=c.symbol,
                           transaction_type="B" if side == "BUY" else "S", tag=o["tag"])
        o["ms_ack"] = round((time.time() - t) * 1000)
        err, oid = LV.resp_error(r), LV.extract_oid(r)
        if oid and not err:
            o.update(oid=oid, status="OPEN")
        elif not oid and err and LV.not_sent(err):          # 8-Dec: never reached Kotak -> next try re-sends
            o.update(status="REJECTED", not_sent=True,
                     reason=f"hedge - not sent, could not connect to Kotak ({err[:90]}) - re-sending")
        elif not oid and (not err or LV.is_timeout(err)):
            o["reason"] = f"hedge - no clear reply from Kotak ({err or 'no order id'}) - checking its order book"
        else:
            o.update(status="REJECTED", reason=f"Kotak refused: {err or 'no order id'}")
        log.warning("LIVE HEDGE %s %s %s %d @ %s (try %d, %s) -> %s %s", self.name, side, c.symbol, qty, px, attempt,
                    src, oid, err or "")
        return o

    # ── screen ──────────────────────────────────────────────────────────────
    def view(self) -> dict:
        s = self.settings()
        m = self.E.market
        with self.lock:
            legs = []
            pnl = 0.0
            for x in self.doc["legs"]:
                q = m.quote(x["key"])
                mark = m.mark(x["key"]) if q else None
                mult = x["unit_value"] / x["lot"] if x["lot"] else 1
                unreal = (mark - x["avg"]) * x["units"] * mult if (mark and x["units"]) else 0.0
                p = round(x.get("realized", 0.0) + unreal, 2)
                pnl += p
                legs.append({**{k: x.get(k) for k in ("kind", "strike", "symbol", "units", "lots", "avg", "realized",
                                                      "msg", "unknown")},
                             "ltp": q.ltp if q else None, "bid": q.bid if q else None, "pnl": p,
                             "kotak_units": self._kotak(x["key"])})
            preview = {}
            if s["on"] or not self.held():
                for kind in ("CE", "PE"):
                    if s[kind.lower()]:
                        c, px = self.pick(kind, s["price"])
                        preview[kind] = {"strike": c.strike, "symbol": c.symbol, "price": px} if c else None
            return {"name": self.name, "live": self.r.live, "settings": s, "status": self.doc["status"],
                    "msg": self.doc["msg"], "done_at": self.doc["done_at"], "busy": self.busy, "legs": legs,
                    "held": bool(self.held()), "pnl": round(pnl, 2) if legs else None, "preview": preview,
                    "armed": self.E.live.control.armed(self.name) if self.r.live else None,
                    "orders": [{k: o.get(k) for k in ("time", "side", "symbol", "qty", "limit", "status", "filled", "avg",
                                                     "oid", "reason")} for o in self.doc["orders"][-30:]]}
