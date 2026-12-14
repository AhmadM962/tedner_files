"""SenEye phase 4 - donor-funded procurement for Jordan.

Sources (official public APIs, read-only, no login):
  World Bank  search.worldbank.org/api/v2/procnotices?project_ctry_name=Jordan
              (the *_exact country filters are silently ignored - this one works)
              bid invitations, expressions of interest, contract awards with every bidder's price
  TED (EU)    api.ted.europa.eu/v3/notices/search, place-of-performance = JOR
              EU-funded / EU-agency tenders performed in Jordan (GIZ, AFD, EU delegations...)
Not covered: UNGM and EBRD's e-procurement portal refuse automated access (HTTP 403);
EBRD's notices page is rendered in the browser with no data feed. Use their e-mail alerts.

  python seneye\\harvest_donors.py

Outputs (seneye/donors/):
  notices.csv   one row per notice: source, type, dates, title, project, implementing entity
                (mapped to accounts.csv via donor_entities.csv), fit, open/closed, award summary
  bids.csv      World Bank awards: every evaluated bidder with price, winner flag
"""
import csv
import json
import re
import sys
import time
from collections import Counter
from datetime import date, datetime
from pathlib import Path

import requests
from bs4 import BeautifulSoup

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from fit import Fit  # noqa: E402

OUT = HERE / "donors"
UA = "SenEye public-data monitor (python-requests)"
SINCE = "2023-01-01"
WB = "https://search.worldbank.org/api/v2/procnotices"
TED = "https://api.ted.europa.eu/v3/notices/search"

# implementing agency (English, as donors write it) -> JONEPS entity code; edit donor_entities.csv to extend
DEFAULT_MAP = [
    # beneficiaries that donor-funded purchases name in the title (checked before the implementing agency)
    (r"audit bureau", "040100000"),
    (r"securities commission|\bjsc\b", "814300000"),
    (r"geographic cent", "090100000"),
    (r"ministry of justice|\bmoj\b", "110100000"),
    (r"lands and survey|\bdls\b", "150400000"),
    (r"cyber ?security cent|\bncsc\b", "150500001"),
    (r"civil status|passports|\bcspd\b", "100200000"),
    (r"department of statistics|\bdos\b", "170200000"),
    (r"government (procurement|tenders) department|\bgpd\b|\bgtd\b", "150500000"),
    (r"planning.*international cooperation|mopic", "170100000"),
    (r"digital.*economy|modee", "320100000"),
    (r"ministry of education|\bmoe\b", "250100000"),
    (r"ministry of agriculture", "220100000"),
    (r"water authority", "810200000"),
    (r"miyahuna", "816100000"),
    (r"yarmouk water", "817200000"),
    (r"aqaba water", "816200000"),
    (r"jordan valley authority", "230200000"),
    (r"ministry of water", "230100000"),
    (r"industry and trade|industry development fund", "160100000"),
    (r"cities and villages development bank|cvdb", "312000000"),
    (r"national aid fund", "812000000"),
    (r"ministry of environment", "240100000"),
    (r"social development|\bmosd\b", "280100000"),
    (r"ministry of labou?r", "290100000"),
    (r"ministry of health", "270100000"),
    (r"local administration|municipal affairs", "190100000"),
    (r"energy and mineral", "200100000"),
    (r"ministry of youth", "50300000"),
]
# English non-IT work that trips the generic "network"/"system" words
NOISE = re.compile(r"water|wastewater|sewer|sanitation|irrigation|drainage|road|bridge|school construction|"
                   r"rehabilitation of .*(building|school|network)|civil works|hydraulic|pipeline|reservoir|"
                   r"livestock|veterinar|seeds|fertili|tertiary networks|secondary and tertiary|restructuring for main", re.I)
INDIVIDUAL = re.compile(r"individual consultant|^\s*hiring\b|specialist$|^\s*(recruitment|hiring) of (an?|the) ", re.I)


def tune(f, title, method):
    """Donor notices: drop water/civil works and one-person consultant hires from IT scope."""
    if f.tier in ("core", "adjacent") and not f.partner_brands:
        if NOISE.search(title) or (f.tier == "adjacent" and f.score <= 35):
            f.tier, f.score, f.reason = "non_it", 0, "donor noise filter"
        elif INDIVIDUAL.search(title) or "individual" in (method or "").lower():
            f.tier, f.score, f.reason = "peripheral", 15, "individual consultant hire"
    return f


GROUPS = {"GO": "Goods", "CS": "Consulting", "CW": "Works", "NC": "Non-consulting services"}


def log(*a):
    print(datetime.now().strftime("%H:%M:%S"), *a, flush=True)


