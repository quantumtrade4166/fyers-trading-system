# Charts Terminal — audit, decisions and build plan

Started 2026-12-06 (Session 48). A TradingView-style charting terminal for the owner's
trading stack. **Read-only: it never places orders.**

---

## 1. Audit of the existing system (what we build on)

| Area | What exists | Used by the terminal? |
|---|---|---|
| Web stack | FastAPI + uvicorn, **vanilla JS + Tailwind**, no frontend build step. Main dashboard `deployment/main.py` (:8000, `dash.trading.contact`); newer tools are their own small FastAPI services with their own page (CE/PE :47690, MCX desk :47680 `mcx.trading.contact`) | Same stack: FastAPI service + plain ES-module JS, no npm build |
| Charting | `lightweight-charts` 4.1/4.2 from a CDN in 10 pages | **Lightweight Charts 5.3.0** (Apache-2.0), vendored locally — v5 adds panes and the primitives API that drawings and Volume Profile need |
| Auth | Cloudflare Access in front of every public hostname (owner's email). No app-level user table | User id = `Cf-Access-Authenticated-User-Email` header (`local` when run on the PC) |
| Database | None — JSON/parquet files per tool | One SQLite file `charts_terminal/data/terminal.db` (workspaces, watchlists, drawings, templates, alerts) |
| Live data | **Kite tick bus** (`live_trading_options/tickbus`, task `TickBus`, 127.0.0.1:47670): one Zerodha websocket shared by every engine; `BusTicker` is a drop-in `KiteTicker` | **Yes** — the terminal is one more local bus consumer. It never opens its own Zerodha socket (Zerodha caps 3 per API key) |
| Instruments | `feedlink/kite_master.py` downloads Kite's public instrument CSVs daily (NFO/BFO/MCX) | Same public CSVs (+ NSE, BSE) → symbol search, F&O universe, expiries, strikes, lot sizes |
| History | Kite `historical_data` already used by ST Directional (3 req/s pacing); local parquet archives (stocks 5-min 2024-26, NIFTY index 1-min 2020-26) | Kite history (cached on disk). Local parquet = offline fallback, labelled as such |
| Kite session | `deployment/zerodha_token.json` written by `ZerodhaAutoLogin` 09:00 weekdays on the VPS; `KITE_API_KEY` in `deployment/.env` | Read only. No token → history falls back to local archive and live is shown as OFF |
| Deploy | VPS `C:\trading\fyers_data_pipeline`, scp (never `git pull`), Windows tasks, Cloudflare tunnel `vps-20261010` | New task `ChartsTerminal`, new hostname `charts.trading.contact` (owner approves the tunnel change) |

Untouched: every engine, the tick bus code, the dashboard, the desks. The terminal only
*reads* the bus, the instrument lists and Kite history.

## 2. Broker for the websocket — **Zerodha Kite, through the existing tick bus**

Why Kite and not the others:
- **Kite** — websocket with LTP, cumulative day volume, OI, OHLC and 5-level depth; a full
  historical API (minute → daily, with OI) for every listed stock, index, future and option;
  a public instrument dump with every contract's expiry, strike, lot size and token. Already
  paid for, already logged in every morning, already shared through the tick bus.
- Kotak — good live feed (used by the desks), but no usable candle history API.
- Fyers — 5,000 REST calls/day for the whole account (backups already use it).
- Breeze — history only, slow, IP-throttles.

## 3. Hard data limits (stated honestly in the UI)

1. **No trade-by-trade data** from any Indian retail API. Volume Profile is therefore either
   *candle-estimated* (each candle's volume spread across its high–low range) or
   *tick-estimated* (each tick's volume increase put at that tick's price, for periods the
   terminal itself watched live). The profile header always says which. It is never called
   exchange volume-at-price.
2. **Seconds timeframes (1s–30s)** have no history at any broker. They are built from live ticks
   from the moment the terminal starts watching a symbol; the chart says from when.
3. **Expired option contracts** are not in Kite history. Futures use Kite's continuous series
   where Kite offers it.
4. Kite history request size limits (minute 60 days, 3/5/10-min 100, 15/30-min 200, 60-min 400,
   day 2000 per call) and 3 calls/s — handled by chunking, pacing and a disk cache.
5. Indices have no volume. Stock OI comes from the stock's futures.

## 4. Architecture

```
                 Kite websocket (1 socket, owned by TickBus)
                               │ 127.0.0.1:47670
   Kite REST history ──┐       ▼
   Kite instrument CSV ┤  charts_terminal service (:47710, FastAPI, own process)
   local parquet ──────┘   instruments.py   – search, F&O universe, derivatives, lot sizes
                           history.py       – fetch + disk cache + chunking (Kite / local)
                           aggregate.py     – timeframe engine (session-anchored, exact)
                           live.py          – bus consumer: ticks → per-symbol stream, 1s bars, tick VP
                           quotes.py        – watchlist/F&O quote snapshots
                           store.py         – SQLite workspaces / watchlists / drawings / alerts
                           alerts.py        – server-side alert engine on live ticks
                               │ REST + one websocket per browser tab
                               ▼
   static/ (plain ES modules, no build)
     core/  api.js (REST) · stream.js (WS) · tf.js (same bucket rules as aggregate.py) · undo.js
     chart/ pane.js (one chart) · types.js (HA, Renko, hollow…) · layout.js (multi-chart + sync)
     draw/  engine.js + tools/*.js (primitives anchored to time/price)
     ind/   calc.js (pure maths) · registry.js · manager.js
     vp/    profile.js (maths) · primitive.js (render)
     ui/    toolbar, search, watchlist, fno, optionchain, settings, alerts, workspaces
```

Time on the chart = IST wall-clock seconds (UTC epoch + 19,800) so the axis reads IST.
Intraday bars are anchored to the exchange session open (NSE 09:15, MCX 09:00), so a 45-min
bar is 09:15–10:00, 10:00–10:45… built from exact 15-min bars; 2h/3h/4h from 60-min bars;
weekly/monthly from daily bars. A bar is only built from complete lower-timeframe bars.

## 5. Build phases (each one working before the next)

1. Core chart — service, instruments, search, history + cache, timeframes, chart types, interactions, live bars
2. Drawing engine — toolbar, tools, edit/style/lock/hide, undo/redo, per-symbol persistence
3. Indicators — library, search, settings, multi-instance, panes, templates
4. Volume — volume + MA, Fixed/Visible/Session/Periodic/Developing VP, POC/VAH/VAL
5. Multi-chart — layouts 1–8, sync symbol/tf/crosshair/range, maximise
6. Watchlists + F&O — lists, F&O universe (auto), futures/options picker, option chain, sorting/filters
7. Workspaces, settings, themes, alerts
8. Speed, edge cases, final polish

## 6. Progress

| Phase | Status | Notes |
|---|---|---|
| 1 Core chart | ✅ built 2026-12-06, tested on the PC | service :47710, Kite instrument lists (87k contracts, 218 F&O stocks, auto), search, Kite history + disk cache, local-archive fallback (labelled), 19 timeframes + custom, 10 chart types, range presets, go-to-date, %/log/indexed/auto scales, screenshot, live ticks via the bus (verified end-to-end with a test-only fake bus), seconds bars, last-view restore. **Not yet run against real Kite** (no token on the PC on a Sunday) and **not deployed** |
| 2 Drawing engine + TV-style UI | ✅ built 2026-12-06, tested in the browser pane | left drawing toolbar (31 tools in 7 groups with flyouts: lines, channels, Fibonacci ×6, pitchforks/Gann, shapes, long/short position + measure, text/callout/price label), magnet, stay-in-draw, lock/hide/remove all, cursor modes (cross/dot/arrow); floating style bar (colour, width, dash, text, settings, lock, hide, clone, delete); settings dialog (Style/Text/Levels/Coordinates); undo/redo (Ctrl+Z/Y, 200 steps); Delete/Esc; Alt+T/H/J/V/C/F shortcuts; drawings saved per symbol in SQLite and restored on reload. Right sidebar: watchlist (sections, drag reorder, sortable Last/Chg/Chg%, price flash, filter, multiple lists, built-in Indices + F&O lists, stale prices dimmed when not live) with a resizable details panel below; Object tree tab. Drawings are per symbol, shared across timeframes |
| 3 Indicators | ✅ built 2026-12-06, tested | 23 indicators (SMA, EMA, WMA, VWAP + bands, Supertrend, Ichimoku with future cloud, Parabolic SAR, ADX/DMI, RSI + MA, MACD (4-colour histogram), Stochastic, CCI, ROC, Williams %R, Bollinger, ATR, Keltner, Donchian, OBV, Volume Oscillator, MFI, Accum/Dist, CMF) in `static/js/ind/`. Maths in `calc.js` follows the platform conventions (EMA/RMA seeded with SMA, population stdev, reference PSAR/Supertrend logic) and is checked against an independent pandas version on real RELIANCE bars (`tests/test_indicators.py`, 42 plots identical to 1e-7). Indicators dialog (`/` or top-bar button): search, categories, multiple instances, templates (kind `indtemplate`). Legend row per indicator with live values at the crosshair, hide / settings / remove / more (move to price chart / pane above / below / new pane, duplicate, save as default). Settings dialog: Inputs + Style (colours, width, line style, levels, fills), live preview, Cancel restores. Overlays on the price pane, oscillators in their own panes; level bands and band fills drawn by a primitive. Volume indicators show "no volume data" on indices instead of numbers. Updates on live ticks (throttled to 4/s). Saved with the chart state and restored on reload |
| 4 Volume analysis | ✅ built 2026-12-06, tested | **Volume** is now an indicator (green/red by close vs open, own scale at the bottom of the price pane, optional MA, settings, can move to its own pane; added once by default). **Volume profiles** in `static/js/vp/`: Visible Range (VRVP), Session / Periodic (SVP: session, week, month) with developing POC/VAH/VAL lines, and a **Fixed Range** drawing tool (Forecasting & measurement group). POC, VAH, VAL, value-area %, rows by count or ticks per row, up/down or total volume, colours, opacity, width, left/right placement. Value area: start at the POC, add the bigger neighbouring row (both on a tie) until the % is reached. **All profiles are estimates** (each candle's volume spread over its high–low range; no broker gives trade-by-trade data) and say so in the legend / tool label; SVP can use live-tick volume-at-price for today only when the terminal has watched the symbol since the open (else falls back to candles and says why). Tests: `tests/test_volume_profile.py` (hand-worked case + every session of real RELIANCE data vs an independent Python version; total volume preserved) |
| 5 Multi-chart layouts | ✅ built 2026-12-06, tested | Top-bar layout button (`static/js/ui/layout.js`): 13 layouts — 1, 2 side by side / stacked, 3 (side by side, stacked, big left, big top), 4 (2×2, side by side, big left + 3), 6 (3×2, 2×3), 8 (4×2). Each chart keeps its own symbol, interval, chart type, indicators and drawings layer; click a chart to make it active (blue border) — toolbars, indicators, watchlist clicks and typing act on it. Dividers drag to resize (double-click evens them). **Sync** toggles: symbol, interval, crosshair (other charts show the bar that contains that time — 5m → 15m bucket → daily bar — or clear when they have no bar there; never a made-up price), date range (scroll/zoom, loads older data as needed). Drawings are shared by every chart showing the same symbol. **Maximize / restore** a chart (hover button or Alt+Enter). **Saved layouts** (store kind `workspace`, `type: 'layout'`): name, save, load, delete. **Spot · Future · ATM CE · ATM PE** builds a 2×2 for the active chart's underlying: nearest live future + nearest expiry, ATM strike from the spot chart's last price (says which price and expiry it used). The whole layout (shape, divider sizes, sync, every chart + indicators) is restored on reload; old single-chart state still loads. Visual check page: `static/tests/p5_visual.html?mode=menu|cross` |
| 6 Watchlists + NSE F&O | ✅ built 2026-12-06, tested (prices only with a fake Kite — no token on the PC) | **F&O manager** `fno.py`: universe = every NSE equity with stock futures in Kite's NFO list (218 today; rebuilt daily, nothing hard-coded); each day's list kept on disk → additions/removals vs the previous list (ⓘ menu); sectors from NSE's official Nifty 500 constituents CSV (weekly, cached; 217/218 matched, the rest say "Other (not in Nifty 500)"). **Board** `/api/fno/board`: one Kite REST `quote` call for all equities + nearest futures (≤500 instruments, ≤ once per 3 s, does **not** use the tick-bus token budget) → LTP, chg, chg%, O/H/L, prev close, volume, OI; **OI change** = OI now − the future's OI at the previous session's close (Kite daily candles with oi, fetched once a day in the background ≈ 80 s, cached) — shown as unknown until loaded. **Chain** `/api/chainq/{root}/{expiry}`: Kite quotes for every CE/PE of an expiry + spot + future. Without a token everything still lists (contracts, expiries, lots) and prices say why they are missing. **F&O sidebar tab** (`ui/fno.js`): All / ★ Favourites (own store `prefs/fnofav`, independent of watchlists; a favourite that leaves F&O stays, marked "not in F&O now", charts and drawings untouched), search, sector filter, 8 sorts (A–Z, % gainers/losers, ₹ change, volume, OI, OI change, OI change %; missing values last), prefs saved. Click a stock → equity on the active chart + drawer: O/H/L/prev/vol/OI, underlying, current/next/far futures with expiry + lot, option expiries → option chain; ⧉ opens any contract in a new chart panel (layout grows up to 8). **Option chain** (`ui/chain.js`, also top-bar button): all expiries (W/M), ±10/20/40/all strikes around ATM, OI bars, ITM shading, ATM from spot → future → chart price (labelled); click = chart it, Ctrl-click = new panel; refreshes every 5 s. Sidebar is now resizable (drag its left edge). Tests: `tests/test_fno.py` (8). Visual check: `static/tests/p6_visual.html?mode=panel|chain[&fixture=1]` (fixture = made-up numbers with a red TEST banner, test page only). **Not provided:** IV / Greeks (Kite gives none; would have to be computed — candidate for Phase 8) |
| 7 Customisation, workspaces, alerts | ✅ built 2026-12-06, tested (alert triggers tested with test inputs — no live feed / Kite token on the PC) | **Chart settings** (`ui/chartsettings.js`, ⚙ on the top bar): Symbol (candle body/border/wick on-off + colours, last-price label/line), Status line (OHLC, change, volume, indicator values), Scales (top/bottom margins, bar spacing, right margin), Canvas (solid/gradient background, grid lines + colour/style, crosshair colour/style/magnet, text colour, font size, borders, watermark, dark/light theme), Trading (session-break lines; NSE/BSE have no extended hours — said so). Live preview, Cancel restores, Reset, named appearance templates. Saved per user. **Workspaces** (top-bar Workspace menu, Ctrl+S): several named workspaces (layout, charts, symbols, timeframes, indicators + settings, drawings via symbol, appearance, side tab, panel sizes, sync, watchlist, F&O prefs); switch / save / save as / rename / new / delete; the current one autosaves. **Alerts** (`alerts.py` engine on the server, `ui/alerts.js`): conditions = price / bar volume / day volume / any line of the chart's indicators, vs a number, price or another line on the same scale; crossing, crossing up/down, greater/less than (Pine crossover rules); only once / once per bar / once per minute; expiry, name, message, sound + desktop notification. Price and day-volume alerts are checked on **every live tick** (the engine holds its own tick-bus subscriptions); indicator and bar-volume alerts at **each bar close** from Kite history, with indicator values computed by the charts' own JS (`indworker.mjs` in Node, 1,500-bar window like a chart). Runs with no browser open; triggers go to the alert log and to that user's open tabs. Without the tick feed / Kite token an alert shows *Waiting* with the reason — never simulated. Top-bar Alert button + Alt+A, Alerts side tab (list with status, stop/restart, edit, delete; Log with clear), dashed Alert lines on charts. Tests: `tests/test_alerts.py` (10). Visual: `static/tests/p7_visual.html?mode=panel|dialog`. **Offline daily history**: without Kite, D/W/M charts of every NSE stock and ETF come from `Bhavcopy/_ohlcv` (2005→, split/bonus-adjusted via `backtesting/engine/bhav_fix`), labelled *Offline daily (bhavcopy)*; intraday without Kite says so instead of a blank chart |
| 8 Optimisation and testing | ✅ built 2026-12-06, tested | **Data checks** (`integrity.py`): every history answer (Kite and local) is cleaned — bad/non-positive prices dropped, duplicate times merged, intraday bars outside the exchange session dropped (e.g. 1,138 NIFTY 15:30 minutes in the Breeze archive), high/low widened to contain open/close (3 such candles in 7 M archive bars), negative volume → 0, future bars dropped; counts shown in the chart's source note. Live ticks follow the same session rule (pre-open / after-close ticks make no intraday candle); browser MCX close aligned to the server (23:55). **Performance**: 8-chart layout + repeated layout switches — heap returns to ~12 MB (no leak), stream listeners released; 10 indicators on 1,500 bars recompute in ~6 ms (throttled to 4/s); indicator work paused while the browser tab is hidden. **Responsive**: icon-only top bar < 1180 px (scrolls instead of overlapping), sidebar becomes an overlay and starts collapsed < 900 px, slimmer drawing bar / scrollable bottom bar on phones; checked at 1024, 768 and 390 px (`static/tests/frame.html?w=&h=`). **Refinements**: indicator lines coloured like the background are drawn in the theme text colour (display only); clearer message for expired contracts / delisted symbols. **Edge cases checked**: invalid symbol / timeframe, expired contract, server down + reconnect, no Kite token, no tick feed, per-user isolation of documents and alerts. Tests: `tests/test_integrity.py` (4) — 38 Python tests in all. **Not possible here**: live-feed behaviour (duplicate-candle check on real ticks, alert triggers on real data) needs a trading day with the tick bus / Kite token — on the VPS |

### Acceptance checklist (spec §17)
| # | Check | Status |
|---|-------|--------|
| 1–4, 6 | Instruments load, candles match source, timeframe switch, history + lazy loading, zoom/scroll | ✅ (Phases 1, 8; offline sources here) |
| 5 | Live candles without duplicates | ✅ logic + session rule; real-tick run pending (VPS, trading day) |
| 7–10 | Drawings create/edit/move/delete, anchored, persist, undo/redo | ✅ Phase 2 |
| 11–14 | Indicators vs an independent pandas version; several at once; VP / POC / VAH / VAL | ✅ Phases 3–4 (`test_indicators`, `test_volume_profile`) |
| 15–18 | 13 layouts, sync, per-chart settings, multi-chart performance | ✅ Phases 5, 8 |
| 19–25 | Watchlists persist, F&O universe, favourites, sort/filter, contracts, expiry/lot, chain | ✅ Phase 6 (quotes with a fake Kite — no token on the PC) |
| 26–28 | Workspaces restore, settings persist, user isolation | ✅ Phases 7, 8 |
| edge | missing data, ws disconnect, invalid symbol, expired contract, API failure | ✅ Phase 8 |

Run locally: `.venv\Scripts\python.exe -m charts_terminal.server` → http://127.0.0.1:47710

Tests: `charts_terminal/tests/` (Python: aggregation, instruments, history chunking, VP maths,
store isolation) and `static/tests/` (JS maths: indicators vs reference values, VP, tf buckets).
