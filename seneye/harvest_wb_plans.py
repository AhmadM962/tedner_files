"""SenEye - World Bank procurement plans for Jordan: IT purchases before they are tendered.

Each World Bank project publishes a procurement plan listing every purchase with its status and
planned dates, often months before the bid notice. This keeps the newest plan of each project and
writes the IT purchases that are still ahead.

  python seneye\\harvest_wb_plans.py            (public API, read-only, no login)

Output: seneye/donors/wb_plans.csv - one row per in-scope purchase, all statuses.
"fit" is the fit.py grade; "check" = the title says IT but names no product.
"stage" is worked out from the plan's own dates:
  not yet advertised   planned issue of the bid documents is still ahead
  open or about to open   documents were due out, opening is still ahead
  bids due / evaluating   planned opening has passed, contract not signed
  signed / cancelled / completed   as the plan says
Amounts are the plan's estimate in US$; many plans leave it out, and it is then left empty.
"""
import csv
import re
import sys
import time
from collections import Counter
from datetime import date
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
API = "https://search.worldbank.org/api/v3/wds"
UA = "SenEye public-data monitor (python-requests)"
OUT = HERE / "donors" / "wb_plans.csv"
REF = re.compile(r"^(JO-[A-Z0-9][A-Z0-9\-.&_ ]*?-(?:GO|CW|NC|CS)-(?:[A-Z]{2,5})(?:-\d+)?)(?=\s|/|$)", re.M)
# the text export drops spaces into the middle of words, so allow them between any two letters
STATUS = "|".join(r"\s*".join(w.replace(" ", "")) for w in ("Pending Implementation", "Under Implementation", "Under Review", "Canceled",
                                                            "Cancelled", "Completed", "Signed", "Terminated"))
# titles that say IT outright but name no product; fit.py leaves them out, a person should look
CHECK = re.compile(r"\bIT (?:equipment|systems?|hardware|infrastructure|network)|servers?\b|firewall|cyber", re.I)
# IT in the plain English World Bank titles use; fit.py then grades it
IT = re.compile(r"\b(IT|ICT|firewalls?|servers?|storage|network(?:ing)?|software|hardware|cyber|licen[cs]es?|cloud|data ?cent(?:er|re)|"
                r"information (?:system|security)|digital|platform|backup|antivirus|computers?|laptops?|e-?services?|MIS|ERP|switches|routers)\b", re.I)
COLS = ["project_id", "project", "plan_date", "reference", "description", "kind", "method", "estimate_usd", "status",
        "bid_documents_planned", "opening_planned", "contract_planned", "stage", "fit", "area", "plan_url"]
KIND = {"GO": "goods", "NC": "services", "CS": "consulting", "CW": "works"}


def squeeze(s):
    return re.sub(r"\s+", " ", s).strip()


def mend(s, words):
    """the text export breaks words at line ends ("Su pply", "Sto rage"): rejoin them when the joined word is known"""
    parts, out = squeeze(s).split(" "), []
    for p in parts:
        if out:
            a, b = re.sub(r"^\W+", "", out[-1]).lower(), re.sub(r"\W+$", "", p).lower()
            if a.isalpha() and b.isalpha() and words[a + b] > min(words[a], words[b]):
                out[-1] += p
                continue
        out.append(p)
    return " ".join(out)


def vocabulary(texts):
    c = Counter(w.lower() for t in texts for w in re.findall(r"[A-Za-z]{2,}", t))
    for w in ("supply storage implementation configuration installation integration development equipment software hardware network "
              "servers monitors settings operational firewall special geospatial procurement licenses").split():
        c[w] += 10000
    return c


def stage_of(status, dates, today):
    st = status.lower()
    for k in ("cancel", "complet", "terminat", "signed"):
        if k in st:
            return {"cancel": "cancelled", "complet": "completed", "terminat": "cancelled", "signed": "signed"}[k]
    # the plan prints, in order: draft documents, notice, opening, evaluation, contract, completion
    if len(dates) >= 6 and "pending" in st:
        return "not yet advertised" if dates[-5] > today else "open or about to open" if dates[-4] > today else "bids due / evaluating"
    return "under way" if "under" in st else "unknown"


