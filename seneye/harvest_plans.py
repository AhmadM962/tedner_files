"""SenEye phase 3A - JONEPS annual procurement plans (what entities plan to buy).

Read-only: public list + detail pages and their public attachments, no login.

  python seneye\\harvest_plans.py              # current list + FY2025 history + FY2027 probe
  python seneye\\harvest_plans.py --years 2026  # only plans numbered A4<year>...

Outputs (seneye/plans/):
  plans.csv        one row per plan (entity code/name, fiscal year, published, items, attachment)
  plan_items.csv   one row per planned purchase, fit-scored (source = table | attachment)
  files/           downloaded attachments (xls/xlsx/pdf/doc)
  history.csv      first_seen per plan item key, kept across runs (so new items show up)

Plan numbers are A4 + fiscal year + 5-digit serial + seq (00). The public list only shows
the current year's plans and ignores its year filter, so older/newer years are reached by
walking serial numbers on the detail endpoint (a missing number returns HTTP 500).
"""
import argparse
import csv
import io
import re
import sys
import time
import unicodedata
from datetime import datetime
from pathlib import Path

import requests
from bs4 import BeautifulSoup

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from fit import Fit  # noqa: E402

OUT = HERE / "plans"
FILES = OUT / "files"
CACHE = OUT / "cache"
DEADLINE = float("inf")
B = "https://www.joneps.gov.jo"
LIST = B + "/ep/prpn/selectListPrcureAnnuPlanAL.do?menuId=EP03000000&upperMenuId=EP03010000&subMenuId=EP03010100"
DETAIL = B + "/ep/prpn/selectDetailEpPrcureAnnuPlanAL.do"
DELAY = 0.6

PLAN_COLS = ["plan_no", "fiscal_year", "entity_code", "entity_name", "classification", "sector", "chapter",
             "published", "table_items", "attachment_items", "attachment", "attachment_file", "url_note", "harvested"]
ITEM_COLS = ["plan_no", "fiscal_year", "entity_code", "entity_name", "source", "no", "item", "classification",
             "purchase_type", "method", "request_date", "delivery_date", "est_cost", "buyer", "funding", "fit", "fit_score", "areas",
             "partner_brands", "other_brands", "fit_reason", "key", "first_seen"]


def log(*a):
    print(datetime.now().strftime("%H:%M:%S"), *a, flush=True)


