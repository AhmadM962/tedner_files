#!/usr/bin/env python3
"""
SenEye - weekly "top 10" and executive brief
============================================
Ranks what Seniors IT could chase this week and writes a one-page brief in English and Arabic.
It reads the dashboard's own data files (C:\\SenEye\\data), so the brief and the site always agree.

    python seneye\\build_brief.py                    # writes the files below
    python seneye\\build_brief.py --email            # also e-mails the brief (EMAIL_TO in .env)
    python seneye\\build_brief.py --site D:\\SenEye   # another site folder

Outputs
    <site>\\data\\top.csv            every scored opportunity, best first (the site's "This week" section)
    seneye\\intel\\top10.csv         the same list, kept with the intel tables
    seneye\\intel\\brief.html        the brief (English, then Arabic)

What is ranked
    open tender        in-scope JONEPS tender still accepting bids
    outside JONEPS     in-scope tender on an entity's own website, deadline not passed
    donor-funded       open World Bank / EU notice
    renewal            contract due for renewal: out to tender now, due, or within 90 days
    planned purchase   in-scope procurement-plan item whose request date is within -30..+60 days

The score (0-100) is a sum of visible parts - see score(). It orders attention; it is not a win probability.
Standard library only.
"""
import argparse
import csv
import html
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

KIND_EN = {"tender": "Open tender", "outside": "Open tender (outside JONEPS)", "donor": "Donor-funded tender",
           "renewal": "Renewal", "plan": "Planned purchase"}
KIND_AR = {"tender": "عطاء مفتوح", "outside": "عطاء مفتوح (خارج JONEPS)", "donor": "عطاء ممول من جهة مانحة",
           "renewal": "تجديد عقد", "plan": "بند في خطة الشراء"}


def today_amman():
    return datetime.now(timezone(timedelta(hours=3))).date()


def read(path):
    if not path.exists():
        return []
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def num(v):
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return 0.0


def day(s):
    s = (s or "").strip()[:10]
    for f in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(s, f).date()
        except ValueError:
            pass
    return None


def yes(v):
    return str(v).strip().lower() in ("yes", "true", "1")


# ----------------------------------------------------------------------------- scoring
def score(c, buyer=None, cover=None):
    """c: candidate dict (kind, fit, partner_brand, client, days, stage, value, incumbent_us).
    buyer: that entity's row from buyers.csv; cover: its row from coverage.csv.
    -> (points 0..100, [(code, params)]) - every point is explained by one reason."""
    pts, why = 0, []

    def add(p, code, **params):
        nonlocal pts
        pts += p
        why.append((code, params))

    add(30 if c.get("fit") == "core" else 15, "core" if c.get("fit") == "core" else "adjacent")
    if c.get("partner_brand"):
        add(20, "partner", brand=c["partner_brand"])
    if c.get("client"):
        add(15, "client")
    if buyer and num(buyer.get("opened")) >= 5 and buyer.get("low_comp_share") not in ("", None):
        share = num(buyer["low_comp_share"])
        if share >= 0.3:
            add(round(10 * share), "lowcomp", pct=round(share * 100))
    if buyer and num(buyer.get("tenders")) >= 5 and num(buyer.get("cancel_rate")) >= 0.25:
        add(-5, "cancels", pct=round(num(buyer["cancel_rate"]) * 100))
    if cover and num(cover.get("seniors_it_bids")) > 0:
        add(5, "history")
    if c.get("incumbent_us"):
        add(10, "incumbent")
    kind, days = c.get("kind"), c.get("days")
    if kind in ("tender", "outside", "donor"):
        add(20, "open")
        if days is not None:
            add(10 if 4 <= days <= 14 else (6 if 15 <= days <= 30 else 3), "closes", days=days)
    elif kind == "renewal":
        stage = c.get("stage")
        add({"open now": 20, "due": 13, "next 90 days": 10}.get(stage, 5), "stage_" + str(stage).replace(" ", "_"))
        if c.get("term_assumed"):
            add(-3, "assumed")
    elif kind == "plan":
        add(-8, "plan_only")  # a plan line is an intention; dates slip
        if days is not None:
            add(4 if -30 <= days <= 30 else 2, "planned", days=days)
    v = num(c.get("value"))
    if v >= 100000:
        add(10, "value", jod=round(v))
    elif v >= 20000:
        add(5, "value", jod=round(v))
    return max(0, min(100, pts)), why


