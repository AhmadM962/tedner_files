"""SenEye phase 6 - source-health report for the daily tender monitor.

Reads state/health.json (written by monitor.py on every run: per source, the
last 60 runs as [timestamp, items found or null, error]) and flags sources that
need a look, so a broken or redesigned site never fails silently.

  python seneye\\source_health.py                 # report -> seneye/health/
  python seneye\\source_health.py --email         # also e-mail it when something is flagged
  python seneye\\source_health.py --backfill-logs # first use: seed history from logs\\monitor_*.log

Flags (most serious first):
  BROKEN   the last 3+ runs all failed (timeout, HTTP error, parser crash)
  EMPTY    listed tenders before (median > 0), but the last 6+ runs found 0  -> layout change?
  DROPPED  latest count < 30% of its usual (median >= 5)
  FLAKY    3+ failures in the last 10 runs, but not failing now
  NEW      fewer than 3 runs recorded yet (no judgement)
Also probes a few candidate sites from this machine (see CANDIDATES) and reports
whether they answer, so they can be added to sources.yaml when they do.
"""
import argparse
import csv
import json
import re
import statistics
import sys
from datetime import datetime
from pathlib import Path

import requests
import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
OUT = HERE / "health"
UA = "SenEye public-data monitor (python-requests)"

# Sites from the phase 5 coverage audit that did not answer from Claude's machine.
CANDIDATES = [
    ("Samra Electric Power Company", "https://sepco.com.jo/"),
    ("Jordan Postal Savings Fund", "https://jpsf.gov.jo/"),
    ("Jordan Academy of Arabic", "https://majma.org.jo/"),
    ("Higher Health Council", "https://hhc.gov.jo/"),
    ("Jordan Post", "https://jordanpost.com.jo/"),
]
ORDER = {"BROKEN": 0, "EMPTY": 1, "DROPPED": 2, "FLAKY": 3, "NEW": 4, "UNVERIFIED": 5, "OK": 6, "NO DATA": 7, "DISABLED": 8}
UNVERIFIED_AFTER = 6  # runs with zero items, ever, before a source is called unverified


def classify(runs):
    """runs: [[stamp, items or None, error], ...] oldest first -> (flag, reason)."""
    if not runs:
        return "NO DATA", "not run yet"
    ok = [r[1] for r in runs if r[1] is not None]
    fails = [r for r in runs if r[1] is None]
    tail = runs[-3:]
    if len(runs) >= 3 and all(r[1] is None for r in tail):
        return "BROKEN", f"last {sum(1 for _ in tail)} runs failed: {tail[-1][2][:120]}"
    if len(runs) < 3:
        last = runs[-1]
        return "NEW", (f"{last[1]} items" if last[1] is not None else f"failed: {last[2][:100]}")
    if len(ok) >= UNVERIFIED_AFTER and not any(ok):
        # The page answers but SenEye has never read a tender from it. It may simply be empty, or the
        # reader may not understand its layout - "OK" would hide the second case.
        return "UNVERIFIED", f"no tender read in any of {len(ok)} runs - open the page once and check it is really empty"
    earlier = [n for n in ok[:-6]] if len(ok) > 6 else []
    last6 = [r[1] for r in runs[-6:]]
    if earlier and statistics.median(earlier) > 0 and len(last6) == 6 and all(n == 0 for n in last6):
        return "EMPTY", f"0 items in the last 6 runs; usually {statistics.median(earlier):g}"
    if len(ok) >= 4:
        usual = statistics.median(ok[:-1])
        if usual >= 5 and ok[-1] < 0.3 * usual and runs[-1][1] is not None:
            return "DROPPED", f"{ok[-1]} items now; usually {usual:g}"
    recent_fails = sum(1 for r in runs[-10:] if r[1] is None)
    if recent_fails >= 3:
        return "FLAKY", f"{recent_fails} failures in the last {min(10, len(runs))} runs"
    return "OK", f"{runs[-1][1]} items"


def backfill(health_path):
    """Seed health.json from the monitor's existing run logs."""
    sources = yaml.safe_load(open(ROOT / "sources.yaml", encoding="utf-8"))["sources"]
    by_name = {s["name"]: s["id"] for s in sources}
    hist = json.loads(health_path.read_text(encoding="utf-8")) if health_path.exists() else {}
    added = 0
    for log in sorted((ROOT / "logs").glob("monitor_*.log")):
        m = re.search(r"(\d{4}-\d{2}-\d{2})_(\d{2})(\d{2})", log.name)
        stamp = f"{m.group(1)} {m.group(2)}:{m.group(3)}" if m else log.stem
        cur = None
        for line in open(log, encoding="utf-8", errors="replace"):
            sm = re.match(r"\[scan\] (.+?) -> ", line)
            if sm:
                cur = by_name.get(sm.group(1))
                continue
            if not cur:
                continue
            im = re.match(r"\s+(\d+) items on page", line)
            em = re.match(r"\s+!! (.*)", line)
            if im or em:
                runs = hist.setdefault(cur, [])
                if not any(r[0] == stamp for r in runs):
                    runs.append([stamp, int(im.group(1)) if im else None, "" if im else em.group(1)[:200]])
                    runs.sort(key=lambda r: r[0])
                    added += 1
                cur = None
    health_path.parent.mkdir(parents=True, exist_ok=True)
    health_path.write_text(json.dumps(hist, ensure_ascii=False), encoding="utf-8")
    print(f"backfill: {added} run results from logs")


