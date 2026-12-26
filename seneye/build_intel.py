#!/usr/bin/env python3
"""
SenEye - intelligence builder (stage 3, offline)
================================================
Turns the JONEPS harvests + seneye/data/*.csv (parse_awards.py) into the tables
behind SenEye's insights, in seneye/intel/. Covers EVERY entity on JONEPS;
fit comes from profile.yaml (fit.py), ownership from accounts.csv
(entities.py).

  tenders.csv          every IT tender (core / adjacent / peripheral) with fit,
                       entity, account manager, award value, Seniors IT result
  award_lines.csv      every awarded line: winner, brand, product, value, fit
  competitors.csv      per company on core+adjacent tenders: bids, wins, win
                       rate, value won, top entities and brands
  seniors_it.csv       every tender Seniors IT bid on: result, price rank, gap
  coverage.csv         per entity: IT tenders and value, Seniors IT bids/wins,
                       main competitor, account manager
  installed_base.csv   per entity: brand x solution area, last purchase, incumbent
  renewal_forecast.csv licences / support / subscriptions coming up for renewal
  market.csv           awarded value by solution area and year

    python seneye\\entities.py     (once, and after new harvests)
    python seneye\\build_intel.py
"""
import re
import sys
from datetime import date
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DATA, OUT = HERE / "data", HERE / "intel"
sys.path.insert(0, str(HERE))
from fit import Fit, normalize  # noqa: E402
from entities import ACCOUNTS_CSV, split_entity  # noqa: E402

TODAY = pd.Timestamp(date.today())
SENIORS_IT_NO = "200123160"  # شركة المخضرمين لتكنولوجيا المعلومات (confirmed)
IN_SCOPE = ("core", "adjacent")
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

RENEWAL_RX = r"تجديد|renew|ترخيص|رخص|licen|subscription|اشتراك|support|دعم فني|صيانه|maintenance|ادامه"
TERM_RX = re.compile(r"(?:لمد[هة]|لفتر[هة])\s*(?:\(?\s*(\d+)\s*\)?\s*)?(سنوات|سنه|عام|سنتين|عامين|ثلاث سنوات|شهر|اشهر)"
                     r"|(\d)\s*(?:years?|yrs?)\b|(\d{2})\s*months?|20(\d\d)\s*[-/–]\s*20(\d\d)", re.I)


def term_months(text):
    t = normalize(text)
    m = TERM_RX.search(t)
    if not m:
        return None
    n, unit, ny, nm, y1, y2 = m.groups()
    if y1 and y2:
        return max(12, (int(y2) - int(y1)) * 12) if int(y2) > int(y1) else 12
    if ny:
        return int(ny) * 12
    if nm:
        return int(nm)
    if unit in ("سنتين", "عامين"):
        return 24
    if unit == "ثلاث سنوات":
        return 36
    if unit and "شهر" in unit:
        return int(n) if n else None
    return int(n) * 12 if n else 12


def title_words(text):
    """Words of a tender title that identify it (normalised, no numbers, no 1-2 letter words)."""
    t = re.sub(r"[^\w\s]", " ", normalize(text))
    return {w for w in t.split() if len(w) > 2 and not w.isdigit()}


# Words nearly every renewal title carries: they say "a renewal", not which one.
GENERIC = set(normalize("عطاء شراء تجديد رخص رخصه نظام نظم عقد اتفاقيه خدمات خدمه صيانه الصيانه دعم الدعم فني الفني اجهزه لاجهزه الخاص الخاصه "
                        "الخاصة بتقديم تقديم وزاره الوزاره العدل لوزاره وتجديد وصيانه ودعم العامله للعام لعام من في على rfq rfp for the and of "
                        "renewal support license licenses maintenance services purchase buy contract system tender ministry justice").split())