def reason_text(why, lang="en"):
    en = {"core": "in our core solutions", "adjacent": "infrastructure / cyber next to our portfolio",
          "partner": "partner brand: {brand}", "client": "existing client",
          "lowcomp": "few rivals at this buyer ({pct}% of its tenders drew two bidders or fewer)",
          "cancels": "buyer cancels often ({pct}% of its tenders)", "history": "Seniors IT has bid here before",
          "incumbent": "Seniors IT is the incumbent", "open": "accepting bids now", "closes": "closes in {days} days",
          "stage_open_now": "its replacement tender is out now", "stage_due": "renewal due - tender expected any day",
          "stage_next_90_days": "renewal expected within 90 days", "stage_later": "renewal later this year",
          "assumed": "date assumes a one-year term", "planned": "planned request date {when}",
          "plan_only": "in the procurement plan, not yet a tender",
          "value": "last value {jod:,} JOD"}
    ar = {"core": "ضمن حلولنا الأساسية", "adjacent": "بنية تحتية / أمن سيبراني قريب من حلولنا",
          "partner": "علامة شريكة: {brand}", "client": "عميل حالي",
          "lowcomp": "منافسة قليلة لدى هذه الجهة ({pct}% من عطاءاتها جذبت عرضين أو أقل)",
          "cancels": "الجهة تلغي عطاءاتها كثيراً ({pct}%)", "history": "سبق أن قدّمنا عرضاً لدى هذه الجهة",
          "incumbent": "نحن المورّد الحالي", "open": "يستقبل العروض الآن", "closes": "يغلق خلال {days} يوماً",
          "stage_open_now": "عطاء التجديد مطروح الآن", "stage_due": "التجديد مستحق - يُتوقع طرحه في أي يوم",
          "stage_next_90_days": "يُتوقع التجديد خلال 90 يوماً", "stage_later": "تجديد لاحقاً هذا العام",
          "assumed": "التاريخ يفترض مدة سنة واحدة", "planned": "تاريخ الطلب المخطط {when}",
          "plan_only": "ضمن خطة الشراء ولم يُطرح بعد",
          "value": "قيمة آخر عقد {jod:,} دينار"}
    table = ar if lang == "ar" else en
    out = []
    for code, params in why:
        p = dict(params)
        if code == "planned":
            d = p.get("days", 0)
            p["when"] = (f"in {d} days" if d >= 0 else f"{-d} days ago") if lang == "en" else \
                (f"بعد {d} يوماً" if d >= 0 else f"قبل {-d} يوماً")
        out.append(table.get(code, code).format(**p))
    return "; ".join(out) if lang == "en" else "؛ ".join(out)


