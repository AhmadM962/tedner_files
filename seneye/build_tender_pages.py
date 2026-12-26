"""SenEye - one page of facts for every open in-scope JONEPS tender, read from its own pages and documents.

  python seneye\\build_tender_pages.py --out C:\\SenEye\\data\\tender_pages.json
  python seneye\\build_tender_pages.py --cached      no network: tenders already saved in raw\\

One JONEPS request lists every tender still open; the pages and documents of new in-scope ones are saved in
raw\\ (the same cache the weekly run uses). The page gives deadlines, bonds, what bidders must prove, who usually
bids for this kind of work, and what speaks for and against, each with its source. It decides nothing.
Everything is read by fixed rules, so a missing fact is reported as "not found", never guessed.
Public data only: this file is published on the site. Nothing here is e-mailed.
"""
import argparse
import csv
import json
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import unicodedata
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for p in (HERE, ROOT / "joneps_data" / "joneps_scripts"):
    sys.path.insert(0, str(p))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

from fit import Fit  # noqa: E402
from joneps_status import list_rank  # noqa: E402
from parse_awards import BRANDS  # noqa: E402

RAW = HERE / "raw"
ME = "200123160"          # Seniors IT on JONEPS
IN_SCOPE = ("core", "adjacent")
DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
BRAND_RX = {b: re.compile(p, re.I) for b, p in BRANDS.items()}


# ------------------------------------------------------------------ document text
def clean(t):
    t = unicodedata.normalize("NFKC", t).translate(DIGITS)
    t = re.sub(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069\u0640\u064b-\u0652]", "", t)
    # pdf text often swaps the two letters of lam-alef
    t = re.sub(r"(?<!\w)اال", "الا", t)
    t = re.sub(r"األ", "الأ", t)
    t = re.sub(r"اإل", "الإ", t)
    return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n", t)).strip()


def pdf_pages(path):
    if shutil.which("pdftotext"):
        r = subprocess.run(["pdftotext", "-layout", str(path), "-"], capture_output=True, timeout=180)
        if r.returncode == 0:
            return [clean(x) for x in r.stdout.decode("utf-8", "replace").split("\f")]
    try:
        from pypdf import PdfReader
        return [clean(p.extract_text() or "") for p in PdfReader(str(path)).pages]
    except Exception:  # noqa: BLE001
        return []


def ocr_pages(path, max_pages=20):
    """Scanned file: keep the text in raw\\<tender>\\ocr, as ocr_docs.py does. [] when Tesseract or PyMuPDF is missing."""
    dst = path.parent.parent / "ocr" / (path.name + ".txt")
    if not dst.exists():
        try:
            import fitz  # noqa: F401
            import ocr_docs
            tess = ocr_docs.find_tesseract()
            if not tess:
                return []
            ocr_docs.ensure_langs(["eng", "ara"]) if hasattr(ocr_docs, "ensure_langs") else None
            ocr_docs.ocr_file(tess, path, dst, ["eng", "ara"], max_pages, 200)
        except Exception as e:  # noqa: BLE001
            print(f"    OCR not possible for {path.name[:50]}: {str(e)[:80]}")
            return []
    text = dst.read_text(encoding="utf-8", errors="replace")
    return [clean(x) for x in re.split(r"--- page \d+ ---", text) if x.strip()]


def doc_pages(path, ocr=True):
    head = path.read_bytes()[:8]
    if head[:4] == b"%PDF":
        pages = pdf_pages(path)
        if sum(map(len, pages)) < 200 and ocr:
            pages = ocr_pages(path)
        return pages
    if head[:2] == b"PK":
        import zipfile
        try:
            with zipfile.ZipFile(path) as z:
                x = z.read("word/document.xml").decode("utf-8", "replace")
            x = re.sub(r"</w:p>|</w:tr>", "\n", x)
            return [clean(re.sub(r"<[^>]+>", "", re.sub(r"</w:tc>", " | ", x)))]
        except Exception:  # noqa: BLE001
            return []
    if head[:3] == b"\xff\xd8\xff" or head[:4] == b"\x89PNG":
        return ocr_pages(path) if ocr else []
    return []


