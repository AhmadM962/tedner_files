"""
SenEye - portfolio fit classifier
=================================
Rates how well a tender fits Seniors IT, using profile.yaml:

    from fit import Fit
    f = Fit()                                     # loads seneye/profile.yaml
    r = f.classify(title, title_en="", subtype="", extra="")
    r.tier    -> "core" | "adjacent" | "peripheral" | "non_it"
    r.score   -> 0..100 for ranking
    r.areas, r.partner_brands, r.other_brands, r.partner_work, r.out_items, r.reason

Rules (in-scope always wins):
  1. A solution area or a partner brand matches         -> core
     (own-service areas like pen-testing also count as core)
  2. Else another infra/cyber brand, or a general
     infra/cyber signal, and no non-IT word              -> adjacent
  3. Else only out-of-scope IT (PCs, printers, CCTV,
     software development...)                            -> peripheral
  4. Else                                                -> non_it
Out-of-scope and partner-work words on an in-scope tender never lower it; they
become notes ("also includes: PCs", "partner needed: cabling").

Precision rules added after the Dec 2026 review (measured on seneye/review/classifier_sample_labelled.csv):
  * look-alike phrases in profile.yaml (not_what_it_seems) are removed before matching;
  * a PC/printer purchase that names a PC brand (pc_brands) stays peripheral;
  * classify(..., awarded=True): a tender whose only IT signal was a telecom-service or
    software word, or its JONEPS category, drops to peripheral once the award lines show
    no solution area and no infrastructure brand. While it is open it stays adjacent.
"""
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
_DIAC = re.compile("[ً-ْـ]")
IT_SUBTYPES_ADJ = ("EP0126", "EP0132", "EP0997")   # software & computer equipment, comms, e-services
IT_SUBTYPES_PERIPH = ("EP0124",)                  # computers & accessories


def normalize(s):
    s = str(s or "").lower()
    s = _DIAC.sub("", s)
    for a, b in (("أ", "ا"), ("إ", "ا"), ("آ", "ا"), ("ى", "ي"), ("ة", "ه")):
        s = s.replace(a, b)
    return re.sub(r"\s+", " ", s).strip()


def _term_rx(term, is_regex=False):
    t = normalize(term) if not is_regex else term.lower()
    if is_regex:
        return re.compile(t)
    if re.fullmatch(r"[a-z0-9\-]+", t) and len(t) <= 4:  # short English: whole word
        return re.compile(r"(?<![a-z0-9])" + re.escape(t) + r"(?![a-z0-9])")
    return re.compile(re.escape(t))


@dataclass
class FitResult:
    tier: str
    score: int
    areas: list = field(default_factory=list)
    partner_brands: list = field(default_factory=list)
    other_brands: list = field(default_factory=list)
    partner_work: list = field(default_factory=list)
    out_items: list = field(default_factory=list)
    reason: str = ""

    def as_dict(self):
        return {"fit": self.tier, "fit_score": self.score, "areas": " | ".join(self.areas),
                "partner_brands": " | ".join(self.partner_brands), "other_brands": " | ".join(self.other_brands),
                "partner_work": " | ".join(self.partner_work), "also_includes": " | ".join(self.out_items),
                "fit_reason": self.reason}