# ----------------------------------------------------------------------------- candidates
def candidates(data, today):
    out = []
    for r in read(data / "tenders.csv"):
        dl = day(r.get("deadline"))
        if "ملغي" in r["status"] or r.get("bidders", "").strip() or num(r.get("awarded_value")) or not dl or dl < today:
            continue
        out.append({"kind": "tender", "title": r["title"], "entity": r["entity"], "am": r["account_manager"],
                    "fit": r["fit"], "partner_brand": r.get("partner_brands", "").split(" | ")[0],
                    "client": yes(r.get("client")), "when": dl, "days": (dl - today).days,
                    "url": r.get("joneps_url", ""), "ref": r["tender_no"], "area": r.get("area", "")})
    for r in read(data / "outside.csv"):
        dl = day(r.get("deadline"))
        if not dl or dl < today:
            continue
        out.append({"kind": "outside", "title": r["title"][:200], "entity": r["entity"], "am": r["account_manager"],
                    "fit": r["fit"], "partner_brand": "", "client": yes(r.get("client")), "when": dl,
                    "days": (dl - today).days, "url": r.get("url", ""), "ref": r.get("tender_no", ""),
                    "area": r.get("area", "")})
    for r in read(data / "donors.csv"):
        dl = day(r.get("deadline"))
        if r.get("open") != "yes" or (dl and dl < today):
            continue
        out.append({"kind": "donor", "title": r["title"], "entity": r["entity"], "am": r["account_manager"],
                    "fit": r["fit"], "partner_brand": r.get("partner_brands", "").split(" | ")[0],
                    "client": yes(r.get("client")), "when": dl, "days": (dl - today).days if dl else None,
                    "url": r.get("url", ""), "ref": r.get("notice_id", ""), "area": r.get("area", "")})
    for r in read(data / "renewals.csv"):
        if r.get("stage") not in ("open now", "due", "next 90 days"):
            continue
        et = day(r.get("expected_tender"))
        if r["stage"] == "due" and et and (today - et).days > 60:
            continue  # expected long ago and never seen again: not a live lead
        when = day(r.get("successor_deadline")) if r["stage"] == "open now" else et
        brand = r.get("brand", "").split(" | ")[0] if yes(r.get("partner_brand")) else ""
        out.append({"kind": "renewal", "title": r["title"], "entity": r["entity"], "am": r["account_manager"],
                    "fit": "core" if brand else "adjacent", "partner_brand": brand, "client": yes(r.get("client")),
                    "when": when, "days": (when - today).days if when else None, "stage": r["stage"],
                    "value": r.get("last_value", ""), "incumbent_us": yes(r.get("seniors_it_incumbent")),
                    "term_assumed": yes(r.get("term_assumed")), "area": r.get("area", ""),
                    "url": (r.get("successor_url") if r["stage"] == "open now" else "") or r.get("joneps_url", ""),
                    "ref": r.get("successor_no") if r["stage"] == "open now" else r["tender_no"],
                    "incumbent": r.get("incumbent", "")})
    for r in read(data / "pipeline.csv"):
        rd = day(r.get("request_date"))
        if not rd or r.get("status") in ("tendered", "possibly tendered") or not (-30 <= (rd - today).days <= 60):
            continue
        out.append({"kind": "plan", "title": r["item"], "entity": r["entity"], "am": r["account_manager"],
                    "fit": r["fit"], "partner_brand": r.get("partner_brands", "").split(" | ")[0],
                    "client": yes(r.get("client")), "when": rd, "days": (rd - today).days, "value": r.get("est_cost", ""),
                    "url": "", "ref": r.get("plan_no", ""), "area": r.get("area", "")})
    return out


def spread(rows, top=10, per_entity=2):
    """Keep the first `top` places varied: at most `per_entity` rows from one buyer. Rows pushed out
    keep their score and follow straight after, in order."""
    head, held, count = [], [], defaultdict(int)
    for i, c in enumerate(rows):
        if len(head) >= top:
            return head + sorted(held + rows[i:], key=lambda c: -c["score"])
        if count[c["entity"]] < per_entity:
            head.append(c)
            count[c["entity"]] += 1
        else:
            held.append(c)
    return head + held


def rank(data, today):
    buyers = {r["entity"]: r for r in read(data / "buyers.csv")}
    cover = {r["entity"]: r for r in read(data / "coverage.csv")}
    rows, seen = [], set()
    for c in candidates(data, today):
        key = (c["kind"], c["entity"], c["title"][:80])
        if key in seen:
            continue
        seen.add(key)
        c["score"], c["why"] = score(c, buyers.get(c["entity"]), cover.get(c["entity"]))
        rows.append(c)
    rows.sort(key=lambda c: (-c["score"], c["days"] if c["days"] is not None else 999, c["title"]))
    rows = spread(rows)
    for i, c in enumerate(rows, 1):
        c["rank"] = i
    return rows


