"""tools/data_archive/test_archive.py — the VPS data archive never deletes a day unless BOTH checks passed:
CHECK 1 (VPS: Drive copy, same size + time), CHECK 2 (PC: same MD5 read back from the cloud), and CHECK 3
(re-check right before deleting). Uses temp folders for C:\\trading, the VPS's Drive view and the PC's Drive."""
import datetime as dt
import gzip
import importlib.util
import json
import os
import shutil
import time
from pathlib import Path

HERE = Path(__file__).parent


def _load(name):
    spec = importlib.util.spec_from_file_location(name, HERE / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


A = _load("archive")
V = _load("verify_cloud")
HIST = A.AREA_DIR["cepe_history"]
QUOTES = A.AREA_DIR["cepe_quotes"]


def _setup(tmp, monkeypatch, keep=30):
    root, drive, pc = tmp / "trading", tmp / "vps_drive", tmp / "pc_drive"
    for p in (root, drive, pc):
        p.mkdir()
    monkeypatch.setattr(A, "ROOT", root)
    monkeypatch.setattr(A, "DRIVE", drive)
    monkeypatch.setattr(A, "STATE", root / "ops" / "archive")
    monkeypatch.setattr(A, "KEEP_DAYS", keep)
    monkeypatch.setattr(V, "DRIVE", pc)
    return root, drive, pc


def _day(n):
    return (A.today_ist() - dt.timedelta(days=n)).isoformat()


def _mk(root, area_dir, day, files):
    d = root / area_dir / day
    d.mkdir(parents=True, exist_ok=True)
    old = time.time() - 3 * 86400
    for name, data in files.items():
        p = d / name
        p.write_bytes(data)
        os.utime(p, (old, old))
    return d


def _backup(root, drive):
    """What vps_backup.ps1 does: copy-only, keeps times (robocopy /COPY:DAT)."""
    for f in root.rglob("*"):
        if f.is_file() and "ops" not in f.relative_to(root).parts and not f.name.endswith(A.SKIP_SUFFIX):
            t = drive / f.relative_to(root)
            t.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, t)


def _pc_check(root, pc_drive, drive):
    """The cloud = the VPS's Drive copy; the PC sees it through its own Drive."""
    if pc_drive.exists():
        shutil.rmtree(pc_drive)
    shutil.copytree(drive, pc_drive)
    return V.main(A.STATE / "pending", A.STATE / "verified")


def test_compress_keeps_every_byte_and_skips_today(tmp_path, monkeypatch):
    root, drive, pc = _setup(tmp_path, monkeypatch)
    rows = b"".join(json.dumps({"t": i, "mtm": i * 2}).encode() + b"\n" for i in range(5000))
    d = _mk(root, HIST, _day(1), {"NIFTY.jsonl": rows, "NIFTY.stats.json": b"{}"})
    t = _mk(root, HIST, _day(0), {"NIFTY.jsonl": rows})
    assert A.compress({"name": "cepe_history", "dir": HIST, "compress": True}, dry=False) == 1
    assert not (d / "NIFTY.jsonl").exists()
    assert gzip.decompress((d / "NIFTY.jsonl.gz").read_bytes()) == rows
    assert (d / "NIFTY.stats.json").exists()
    assert (t / "NIFTY.jsonl").exists() and not (t / "NIFTY.jsonl.gz").exists()   # today untouched


def test_full_cycle_deletes_only_after_both_checks(tmp_path, monkeypatch):
    root, drive, pc = _setup(tmp_path, monkeypatch)
    old, recent = _day(40), _day(5)
    _mk(root, QUOTES, old, {"NIFTY.qrec": b"x" * 5000, "SENSEX.qrec": b"y" * 3000})
    _mk(root, QUOTES, recent, {"NIFTY.qrec": b"z" * 100})
    _backup(root, drive)

    A.main_args = None
    s = A.stage(A.AREAS[1], dry=False)
    assert s == 1                                                    # only the 40-day-old day
    assert A.prune(dry=False) == 0                                   # no PC check yet -> nothing deleted
    assert (root / QUOTES / old / "NIFTY.qrec").exists()

    assert _pc_check(root, pc, drive) == 1
    assert A.prune(dry=False) == 1
    assert not (root / QUOTES / old).exists()
    assert (root / QUOTES / recent / "NIFTY.qrec").exists()
    assert (drive / QUOTES / old / "NIFTY.qrec").read_bytes() == b"x" * 5000      # Drive keeps it
    assert (A.STATE / "done" / f"cepe_quotes__{old}.json").exists()
    assert old in (A.STATE / "deleted.log").read_text(encoding="utf-8")


def test_check1_refuses_a_day_missing_or_different_on_drive(tmp_path, monkeypatch):
    root, drive, pc = _setup(tmp_path, monkeypatch)
    a, b = _day(50), _day(45)
    _mk(root, QUOTES, a, {"NIFTY.qrec": b"x" * 100})
    _mk(root, QUOTES, b, {"NIFTY.qrec": b"y" * 100})
    _backup(root, drive)
    (drive / QUOTES / a / "NIFTY.qrec").unlink()                     # never reached Drive
    (drive / QUOTES / b / "NIFTY.qrec").write_bytes(b"y" * 99)       # half-uploaded
    assert A.stage(A.AREAS[1], dry=False) == 0
    assert not list((A.STATE / "pending").glob("*.json")) if (A.STATE / "pending").exists() else True


