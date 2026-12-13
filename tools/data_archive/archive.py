"""
tools/data_archive/archive.py — keep the VPS disk from filling, WITHOUT losing a single byte (owner 13-Dec-2026).

Runs on the VPS every night (task DataArchive, 02:30 IST, outside every market). Three jobs:

1. COMPRESS  finished days of the CE/PE engine's 0.5 s MTM history (data/history/{date}/*.jsonl -> .jsonl.gz,
             ~15x smaller). The gzip is decompressed again and its MD5 compared with the original before the
             original is removed. Today's files are never touched. The engine / journal read .gz transparently.

2. STAGE     day folders older than KEEP_DAYS in the AREAS below. CHECK 1 (VPS): every file's copy in the Google
             Drive backup (G:\\My Drive\\VPS Backup\\Live\\trading\\...) must exist with the same size and time.
             Only then is a manifest written: archive\\pending\\{area}__{date}.json with each file's size + MD5.

3. PRUNE     a day is deleted from the VPS only when the HOME PC has written archive\\verified\\{area}__{date}.json
             = CHECK 2: the PC read every file back from Google's cloud (its own Drive, D:) and got the same
             MD5. Right before deleting, CHECK 3 re-reads the local files (same MD5) and re-checks the Drive copy
             (same size). Any mismatch -> nothing deleted, logged. Only files listed in the manifest are removed.
             Manifests are kept forever in archive\\done\\ (a record of what lives only on Drive).

The Drive backup is copy-only (vps_backup.ps1 never deletes from Drive), so a pruned day stays on Drive.
The small per-day book files (data/books: settings, events, trades, orders) are never pruned.

    python tools/data_archive/archive.py            # all three jobs
    python tools/data_archive/archive.py --dry-run  # say what would happen, change nothing
"""
import argparse
import datetime as dt
import gzip
import hashlib
import json
import os
import shutil
import sys
import time
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

ROOT = Path(os.getenv("ARCHIVE_ROOT") or r"C:\trading")                                  # what the backup copies
DRIVE = Path(os.getenv("ARCHIVE_DRIVE") or r"G:\My Drive\VPS Backup\Live\trading")      # its copy on Drive
STATE = Path(os.getenv("ARCHIVE_STATE") or (ROOT / "ops" / "archive"))
KEEP_DAYS = int(os.getenv("ARCHIVE_KEEP_DAYS") or 30)       # days kept on the VPS disk (all days stay on Drive)
MIN_IDLE_S = 3600                                           # a file must be untouched this long to be compressed
SKIP_SUFFIX = (".tmp", ".lock", ".pyc")                     # the backup skips these, so they are never checked

AREAS = [  # folders with one sub-folder per day (YYYY-MM-DD)
    {"name": "cepe_history", "dir": r"fyers_data_pipeline\live_trading_options\cepe_imbalance\data\history",
     "compress": True},
    {"name": "cepe_quotes", "dir": r"fyers_data_pipeline\live_trading_options\cepe_imbalance\data\quotes"},
    {"name": "ticks", "dir": r"fyers_data_pipeline\data\ticks"},
    {"name": "ticks_btc", "dir": r"fyers_data_pipeline\data\ticks_btc"},
]

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


def today_ist() -> dt.date:
    return dt.datetime.now(IST).date()


def log(msg: str):
    line = f"{dt.datetime.now(IST):%Y-%m-%d %H:%M:%S} {msg}"
    print(line)
    try:
        STATE.mkdir(parents=True, exist_ok=True)
        with open(STATE / "archive.log", "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def md5(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def day_of(p: Path):
    try:
        return dt.date.fromisoformat(p.name)
    except ValueError:
        return None


def day_dirs(area: dict):
    base = ROOT / area["dir"]
    if not base.is_dir():
        return []
    return sorted((d for d in base.iterdir() if d.is_dir() and day_of(d)), key=lambda d: d.name)


def files_of(day: Path):
    return sorted(f for f in day.rglob("*") if f.is_file() and not f.name.endswith(SKIP_SUFFIX))


def write_json(path: Path, doc):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".part")
    tmp.write_text(json.dumps(doc, indent=1), encoding="utf-8")
    os.replace(tmp, path)