# ----------------------------------------------------------------------------- the brief
def week_facts(data, today):
    meta = {r["key"]: r["value"] for r in read(data / "meta.csv")}
    asof = min(today, day(meta.get("joneps_published_to")) or today)   # JONEPS facts run to this day
    tenders = read(data / "tenders.csv")
    new = [r for r in tenders if (day(r["published"]) or date.min) > asof - timedelta(days=7)]
    awards = [r for r in tenders if (day(r.get("award_date")) or date.min) > asof - timedelta(days=7) and num(r["awarded_value"])]
    month = [r for r in tenders if (day(r.get("award_date")) or date.min) > asof - timedelta(days=30) and num(r["awarded_value"])]
    winners = defaultdict(lambda: [0, 0.0])
    for r in month:
        w = r["winners"].split(" | ")[0]
        winners[w][0] += 1
        winners[w][1] += num(r["awarded_value"])
    closing = [r for r in tenders if "ملغي" not in r["status"] and not r.get("bidders", "").strip()
               and (day(r.get("deadline")) or date.min) >= today and (day(r["deadline"]) - today).days <= 7]
    ren = read(data / "renewals.csv")
    health = defaultdict(int)
    for r in read(HERE / "health" / "source_health.csv"):
        health[r["flag"]] += 1
    return {"asof": asof, "stale_days": (today - asof).days, "new": new, "new_core": [r for r in new if r["fit"] == "core"],
            "awards": awards, "award_value": sum(num(r["awarded_value"]) for r in awards),
            "month_awards": len(month), "month_value": sum(num(r["awarded_value"]) for r in month),
            "winners": sorted(winners.items(), key=lambda kv: -kv[1][1])[:5], "closing": closing,
            "ren_open": [r for r in ren if r.get("stage") == "open now"],
            "ren_due_partner": [r for r in ren if r.get("stage") in ("due", "next 90 days") and yes(r.get("partner_brand"))
                                and not yes(r.get("seniors_it_incumbent"))
                                and (today - (day(r["expected_tender"]) or today)).days <= 60],
            "health": dict(health)}


