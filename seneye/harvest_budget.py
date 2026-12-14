"""SenEye phase 3B - IT budget 2027 per entity, from the Draft General Budget Law 2027 (GBD).

Source: https://www.gbd.gov.jo/ar/releases/draft-min  - one Arabic PDF per budget chapter
(ministries, departments and the government units listed there). Read-only public files.

  python seneye\\harvest_budget.py            # download (cached) + parse
  python seneye\\harvest_budget.py --year 2027

Needs `pdftotext` (poppler). On Windows: conda install -c conda-forge poppler, or put
poppler's bin folder on PATH.

Outputs (seneye/budget/<year>/):
  chapters.csv      chapter code -> entity name, entity_code (JONEPS/accounts.csv code when matched)
  it_lines.csv      every IT line item: chapter, programme, project, funding, line, category,
                    actual 2025, budget 2026, re-estimate 2026, estimate 2027, indicative 2028/2029
  it_projects.csv   capital projects with IT lines or an IT-sounding name, with totals
  it_budget.csv     per entity: IT total 2027 vs 2026 re-estimate, change, by category, top project

Column order in pdftotext output (verified on chapter 0401): left-to-right
  2029 indicative | 2028 indicative | 2027 estimate | 2026 re-estimate | 2026 budget | 2025 actual
"""
import argparse
import csv
import html as htmlmod
import re
import shutil
import subprocess
import sys
import time
import unicodedata
from collections import defaultdict
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent
SITE = "https://www.gbd.gov.jo"

# Standard budget line items (chart of accounts) that are IT. category -> patterns (normalized text)
IT_LINES = {
    "software": [r"انظمه تشغيل وبرمجيات", r"انظمه تشغيل$", r"رخص برمجيات", r"دراسات انظمه حاسوب",
                 r"تطوير البرامج الالكترونيه"],
    "servers_network": [r"خوادم رئيسيه وشبكات حاسوب", r"شبكات حاسوب", r"شبكه الحاسوب", r"الياف ضوئيه"],
    "computers": [r"اجهزه حاسوب وتوابعه", r"لوازم حاسوب وتوابعه"],
    "it_operations": [r"نفقات الحوسبه والانترنت"],
    "comms_security": [r"اجهزه اتصالات", r"نظم الحمايه الالكترونيه"],
}
# A project counts as an IT project by name even when its lines are generic (consultancy, etc.)
IT_PROJECT = re.compile(r"رقمي|الكترون|حوسب|محوسب|تكنولوجيا المعلومات|انظمه المعلومات|نظام معلومات|نظام المعلومات|"
                        r"سيبران|البيانات|قاعده بيانات|اتمته|الحاسوب|برمجيات|شبكه الحكومه|الحكومه الالكترونيه|"
                        r"مركز البيانات|ارشفه|SGN|EMIS|ERP|منصه|منصات|بوابه الكترونيه")
NOT_IT_PROJECT = re.compile(r"مياه|صرف صحي|ري |الري|خلايا شمسيه|سكك|محطه تحويل|غاز|ماشيه|البث")

YEAR_COLS = ["y2029_ind", "y2028_ind", "y2027_est", "y2026_reest", "y2026_budget", "y2025_actual"]
NUM = r"-?[\d,]+"
LINE_RX = re.compile(rf"^\s*((?:{NUM}\s+){{5}}{NUM})\s+(.+?)\s+(\d{{3}})\s*$")
TOTAL_RX = re.compile(rf"^\s*((?:{NUM}\s+){{5}}{NUM})\s+(مجموع [^\d]+?)\s*(?:{NUM})?\s*$")
PROG_RX = re.compile(r"^\s*(\S.*?)\s{2,}البرنامج\s+(\d{4})\s*$|^\s*البرنامج\s+(\d{4})\s+(.+)$")
PROJ_RX = re.compile(r"^\s*(\S.*?)\s{2,}(?:المشروع\s+(\d{3})|(\d{3})\s{2,}المشروع)\s*$")
FUND_RX = re.compile(r"^\s*(\S.*?)\s{2,}مصدر التمويل\s+(\d+)\s*$")


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def norm(s):
    s = unicodedata.normalize("NFKC", str(s or ""))
    s = re.sub(r"[‎‏‪-‮⁦-⁩ـ]", "", s)
    for a, b in (("ھ", "ه"), ("ی", "ي"), ("ک", "ك"), ("أ", "ا"), ("إ", "ا"), ("آ", "ا"), ("ى", "ي"), ("ة", "ه")):
        s = s.replace(a, b)
    s = re.sub(r"[ً-ْ]", "", s)
    return s.rstrip()  # keep column spacing: the layout patterns rely on runs of 2+ spaces