# ── 1. compress finished history days ───────────────────────────────────────────────────────────────────────
def compress(area: dict, dry: bool) -> int:
    n, today, now = 0, today_ist(), time.time()
    for day in day_dirs(area):
        if day_of(day) >= today:
            continue
        for f in sorted(day.glob("*.jsonl")):
            if now - f.stat().st_mtime < MIN_IDLE_S:
                continue
            gz = f.with_name(f.name + ".gz")
            if dry:
                log(f"[dry] would compress {f}")
                n += 1
                continue
            try:
                want = md5(f)
                tmp = gz.with_name(gz.name + ".tmp")
                with open(f, "rb") as src, gzip.open(tmp, "wb", compresslevel=6) as dst:
                    shutil.copyfileobj(src, dst, 1 << 20)
                h = hashlib.md5()
                with gzip.open(tmp, "rb") as back:
                    for chunk in iter(lambda: back.read(1 << 20), b""):
                        h.update(chunk)
                if h.hexdigest() != want:
                    tmp.unlink(missing_ok=True)
                    log(f"COMPRESS MISMATCH {f} - original kept")
                    continue
                st = f.stat()
                os.replace(tmp, gz)
                os.utime(gz, (st.st_atime, st.st_mtime))
                f.unlink()
                n += 1
            except OSError as e:                     # e.g. the engine has the file open: try again tomorrow
                log(f"compress {f}: {e}")
    if n:
        log(f"{area['name']}: {'would compress' if dry else 'compressed'} {n} history files")
    return n


# ── 2. stage old days (CHECK 1: the Drive copy exists, same size + time) ────────────────────────────────────
def drive_twin(f: Path) -> Path:
    return DRIVE / f.relative_to(ROOT)


def check1(f: Path):
    """None if the Drive copy matches, else why not."""
    d = drive_twin(f)
    try:
        ds, ls = d.stat(), f.stat()
    except FileNotFoundError:
        return "not on Drive"
    except OSError as e:
        return f"Drive copy unreadable: {e}"
    if ds.st_size != ls.st_size:
        return f"size differs (VPS {ls.st_size}, Drive {ds.st_size})"
    if abs(ds.st_mtime - ls.st_mtime) > 2:
        return "time differs (Drive copy older)"
    return None


def stage(area: dict, dry: bool) -> int:
    n, cutoff = 0, today_ist() - dt.timedelta(days=KEEP_DAYS)
    for day in day_dirs(area):
        if day_of(day) > cutoff:
            continue
        key = f"{area['name']}__{day.name}"
        if (STATE / "pending" / f"{key}.json").exists():
            continue
        files = files_of(day)
        if not files:
            continue
        bad = [(f, why) for f in files if (why := check1(f))]
        if bad:
            log(f"{key}: NOT staged - {len(bad)} file(s) not safely on Drive, e.g. {bad[0][0].name}: {bad[0][1]}")
            continue
        if dry:
            log(f"[dry] would stage {key} ({len(files)} files)")
            n += 1
            continue
        doc = {"area": area["name"], "date": day.name, "staged_at": dt.datetime.now(IST).isoformat(),
               "files": [{"rel": str(f.relative_to(ROOT)), "size": f.stat().st_size, "md5": md5(f)} for f in files]}
        write_json(STATE / "pending" / f"{key}.json", doc)
        log(f"{key}: staged {len(files)} files, {sum(x['size'] for x in doc['files']) / 1e6:.0f} MB - waiting for the PC's cloud check")
        n += 1
    return n