# ------------------------------------------------------------------ what buyers ask for
PCT = re.compile(r"(?<![\d.])(\d{1,3}(?:\.\d)?)\s*[()]*\s*[%٪]|[%٪]\s*[()]*\s*(\d{1,3}(?:\.\d)?)(?!\d)")
# bonds are read only when the name and exactly one percentage stand on the same line: tables print the value on
# either side of the name, and looking further picks up the next row
VALUES = [
    ("performance_bond", "Performance bond", r"حسن\s*(?:ال)?تنفيذ|ضمان\s*(?:ال)?[اأ]داء|كفالة\s*(?:ال)?تنفيذ|performance\s*(?:bond|guarantee|security)"),
    ("maintenance_bond", "Maintenance bond", r"كفالة\s*(?:ال)?صيانة|[إا]صلاح\s*العيوب|سوء\s*(?:ال)?مصنعية|maintenance\s*(?:bond|guarantee)"),
]
NOT_A_BOND = re.compile(r"غير\s*المنفذ|غرام|مصادرة|مضاف|بكامل\s*قيمة|penalt|forfeit", re.I)
FORM_ONLY = re.compile(r"[اإأ]ن\s*كان\s*مطلوب|[إا]ذا\s*كان\s*مطلوب|if\s*(?:required|applicable)|نموذج\s*تفويض|جداول\s*الأ?ا?سعار\s*والتسليم", re.I)
OPEN_TERM = re.compile(r"ف\s*[أا]\s*[أا]?ك?ثر|تحدد\s*مدة|or\s*more", re.I)  # "61 days or more": a rule about stamps, not this contract
TERM = re.compile(r"(?:مدة\s*(?:ال)?(?:توريد|تنفيذ|تسليم|[إا]نجاز|عقد)|contract\s*(?:period|duration)|deliver\w*\s*(?:period|time)|project\s*duration)"
                  r"[^\n]{0,80}?(\d{1,3})\s*[()]*\s*(يوم(?:\s*عمل)?|[أا]سبوع|[أا]شهر|شهر|سنوات|سنة|(?:working\s*)?days?|weeks?|months?|years?)", re.I)