def wb_date(s):
    for f in ("%d-%b-%Y", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d", "%Y/%m/%d"):
        try:
            return datetime.strptime((s or "").strip()[:20], f).date()
        except ValueError:
            pass
    return None


def load_map():
    p = HERE / "donor_entities.csv"
    if not p.exists():
        with open(p, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh)
            w.writerow(["pattern", "entity_code", "note"])
            for pat, code in DEFAULT_MAP:
                w.writerow([pat, code, ""])
    rows = list(csv.DictReader(open(p, encoding="utf-8-sig")))
    return [(re.compile(r["pattern"], re.I), r["entity_code"]) for r in rows if r.get("pattern")]


# ---------------------------------------------------------------- World Bank
def wb_fetch(s):
    out, os_ = [], 0
    while True:
        for attempt in range(3):
            try:
                j = s.get(WB, params={"format": "json", "rows": 500, "os": os_, "project_ctry_name": "Jordan"},
                          timeout=90).json()
                break
            except Exception as e:
                log("  WB retry", e)
                time.sleep(5)
        else:
            raise RuntimeError("World Bank API not reachable")
        docs = j.get("procnotices") or []
        out += docs
        os_ += len(docs)
        if not docs or os_ >= int(j.get("total", 0)):
            return out


MONEY = re.compile(r"^([A-Z]{3})\s*([\d,]+(?:\.\d+)?)$")


def wb_award(text):
    """Parse a contract award: winner(s), signed price, and every evaluated bidder's price."""
    lines = [l.strip() for l in BeautifulSoup(text or "", "html.parser").get_text("\n").split("\n") if l.strip()]
    bidders, section, cur = [], None, None
    signed = None
    for i, l in enumerate(lines):
        if re.match(r"Awarded Bidder", l, re.I):
            section = "won"
            continue
        if re.match(r"(Evaluated|Rejected) Bidder", l, re.I):
            section = "lost" if l.lower().startswith("evaluated") else "rejected"
            continue
        if section and re.search(r"\(\d{5,}\)\s*$", l):  # "COMPANY NAME (1104427)"
            cur = {"bidder": re.sub(r"\s*\(\d+\)\s*$", "", l), "result": section, "country": "",
                   "bid_price": "", "evaluated_price": "", "signed_price": "", "currency": ""}
            bidders.append(cur)
            continue
        if cur is None:
            continue
        if l.startswith("Country:"):
            cur["country"] = l.split(":", 1)[1].strip()
        for key, label in (("bid_price", "Bid Price at Opening"), ("evaluated_price", "Evaluated Bid Price"),
                           ("signed_price", "Signed Contract price")):
            if l.lower().startswith(label.lower()) and i + 1 < len(lines):
                m = MONEY.match(lines[i + 1].replace(" ", " "))
                if m:
                    cur["currency"], cur[key] = m.group(1), m.group(2).replace(",", "")
                    if key == "signed_price" and cur["result"] == "won":
                        signed = (m.group(1), float(cur[key]))
    return bidders, signed


def wb_rows(docs, fit, emap):
    proj_org = {}
    for d in docs:  # implementing agency per project, from the notices that name it
        if d.get("contact_organization"):
            proj_org.setdefault(d["project_id"], Counter())[d["contact_organization"].strip()] += 1
    rows, bids = [], []
    today = date.today()
    for d in docs:
        pub = wb_date(d.get("noticedate"))
        if not pub or pub.isoformat() < SINCE:
            continue
        org = (d.get("contact_organization") or "").strip()
        if not org and d["project_id"] in proj_org:
            org = proj_org[d["project_id"]].most_common(1)[0][0]
        title = d.get("bid_description") or d.get("project_name", "")
        # the entity named in the title (who the purchase is for) beats the project's implementing agency
        code = next((c for rx, c in emap if rx.search(title)), "") or \
            next((c for rx, c in emap if rx.search(org)), "")
        f = tune(fit.classify(title, extra=GROUPS.get(d.get("procurement_group") or "", "")), title,
                 d.get("procurement_method_name", ""))
        dl = wb_date(d.get("submission_deadline_date"))
        ntype = d.get("notice_type", "")
        award, winners = "", ""
        if ntype == "Contract Award":
            bl, signed = wb_award(d.get("notice_text"))
            winners = " | ".join(dict.fromkeys(b["bidder"] for b in bl if b["result"] == "won"))
            if signed:
                award = f"{signed[0]} {signed[1]:,.0f}"
            for b in bl:
                bids.append({"notice_id": d["id"], "published": pub.isoformat(), "title": title,
                             "project_id": d["project_id"], "entity_code": code, "fit": f.tier, **b})
        rows.append({
            "source": "World Bank", "notice_id": d["id"], "notice_type": ntype,
            "published": pub.isoformat(), "deadline": dl.isoformat() if dl else "",
            "open": "yes" if dl and dl >= today and ntype != "Contract Award" else "",
            "title": title, "reference": d.get("bid_reference_no", ""),
            "category": GROUPS.get(d.get("procurement_group") or "", ""),
            "method": d.get("procurement_method_name", ""),
            "project_id": d["project_id"], "project": d.get("project_name", ""),
            "implementing_agency": org, "buyer": "", "entity_code": code,
            "fit": f.tier, "fit_score": f.score, "area": f.areas[0] if f.areas else "",
            "partner_brands": " | ".join(f.partner_brands), "winners": winners, "award": award,
            "url": f"https://projects.worldbank.org/en/projects-operations/procurement-detail/{d['id']}",
        })
    return rows, bids


# ---------------------------------------------------------------- TED
TED_FIELDS = ["publication-number", "notice-title", "publication-date", "buyer-name", "notice-type",
              "classification-cpv", "deadline-receipt-tender-date-lot"]
IT_CPV = ("30", "32", "48", "72", "5131", "5132", "5161", "5162", "79342")  # computers, telecom, software, IT services


def first_lang(v):
    if isinstance(v, dict):
        v = v.get("eng") or v.get("ENG") or next(iter(v.values()), "")
    if isinstance(v, list):
        v = v[0] if v else ""
    return str(v or "")


def ted_rows(s, fit, emap):
    rows, page = [], 1
    q = f"place-of-performance IN (JOR) AND publication-date>={SINCE.replace('-', '')}"
    today = date.today()
    while True:
        r = s.post(TED, json={"query": q, "fields": TED_FIELDS, "limit": 100, "page": page}, timeout=90)
        r.raise_for_status()
        j = r.json()
        ns = j.get("notices") or []
        for n in ns:
            title = first_lang(n.get("notice-title"))
            title = re.sub(r"^[^:]{0,60}:\s*", "", title)  # "Jordan-Amman: ..." -> "..."
            buyer = first_lang(n.get("buyer-name"))
            cpv = n.get("classification-cpv") or []
            it_cpv = any(str(c).startswith(IT_CPV) for c in cpv)
            f = tune(fit.classify(title, extra="IT services software" if it_cpv else ""), title, "")
            pub = (n.get("publication-date") or "")[:10]
            dls = n.get("deadline-receipt-tender-date-lot") or []
            dl = min((str(x)[:10] for x in dls), default="") if isinstance(dls, list) else str(dls)[:10]
            ntype = n.get("notice-type", "")
            no = n["publication-number"]
            rows.append({
                "source": "TED (EU)", "notice_id": no,
                "notice_type": "Contract Award" if ntype.startswith("can") else
                               ("Prior information" if ntype.startswith("pin") else "Invitation for Bids"),
                "published": pub, "deadline": dl,
                "open": "yes" if dl and dl >= today.isoformat() and not ntype.startswith("can") else "",
                "title": title, "reference": "", "category": "IT (CPV)" if it_cpv else "",
                "method": ntype, "project_id": "", "project": "", "implementing_agency": "",
                "buyer": buyer, "entity_code": next((c for rx, c in emap if rx.search(title)), ""),
                "fit": f.tier, "fit_score": f.score, "area": f.areas[0] if f.areas else "",
                "partner_brands": " | ".join(f.partner_brands), "winners": "", "award": "",
                "url": f"https://ted.europa.eu/en/notice/-/detail/{no}",
            })
        if len(ns) < 100:
            return rows
        page += 1
        time.sleep(1)


def main():
    OUT.mkdir(exist_ok=True)
    s = requests.Session()
    s.headers["User-Agent"] = UA
    fit, emap = Fit(), load_map()
    accounts = {a["entity_code"]: a for a in csv.DictReader(open(HERE / "accounts.csv", encoding="utf-8-sig"))}

    rows, bids = [], []
    try:
        docs = wb_fetch(s)
        r, b = wb_rows(docs, fit, emap)
        rows += r
        bids += b
        log(f"World Bank: {len(docs)} Jordan notices, {len(r)} since {SINCE}, {len(b)} bidder lines")
    except Exception as e:
        log("World Bank failed:", e)
    try:
        r = ted_rows(s, fit, emap)
        rows += r
        log(f"TED: {len(r)} notices performed in Jordan since {SINCE}")
    except Exception as e:
        log("TED failed:", e)
    if not rows:
        log("no donor data fetched - keeping previous outputs")
        sys.exit(4)

    for r in rows:
        a = accounts.get(r["entity_code"], {})
        r["entity"] = a.get("entity_name", "")
        r["account_manager"] = a.get("account_manager", "")
    cols = ["source", "notice_id", "notice_type", "published", "deadline", "open", "title", "reference", "category",
            "method", "project_id", "project", "implementing_agency", "buyer", "entity_code", "entity",
            "account_manager", "fit", "fit_score", "area", "partner_brands", "winners", "award", "url"]
    rows.sort(key=lambda r: r["published"], reverse=True)
    with open(OUT / "notices.csv", "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    bcols = ["notice_id", "published", "title", "project_id", "entity_code", "fit", "bidder", "result", "country",
             "currency", "bid_price", "evaluated_price", "signed_price"]
    with open(OUT / "bids.csv", "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=bcols, extrasaction="ignore")
        w.writeheader()
        w.writerows(bids)
    log(f"done | notices {len(rows)} by fit {dict(Counter(r['fit'] for r in rows))} | open now "
        f"{sum(r['open'] == 'yes' for r in rows)} | mapped to an entity {sum(bool(r['entity_code']) for r in rows)}")


if __name__ == "__main__":
    main()
