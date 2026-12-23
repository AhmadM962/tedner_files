"""SenEye phase 3 - Pipeline: what entities plan to buy, and whether it has been tendered yet.

Joins:
  plans/plan_items.csv          (harvest_plans.py)   planned purchases, fit-scored
  intel/tenders.csv             (build_intel.py)     JONEPS tenders
  data/notices.csv              (harvest_archive.py) tenders on entity websites
  budget/<year>/it_budget.csv   (harvest_budget.py)  IT budget per entity
  accounts.csv                                       account managers

  python seneye\\build_pipeline.py

Writes intel/pipeline.csv (one row per in-scope planned item) and intel/pipeline_entities.csv
(one row per entity: planned IT items, tendered so far, IT budget next year vs this year).

Matching a plan item to a tender: same entity (code, or name for website notices), tender
published from July of the year before the plan's fiscal year, and similar wording: share of
meaningful words in common, plus a bonus for the same partner brand or solution area.
A match is a lead for the account manager to confirm, not proof.
"""
import csv
import re
import sys
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from fit import Fit, normalize  # noqa: E402

IN_SCOPE = {"core", "adjacent"}
MATCH_AT = 0.6      # confident match
MAYBE_AT = 0.45     # shown as 'possibly tendered' for the account manager to confirm
STOP = set(normalize(w) for w in """
توريد تركيب تشغيل شراء عطاء عطاءات صيانه تجديد اجهزه جهاز لوازم خدمات خدمه مشروع اعمال تقديم تطوير تحديث انشاء
نظام انظمه عقد اتفاقيه دعم فني ملحقات وملحقاتها متنوعه مختلفه للمركز للوزاره للدائره الوزاره الدائره المركز الهيئه
لعام سنه سنوي السنويه 2024 2025 2026 2027 2028 في من الى على مع او و ل عن the and for of to supply new
""".split())


def log(*a):
    print(datetime.now().strftime("%H:%M:%S"), *a, flush=True)


def read(p):
    p = Path(p)
    if not p.exists():
        log(f"  (missing {p}, skipped)")
        return []
    return list(csv.DictReader(open(p, encoding="utf-8-sig", newline="")))


def words(s):
    t = normalize(s)
    t = re.sub(r"[^\w\s]", " ", t)
    out = set()
    for w in t.split():
        if w.startswith("ال") and len(w) > 4:
            w = w[2:]
        for pre in ("وال", "بال", "لل", "و"):
            if w.startswith(pre) and len(w) - len(pre) >= 3:
                w = w[len(pre):]
                break
        if len(w) >= 3 and w not in STOP and not w.isdigit():
            out.add(w)
    return out


def day(s):
    s = (s or "").strip()[:10]
    for f in ("%d/%m/%Y", "%Y-%m-%d", "%Y/%m/%d", "%d-%m-%Y"):
        try:
            return datetime.strptime(s, f).date()
        except ValueError:
            pass
    return None


def match_window_start(fy, plan_published=None, request_date=None):
    """Earliest publication date a tender may have to count as the purchase of a plan item.

    A plan for fiscal year FY is carried out in FY (or shortly before it, once the plan is out).
    Yearly renewals look the same every year, so a wider window matches the FY2027 item
    "renew firewall licences" to the tender that renewed them in summer 2026 and hides the
    2027 opportunity as "tendered". Rule: from 1 January of FY, or from the day the plan was
    published / the item's request date when those are earlier - never before 1 July of the
    year before.
    """
    if not fy:
        return date(2000, 1, 1)
    start = date(fy, 1, 1)
    if plan_published and plan_published < start:
        start = plan_published
    if request_date and request_date < start:
        start = request_date
    return max(start, date(fy - 1, 7, 1))


