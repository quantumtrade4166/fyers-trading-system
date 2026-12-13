"""
tools/data_archive/verify_cloud.py — CHECK 2 of the VPS data archive, run on the HOME PC (owner 13-Dec-2026).

The VPS stages a day for deletion only after its own check (CHECK 1). This script is the independent second
check: for every staged day it reads each file back from Google's cloud through the PC's own Google Drive
(D:\\My Drive\\VPS Backup\\Live\\trading\\...) and compares size + MD5 with what the VPS recorded. Only when
every file matches does it write a verified manifest; the VPS deletes nothing without it.

    python verify_cloud.py <pending_dir> <verified_dir>      (run by verify_cloud.ps1, which does the scp)
"""
import datetime as dt
import hashlib
import json
import os
import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

DRIVE = Path(os.getenv("ARCHIVE_PC_DRIVE") or r"D:\My Drive\VPS Backup\Live\trading")


def md5(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify(manifest: dict):
    """(True, files) when every file on the cloud matches, else (False, reason)."""
    files = manifest.get("files") or []
    if not files:
        return False, "empty manifest"
    out = []
    for x in files:
        p = DRIVE / x["rel"]
        try:
            size = p.stat().st_size
        except OSError:
            return False, f"{x['rel']}: not found on Google Drive"
        if size != x["size"]:
            return False, f"{x['rel']}: size {size} on Drive, {x['size']} on VPS"
        h = md5(p)
        if h != x["md5"]:
            return False, f"{x['rel']}: MD5 differs (Drive {h}, VPS {x['md5']})"
        out.append({"rel": x["rel"], "size": size, "md5": h})
    return True, out


def main(pending: Path, verified: Path) -> int:
    verified.mkdir(parents=True, exist_ok=True)
    if not DRIVE.is_dir():
        print(f"Google Drive folder {DRIVE} not found - nothing verified")
        return 0
    n = 0
    for mf in sorted(pending.glob("*.json")):
        out = verified / mf.name
        try:
            doc = json.loads(mf.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            print(f"{mf.name}: unreadable ({e})")
            continue
        if out.exists():                         # already verified - unless the VPS re-staged different files
            try:
                old = json.loads(out.read_text(encoding="utf-8"))
                if {(x["rel"], x["size"], x["md5"]) for x in old["files"]} == \
                        {(x["rel"], x["size"], x["md5"]) for x in doc["files"]}:
                    continue
            except (OSError, ValueError, KeyError):
                pass
        ok, res = verify(doc)
        if not ok:
            print(f"{mf.stem}: NOT verified - {res}")
            continue
        rec = {"area": doc["area"], "date": doc["date"], "cloud_ok": True, "files": res,
               "verified_at": dt.datetime.now().astimezone().isoformat(), "verified_by": "home PC Google Drive"}
        tmp = out.with_suffix(".part")
        tmp.write_text(json.dumps(rec, indent=1), encoding="utf-8")
        os.replace(tmp, out)
        print(f"{mf.stem}: verified {len(res)} files on Google's cloud")
        n += 1
    return n


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
