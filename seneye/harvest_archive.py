#!/usr/bin/env python3
"""
SenEye - archive harvester for tenders published OUTSIDE JONEPS
===============================================================
Collects 2025-26 tender notices from the entities' own websites
(seneye/tender_pages.csv, made by discover_tender_pages.py):

 1. Shared government template sites (~40: .../Modules/Tenders):
    the live list + every page of /Ar/Modules/ArchivedTenders (ASP.NET paging),
    back to the cut-off date. Detail pages (description + documents) are
    opened for notices that look like IT.
 2. Every other tenders page: the live page + its Wayback Machine snapshots
    since the cut-off (web.archive.org), read with a generic extractor.

Writes seneye/data/notices.csv (one row per notice, de-duplicated) and
seneye/data/notices_sources.csv (what each source gave). Resumable: finished
sources are remembered in seneye/data/notices_progress.json.

Run from C:\\tender-monitor:
    python seneye\\harvest_archive.py --max-minutes 600
    python seneye\\harvest_archive.py --only mol.gov.jo      # test one site
Options: --since 01/01/2025   --no-wayback   --no-details   --redo
Read-only: GET pages and the same page-number clicks a visitor makes.
"""
import argparse
import csv
import json
import re
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
import urllib3
from bs4 import BeautifulSoup

urllib3.disable_warnings()
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
DATA = HERE / "data"
PAGES = HERE / "tender_pages.csv"
OUT = DATA / "notices.csv"
SRC = DATA / "notices_sources.csv"
PROGRESS = DATA / "notices_progress.json"
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HEAD = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                      "Chrome/131.0 Safari/537.36", "Accept-Language": "ar,en;q=0.8"}
DATE_RX = re.compile(r"\b(\d{1,2})\s?[/\-.]\s?(\d{1,2})\s?[/\-.]\s?(20\d\d)\b"
                     r"|\b(20\d\d)\s?[/\-.]\s?(\d{1,2})\s?[/\-.]\s?(\d{1,2})\b")
NO_RX = re.compile(r"(?:رقم|No\.?)\s*[\(\[]?\s*([\w\-/ ]{0,20}?\d+\s*[/\-]\s*20\d\d|\d{6,12}(?:-\d{2})?)", re.I)
TENDER_RX = re.compile(r"عطاء|عطاءات|مناقص|دعوة|توريد|شراء|طلب عروض|استدراج|tender|bid|rfp|rfq|supply|procure", re.I)
DOC_RX = re.compile(r"\.pdf|\.docx?|\.xlsx?|\.zip|EB_Tenders|Root_Storage|download|تحميل", re.I)
COLS = ["entity", "entity_ar", "category", "domain", "title", "tender_no", "published", "deadline", "summary",
        "url", "documents", "source", "seen_at", "fit", "areas", "on_joneps"]
_lock = threading.Lock()
_wb_lock = threading.Lock()
_wb_last = [0.0]


def log(*a):
    print(datetime.now().strftime("%H:%M:%S"), *a, flush=True)


def norm(s):
    s = (s or "").lower()
    s = re.sub("[\u064b-\u0652\u0640]", "", s)
    for a, b in (("أ", "ا"), ("إ", "ا"), ("آ", "ا"), ("ى", "ي"), ("ة", "ه")):
        s = s.replace(a, b)
    return " ".join(re.sub(r"[^\w\s]", " ", s).split())


