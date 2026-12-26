"""After each monitor run: refresh the open-tender pages on the SenEye site and leave a sign of life.

  python daily_site.py --exit 0            (run_monitor.ps1 calls this; --exit is the monitor's exit code)

1. seneye/build_tender_pages.py -> <site>/data/tender_pages.json   (kept as it is when JONEPS does not answer)
2. <site>/data/heartbeat.csv: when the monitor last ran, and last ran well
3. commits and pushes those two files only

A GitHub job in the site repo (.github/workflows/monitor-alarm.yml) reads the heartbeat every day at 17:00 and
opens an issue when the last good run is more than 30 hours old. It runs at GitHub, so it also notices when
this PC is off. A problem in this script never changes the monitor's own result. It sends no e-mail.
"""
import argparse
import csv
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
AMMAN = timezone(timedelta(hours=3))
COLS = ["last_run", "last_good_run", "exit_code"]
FILES = ["data/tender_pages.json", "data/heartbeat.csv"]
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass


def beat(path, code, now):
    """one row; a failed run keeps the time of the last good one"""
    old = {}
    if path.exists():
        with open(path, encoding="utf-8-sig", newline="") as fh:
            old = next(csv.DictReader(fh), {})
    stamp = now.isoformat(timespec="seconds")
    row = {"last_run": stamp, "last_good_run": stamp if code == 0 else old.get("last_good_run", ""), "exit_code": code}
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, COLS, lineterminator="\n")
        w.writeheader()
        w.writerow(row)
    return row


def git(site, *args, timeout=180):
    r = subprocess.run(["git", *args], cwd=site, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    return r.returncode, (r.stdout + r.stderr).strip()


def publish(site, message):
    have = [f for f in FILES if (site / f).exists()]
    rc, out = git(site, "pull", "--ff-only", "--quiet")
    if rc:
        print(f"publish: could not update from GitHub first ({out[:160]})")
    git(site, "add", *have)
    if git(site, "diff", "--cached", "--quiet", "--", *have)[0] == 0:
        print("publish: nothing changed")
        return 0
    rc, out = git(site, "commit", "--quiet", "-m", message, "--", *have)
    if rc:
        print(f"publish: commit failed ({out[:200]})")
        return rc
    rc, out = git(site, "push", "--quiet", "origin", "HEAD")
    print("publish: pushed" if rc == 0 else f"publish: PUSH FAILED ({out[:200]})")
    return rc


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--exit", type=int, default=0, dest="code")
    ap.add_argument("--site", default=r"C:\SenEye")
    ap.add_argument("--no-push", action="store_true")
    a = ap.parse_args()
    site = Path(a.site)
    if not (site / "data").is_dir():
        print(f"site folder {site} not found - nothing published")
        return 0
    try:
        r = subprocess.run([sys.executable, "-u", str(ROOT / "seneye" / "build_tender_pages.py"), "--out", str(site / FILES[0]), "--max-minutes", "8"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1200)
        print(r.stdout.strip()[-2500:])
        if r.returncode not in (0, 3):
            print(f"tender pages: exit {r.returncode} {r.stderr.strip()[-400:]}")
    except Exception as e:  # noqa: BLE001 - the heartbeat matters more than the pages
        print(f"tender pages: {str(e)[:200]}")
    now = datetime.now(AMMAN)
    beat(site / FILES[1], a.code, now)
    if not a.no_push:
        publish(site, f"Monitor run {now:%Y-%m-%d %H:%M}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
