# Charts Terminal — VPS deploy plan (drafted 2026-12-06)

## STATUS — deployed Sun 06-Dec-2026 17:32 IST
- A1–A4 done on the PC: `access.py` (login lock, identity = verified e-mail), Kite pacing (history 1/s,
  quotes 1.1 s apart, 5 s snapshots), "Saved Kite data" weekend fallback, `run_charts_terminal.bat`,
  `install_vps.ps1`. 44/44 tests on the PC; 20/20 (access, offline cache, alerts, integrity) on the VPS.
- B5–B8 done: code + Bhavcopy `_ohlcv` (3,599 files) + bhav.py/bhav_fix.py copied; task `ChartsTerminal`
  running; tunnel `charts.trading.contact → 127.0.0.1:47710` (backup `config.yml.bak_20261206_173235`);
  DNS CNAME added; cloudflared restarted — mcx/nse/dash answered 302 (Access login) afterwards.
- https://charts.trading.contact now answers **403 "no Cloudflare Access token"** (the terminal's own lock).
- **B9 done 06-Dec ~17:55 IST:** charts.trading.contact added to Access app "MCX Desk" (policy owner + brother);
  the address now redirects to the Access login. (Earlier note:) add `charts.trading.contact` to the Access application that covers
  mcx/nse (same app ⇒ same AUD, nothing else to change). A NEW Access app would need its AUD added as
  `CHARTS_ACCESS_AUD` in `deployment\.env`, then restart task `ChartsTerminal`.
- Note: `cloudflared tunnel ingress validate --config X` is the wrong flag order (prints usage, exit 0);
  correct is `cloudflared tunnel --config X ingress validate`. The MCX install script has the same bug.


## What the VPS has today (read-only check, Sun 06-Dec 16:13 IST)
| Item | State |
|---|---|
| Node.js (indicator alerts) | ✅ v24.21.0 |
| Port 127.0.0.1:47710 | ✅ free |
| Kite token | ✅ written each trading morning (last: 2026-12-04, Fri) |
| Tick bus (TickBus task, :47670) | ✅ installed; not running on weekends (normal) |
| 5-min archive (182 stocks), NIFTY 1-min | ✅ present |
| Bhavcopy `_ohlcv` + `backtesting/engine/bhav_fix.py` (offline daily) | ❌ missing — copy (379 MB) |
| Tunnel `config.yml` | dash, jarvis, mcx, nse, btc → add `charts.trading.contact` |
| Python packages | not confirmed (my check script had a bug) — dashboard already runs FastAPI/uvicorn, re-check in pre-flight |
| Disk C: | 42 GB free |

## A. Prepare on the PC (code only, tested here, nothing deployed)
1. **Login lock** — reuse the MCX desk's Cloudflare Access check (signed token verified, fails closed).
   User identity = the verified e-mail, not a header a caller could fake.
2. **Share Kite politely** — the API key is shared with live engines: history ≤ 1 request/s
   (now 3/s), F&O board quote ≤ every 5 s while the tab is open. The terminal must never cause a
   rate-limit error for a live engine.
3. **Weekends on the VPS** — when Kite is down, serve the terminal's own Kite cache first
   (everything opened during the week then also works on Saturday/Sunday), then the archives.
4. Launcher `run_charts_terminal.bat` (same crash back-off as the MCX desk) + task definition
   `ChartsTerminal` (at boot + every 5 min, SYSTEM, one instance).

## B. Deploy (outside market hours; 1 upload + 1 script, no `git pull`)
5. Copy `charts_terminal/` (without `data/`), `Bhavcopy/_ohlcv`, `backtesting/engine/bhav.py` + `bhav_fix.py`.
6. Pre-flight: Python packages present (install only with the owner's OK), port free.
7. Register + start `ChartsTerminal`; check `http://127.0.0.1:47710/api/status` on the VPS.
8. Tunnel: back up `config.yml`, add `charts.trading.contact → http://127.0.0.1:47710`, validate,
   DNS route, restart `CloudflaredTunnel` (dash/mcx/nse/btc pages blink for a few seconds — Sunday).
9. **Owner:** add `charts.trading.contact` to the Cloudflare Access app that covers mcx/nse.
   Until then the terminal refuses outside visitors (fail closed).

## C. First trading day
10. 09:15 IST Monday: live candles, F&O board, option-chain prices, a test price alert on a real tick.
11. Watch: tick-bus token budget (terminal cap 800/day), Kite errors in other engines' logs, memory.

## Rollback
Stop task `ChartsTerminal`, restore `config.yml` backup, restart `CloudflaredTunnel`. No other
service is touched; the terminal only reads Kite and the tick bus (never places orders).