def successor_of(title, awarded, tender_no, candidates, min_overlap=0.6, brands_of=None, brands=()):
    """The later tender that replaces a contract: same buyer, published after the award, a different
    tender number, and a title sharing at least `min_overlap` of its words (Jaccard). The latest wins.

    candidates: [{"no", "title", "published" (Timestamp), "status", "deadline" (Timestamp or NaT)}]
    """
    a = title_words(title)
    own = set(brands) | (brands_of(title) if brands_of else set())
    best = None
    for c in candidates:
        if pd.isna(c["published"]) or pd.isna(awarded) or c["published"] <= awarded:
            continue
        if c["no"][:10] == tender_no[:10]:
            continue
        b = title_words(c["title"])
        if not a or not b:
            continue
        ga, gb = a - GENERIC, b - GENERIC
        if ga and gb and not ga & gb:
            continue  # only the generic words match ("renew licences of a ... system"): a different product
        if brands_of and own:
            other = brands_of(c["title"])
            if other and not other & own:
                continue  # both name a brand and they differ
        if len(a & b) / len(a | b) >= min_overlap and (best is None or c["published"] > best["published"]):
            best = c
    return best


def renewal_stage(expected_tender, successor, today):
    """open now | re-tendered | due | next 90 days | later"""
    from joneps_status import status_rank
    if successor is not None:
        rank = status_rank(successor["status"])
        if rank == 0 and (pd.isna(successor["deadline"]) or successor["deadline"] >= today):
            return "open now"
        if rank >= 0:
            return "re-tendered"
        # the replacement tender was cancelled: the need is still there
    if expected_tender < today:
        return "due"
    if expected_tender <= today + pd.Timedelta(days=90):
        return "next 90 days"
    return "later"


def read_checked(name, col):
    """seneye/<name> keyed by tender_no: {no: value of col} or {no: whole row}. Missing file = nothing checked yet."""
    p = HERE / name
    if not p.exists():
        return {}
    d = pd.read_csv(p, dtype=str, encoding="utf-8-sig").fillna("")
    return dict(zip(d.tender_no, d[col])) if col else {r["tender_no"]: r for r in d.to_dict("records")}


def money(x):
    try:
        return float(str(x).replace(",", ""))
    except Exception:
        return 0.0


def area_label(fr):
    if fr.areas:
        return fr.areas[0]
    return {"adjacent": "Other infrastructure / cyber", "peripheral": "Out-of-scope IT",
            "non_it": "Non-IT"}.get(fr.tier, "Other")