def parse_date(txt):
    m = DATE_RX.search(txt or "")
    if not m:
        return None
    try:
        if m.group(3):
            return datetime(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        return datetime(int(m.group(4)), int(m.group(5)), int(m.group(6)))
    except ValueError:
        return None


def fmt(d):
    return d.strftime("%d/%m/%Y") if d else ""


def session():
    s = requests.Session()
    s.headers.update(HEAD)
    s.verify = False
    return s


def fetch(s, url, method="GET", data=None, tries=3):
    for i in range(tries):
        try:
            r = s.request(method, url, data=data, timeout=(15, 60))
            if r.status_code < 500:
                if not r.encoding or r.encoding.lower() == "iso-8859-1":
                    r.encoding = r.apparent_encoding
                return r
        except requests.RequestException:
            pass
        time.sleep(5 * (i + 1))
    return None


# ---------------------------------------------------------------- 1. template sites
PUB_ID = re.compile(r"lv\w*Tenders?_ctrl\d+_\w*PublishDate$", re.I)


def template_items(html, base):
    soup = BeautifulSoup(html, "lxml")
    out = []
    for p in soup.find_all(id=PUB_ID):
        pre = re.match(r"(.*_ctrl\d+_)", p["id"]).group(1)
        g = lambda suffix: (soup.find(id=re.compile(re.escape(pre) + suffix, re.I)) or BeautifulSoup("", "lxml")) \
            .get_text(" ", strip=True)
        a = p.find_parent("a", href=True)
        block = a or p.find_parent(class_=re.compile("media|news|card|item", re.I)) or p.parent.parent
        title = g(r"lblTitle$")
        if not title:
            h = block.find(["h5", "h4", "h3", "h2"])
            title = h.get_text(" ", strip=True) if h else ""
        if not title:
            link = block.find("a", href=True) if block.name != "a" else block
            title = link.get_text(" ", strip=True)[:200] if link else ""
        if not a:
            a = block.find("a", href=True)
        out.append({"title": " ".join(title.split()), "published": parse_date(p.get_text(" ", strip=True)),
                    "deadline": parse_date(g(r"\w*Expire\w*Date$")), "summary": " ".join(g(r"lblBrif$").split()),
                    "url": urljoin(base, a["href"]) if a else ""})
    return out


def template_next(html, page_no):
    """postback target of the pager link for page page_no+1 (or the '...' after the last number)"""
    soup = BeautifulSoup(html, "lxml")
    links = [a for a in soup.find_all("a", href=True) if "DataPage" in a["href"] and "__doPostBack" in a["href"]]
    want = str(page_no + 1)
    for a in links:
        if a.get_text(strip=True) == want:
            return re.search(r"__doPostBack\('([^']+)'", a["href"]).group(1)
    dots = [a for a in links if a.get_text(strip=True) in ("...", "…")]
    if dots:
        return re.search(r"__doPostBack\('([^']+)'", dots[-1]["href"]).group(1)
    return None


def hidden_fields(html):
    soup = BeautifulSoup(html, "lxml")
    return {i["name"]: i.get("value", "") for i in soup.find_all("input", type="hidden") if i.get("name")}


def harvest_template(site, since, deadline_ts, max_pages=300):
    s = session()
    base = site["root"]
    items, pages = [], 0
    for path, src in (("/Ar/Modules/Tenders", "site live"), ("/Ar/Modules/ArchivedTenders", "site archive")):
        url = base + path
        r = fetch(s, url)
        if r is None or r.status_code >= 400:
            continue
        html, page_no, seen_first = r.text, 1, set()
        while True:
            got = template_items(html, r.url)
            if not got:
                break
            key = got[0]["title"] + fmt(got[0]["published"])
            if key in seen_first:
                break  # pager went in a circle
            seen_first.add(key)
            for g in got:
                g["source"] = src
            items += got
            pages += 1
            dated = [g["published"] for g in got if g["published"]]
            if dated and max(dated) < since:
                break
            if page_no >= max_pages or (deadline_ts and time.time() > deadline_ts):
                break
            tgt = template_next(html, page_no)
            if not tgt:
                break
            form = hidden_fields(html)
            form.update({"__EVENTTARGET": tgt, "__EVENTARGUMENT": ""})
            time.sleep(0.7)
            r2 = fetch(s, url, "POST", form)
            if r2 is None or r2.status_code >= 400:
                break
            html, page_no = r2.text, page_no + 1
    return items, pages, s


def template_detail(s, url):
    r = fetch(s, url, tries=2)
    if r is None or r.status_code >= 400:
        return "", ""
    soup = BeautifulSoup(r.text, "lxml")
    main = soup.find(id=re.compile("ContentDetails", re.I)) or soup.find("main") or soup.body or soup
    for t in main(["script", "style"]):
        t.decompose()
    docs = [urljoin(r.url, a["href"]) for a in main.find_all("a", href=True)
            if re.search(r"EB_Tenders|EB_Ticker|\.pdf|\.docx?|\.xlsx?", a["href"], re.I)
            and not re.search(r"EB_Info_Page|EB_List_Page", a["href"])]
    text = " ".join(main.get_text(" ").split())
    return text[:1500], " | ".join(dict.fromkeys(docs))


# ---------------------------------------------------------------- 2. generic pages + Wayback
def generic_items(html, base):
    soup = BeautifulSoup(html, "lxml")
    for t in soup(["script", "style", "nav", "header", "footer"]):  # not <form>: ASP.NET wraps the whole page in one
        t.decompose()
    blocks = soup.find_all("tr") + soup.find_all("li") + soup.find_all("article") + soup.find_all(
        "div", class_=re.compile(r"views-row|card|item|news|tender|post|entry|media|row", re.I))
    tender_tables = set()
    for tb in soup.find_all("table"):
        head = " ".join(" ".join(x.get_text(" ").split()) for x in tb.find_all("th")[:12]) + " " + \
            " ".join(" ".join(tr.get_text(" ").split())[:300] for tr in tb.find_all("tr")[:3])
        if re.search(r"عطاء|العطاء|مناقص|tender|bid", head, re.I):
            tender_tables.add(id(tb))
    out, seen = [], set()
    for b in blocks:
        txt = " ".join(b.get_text(" ").split())
        in_tt = (b.name == "tr" and id(b.find_parent("table")) in tender_tables and not b.find("th")
                 and not b.find("table") and DATE_RX.search(txt) is not None)
        if not (12 <= len(txt) <= 900) or not (in_tt or TENDER_RX.search(txt)):
            continue
        if b.find(["tr", "li", "article"]) and b.name != "tr":
            continue  # keep the innermost block
        links = [a for a in b.find_all("a", href=True) if not a["href"].startswith(("javascript", "#", "mailto"))]
        title_a = max(links, key=lambda a: len(a.get_text(strip=True)), default=None)
        title = " ".join(title_a.get_text(" ").split()) if title_a and len(title_a.get_text(strip=True)) > 12 else ""
        if not title:
            cells = [" ".join(c.get_text(" ").split()) for c in b.find_all(["td", "th", "h2", "h3", "h4", "h5", "p"])]
            cells = [c for c in cells if not DATE_RX.fullmatch(c.strip()) and not re.fullmatch(r"[\d\s.,/-]*", c)]
            title = max(cells, key=len, default=txt) if cells else txt
        title = title[:300]
        dates = [d for d in (parse_date(m.group(0)) for m in DATE_RX.finditer(txt)) if d]
        if not in_tt and not TENDER_RX.search(title + " " + txt[:300]):
            continue
        k = norm(title)[:120]
        if k in seen or len(k) < 10:
            continue
        seen.add(k)
        no = NO_RX.search(txt)
        docs = [urljoin(base, a["href"]) for a in links if DOC_RX.search(a["href"] + a.get_text())]
        if not dates and not no and not docs:
            continue  # headers, menus and captions: a real notice has a date, a number or a document
        out.append({"title": title, "tender_no": no.group(1).strip() if no else "",
                    "published": min(dates) if dates else None, "deadline": max(dates) if len(dates) > 1 else None,
                    "summary": txt[:400] if txt != title else "",
                    "url": urljoin(base, title_a["href"]) if title_a else base, "documents": " | ".join(docs[:5])})
    return out


def wayback_get(s, url):
    with _wb_lock:  # be polite to archive.org: about one request per 1.5 s overall
        wait = 1.5 - (time.time() - _wb_last[0])
        if wait > 0:
            time.sleep(wait)
        _wb_last[0] = time.time()
    return fetch(s, url, tries=3)


def harvest_generic(site, since, use_wayback, deadline_ts, max_snapshots=40):
    s = session()
    items, n_snap = [], 0
    r = fetch(s, site["tenders_url"], tries=4)
    if r is not None and r.status_code < 400:
        for g in generic_items(r.text, r.url):
            g["source"] = "site live"
            items.append(g)
    if use_wayback:
        cdx = ("https://web.archive.org/cdx/search/cdx?output=json&filter=statuscode:200&collapse=digest"
               f"&from={since.strftime('%Y%m%d')}&url={requests.utils.quote(site['tenders_url'], safe='')}")
        c = wayback_get(s, cdx)
        rows = []
        try:
            rows = c.json()[1:] if c is not None and c.status_code == 200 and c.text.strip() else []
        except ValueError:
            rows = []
        # spread the snapshots over the period
        if len(rows) > max_snapshots:
            step = len(rows) / max_snapshots
            rows = [rows[int(i * step)] for i in range(max_snapshots)]
        for row in rows:
            if deadline_ts and time.time() > deadline_ts:
                break
            ts, orig = row[1], row[2]
            w = wayback_get(s, f"https://web.archive.org/web/{ts}id_/{orig}")
            if w is None or w.status_code >= 400:
                continue
            n_snap += 1
            for g in generic_items(w.text, orig):
                g["source"] = f"wayback {ts[:8]}"
                items.append(g)
    return items, n_snap


# ---------------------------------------------------------------- merge + classify
def load_existing():
    rows = {}
    if OUT.exists():
        for r in csv.DictReader(open(OUT, encoding="utf-8-sig")):
            rows[(r["domain"], norm(r["title"])[:120], r["published"])] = r
    return rows


def joneps_index():
    from joneps_status import harvest_files
    nos, titles = set(), set()
    for p in harvest_files():
        for r in csv.DictReader(open(p, encoding="utf-8-sig")):
            nos.add(r["tender_no"].split("-")[0])
            titles.add(norm(r["title"])[:80])
    return nos, titles


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default="01/01/2025")
    ap.add_argument("--max-minutes", type=float, default=0)
    ap.add_argument("--only", default="", help="comma-separated domains")
    ap.add_argument("--no-wayback", action="store_true")
    ap.add_argument("--no-details", action="store_true")
    ap.add_argument("--redo", action="store_true", help="harvest sources already done again")
    ap.add_argument("--threads", type=int, default=6)
    a = ap.parse_args()
    since = datetime.strptime(a.since, "%d/%m/%Y")
    t0 = time.time()
    deadline_ts = t0 + a.max_minutes * 60 if a.max_minutes else None
    DATA.mkdir(exist_ok=True)

    from fit import Fit
    fit = Fit()
    progress = json.load(open(PROGRESS, encoding="utf-8")) if PROGRESS.exists() and not a.redo else {}
    sites = []
    for r in csv.DictReader(open(PAGES, encoding="utf-8-sig")):
        if r["page_type"] in ("unreachable", "no tenders link") or not r["tenders_url"]:
            continue
        if "joneps.gov.jo" in r["tenders_url"]:
            continue  # JONEPS is harvested separately
        if a.only and r["domain"] not in a.only.split(","):
            continue
        u = urlparse(r["tenders_url"])
        r["root"] = f"{u.scheme}://{u.netloc}"
        r["kind"] = "template" if re.search(r"/modules/(archived)?tenders", r["tenders_url"], re.I) else "generic"
        sites.append(r)
    todo = [x for x in sites if x["domain"] not in progress]
    log(f"sources: {len(sites)} ({sum(x['kind'] == 'template' for x in sites)} template, "
        f"{sum(x['kind'] == 'generic' for x in sites)} other) | to do: {len(todo)} | since {a.since}")

    existing = load_existing()
    stats = []

    def work(site):
        if deadline_ts and time.time() > deadline_ts:
            return
        dom = site["domain"]
        try:
            if site["kind"] == "template":
                items, pages, s = harvest_template(site, since, deadline_ts)
                info = f"{pages} pages"
                # if the template gave nothing, fall back to the generic reader + Wayback
                if not items:
                    items, n = harvest_generic(site, since, not a.no_wayback, deadline_ts)
                    info += f", fallback generic + {n} snapshots"
                    s = None
            else:
                items, n = harvest_generic(site, since, not a.no_wayback, deadline_ts)
                info, s = f"{n} wayback snapshots", None
            kept = []
            for it in items:
                pub = it.get("published")
                if pub and pub < since:
                    continue
                f = fit.classify(it["title"], extra=it.get("summary", ""))
                if s is not None and not a.no_details and it.get("url") and f.tier in ("core", "adjacent", "peripheral"):
                    summ, docs = template_detail(s, it["url"])
                    it["summary"] = summ or it.get("summary", "")
                    it["documents"] = docs
                    f = fit.classify(it["title"], extra=it["summary"])
                    time.sleep(0.5)
                kept.append({"entity": site["entity_en"], "entity_ar": site["entity_ar"], "category": site["category"],
                             "domain": dom, "title": it["title"], "tender_no": it.get("tender_no", ""),
                             "published": fmt(pub), "deadline": fmt(it.get("deadline")),
                             "summary": (it.get("summary") or "")[:1500], "url": it.get("url", ""),
                             "documents": it.get("documents", ""), "source": it["source"],
                             "seen_at": datetime.now().strftime("%d/%m/%Y"), "fit": f.tier,
                             "areas": " | ".join(f.areas)})
            with _lock:
                new = 0
                for k in kept:
                    key = (k["domain"], norm(k["title"])[:120], k["published"])
                    if key not in existing:
                        new += 1
                    existing[key] = {**existing.get(key, {}), **k}
                progress[dom] = {"done": datetime.now().isoformat(timespec="seconds"), "items": len(kept), "info": info}
                json.dump(progress, open(PROGRESS, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
                stats.append({"domain": dom, "entity": site["entity_en"], "kind": site["kind"], "notices": len(kept),
                              "new": new, "it_notices": sum(k["fit"] in ("core", "adjacent") for k in kept), "info": info})
                save(existing)
            log(f"{dom:28} {site['kind']:8} {len(kept):5} notices ({new} new) | {info}")
        except Exception as e:
            log(f"{dom:28} ERROR {str(e)[:150]}")
            traceback.print_exc(limit=1)

    with ThreadPoolExecutor(a.threads) as ex:
        list(ex.map(work, todo))

    # mark notices that are also on JONEPS (same tender number or same title)
    nos, titles = joneps_index()
    for r in existing.values():
        no = re.sub(r"\D", "", r.get("tender_no", ""))[:10]
        r["on_joneps"] = "yes" if (len(no) == 10 and no in nos) or norm(r["title"])[:80] in titles else ""
    save(existing)
    new_src = not SRC.exists()
    with open(SRC, "a", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, ["domain", "entity", "kind", "notices", "new", "it_notices", "info"])
        if new_src:
            w.writeheader()
        w.writerows(stats)
    rows = list(existing.values())
    from collections import Counter
    log(f"done in {round((time.time() - t0) / 60, 1)} min | notices: {len(rows)} | by fit: "
        f"{dict(Counter(r['fit'] for r in rows))} | not on JONEPS: {sum(not r.get('on_joneps') for r in rows)}"
        f" | sources left: {len([x for x in sites if x['domain'] not in progress])}")


def save(existing):
    tmp = OUT.with_suffix(".tmp")
    rows = sorted(existing.values(), key=lambda r: (r.get("domain", ""), r.get("published", "")[-4:],
                                                    r.get("published", "")[3:5], r.get("published", "")[:2]))
    with open(tmp, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, COLS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    tmp.replace(OUT)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nstopped - run again to continue (finished sources are skipped)")
