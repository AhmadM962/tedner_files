"""Harvest JONEPS by fiscal year 2018-2023 into OUT (list.json, subtype.json, keywords.json={}, details.json, fy.json)."""
import sys, os, json, time, re, threading
from concurrent.futures import ThreadPoolExecutor
SCR, OUT = sys.argv[1], sys.argv[2]
sys.path.insert(0, SCR)
from jn import *
import detail
os.makedirs(OUT, exist_ok=True)
log = open(os.path.join(OUT, "harvest.log"), "a", encoding="utf-8")
def P(*a):
    s = time.strftime("%H:%M:%S ") + " ".join(map(str, a)); print(s, flush=True); log.write(s + "\n"); log.flush()
def save(n, o): json.dump(o, open(os.path.join(OUT, n), "w", encoding="utf-8"), ensure_ascii=False)
def load(n):
    p = os.path.join(OUT, n); return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else None
def total_text(html):
    t = BeautifulSoup(html, "lxml").get_text(" ")
    m = re.search(r"([\d.,]+)\s*(?:النتائج|Results?)\s*\(\s*(?:الصفحة|Page)\s*(\d+)\s*/\s*([\d.,]+)", t)
    return (int(re.sub(r"[.,]", "", m.group(1))), int(re.sub(r"[.,]", "", m.group(3)))) if m else (0, 0)
def search_all(c, per=1000, **over):
    rows, page = [], 1
    while True:
        r = c.search(recordCountPerPage=str(per), currentPageNo=str(page), **over)
        n, pages = total_text(r.text); got = parse_rows(r.text); rows += got
        if page >= pages or not got: break
        page += 1
    return n, rows
YEARS = [str(y) for y in range(2018, 2024)]
c = Client()
rows, fy = load("list.json"), load("fy.json")
if rows is None:
    rows, fy = [], {}
    for y in YEARS:
        n, rr = search_all(c, searchFiscalYear=y)
        P("FY", y, n, "reported;", len(rr), "parsed")
        if n != len(rr): P("  WARNING count mismatch", y)
        for x in rr: fy.setdefault(x["tender_no"], []).append(y)
        rows += rr
    save("list.json", rows); save("fy.json", fy)
save("keywords.json", load("keywords.json") or {})
sub = load("subtype.json")
if sub is None:
    soup = BeautifulSoup(c.refresh(), "lxml"); codes = []
    for sid, t1 in [("tendTypeCd2Goods", "EP0011"), ("tendTypeCd2GSDService", "EP0012"), ("tendTypeCd2GTDService", "EP0014"), ("tendTypeCd2Medicine", "EP0016")]:
        for o in soup.select(f"select#{sid} option"):
            if o.get("value"): codes.append((t1, sid, o["value"], o.get_text(strip=True)))
    jobs = [(y, *k) for y in YEARS for k in codes]
    sub = {}; lock = threading.Lock(); tl = threading.local()
    def sj(j):
        y, t1, sid, cd, nm = j
        if not hasattr(tl, "c"): tl.c = Client()
        field = "tendTypeCd2Goods" if sid == "tendTypeCd2Medicine" else sid
        n, rr = search_all(tl.c, searchFiscalYear=y, searchTendTypeCd1=t1, searchTendTypeCd2=cd, **{field: cd})
        with lock:
            for x in rr: sub[x["tender_no"]] = f"{nm} [{cd}]"
            if n: P("subtype", y, cd, nm, n, len(rr))
    with ThreadPoolExecutor(3) as ex: list(ex.map(sj, jobs))
    save("subtype.json", sub); P("subtype map", len(sub))
allrows = {x["tender_no"]: x for x in rows}
det = load("details.json") or {}
todo = [x for k, x in allrows.items() if k not in det or "_error" in (det[k].get("kv") or {"_error": 1})]
P("details todo", len(todo), "of", len(allrows))
lock = threading.Lock(); tl = threading.local()
def work(x):
    if not hasattr(tl, "c"): tl.c = Client()
    kv, de = {"_error": "no data"}, None
    for i in range(3):
        try:
            kv, de = detail.parse(detail.fetch(tl.c, x["args"]))
            if kv: break
            tl.c.refresh()
        except Exception as e:
            kv, de = {"_error": repr(e)}, None; time.sleep(5)
    with lock:
        det[x["tender_no"]] = {"kv": kv, "de_block": de}
        if len(det) % 250 == 0: save("details.json", det); P("details", len(det))
with ThreadPoolExecutor(4) as ex: list(ex.map(work, todo))
save("details.json", det)
P("DONE", len(det), "errors", sum(1 for v in det.values() if "_error" in (v.get("kv") or {"_error": 1})))