class Fit:
    def __init__(self, profile_path=HERE / "profile.yaml"):
        p = yaml.safe_load(open(profile_path, encoding="utf-8"))
        self.areas = [(a["name"], a.get("own_service", False), bool(a.get("partners")),
                       [_term_rx(t) for t in a.get("terms", [])]) for a in p["solution_areas"]]
        self.partners = {b: [_term_rx(x, True) for x in pats] for b, pats in p["partners"].items()}
        self.others = {b: [_term_rx(x, True) for x in pats] for b, pats in p["other_brands"].items()}
        self.general = [_term_rx(t) for t in p["infra_general"]]
        self.pwork = {k: [_term_rx(t) for t in v] for k, v in p["partner_work"].items()}
        self.out = {k: [_term_rx(t) for t in v] for k, v in p["out_of_scope"].items()}
        self.non_it = [_term_rx(t) for t in p["non_it"]]
        self.lookalikes = [normalize(t) for t in p.get("not_what_it_seems", [])]
        self.pc_brands = set(p.get("pc_brands", []))

    @staticmethod
    def _any(rxs, t):
        return any(rx.search(t) for rx in rxs)

    def classify(self, title, title_en="", subtype="", extra="", tender_type="", awarded=False):
        if "ادويه" in normalize(tender_type):  # medicines are never IT
            return FitResult("non_it", 0, reason="medicines tender")
        t = normalize(f"{title} {title_en} {extra}")
        for phrase in self.lookalikes:
            t = t.replace(phrase, " ")
        areas = [name for name, _own, _hp, rxs in self.areas if self._any(rxs, t)]
        pb = [b for b, rxs in self.partners.items() if self._any(rxs, t)]
        ob = [b for b, rxs in self.others.items() if self._any(rxs, t)]
        pw = [k for k, rxs in self.pwork.items() if self._any(rxs, t)]
        out = [k for k, rxs in self.out.items() if self._any(rxs, t)]
        general = self._any(self.general, t)
        non_it = self._any(self.non_it, t)
        sub = str(subtype or "")

        # A non-IT word (fire, generators, medical...) with only generic
        # infrastructure areas and no brand = the tender is about that other
        # thing (e.g. "fire suppression for the server room"): not core.
        GENERIC = {"Servers and storage", "Network switching and Wi-Fi", "IT maintenance / SLA (own service)",
                   "Backup and recovery"}
        if non_it and not pb and not ob and areas and set(areas) <= GENERIC:
            return FitResult("adjacent", 35, areas, pb, ob, pw, out,
                             f"mainly non-IT, with an IT element: {', '.join(areas)}")
        if areas or pb:
            if pb:
                score, why = 95, f"partner brand: {', '.join(pb)}"
            else:
                own_or_partnered = [n for n, own, hp, _ in self.areas if n in areas and (own or hp)]
                score = 85 if own_or_partnered else 70
                why = f"solution area: {', '.join(areas[:3])}"
            if ob and not pb:
                score -= 10
                why += f" (client brand not in portfolio: {', '.join(ob[:3])})"
            return FitResult("core", score, areas, pb, ob, pw, out, why)
        devices_only = any(k in out for k in ("end-user devices", "printing"))  # the TITLE says PCs/printers; the JONEPS category alone is not enough
        if ob and set(ob) <= self.pc_brands and devices_only and not general:
            ob_infra = []  # a PC/printer purchase that names its brand is still a PC/printer purchase
        else:
            ob_infra = ob
        if (ob_infra or general or any(c in sub for c in IT_SUBTYPES_ADJ)) and not (non_it and not ob):
            # Soft out-of-scope: an open tender with a weak IT signal stays "adjacent" (worth a look).
            # Once it is awarded and the award lines still show no solution area and no
            # infrastructure brand, it was what it looked like: a telecom-service or software
            # contract, or something filed under an IT category on JONEPS. It then stops counting.
            service_only = not ob_infra and any(k in out for k in ("telecom services", "software development", "printing"))
            category_only = not ob_infra and not general
            if awarded and (service_only or category_only):
                what = ", ".join(k for k in out if k in ("telecom services", "software development", "printing")) or "IT category only"
                return FitResult("peripheral", 15, areas, pb, ob, pw, out,
                                 f"out-of-scope IT, confirmed by the award: {what}")
            score = 55 if ob else 45
            why = f"IT infrastructure/cyber{': ' + ', '.join(ob[:3]) if ob else ''}"
            if out:
                score -= 10
            return FitResult("adjacent", score, areas, pb, ob, pw, out, why)
        if (out or any(c in sub for c in IT_SUBTYPES_PERIPH)) and not non_it:
            return FitResult("peripheral", 15, areas, pb, ob, pw, out,
                             f"out-of-scope IT: {', '.join(out) or 'computers & accessories'}")
        return FitResult("non_it", 0, reason="no IT signal")
