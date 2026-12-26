#!/usr/bin/env python3
"""
Self-test for the Jordan Tender Monitor.
Run:  python selftest.py
No internet needed - it spins up a local mock "ministry website", runs the real
monitor against it twice, and checks every stage: scraping, baseline run,
new-tender detection, Arabic+English keyword matching, JONEPS table parsing,
and text normalization. Prints PASS/FAIL per check and exits non-zero on
failure, so you can also run it in CI.
"""

import contextlib
import http.server
import io
import os
import socketserver
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

BASE = Path(__file__).resolve().parent
def _free_port():
    import socket
    with socket.socket() as so:
        so.bind(("127.0.0.1", 0))
        return so.getsockname()[1]


PORT = _free_port()  # any free port - a fixed one can be held by another process

PAGE_V1 = """<html><body>
<nav><a href="/">الرئيسية</a><a href="/c">اتصل بنا</a></nav>
<a href="/t/1">عطاء رقم 12/2026 توريد قرطاسية ومواد مكتبية للوزارة</a>
<a href="/t/2">عطاء رقم 13/2026 توريد وتركيب أجهزة حاسوب وخوادم لمركز البيانات</a>
</body></html>"""

PAGE_V2 = PAGE_V1.replace(
    "</body></html>",
    """<a href="/t/3">عطاء رقم 14/2026 توريد وتركيب أنظمة حماية Firewall وأنظمة الأمن السيبراني</a>
<a href="/t/4">عطاء رقم 15/2026 توريد أثاث مكتبي وكراسي</a>
</body></html>""",
)

# Real row structure captured from the live site (joneps_search_request.md §4)
JONEPS_SAMPLE = """<html><body><table>
<tr><th>رقم</th><th>الاسم</th><th>الجهة</th><th>النوع</th><th>النشر</th><th>الايداع</th></tr>
<tr>
  <td><a href="#" onclick="fn_goDetail('2026004485','00','','EP1311','' ,'EP0061', 'EP0021', 'EP0011');">2026004485-00</a></td>
  <td><a href="#" onclick="fn_goDetail('2026004485','00','','EP1311','' ,'EP0061', 'EP0021', 'EP0011');">شراء وتحديث نظام حماية الشبكة الخاص</a></td>
  <td>دائرة المشتريات الحكومية</td><td>اللوازم</td><td>30/09/2026</td><td>27/10/2026</td>
</tr>
<tr><td colspan="6">الاستفسار الايداع مفتوح محال مبدئيا محال نهائيا</td></tr>
<tr>
  <td><a href="#" onclick="fn_goDetail('2026004465','00','','EP1312','' ,'EP0061', 'EP0021', 'EP0012');">2026004465-00</a></td>
  <td><a href="#" onclick="fn_goDetail('2026004465','00','','EP1312','' ,'EP0061', 'EP0021', 'EP0012');">العطاء المركزي لإنشاء مركز جمرك حدود الكرامة</a></td>
  <td>دائرة العطاءات الحكومية</td><td>أشغال</td><td>01/11/2026</td><td>15/11/2026</td>
</tr>
<tr><td colspan="6">الاستفسار الايداع</td></tr>
</table></body></html>"""

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond)))
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + (f"  ({detail})" if detail and not cond else ""))


def run_monitor(env):
    p = subprocess.run(
        [sys.executable, str(BASE / "monitor.py")],
        capture_output=True, text=True, env=env, cwd=BASE, timeout=120,
    )
    print("    " + " / ".join(l for l in p.stdout.splitlines() if l.startswith(("[result]", "[info]", "[email]"))))
    return p.stdout + p.stderr


