#!/usr/bin/env python3
"""
SenEye - award & document harvester (stage 2: PARSE, offline)
=============================================================
Reads seneye/raw/ (made by harvest_awards.py) and writes seneye/data/:

  bids.csv          one row per bidder per tender (opening results): who bid, offered total
  awards.csv        one row per awarded item (final decision): winner, amount,
                    manufacturer, product/model, reason, decision date
  awards_initial.csv  same from the initial-award JSON (when no final decision yet)
  documents.csv     one row per downloaded document: brands named, brand-locked
                    ("must be"/no "or equivalent"), contract term, scanned (no text)
  parse_report.txt  coverage + anything that failed to parse

Safe to re-run any time; it never contacts JONEPS.
    python seneye\\parse_awards.py
"""
import csv
import json
import re
import sys
from collections import Counter
from pathlib import Path

from bs4 import BeautifulSoup

HERE = Path(__file__).resolve().parent
RAW, OUT = HERE / "raw", HERE / "data"
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

BRANDS = {
    "Fortinet": r"fortinet|fortigate|forti(?:analyzer|manager|mail|web|client|edr|siem|sandbox|switch|ap)|فورتي",
    "Palo Alto": r"palo ?alto|\bpan-|prisma|cortex xdr|بالو ?التو",
    "Cisco": r"\bcisco\b|سيسكو|meraki",
    "Check Point": r"check ?point",
    "Sophos": r"sophos|سوفوس",
    "Juniper": r"juniper",
    "Huawei": r"huawei|هواوي",
    "Aruba/HPE": r"\baruba\b|\bhpe\b|hewlett",
    "Dell": r"\bdell\b|vxrail|poweredge|powerstore|powerscale|data ?domain",
    "Lenovo": r"lenovo|thinksystem",
    "IBM": r"\bibm\b|\bdb2\b",
    "Oracle": r"oracle|weblogic|اوراكل|أوراكل",
    "Microsoft": r"microsoft|windows server|\bazure\b|office ?365|m365|مايكروسوفت",
    "VMware": r"vmware|vsphere|vcenter|\bvsan\b",
    "Red Hat": r"red ?hat|\brhel\b",
    "Nutanix": r"nutanix",
    "Veeam": r"veeam",
    "Commvault": r"commvault",
    "Trend Micro": r"trend ?micro|deep security|apex one|vision one",
    "Kaspersky": r"kaspersky|كاسبرسكي",
    "Symantec/Broadcom": r"symantec|broadcom",
    "CrowdStrike": r"crowdstrike",
    "Forcepoint": r"forcepoint",
    "F5": r"\bf5\b|big-?ip",
    "Imperva": r"imperva",
    "Splunk": r"splunk",
    "IBM QRadar": r"qradar",
    "Citrix": r"citrix|netscaler",
    "AWS": r"\baws\b|amazon web services",
}
BRAND_RX = {b: re.compile(p, re.I) for b, p in BRANDS.items()}
EQUIV_RX = re.compile(r"or equivalent|equivalent or better|او ما يعادل|أو ما يعادل|او ما يكافئ|أو ما يكافئ|او مايعادل|ما يعادله|مكافئ", re.I)
MUST_RX = re.compile(r"must be from|shall be from|يجب ان تكون من|يجب أن تكون من|من نوع|من انتاج|من إنتاج", re.I)
TERM_RX = re.compile(
    r"(?:لمد[ةه]|لفتر[ةه]|مد[ةه] (?:العقد|الاشتراك|الترخيص|الدعم))\s*(?:\(?\s*(\d+)\s*\)?\s*)?"
    r"(سن[ةه] واحد[ةه]|سن[ةه]|عام واحد|عام|سنتين|عامين|ثلاث سنوات|ثلاثة اعوام|ثلاثة أعوام|اربع سنوات|خمس سنوات|سنوات|اعوام|أعوام|شهر|اشهر|أشهر)"
    r"|(\d+)\s*-?\s*(?:years?|yrs?)\b|(\d+)\s*(?:months?)\b", re.I)
WORD_YEARS = {"سنه واحده": 1, "سنة واحدة": 1, "سنه": 1, "سنة": 1, "عام واحد": 1, "عام": 1, "سنتين": 2, "عامين": 2,
              "ثلاث سنوات": 3, "ثلاثة اعوام": 3, "ثلاثة أعوام": 3, "اربع سنوات": 4, "خمس سنوات": 5}


def text_of(html):
    s = BeautifulSoup(html, "lxml")
    for x in s(["script", "style"]):
        x.decompose()
    return re.sub(r"\s+", " ", s.get_text(" ")).strip()


def num(s):
    try:
        return float(str(s).replace(",", ""))
    except Exception:
        return None


