#!/usr/bin/env python3
"""
SenEye - award & document harvester (stage 1: FETCH)
====================================================
For every *IT* tender on JONEPS that reached bid opening or award (2018 ->
today), download into a local cache:
  - the opening results tab   (all bidders + offered prices)
  - the award results tab     (initial-award & award-decision numbers)
  - the final award decision  (winner, amount, manufacturer, product model)
  - the initial award JSON    (winners/prices/products when no final decision yet)
  - the attachments tab + the tender documents (specs naming brands, terms)

Nothing is parsed here - parse_awards.py turns the cache into tables, so a
parser fix never needs JONEPS again. Read-only, no login.

Run on a machine that can reach joneps.gov.jo (your PC):
    python seneye\\harvest_awards.py --plan          # how many tenders, no downloads
    python seneye\\harvest_awards.py --limit 15      # small trial run first
    python seneye\\harvest_awards.py                 # everything (resumable)
Options: --threads N (default 3), --no-docs (skip document downloads)

Request formats come from joneps_data/awards_and_history.md (verified
2026-12-11 by a browser session).
"""
import argparse
import csv
import json
import os
import re
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "joneps_data" / "joneps_scripts"))
sys.path.insert(0, str(ROOT))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

RAW = HERE / "raw"
ARGS_CACHE = HERE / "list_args.json"
ERRORS = HERE / "fetch_errors.csv"
FISCAL_YEARS = list(range(2018, datetime.now().year + 1))
IT_SUBTYPES = ("EP0124", "EP0126", "EP0132", "EP0997")
DONE_STAGES = ("الاحاله", "فتح")  # normalized: award published / bids opened
# office paper and the like match "كمبيوتر" but are not Seniors IT business
HARVEST_SKIP = ("ورق كمبيوتر", "ورق حراري", "ورق تصوير", "قرطاس", "نماذج مطبوعه")
MAX_DOC_BYTES = 25 * 1024 * 1024
PAUSE = 0.6  # seconds between requests per thread

_err_lock = threading.Lock()


def norm(s):
    s = (s or "").lower()
    s = re.sub("[ً-ْـ]", "", s)
    for a, b in (("أ", "ا"), ("إ", "ا"), ("آ", "ا"), ("ى", "ي"), ("ة", "ه")):
        s = s.replace(a, b)
    return s


# --------------------------------------------------------------------------
# 1. Which tenders: IT, not cancelled, opened or awarded
# --------------------------------------------------------------------------
def select_it_tenders(tiers=("core", "adjacent"), include_open=False):
    """IT tenders that reached opening or award, as rated by SenEye's portfolio
    fit (fit.py + profile.yaml): core and adjacent by default (--tiers)."""
    sys.path.insert(0, str(HERE))
    from fit import Fit
    from joneps_status import harvest_files
    fit = Fit()
    out, seen = [], set()
    for p in harvest_files():
        for r in csv.DictReader(open(p, encoding="utf-8-sig")):
            no = r["tender_no"].strip()
            if no in seen:
                continue
            seen.add(no)
            st = norm(r.get("status", ""))
            if "ملغي" in st or "الغاء" in st:
                continue
            if not include_open and not any(k in st for k in DONE_STAGES):
                continue
            tier = fit.classify(r["title"], r.get("title_en", ""), r.get("sub_tender_type", ""),
                                tender_type=r.get("tender_type", "")).tier
            if tier in tiers:
                r["_tier"] = tier
                out.append(r)
    return out


# --------------------------------------------------------------------------
# 2. fn_goDetail args for each tender, from the fiscal-year list (cached)
# --------------------------------------------------------------------------
def load_list_args():
    if ARGS_CACHE.exists():
        return json.load(open(ARGS_CACHE, encoding="utf-8"))
    from jn import Client, parse_rows
    c, args = Client(), {}
    for fy in FISCAL_YEARS:
        page = 1
        while True:
            r = c.search(searchFiscalYear=str(fy), recordCountPerPage="1000", currentPageNo=str(page))
            rows = parse_rows(r.text)
            for row in rows:
                a = row["args"]
                args[f"{a[0]}-{a[1]}"] = a
            print(f"  list FY{fy} page {page}: {len(rows)} rows (total args {len(args)})")
            if len(rows) < 1000:
                break
            page += 1
            time.sleep(2)
    json.dump(args, open(ARGS_CACHE, "w", encoding="utf-8"), ensure_ascii=False)
    return args


