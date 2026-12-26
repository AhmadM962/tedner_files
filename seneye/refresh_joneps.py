#!/usr/bin/env python3
"""
SenEye - overnight step 1: refresh the JONEPS tender list
=========================================================
Re-reads every fiscal-year list on JONEPS (2018 -> next year, about 16 big
pages) and:
  * moves each tender's status forward when JONEPS shows it has progressed
    (opened, initial award, final award, cancelled) since the harvest CSVs
    were made
  * adds tenders published since then, with their detail page (requesting
    entity, English title, sub-type)
  * refreshes seneye/list_args.json (what harvest_awards.py needs to open a
    tender)

Writes joneps_data/harvest_live.csv (harvest.csv + harvest_2018_2023.csv +
new tenders, fresh statuses) - harvest_awards.py, entities.py and
build_intel.py use it automatically when it exists. The original CSVs are
never changed. Changes are listed in seneye/data/status_changes.csv.

Read-only, no login. Run from C:\\tender-monitor:
    python seneye\\refresh_joneps.py              # all fiscal years
    python seneye\\refresh_joneps.py --recent     # this year and last only (quick)
"""
import argparse
import csv
import json
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "joneps_data" / "joneps_scripts"))
sys.path.insert(0, str(HERE))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from bs4 import BeautifulSoup  # noqa: E402
from joneps_status import LIVE_CSV, RANK_TEXT, harvest_files, list_rank, status_rank  # noqa: E402

ARGS_CACHE = HERE / "list_args.json"
CHANGES = HERE / "data" / "status_changes.csv"
COLS = ["tender_no", "title", "title_en", "tender_type", "sub_tender_type", "procuring_entity", "requesting_entity",
        "publication_date", "deadline", "status", "relevant", "status_checked"]
DETAIL_RE = re.compile(r"fn_goDetail\(([^)]*)\)")
PER_PAGE = 1000


def clean(s):
    return " ".join((s or "").split())


def strip_code(s):
    m = re.match(r"\[(\d*)\]\s*(.*)", s or "")
    return (m.group(2).strip(), m.group(1)) if m else ((s or "").strip(), "")


def rows_with_stage(html):
    """Same rows as jn.parse_rows, plus the progress-bar step marked 'current'."""
    soup = BeautifulSoup(html, "lxml")
    out = []
    for a in soup.select('td a[onclick*="fn_goDetail"]'):
        td = a.find_parent("td")
        if td.find_previous_sibling("td") is not None:
            continue
        tr = td.find_parent("tr")
        tds = tr.find_all("td", recursive=False)
        args = [x.strip().strip("'") for x in DETAIL_RE.search(a["onclick"]).group(1).split(",")]
        nxt = tr.find_next_sibling("tr")
        cur = nxt.select("a.current") if nxt else []
        # a tender just published has a progress bar with no current step: that is an open invitation,
        # not the last step printed on the bar ("محال نهائيا")
        steps = nxt.select(".step a") if nxt else []
        stage = cur[-1].get_text(" ", strip=True) if cur else ("" if steps else clean(nxt.get_text(" ")) if nxt else "")
        raw_no = clean(tds[0].get_text())
        m = re.match(r"(\d+-\d+)", raw_no)
        out.append({"tender_no": m.group(1) if m else raw_no, "title": clean(tds[1].get_text(" ")),
                    "procuring_entity": clean(tds[2].get_text()), "tender_type": clean(tds[3].get_text()),
                    "publication_date": tds[4].get_text(strip=True), "deadline": tds[5].get_text(strip=True),
                    "stage": stage, "args": args})
    return out


def pull_lists(years):
    from jn import Client
    c, found = Client(), {}
    for fy in years:
        page = 1
        while True:
            for attempt in range(4):
                try:
                    r = c.search(searchFiscalYear=str(fy), recordCountPerPage=str(PER_PAGE), currentPageNo=str(page))
                    rows = rows_with_stage(r.text)
                    break
                except Exception as e:
                    print(f"  FY{fy} page {page}: {str(e)[:100]} - retrying")
                    time.sleep(20 * (attempt + 1))
                    try:
                        c = Client()
                    except Exception:
                        pass
            else:
                print(f"  FY{fy} page {page}: gave up")
                break
            for x in rows:
                found[x["tender_no"]] = x
            print(f"  FY{fy} page {page}: {len(rows)} tenders (total {len(found)})", flush=True)
            if len(rows) < PER_PAGE:
                break
            page += 1
            time.sleep(2)
        time.sleep(2)
    return found


