#!/usr/bin/env python3
"""
SenEye - overnight step: OCR the scanned tender documents
=========================================================
About 1,000 of the downloaded specs are scanned images with no text layer,
so the brands, models and contract terms in them are invisible to SenEye.
This reads them with Tesseract (English + Arabic) and saves the text next to
the tender:  seneye/raw/<tender>/ocr/<file>.txt
parse_awards.py then uses that text automatically.

Needs (one time):
  1. Tesseract for Windows:   winget install --id UB-Mannheim.TesseractOCR
  2. PyMuPDF:                 pip install pymupdf
The English + Arabic language files are downloaded into seneye/ocr_tessdata
on first run.

Run from C:\\tender-monitor:
    python seneye\\ocr_docs.py --check            # is everything installed?
    python seneye\\ocr_docs.py --limit 3          # small trial
    python seneye\\ocr_docs.py --max-minutes 300  # overnight (resumable)
Core-fit tenders and the newest go first. Ctrl+C is safe - re-run to resume.
"""
import argparse
import csv
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

HERE = Path(__file__).resolve().parent
RAW = HERE / "raw"
TESSDATA = HERE / "ocr_tessdata"
LANG_URL = "https://github.com/tesseract-ocr/tessdata_fast/raw/main/{}.traineddata"
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


def find_tesseract():
    exe = shutil.which("tesseract")
    if exe:
        return exe
    for base in (os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", ""),
                 os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")):
        p = Path(base) / "Tesseract-OCR" / "tesseract.exe"
        if base and p.exists():
            return str(p)
    return None


def ensure_langs(langs):
    TESSDATA.mkdir(exist_ok=True)
    for lang in langs:
        f = TESSDATA / f"{lang}.traineddata"
        if f.exists() and f.stat().st_size > 100_000:
            continue
        print(f"downloading {lang}.traineddata ...")
        tmp = f.with_suffix(".part")
        urllib.request.urlretrieve(LANG_URL.format(lang), tmp)
        tmp.replace(f)


def scanned_docs():
    """Documents parse_awards.py found without text, core tenders and newest first."""
    docs_csv = HERE / "data" / "documents.csv"
    tenders_csv = HERE / "intel" / "tenders.csv"
    if not docs_csv.exists():
        sys.exit("seneye/data/documents.csv not found - run parse_awards.py first")
    fit = {}
    if tenders_csv.exists():
        for r in csv.DictReader(open(tenders_csv, encoding="utf-8-sig")):
            fit[r["tender_no"]] = r.get("fit", "")
    order = {"core": 0, "adjacent": 1}
    out = []
    for r in csv.DictReader(open(docs_csv, encoding="utf-8-sig")):
        if str(r.get("scanned_no_text", "")).lower() not in ("true", "1"):
            continue
        src = RAW / r["tender_no"] / "docs" / r["file"]
        dst = RAW / r["tender_no"] / "ocr" / (r["file"] + ".txt")
        if src.exists() and not dst.exists():
            out.append((order.get(fit.get(r["tender_no"], ""), 2), r["tender_no"], src, dst))
    out.sort(key=lambda x: x[1], reverse=True)  # newest tender numbers first ...
    out.sort(key=lambda x: x[0])                 # ... within core, then adjacent, then the rest
    return [(s, d) for _, _, s, d in out]


def ocr_image(tess, img, langs):
    env = dict(os.environ, OMP_THREAD_LIMIT="1")
    r = subprocess.run([tess, str(img), "stdout", "-l", "+".join(langs), "--tessdata-dir", str(TESSDATA),
                        "--psm", "3"], capture_output=True, env=env, timeout=300)
    return r.stdout.decode("utf-8", "replace")


def ocr_file(tess, src, dst, langs, max_pages, dpi):
    head = src.read_bytes()[:8]
    texts = []
    with tempfile.TemporaryDirectory() as td:
        if head[:4] == b"%PDF":
            import fitz  # PyMuPDF
            doc = fitz.open(str(src))
            n = min(len(doc), max_pages)
            for i in range(n):
                pix = doc[i].get_pixmap(dpi=dpi, colorspace=fitz.csGRAY)
                img = Path(td) / f"p{i}.png"
                pix.save(str(img))
                texts.append(f"--- page {i + 1} ---\n" + ocr_image(tess, img, langs))
            pages = len(doc)
            doc.close()
        elif head[:3] == b"\xff\xd8\xff" or head[:4] == b"\x89PNG" or head[:4] in (b"II*\x00", b"MM\x00*"):
            texts.append(ocr_image(tess, src, langs))
            pages = 1
        else:
            texts, pages = [], 0
    dst.parent.mkdir(exist_ok=True)
    note = f"[ocr {len(texts)} of {pages} pages]\n" if pages > len(texts) else ""
    dst.write_text(note + "\n".join(texts), encoding="utf-8")
    return len(texts), sum(len(t.strip()) for t in texts)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="check the setup and count the work, OCR nothing")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--max-minutes", type=float, default=0, help="stop starting new documents after this long")
    ap.add_argument("--max-pages", type=int, default=25, help="pages per document (specs put brands early)")
    ap.add_argument("--dpi", type=int, default=200)
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    ap.add_argument("--langs", default="eng,ara")
    a = ap.parse_args()
    langs = [x.strip() for x in a.langs.split(",") if x.strip()]

    tess = find_tesseract()
    try:
        import fitz  # noqa: F401
        has_fitz = True
    except ImportError:
        has_fitz = False
    print(f"tesseract: {tess or 'NOT FOUND - install: winget install --id UB-Mannheim.TesseractOCR'}")
    print(f"PyMuPDF:   {'ok' if has_fitz else 'NOT FOUND - install: pip install pymupdf'}")
    if not tess or not has_fitz:
        sys.exit(3)
    ensure_langs(langs)
    work = scanned_docs()
    if a.limit:
        work = work[: a.limit]
    print(f"scanned documents waiting for OCR: {len(work)} | workers: {a.workers} | up to {a.max_pages} pages each")
    if a.check or not work:
        return

    t0 = time.time()
    deadline = t0 + a.max_minutes * 60 if a.max_minutes else None
    done = pages = chars = errors = skipped = 0

    def job(item):
        src, dst = item
        if deadline and time.time() > deadline:
            return "skip", src, 0, 0
        try:
            n, c = ocr_file(tess, src, dst, langs, a.max_pages, a.dpi)
            return "ok", src, n, c
        except Exception as e:
            return f"error {str(e)[:100]}", src, 0, 0

    with ThreadPoolExecutor(a.workers) as ex:
        futs = [ex.submit(job, w) for w in work]
        for f in as_completed(futs):
            st, src, n, c = f.result()
            if st == "skip":
                skipped += 1
                continue
            if st == "ok":
                done += 1
                pages += n
                chars += c
            else:
                errors += 1
            if (done + errors) % 10 == 0 or st != "ok":
                mins = (time.time() - t0) / 60
                print(f"[{done + errors}/{len(work)}] {mins:.0f} min, {pages} pages | {src.parent.parent.name} {st}",
                      flush=True)
    print(f"\nOCR done in {round((time.time() - t0) / 60, 1)} min: {done} documents ({pages} pages, "
          f"{chars:,} characters), {errors} errors" + (f", {skipped} left for next run" if skipped else ""))
    print("next: python seneye\\parse_awards.py   (picks the OCR text up)")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nstopped - re-run to resume")