def main():
    fit = Fit()
    OUT.mkdir(exist_ok=True)
    # ---------------------------------------------------------------- inputs
    from joneps_status import harvest_files
    hv = pd.concat([pd.read_csv(p, encoding="utf-8-sig", dtype=str).fillna("")
                    for p in harvest_files()]).drop_duplicates("tender_no").reset_index(drop=True)
    aw = pd.read_csv(DATA / "awards.csv", encoding="utf-8-sig", dtype=str).fillna("")
    bids = pd.read_csv(DATA / "bids.csv", encoding="utf-8-sig", dtype=str).fillna("")
    docs = pd.read_csv(DATA / "documents.csv", encoding="utf-8-sig", dtype=str).fillna("")
    acc = pd.read_csv(ACCOUNTS_CSV, encoding="utf-8-sig", dtype=str).fillna("") if ACCOUNTS_CSV.exists() else \
        pd.DataFrame(columns=["entity_code", "entity_name", "category", "account_manager", "named_account"])
    acc = acc.set_index("entity_code")

    # ---------------------------------------------------------------- award lines
    aw["value"] = aw.awarded_total.map(money)
    qp = aw.quantity.map(money) * aw.unit_price.map(money)
    bad = (qp > 0) & (aw.value > 5 * qp * 1.16)  # JONEPS data-entry slips (e.g. 88,995,564 for ~90k)
    aw.loc[bad, "value"] = (qp[bad] * 1.16).round(3)
    aw["value_corrected"] = bad
    aw["date"] = pd.to_datetime(aw.decision_date, format="%d/%m/%Y", errors="coerce")
    products = {no: " ".join(g["manufacturer"]) + " " + " ".join(g["product"]) for no, g in aw.groupby("tender_no")}

    # ---------------------------------------------------------------- tenders (all of JONEPS)
    rows = []
    for r in hv.itertuples():
        fr = fit.classify(r.title, r.title_en, r.sub_tender_type, extra=products.get(r.tender_no, ""),
                          tender_type=r.tender_type, awarded=r.tender_no in products)
        if fr.tier == "non_it":
            continue
        code, name = split_entity(r.requesting_entity)
        if not code:
            code, name = split_entity(r.procuring_entity)
        a = acc.loc[code] if code in acc.index else None
        d = pd.to_datetime(r.publication_date, format="%d/%m/%Y", errors="coerce")
        rows.append({
            "tender_no": r.tender_no, "title": r.title, "title_en": r.title_en, "published": d,
            "year": d.year if pd.notna(d) else None, "tender_type": r.tender_type, "status": r.status,
            "entity_code": code, "entity": name, "procuring_entity": split_entity(r.procuring_entity)[1],
            "category": a["category"] if a is not None else "",
            "account_manager": a["account_manager"] if a is not None else "Unassigned",
            "named_account": a["named_account"] if a is not None else "",
            "deadline": pd.to_datetime(r.deadline, format="%d/%m/%Y", errors="coerce"),
            "area": area_label(fr), **fr.as_dict(),
        })
    t = pd.DataFrame(rows)
    val = aw.groupby("tender_no").agg(awarded_value=("value", "sum"), award_date=("date", "max"),
                                      winners=("winner", lambda s: " | ".join(dict.fromkeys(s))))
    t = t.merge(val, left_on="tender_no", right_index=True, how="left")
    sit_bid = set(bids[bids.bidder_no == SENIORS_IT_NO].tender_no)
    sit_won = set(aw[aw.winner_no == SENIORS_IT_NO].tender_no)
    # companies knocked out at the technical opening never appear in the price table: count them too
    everyone = bids[["tender_no", "bidder_no"]]
    tech = DATA / "tech_stage.csv"
    if tech.exists():
        everyone = pd.concat([everyone, pd.read_csv(tech, dtype=str, encoding="utf-8-sig")[["tender_no", "bidder_no"]]])
    t["bidders"] = t.tender_no.map(everyone.groupby("tender_no").bidder_no.nunique())
    t["seniors_it"] = t.tender_no.map(lambda n: "won" if n in sit_won else ("bid" if n in sit_bid else ""))
    t.to_csv(OUT / "tenders.csv", index=False, encoding="utf-8-sig")
    tix = t.set_index("tender_no")
    in_scope = set(t[t.fit.isin(IN_SCOPE)].tender_no)

    # award lines with fit / entity / brand
    aw = aw.merge(t[["tender_no", "fit", "area", "entity_code", "entity", "account_manager", "named_account",
                     "title"]], on="tender_no", how="inner")
    line_fit = [fit.classify(p, extra=f"{m} {s}") for p, m, s in zip(aw["product"], aw.manufacturer, aw.spec)]
    aw["brand"] = [(f.partner_brands + f.other_brands + [""])[0] for f in line_fit]
    title_brands = {no: (fit.classify(ti).partner_brands + fit.classify(ti).other_brands + [""])[0]
                    for no, ti in zip(aw.tender_no, aw.title)}
    aw.loc[aw.brand == "", "brand"] = aw.loc[aw.brand == "", "tender_no"].map(title_brands)
    # "brand" is the first brand of the line; a line sold as one price for several makers lists them all here,
    # so a brand's total can be split into its own lines and shared ones
    aw["line_brands"] = [" | ".join(f.partner_brands + f.other_brands) or b for f, b in zip(line_fit, aw.brand)]
    aw["partner_brand"] = aw.brand.isin(fit.partners.keys())
    aw.drop(columns=["spec"]).to_csv(OUT / "award_lines.csv", index=False, encoding="utf-8-sig")

    # ---------------------------------------------------------------- competitors (core + adjacent)
    b = bids[bids.tender_no.isin(in_scope)]
    w = aw[aw.tender_no.isin(in_scope)]
    comp = b.groupby("bidder_no").agg(name=("bidder", "first"), bid_tenders=("tender_no", "nunique"))
    wins = w.groupby("winner_no").agg(won_tenders=("tender_no", "nunique"), won_value=("value", "sum"),
                                      winner_name=("winner", "first"))
    comp = comp.join(wins, how="outer")
    comp["name"] = comp["name"].fillna(comp.winner_name)
    comp = comp.drop(columns="winner_name").fillna({"bid_tenders": 0, "won_tenders": 0, "won_value": 0})
    comp["win_rate"] = (comp.won_tenders / comp.bid_tenders.where(comp.bid_tenders > 0)).round(2)
    comp["won_value_2025_26"] = comp.index.map(w[w.date.dt.year >= 2025].groupby("winner_no").value.sum()).fillna(0)
    comp["top_entities"] = comp.index.map(
        w.groupby("winner_no").entity.agg(lambda s: " | ".join(s.value_counts().index[:3]))).fillna("")
    comp["top_brands"] = comp.index.map(
        w[w.brand != ""].groupby("winner_no").brand.agg(lambda s: " | ".join(s.value_counts().index[:4]))).fillna("")
    comp["top_areas"] = comp.index.map(
        w.groupby("winner_no").area.agg(lambda s: " | ".join(s.value_counts().index[:3]))).fillna("")
    lost = sit_bid - sit_won
    comp["beat_seniors_it"] = comp.index.map(
        lambda c: int(w[(w.winner_no == c) & w.tender_no.isin(lost)].tender_no.nunique()))
    comp["is_seniors_it"] = comp.index == SENIORS_IT_NO
    comp.index.name = "company_no"
    comp.sort_values("won_value", ascending=False).to_csv(OUT / "competitors.csv", encoding="utf-8-sig")

    # ---------------------------------------------------------------- Seniors IT record
    decided_set = set(aw.tender_no)
    rows = []
    for no in sorted(sit_bid):
        tb = bids[bids.tender_no == no].copy()
        tb["v"] = tb.offered_total.map(money)
        tb = tb[tb.v > 0].sort_values("v")
        mine = money(bids[(bids.tender_no == no) & (bids.bidder_no == SENIORS_IT_NO)].offered_total.iloc[0])
        winners = aw[aw.tender_no == no]
        win_offer = tb[tb.bidder_no.isin(winners.winner_no)].v.min() if len(winners) else None
        info = tix.loc[no] if no in tix.index else None
        g = lambda k: info[k] if info is not None else ""
        rows.append({
            "tender_no": no, "title": g("title"), "entity": g("entity"), "fit": g("fit"), "area": g("area"),
            "bidders": len(tb), "our_offer": mine,
            "our_price_rank": int((tb.v < mine).sum()) + 1 if len(tb) and mine else "",
            "lowest_offer": tb.v.iloc[0] if len(tb) else "",
            "gap_to_lowest_pct": round((mine / tb.v.iloc[0] - 1) * 100, 1) if len(tb) and mine else "",
            "winning_offer": win_offer if win_offer is not None and pd.notna(win_offer) else "",
            "gap_to_winner_pct": round((mine / win_offer - 1) * 100, 1)
            if win_offer and pd.notna(win_offer) and mine and no not in sit_won else "",
            "result": "won" if no in sit_won else ("lost" if no in decided_set else "pending"),
            "winners": " | ".join(dict.fromkeys(winners.winner)),
            "lost_while_cheapest": bool(len(tb) and mine and mine <= tb.v.iloc[0] and no in decided_set
                                        and no not in sit_won),
        })
    pd.DataFrame(rows).to_csv(OUT / "seniors_it.csv", index=False, encoding="utf-8-sig")

    # ---------------------------------------------------------------- coverage per entity (2025-26)
    rec = t[t.fit.isin(IN_SCOPE) & (t.year >= 2025)]
    cov = rec.groupby(["entity_code", "entity"]).agg(
        account_manager=("account_manager", "first"), category=("category", "first"),
        named_account=("named_account", "first"), it_tenders=("tender_no", "nunique"),
        core_tenders=("fit", lambda s: int((s == "core").sum())), awarded_value=("awarded_value", "sum"),
        seniors_it_bids=("seniors_it", lambda s: int((s != "").sum())),
        seniors_it_wins=("seniors_it", lambda s: int((s == "won").sum()))).reset_index()
    topw = aw[aw.tender_no.isin(rec.tender_no)].groupby("entity_code").winner.agg(lambda s: s.value_counts().index[0])
    cov["main_winner"] = cov.entity_code.map(topw).fillna("")
    cov["participation_pct"] = (cov.seniors_it_bids / cov.it_tenders * 100).round(0)
    cov.sort_values("awarded_value", ascending=False).to_csv(OUT / "coverage.csv", index=False, encoding="utf-8-sig")

    # ---------------------------------------------------------------- installed base
    ib = aw[aw.fit.isin(IN_SCOPE) & (aw.brand != "")]
    ib = ib.sort_values("date").groupby(["entity_code", "entity", "area", "brand"]).agg(
        account_manager=("account_manager", "last"), last_purchase=("date", "max"),
        purchases=("tender_no", "nunique"), total_value=("value", "sum"),
        last_product=("product", "last"), incumbent=("winner", "last"), last_tender=("tender_no", "last")).reset_index()
    ib["partner_brand"] = ib.brand.isin(fit.partners.keys())
    ib.to_csv(OUT / "installed_base.csv", index=False, encoding="utf-8-sig")

    # ---------------------------------------------------------------- renewal forecast
    doc_term = docs[docs.term_months != ""].groupby("tender_no").term_months.agg(
        lambda s: int(float(pd.to_numeric(s, errors="coerce").mode().iloc[0])))
    # every JONEPS tender per buyer (any category): where a renewal's replacement tender would appear
    by_buyer = {}
    for r in hv.itertuples():
        code, _name = split_entity(r.requesting_entity)
        if not code:
            code, _name = split_entity(r.procuring_entity)
        cand = {
            "no": r.tender_no, "title": f"{r.title} {r.title_en}", "status": r.status,
            "published": pd.to_datetime(r.publication_date, format="%d/%m/%Y", errors="coerce"),
            "deadline": pd.to_datetime(r.deadline, format="%d/%m/%Y", errors="coerce")}
        if code:
            by_buyer.setdefault(code, []).append(cand)
        by_buyer.setdefault("name:" + normalize(_name), []).append(cand)  # new tenders often carry no code yet
    # hand-checked facts: which tender replaced which, and terms read in the tender documents
    links = read_checked("renewal_links.csv", "successor_no")
    evidence = read_checked("term_evidence.csv", None)
    by_no = {c["no"]: c for lst in by_buyer.values() for c in lst}

    def brands_of(text):
        r = fit.classify(text)
        return set(r.partner_brands) | set(r.other_brands)
    fc = []
    for no, g in aw[aw.fit.isin(IN_SCOPE)].groupby("tender_no"):
        title = g.title.iloc[0]
        prods = " ".join(g["product"])
        if not re.search(RENEWAL_RX, normalize(title)) and not re.search(RENEWAL_RX, normalize(prods)):
            continue
        term, src = term_months(title), "title"
        if not term:
            term, src = term_months(prods), "award line"
        if not term and no in doc_term.index:
            term, src = doc_term[no], "documents"
        ev = evidence.get(no, {})
        if ev.get("term_months") == "none":
            continue  # checked by hand: nothing here renews
        if ev.get("term_months") == "assume":
            term = None  # checked by hand: the document states no term
        elif ev.get("term_months"):
            term, src = int(ev["term_months"]), "read in the tender document"
        if not term:
            term, src = 12, "assumed (yearly)"
        start = g.date.max()
        if term > 60 or pd.isna(start):
            continue
        expiry = start + pd.DateOffset(months=int(term))
        if ev.get("end_date"):
            expiry, src = pd.Timestamp(ev["end_date"]), "end date in the tender document"
            term = max(1, round((expiry - start).days / 30.4))
        succ = successor_of(title, start, no, by_buyer.get(g.entity_code.iloc[0], [])
                            + by_buyer.get("name:" + normalize(g.entity.iloc[0]), []),
                            brands_of=brands_of, brands=[x for x in g.brand if x])
        succ = by_no.get(links.get(no, ""), succ)
        fc.append({
            "stage": renewal_stage(expiry - pd.DateOffset(months=2), succ, TODAY),
            "successor_no": succ["no"] if succ else "",
            "successor_published": succ["published"].date() if succ else "",
            "successor_deadline": succ["deadline"].date() if succ and pd.notna(succ["deadline"]) else "",
            "successor_status": succ["status"] if succ else "",
            "term_assumed": src.startswith("assumed"),
            "expected_tender": (expiry - pd.DateOffset(months=2)).date(), "expected_expiry": expiry.date(),
            "days_to_expiry": (expiry - TODAY).days, "entity": g.entity.iloc[0],
            "account_manager": g.account_manager.iloc[0], "named_account": g.named_account.iloc[0],
            "title": title, "area": g.area.iloc[0], "fit": g.fit.iloc[0],
            "brand": " | ".join(dict.fromkeys(x for x in g.brand if x)),
            "partner_brand": bool(g.partner_brand.any()),
            "awarded": start.date(), "term_months": term, "term_source": src,
            "last_value": round(g.value.sum(), 1), "incumbent": " | ".join(dict.fromkeys(g.winner)),
            "seniors_it_incumbent": SENIORS_IT_NO in set(g.winner_no), "tender_no": no,
        })
    fc = pd.DataFrame(fc).sort_values("days_to_expiry")
    fc.to_csv(OUT / "renewal_forecast.csv", index=False, encoding="utf-8-sig")

    # ---------------------------------------------------------------- market
    m = aw[aw.fit.isin(IN_SCOPE)].copy()
    m["year"] = m.date.dt.year
    m.groupby(["area", "year"]).agg(value=("value", "sum"), tenders=("tender_no", "nunique")).reset_index() \
        .to_csv(OUT / "market.csv", index=False, encoding="utf-8-sig")

    # ---------------------------------------------------------------- summary
    up = fc[(fc.days_to_expiry > -60) & (fc.days_to_expiry < 365) & (fc.stage != "re-tendered")]
    print(f"IT tenders on JONEPS: {len(t)} (core {int((t.fit == 'core').sum())}, adjacent "
          f"{int((t.fit == 'adjacent').sum())}, peripheral {int((t.fit == 'peripheral').sum())})")
    print(f"2025-26 core+adjacent: {len(rec)} tenders, {rec.entity_code.nunique()} entities, "
          f"awarded {rec.awarded_value.sum():,.0f} JOD | Seniors IT bid on {int((rec.seniors_it != '').sum())}")
    print(f"renewals due within 12 months: {len(up)} ({int(up.partner_brand.sum())} on partner brands) | "
          f"by stage {up.stage.value_counts().to_dict()} | term assumed {int(up.term_assumed.sum())}")
    print(f"award totals corrected (data-entry slips): {int(bad.sum())}")
    print(f"written to {OUT}")


if __name__ == "__main__":
    main()