def term_months(text):
    """Contract/licence term in months, or None. Picks the most frequent."""
    found = []
    for m in TERM_RX.finditer(text):
        n_ar, unit, n_yr, n_mo = m.group(1), m.group(2), m.group(3), m.group(4)
        if n_yr:
            found.append(int(n_yr) * 12)
        elif n_mo:
            found.append(int(n_mo))
        elif unit:
            u = unit.replace("ة", "ه")
            if "شهر" in u:
                if n_ar:
                    found.append(int(n_ar))
            elif n_ar and u in ("سنوات", "اعوام", "أعوام", "سنه", "عام"):
                found.append(int(n_ar) * 12)
            else:
                for w, y in WORD_YEARS.items():
                    if unit.replace("ة", "ه") == w.replace("ة", "ه"):
                        found.append(y * 12)
                        break
    found = [f for f in found if 1 <= f <= 120]
    return Counter(found).most_common(1)[0][0] if found else None


# ---------------------------------------------------------------- table helpers
def soup_of(html):
    s = BeautifulSoup(html, "lxml")
    for x in s(["script", "style"]):
        x.decompose()
    return s


def cell(c):
    return " ".join(c.get_text(" ").replace("\xa0", " ").split())


def money(v):
    m = re.search(r"-?[\d,]+(?:\.\d+)?", v or "")
    return num(m.group(0)) if m else ""


def own_rows(table):
    """<tr>s that belong to this table (not to a nested one), through <tbody>."""
    return [tr for tr in table.find_all("tr") if tr.find_parent("table") is table]


def header_table(table):
    """Rows of a table with one <th> header row -> list of dicts."""
    rows = own_rows(table)
    if not rows:
        return []
    head = [cell(c) for c in rows[0].find_all(["th", "td"]) if c.find_parent("tr") is rows[0]]
    out = []
    for tr in rows[1:]:
        tds = [c for c in tr.find_all("td") if c.find_parent("tr") is tr]
        if len(tds) == len(head):
            out.append(dict(zip(head, (cell(c) for c in tds))))
    return out


def split_bidder(v):
    m = re.match(r"\[(\d+)\]\s*(.*)", v or "")
    return (m.group(1), m.group(2).strip()) if m else ("", (v or "").strip())


# ---------------------------------------------------------------- opening results
def parse_open(html, no):
    """Bidders (one row each) and per-item offered prices."""
    s = soup_of(html)
    bids, items = [], []
    for t in s.find_all("table"):
        heads = [cell(c) for c in t.find_all("th")]
        if "اسم المناقص" in heads and any("جمالي السعر المقدم" in h for h in heads):
            for r in header_table(t):
                bno, bname = split_bidder(r.get("اسم المناقص"))
                total_key = next(k for k in r if "جمالي السعر المقدم" in k)
                elig = next((v for k, v in r.items() if "الأهلية" in k or "الاهلية" in k), "")
                bids.append({"tender_no": no, "bidder_no": bno, "bidder": bname,
                             "offered_total": money(r[total_key]),
                             "submitted": r.get("تاريخ الايداع", ""),
                             "bid_bond": money(r.get("كفالة الدخول", "")),
                             "eligibility": elig})
        elif "رمز التصنيف" in heads and "سعر الوحدة الصافي" in heads:
            for r in header_table(t):
                bno, bname = split_bidder(r.get("اسم المناقص"))
                items.append({"tender_no": no, "item": r.get("رقم المادة", ""), "unspsc": r.get("رمز التصنيف", ""),
                              "bidder_no": bno, "bidder": bname,
                              "unit_price_net": money(r.get("سعر الوحدة الصافي", "")),
                              "unit_price_incl_tax": money(r.get("سعر الوحدة الصافي شامل الضريبة", "")),
                              "quantity": money(r.get("الكمية المدفوعة", ""))})
    return bids, items


# ---------------------------------------------------------------- technical evaluation (award tab)
def parse_tech_eval(html, no):
    s = soup_of(html)
    out = []
    for t in s.find_all("table"):
        heads = [cell(c) for c in t.find_all("th")]
        if "اسم المناقص" in heads and any("التقييم الفني" in h for h in heads):
            for r in header_table(t):
                bno, bname = split_bidder(r.get("اسم المناقص"))
                res = next((v for k, v in r.items() if "نتائج التقييم الفني" in k), "")
                score = next((v for k, v in r.items() if "العلامة الفنية" in k), "")
                out.append({"tender_no": no, "bidder_no": bno, "bidder": bname,
                            "technical_result": res, "technical_score": money(score)})
    return out