def norm1(s):
    return re.sub(r"\s+", " ", norm(s)).strip()


def disp_keep(s):
    s = unicodedata.normalize("NFKC", str(s or ""))
    s = re.sub(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069]", "", s)
    return s.replace("ھ", "ه").replace("ی", "ي").replace("ک", "ك").rstrip()


def display(s):
    """Readable Arabic (presentation forms folded) without the matching-only letter folding."""
    s = unicodedata.normalize("NFKC", str(s or ""))
    s = re.sub(r"[‎‏‪-‮⁦-⁩]", "", s)
    s = s.replace("ھ", "ه").replace("ی", "ي").replace("ک", "ك")
    # pdftotext puts the parenthesis of RTL text the wrong way round
    s = re.sub(r"\)\s*\(([^()]*?)(?=\s|$)", r"(\1)", s)  # ")(ERP" / ") (TeamMate" -> "(ERP)"
    if not re.search(r"\([^()]*\)", s):
        s = s.replace(")", "\x00").replace("(", ")").replace("\x00", "(")
    return re.sub(r"\s+", " ", s).strip()


def nums(block):
    return [int(x.replace(",", "")) for x in block.split()]


def category(line_n):
    for cat, pats in IT_LINES.items():
        if any(re.search(p, line_n) for p in pats):
            return cat
    return ""


# ---------------------------------------------------------------- download
def list_chapters(year):
    r = requests.get(f"{SITE}/ar/releases/draft-min", timeout=90, headers={"User-Agent": "Mozilla/5.0"})
    r.raise_for_status()
    out = []
    for href, code, label in re.findall(
            rf'href="(/uploads/files/gbd/draft-min/{year}/ar/(\d{{4}})\.pdf[^"]*)"[^>]*>([^<]*)</a>', r.text, re.I):
        name = re.sub(r"^[\s\-]*\d+\s*-\s*", "", htmlmod.unescape(label)).strip()
        out.append({"chapter": code, "name": name, "href": href})
    return out


def pdftotext_bin():
    exe = shutil.which("pdftotext")
    if not exe:
        sys.exit("pdftotext not found - install poppler (conda install -c conda-forge poppler) and retry")
    return exe


def to_text(pdf, txt):
    if not txt.exists() or txt.stat().st_mtime < pdf.stat().st_mtime:
        subprocess.run([pdftotext_bin(), "-layout", str(pdf), str(txt)], capture_output=True, timeout=300)
    return txt.read_text(encoding="utf-8", errors="ignore")


# ---------------------------------------------------------------- parse one chapter
def parse_chapter(text, chapter):
    """Walk the capital-projects pages: programme -> project -> funding -> line items.
    Also picks up IT lines in the current-spending pages (project = '(current spending)')."""
    lines, projects = [], {}
    prog = proj = proj_no = fund = ""
    in_capital = False
    for raw in text.splitlines():
        t = norm(raw)
        if not t:
            continue
        td = disp_keep(raw)  # same layout, readable letters - used for the names we keep
        t1 = re.sub(r"\s+", " ", t)
        if "النفقات الراسماليه حسب البرنامج والمشاريع" in t1:
            in_capital = True
        elif re.search(r"النفقات الجاريه حسب البرنامج|الخلاصه الاجماليه|مخصصات الانشطه", t1):
            in_capital = False
            proj = proj_no = fund = ""
        m = PROG_RX.match(td) if "البرنامج" in t and "مجموع" not in t else None
        if m:
            prog = re.sub(r"\s+", " ", m.group(1) or m.group(4) or "").strip()
            continue
        m = PROJ_RX.match(td) if in_capital and "المشروع" in t and "مجموع" not in t else None
        if m:
            proj, proj_no, fund = re.sub(r"\s+", " ", m.group(1)).strip(), m.group(2) or m.group(3), ""
            projects.setdefault((prog, proj_no, proj), {"lines": [], "total": None, "fund": []})
            continue
        m = FUND_RX.match(td) if in_capital and "مصدر التمويل" in t else None
        if m:
            fund = re.sub(r"\s+", " ", m.group(1)).strip()
            continue
        m = LINE_RX.match(t) if re.match(r"^\s*-?[\d,]+\s", t) else None
        if m:
            v = nums(m.group(1))
            name_n = re.sub(r"\s+", " ", m.group(2)).strip()
            cat = category(name_n)
            if cat:
                raw_m = LINE_RX.match(unicodedata.normalize("NFKC", raw))
                rec = {"chapter": chapter, "programme": display(prog),
                       "project_no": proj_no if in_capital else "",
                       "project": display(proj) if in_capital else "(current spending)",
                       "funding": display(fund) if in_capital else "",
                       "line_code": m.group(3), "line": display(raw_m.group(2) if raw_m else name_n),
                       "category": cat, **dict(zip(YEAR_COLS, v))}
                lines.append(rec)
                if in_capital and proj:
                    projects[(prog, proj_no, proj)]["lines"].append(rec)
            continue
        m = TOTAL_RX.match(t) if "مجموع المشروع" in t else None
        if m and in_capital and proj and "مجموع المشروع" in t:
            v = dict(zip(YEAR_COLS, nums(m.group(1))))
            p = projects[(prog, proj_no, proj)]
            if p["total"] is None:
                p["total"] = v
            else:  # project funded from several sources: add up
                p["total"] = {k: p["total"][k] + v[k] for k in YEAR_COLS}
            p["fund"].append(fund)
    return lines, projects