def parse_plan(text):
    """yields the purchases of one plan as dicts (reference, description, status, dates...)"""
    marks = list(REF.finditer(text))
    for i, m in enumerate(marks):
        block = text[m.end(): marks[i + 1].start() if i + 1 < len(marks) else m.end() + 1500]
        block = re.split(r"\nActivity Reference No|\nPROCUREMENT|\nPage \d+", block)[0]
        ref = squeeze(m[1])
        head = re.split(r"\n(?:IBRD|IDA|TF)\s*/|\s(?:Post|Prior)\s", block)[0]
        amount = re.search(r"\bN\s+([\d,]+\.\d\d)\s+[\d,]+\.\d\d", block)
        st = re.search(STATUS, block)
        dates = re.findall(r"\b20\d\d-\d\d-\d\d\b", block)
        code = re.search(r"-(GO|CW|NC|CS)-([A-Z]{2,5})", ref)
        est = float(amount[1].replace(",", "")) if amount else 0
        yield {"reference": ref, "description": re.sub(r"^(?:[A-Z]{1,2})? ?/ ", "", squeeze(head)), "kind": KIND[code[1]], "method": code[2],
               "estimate_usd": est or "", "status": re.sub(r"\s", "", st[0]).replace("Implementation", " implementation").replace("Review", " review") if st else "",
               "dates": dates}


def newest_plans(session):
    """project id -> newest procurement-plan document"""
    plans, start = {}, 0
    while start < 400:
        r = session.get(API, params={"format": "json", "count_exact": "Jordan", "docty_exact": "Procurement Plan", "rows": 60,
                                     "os": start, "srt": "docdt", "order": "desc", "fl": "docdt,projn,display_title,txturl,pdfurl,projectid"}, timeout=60)
        r.raise_for_status()
        docs = [d for d in r.json().get("documents", {}).values() if isinstance(d, dict) and d.get("txturl")]
        if not docs:
            break
        for d in docs:
            pid = re.search(r"P\d{6}", d.get("projn") or d.get("display_title") or "")
            if pid and (pid[0] not in plans or d["docdt"] > plans[pid[0]]["docdt"]):
                plans[pid[0]] = d
        if min(d["docdt"] for d in docs) < f"{date.today().year - 2}":
            break
        start += 60
        time.sleep(1)
    return plans


def main():
    from fit import Fit
    from harvest_donors import tune
    fit, s, rows, bad = Fit(), requests.Session(), [], 0
    s.headers["User-Agent"] = UA
    today = date.today().isoformat()
    try:
        plans = newest_plans(s)
    except (requests.RequestException, ValueError) as e:
        print(f"World Bank plan list did not answer ({e}); previous file kept")
        return 2
    texts = {}
    for pid, d in sorted(plans.items()):
        if d["docdt"][:10] < f"{date.today().year - 1}-01-01":
            continue
        try:
            t = s.get(d["txturl"].replace("http://", "https://"), timeout=90)
            t.raise_for_status()
            texts[pid] = t.content.decode("utf-8", "replace")
        except requests.RequestException as e:
            bad += 1
            print("  not read:", pid, e)
        time.sleep(1)
    words = vocabulary(texts.values())
    for pid, text in texts.items():
        d, n = plans[pid], 0
        for a in parse_plan(text):
            n += 1
            a["description"] = mend(a["description"], words)
            if a["kind"] == "works" or a["method"] in ("INDV", "IC", "CDS") or not IT.search(a["description"]):
                continue
            f = tune(fit.classify(a["description"]), a["description"], a["method"])
            grade = "check" if f.tier == "non_it" and CHECK.search(a["description"]) else f.tier
            dt = a.pop("dates")
            six = dt[-6:] if len(dt) >= 6 and "Pending" in a["status"] else [""] * 6
            a.update(project_id=pid, project=re.sub(r"^JO-|\s*--.*$", "", d["projn"]), plan_date=d["docdt"][:10],
                     bid_documents_planned=six[1], opening_planned=six[2], contract_planned=six[4],
                     stage=stage_of(a["status"], dt, today), fit=grade, area=" | ".join(f.areas), plan_url=d["pdfurl"])
            rows.append(a)
        print(f"  {pid}  {d['docdt'][:10]}  {n} purchases")
    latest = {}
    for r in rows:  # the same purchase can sit in two projects' plans: keep the newer one
        if r["reference"] not in latest or r["plan_date"] > latest[r["reference"]]["plan_date"]:
            latest[r["reference"]] = r
    rows = list(latest.values())
    if bad and bad >= len(texts):
        print("too many plans could not be read; previous file kept")
        return 2
    rows.sort(key=lambda r: (r["stage"] != "not yet advertised", r["opening_planned"] or "9", r["reference"]))
    OUT.parent.mkdir(exist_ok=True)
    with open(OUT, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=COLS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    ahead = [r for r in rows if r["stage"] == "not yet advertised"]
    print(f"{len(plans)} projects, {len(rows)} IT purchases, {len(ahead)} not yet advertised -> {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