def probe():
    out = []
    s = requests.Session()
    s.headers["User-Agent"] = UA
    for name, url in CANDIDATES:
        try:
            r = s.get(url, timeout=25)
            out.append((name, url, f"HTTP {r.status_code}"))
        except Exception as e:  # noqa: BLE001
            out.append((name, url, f"no answer ({type(e).__name__})"))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--email", action="store_true", help="e-mail the report when something is flagged")
    ap.add_argument("--backfill-logs", action="store_true")
    ap.add_argument("--no-probe", action="store_true")
    a = ap.parse_args()
    health_path = ROOT / "state" / "health.json"
    if a.backfill_logs:
        backfill(health_path)
    hist = json.loads(health_path.read_text(encoding="utf-8")) if health_path.exists() else {}
    sources = yaml.safe_load(open(ROOT / "sources.yaml", encoding="utf-8"))["sources"]

    rows = []
    for s in sources:
        runs = hist.get(s["id"], [])
        if not s.get("enabled", True):
            flag, why = "DISABLED", "enabled: false in sources.yaml"
        else:
            flag, why = classify(runs)
        last_ok = next((r[0] for r in reversed(runs) if r[1]), "")
        rows.append({"flag": flag, "source": s["name"], "id": s["id"], "url": s["url"], "detail": why,
                     "runs": len(runs), "last_run": runs[-1][0] if runs else "", "last_with_items": last_ok})
    rows.sort(key=lambda r: (ORDER[r["flag"]], r["source"]))
    probes = [] if a.no_probe else probe()

    OUT.mkdir(exist_ok=True)
    with open(OUT / "source_health.csv", "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    counts = {f: sum(r["flag"] == f for r in rows) for f in ORDER}
    attention = [r for r in rows if r["flag"] in ("BROKEN", "EMPTY", "DROPPED", "FLAKY")]
    reachable = [p for p in probes if p[2].startswith("HTTP 2") or p[2].startswith("HTTP 3")]

    esc = lambda t: str(t).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    colour = {"BROKEN": "#b42318", "EMPTY": "#b54708", "DROPPED": "#b54708", "FLAKY": "#6941c6"}
    html = [f"<div style='font-family:Segoe UI,Arial,sans-serif;max-width:860px'>"
            f"<h2>SenEye source health &mdash; {datetime.now():%Y-%m-%d %H:%M}</h2>",
            "<p>" + " &middot; ".join(f"{k}: <b>{v}</b>" for k, v in counts.items() if v) + "</p>"]
    if attention:
        html.append(f"<h3>Needs a look ({len(attention)})</h3><table cellpadding='6' style='border-collapse:collapse'>")
        for r in attention:
            html.append(f"<tr style='border-bottom:1px solid #eee'><td><b style='color:{colour[r['flag']]}'>{r['flag']}</b></td>"
                        f"<td><a href='{esc(r['url'])}'>{esc(r['source'])}</a><br><small>{esc(r['detail'])}</small></td>"
                        f"<td><small>last with items: {esc(r['last_with_items'] or 'never')}</small></td></tr>")
        html.append("</table>")
    else:
        html.append("<p>No monitored source is failing.</p>")
    unverified = [r for r in rows if r["flag"] == "UNVERIFIED"]
    if unverified:
        html.append(f"<h3>Never returned a tender ({len(unverified)})</h3><p><small>These pages answer, but SenEye has not read a "
                    "single tender from them. Open each once: if it lists tenders, its reader needs fixing.</small></p><ul>")
        html += [f"<li><a href='{esc(r['url'])}'>{esc(r['source'])}</a> <small>({r['runs']} runs)</small></li>" for r in unverified]
        html.append("</ul>")
    if probes:
        html.append("<h3>Candidate sites (not yet monitored)</h3><ul>")
        html += [f"<li>{esc(n)} &mdash; {esc(st)} <small>({esc(u)})</small></li>" for n, u, st in probes]
        html.append("</ul><p><small>A candidate that answers can be checked for a tenders page and added to sources.yaml.</small></p>")
    html.append("<p><small>Full table: seneye\\health\\source_health.csv</small></p></div>")
    (OUT / "source_health.html").write_text("\n".join(html), encoding="utf-8")

    print(f"source health: {counts} | needs a look: {len(attention)} | candidates answering: {len(reachable)}/{len(probes)}")
    for r in attention:
        print(f"  {r['flag']:8} {r['source'][:60]} - {r['detail'][:90]}")
    for r in rows:
        if r["flag"] == "UNVERIFIED":
            print(f"  UNVERIFIED {r['source'][:60]} - never returned a tender ({r['runs']} runs)")
    for n, u, st in probes:
        print(f"  probe: {n} -> {st}")

    if a.email and (attention or reachable):
        sys.path.insert(0, str(ROOT))
        import monitor
        subject = (f"SenEye source health: {len(attention)} source(s) need a look"
                   if attention else f"SenEye source health: {len(reachable)} candidate site(s) now answer")
        monitor.send_email(subject, "\n".join(html))


if __name__ == "__main__":
    main()