def chapter_has_2026(text):
    """True when the chapter total row has a non-zero 2026 re-estimate."""
    for raw in text.splitlines():
        t = norm1(raw)
        m = re.match(rf"((?:{NUM} ){{5}}{NUM}) مجموع الفصل", t)
        if m:
            v = nums(m.group(1))
            return v[3] != 0 or v[4] != 0
    return True


# ---------------------------------------------------------------- entity matching
def load_accounts():
    p = HERE / "accounts.csv"
    if not p.exists():
        return []
    return list(csv.DictReader(open(p, encoding="utf-8-sig")))


def provisional_am(name):
    try:
        from entities import category_of
        return category_of(re.split(r"\s*/\s*", name)[-1])[1]
    except Exception:
        return ""


def match_entity(name, accounts):
    """chapter names look like 'وزارة المالية / الجمارك الاردنية'; accounts use JONEPS names."""
    parts = [norm1(x) for x in re.split(r"\s*/\s*", name) if x.strip()]
    target = parts[-1] if parts else norm1(name)
    best, best_score = None, 0
    tw = set(re.findall(r"\w{3,}", target)) - {"وزاره", "دائره", "مديريه", "العامه", "الاردنيه", "الاردني", "هيئه"}
    for a in accounts:
        an = norm1(a["entity_name"])
        if an == target or an == norm1(name):
            return a
        if len(target) >= 10 and (target in an or (len(an) >= 10 and an in target)):
            score = 0.9
            if score > best_score:
                best, best_score = a, score
            continue
        aw = set(re.findall(r"\w{3,}", an)) - {"وزاره", "دائره", "مديريه", "العامه", "الاردنيه", "الاردني", "هيئه"}
        if not tw or not aw:
            continue
        score = len(tw & aw) / len(tw | aw)
        if score > best_score:
            best, best_score = a, score
    return best if best_score >= 0.6 else None


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--year", default="2027")
    ap.add_argument("--offline", action="store_true", help="parse already downloaded PDFs only")
    a = ap.parse_args()
    base = HERE / "budget" / a.year
    pdfdir, txtdir = base / "pdf", base / "txt"
    for d in (base, pdfdir, txtdir):
        d.mkdir(parents=True, exist_ok=True)

    if a.offline:
        chapters = list(csv.DictReader(open(base / "chapters.csv", encoding="utf-8-sig")))
    else:
        chapters = list_chapters(a.year)
        log(f"{len(chapters)} chapter PDFs listed for {a.year}")
        s = requests.Session()
        s.headers["User-Agent"] = "Mozilla/5.0 (SenEye public-data monitor)"
        for c in chapters:
            p = pdfdir / f"{c['chapter']}.pdf"
            if not p.exists() or p.stat().st_size < 1000:
                r = s.get(SITE + c["href"], timeout=180)
                r.raise_for_status()
                p.write_bytes(r.content)
                time.sleep(0.3)

    accounts = load_accounts()
    by_code = {a["entity_code"]: a for a in accounts}
    all_lines, all_projects, ents = [], [], []
    for c in chapters:
        pdf = pdfdir / f"{c['chapter']}.pdf"
        if not pdf.exists():
            continue
        text = to_text(pdf, txtdir / f"{c['chapter']}.txt")
        lines, projects = parse_chapter(text, c["chapter"])
        # JONEPS entity code = budget chapter + "00000" (verified on 65 chapters); else match by name
        acc = by_code.get(c["chapter"] + "00000") or match_entity(c["name"], accounts)
        c["entity_code"] = acc["entity_code"] if acc else ""
        c["entity_name_joneps"] = acc["entity_name"] if acc else ""
        if acc:
            c["account_manager"] = acc["account_manager"]
        else:  # not on JONEPS: provisional manager from the same category rules as accounts.csv
            c["account_manager"] = provisional_am(c["name"])
        for ln in lines:
            ln["entity"] = c["name"]
            ln["entity_code"] = c["entity_code"]
        all_lines += lines

        for (prog, pno, pname), p in projects.items():
            it_lines = p["lines"]
            name_it = bool(IT_PROJECT.search(norm1(pname))) and not NOT_IT_PROJECT.search(norm1(pname))
            if not it_lines and not name_it:
                continue
            tot = p["total"] or {k: 0 for k in YEAR_COLS}
            itsum = {k: sum(x[k] for x in it_lines) for k in YEAR_COLS}
            all_projects.append({"chapter": c["chapter"], "entity": c["name"], "entity_code": c["entity_code"],
                                 "programme": display(prog), "project_no": pno, "project": display(pname),
                                 "it_by_name": "yes" if name_it else "", "funding": " | ".join(dict.fromkeys(display(f) for f in p["fund"])),
                                 "categories": " | ".join(sorted({x["category"] for x in it_lines})),
                                 **{f"it_{k}": itsum[k] for k in YEAR_COLS},
                                 **{f"total_{k}": tot[k] for k in YEAR_COLS}})

        # entity summary: IT lines (all), plus IT-by-name projects' non-IT remainder as "it_projects_other"
        def s(rows, k):
            return sum(r[k] for r in rows)
        ent_projects = [p for p in all_projects if p["chapter"] == c["chapter"]]
        extra = {k: sum(p[f"total_{k}"] - p[f"it_{k}"] for p in ent_projects if p["it_by_name"]) for k in YEAR_COLS}
        by_cat = defaultdict(int)
        for ln in lines:
            by_cat[ln["category"]] += ln["y2027_est"]
        it27 = s(lines, "y2027_est") + extra["y2027_est"]
        it26 = s(lines, "y2026_reest") + extra["y2026_reest"]
        it26b = s(lines, "y2026_budget") + extra["y2026_budget"]
        it25 = s(lines, "y2025_actual") + extra["y2025_actual"]
        top = max(ent_projects, key=lambda p: max(p["it_y2027_est"], p["total_y2027_est"] if p["it_by_name"] else 0),
                  default=None)
        ents.append({"chapter": c["chapter"], "entity": c["name"], "entity_code": c["entity_code"],
                     "entity_name_joneps": c["entity_name_joneps"], "account_manager": c["account_manager"],
                     "it_2027": it27, "it_2026_reest": it26, "it_2026_budget": it26b, "it_2025_actual": it25,
                     "change_2027_vs_2026": it27 - it26 if it26 or not it27 else "",
                     "change_pct": round(100 * (it27 - it26) / it26, 1) if it26 else "",
                     "note": ("no 2026 figures in this chapter (new or restructured)" if it27 and not it26
                              and not chapter_has_2026(text) else ("new IT spending" if it27 and not it26 else "")),
                     "it_lines_2027": s(lines, "y2027_est"), "it_named_projects_other_2027": extra["y2027_est"],
                     **{f"cat_{k}_2027": by_cat.get(k, 0) for k in IT_LINES},
                     "it_projects": len(ent_projects),
                     "top_project": top["project"] if top else "",
                     "top_project_2027": (max(top["it_y2027_est"], top["total_y2027_est"] if top["it_by_name"] else 0)
                                          if top else 0)})

    def write(path, rows, cols=None):
        cols = cols or (list(rows[0].keys()) if rows else ["empty"])
        with open(path, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
            w.writeheader()
            w.writerows(rows)

    write(base / "chapters.csv", chapters, ["chapter", "name", "href", "entity_code", "entity_name_joneps",
                                            "account_manager"])
    write(base / "it_lines.csv", all_lines, ["chapter", "entity", "entity_code", "programme", "project_no",
                                             "project", "funding", "line_code", "line", "category", *YEAR_COLS])
    write(base / "it_projects.csv", sorted(all_projects, key=lambda p: -max(p["it_y2027_est"], p["total_y2027_est"]
                                                                            if p["it_by_name"] else 0)))
    write(base / "it_budget.csv", sorted(ents, key=lambda e: -e["it_2027"]))
    log(f"chapters {len(chapters)} | IT lines {len(all_lines)} | IT projects {len(all_projects)} | "
        f"IT total 2027 {sum(e['it_2027'] for e in ents):,} JOD vs 2026 re-est {sum(e['it_2026_reest'] for e in ents):,}"
        f" | matched to accounts {sum(bool(e['entity_code']) for e in ents)}/{len(ents)}")


if __name__ == "__main__":
    main()
