#!/usr/bin/env python3
"""
SenEye - entity directory and account managers
==============================================
Builds / refreshes seneye/accounts.csv: every public entity seen on JONEPS,
with a category and a provisional account manager.

    python seneye\\entities.py

accounts.csv is YOURS to edit (Excel: keep it as "CSV UTF-8"):
  entity_code      JONEPS organisation code - the key, don't change it
  entity_name      as JONEPS writes it
  category         grouping (edit freely)
  account_manager  who owns it - replace the provisional "AM 1 - ..." names
  am_email         where that manager's alerts go (blank = sales manager)
  priority_account "yes" = one of Seniors IT's named accounts
  it_tenders, core_tenders, last_it_tender  (refreshed each run, read-only)

Re-running only ADDS new entities and refreshes the read-only counts; it never
overwrites category / account_manager / am_email / priority_account you edited.
"""
import csv
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
ACCOUNTS_CSV = HERE / "accounts.csv"
sys.path.insert(0, str(HERE))
from fit import Fit, normalize  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

# Seniors IT's named accounts (normalized Arabic pattern -> account)
NAMED_ACCOUNTS = [
    ("مركز الملكه رانيا", "Ministry of Education - Queen Rania Center"),
    ("وزاره التربيه", "Ministry of Education - Queen Rania Center"),
    ("وزاره الصناعه", "Ministry of Industry and Trade"),
    ("مراقبه الشركات", "Companies Control Department"),
    ("الاشغال العامه", "Ministry of Public Works and Housing"),
    ("وزاره الماليه", "Ministry of Finance"),
    ("دائره ضريبه", "Ministry of Finance"),
    ("الجمارك", "Ministry of Finance"),
    ("دائره الموازنه", "Ministry of Finance"),
    ("وزاره الاستثمار", "Ministry of Investment"),
    ("وزاره الخارجيه", "Ministry of Foreign Affairs"),
    ("وزاره العمل", "Ministry of Labor"),
    ("وزاره الاوقاف", "Ministry of Awqaf"),
    ("وزاره التخطيط", "Ministry of Planning"),
    ("وزاره الشباب", "Ministry of Youth"),
    ("وزاره السياحه", "Ministry of Tourism"),
    ("الاداره المحليه", "Ministry of Local Administration"),
    ("وزاره الثقافه", "Ministry of Culture"),
    ("الاتصال الحكومي", "Ministry of Government Communication"),
    ("التنميه الاجتماعيه", "Ministry of Social Development"),
    ("الطيران المدني", "Civil Aviation Regulatory Commission"),
    ("امانه عمان", "Greater Amman Municipality"),
    ("بورصه عمان", "Amman Stock Exchange"),
    ("هيئه الاوراق الماليه", "Jordan Securities Commission"),
    ("مؤسسه ولي العهد", "Crown Prince Foundation"),
    ("الصوامع", "Jordan Silos and Supply General Company"),
    ("مياه اليرموك", "Yarmouk Water"),
    ("تطوير السياحه", "National Company for Tourism Development"),
    ("البترول الوطنيه", "National Petroleum Company"),
    ("جامعه عجلون", "Ajloun National University"),
    ("الحسين بن طلال", "Al Hussein Bin Talal University"),
    ("شبكه الجامعات", "Jordanian Universities Network"),
    ("جامعه اليرموك", "Yarmouk University"),
    ("النزاهه", "Jordan Integrity and Anti-Corruption Commission"),
    ("وكاله الانباء", "Petra News Agency"),
    ("الطاقه الذريه", "Jordan Atomic Energy Commission"),
    ("قاضي القضاه", "Supreme Judge Department"),
    ("الخدمات الطبيه الملكيه", "Royal Medical Services"),
    ("الجغرافي الملكي", "Royal Jordanian Geographic Centre"),
    ("صندوق توفير البريد", "Jordan Postal Saving Fund"),
    ("ال البيت", "Al al-Bayt University"),
    ("الاحصاءات العامه", "Department of Statistics"),
    ("غذاء والدواء", "General Food and Drug Administration"),
    ("المشتريات الحكوميه", "Government Procurement Department"),
    ("الاراضي والمساحه", "Department of Lands and Survey"),
    ("الخدمه والاداره العامه", "Public Service and Administration Authority"),
    ("تنظيم قطاع الاتصالات", "Telecommunications Regulatory Commission"),
    ("الهيئه المستقله للانتخاب", "Independent Election Commission"),
]
_NAMED = [(re.compile(p), n) for p, n in NAMED_ACCOUNTS]