def brief_html(rows, facts, today):
    e = html.escape
    top = rows[:10]
    d = lambda x: x.strftime("%d %b %Y") if x else ""
    css = ("font-family:Segoe UI,Tahoma,Arial,sans-serif;max-width:860px;color:#1a1a1a;line-height:1.45")
    th = "text-align:{a};padding:6px 8px;border-bottom:2px solid #c00;font-size:12px;color:#555"
    td = "padding:7px 8px;border-bottom:1px solid #e6e6e6;vertical-align:top;font-size:13px"

    def table(lang):
        a = "right" if lang == "ar" else "left"
        heads = ["#", "الفرصة", "الجهة", "الموعد", "النقاط", "لماذا"] if lang == "ar" else \
            ["#", "Opportunity", "Entity", "When", "Score", "Why"]
        out = [f"<table style='border-collapse:collapse;width:100%'><tr>" +
               "".join(f"<th style='{th.format(a=a)}'>{h}</th>" for h in heads) + "</tr>"]
        for c in top:
            kind = (KIND_AR if lang == "ar" else KIND_EN)[c["kind"]]
            title = e(c["title"][:150])
            link = f"<a href='{e(c['url'])}'>{title}</a>" if c["url"].startswith("http") else title
            out.append(f"<tr><td style='{td}'>{c['rank']}</td>"
                       f"<td style='{td}' dir='auto'><small style='color:#c00'>{kind}</small><br>{link}</td>"
                       f"<td style='{td}' dir='auto'>{e(c['entity'])}</td><td style='{td};white-space:nowrap'>{d(c['when'])}</td>"
                       f"<td style='{td}'><b>{c['score']}</b></td>"
                       f"<td style='{td}' dir='auto'>{e(reason_text(c['why'], lang))}</td></tr>")
        out.append("</table>")
        return "".join(out)

    f = facts
    stale_en = (f" <b style='color:#c00'>JONEPS data is {f['stale_days']} days old - run the weekly refresh.</b>"
                if f["stale_days"] > 7 else "")
    stale_ar = (f" <b style='color:#c00'>بيانات JONEPS عمرها {f['stale_days']} يوماً - يجب تشغيل التحديث الأسبوعي.</b>"
                if f["stale_days"] > 7 else "")
    hl = f["health"]
    kinds = defaultdict(int)
    for c in rows:
        kinds[c["kind"]] += 1
    win_en = "".join(f"<li dir='auto'>{e(w)} - {n} award(s), {v:,.0f} JOD</li>" for w, (n, v) in f["winners"]) or "<li>No awards in the period.</li>"
    win_ar = "".join(f"<li dir='auto'>{e(w)} - {n} إحالة، {v:,.0f} دينار</li>" for w, (n, v) in f["winners"]) or "<li>لا إحالات في هذه الفترة.</li>"
    en = f"""
<div style='{css}'>
<h2 style='color:#c00;margin-bottom:2px'>SenEye weekly brief - {d(today)}</h2>
<p style='color:#666;margin-top:0'>JONEPS data to {d(f['asof'])}.{stale_en}</p>
<h3>What changed in the 7 days to {d(f['asof'])}</h3>
<ul>
<li><b>{len(f['new'])}</b> new in-scope tenders on JONEPS, <b>{len(f['new_core'])}</b> of them core.</li>
<li><b>{len(f['awards'])}</b> in-scope awards worth <b>{f['award_value']:,.0f} JOD</b>.</li>
<li><b>{len(rows)}</b> live opportunities are being tracked: {kinds['tender'] + kinds['outside'] + kinds['donor']} open tenders, {kinds['renewal']} renewals, {kinds['plan']} planned purchases near their request date.</li>
</ul>
<h3>Top 10 to chase this week</h3>
{table('en')}
<p style='color:#666;font-size:12px'>The score orders attention (fit, partner brand, client, competition at the buyer, timing, size). It is not a win probability.</p>
<h3>Risks</h3>
<ul>
<li><b>{len(f['closing'])}</b> in-scope tenders close within 7 days.</li>
<li><b>{len(f['ren_due_partner'])}</b> renewals on partner brands are due or within 90 days where Seniors IT is not the incumbent.</li>
<li>Sources: {hl.get('BROKEN', 0)} failing, {hl.get('EMPTY', 0)} gone quiet, {hl.get('UNVERIFIED', 0)} never returned a tender.</li>
</ul>
<h3>Competitor moves - awards in the 30 days to {d(f['asof'])}</h3>
<p>{f['month_awards']} in-scope awards worth {f['month_value']:,.0f} JOD. Largest winners:</p>
<ol>{win_en}</ol>
</div>"""
    ar = f"""
<div dir='rtl' style='{css};text-align:right;margin-top:28px;border-top:3px solid #c00;padding-top:10px'>
<h2 style='color:#c00;margin-bottom:2px'>موجز SenEye الأسبوعي - {today.strftime('%d/%m/%Y')}</h2>
<p style='color:#666;margin-top:0'>بيانات JONEPS حتى {f['asof'].strftime('%d/%m/%Y')}.{stale_ar}</p>
<h3>ما الجديد خلال الأيام السبعة حتى {f['asof'].strftime('%d/%m/%Y')}</h3>
<ul>
<li><b>{len(f['new'])}</b> عطاء جديد ضمن نطاق عملنا على JONEPS، منها <b>{len(f['new_core'])}</b> ضمن الحلول الأساسية.</li>
<li><b>{len(f['awards'])}</b> إحالة ضمن النطاق بقيمة <b>{f['award_value']:,.0f} دينار</b>.</li>
<li>نتابع <b>{len(rows)}</b> فرصة قائمة: {kinds['tender'] + kinds['outside'] + kinds['donor']} عطاء مفتوح، {kinds['renewal']} تجديد عقد، {kinds['plan']} بند في خطط الشراء اقترب موعده.</li>
</ul>
<h3>أهم 10 فرص هذا الأسبوع</h3>
{table('ar')}
<p style='color:#666;font-size:12px'>النقاط ترتّب الأولويات (الملاءمة، العلامة الشريكة، العميل، المنافسة لدى الجهة، التوقيت، الحجم) وليست احتمال فوز.</p>
<h3>مخاطر تستحق الانتباه</h3>
<ul>
<li><b>{len(f['closing'])}</b> عطاء ضمن النطاق يغلق خلال 7 أيام.</li>
<li><b>{len(f['ren_due_partner'])}</b> تجديد على علامات شريكة مستحق أو خلال 90 يوماً ولسنا المورّد الحالي فيه.</li>
<li>المصادر: {hl.get('BROKEN', 0)} متعطل، {hl.get('EMPTY', 0)} توقف عن النشر، {hl.get('UNVERIFIED', 0)} لم يُقرأ منه أي عطاء.</li>
</ul>
<h3>تحركات المنافسين - الإحالات خلال 30 يوماً حتى {f['asof'].strftime('%d/%m/%Y')}</h3>
<p>{f['month_awards']} إحالة ضمن النطاق بقيمة {f['month_value']:,.0f} دينار. أكبر الفائزين:</p>
<ol>{win_ar}</ol>
</div>"""
    return en + ar