def main():
    tmp = Path(tempfile.mkdtemp(prefix="tm_selftest_"))
    www = tmp / "www"
    www.mkdir()
    (www / "index.html").write_text(PAGE_V1, encoding="utf-8")

    src_file = tmp / "sources.yaml"
    src_file.write_text(
        "sources:\n"
        "  - id: mock\n"
        "    name: \"Mock Ministry\"\n"
        f"    url: \"http://127.0.0.1:{PORT}/index.html\"\n"
        "    parser: generic\n"
        "    enabled: true\n",
        encoding="utf-8",
    )

    env = dict(os.environ)
    env.update({
        "TM_SOURCES_FILE": str(src_file),
        "TM_STATE_FILE": str(tmp / "state" / "seen.json"),
        "NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost",
        "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1",  # Windows piped-output safety
        "TM_SAVE_WITHOUT_EMAIL": "1",  # the test has no SMTP; still persist state between runs
        "TM_NO_DOTENV": "1",  # never load the PC's .env (real email settings) in a test run
    })
    # make sure no real email goes out during the test
    for k in ("SMTP_HOST", "SMTP_USER", "SMTP_PASS", "EMAIL_TO"):
        env.pop(k, None)

    handler = type("H", (http.server.SimpleHTTPRequestHandler,), {
        "directory": str(www), "log_message": lambda *a, **k: None,
    })
    socketserver.TCPServer.allow_reuse_address = True
    httpd = socketserver.TCPServer(("127.0.0.1", PORT), lambda *a, **k: handler(*a, directory=str(www), **k))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    print("\n== 1. Scrape + baseline run ==")
    out1 = run_monitor(env)
    check("mock site scraped (2 items found)", "2 items on page" in out1, out1[-300:])
    check("first run is a silent baseline", "First run: baseline recorded" in out1)

    print("\n== 2. New-tender detection + keyword matching ==")
    (www / "index.html").write_text(PAGE_V2, encoding="utf-8")
    out2 = run_monitor(env)
    check("2 new tenders detected", "2 new" in out2)
    check("cyber tender MATCHED (Firewall / الأمن السيبراني)", "matched=1" in out2 and "Firewall" in out2)
    check("furniture tender NOT matched but still reported", "other_new=1" in out2)
    check("alert email would be sent", "would have sent" in out2 or "sent to" in out2)

    print("\n== 3. Run again with no changes ==")
    out3 = run_monitor(env)
    check("no duplicate alerts on unchanged page", "matched=0 other_new=0" in out3)

    print("\n== 4. JONEPS parser ==")
    sys.path.insert(0, str(BASE))
    import monitor as m  # noqa: E402
    items = m.parse_joneps(JONEPS_SAMPLE, "https://www.joneps.gov.jo/ep/invt/x.do", 12)
    check("JONEPS rows parsed (stage-bar rows skipped)", len(items) == 2, f"got {len(items)}")
    check("JONEPS detail link built from fn_goDetail args", any("tendNo=2026004485" in i["url"] for i in items))
    check("JONEPS item carries title + entity + type + deadline",
          any("نظام حماية الشبكة" in i["title"] and "دائرة المشتريات الحكومية" in i["title"]
              and "27/10/2026" in i["title"] for i in items))

    print("\n== 5. Arabic normalization / matcher ==")
    cfg = m.load_yaml(BASE / "config.yaml")
    match = m.build_matcher(cfg)
    check("diacritics + alef variants ('الأَمْن السِّيبْراني')", bool(match("عطاء الأَمْن السِّيبْراني للوزارة")))
    check("English vendor name (Fortinet)", bool(match("Supply of Fortinet NGFW licenses")))
    check("plain furniture title does not match", not match("توريد أثاث مكتبي وكراسي للمديرية"))
    check("bare Arabic نظام matches (calibration finding)", bool(match("نظام رصد وتحليل المحتوى الاعلامي")))
    check("acronym needs word boundary: 'nasal spray' no NAS hit", not match("Supply of nasal spray drops"))
    check("acronym as word matches: 'NAS storage'", bool(match("توسعة NAS للمستشفى")))
    check("drug 'Paracetamol Tablet' does not match", not match("Paracetamol 500mg Tablet"))
    check("Arabic تابلت still matches", bool(match("شراء أجهزة تابلت لمدارس الوزارة")))

    print("\n== 6. Fixes from the 2026-11-04 live dry-run ==")
    check("strong hit stars (تحديث اجهزة حماية نوع Fortinet)", bool(match("تحديث اجهزة حماية نوع Fortinet")))
    check("fire-alarm 'نظام' is vetoed", not match("ادامة نظام انذار الحريق واطفاء الحريق"))
    check("HVAC 'نظام' is vetoed", not match("ادامة نظام التكييف لدى مبنى المعهد القضائي"))
    check("'CT Scanner' medical device not starred", not match("تقديم جهاز Spiral Multi Slice CT Scanner مقابل عقد صيانة"))
    check("veto never cancels a strong hit (خوادم + حريق)", bool(match("نظام اطفاء حريق لغرفة الخوادم")))
    check("طبي-inside-تطبيق trap: pen-test of web apps stars",
          bool(match("شراء خدمات استشارية متخصصة باختبار الاختراق لتطبيقات الويب")))
    check("mobile app tender stars", bool(match("إعادة تطوير تطبيق الهاتف المحمول الخاص بوزارة العدل")))
    check("medicine-type tender never starred", not match("Software-guided insulin pump", "أدوية"))
    jn = m.parse_joneps(JONEPS_SAMPLE.replace("شراء وتحديث نظام حماية الشبكة الخاص",
                                              "تدريب الكوادر على اللياقة"), "https://www.joneps.gov.jo/x.do", 12)
    check("JONEPS: keywords ignore the entity column",
          not match(jn[0].get("match_text", jn[0]["title"]), jn[0].get("type", "")) if jn else False)
    a = m.parse_joneps(JONEPS_SAMPLE, "https://www.joneps.gov.jo/x.do", 12)[0]
    b = m.parse_joneps(JONEPS_SAMPLE.replace("27/10/2026", "10/11/2026"), "https://www.joneps.gov.jo/x.do", 12)[0]
    check("JONEPS: deadline extension does NOT re-alert (same fingerprint)",
          m.fingerprint("joneps_v2", a) == m.fingerprint("joneps_v2", b))
    nav = [{"title": "مجلس منظمة الطيران المدني يقر قرارا جديدا", "url": "https://x.jo/node/1"},
           {"title": "إعلان طرح عطاء توريد أجهزة شبكات", "url": "https://x.jo/node/2"}]
    req = [m.normalize(x) for x in ["عطاء", "tender"]]
    kept = [i for i in nav if any(r in m.normalize(i["title"] + " " + i["url"]) for r in req)]
    check("require_terms keeps tender links, drops homepage news", len(kept) == 1 and "عطاء" in kept[0]["title"])

    print("\n== 7. Site-specific tender pages (structures captured 2026-11-04) ==")
    YW = """<table id="ContentPlaceHolder1_GridView1">
<tr><th>رقم العطاء</th><th>اسم العطاء</th><th>a</th><th>b</th><th>c</th><th>d</th><th>اخر موعد للايداع</th><th>e</th><th>f</th><th>g</th><th>h</th></tr>
<tr><td>O-T-S-2026-0174</td><td>Consulting Services to Develop and Implement Policies, Procedures and Workflows across Yarmouk Water Company</td>
<td>4/11/2026</td><td>25/11/2026</td><td>-</td><td>-</td><td>30/11/2026</td><td>200</td><td><a href="ImageUpload/Doc1.pdf">عرض</a></td><td><a href="ImageUpload/Doc1.pdf">عرض</a></td><td>-</td></tr>
<tr><td>C – T – W – 2026-084</td><td>مشروع تمديد خط مياه في بلدة المكيفتة / حي الشاوي-محافظة المفرق</td>
<td>3/11/2026</td><td>12/11/2026</td><td>-</td><td>-</td><td>16/11/2026</td><td>25</td><td><a href="ImageUpload/C-T-W-2026-084.pdf">عرض</a></td><td>-</td><td>-</td></tr>
<tr><td colspan="11"><table><tr><td>1</td><td>2</td><td>3</td><td>4</td><td>5</td><td>6</td><td>7</td><td>8</td><td>9</td><td>10</td><td>...</td></tr></table></td></tr>
</table>"""
    yw_src = {"css": "table#ContentPlaceHolder1_GridView1 tr", "columns": {"no": 0, "name": 1, "deadline": 6}}
    yw = m.parse_table(YW, "https://www.yw.com.jo/Tenders.aspx", 12, yw_src)
    check("Yarmouk Water: 2 tenders parsed, header + nested pager ignored", len(yw) == 2, f"got {len(yw)}")
    check("Yarmouk Water: deadline column shown in alert", any("deadline 30/11/2026" in i["title"] for i in yw))
    yw2 = m.parse_table(YW.replace("C – T – W – 2026-084", "C-T-W-2026-084").replace("16/11/2026", "20/11/2026"),
                        "https://www.yw.com.jo/Tenders.aspx", 12, yw_src)
    check("Yarmouk Water: dash/space variants + edited date -> same identity",
          {m.fingerprint("yw_tenders", i) for i in yw} == {m.fingerprint("yw_tenders", i) for i in yw2})
    check("Yarmouk Water: consulting tender not starred (policies/workflows, not IT)",
          not match(yw[0]["match_text"]))

    AHU = """<div id="ContentPlaceHolder1_Panel4924"><table>
<tr><th>رقم العطاء</th><th>عنوان العطاء</th><th>تاريخ الطرح</th><th>x</th><th>y</th><th>موعد فتح العروض</th><th>z</th><th>w</th><th>v</th><th>u</th></tr>
<tr class="style-table2"><td>9/2026</td><td>صيانة المرافق الصحية في الجامعة</td><td>2026/10/27</td><td>2026-11-01</td><td>2026-11-22</td><td>22/11/2026, 12:00</td><td>25 دينار</td><td><a href="/Admin_Site/x.pdf">ملف</a></td><td>إستدراج عروض</td><td>لجنة العطاءات</td></tr>
<tr class="style-table2"><td>10/2026</td><td>توريد وتركيب جدار ناري وأجهزة شبكات لمبنى الحاسوب</td><td>2026/11/04</td><td>2026-11-05</td><td>2026-11-20</td><td>20/11/2026, 12:00</td><td>50 دينار</td><td></td><td>إستدراج عروض</td><td>لجنة العطاءات</td></tr>
</table></div>"""
    ahu_src = {"css": "#ContentPlaceHolder1_Panel4924 tr", "columns": {"no": 0, "name": 1, "posted": 2, "opening": 5}}
    ahu = m.parse_table(AHU, "https://www.ahu.edu.jo/TenderAr.aspx?type=1&ID=4924&Ic=0", 12, ahu_src)
    check("AHU: 2 tenders parsed", len(ahu) == 2, f"got {len(ahu)}")
    check("AHU: firewall tender starred, sanitation not",
          bool(match(ahu[1]["match_text"])) and not match(ahu[0]["match_text"]))
    ahu_round2 = m.parse_table(AHU.replace("صيانة المرافق الصحية في الجامعة", "صيانة المرافق الصحية في الجامعة / للمرة الثانية"),
                               "https://www.ahu.edu.jo/x", 12, ahu_src)
    check("AHU: reused number with new round title -> NEW identity",
          m.fingerprint("ahu_tenders", ahu[0]) != m.fingerprint("ahu_tenders", ahu_round2[0]))

    CARC = """<nav><a href="/ar/node/1">الأخبار والتصريحات الصحفية الرسمية</a></nav>
<div class="news"><a href="/ar/node/1624">مجلس منظمة الطيران المدني الدولي يقر قرارا</a></div>
<div class="view-content"><div class="views-row"><a href="/ar/node/1691">عقد صيانة الاعمال الكهربائية والتكييف والهوائيات في المطارات</a>
<time datetime="2026-10-25">25</time><time datetime="2026-11-04">4</time><a href="/ar/node/1691">إقرأ المزيد</a></div></div>"""
    carc = m.parse_generic(CARC, "https://carc.gov.jo/ar/tenders/13", 12, {"css": "div.views-row"})
    check("CARC: only the tender row kept (news + menu + 'read more' dropped)",
          len(carc) == 1 and carc[0]["url"].endswith("/ar/node/1691"), f"got {[i['title'] for i in carc]}")
    check("CARC: empty current list parses to 0 items (not an error)",
          m.parse_generic("<div class='view-content'></div>", "https://carc.gov.jo/ar/tenders/13", 12,
                          {"css": "div.views-row"}) == [])

    # ---- entity tender pages (parser: notices, site_readers.py) ----
    tpl = ("<form><a href='/Ar/TendersDetails/x1'><div class='media'><h5><span id='c_lvTenders_ctrl0_lblTitle'>"
           "عطاء شراء جدار ناري Firewall رقم 5/2026</span></h5><p><span id='c_lvTenders_ctrl0_lblTender_PublishDate'>"
           "01/12/2026</span><span id='c_lvTenders_ctrl0_lblTender_ExpiredhDate'>20/12/2026</span></p>"
           "<span id='c_lvTenders_ctrl0_lblBrif'>توريد وتركيب</span></div></a>"
           "<a href='/Ar/TendersDetails/x2'><div class='media'><h5>عطاء صيانة الخوادم الرئيسية</h5>"
           "<p><span id='c_lvTenders_ctrl1_lblTender_PublishDate'>02/12/2026</span></p></div></a></form>")
    n1 = m.parse_notices(tpl, "https://ncscm.gov.jo/Ar/Modules/Tenders", 12)
    check("Entity template: both tenders read, with and without a title id", len(n1) == 2, str(n1))
    check("Entity template: link + summary kept for matching",
          bool(n1) and n1[0]["url"].endswith("/Ar/TendersDetails/x1") and "توريد" in n1[0]["match_text"])
    n2 = m.parse_notices(tpl.replace("/x1", "/moved"), "https://ncscm.gov.jo/Ar/Modules/Tenders", 12)
    check("Entity template: moved link keeps the same identity (no re-alert)",
          bool(n1 and n2) and m.fingerprint("s", n1[0]) == m.fingerprint("s", n2[0]))
    table_html = ("<form><table><tr><td>رقم العطاء</td><td>وصف العطاء</td><td>تاريخ الإغلاق</td></tr>"
                  "<tr><td>72</td><td>صيانة الخوادم و وحدة التخزين المركزية</td><td>21 / 12 / 2026</td></tr></table></form>")
    n3 = m.parse_notices(table_html, "https://hu.edu.jo/unitcenter/tender_anno.aspx", 12)
    check("Entity table page: row read although it never says 'tender' (header does)",
          len(n3) == 1 and "الخوادم" in n3[0]["title"], str(n3))
    check("Entity page: menus and headers are not tenders",
          m.parse_notices("<ul><li><a href='/a'>العطاءات المطروحة حاليا</a></li></ul>", "https://x.gov.jo/", 12) == [])

    # ---- donor-funded source (parser: donors_api) - stubbed, no network ----
    sys.path.insert(0, str(Path(m.__file__).resolve().parent / "seneye"))
    import harvest_donors as hd
    from datetime import date as _d, timedelta as _td
    fut, past = (_d.today() + _td(days=10)).isoformat(), (_d.today() - _td(days=3)).isoformat()
    base = {"source": "World Bank", "published": _d.today().isoformat(), "implementing_agency": "MoPIC", "buyer": "",
            "entity_code": "", "area": "Next-gen firewall / network security", "url": "https://wb/x"}
    fake = [dict(base, notice_id="A", notice_type="Invitation for Bids", title="Supply of NGFW", fit="core", deadline=fut),
            dict(base, notice_id="B", notice_type="Contract Award", title="NGFW award", fit="core", deadline=""),
            dict(base, notice_id="C", notice_type="Invitation for Bids", title="Water network works", fit="non_it", deadline=fut),
            dict(base, notice_id="D", notice_type="Invitation for Bids", title="Old NGFW tender", fit="core", deadline=past)]
    _wf, _wr, _tr = hd.wb_fetch, hd.wb_rows, hd.ted_rows
    hd.wb_fetch, hd.wb_rows, hd.ted_rows = (lambda s: []), (lambda d, f, e: (fake, [])), (lambda s, f, e: [])
    try:
        don = m.fetch_donor_items({"lookback_days": 120})
    finally:
        hd.wb_fetch, hd.wb_rows, hd.ted_rows = _wf, _wr, _tr
    check("Donor-funded: only the open in-scope bid alerts (no award, non-IT or past deadline)",
          [i["key"] for i in don] == ["World Bank|A"], str([i.get("key") for i in don]))
    check("Donor-funded: alert carries deadline + forced match",
          bool(don) and fut in don[0]["title"] and don[0]["force_hits"][0].startswith("donor-funded core"))

    # ---- source health (phase 6) ----
    import json as _json, tempfile as _tf
    _old_state = m.STATE_FILE
    m.STATE_FILE = Path(_tf.mkdtemp()) / "seen.json"
    try:
        for _ in range(3):
            m.save_health({"dead_site": (None, "fetch failed: 404"), "live_site": (7, "")})
        _h = _json.loads((m.STATE_FILE.parent / "health.json").read_text(encoding="utf-8"))
    finally:
        m.STATE_FILE = _old_state
    check("Source health: each run is recorded per source", len(_h.get("dead_site", [])) == 3 and _h["live_site"][-1][1] == 7)
    sys.path.insert(0, str(Path(m.__file__).resolve().parent / "seneye"))
    import source_health as _sh
    check("Source health: 3 failed runs in a row are flagged BROKEN, a quiet site is not",
          _sh.classify(_h["dead_site"])[0] == "BROKEN" and _sh.classify([["t", 0, ""]] * 8)[0] != "BROKEN")
    check("Source health: a source that never returned a tender is UNVERIFIED, not OK",
          _sh.classify([["t", 0, ""]] * 8)[0] == "UNVERIFIED" and _sh.classify([["t", 0, ""]] * 7 + [["t", 2, ""]])[0] == "OK"
          and _sh.classify([["t", 3, ""]] * 8)[0] == "OK")

    # ---- state file survives a crash mid-write (review, Dec 2026) ----
    _old_state = m.STATE_FILE
    m.STATE_FILE = Path(_tf.mkdtemp()) / "seen.json"
    try:
        m.save_state({"s1": {"a": "2026-12-01"}})
        m.save_state({"s1": {"a": "2026-12-01", "b": "2026-12-02"}})
        _bakf = m.STATE_FILE.with_name("seen.json.bak")
        check("State: saved atomically, previous run kept as seen.json.bak",
              m.load_state() == {"s1": {"a": "2026-12-01", "b": "2026-12-02"}} and _bakf.exists()
              and _json.loads(_bakf.read_text(encoding="utf-8")) == {"s1": {"a": "2026-12-01"}}
              and not m.STATE_FILE.with_name("seen.json.tmp").exists())
        m.STATE_FILE.write_text('{"s1": {"a": "2026-12-0', encoding="utf-8")   # truncated, as after a power cut
        with contextlib.redirect_stdout(io.StringIO()):
            _rec = m.load_state()
        check("State: a truncated seen.json falls back to the backup (no silent re-baseline)",
              _rec == {"s1": {"a": "2026-12-01"}})
        _bakf.write_text("", encoding="utf-8")
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                m.load_state()
            _raised = False
        except RuntimeError:
            _raised = True
        check("State: corrupt state with no usable backup stops the run instead of starting empty", _raised)
    finally:
        m.STATE_FILE = _old_state

    # ---- alerts follow the portfolio rules, with a keyword safety net (Dec 2026) ----
    _fit = m.build_fit()
    _kw = lambda text, ttype="": ["laptop"] if "laptop" in text.lower() else (["firewall"] if "firewall" in text.lower() else None)
    check("Alerts: portfolio rules load next to the monitor", _fit is not None)
    if _fit is not None:
        check("Alerts: a firewall tender is starred as core, with the reason",
              m.rate_item({"title": "توريد وتركيب جدار ناري Next Generation Firewall"}, _kw, _fit)[0] == "core"
              and "solution area" in m.rate_item({"title": "توريد وتركيب جدار ناري Next Generation Firewall"}, _kw, _fit)[1])
        check("Alerts: a laptop tender is not starred but its keyword hit is kept for the safety list",
              m.rate_item({"title": "شراء اجهزة حاسوب محمول Laptop"}, _kw, _fit) == ("", "", ["laptop"]))
    check("Alerts: without the portfolio rules the keyword lists still star tenders",
          m.rate_item({"title": "Supply of firewall"}, _kw, None)[0] == "keyword"
          and m.rate_item({"title": "office chairs"}, _kw, None)[0] == "")
    check("Alerts: donor notices keep their own rating",
          m.rate_item({"title": "x", "force_hits": ["donor-funded core: NGFW"]}, _kw, _fit)[0] == "core")
    _mail = m.render_email([{"source": "S", "title": "T1", "url": "u", "hits": [], "tier": "core", "why": "partner brand: Fortinet"}],
                           [], [], {}, [{"source": "S", "title": "T2", "url": "u", "hits": ["laptop"]}])
    check("Alerts: e-mail shows the tier, the reason and the keyword-only list",
          "CORE" in _mail and "partner brand: Fortinet" in _mail and "Keyword match only (1)" in _mail and "T2" in _mail)

    # ---- dashboard logic (fit rules, pipeline matching). Reported, but a failure here never stops
    #      the daily monitor: editing profile.yaml must not be able to switch the alerts off. ----
    _core_n = len(results)
    try:
        # ---- portfolio fit (seneye/fit.py): cases from the Dec 2026 review ----
        from fit import Fit as _Fit
        _f = _Fit()
        _tier = lambda *a, **k: _f.classify(*a, **k).tier
        _in = ("core", "adjacent")
        check("Fit: firewall renewal on a partner brand is core",
              _tier("شراء تجديد رخص الحماية الخاصة باجهزة الحماية FIRE WALL من نوع PALO ALTO PA-3220") == "core")
        check("Fit: look-alikes are not IT (regulatory sandbox, metal storage units, HDMI switch, EPP- tender number)",
              _tier("Telecommunications & Postal Regulatory Sandbox") not in _in
              and _tier("وحدات تخزين معدنية / مستشفى الاميرة بسمة الجديد") not in _in
              and _tier("Supply of HDMI SWITCH") not in _in
              and _tier("قرار اللجنة الفنية للعطاء رقم EPP-CCP-01/2023") not in _in)
        check("Fit: heart stents, surgical mesh, road posts and housing works are not networks",
              all(_tier(x) not in _in for x in ("شبكات وبالونات القلب", "تأمين احتياجات المستشفى من الشبكات الجراحية Mesh",
                                                "Delineator post للسلامة المرورية", "أعمال البنية التحتية لمشروع إسكان جريبا"))
              and _tier("البنية التحتية لمشروع تحليل الذكاء الاصطناعي") in _in)
        check("Fit: award-line text cannot turn radar or printer ink into core (Thales, toner code LMS)",
              _tier("توريد وتركيب وتشغيل نظام راداري DME TO DME", extra="Thales انظمة مراقبة رادارية", awarded=True) not in _in
              and _tier("شراء أحبار ودرمات للطابعات والفاكسات والات التصوير", extra="ORINK TONER Brother LMS 5340", awarded=True) not in _in
              and _tier("HSM Upgrade", extra="Thales Luna HSM") == "core")
        check("Fit: PCs stay out of scope even when the brand is named; an AI server from Dell stays in",
              _tier("Mini Computer", subtype="EP0124", extra="Lenovo ThinkCentre M90q Gen 6", awarded=True) == "peripheral"
              and _tier("Designing, Delivering, and Commissioning of AI-Enabled Computing Solution", subtype="EP0124",
                        extra="Dell & NVIDIA", awarded=True) in _in)
        check("Fit: an internet-service tender stays visible while open, counts only if the award shows network kit",
              _tier("إيصال خدمة الانترنت للغرف الصفية") == "adjacent"
              and _tier("إيصال خدمة الانترنت للغرف الصفية", extra="Huawei Access Point Access Switches 24 ports PoE", awarded=True) == "core"
              and _tier("تزويد الجامعات الأردنية الرسمية بخدمة الانترنت والربط بين المواقع", extra="Orange Internet service", awarded=True) == "peripheral")
        check("Fit: tape library is backup (core); VoIP stays adjacent",
              _tier("عطاء توريد وتركيب وتشغيل Tape Library") == "core"
              and _tier("توريد و تشغيل نظام (Central VoIP PBX) مع حلول مركز اتصال متكامل", awarded=True) == "adjacent")

        # ---- pipeline: last year's renewal tender must not hide next year's planned renewal ----
        import build_pipeline as _bp
        from datetime import date as _d
        check("Pipeline: FY2027 plan published 24 Nov 2026 only matches tenders from that day on",
              _bp.match_window_start(2027, _d(2026, 11, 24), _d(2026, 11, 24)) == _d(2026, 11, 24)
              and _bp.match_window_start(2027, _d(2026, 11, 24), _d(2027, 4, 1)) == _d(2026, 11, 24)
              and _bp.match_window_start(2027, None, None) == _d(2027, 1, 1))
        check("Pipeline: plan published late in its own year matches from 1 January; never before 1 July of the year before",
              _bp.match_window_start(2026, _d(2026, 3, 10), None) == _d(2026, 1, 1)
              and _bp.match_window_start(2026, _d(2025, 2, 1), _d(2025, 1, 5)) == _d(2025, 7, 1)
              and _bp.match_window_start(0) == _d(2000, 1, 1))
        # ---- renewals: replacement tender detection (build_intel) ----
        import pandas as _pd
        import build_intel as _bi
        _T = _pd.Timestamp
        _cands = [{"no": "2026004782-01", "title": "تجديد رخص نظام Splunk Enterprise Security", "status": "دعوة عطاء",
                   "published": _T("2026-12-06"), "deadline": _T("2026-12-30")},
                  {"no": "2025004038-01", "title": "تجديد رخص نظام Splunk Enterprise Security", "status": "x",
                   "published": _T("2025-11-26"), "deadline": _T("2025-12-10")},
                  {"no": "2026009999-00", "title": "شراء اثاث مكتبي", "status": "دعوة عطاء",
                   "published": _T("2026-12-07"), "deadline": _T("2026-12-30")}]
        _s = _bi.successor_of("تجديد رخص نظام Splunk Enterprise Security", _T("2026-01-04"), "2025004038-01", _cands)
        _other = [{"no": "2025001411-00", "title": "تجديد رخص نظام نوتانكس", "status": "دعوة عطاء",
                   "published": _T("2025-06-01"), "deadline": _T("2025-06-20")}]
        check("Renewals: sharing only generic words (renew licences of a system) is not a successor",
              _bi.successor_of("تجديد رخص نظام DLP", _T("2025-03-06"), "2025000153-01", _other) is None)
        check("Renewals: the later look-alike tender of the same buyer is the successor (not itself, not furniture)",
              _s is not None and _s["no"] == "2026004782-01"
              and _bi.successor_of("تجديد رخص نظام Splunk", _T("2027-01-01"), "2025004038-01", _cands) is None)
        check("Renewals: stage is open now / re-tendered / due / next 90 days",
              _bi.renewal_stage(_T("2026-11-04"), _s, _T("2026-12-24")) == "open now"
              and _bi.renewal_stage(_T("2026-11-04"), dict(_s, deadline=_T("2026-12-14")), _T("2026-12-24")) == "re-tendered"
              and _bi.renewal_stage(_T("2026-11-04"), dict(_s, status="ملغي / دعوة عطاء"), _T("2026-12-24")) == "due"
              and _bi.renewal_stage(_T("2027-02-01"), None, _T("2026-12-24")) == "next 90 days")

        # ---- tender lists published as a feed (Aqaba Water, Tafila Technical University) ----
        import site_readers as _sr
        from datetime import datetime as _dt
        _fd = _sr.read_notices('<?xml version="1.0" encoding="UTF-8"?><rss xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel><title>x</title>'
                               '<item><title>استدراج عروض (22/ 2026) تجديد عقد الصيانة لمنتجات اوراكل</title><link>https://www.ttu.edu.jo/14176/</link>'
                               '<pubDate>Wed, 18 Nov 2026 10:41:37 +0000</pubDate><content:encoded><![CDATA[<p>آخر موعد 30/11/2026</p>]]></content:encoded></item>'
                               '</channel></rss>', "https://www.ttu.edu.jo/")
        check("Tender feed: title, date, text and link are read",
              len(_fd) == 1 and "اوراكل" in _fd[0]["title"] and _fd[0]["published"] == _dt(2026, 11, 18, 10, 41, 37)
              and _fd[0]["url"].endswith("/14176/") and "30/11/2026" in _fd[0]["summary"])

        # ---- open tender pages: only what the document says ----
        import build_tender_pages as _tp
        _f, _d = _tp.read_documents([("d.pdf", 3, _tp.clean(
            "(%10) من قيمة الإحالة ضمان الأداء (كفالة التنفيذ)\n(%5) من قيمة الإحالة لمدة 3 سنوات (كفالة الصيانة)\n"
            "Bidder shall submit proof of partnership with the Cisco/Splunk, valid for at least the past year.\nنموذج تفويض الجهة المصنعة (ان كان مطلوبا)\n"
            "تأمين حسن التنفيذ لا يقل عن 20% من قيمة الخدمات غير المنفذة"))])
        check("Tender pages: bonds from the right table row, partner condition with its page, blank forms and penalties left out",
              {x["key"]: x["value"] for x in _f} == {"performance_bond": "10%", "maintenance_bond": "5%"}
              and [(x["key"], x["page"]) for x in _d] == [("partner", 3)] and "Splunk" in _d[0]["quote"])
        check("Tender pages: an unlikely offer validity is flagged, not repeated as fact",
              "probably days" in _tp.validity("90 أشهر") and _tp.validity("3 أشهر") == "3 months" and _tp.validity("120 أيام") == "120 days")

        # ---- sign of life for the alarm ----
        import daily_site as _ds
        _hb = Path(tempfile.mkdtemp()) / "heartbeat.csv"
        _g = _ds.beat(_hb, 0, _dt(2026, 12, 27, 8, 5, tzinfo=_ds.AMMAN))
        _b = _ds.beat(_hb, 1, _dt(2026, 12, 27, 14, 35, tzinfo=_ds.AMMAN))
        check("Heartbeat: a failed run is recorded but keeps the time of the last good one",
              _g["last_good_run"] == "2026-12-27T08:05:00+03:00" and _b["last_good_run"] == _g["last_good_run"] and _b["last_run"] > _g["last_run"])

        # ---- JONEPS list: brand-new tenders ----
        import refresh_joneps as _rj
        _bar = "".join(f"<a{{}}>{x}</a>" for x in ("الاستفسار", "الايداع", "مفتوح", "محال مبدئيا", "محال نهائيا"))
        def _row(cur):
            _c = ['' if i != cur else ' class="current"' for i in range(5)]
            return ("<table><tr><td><a onclick=\"fn_goDetail('2026005310','00','','EP1311','','EP0061','EP0021','EP0011')\">2026005310-00</a></td>"
                    "<td>SOC</td><td>NEPCO</td><td>x</td><td>22/12/2026</td><td>24/01/2027</td></tr><tr><td><div class='step'>"
                    + _bar.format(*_c) + "</div></td></tr></table>")
        _st = lambda cur: _rj.list_rank(_rj.rows_with_stage(_row(cur))[0]["stage"])
        check("JONEPS list: a tender with no step marked is an open invitation, not a final award; old misreads are repaired",
              _st(None) == 0 and _st(2) == 1 and _st(4) == 3
              and _rj.misread_award("نشر الإحالة النهائية", "") and _rj.misread_award("نشر الإحالة النهائية (تحديث 11/12/2026)", "مفتوح")
              and not _rj.misread_award("فعال / نشر الإحالة النهائية", "محال مبدئيا") and not _rj.misread_award("نشر الإحالة النهائية", "محال نهائيا"))

        # ---- two-envelope tenders ----
        import tech_stage as _ts
        _pg = ("<div>نتائج فتح العروض الفنية</div><td>[200000001] شركة أ</td><td>2026-01-05 11:20</td><td>[200000002] شركة ب</td><td>2026-01-05 11:40</td>"
               "<div>نتائج فتح العروض المالية</div><td>[200000001] شركة أ</td><td>2026-01-05 11:20</td>")
        check("Two-envelope tenders: every technical bidder is counted, not only those whose price was opened",
              [x[0] for x in _ts.technical_bidders(_pg)[0]] == ["200000001", "200000002"] and _ts.technical_bidders(_pg)[1]
              and _ts.technical_bidders("<td>[200000001] x 2026-01-05 11:20</td>") == ([], False))

        # ---- World Bank procurement plans ----
        import harvest_wb_plans as _wb
        _txt = ("JO-MOIT-IDF-1-GO-RFB\n/ Supply and Sto rage of IT Systems\nIBRD / 93850\nPost Request for Bids\nN 120,000.00 0.00\n"
                "Pending Impl ementation\n2027-07-01 2027-07-12 2027-09-13 2028-01-10 2028-03-01 2028-12-04\n"
                "JO-NAF-2-GO-RFQ / Su pply of chairs\nTF / D0786 Post\nN 0.00\nCanceled 2024-01-01\n")
        _pl = list(_wb.parse_plan(_txt))
        check("World Bank plans: purchases, estimate, broken words and stage read correctly; a missing estimate stays empty",
              [x["reference"] for x in _pl] == ["JO-MOIT-IDF-1-GO-RFB", "JO-NAF-2-GO-RFQ"]
              and _pl[0]["estimate_usd"] == 120000 and _pl[1]["estimate_usd"] == ""
              and _wb.mend(_pl[0]["description"], _wb.vocabulary([_txt])) == "Supply and Storage of IT Systems"
              and _wb.stage_of(_pl[0]["status"], _pl[0]["dates"], "2026-12-26") == "not yet advertised"
              and _wb.stage_of(_pl[0]["status"], _pl[0]["dates"], "2027-08-01") == "open or about to open"
              and _wb.stage_of(_pl[1]["status"], _pl[1]["dates"], "2026-12-26") == "cancelled")

        # ---- weekly top 10 (build_brief) ----
        import build_brief as _bb
        _open = {"kind": "tender", "fit": "core", "partner_brand": "Fortinet", "client": True, "days": 7}
        _plan = {"kind": "plan", "fit": "core", "partner_brand": "Fortinet", "client": True, "days": 7}
        _so, _wo = _bb.score(_open)
        _sp, _wp = _bb.score(_plan)
        check("Top 10: an open tender outranks the same purchase still in a plan; every point has a reason",
              _so > _sp and _so == 95 and [c for c, _ in _wo] == ["core", "partner", "client", "open", "closes"]
              and "plan_only" in [c for c, _ in _wp])
        check("Top 10: reasons read in English and Arabic",
              "partner brand: Fortinet" in _bb.reason_text(_wo, "en") and "علامة شريكة: Fortinet" in _bb.reason_text(_wo, "ar"))
        _rows = [{"entity": "A", "score": 90 - i} for i in range(5)] + [{"entity": "B", "score": 50}]
        check("Top 10: at most two rows per buyer in the first places",
              [r["entity"] for r in _bb.spread(_rows, top=3)][:3] == ["A", "A", "B"] and len(_bb.spread(_rows, top=3)) == 6)
    except Exception as e:  # noqa: BLE001
        check("Dashboard checks could not run", False, repr(e)[:160])
    advisory = results[_core_n:]
    del results[_core_n:]

    httpd.shutdown()
    failed = [n for n, ok in results if not ok]
    adv_failed = [n for n, ok in advisory if not ok]
    print(f"\n{'='*50}\n{'ALL ' + str(len(results)) + ' CHECKS PASSED ✅' if not failed else 'FAILED: ' + ', '.join(failed) + ' ❌'}")
    print(f"dashboard checks: {len(advisory) - len(adv_failed)} of {len(advisory)} passed"
          + ("" if not adv_failed else " - NEEDS A LOOK (the monitor still runs): " + "; ".join(adv_failed)))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