# ---------------------------------------------------------------- final decision
def parse_decision(html, no, dec):
    """One row per awarded item. Each supplier block = a key/value table
    (رقم المناقص, اسم المناقص, ...) followed by an items table whose 3 header
    rows mean every item spans 3 data rows:
      1: item, UNSPSC, unit, extra qty, discount, awarded qty, total, reason
      2: offer no, spec, tax/unit, transport, unit price, unit price incl tax
      3: manufacturer, country, validity, product name/description"""
    s = soup_of(html)
    date, entity = "", ""
    for th in s.find_all("th"):
        k = cell(th)
        td = th.find_next_sibling("td")
        if td is None:
            continue
        if not date and "تاريخ نشر قرار" in k:
            date = cell(td)[:10]
        if not entity and k == "الجهة المستفيدة":
            entity = cell(td)
    rows, supplier = [], None
    for t in s.find_all("table"):
        ths = [cell(c) for c in t.find_all("th")]
        if "رقم المناقص" in ths and "اسم المناقص" in ths and len(own_rows(t)) <= 6:
            kv = {}
            for th in t.find_all("th"):
                td = th.find_next_sibling("td")
                if td is not None:
                    kv[cell(th)] = cell(td)
            supplier = (kv.get("رقم المناقص", ""), kv.get("اسم المناقص", ""))
        elif "رمز UNSPSC" in ths and "الشركة الصانعة" in ths and supplier:
            data = [tr for tr in own_rows(t) if tr.find("td") and not tr.find("th")]
            for i in range(0, len(data) - 2, 3):
                a, b, c = ([cell(x) for x in tr.find_all("td") if x.find_parent("tr") is tr] for tr in data[i:i + 3])
                g = lambda lst, j: lst[j] if len(lst) > j else ""
                rows.append({
                    "tender_no": no, "decision_no": dec, "decision_date": date, "beneficiary": entity,
                    "winner_no": supplier[0], "winner": supplier[1],
                    "item": g(a, 0), "unspsc": g(a, 1), "quantity": money(g(a, 5)),
                    "awarded_total": money(g(a, 6)), "reason": g(a, 7),
                    "unit_price": money(g(b, 4)), "spec": g(b, 1)[:200],
                    "manufacturer": g(c, 0), "country": g(c, 1), "product": g(c, 3)[:200],
                })
    return rows


# ---------------------------------------------------------------- initial award JSON
def parse_init(text, no, init_no):
    try:
        data = json.loads(text)
    except Exception:
        return []
    rows = []
    for x in data.get("list") or []:
        rows.append({"tender_no": no, "initial_no": init_no,
                     "bidder_no": x.get("ncNo", ""), "bidder": (x.get("suplrNm") or "").strip(),
                     "awarded_total": x.get("totlPrc", ""), "offered_total": x.get("totlSubmPrc", ""),
                     "unit_price": x.get("unitPrc", ""), "product": (x.get("tradeNm") or "").strip(),
                     "manufacturer": (x.get("manufctNm") or "").strip(), "reason_code": x.get("awrdReson", "")})
    return rows


# ---------------------------------------------------------------- documents
def pdf_text(path):
    try:
        from pypdf import PdfReader
    except ImportError:
        return None
    try:
        return "\n".join((p.extract_text() or "") for p in PdfReader(str(path)).pages)
    except Exception:
        return ""


def docx_text(path):
    import zipfile
    try:
        with zipfile.ZipFile(path) as z:
            xml = z.read("word/document.xml").decode("utf-8", "replace")
        return re.sub(r"<[^>]+>", " ", xml.replace("</w:p>", "\n"))
    except Exception:
        return ""


def parse_doc(path, no, title=""):
    head = path.read_bytes()[:4]
    if head == b"%PDF":
        txt = pdf_text(path)
        if txt is None:
            return None
    elif head[:2] == b"PK":
        txt = docx_text(path)
    else:
        txt = ""
    ocr = False
    if len(txt.strip()) < 200:  # scanned: use the OCR text if ocr_docs.py made one
        o = path.parent.parent / "ocr" / (path.name + ".txt")
        if o.exists():
            txt, ocr = o.read_text(encoding="utf-8", errors="replace"), True
    hay = txt + " " + path.name.replace("_", " ") + " " + title
    brands = [b for b, rx in BRAND_RX.items() if rx.search(hay)]
    return {"tender_no": no, "file": path.name, "chars": len(txt),
            "scanned_no_text": len(txt.strip()) < 200, "ocr": ocr,
            "brands": " | ".join(brands),
            "brand_locked": bool(brands) and bool(MUST_RX.search(txt)) and not EQUIV_RX.search(txt),
            "or_equivalent": bool(EQUIV_RX.search(txt)),
            "term_months": term_months(txt + " " + title) or ""}