TERM_REV = re.compile(r"(\d{1,3})\s*(يوم(?:\s*عمل)?|[أا]سبوع|[أا]شهر|شهر|سنة)[^\n]{0,60}?مدة\s*(?:ال)?(?:[إا]نجاز|تنفيذ|توريد|تسليم)", re.I)
UNIT = {"يوم": "days", "يوم عمل": "working days", "أسبوع": "weeks", "اسبوع": "weeks", "أشهر": "months", "اشهر": "months", "شهر": "months", "سنوات": "years", "سنة": "years"}
VENDORS = "|".join(sorted((p for p in BRANDS.values()), key=len, reverse=True))
# a demand: (key, label, pattern). "hard" ones can rule a company out before price is looked at
DEMANDS = [
    ("partner", "Vendor partnership", True,
     r"(?:proof|evidence|certificate|letter)\s*of\s*partnership[^\n]{0,80}|\bpartner(?:ship)?\s*(?:with|level|status|certificate)\b[^\n]{0,80}"
     r"|\b(?:gold|platinum|premier|silver|titanium|elite|authori[sz]ed|certified)\s*(?:level\s*)?(?:partner|reseller)\b[^\n]{0,60}"
     r"|شريك\s*(?:معتمد|ذهبي|بلاتيني|رسمي)[^\n]{0,60}|شهادة\s*شراكة[^\n]{0,60}|(?:وكيل|موزع)ا?\s*(?:معتمد|رسمي)[^\n]{0,60}"),
    ("maf", "Letter from the manufacturer", True,
     r"manufactur\w*\s*(?:'s)?\s*authori[sz]ation[^\n]{0,60}|\bMAF\b|(?:كتاب|تفويض|شهادة|رسالة)[^\n]{0,30}(?:الشركة\s*(?:الصانعة|المصنعة|الأم|الام)|المصنع|الصانع)[^\n]{0,60}"),
    ("references", "Similar past projects", True,
     r"(?:at\s*least|minimum(?:\s*of)?)\s*\w+\s*(?:\(\d+\)\s*)?(?:reference|similar|project)[^\n]{0,100}|similar\s*(?:projects?|contracts?|assignments?|size)[^\n]{0,80}"
     r"|(?:مشاريع|[أا]عمال|عقود)\s*(?:سابقة\s*)?(?:مشابهة|مماثلة)[^\n]{0,80}"),
    ("certified", "Certified staff", True,
     r"(?:staff|engineers?|personnel|team|member|analysts?|resources?|specialists?)\b(?:(?!partner|iso)[^\n]){0,70}certifi(?:ed|cat\w+)(?:(?!partner|iso)[^\n]){0,60}"
     r"|certified\s*(?:\w+\s*){0,2}(?:engineers?|staff|personnel|professionals?|specialists?)\b[^\n]{0,60}"
     r"|\b(?:CCIE|CCNP|NSE\s?[4-8]|PCNSE|CISSP|CISM|OSCP|VCP|RHCE|OCP)\b[^\n]{0,60}"
     r"|مهندس(?:ين)?\s*(?:معتمد|حاصل)[^\n]{0,80}|شهادات\s*(?:فنية|مهنية)[^\n]{0,60}"),
    ("ncsc", "National Cyber Security Center licence", True,
     r"(?:مرخص|ترخيص|رخصة)[^\n]{0,60}المركز\s*الوطني\s*ل?ل?[لا]?[أا]من\s*السيبراني[^\n]{0,40}|licen[sc]ed\s*by[^\n]{0,30}(?:ncsc|national\s*cyber)[^\n]{0,40}"),
    ("iso27001", "ISO 27001", False, r"(?:certifi\w+|شهادة|حاصل\w*|must\s*(?:be|have|hold))[^\n]{0,40}iso\s*(?:/\s*iec)?\s*-?\s*27001[^\n]{0,40}|iso\s*(?:/\s*iec)?\s*-?\s*27001(?::\d+)?\s*certifi[^\n]{0,40}"),
    ("onsite", "Staff based at the buyer", False, r"(?:on-?site\s*resident|resident\s*(?:engineer|professional)s?)[^\n]{0,80}"),
    ("support247", "Support round the clock", False, r"24\s*[x×*/\\]\s*7\s*(?:technical\s*)?(?:support|maintenance|sla)[^\n]{0,60}|(?:دعم|صيانة)[^\n]{0,40}على\s*مدار\s*الساعة"),
]
DEMANDS = [(k, lab, hard, re.compile(rx, re.I)) for k, lab, hard, rx in DEMANDS]
VALUES = [(k, lab, re.compile(rx, re.I)) for k, lab, rx in VALUES]


def quote(s, a, b, room=70):
    """the line around a match, tidy enough to check against the document"""
    q = re.sub(r"\s+", " ", s[max(0, a - room): b + 40]).strip()[:230]
    if a > room and " " in q[:20]:
        q = "… " + q[q.find(" ") + 1:]
    if b + 40 < len(s) and " " in q[-20:]:
        q = q[:q.rfind(" ")] + " …"
    return q


def line_of(s, m):
    a, b = s.rfind("\n", 0, m.start()) + 1, s.find("\n", m.end())
    return s[max(a, m.start() - 200): min(b if b > 0 else len(s), m.end() + 120)]


def read_documents(pages):
    """pages: [(document name, page number, text)] -> (facts, demands), each the first place it is found"""
    facts, demands = [], []
    seen = set()
    for doc, n, text in pages:
        for k, lab, rx in VALUES:
            for line in text.split("\n") if k not in seen else []:
                pct = [a or b for a, b in PCT.findall(line)]
                if len(set(pct)) == 1 and 0 < float(pct[0]) <= 20 and rx.search(line) and not NOT_A_BOND.search(line) and len(line) < 260:
                    seen.add(k)
                    facts.append({"key": k, "label": lab, "value": pct[0] + "%", "doc": doc, "page": n, "quote": re.sub(r"\s+", " ", line).strip()[:220]})
                    break
        m = None if "term" in seen else next((x for x in [*TERM.finditer(text), *TERM_REV.finditer(text)] if not OPEN_TERM.search(text[max(0, x.start() - 30): x.end() + 45])), None)
        if m:
            seen.add("term")
            facts.append({"key": "term", "label": "Delivery or contract period", "value": f"{int(m[1])} {UNIT.get(' '.join(m[2].split()), m[2].lower())}",
                          "doc": doc, "page": n, "quote": quote(text, m.start(), m.end(), 10)})
        for k, lab, hard, rx in DEMANDS:
            m = None if k in seen else next((x for x in rx.finditer(text) if not FORM_ONLY.search(line_of(text, x))), None)
            if m:
                seen.add(k)
                demands.append({"key": k, "label": lab, "hard": hard, "doc": doc, "page": n, "quote": quote(text, m.start(), m.end())})
    return facts, demands