# ── 3. prune days the PC verified (CHECK 2) after re-checking everything (CHECK 3) ──────────────────────────
def prune(dry: bool) -> int:
    n = 0
    for vf in sorted((STATE / "verified").glob("*.json")) if (STATE / "verified").is_dir() else []:
        key = vf.stem
        pf = STATE / "pending" / f"{key}.json"
        try:
            ver = json.loads(vf.read_text(encoding="utf-8"))
            pend = json.loads(pf.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            log(f"{key}: verified file without a readable manifest ({e}) - nothing deleted")
            continue
        want = {(x["rel"], x["size"], x["md5"]) for x in pend["files"]}
        got = {(x["rel"], x["size"], x["md5"]) for x in ver.get("files", [])}
        if not want or want != got or ver.get("cloud_ok") is not True:
            log(f"{key}: PC check does not match the manifest - nothing deleted")
            continue
        problems = []
        for rel, size, h in sorted(want):
            f = ROOT / rel
            if not f.exists():
                problems.append(f"{rel}: already gone from the VPS")
                continue
            if f.stat().st_size != size or md5(f) != h:
                problems.append(f"{rel}: changed on the VPS since staging")
                continue
            why = check1(f)
            if why:
                problems.append(f"{rel}: {why}")
        if problems:
            log(f"{key}: CHECK 3 failed - nothing deleted ({len(problems)}: {problems[0]})")
            if any("changed on the VPS" in p for p in problems):
                pf.unlink(missing_ok=True)           # re-stage from scratch next night
                vf.unlink(missing_ok=True)
            continue
        if dry:
            log(f"[dry] would delete {key} ({len(want)} files) from the VPS")
            n += 1
            continue
        freed = 0
        for rel, size, _ in sorted(want):
            try:
                (ROOT / rel).unlink()
                freed += size
            except OSError as e:
                log(f"{key}: could not delete {rel}: {e}")
        day = ROOT / AREA_DIR[pend["area"]] / pend["date"]
        for d in sorted((p for p in day.rglob("*") if p.is_dir()), key=lambda p: -len(p.parts)) + [day]:
            try:
                d.rmdir()                            # only empty folders; anything not in the manifest stays
            except OSError:
                pass
        done = STATE / "done"
        done.mkdir(parents=True, exist_ok=True)
        os.replace(pf, done / pf.name)
        os.replace(vf, done / f"{key}.verified.json")
        with open(STATE / "deleted.log", "a", encoding="utf-8") as fh:
            fh.write(f"{dt.datetime.now(IST):%Y-%m-%d %H:%M:%S} {key} {len(want)} files {freed / 1e6:.0f} MB "
                     f"removed from VPS - copy on Drive: {DRIVE / AREA_DIR[pend['area']] / pend['date']}\n")
        log(f"{key}: deleted from the VPS after 3 checks, {freed / 1e6:.0f} MB freed")
        n += 1
    return n


AREA_DIR = {a["name"]: a["dir"] for a in AREAS}


def status(summary: dict):
    pend = sorted((STATE / "pending").glob("*.json")) if (STATE / "pending").is_dir() else []
    oldest = None
    for p in pend:
        try:
            t = dt.datetime.fromisoformat(json.loads(p.read_text(encoding="utf-8"))["staged_at"])
            oldest = t if oldest is None or t < oldest else oldest
        except (OSError, ValueError, KeyError):
            pass
    du = shutil.disk_usage(ROOT)
    doc = {"last_run": dt.datetime.now(IST).isoformat(), "keep_days": KEEP_DAYS, "waiting_for_pc": len(pend),
           "oldest_waiting": oldest.isoformat() if oldest else None, "disk_free_gb": round(du.free / 2**30, 1),
           **summary}
    write_json(STATE / "status.json", doc)
    return doc


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    s = {"compressed": 0, "staged": 0, "pruned": 0}
    for sub in ("pending", "verified", "done"):
        (STATE / sub).mkdir(parents=True, exist_ok=True)       # the PC uploads into verified/
    for area in AREAS:
        if area.get("compress"):
            s["compressed"] += compress(area, a.dry_run)
    if not DRIVE.is_dir():
        log(f"Google Drive folder {DRIVE} not found (Drive not running?) - nothing staged or deleted")
    else:
        for area in AREAS:
            s["staged"] += stage(area, a.dry_run)
        s["pruned"] = prune(a.dry_run)
    st = status(s) if not a.dry_run else s
    log(f"done: {s} disk free {shutil.disk_usage(ROOT).free / 2**30:.1f} GB")
    return st


if __name__ == "__main__":
    main()
