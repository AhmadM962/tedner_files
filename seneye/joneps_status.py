"""
SenEye - shared helpers for tender status and the harvest files.

JONEPS shows a tender's progress in two places:
  * the detail page status ("فعال / نشر الإحالة النهائية", ...) - what the
    harvest CSVs hold, a snapshot from the day they were made
  * the list page's progress bar (الاستفسار, الايداع, مفتوح, محال مبدئيا,
    محال نهائيا, or ملغي) - cheap to refresh for every tender at once

Both are reduced to one rank so they can be compared:
  -1 cancelled | 0 invitation | 1 bids opened | 2 initial award | 3 final award
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
JD = ROOT / "joneps_data"
LIVE_CSV = JD / "harvest_live.csv"
ORIGINAL_CSVS = (JD / "harvest.csv", JD / "harvest_2018_2023.csv")

RANK_TEXT = {-1: "ملغي", 0: "دعوة عطاء", 1: "فتح العروض", 2: "نشر الإحالة المبدئية", 3: "نشر الإحالة النهائية"}


def norm(s):
    s = (s or "").lower()
    s = re.sub("[ً-ْـ]", "", s)
    for a, b in (("أ", "ا"), ("إ", "ا"), ("آ", "ا"), ("ى", "ي"), ("ة", "ه")):
        s = s.replace(a, b)
    return s


def status_rank(status):
    """Rank of a detail-page status as stored in the harvest CSVs."""
    n = norm(status)
    if "ملغي" in n or "الغاء" in n:
        return -1
    if "الاحاله النهائيه" in n or "محال نهائي" in n:
        return 3
    if "الاحاله المبدئيه" in n or "تخطي" in n or "احاله" in n:
        return 2
    if "فتح" in n:
        return 1
    return 0


def list_rank(stage):
    """Rank of the list page's current progress-bar step."""
    n = norm(stage)
    if "ملغي" in n:
        return -1
    if "نهائي" in n:
        return 3
    if "مبدئي" in n or "تخطي" in n:
        return 2
    if "مفتوح" in n or "الفتح" in n:
        return 1
    return 0


def harvest_files():
    """harvest_live.csv (made by refresh_joneps.py) is a superset of the two
    original harvests with fresher statuses - use it when it exists."""
    if LIVE_CSV.exists():
        return [LIVE_CSV]
    return [p for p in ORIGINAL_CSVS if p.exists()]