# ------------------------------------------------------------------ who usually bids
def rd(p):
    if not p.exists():
        return []
    with open(p, encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def distinctive(title):
    """the words of a title that say what is bought, not that it is a renewal, a system or a service"""
    from build_intel import GENERIC, title_words
    return title_words(title) - GENERIC - set("العطاء بتقديم برمجيات لبرمجيات الرخص والدعم والصيانه لاداره اداره توريد وتركيب وتشغيل وتوريد الوطنيه المملكه "
                                              "providing technical services service supply installation system management technology".split())


class History:
    def __init__(self):
        self.t = {x["tender_no"]: x for x in rd(HERE / "intel" / "tenders.csv") if x["fit"] in IN_SCOPE and x["year"] >= "2023"}
        self.bids, self.won, self.brand = defaultdict(set), defaultdict(set), defaultdict(set)
        for b in rd(HERE / "data" / "bids.csv") + rd(HERE / "data" / "tech_stage.csv"):
            if b["tender_no"] in self.t and b["bidder"]:
                self.bids[b["tender_no"]].add((b["bidder_no"], b["bidder"].split("/")[0].strip()))
        for a in rd(HERE / "intel" / "award_lines.csv"):
            if a["tender_no"] in self.t:
                self.won[a["tender_no"]].add(a["winner_no"])
                for b in (a.get("line_brands") or a.get("brand") or "").split(" | "):
                    if b:
                        self.brand[a["tender_no"]].add(b)
        for no, x in self.t.items():
            for b in (x["partner_brands"] + " | " + x["other_brands"]).split(" | "):
                if b:
                    self.brand[no].add(b)

    def rivals(self, area, entity_code, brands, skip, top=6):
        """companies ranked by how often they bid for the same brand, the same kind of work, and at this buyer"""
        base = skip.rsplit("-", 1)[0]
        generic = area.startswith("Other") or not area
        c = defaultdict(lambda: {"name": "", "same": set(), "here": set(), "brand": set(), "won": set()})
        for no, who in self.bids.items():
            if no.rsplit("-", 1)[0] == base:
                continue
            x = self.t[no]
            same = not generic and x["area"] == area
            here = bool(entity_code) and x["entity_code"] == entity_code
            br = bool(brands & self.brand[no])
            if not (same or br or (here and generic)):
                continue
            for bno, name in who:
                if bno == ME:
                    continue
                d = c[bno]
                d["name"] = name
                if same:
                    d["same"].add(no)
                if here:
                    d["here"].add(no)
                if br:
                    d["brand"].add(no)
                if bno in self.won[no]:
                    d["won"].add(no)
        out = []
        for d in c.values():
            allno = d["same"] | d["here"] | d["brand"]
            score = 3 * len(d["brand"]) + 2 * len(d["here"]) + len(d["same"])
            if len(allno) >= 2 or d["brand"]:
                out.append({"name": d["name"], "bids": len(allno), "won": len(d["won"]), "brand": len(d["brand"]), "here": len(d["here"]), "score": score})
        out.sort(key=lambda x: (-x["score"], -x["won"], x["name"]))
        return [{k: v for k, v in x.items() if k != "score"} for x in out[:top]]

    def usual_bidders(self, area, entity_code):
        def med(sel):
            n = [len(self.bids[no]) for no in self.bids if sel(self.t[no])]
            return {"median": statistics.median(n), "tenders": len(n)} if len(n) >= 3 else None
        a = None if area.startswith("Other") else med(lambda x: x["area"] == area)
        return {"area": a, "buyer": med(lambda x: x["entity_code"] == entity_code) if entity_code else None}

    def last_contracts(self, title, entity_code, brands, fit, skip, top=3):
        """earlier awards of the same buyer that look like this purchase"""
        words, out = distinctive(title), []
        for no, x in self.t.items():
            if x["entity_code"] != entity_code or no.rsplit("-", 1)[0] == skip.rsplit("-", 1)[0] or not x["awarded_value"]:
                continue
            w = distinctive(x["title"] + " " + x["title_en"])
            both = words & w
            if both and (len(both) / min(len(words), len(w)) >= 0.6 or (brands & self.brand[no] and len(both) >= 2)):
                out.append({"tender_no": no, "title": x["title"][:140], "date": x["award_date"][:10], "value": round(float(x["awarded_value"])),
                            "winner": x["winners"].split(" | ")[0].split("/")[0]})
        return sorted(out, key=lambda x: x["date"], reverse=True)[:top]


# ------------------------------------------------------------------ JONEPS
def when(s):
    m = re.match(r"(\d\d)/(\d\d)/(\d{4})(?:\s+(\d\d:\d\d))?", s or "")
    return f"{m[3]}-{m[2]}-{m[1]}" + (f" {m[4]}" if m[4] else "") if m else ""


def open_tenders(today):
    from jn import Client
    import refresh_joneps as rj
    c = Client()
    r = c.search(searchStartSubmDlineDt=today.strftime("%d/%m/%Y"), recordCountPerPage="1000")
    rows = rj.rows_with_stage(r.text)
    if len(rows) < 20:
        raise RuntimeError(f"JONEPS listed only {len(rows)} open tenders")
    return [x for x in rows if list_rank(x["stage"]) == 0]


def fetch(x, client):
    """saves the tender's pages and documents in raw\\ once, and returns its detail fields"""
    import detail
    import harvest_awards as ha
    no, folder = x["tender_no"], RAW / x["tender_no"]
    keep = folder / "detail.json"
    if not (folder / "meta.json").exists():
        ha.fetch_tender(client, x["args"], True, x["title"], 0)
    kv, unit = detail.parse(detail.fetch(client, x["args"]))  # read again every time: deadlines get extended
    if kv and not kv.get("كفالة الدخول"):
        shell = (folder / "shell.html").read_text(encoding="utf-8", errors="replace") if (folder / "shell.html").exists() else ""
        a = x["args"]
        for tid, url, t1 in ha.TAB_RE.findall(shell):
            if re.search(r"tenderInformation|feeBidGuarantee", url) and url != detail.gi_path(a):
                r = client.post(detail.BASE + url, {"tendNo": a[0], "tendSeq": a[1], "frameworkAgreementSeq": a[2], "tendTypeCd1": t1 or a[7],
                                                    "searchConditions": "", "isFrameworkAgreementYn": "N", "_csrf": client.csrf})
                for k, v in detail.parse(r.text)[0].items():
                    kv.setdefault(k, v)
                time.sleep(0.5)
    if kv:
        keep.write_text(json.dumps({"fields": kv, "unit": unit, "row": {k: x[k] for k in ("title", "procuring_entity", "tender_type", "publication_date", "deadline")}},
                                   ensure_ascii=False), encoding="utf-8")
    return no


# ------------------------------------------------------------------ one page
def money(s):
    m = re.search(r"([\d,]+(?:\.\d+)?)\s*JOD", s or "")
    if m:
        return f"{float(m[1].replace(',', '')):,.0f} JOD"
    m = re.search(r"(\d+(?:\.\d+)?)\s*%", s or "")
    return f"{m[1]}% of the offer" if m else ""


def validity(s):
    s = re.sub("يوما?|أيام|ايام", "days", re.sub("أشهر|اشهر|شهر", "months", s or "")).strip()
    m = re.match(r"(\d+)\s*months", s)
    return f"{m[1]}, but JONEPS says months; probably days" if m and int(m[1]) > 24 else s


def make_page(no, folder, fit, hist, accounts, clients, today, ocr=True):
    d = json.loads((folder / "detail.json").read_text(encoding="utf-8"))
    kv, row = d["fields"], d["row"]
    title, en = kv.get("اسم العطاء (عربي)") or row["title"], kv.get("اسم العطاء (انجلبزي)", "")
    en = "" if en == title else en
    f = fit.classify(title, en, kv.get("النوع الفرعي", ""), tender_type=row["tender_type"])
    if f.tier not in IN_SCOPE:
        return None
    ent = kv.get("الجهة المستفيدة") or kv.get("الجهة المشترية") or row["procuring_entity"]
    m = re.search(r"\[(\d{9})\]\s*(.*)", ent)
    code, entity = (m[1], m[2].strip()) if m else ("", ent.strip())
    acc = accounts.get(code, {})
    docs, pages, unread = [], [], []
    for p in sorted((folder / "docs").glob("*")) if (folder / "docs").exists() else []:
        name = re.sub(r"_?\(\d+KB\)$", "", p.name).replace("_", " ")
        try:
            pg = doc_pages(p, ocr)
        except Exception:  # noqa: BLE001
            pg = []
        docs.append(name)
        if sum(map(len, pg)) < 200:
            unread.append(name)
        pages += [(name, i + 1, t) for i, t in enumerate(pg) if t]
    facts, demands = read_documents(pages)
    text = title + " " + en + " " + " ".join(t for _, _, t in pages)
    counts = {b: len(rx.findall(text)) for b, rx in BRAND_RX.items()}
    top = max(counts.values(), default=0)
    named = {b for b, rx in BRAND_RX.items() if rx.search(title + " " + en)} | {b for b, n in counts.items() if n >= max(3, top * 0.2)}
    area = f.areas[0] if f.areas else "Other infrastructure / cyber"
    closes = when(kv.get("آخر موعد لايداع العروض")) or when(row["deadline"])
    joint = kv.get("نوع المشاركة", "")
    page = {
        "tender_no": no, "title": title, "title_en": en, "entity": acc.get("entity_name") or entity, "account_manager": acc.get("account_manager", ""),
        "client": "yes" if code in clients else "", "fit": f.tier, "area": area, "published": when(row["publication_date"])[:10],
        "closes": closes, "questions_until": when(kv.get("آخر موعد لتقديم الاستفسارات")), "offers_from": when(kv.get("تاريخ بدء إيداع العروض")),
        "copy_price": money(kv.get("ثمن نسخة العطاء")), "bid_bond": money(kv.get("كفالة الدخول")),
        "offer_valid": validity(kv.get("مدة سريان العرض", "")),
        "joint_bids": ("yes" if "ائتلاف" in joint or "تجمع" in joint else "no") if joint else "",
        "facts": facts, "demands": demands, "brands": sorted(named), "docs": docs, "unread": unread,
        "rivals": hist.rivals(area, code, named, no), "usual": hist.usual_bidders(area, code),
        "previous": hist.last_contracts(title + " " + en, code, named, f.tier, no),
        "url": link(json.loads((folder / "meta.json").read_text(encoding="utf-8")).get("args")),
    }
    page["for"], page["against"], page["unknown"] = weigh(page, set(fit.partners))
    return page


def link(a):
    if not a:
        return ""
    from harvest_awards import shell_page
    return (f"https://www.joneps.gov.jo/ep/invt/{shell_page(a)}?tendNo={a[0]}&tendSeq={a[1]}&frameworkAgreementSeq={a[2]}&tendCategCd={a[3]}"
            f"&workType={a[4]}&intrlLocalTypeCd={a[5]}&tendMthodCd={a[6]}&invtYn=Y&searchConditions=")


def weigh(p, partners):
    """plain facts sorted by which way they point; what cannot be read is listed as unknown"""
    pro, con, unk = [], [], []
    mine, other = [b for b in p["brands"] if b in partners], [b for b in p["brands"] if b not in partners]
    has = {x["key"] for x in p["demands"]}
    pro.append("In a solution area Seniors IT sells" if p["fit"] == "core" else "IT infrastructure or security, outside the main solution areas")
    if p["fit"] != "core":
        con.append(pro.pop())
    if mine:
        pro.append("Names brands on Seniors IT's vendor list: " + ", ".join(mine))
    if other:
        con.append("Names brands not on Seniors IT's vendor list: " + ", ".join(other))
    if p["client"]:
        pro.append("The buyer is on Seniors IT's client list")
    u = p["usual"]["area"] or p["usual"]["buyer"]
    if u:
        lo, hi = int(u["median"]), -int(-u["median"] // 1)
        s = f"{lo if lo == hi else f'{lo} to {hi}'} {'bidder is' if hi == 1 else 'bidders are'} typical for {'this kind of work' if p['usual']['area'] else 'this buyer'} ({u['tenders']} tenders)"
        if u["median"] <= 2 or u["median"] >= 4:
            (pro if u["median"] <= 2 else con).append(s)
    if "partner" in has or "maf" in has:
        con.append("Asks for proof of a vendor partnership or a manufacturer's letter")
    if "references" in has:
        con.append("Asks for similar past projects")
    if "certified" in has:
        con.append("Asks for certified staff")
    if p["joint_bids"] == "yes":
        pro.append("Joint bids are allowed")
    if not p["docs"]:
        unk.append("JONEPS shows no documents for this tender")
    elif p["unread"]:
        unk.append("Could not read: " + ", ".join(p["unread"]))
    if p["docs"] and len(p["unread"]) < len(p["docs"]) and not has & {"partner", "maf", "references", "certified"}:
        unk.append("No partner, project or staff conditions were found in the readable documents. Check them before relying on this")
    if not p["bid_bond"]:
        unk.append("Bid bond not found on JONEPS")
    if p["area"].startswith(("Next-gen", "SIEM", "Endpoint", "XDR", "WAF", "IPS", "Identity", "Privileged", "Email", "DLP", "Vulnerab")) or "ncsc" in has:
        unk.append("Cybersecurity work: check the National Cyber Security Center licence or prior approval")
    return pro, con, unk


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(HERE / "tender_pages.json"))
    ap.add_argument("--cached", action="store_true", help="no network")
    ap.add_argument("--max-minutes", type=float, default=10)
    ap.add_argument("--no-ocr", action="store_true")
    a = ap.parse_args()
    now, t0 = datetime.now(timezone(timedelta(hours=3))), time.time()  # Amman time, wherever this runs
    fit, hist = Fit(), History()
    accounts = {x["entity_code"]: x for x in rd(HERE / "accounts.csv")}
    clients = {x["entity_code"] for x in rd(HERE / "seniorsit_clients.csv")}
    if not a.cached:
        try:
            rows = open_tenders(now)
        except Exception as e:  # noqa: BLE001 - JONEPS down: keep the page that is there
            print(f"JONEPS did not list its open tenders ({str(e)[:120]}); tender pages left as they are")
            return 3
        scope = [x for x in rows if fit.classify(x["title"], tender_type=x["tender_type"]).tier in IN_SCOPE]
        print(f"open on JONEPS: {len(rows)} | in scope by title: {len(scope)}")
        from jn import Client
        c, late = Client(), []
        for x in sorted(scope, key=lambda x: x["deadline"][6:10] + x["deadline"][3:5] + x["deadline"][:2]):
            if time.time() - t0 > a.max_minutes * 60:
                late.append(x["tender_no"])
                continue
            try:
                fetch(x, c)
            except Exception as e:  # noqa: BLE001
                print(f"  {x['tender_no']}: not fetched ({str(e)[:100]})")
        if late:
            print(f"  time budget used up, left for the next run: {', '.join(late)}")
        nos = [x["tender_no"] for x in scope]
    else:
        nos = [p.parent.name for p in RAW.glob("*/detail.json")]
    out = []
    for no in nos:
        folder = RAW / no
        if not (folder / "detail.json").exists() or not (folder / "meta.json").exists():
            continue
        p = make_page(no, folder, fit, hist, accounts, clients, now, not a.no_ocr)
        if p and p["closes"][:10] >= now.strftime("%Y-%m-%d"):
            out.append(p)
            print(f"  {no}  closes {p['closes']}  facts {len(p['facts'])}  demands {len(p['demands'])}  rivals {len(p['rivals'])}  unread {len(p['unread'])}/{len(p['docs'])}")
    out.sort(key=lambda p: p["closes"])
    target = Path(a.out)
    tmp = Path(tempfile.mkstemp(dir=target.parent, suffix=".tmp")[1])
    tmp.write_text(json.dumps({"built": now.strftime("%Y-%m-%d %H:%M"), "pages": out}, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(target)
    print(f"{len(out)} tender pages -> {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
