"""SenEye renewal radar v0: find IT purchases each entity repeats on a cycle,
and forecast when the next tender should appear.
Input : joneps_data/harvest.csv + joneps_data/harvest_2018_2023.csv
Output: analysis/renewal_forecast.csv"""
import csv, re, statistics, collections
from datetime import date, datetime, timedelta

BASE = __file__.rsplit("analysis", 1)[0] + "joneps_data/"
TODAY = date.today()

def n(s):
    s = (s or "").lower()
    s = re.sub("[ً-ْـ]", "", s)
    for a, b in (("أ","ا"),("إ","ا"),("آ","ا"),("ى","ي"),("ة","ه")): s = s.replace(a, b)
    return s

IT = ["حاسوب","برمجيات","رخص","ترخيص","تراخيص","شبك","خوادم","خادم","سيرفر","جدار","امن المعلومات","سيبران",
      "نسخ احتياطي","تخزين","مركز البيانات","فيروسات","firewall","license","licence","fortinet","fortigate","palo",
      "cisco","سيسكو","veeam","microsoft","مايكروسوفت","oracle","اوراكل","vmware","kaspersky","sophos","backup",
      "server","network","antivirus","storage","db2","sun","adobe","arcgis","نظام","انظمه","برامج","برنامج","اجهزه حمايه","حمايه"]
RECUR = ["تجديد","اشتراك","رخص","ترخيص","تراخيص","license","licence","renew","subscription","support","دعم فني",
         "صيانه","ادامه","اتفاقيه صيانه","maintenance"]
NOT_IT = ["حريق","اطفاء","انذار","تكييف","مصاعد","مصعد","كهرباء","مولد","طبي","طبيه","اشعه","مختبر","مركبات","سيارات",
          "مياه","تنظيف","حراسه","ابنيه","مباني","اثاث","زراعي","مطبخ","غاز"]
STOP = set("عطاء العطاء الخاص الخاصه بـ شراء توريد تركيب خدمات خدمه لوزاره وزاره لدائره دائره في من على الى مع عن و او "
           "استدراج عروض رقم لعام لسنه للعام مركز الوزاره المديريات المديريه التابعه الرئيسيه وملحقاتها for the of and to".split())

def parse(d):
    try: return datetime.strptime(d.strip()[:10], "%d/%m/%Y").date()
    except Exception: return None

def owner(r):
    e = (r.get("requesting_entity") or "").strip() or r["procuring_entity"]
    return re.sub(r"\[\d+\]", "", e).strip()

def toks(t):
    t = n(t); t = re.sub(r"[0-9/\\()\[\]\-_.،,:]+", " ", t)
    return {w[2:] if w.startswith("ال") and len(w) > 4 else w for w in t.split() if len(w) > 2 and w not in STOP}

rows, seen = [], set()
for f in ("harvest.csv", "harvest_2018_2023.csv"):
    for r in csv.DictReader(open(BASE + f, encoding="utf-8")):
        k = r["tender_no"].split("-")[0]  # same tender re-issued (-01,-02) = one event
        if k in seen: continue
        seen.add(k); rows.append(r)

cands = []
for r in rows:
    t = n(r["title"] + " " + r.get("title_en", ""))
    if any(k in t for k in IT) and any(k in t for k in RECUR) and not any(k in t for k in NOT_IT):
        d = parse(r["publication_date"]) or parse(r["deadline"])
        if d: cands.append((owner(r), d, r, toks(r["title"])))

# cluster per owner by title similarity (Jaccard >= 0.5)
by_owner = collections.defaultdict(list)
for c in cands: by_owner[c[0]].append(c)
out = []
for own, items in by_owner.items():
    clusters = []
    for it in sorted(items, key=lambda x: x[1]):
        for cl in clusters:
            a, b = it[3], cl["toks"]
            if a and b and len(a & b) / len(a | b) >= 0.5:
                cl["items"].append(it); cl["toks"] |= it[3]; break
        else:
            clusters.append({"toks": set(it[3]), "items": [it]})
    for cl in clusters:
        ds = sorted(x[1] for x in cl["items"])
        events = [ds[0]]                       # merge re-tenders within 150 days
        for d in ds[1:]:
            if (d - events[-1]).days > 150: events.append(d)
        if len(events) < 2: continue
        gaps = [(b - a).days for a, b in zip(events, events[1:])]
        cyc = statistics.median(gaps)
        if not 270 <= cyc <= 1300: continue   # 9 months .. ~3.5 years
        nxt = events[-1] + timedelta(days=cyc)
        spread = (max(gaps) - min(gaps)) if len(gaps) > 1 else None
        conf = "high" if len(events) >= 3 and spread is not None and spread <= 120 else ("medium" if len(events) >= 3 else "low")
        last = max(cl["items"], key=lambda x: x[1])[2]
        out.append({
            "entity": own, "subject": last["title"].strip()[:140],
            "cycle_months": round(cyc / 30.4), "times_seen": len(events),
            "history": " | ".join(e.strftime("%m/%Y") for e in events),
            "last_tender_no": last["tender_no"], "next_expected": nxt.strftime("%m/%Y"),
            "days_from_today": (nxt - TODAY).days, "confidence": conf,
        })

out.sort(key=lambda x: x["days_from_today"])
with open(BASE.replace("joneps_data/", "analysis/") + "renewal_forecast.csv", "w", encoding="utf-8-sig", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(out[0])); w.writeheader(); w.writerows(out)

print(f"tenders combined: {len(rows)} | recurring-IT candidates: {len(cands)} | recurring purchases found: {len(out)}")
print("confidence:", collections.Counter(o["confidence"] for o in out))
win = [o for o in out if -90 <= o["days_from_today"] <= 270]
print(f"\nDUE from 3 months ago to 9 months ahead: {len(win)}")
for o in win:
    print(f"  {o['next_expected']} [{o['confidence']:6}] every ~{o['cycle_months']:2}m seen {o['times_seen']}x ({o['history']}) | {o['entity'][:38]} | {o['subject'][:70]}")