# --------------------------------------------------------------------------
# 3. Fetch one tender
# --------------------------------------------------------------------------
TAB_RE = re.compile(
    r"tabClick_notice\('(\w+)'\);fn_selectAllData\('[^']*','[^']*','[^']*',\s*'([^']+)'[^)]*?(?:,'(EP\d+)')?\)")
INIT_RE = re.compile(r"\b(\d{9,10}-\d{2}-INIT\d+)\b")
DECISION_RE = re.compile(r"\b(\d{9,10}-\d{2}-\d+-\d{3}|\d{9,10}-\d{3})\b")
FILE_RE = re.compile(r'<a id="fileURL_\d+" href="([^"]+)">([^<]+)<')


def shell_page(a):
    categ, method, t1 = a[3], a[6], a[7]
    if categ == "EP1313":
        return "MedicineDetails.do"
    if categ == "EP1312" or method in ("EP0022", "EP5021"):
        return "WorkDetails.do"
    if categ == "EP1311":
        return "GoodsDetails.do" if t1 == "EP0011" else "ServiceDetails.do"
    return "WorkUnspscDetails.do"


def safe(name):
    return re.sub(r'[\\/:*?"<>|\s]+', "_", name).strip("_")[:120] or "file"


def fetch_tender(client, a, with_docs, title="", stage_rank=None):
    from jn import BASE
    no = f"{a[0]}-{a[1]}"
    d = RAW / no
    d.mkdir(parents=True, exist_ok=True)
    old = old_meta(no)
    meta = {"tender_no": no, "title": title, "args": a, "fetched": datetime.now().isoformat(timespec="seconds"),
            "files": {}, "stage_rank": stage_rank}
    if old.get("ok"):
        meta["refetched_from"] = old.get("fetched")

    def save(name, text):
        (d / name).write_text(text, encoding="utf-8")
        meta["files"][name] = len(text)

    url = (f"{BASE}/ep/invt/{shell_page(a)}?tendNo={a[0]}&tendSeq={a[1]}&frameworkAgreementSeq={a[2]}"
           f"&tendCategCd={a[3]}&workType={a[4]}&intrlLocalTypeCd={a[5]}&tendMthodCd={a[6]}"
           f"&invtYn=Y&searchConditions=")
    sh = client.get(url).text
    m = re.search(r'name="_csrf"\s+value="([^"]+)"', sh)
    if not m:
        raise RuntimeError("no csrf on shell page")
    csrf = m.group(1)
    save("shell.html", sh)
    time.sleep(PAUSE)

    tabs = {}
    for tid, turl, t1 in TAB_RE.findall(sh):
        if not re.search(r"openRsult|awrdRsult|attachment", turl, re.I):
            continue
        r = client.post(BASE + turl, {"tendNo": a[0], "tendSeq": a[1], "frameworkAgreementSeq": a[2],
                                      "tendTypeCd1": t1 or a[7], "searchConditions": "",
                                      "isFrameworkAgreementYn": "N", "_csrf": csrf})
        kind = "open" if "openRsult" in turl else "award" if "awrdRsult" in turl else "attachments"
        tabs[kind] = r.text
        save(f"tab_{kind}.html", r.text)
        time.sleep(PAUSE)
    meta["tabs"] = sorted(tabs)

    award_html = tabs.get("award", "")
    # initial award JSON (request WITHOUT the site's trailing-comma bug)
    for init_no in sorted(set(INIT_RE.findall(award_html))):
        r = client.get(f"{BASE}/ep/tender/initialReferral/initialInvitationResults?tenderNumber={a[0]}"
                       f"&tenderSequence={a[1]}&currentPageNo=1&tenderInitialNumber={init_no}"
                       f"&company.nationalId=&frameworkAgreementSeq={a[2]}")
        save(f"init_{init_no}.json", r.text)
        time.sleep(PAUSE)

    # final award decision(s): multipart POST with the shell's frm_detail fields
    decisions = [x for x in sorted(set(DECISION_RE.findall(award_html))) if not x.startswith(a[0] + "-" + a[1] + "-INIT")]
    if decisions:
        fm = re.search(r'<form id="frm_detail"[\s\S]*?</form>', sh)
        fields = dict(re.findall(r'name="([^"]+)"\s+value="([^"]*)"', fm.group(0))) if fm else {}
        for k in ("screenType", "peTypeCd", "searchConditions", "tendNo", "tendSeq", "tendMthodCd",
                  "frameworkAgreementSeq", "cache"):
            fields.setdefault(k, "")
        fields["_csrf"] = csrf
        for dec in decisions:
            dn, ds = dec.rsplit("-", 1)
            u = (f"{BASE}/ep/evaw/selectDetailAwardDecsn.do?awrdDcsionNo={dn}&awrdDcsionSeq={ds}"
                 f"&tendCategCd={a[3]}&dtlTendCategCd={a[3]}&tendTypeCd1={a[7]}"
                 f"&dtlTendMthodCd={a[6]}&tendMthodCd={a[6]}")
            r = client.s.post(u, files={k: (None, v) for k, v in fields.items()}, timeout=180)
            save(f"decision_{dec}.html", r.text)
            time.sleep(PAUSE)
    meta["decisions"] = decisions

    # documents (current /um/attachment/ links download without login)
    docs = []
    if with_docs and old.get("docs") and (d / "docs").exists():
        docs = old["docs"]  # re-fetch for new results: documents do not change
    elif with_docs:
        ddir = d / "docs"
        for href, name in FILE_RE.findall(tabs.get("attachments", "")):
            name = name.replace("&nbsp;", " ").strip()
            entry = {"name": name, "href": href}
            if "/um/attachment/" not in href:
                entry["status"] = "skipped-old-format"
                docs.append(entry)
                continue
            r = client.s.get(BASE + href, timeout=180, stream=True)
            ctype = r.headers.get("Content-Type", "")
            body = r.raw.read(MAX_DOC_BYTES + 1, decode_content=True)
            if "text/html" in ctype or len(body) > MAX_DOC_BYTES:
                entry["status"] = "too-big" if len(body) > MAX_DOC_BYTES else "not-a-file"
            else:
                ddir.mkdir(exist_ok=True)
                fn = ddir / safe(name)
                fn.write_bytes(body)
                entry.update(status="ok", file=fn.name, bytes=len(body))
            docs.append(entry)
            time.sleep(PAUSE)
    meta["docs"] = docs
    meta["ok"] = True
    (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return meta


def log_error(no, e):
    with _err_lock:
        new = not ERRORS.exists()
        with open(ERRORS, "a", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            if new:
                w.writerow(["time", "tender_no", "error"])
            w.writerow([datetime.now().isoformat(timespec="seconds"), no, str(e)[:300]])


def old_meta(no):
    try:
        return json.load(open(RAW / no / "meta.json", encoding="utf-8"))
    except Exception:
        return {}


def cached_rank(m):
    """Stage the cached copy was fetched at (inferred for older caches)."""
    if m.get("stage_rank") is not None:
        return m["stage_rank"]
    if m.get("decisions"):
        return 3
    if any(k.startswith("init_") for k in m.get("files", {})):
        return 2
    return 1


def fetched_before_deadline(m, deadline):
    """A copy saved while bids were still open holds no results, whatever stage was noted with it."""
    try:
        closes = datetime.strptime((deadline or "")[:10], "%d/%m/%Y")
        return not m.get("decisions") and datetime.fromisoformat(m["fetched"]) < closes
    except (ValueError, KeyError, TypeError):
        return False


def done(no):
    p = RAW / no / "meta.json"
    try:
        return json.load(open(p, encoding="utf-8")).get("ok")
    except Exception:
        return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", action="store_true", help="count the tenders, download nothing")
    ap.add_argument("--limit", type=int, default=0, help="only fetch this many (trial run)")
    ap.add_argument("--threads", type=int, default=3)
    ap.add_argument("--no-docs", action="store_true")
    ap.add_argument("--tiers", default="core,adjacent",
                    help="fit tiers to fetch, comma separated (core,adjacent,peripheral)")
    ap.add_argument("--refresh-stale", action="store_true",
                    help="re-fetch cached tenders whose status moved on (new bids / awards published)")
    ap.add_argument("--include-open", action="store_true",
                    help="also tenders still open for bids (their specs show which brands they ask for)")
    ap.add_argument("--max-minutes", type=float, default=0, help="stop starting new tenders after this long")
    a = ap.parse_args()
    from joneps_status import status_rank

    tenders = select_it_tenders(tuple(x.strip() for x in a.tiers.split(",") if x.strip()), a.include_open)
    live_rank = {r["tender_no"].strip(): status_rank(r.get("status", "")) for r in tenders}
    stale = set()
    if a.refresh_stale:
        for r in tenders:
            no = r["tender_no"].strip()
            m = old_meta(no)
            if m.get("ok") and (live_rank[no] > cached_rank(m)
                                or (live_rank[no] >= 1 and fetched_before_deadline(m, r.get("deadline")))):
                stale.add(no)
    by_year = {}
    for r in tenders:
        y = (r.get("deadline") or "")[-4:]
        by_year[y] = by_year.get(y, 0) + 1
    todo_nos = [r["tender_no"].strip() for r in tenders
                if not done(r["tender_no"].strip()) or r["tender_no"].strip() in stale]
    print(f"IT tenders opened/awarded ({a.tiers}): {len(tenders)}  by deadline year: {dict(sorted(by_year.items()))}")
    print(f"already in cache: {len(tenders) - len(todo_nos) + len(stale)}   new to fetch: {len(todo_nos) - len(stale)}"
          f"   re-fetch (status moved on): {len(stale)}")
    if a.plan:
        return

    print("loading fn_goDetail args from the fiscal-year lists (cached after first run)...")
    args = load_list_args()
    # a tender re-issued after our CSV was made has a newer sequence (-02 -> -03):
    # fall back to the latest sequence of the same base number
    latest = {}
    for k, v in args.items():
        base, seq = k.rsplit("-", 1)
        if base not in latest or seq > latest[base][0]:
            latest[base] = (seq, v)
    titles = {r["tender_no"].strip(): r["title"] for r in tenders}
    work, missing = [], []
    for n in todo_nos:
        v = args.get(n) or (latest.get(n.rsplit("-", 1)[0]) or (None, None))[1]
        if v:
            work.append(v)
        else:
            missing.append(n)
    if missing:
        print(f"  {len(missing)} tender(s) not found in the lists - skipped (see fetch_errors.csv)")
        for n in missing:
            log_error(n, "not found in fiscal-year lists")
    work = [w for w in work if not done(f"{w[0]}-{w[1]}") or f"{w[0]}-{w[1]}" in stale]
    # newest first: if the time budget runs out, the recent tenders are in
    work.sort(key=lambda w: w[0], reverse=True)
    if a.limit:
        work = work[: a.limit]
    print(f"fetching {len(work)} tender(s) with {a.threads} thread(s)...")

    from jn import Client
    local = threading.local()

    def new_client():
        # JONEPS sometimes answers with a page that has no csrf token (busy /
        # throttling). Back off and retry instead of crashing the whole run.
        for wait in (5, 20, 60, 120):
            try:
                return Client()
            except Exception:
                time.sleep(wait)
        return None

    deadline = time.time() + a.max_minutes * 60 if a.max_minutes else None

    def job(argv):
        no = f"{argv[0]}-{argv[1]}"
        if deadline and time.time() > deadline:
            return no, "skipped (time budget)"
        rank = live_rank.get(no)
        if rank is None:
            rank = live_rank.get(next((k for k in live_rank if k.rsplit("-", 1)[0] == argv[0]), ""), None)
        try:
            for attempt in (1, 2, 3):
                if getattr(local, "c", None) is None:
                    local.c = new_client()
                    if local.c is None:
                        raise RuntimeError("JONEPS unavailable (no session after 4 tries)")
                try:
                    m = fetch_tender(local.c, argv, not a.no_docs, titles.get(no, ""), rank)
                    return no, f"ok  tabs={','.join(m['tabs']) or '-'} decisions={len(m['decisions'])} docs={sum(1 for x in m['docs'] if x.get('status') == 'ok')}"
                except Exception as e:
                    if attempt == 3:
                        raise
                    local.c = None  # fresh session + csrf next attempt
                    time.sleep(10 * attempt)
        except Exception as e:  # never let one tender stop the run
            log_error(no, e)
            return no, f"ERROR {str(e)[:120]}"

    t0, n_ok, n_skip = time.time(), 0, 0
    with ThreadPoolExecutor(max_workers=a.threads) as ex:
        futs = [ex.submit(job, w) for w in work]
        for i, f in enumerate(as_completed(futs), 1):
            no, msg = f.result()
            n_ok += msg.startswith("ok")
            n_skip += msg.startswith("skipped")
            if not msg.startswith("skipped"):
                print(f"[{i}/{len(work)}] {no} {msg}", flush=True)
    print(f"\ndone in {round((time.time() - t0) / 60, 1)} min: {n_ok} ok, {len(work) - n_ok - n_skip} errors"
          f"{f', {n_skip} left for next run (time budget)' if n_skip else ''}"
          f"{' (see seneye/fetch_errors.csv - re-run to retry)' if n_ok < len(work) else ''}")
    print("next: python seneye\\parse_awards.py")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nstopped - re-run the same command to resume")
    except Exception:
        traceback.print_exc()
        sys.exit(1)
