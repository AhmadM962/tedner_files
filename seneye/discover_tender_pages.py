#!/usr/bin/env python3
"""
SenEye - find the tenders page of every public entity
=====================================================
Reads seneye/public_entities.csv (category, entity_ar, entity_en, domain),
opens each entity's homepage, finds links that look like a tenders /
procurement page (عطاءات, مناقصات, مشتريات, tenders, bids ...), opens the best
one and checks whether it really lists tenders.

Writes seneye/tender_pages.csv:
  entity, domain, site_status, tenders_url, page_type, signals, sample
page_type:
  tender list        the page shows tender rows (numbers, deadlines, files)
  link only          a tenders link exists but the page shows no rows
                     (empty right now, JavaScript-built, or a menu page)
  no tenders link    the homepage has no tenders / procurement link
  unreachable        the site did not answer from this machine (some, like
                     jaf.mil.jo, only answer from Jordanian connections -
                     run it from your PC)

Run from C:\\tender-monitor:   python seneye\\discover_tender_pages.py
Read-only: only GET requests to public pages.
"""
import csv
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
import urllib3

urllib3.disable_warnings()
from bs4 import BeautifulSoup

HERE = Path(__file__).resolve().parent
IN = HERE / "public_entities.csv"
OUT = HERE / "tender_pages.csv"
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

LINK_RX = re.compile(r"عطاء|عطاءات|العطاءات|مناقص|المشتريات|مشتريات|الشراء|طرح|tender|bid|procure|purchas|rfp|rfq",
                     re.I)
BAD_RX = re.compile(r"facebook|twitter|instagram|youtube|linkedin|whatsapp|mailto:|tel:|javascript:void|\.jpg|\.png", re.I)
# rows on a tender list: a deadline-like date, a tender number, a document
DATE_RX = re.compile(r"\b\d{1,2}[/-]\d{1,2}[/-]20\d\d\b|\b20\d\d[/-]\d{1,2}[/-]\d{1,2}\b")
NUM_RX = re.compile(r"(?:عطاء|مناقصة|رقم)\s*(?:رقم)?\s*[\(\[]?\s*[\w/\-]*\d+\s*/\s*20\d\d|\b\d{1,4}\s*/\s*20\d\d\b")
DOC_RX = re.compile(r"\.pdf|\.docx?|تحميل|download|شراء نسخة", re.I)
HEAD = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                      "Chrome/131.0 Safari/537.36",
        "Accept-Language": "ar,en;q=0.8"}


def get(url):
    try:
        r = requests.get(url, headers=HEAD, timeout=(10, 25), allow_redirects=True)
    except requests.exceptions.SSLError:
        # several .gov.jo / .mil.jo sites send an incomplete certificate chain that
        # browsers repair but Python does not; these are public read-only pages
        r = requests.get(url, headers=HEAD, timeout=(10, 25), allow_redirects=True, verify=False)
    r.encoding = r.apparent_encoding if not r.encoding or r.encoding.lower() == "iso-8859-1" else r.encoding
    return r


def score_link(text, href):
    t = (text + " " + href).lower()
    s = 0
    for w, p in (("عطاءات", 6), ("العطاءات", 6), ("tenders", 6), ("مناقصات", 5), ("bidding", 5), ("عطاء", 3),
                 ("المشتريات", 3), ("procurement", 3), ("purchas", 2), ("bid", 2), ("طرح", 1)):
        if w in t:
            s += p
    if re.search(r"نتائج|احال|award|result|archive|ارشيف", t):
        s -= 2  # prefer the open list over results / archives
    return s


def page_signals(html):
    soup = BeautifulSoup(html, "lxml")
    for t in soup(["script", "style", "nav", "header", "footer"]):
        t.decompose()
    text = soup.get_text("\n")
    rows = [tr for tr in soup.find_all("tr") if len(tr.find_all("td")) >= 2]
    dates = len(DATE_RX.findall(text))
    nums = len(NUM_RX.findall(text))
    docs = len([a for a in soup.find_all("a", href=True) if DOC_RX.search(a["href"] + a.get_text())])
    lines = [" ".join(l.split()) for l in text.split("\n")]
    sample = next((l for l in lines if 15 < len(l) < 160 and re.search(r"عطاء|توريد|شراء|tender|supply", l, re.I)
                   and (DATE_RX.search(l) or NUM_RX.search(l) or re.search(r"توريد|شراء|تقديم", l))), "")
    return {"rows": len(rows), "dates": dates, "numbers": nums, "docs": docs, "sample": sample[:150]}


def check(ent):
    dom = ent["domain"].strip()
    res = dict(ent, site_status="", tenders_url="", page_type="", signals="", sample="")
    home = None
    for base in (f"https://{dom}", f"https://www.{dom}", f"http://{dom}", f"http://www.{dom}"):
        try:
            r = get(base)
            if r.status_code < 400 and len(r.text) > 500:
                home = r
                break
        except Exception:
            continue
    if home is None:
        res.update(site_status="unreachable", page_type="unreachable")
        return res
    res["site_status"] = f"ok {urlparse(home.url).netloc}"

    # a page that is already a tender list (e.g. jafdop /Home/Bidding given directly)
    soup = BeautifulSoup(home.text, "lxml")
    cands = {}
    for a in soup.find_all("a", href=True):
        href, text = a["href"].strip(), " ".join(a.get_text(" ").split())[:80]
        if BAD_RX.search(href) or not LINK_RX.search(text + " " + href):
            continue
        url = urljoin(home.url, href)
        if urlparse(url).scheme not in ("http", "https"):
            continue
        s = score_link(text, href)
        if s > 0 and (url not in cands or cands[url][0] < s):
            cands[url] = (s, text)
    if not cands:
        res["page_type"] = "no tenders link"
        return res
    best = sorted(cands.items(), key=lambda kv: -kv[1][0])[:3]
    tried = []
    for url, (s, text) in best:
        try:
            r = get(url)
            sig = page_signals(r.text) if r.status_code < 400 else None
        except Exception:
            sig = None
        tried.append((url, text, sig))
        if sig and (sig["dates"] >= 2 or sig["numbers"] >= 2) and (sig["rows"] >= 2 or sig["docs"] >= 2):
            break
    url, text, sig = max(tried, key=lambda t: (t[2] or {}).get("dates", -1) + (t[2] or {}).get("numbers", -1))
    res["tenders_url"] = url
    if sig:
        res["signals"] = f"rows {sig['rows']}, dates {sig['dates']}, numbers {sig['numbers']}, docs {sig['docs']}"
        res["sample"] = sig["sample"]
        listed = (sig["dates"] >= 2 or sig["numbers"] >= 2) and (sig["rows"] >= 2 or sig["docs"] >= 2)
        res["page_type"] = "tender list" if listed else "link only"
    else:
        res["page_type"] = "link only (page did not open)"
    return res


def main():
    ents, seen = [], set()
    for r in csv.DictReader(open(IN, encoding="utf-8-sig")):
        d = r["domain"].strip().lower()
        if d and d not in seen:
            seen.add(d)
            ents.append(r)
    t0 = time.time()
    with ThreadPoolExecutor(12) as ex:
        out = list(ex.map(check, ents))
    cols = ["category", "entity_ar", "entity_en", "domain", "site_status", "page_type", "tenders_url", "signals",
            "sample"]
    with open(OUT, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(out)
    from collections import Counter
    print(f"{len(out)} entities in {round(time.time() - t0)} s: {dict(Counter(r['page_type'] for r in out))}")
    print(f"written to {OUT}")


if __name__ == "__main__":
    main()
