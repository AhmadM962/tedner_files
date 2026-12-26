"""SenEye - bidders in two-envelope tenders, including those whose price was never opened.

JONEPS lists the technical opening and the price opening separately; parse_awards.py reads prices, so a
company dropped at the technical stage was missing from the bidder count. Reads the saved opening pages
(raw/<tender>/tab_open.html) and writes data/tech_stage.csv, one row per bidder. build_intel.py uses it.

  python seneye\\tech_stage.py          (after parse_awards.py; no network)
"""
import csv
import re
from collections import defaultdict
from pathlib import Path

from bs4 import BeautifulSoup

HERE = Path(__file__).resolve().parent
COLS = ["tender_no", "bidder_no", "bidder", "submitted", "price_opened", "price_stage_published", "won"]
TECH, PRICE = "نتائج فتح العروض الفنية", "نتائج فتح العروض المالية"


def technical_bidders(page):
    """(bidders at the technical opening, whether a price opening is on the page)"""
    text = re.sub(r"\s+", " ", BeautifulSoup(page, "html.parser").get_text(" "))
    i, j = text.find(TECH), text.find(PRICE)
    if i < 0:
        return [], False
    part = text[i:j if j > i else None]
    return re.findall(r"\[(\d{9})\]\s*(.+?)\s+(20\d\d-\d\d-\d\d) \d\d:\d\d", part), j > i


def sets(path, col):
    out = defaultdict(set)
    if path.exists():
        with open(path, encoding="utf-8-sig", newline="") as fh:
            for r in csv.DictReader(fh):
                out[r["tender_no"]].add(r[col])
    return out


def main(raw=HERE / "raw", data=HERE / "data"):
    priced, won = sets(data / "bids.csv", "bidder_no"), sets(data / "awards.csv", "winner_no")
    out = data / "tech_stage.csv"
    old = []
    if out.exists():
        with open(out, encoding="utf-8-sig", newline="") as fh:
            old = list(csv.DictReader(fh))
    rows = {}
    for d in sorted(raw.iterdir()) if raw.exists() else []:
        p = d / "tab_open.html"
        page = p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""
        if "العروض الفنية" not in page:
            continue
        bidders, has_price = technical_bidders(page)
        for no, name, sub in bidders:
            rows.setdefault((d.name, no), {
                "tender_no": d.name, "bidder_no": no, "bidder": name, "submitted": sub,
                "price_opened": "yes" if no in priced[d.name] else "no",
                "price_stage_published": "yes" if has_price and priced[d.name] else "no",
                "won": "yes" if no in won[d.name] else ""})
    if len(rows) < 0.9 * len(old):
        print(f"tech_stage: only {len(rows)} bidders found, {len(old)} before; previous file kept")
        return 4
    with open(out, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=COLS)
        w.writeheader()
        w.writerows(rows.values())
    print(f"tech_stage: {len(rows)} bidders in {len({k[0] for k in rows})} two-envelope tenders -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