def fetch_details(new_rows, threads=3):
    import detail
    from jn import Client
    local, lock, out = threading.local(), threading.Lock(), {}

    def work(x):
        kv, de = {}, None
        for attempt in range(3):
            try:
                if getattr(local, "c", None) is None:
                    local.c = Client()
                kv, de = detail.parse(detail.fetch(local.c, x["args"]))
                if kv:
                    break
                local.c = None
            except Exception:
                local.c = None
                time.sleep(10 * (attempt + 1))
        with lock:
            out[x["tender_no"]] = (kv or {}, de)
            if len(out) % 50 == 0:
                print(f"  details {len(out)}/{len(new_rows)}", flush=True)
        time.sleep(0.6)

    with ThreadPoolExecutor(threads) as ex:
        list(ex.map(work, new_rows))
    return out


def misread_award(old_status, list_stage):
    """True for a final award that came only from the list page (no " / " of a detail page) while the list now
    shows an earlier step: until 26 Dec 2026 brand-new tenders were stored that way."""
    return status_rank(old_status) == 3 and " / " not in old_status and -1 < list_rank(list_stage) < 3


def row_from_detail(x, kv, de_block):
    title = clean(kv.get("اسم العطاء (عربي)")) or x["title"]
    en = clean(kv.get("اسم العطاء (انجلبزي)"))
    if en == title:
        en = ""
    pe_name, pe_code = strip_code(clean(kv.get("الجهة المشترية")))
    pe = x["procuring_entity"] or pe_name
    if pe_code:
        pe = f"{pe} [{pe_code}]"
    de_name, de_code = strip_code(clean(kv.get("الجهة المستفيدة")) or clean(de_block or ""))
    de = f"{de_name} [{de_code}]".strip() if de_code else de_name
    dst = [clean(kv.get("حالة العطاء")), clean(kv.get("مرحلة العطاء"))]
    status = " / ".join(v for v in dst if v) or RANK_TEXT[list_rank(x["stage"])]
    return {"tender_no": x["tender_no"], "title": title, "title_en": en, "tender_type": x["tender_type"],
            "sub_tender_type": clean(kv.get("النوع الفرعي")), "procuring_entity": pe, "requesting_entity": de,
            "publication_date": x["publication_date"], "deadline": x["deadline"], "status": status, "relevant": ""}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--recent", action="store_true", help="only this fiscal year and last (quick)")
    ap.add_argument("--no-details", action="store_true", help="do not open new tenders' detail pages")
    ap.add_argument("--max-details", type=int, default=0, help="open at most this many detail pages, newest tenders first")
    a = ap.parse_args()
    t0 = time.time()
    now = datetime.now()
    years = list(range(now.year - 1 if a.recent else 2018, now.year + 2))

    # current knowledge: harvest_live.csv if present, else the two originals
    rows, order = {}, []
    for p in harvest_files():
        for r in csv.DictReader(open(p, encoding="utf-8-sig")):
            no = r["tender_no"].strip()
            if no and no not in rows:
                rows[no] = {k: r.get(k, "") for k in COLS}
                order.append(no)
    print(f"known tenders: {len(rows)} (from {', '.join(p.name for p in harvest_files())})")

    print(f"reading JONEPS fiscal-year lists {years[0]}-{years[-1]} ...")
    try:
        live = pull_lists(years)
    except Exception as e:  # noqa: BLE001 - JONEPS down, in maintenance, or answering without its form
        print(f"!! JONEPS did not answer properly ({type(e).__name__}: {str(e)[:120]}) - not touching any file. "
              "The site is probably down or in maintenance; try again later.")
        sys.exit(3)
    if len(live) < 1000:
        print(f"!! only {len(live)} tenders came back from JONEPS - not touching any file. Try again later.")
        sys.exit(2)

    # list_args.json: merge (old entries kept, new ones added / updated)
    args = json.load(open(ARGS_CACHE, encoding="utf-8")) if ARGS_CACHE.exists() else {}
    before = len(args)
    for no, x in live.items():
        args[no] = x["args"]
    json.dump(args, open(ARGS_CACHE, "w", encoding="utf-8"), ensure_ascii=False)
    print(f"list_args.json: {before} -> {len(args)} entries")

    # status moves
    today = now.strftime("%d/%m/%Y")
    changes = []
    for no, x in live.items():
        r = rows.get(no)
        if r is None:
            continue
        r["status_checked"] = today
        old, lr = r["status"], list_rank(x["stage"])
        sr = status_rank(old)
        if misread_award(old, x["stage"]):
            r["status"] = f"{RANK_TEXT[lr]} (تحديث {today})"
            changes.append({"tender_no": no, "title": r["title"], "entity": r["requesting_entity"] or r["procuring_entity"],
                            "old_status": old + " (misread)", "new_status": RANK_TEXT[lr], "seen": today})
        elif (lr == -1 and sr != -1) or (sr != -1 and lr > sr):
            retender = " - اعادة طرح" if "طرح" in old else ""
            r["status"] = f"{RANK_TEXT[lr]}{retender} (تحديث {today})"
            changes.append({"tender_no": no, "title": r["title"], "entity": r["requesting_entity"] or r["procuring_entity"],
                            "old_status": old, "new_status": RANK_TEXT[lr], "seen": today})

    # new tenders, plus earlier ones added without their detail page
    new = [x for no, x in live.items() if no not in rows]
    bare = [x for no, x in live.items() if no in rows and not rows[no]["requesting_entity"]
            and not rows[no]["sub_tender_type"] and not rows[no]["title_en"]]
    print(f"new tenders since the last harvest: {len(new)} | status moved forward: {len(changes)}"
          f" | missing detail pages: {len(bare)}")
    todo = new + sorted(bare, key=lambda x: x["tender_no"], reverse=True)
    if a.max_details:
        todo = todo[:a.max_details]
    det = {} if a.no_details or not todo else fetch_details(todo)
    for x in sorted(new, key=lambda x: x["tender_no"], reverse=True):
        kv, de = det.get(x["tender_no"], ({}, None))
        r = row_from_detail(x, kv, de)
        r["status_checked"] = today
        rows[x["tender_no"]] = r
        order.insert(0, x["tender_no"])
        changes.append({"tender_no": x["tender_no"], "title": r["title"],
                        "entity": r["requesting_entity"] or r["procuring_entity"],
                        "old_status": "(new)", "new_status": r["status"], "seen": today})
    for x in bare:
        kv, de = det.get(x["tender_no"], ({}, None))
        if not kv:
            continue
        r, d = rows[x["tender_no"]], row_from_detail(x, kv, de)
        for k in ("title_en", "sub_tender_type", "procuring_entity", "requesting_entity"):
            r[k] = r[k] or d[k]
        if status_rank(d["status"]) > status_rank(r["status"]) or status_rank(d["status"]) == -1:
            r["status"] = d["status"]

    tmp = LIVE_CSV.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, COLS)
        w.writeheader()
        for no in order:
            w.writerow(rows[no])
    tmp.replace(LIVE_CSV)

    CHANGES.parent.mkdir(exist_ok=True)
    new_file = not CHANGES.exists()
    with open(CHANGES, "a", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, ["seen", "tender_no", "title", "entity", "old_status", "new_status"])
        if new_file:
            w.writeheader()
        w.writerows(changes)

    moved = {}
    for c in changes:
        moved[c["new_status"]] = moved.get(c["new_status"], 0) + 1
    print(f"harvest_live.csv: {len(rows)} tenders | changes: {moved}")
    print(f"done in {round((time.time() - t0) / 60, 1)} min")


if __name__ == "__main__":
    main()