# category -> provisional account manager (replace the names in accounts.csv)
CATEGORIES = [
    ("Justice & judiciary", r"العدل|القضائي|قاضي القضاه|المحاكم|ديوان التشريع|النزاهه", "AM 6 - Justice, Cyber & Digital"),
    ("Cyber, digital & security", r"السيبراني|الاقتصاد الرقمي|الداخليه|الدفاع المدني|الامن العام|الاحوال المدنيه|الجوازات", "AM 6 - Justice, Cyber & Digital"),
    ("Finance, revenue & customs", r"الماليه|الجمارك|ضريبه|الموازنه|الاراضي والمساحه|المشتريات الحكوميه|العطاءات الحكوميه|البنك المركزي|الضمان الاجتماعي|مراقبه الشركات|الاوراق الماليه|بورصه|المحاسبه", "AM 2 - Finance & Revenue"),
    ("Health", r"الصحه|مستشفى|الاوبئه|غذاء والدواء|التامين الصحي|الخدمات الطبيه", "AM 4 - Health & Education"),
    ("Education & universities", r"جامعه|التربيه|التعليم|كليه|مدارس|البحث العلمي|شبكه الجامعات", "AM 4 - Health & Education"),
    ("Municipalities & local", r"بلديه|امانه|مجلس الخدمات|الاداره المحليه|محافظه", "AM 5 - Municipalities & State Companies"),
    ("Regulators & commissions", r"هيئه|مجلس", "AM 3 - Regulators & Agencies"),
    ("State companies & authorities", r"شركه|سلطه|المؤسسه|مؤسسه", "AM 5 - Municipalities & State Companies"),
    ("Ministries", r"وزاره", "AM 1 - Ministries"),
    ("Departments & agencies", r".", "AM 3 - Regulators & Agencies"),
]
_CATS = [(n, re.compile(p), am) for n, p, am in CATEGORIES]

COLS = ["entity_code", "entity_name", "category", "account_manager", "am_email", "priority_account",
        "named_account", "it_tenders", "core_tenders", "last_it_tender"]


def named_account(name):
    t = normalize(name)
    for rx, n in _NAMED:
        if rx.search(t):
            return n
    return ""


def category_of(name):
    t = normalize(name)
    for n, rx, am in _CATS:
        if rx.search(t):
            return n, am
    return "Departments & agencies", "AM 3 - Regulators & Agencies"


def split_entity(e):
    m = re.match(r"\s*(.*?)\s*\[(\d+)\]\s*$", e or "")
    return (m.group(2), m.group(1)) if m else ("", (e or "").strip())


def owner_of(row):
    """The entity a tender is FOR: requesting entity if JONEPS records one,
    else the procuring entity (MoDEE's on-behalf tenders name the client
    only in the title - see joneps_notes.md)."""
    code, name = split_entity(row.get("requesting_entity", ""))
    if code:
        return code, name
    return split_entity(row.get("procuring_entity", ""))


def load_accounts():
    if not ACCOUNTS_CSV.exists():
        return {}
    with open(ACCOUNTS_CSV, encoding="utf-8-sig") as f:
        return {r["entity_code"]: r for r in csv.DictReader(f)}


def main():
    fit = Fit()
    stats = {}
    sys.path.insert(0, str(HERE))
    from joneps_status import harvest_files
    for p in harvest_files():
        for r in csv.DictReader(open(p, encoding="utf-8-sig")):
            code, name = owner_of(r)
            if not code:
                continue
            s = stats.setdefault(code, {"name": name, "it": 0, "core": 0, "last": ""})
            tier = fit.classify(r["title"], r.get("title_en", ""), r.get("sub_tender_type", ""),
                                tender_type=r.get("tender_type", "")).tier
            if tier in ("core", "adjacent"):
                s["it"] += 1
                s["core"] += tier == "core"
                d = r.get("publication_date", "")[-4:] + r.get("publication_date", "")[3:5] + r.get("publication_date", "")[:2]
                if d > s["last"].replace("-", ""):
                    s["last"] = f"{d[:4]}-{d[4:6]}-{d[6:]}"
    existing = load_accounts()
    added = 0
    for code, s in stats.items():
        row = existing.get(code)
        if row is None:
            cat, am = category_of(s["name"])
            na = named_account(s["name"])
            row = {"entity_code": code, "entity_name": s["name"], "category": cat, "account_manager": am,
                   "am_email": "", "priority_account": "yes" if na else "", "named_account": na}
            existing[code] = row
            added += 1
        row.update({"it_tenders": s["it"], "core_tenders": s["core"], "last_it_tender": s["last"]})
    # entities with a JONEPS procurement plan but no tender yet (harvest_plans.py)
    plans_csv = HERE / "plans" / "plans.csv"
    if plans_csv.exists():
        for p in csv.DictReader(open(plans_csv, encoding="utf-8-sig")):
            code, name = p.get("entity_code", "").strip(), p.get("entity_name", "").strip()
            if not code or code in existing:
                continue
            cat, am = category_of(name)
            na = named_account(name)
            existing[code] = {"entity_code": code, "entity_name": name, "category": cat, "account_manager": am,
                              "am_email": "", "priority_account": "yes" if na else "", "named_account": na,
                              "it_tenders": 0, "core_tenders": 0, "last_it_tender": ""}
            added += 1
    rows = sorted(existing.values(), key=lambda r: (-int(r.get("core_tenders") or 0), -int(r.get("it_tenders") or 0)))
    with open(ACCOUNTS_CSV, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    print(f"accounts.csv: {len(rows)} entities ({added} new) | with IT tenders: "
          f"{sum(1 for r in rows if int(r.get('it_tenders') or 0))} | named accounts: "
          f"{sum(1 for r in rows if r.get('priority_account') == 'yes')}")


if __name__ == "__main__":
    main()