def write_top(path, rows):
    cols = ["rank", "score", "kind", "title", "entity", "account_manager", "client", "when", "days", "fit", "area",
            "partner_brand", "stage", "value", "why", "why_ar", "url", "ref"]
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        for c in rows:
            w.writerow(dict(c, account_manager=c["am"], client="yes" if c["client"] else "",
                            when=c["when"].isoformat() if c["when"] else "", days="" if c["days"] is None else c["days"],
                            why=reason_text(c["why"], "en"), why_ar=reason_text(c["why"], "ar")))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--site", default=str(ROOT.parent / "SenEye"), help="the SenEye site folder (holds data\\)")
    ap.add_argument("--email", action="store_true", help="e-mail the brief to EMAIL_TO")
    a = ap.parse_args()
    data = Path(a.site) / "data"
    if not (data / "tenders.csv").exists():
        print(f"!! {data}\\tenders.csv not found - build the site data first")
        sys.exit(2)
    today = today_amman()
    rows = rank(data, today)
    facts = week_facts(data, today)
    write_top(data / "top.csv", rows)
    write_top(HERE / "intel" / "top10.csv", rows)
    body = brief_html(rows, facts, today)
    (HERE / "intel" / "brief.html").write_text("<meta charset='utf-8'>" + body, encoding="utf-8")
    kinds = defaultdict(int)
    for c in rows:
        kinds[c["kind"]] += 1
    print(f"brief: {len(rows)} live opportunities {dict(kinds)} | top score {rows[0]['score'] if rows else '-'} | "
          f"JONEPS data to {facts['asof']} ({facts['stale_days']} days old)")
    for c in rows[:10]:
        print(f"  {c['rank']:>2}. {c['score']:>3}  {KIND_EN[c['kind']]:<28} {c['entity'][:28]:<28} {c['title'][:60]}")
    if a.email:
        sys.path.insert(0, str(ROOT))
        import monitor
        monitor.send_email(f"SenEye weekly brief - top {min(10, len(rows))} to chase ({today:%d %b})", body)


if __name__ == "__main__":
    main()