def main():
    fit = Fit()
    accounts = {a["entity_code"]: a for a in read(HERE / "accounts.csv")}
    items = [i for i in read(HERE / "plans" / "plan_items.csv") if i["fit"] in IN_SCOPE]
    plans = {p["plan_no"]: p for p in read(HERE / "plans" / "plans.csv")}
    tenders = read(HERE / "intel" / "tenders.csv")
    notices = read(HERE / "data" / "notices.csv")

    by_code, by_name = defaultdict(list), defaultdict(list)
    for t in tenders:
        rec = {"no": t["tender_no"], "title": t["title"], "published": day(t["published"]), "status": t["status"],
               "areas": set(filter(None, t["areas"].split(" | "))),
               "brands": set(filter(None, t["partner_brands"].split(" | "))), "source": "JONEPS",
               "w": words(t["title"] + " " + t.get("title_en", ""))}
        if t["entity_code"]:
            by_code[t["entity_code"]].append(rec)
        by_name[normalize(t["entity"])].append(rec)
    for n in notices:
        f = fit.classify(n["title"], extra=n.get("summary", ""))
        rec = {"no": n.get("tender_no", ""), "title": n["title"], "published": day(n.get("published")),
               "status": "website notice", "areas": set(f.areas), "brands": set(f.partner_brands),
               "source": n.get("domain", "website"), "url": n.get("url", ""), "w": words(n["title"])}
        by_name[normalize(n.get("entity_ar") or n["entity"])].append(rec)

    budget = {}
    for y in ("2027", "2028"):
        for b in read(HERE / "budget" / y / "it_budget.csv"):
            if b["entity_code"]:
                budget[(b["entity_code"], y)] = b

    today = date.today()
    out = []
    for i in items:
        fy = int(i["fiscal_year"] or 0)
        since = match_window_start(fy, day(plans.get(i["plan_no"], {}).get("published", "")), day(i["request_date"]))
        cands = by_code.get(i["entity_code"], []) or by_name.get(normalize(i["entity_name"]), [])
        iw = words(i["item"] + " " + re.sub(r"^\[\d+\]\s*", "", i["classification"]))
        iareas = set(filter(None, i["areas"].split(" | ")))
        ibrands = set(filter(None, i["partner_brands"].split(" | ")))
        best, best_s = None, 0.0
        for t in cands:
            if not t["published"] or t["published"] < since:
                continue
            if not iw or not t["w"]:
                continue
            s = len(iw & t["w"]) / min(len(iw), len(t["w"]))  # overlap coefficient: short titles vs long ones
            if len(iw & t["w"]) < 2 and not (ibrands & t["brands"]):
                s *= 0.5
            if ibrands & t["brands"]:
                s += 0.3
            elif iareas & t["areas"]:
                s += 0.15
            if s > best_s:
                best, best_s = t, s
        req = day(i["request_date"])
        if best and best_s >= MATCH_AT:
            status = "tendered"
        elif best and best_s >= MAYBE_AT:
            status = "possibly tendered"
        elif req and req < today:
            status = "not tendered (request date passed)"
        elif req:
            status = "upcoming"
        else:
            status = "no date"
        acc = accounts.get(i["entity_code"], {})
        p = plans.get(i["plan_no"], {})
        out.append({
            "fiscal_year": i["fiscal_year"], "entity_code": i["entity_code"],
            "entity": acc.get("entity_name") or i["entity_name"], "account_manager": acc.get("account_manager", ""),
            "item": i["item"], "classification": i["classification"], "method": i["method"],
            "request_date": req.isoformat() if req else "", "est_cost": i.get("est_cost", ""),
            "fit": i["fit"], "fit_score": i["fit_score"], "area": (i["areas"].split(" | ")[0] if i["areas"] else ""),
            "partner_brands": i["partner_brands"], "other_brands": i["other_brands"],
            "status": status, "match_score": round(best_s, 2) if best else "",
            "tender_no": best["no"] if status.endswith("tendered") and not status.startswith("not") else "",
            "tender_title": best["title"] if status.endswith("tendered") and not status.startswith("not") else "",
            "tender_published": best["published"].isoformat() if status.endswith("tendered") and not status.startswith("not") else "",
            "tender_source": best["source"] if status.endswith("tendered") and not status.startswith("not") else "",
            "tender_url": best.get("url", "") if status.endswith("tendered") and not status.startswith("not") else "",
            "plan_no": i["plan_no"], "plan_published": p.get("published", ""), "source": i["source"],
            "first_seen": i.get("first_seen", ""),
        })

    # entity summary
    ents = {}
    for r in out:
        e = ents.setdefault(r["entity_code"] or r["entity"], {
            "entity_code": r["entity_code"], "entity": r["entity"], "account_manager": r["account_manager"],
            "plan_years": set(), "items": 0, "core": 0, "tendered": 0, "open_items": 0, "est_cost_open": 0,
            "brands": Counter()})
        e["plan_years"].add(r["fiscal_year"])
        e["items"] += 1
        e["core"] += r["fit"] == "core"
        e["tendered"] += r["status"] == "tendered"
        if r["status"] not in ("tendered", "possibly tendered") and r["fiscal_year"] >= str(today.year):
            e["open_items"] += 1
            e["est_cost_open"] += int(r["est_cost"] or 0)
        for b in filter(None, r["partner_brands"].split(" | ")):
            e["brands"][b] += 1
    rows = []
    for e in ents.values():
        b = budget.get((e["entity_code"], "2027"), {})
        rows.append({**{k: v for k, v in e.items() if k not in ("plan_years", "brands")},
                     "plan_years": " ".join(sorted(e["plan_years"])),
                     "partner_brands": " | ".join(x for x, _ in e["brands"].most_common(5)),
                     "it_budget_2027": b.get("it_2027", ""), "it_budget_2026": b.get("it_2026_reest", ""),
                     "it_budget_change_pct": b.get("change_pct", ""), "budget_top_project": b.get("top_project", "")})

    def write(path, rws):
        cols = list(rws[0].keys()) if rws else ["empty"]
        with open(path, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.DictWriter(fh, fieldnames=cols)
            w.writeheader()
            w.writerows(rws)

    out.sort(key=lambda r: (r["fiscal_year"], r["fit"] == "core", r["request_date"] or "9999"), reverse=True)
    write(HERE / "intel" / "pipeline.csv", out)
    write(HERE / "intel" / "pipeline_entities.csv", sorted(rows, key=lambda r: -r["items"]))
    log(f"pipeline: {len(out)} in-scope planned items | by status {dict(Counter(r['status'] for r in out))} | "
        f"by FY {dict(Counter(r['fiscal_year'] for r in out))} | entities {len(rows)}")


if __name__ == "__main__":
    main()