def clean(s):
    s = unicodedata.normalize("NFKC", str(s or ""))
    s = re.sub(r"[‎‏‪-‮⁦-⁩\xa0]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


class Joneps:
    def __init__(self):
        self.s = requests.Session()
        self.s.headers["User-Agent"] = "Mozilla/5.0 (SenEye public-data monitor)"
        self.csrf = None

    def _csrf(self, html):
        m = re.search(r'name="_csrf"\s+value="([^"]+)"', html)
        if m:
            self.csrf = m.group(1)

    def start(self):
        r = self.s.get(LIST, timeout=60)
        self._csrf(r.text)

    def list_current(self):
        """[(plan_no, seq)] from the public list (all pages)."""
        out, page = [], 1
        while True:
            r = self.s.post(LIST, data={"_csrf": self.csrf, "recordCountPerPage": "100", "currentPageNo": str(page)},
                            timeout=60)
            self._csrf(r.text)
            found = re.findall(r"fn_goDetail\('(A4\d+)',\s*'(\d+)'", r.text)
            new = [f for f in dict.fromkeys(found) if f not in out]
            if not new:
                break
            out += new
            if len(dict.fromkeys(found)) < 100:
                break
            page += 1
            time.sleep(DELAY)
        return out

    def detail(self, no, seq="00", cache_miss=True):
        """Detail HTML (cached in plans/cache). Past-year misses are cached; current/future are re-probed."""
        hit, miss = CACHE / f"{no}-{seq}.html", CACHE / f"{no}-{seq}.miss"
        if hit.exists():
            return hit.read_text(encoding="utf-8")
        if miss.exists():
            return None
        if time.time() > DEADLINE:
            raise TimeoutError
        html = self._fetch(no, seq)
        time.sleep(DELAY)
        if html:
            hit.write_text(html, encoding="utf-8")
        elif cache_miss:
            miss.write_text("")
        return html

    def _fetch(self, no, seq):
        for attempt in range(3):
            try:
                r = self.s.post(DETAIL, data={"_csrf": self.csrf, "prcurePlanNo": no, "prcurePlanSeq": seq,
                                              "searchConditions": ""}, timeout=90)
            except requests.RequestException as e:
                log("  retry", no, e)
                time.sleep(3)
                continue
            if r.status_code == 500 or "JONEPS" not in r.text[:3000]:
                return None
            self._csrf(r.text)
            return r.text
        return None

    def download(self, href, dest):
        r = self.s.get(B + href, timeout=120)
        r.raise_for_status()
        dest.write_bytes(r.content)
        return dest


def parse_detail(html):
    so = BeautifulSoup(html, "html.parser")
    tables = so.find_all("table")
    head = {}
    for t in tables:
        if "السنة المالية" in t.get_text() and "الرمز" in t.get_text():
            for tr in t.find_all("tr"):
                cells = [clean(c.get_text(" ")) for c in tr.find_all(["td", "th"])]
                for i in range(0, len(cells) - 1, 2):
                    head[cells[i]] = cells[i + 1]
            break
    items = []
    it = next((t for t in tables if "عمليات الشراء" in t.get_text()), None)
    if it:
        for tr in it.find_all("tr")[1:]:
            c = [clean(x.get_text(" ")) for x in tr.find_all("td")]
            if len(c) >= 8 and c[1]:
                items.append(dict(zip(["no", "item", "classification", "purchase_type", "method", "request_date",
                                       "buyer", "funding"], c[:8])))
    att = None
    a = so.find("a", href=re.compile(r"/ep/comn/fileDown\.do"))
    if a:
        att = (a["href"], clean(a.get_text(" ")))
    return head, items, att


# ---------------------------------------------------------------- attachments
DATE_RX = re.compile(r"(20\d\d[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]20\d\d)")


# plan-item words that fit.py's broad terms catch but are not IT (fire protection, water, vehicles...)
NOISE = re.compile(r"الحمايه من النار|حريق|اطفاء|طفايات|انذار حريق|مياه|صرف صحي|مضخات|محروقات|سيارات|مركبات|"
                   r"اثاث|قرطاسيه|تنظيف|نظافه|الحمايه الشخصيه|ملابس|اغذيه|ادويه|كهربائيه للمباني|حرائق|fire fighting|"
                   r"الحمايه من($|\s)|\bptt\b|\bdmr\b|بث فضائي|عربه بث|حساسات حركه|الترددات|الميكانيكيه|معدنيه")
# out-of-scope IT (cameras/CCTV, keyboards and mice): shown as peripheral, not core
PERIPH = re.compile(r"كاميرات|كاميرا|cctv|كيبورد|ماوس|keyboard|mouse")
JUNK = re.compile(r"الرجاء تعبئه|يتم تعبئته|^الجهه المستفيده$|^دائره المشتريات الحكوميه$|^دائره العطاءات|"
                  r"^نظام الشراء الالكتروني|^الاتفاقيه الاطاريه$|^خدمات فنيه$|^الكلفه التقديريه|^اسلوب الشراء|"
                  r"^نتائج البحث|^التاريخ المتوقع|^المملكه الاردنيه|^نموذج|^المجموع|^الاجمالي|^ملاحظات|^الكميه$|"
                  r"^لجنه الشراء|^الشراء$|^اللوازم و ?العطاءات|^e\.gov الخاصه")
HEAD_ITEM = re.compile(r"موضوع الشراء|عمليات الشراء|وصف|البيان|اسم الماده|اسم الصنف|المواد|الصنف|description|item",
                       re.I)
HEAD_MAP = {"classification": r"رمز التصنيف|التصنيف", "purchase_type": r"نوع", "delivery_date": r"التاريخ المتوقع|الاستلام",
            "request_date": r"تاريخ طلب|ارسال|تاريخ الطلب", "est_cost": r"الكلفه|التكلفه|القيمه|cost",
            "buyer": r"الجهه المشتريه", "method": r"اسلوب|طريقه الشراء", "funding": r"مصدر التمويل|التمويل"}


def _n(x):
    from fit import normalize
    return normalize(clean(x))


def _cell(x):
    if isinstance(x, datetime):
        return x.strftime("%Y-%m-%d")
    if isinstance(x, float) and x.is_integer():
        return str(int(x))
    return clean(x)


def _parse_table(rows, catalog):
    """Template/standard sheets: find the header row, then read by column."""
    for hi, r in enumerate(rows[:40]):
        cells = [_n(c) for c in r]
        if any("indexer" in c for c in cells):
            return None  # catalog sheet
        item_col = next((i for i, c in enumerate(cells) if c and len(c) < 40 and HEAD_ITEM.search(c)
                         and not re.search(r"تصنيف|رمز", c)), None)
        if item_col is None:
            continue
        cols = {}
        for k, rx in HEAD_MAP.items():
            j = next((i for i, c in enumerate(cells) if c and i != item_col and len(c) < 60 and re.search(rx, c)
                      and i not in cols.values()), None)
            if j is not None:
                cols[k] = j
        out = []
        for r2 in rows[hi + 1:]:
            if item_col >= len(r2):
                continue
            item = _cell(r2[item_col])
            if len(item) < 4 or not re.search(r"[A-Za-z\u0600-\u06FF]{3}", item) or JUNK.search(_n(item)):
                continue
            rec = {"item": item[:400]}
            for k, j in cols.items():
                rec[k] = _cell(r2[j]) if j < len(r2) else ""
            code = re.sub(r"\D", "", rec.get("classification", ""))[:4]
            if code and code in catalog:
                rec["classification"] = f"[{code}] {catalog[code]}"
            if rec.get("est_cost"):
                rec["est_cost"] = re.sub(r"[^\d.]", "", rec["est_cost"]).split(".")[0]
            out.append(rec)
        return out
    return None


def _rows_from_sheet(rows):
    """Fallback for free-form attachments: the longest text cell is the item."""
    items = []
    for r in rows:
        cells = [_cell(x) for x in r if _cell(x)]
        if len(cells) < 2:
            continue
        text_cells = [c for c in cells if re.search(r"[A-Za-z\u0600-\u06FF]{3}", c)]
        if not text_cells:
            continue
        item = max(text_cells, key=len)
        if len(item) < 6 or JUNK.search(_n(item)):
            continue
        date = next((m.group(1) for c in cells for m in [DATE_RX.search(c)] if m), "")
        items.append({"item": item[:400], "classification": "", "request_date": date,
                      "extra": " ".join(c for c in cells if c != item)[:300]})
    return items


def _from_sheets(sheets):
    catalog = {}
    for rows in sheets:
        if rows and any("indexer" in _n(c) for r in rows[:3] for c in r):
            for r in rows:
                if len(r) > 4 and r[1] and r[4]:
                    catalog[re.sub(r"\D", "", str(r[1]))[:4]] = clean(r[4])
    out, found_table = [], False
    for rows in sheets:
        t = _parse_table(rows, catalog)
        if t is not None:
            found_table = True
            out += t
    if not found_table:
        for rows in sheets:
            out += _rows_from_sheet(rows)
    seen, uniq = set(), []
    for r in out:
        k = (r["item"], r.get("request_date", ""), r.get("est_cost", ""))
        if k not in seen:
            seen.add(k)
            uniq.append(r)
    return uniq


def read_attachment(path):
    ext = path.suffix.lower()
    data = path.read_bytes()
    try:
        if data[:2] == b"PK" and ext != ".docx":
            import openpyxl
            wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
            return _from_sheets([list(ws.iter_rows(values_only=True)) for ws in wb.worksheets])
        if data[:4] == b"\xd0\xcf\x11\xe0":
            import xlrd
            wb = xlrd.open_workbook(file_contents=data)
            return _from_sheets([[ws.row_values(i) for i in range(ws.nrows)] for ws in wb.sheets()])
        if b"<table" in data[:5000].lower():
            so = BeautifulSoup(data, "html.parser")
            return _from_sheets([[[td.get_text(" ") for td in tr.find_all(["td", "th"])] for tr in so.find_all("tr")]])
        if ext == ".pdf":
            import shutil
            import subprocess
            exe = shutil.which("pdftotext")
            if not exe:
                return []
            txt = subprocess.run([exe, "-layout", str(path), "-"], capture_output=True, timeout=120).stdout
            lines = clean_lines(txt.decode("utf-8", "ignore"))
            return _rows_from_sheet([re.split(r"\s{2,}", ln.strip()) for ln in lines])
    except Exception as e:
        log("  attachment unreadable", path.name, type(e).__name__, e)
    return []


def good_file(p):
    if not p.exists() or p.stat().st_size < 200:
        return False
    head = p.read_bytes()[:200].lstrip().lower()
    return not (head.startswith(b"<!doctype") or head.startswith(b"<html"))


def clean_lines(txt):
    return [unicodedata.normalize("NFKC", ln) for ln in txt.splitlines() if ln.strip()]


# ---------------------------------------------------------------- main
def walk_year(j, year, max_serial=400, stop_after=25):
    found, misses, n = [], 0, 0
    past = int(year) < datetime.now().year
    while n < max_serial and misses < stop_after:
        n += 1
        no = f"A4{year}{n:05d}"
        html = j.detail(no, cache_miss=past)
        if not html and (CACHE / f"{no}-00.html").exists():  # transient failure: fall back to the cache
            html = (CACHE / f"{no}-00.html").read_text(encoding="utf-8")
        if html:
            found.append((no, html))
            misses = 0
        else:
            misses += 1
    return found


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--years", default="", help="comma list of fiscal years to walk by serial (default 2025,2026,2027)")
    ap.add_argument("--no-attachments", action="store_true")
    ap.add_argument("--max-seconds", type=float, default=0,
                    help="stop fetching after N s (resume by running again; pages are cached)")
    ap.add_argument("--keep-current", action="store_true", help="do not refetch current plans (resume mode)")
    a = ap.parse_args()
    global DEADLINE
    if a.max_seconds:
        DEADLINE = time.time() + a.max_seconds
    refresh_current = not a.keep_current
    for d in (OUT, FILES, CACHE):
        d.mkdir(exist_ok=True)
    j = Joneps()
    j.start()

    details = {}
    try:
        fetch_all(j, a, details, refresh_current)
        finish(j, a, details)
    except TimeoutError:
        log("time limit reached - run again with --keep-current to resume")
        sys.exit(3)


def fetch_all(j, a, details, refresh_current):
    cur = j.list_current()
    log(f"public list: {len(cur)} current plans")
    for no, seq in cur:
        hit = CACHE / f"{no}-{seq}.html"
        html = None
        if refresh_current:  # current plans can be revised: refetch, but keep the cached copy if JONEPS fails
            if time.time() > DEADLINE:
                raise TimeoutError
            html = j._fetch(no, seq)
            time.sleep(DELAY)
            if html:
                hit.write_text(html, encoding="utf-8")
            elif hit.exists():
                log(f"  {no}: refetch failed, using cached copy")
        html = html or j.detail(no, seq)
        if html:
            details[no] = html
    years = [y for y in (a.years or "2025,2026,2027").split(",") if y]
    for y in years:
        got = walk_year(j, y)
        log(f"FY{y} by serial: {len(got)} plans")
        for no, html in got:
            details.setdefault(no, html)


def finish(j, a, details):
    fit = Fit()

    # history across runs
    hist_path = OUT / "history.csv"
    hist = {}
    if hist_path.exists():
        hist = {r["key"]: r["first_seen"] for r in csv.DictReader(open(hist_path, encoding="utf-8-sig"))}
    today = datetime.now().strftime("%Y-%m-%d")

    plans, items = [], []
    for no, html in sorted(details.items()):
        head, tab_items, att = parse_detail(html)
        fy = head.get("السنة المالية", no[2:6])
        code = head.get("الرمز", "")
        name = head.get("اسم الوحدة") or head.get("اسم الجهة الحكومية") or next(
            (v for k, v in head.items() if k.startswith("اسم")), "")
        att_items, att_file = [], ""
        if att and not a.no_attachments:
            m = re.search(r"\.(xlsx|xls|pdf|docx?|csv)\b", att[1], re.I)
            ext = "." + m.group(1).lower() if m else ".bin"
            dest = FILES / f"{no}{ext}"
            try:
                if not good_file(dest):
                    if time.time() > DEADLINE:
                        raise TimeoutError
                    # download tokens expire: take a fresh link from a fresh detail page
                    fresh = j._fetch(no, "00")
                    if fresh:
                        CACHE.joinpath(f"{no}-00.html").write_text(fresh, encoding="utf-8")
                        att = parse_detail(fresh)[2] or att
                    j.download(att[0], dest)
                    time.sleep(DELAY)
                    if not good_file(dest):
                        log("  attachment is an error page", no)
                if good_file(dest):
                    att_file = dest.name
                    att_items = read_attachment(dest)
            except TimeoutError:
                raise
            except Exception as e:
                log("  download failed", no, e)
        plans.append({"plan_no": no, "fiscal_year": fy, "entity_code": code, "entity_name": name,
                      "classification": head.get("التصنيف", ""), "sector": head.get("القطاعات الرئيسية", ""),
                      "chapter": head.get("الفصل", ""), "published": head.get("تاريخ النشر", "")[:10],
                      "table_items": len(tab_items), "attachment_items": len(att_items),
                      "attachment": att[1] if att else "", "attachment_file": att_file, "url_note":
                      "JONEPS > Procurement plans > " + no, "harvested": today})
        rows = [dict(r, source="table") for r in tab_items]
        # attachment rows only when the table is a stub (or empty): avoids double counting
        if len(att_items) > max(3, 2 * len(tab_items)):
            rows += [dict(r, source="attachment", no=str(i + 1)) for i, r in enumerate(att_items)]
        for r in rows:
            cls = re.sub(r"^\[\d+\]\s*", "", r.get("classification", ""))
            f = fit.classify(r["item"], extra=f"{cls} {r.get('extra', '')}")
            if f.tier in ("core", "adjacent") and NOISE.search(_n(r["item"])) and not f.partner_brands:
                f.tier, f.score, f.reason = "non_it", 0, "noise filter: " + NOISE.search(_n(r["item"])).group(0)
            elif f.tier in ("core", "adjacent") and PERIPH.search(_n(r["item"])) and not f.partner_brands:
                f.tier, f.score, f.reason = "peripheral", 15, "out-of-scope IT: " + PERIPH.search(_n(r["item"])).group(0)
            norm_item = re.sub(r"\s+", " ", r["item"])[:120]
            key = f"{code}|{fy}|{norm_item}"
            first = hist.setdefault(key, today)
            items.append({**{k: r.get(k, "") for k in ("source", "no", "item", "classification", "purchase_type",
                                                         "method", "request_date", "delivery_date", "est_cost",
                                                         "buyer", "funding")},
                          "plan_no": no, "fiscal_year": fy, "entity_code": code, "entity_name": name,
                          "fit": f.tier, "fit_score": f.score, "areas": " | ".join(f.areas),
                          "partner_brands": " | ".join(f.partner_brands), "other_brands": " | ".join(f.other_brands),
                          "fit_reason": f.reason, "key": key, "first_seen": first})

    def write(path, cols, rows):
        with open(path, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
            w.writeheader()
            w.writerows(rows)

    prev = OUT / "plans.csv"
    if prev.exists():
        n_prev = sum(1 for _ in csv.DictReader(open(prev, encoding="utf-8-sig")))
        if len(plans) < 0.9 * n_prev:
            log(f"only {len(plans)} plans vs {n_prev} last time - JONEPS probably failed; keeping the previous outputs")
            sys.exit(4)
    write(OUT / "plans.csv", PLAN_COLS, plans)
    write(OUT / "plan_items.csv", ITEM_COLS, items)
    write(hist_path, ["key", "first_seen"], [{"key": k, "first_seen": v} for k, v in hist.items()])
    from collections import Counter
    log(f"done | plans {len(plans)} by FY "
        f"{dict(Counter(p['fiscal_year'] for p in plans))} | items {len(items)} by fit "
        f"{dict(Counter(i['fit'] for i in items))}")


if __name__ == "__main__":
    main()