def write(name, rows, cols):
    OUT.mkdir(exist_ok=True)
    with open(OUT / name, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def main():
    bids, bid_items, tech, awards, inits, docs, problems = [], [], [], [], [], [], []
    tenders = sorted(p for p in RAW.iterdir() if (p / "meta.json").exists()) if RAW.exists() else []
    no_pypdf = False
    for d in tenders:
        no = d.name
        meta = json.load(open(d / "meta.json", encoding="utf-8"))
        title = meta.get("title", "")
        if (d / "tab_open.html").exists():
            b, it = parse_open((d / "tab_open.html").read_text(encoding="utf-8"), no)
            bids += b
            bid_items += it
            if not b and "اسم المناقص" in (d / "tab_open.html").read_text(encoding="utf-8"):
                problems.append(f"{no}: opening tab has bidders but none parsed")
        if (d / "tab_award.html").exists():
            tech += parse_tech_eval((d / "tab_award.html").read_text(encoding="utf-8"), no)
        for f in d.glob("decision_*.html"):
            dec = f.stem.replace("decision_", "")
            r = parse_decision(f.read_text(encoding="utf-8"), no, dec)
            awards += r
            if not r:
                problems.append(f"{no}: decision {dec} gave no winner rows")
        for f in d.glob("init_*.json"):
            inits += parse_init(f.read_text(encoding="utf-8"), no, f.stem.replace("init_", ""))
        for f in sorted((d / "docs").glob("*")) if (d / "docs").exists() else []:
            r = parse_doc(f, no, title)
            if r is None:
                no_pypdf = True
                break
            docs.append(r)

    write("bids.csv", bids, ["tender_no", "bidder_no", "bidder", "offered_total", "submitted", "bid_bond", "eligibility"])
    write("bid_items.csv", bid_items, ["tender_no", "item", "unspsc", "bidder_no", "bidder", "unit_price_net",
                                       "unit_price_incl_tax", "quantity"])
    write("technical_evaluation.csv", tech, ["tender_no", "bidder_no", "bidder", "technical_result", "technical_score"])
    write("awards.csv", awards, ["tender_no", "decision_no", "decision_date", "beneficiary", "winner_no", "winner",
                                 "item", "unspsc", "quantity", "unit_price", "awarded_total", "reason",
                                 "manufacturer", "country", "product", "spec"])
    write("awards_initial.csv", inits, ["tender_no", "initial_no", "bidder_no", "bidder", "awarded_total",
                                        "offered_total", "unit_price", "product", "manufacturer", "reason_code"])
    write("documents.csv", docs, ["tender_no", "file", "chars", "scanned_no_text", "brands", "brand_locked",
                                  "or_equivalent", "term_months", "ocr"])

    with_dec = {a["tender_no"] for a in awards}
    report = [
        f"tenders in cache: {len(tenders)}",
        f"bidder rows: {len(bids)} across {len({b['tender_no'] for b in bids})} tenders"
        f" | with offered total: {sum(1 for b in bids if b['offered_total'] != '')} | item price rows: {len(bid_items)}",
        f"technical evaluation rows: {len(tech)} across {len({t['tender_no'] for t in tech})} tenders",
        f"awarded item rows (final decision): {len(awards)} across {len(with_dec)} tenders"
        f" | with manufacturer: {sum(1 for a in awards if a['manufacturer'])}",
        f"initial-award rows: {len(inits)}",
        f"documents parsed: {len(docs)} | read by OCR: {sum(1 for x in docs if x['ocr'])}"
        f" | scanned (still need OCR): {sum(1 for x in docs if x['scanned_no_text'])}"
        f" | naming a brand: {sum(1 for x in docs if x['brands'])} | brand-locked: {sum(1 for x in docs if x['brand_locked'])}"
        f" | with a contract term: {sum(1 for x in docs if x['term_months'])}",
        "top winners: " + ", ".join(f"{w} ({n})" for w, n in Counter(a["winner"] for a in awards).most_common(8)),
        "top manufacturers awarded: " + ", ".join(f"{w} ({n})" for w, n in Counter(
            a["manufacturer"] for a in awards if a["manufacturer"] and a["manufacturer"] != "-").most_common(10)),
        "top brands in documents: " + ", ".join(f"{b} ({n})" for b, n in Counter(
            b for x in docs for b in x["brands"].split(" | ") if b).most_common(10)),
    ]
    if no_pypdf:
        report.append("!! pypdf is not installed - documents were skipped. Run: pip install pypdf")
    report += ["", f"problems ({len(problems)}):"] + problems[:200]
    OUT.mkdir(exist_ok=True)
    (OUT / "parse_report.txt").write_text("\n".join(report), encoding="utf-8")
    print("\n".join(report[:8]))
    print(f"\nproblems: {len(problems)} (details in seneye/data/parse_report.txt)")


if __name__ == "__main__":
    main()