def test_check2_refuses_when_the_cloud_copy_differs(tmp_path, monkeypatch):
    root, drive, pc = _setup(tmp_path, monkeypatch)
    old = _day(40)
    _mk(root, QUOTES, old, {"NIFTY.qrec": b"x" * 1000})
    _backup(root, drive)
    assert A.stage(A.AREAS[1], dry=False) == 1
    shutil.copytree(drive, pc, dirs_exist_ok=True)
    (pc / QUOTES / old / "NIFTY.qrec").write_bytes(b"X" + b"x" * 999)   # same size, different bytes
    assert V.main(A.STATE / "pending", A.STATE / "verified") == 0
    assert A.prune(dry=False) == 0
    assert (root / QUOTES / old / "NIFTY.qrec").exists()


def test_check3_refuses_when_drive_copy_vanished_or_local_changed(tmp_path, monkeypatch):
    root, drive, pc = _setup(tmp_path, monkeypatch)
    a, b = _day(40), _day(41)
    _mk(root, QUOTES, a, {"NIFTY.qrec": b"x" * 1000})
    _mk(root, QUOTES, b, {"NIFTY.qrec": b"y" * 1000})
    _backup(root, drive)
    assert A.stage(A.AREAS[1], dry=False) == 2
    assert _pc_check(root, pc, drive) == 2
    (drive / QUOTES / a / "NIFTY.qrec").unlink()                     # Drive copy gone after the PC check
    p = root / QUOTES / b / "NIFTY.qrec"
    p.write_bytes(b"Y" * 1000)                                        # VPS file changed after staging
    assert A.prune(dry=False) == 0
    assert (root / QUOTES / a / "NIFTY.qrec").exists() and p.exists()
    assert not (A.STATE / "pending" / f"cepe_quotes__{b}.json").exists()     # will be re-staged fresh


def test_forged_or_partial_verified_file_deletes_nothing(tmp_path, monkeypatch):
    root, drive, pc = _setup(tmp_path, monkeypatch)
    old = _day(40)
    _mk(root, QUOTES, old, {"A.qrec": b"a" * 100, "B.qrec": b"b" * 100})
    _backup(root, drive)
    A.stage(A.AREAS[1], dry=False)
    key = f"cepe_quotes__{old}"
    pend = json.loads((A.STATE / "pending" / f"{key}.json").read_text(encoding="utf-8"))
    (A.STATE / "verified").mkdir(parents=True, exist_ok=True)
    partial = dict(pend, cloud_ok=True, files=pend["files"][:1])     # only one of the two files checked
    (A.STATE / "verified" / f"{key}.json").write_text(json.dumps(partial), encoding="utf-8")
    assert A.prune(dry=False) == 0
    no_flag = dict(pend)                                             # files match but cloud_ok missing
    (A.STATE / "verified" / f"{key}.json").write_text(json.dumps(no_flag), encoding="utf-8")
    assert A.prune(dry=False) == 0
    assert (root / QUOTES / old / "A.qrec").exists() and (root / QUOTES / old / "B.qrec").exists()


def test_unlisted_files_are_never_deleted(tmp_path, monkeypatch):
    root, drive, pc = _setup(tmp_path, monkeypatch)
    old = _day(40)
    d = _mk(root, QUOTES, old, {"NIFTY.qrec": b"x" * 100})
    _backup(root, drive)
    A.stage(A.AREAS[1], dry=False)
    _pc_check(root, pc, drive)
    (d / "late.qrec").write_bytes(b"new")                            # appeared after staging
    assert A.prune(dry=False) == 1
    assert (d / "late.qrec").exists() and not (d / "NIFTY.qrec").exists()


def test_drive_not_running_means_nothing_staged_or_deleted(tmp_path, monkeypatch):
    root, drive, pc = _setup(tmp_path, monkeypatch)
    old = _day(40)
    _mk(root, QUOTES, old, {"NIFTY.qrec": b"x" * 100})
    monkeypatch.setattr(A, "DRIVE", tmp_path / "no_drive")
    monkeypatch.setattr("sys.argv", ["archive.py"])
    A.main()
    assert (root / QUOTES / old / "NIFTY.qrec").exists()
    st = json.loads((A.STATE / "status.json").read_text(encoding="utf-8"))
    assert st["staged"] == 0 and st["pruned"] == 0


def test_dry_run_changes_nothing(tmp_path, monkeypatch):
    root, drive, pc = _setup(tmp_path, monkeypatch)
    old = _day(40)
    _mk(root, HIST, _day(2), {"N.jsonl": b'{"t":1}\n'})
    _mk(root, QUOTES, old, {"NIFTY.qrec": b"x" * 100})
    _backup(root, drive)
    monkeypatch.setattr("sys.argv", ["archive.py", "--dry-run"])
    A.main()
    assert (root / HIST / _day(2) / "N.jsonl").exists()
    assert not list((A.STATE / "pending").glob("*.json"))
