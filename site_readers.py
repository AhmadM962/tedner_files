"""
Readers for tender lists on Jordanian entity websites.

Used by monitor.py (parser: notices) for daily alerts. The same reading
logic as seneye/harvest_archive.py, which uses it for the 2023+ archive.

  template_items(html, base)  the shared government site template
                              (/AR/Modules/Tenders, /Ar/Modules/ArchivedTenders):
                              title, publish date, closing date, summary, link
  generic_items(html, base)   any other tenders page: table rows, list items and
                              cards that look like a tender notice (a tender word,
                              plus a date, a number or a document)
  feed_items(xml, base)       a WordPress category feed
  read_notices(html, base)    feed if it is one; else template first, generic if the template finds nothing

Each item: {title, published, deadline, summary, url, tender_no, documents}
(published / deadline are datetime or None).
"""
import html as html_mod
import re
from datetime import datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin
from xml.etree import ElementTree

from bs4 import BeautifulSoup

DATE_RX = re.compile(r"\b(\d{1,2})\s?[/\-.]\s?(\d{1,2})\s?[/\-.]\s?(20\d\d)\b"
                     r"|\b(20\d\d)\s?[/\-.]\s?(\d{1,2})\s?[/\-.]\s?(\d{1,2})\b")
NO_RX = re.compile(r"(?:رقم|No\.?)\s*[\(\[]?\s*([\w\-/ ]{0,20}?\d+\s*[/\-]\s*20\d\d|\d{6,12}(?:-\d{2})?)", re.I)
TENDER_RX = re.compile(r"عطاء|عطاءات|مناقص|دعوة|توريد|شراء|طلب عروض|استدراج|tender|bid|rfp|rfq|supply|procure", re.I)
DOC_RX = re.compile(r"\.pdf|\.docx?|\.xlsx?|\.zip|EB_Tenders|Root_Storage|download|تحميل", re.I)
PUB_ID = re.compile(r"lv\w*Tenders?_ctrl\d+_\w*PublishDate$", re.I)


def parse_date(txt):
    m = DATE_RX.search(txt or "")
    if not m:
        return None
    try:
        if m.group(3):
            return datetime(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        return datetime(int(m.group(4)), int(m.group(5)), int(m.group(6)))
    except ValueError:
        return None


def norm(s):
    s = (s or "").lower()
    s = re.sub("[ً-ْـ]", "", s)
    for a, b in (("أ", "ا"), ("إ", "ا"), ("آ", "ا"), ("ى", "ي"), ("ة", "ه")):
        s = s.replace(a, b)
    return " ".join(re.sub(r"[^\w\s]", " ", s).split())


def template_items(html, base):
    soup = BeautifulSoup(html, "lxml")
    out = []
    for p in soup.find_all(id=PUB_ID):
        pre = re.match(r"(.*_ctrl\d+_)", p["id"]).group(1)

        def g(suffix):
            e = soup.find(id=re.compile(re.escape(pre) + suffix, re.I))
            return e.get_text(" ", strip=True) if e else ""

        a = p.find_parent("a", href=True)
        block = a or p.find_parent(class_=re.compile("media|news|card|item", re.I)) or p.parent.parent
        title = g(r"lblTitle$")
        if not title:
            h = block.find(["h5", "h4", "h3", "h2"])
            title = h.get_text(" ", strip=True) if h else ""
        if not title:
            link = block.find("a", href=True) if block.name != "a" else block
            title = link.get_text(" ", strip=True)[:200] if link else ""
        if not a:
            a = block.find("a", href=True)
        summary = " ".join(g(r"lblBrif$").split())
        no = NO_RX.search(title + " " + summary)
        out.append({"title": " ".join(title.split()), "published": parse_date(p.get_text(" ", strip=True)),
                    "deadline": parse_date(g(r"\w*Expire\w*Date$")), "summary": summary,
                    "url": urljoin(base, a["href"]) if a else base,
                    "tender_no": no.group(1).strip() if no else "", "documents": ""})
    return out


def generic_items(html, base):
    soup = BeautifulSoup(html, "lxml")
    for t in soup(["script", "style", "nav", "header", "footer"]):  # not <form>: ASP.NET wraps the page in one
        t.decompose()
    blocks = soup.find_all("tr") + soup.find_all("li") + soup.find_all("article") + soup.find_all(
        "div", class_=re.compile(r"views-row|card|item|news|tender|post|entry|media|row", re.I))
    tender_tables = set()
    for tb in soup.find_all("table"):
        head = " ".join(" ".join(x.get_text(" ").split()) for x in tb.find_all("th")[:12]) + " " + \
            " ".join(" ".join(tr.get_text(" ").split())[:300] for tr in tb.find_all("tr")[:3])
        if re.search(r"عطاء|العطاء|مناقص|tender|bid", head, re.I):
            tender_tables.add(id(tb))
    out, seen = [], set()
    for b in blocks:
        txt = " ".join(b.get_text(" ").split())
        in_tt = (b.name == "tr" and id(b.find_parent("table")) in tender_tables and not b.find("th")
                 and not b.find("table") and DATE_RX.search(txt) is not None)
        if not (12 <= len(txt) <= 900) or not (in_tt or TENDER_RX.search(txt)):
            continue
        if b.find(["tr", "li", "article"]) and b.name != "tr":
            continue  # keep the innermost block
        links = [a for a in b.find_all("a", href=True) if not a["href"].startswith(("javascript", "#", "mailto"))]
        title_a = max(links, key=lambda a: len(a.get_text(strip=True)), default=None)
        title = " ".join(title_a.get_text(" ").split()) if title_a and len(title_a.get_text(strip=True)) > 12 else ""
        if not title:
            cells = [" ".join(c.get_text(" ").split()) for c in b.find_all(["td", "th", "h2", "h3", "h4", "h5", "p"])]
            cells = [c for c in cells if not DATE_RX.fullmatch(c.strip()) and not re.fullmatch(r"[\d\s.,/-]*", c)]
            title = max(cells, key=len, default=txt) if cells else txt
        title = title[:300]
        dates = [d for d in (parse_date(m.group(0)) for m in DATE_RX.finditer(txt)) if d]
        if not in_tt and not TENDER_RX.search(title + " " + txt[:300]):
            continue
        k = norm(title)[:120]
        if k in seen or len(k) < 10:
            continue
        no = NO_RX.search(txt)
        docs = [urljoin(base, a["href"]) for a in links if DOC_RX.search(a["href"] + a.get_text())]
        if not dates and not no and not docs:
            continue  # headers, menus and captions: a real notice has a date, a number or a document
        seen.add(k)
        out.append({"title": title, "tender_no": no.group(1).strip() if no else "",
                    "published": min(dates) if dates else None, "deadline": max(dates) if len(dates) > 1 else None,
                    "summary": txt[:400] if txt != title else "",
                    "url": urljoin(base, title_a["href"]) if title_a else base, "documents": " | ".join(docs[:5])})
    return out


def feed_items(xml, base):
    """A WordPress category feed (RSS): title, publish date, text and link of each post. For sites whose own
    tender page shows cards this module cannot read (Aqaba Water, Tafila Technical University)."""
    out = []
    for it in ElementTree.fromstring(xml.strip().encode("utf-8")).iter("item"):
        def g(tag):
            return html_mod.unescape(it.findtext(tag) or "").strip()

        title = " ".join(g("title").split())
        if not title:
            continue
        body = g("{http://purl.org/rss/1.0/modules/content/}encoded") or g("description")
        text = " ".join(BeautifulSoup(body, "lxml").get_text(" ").split()) if body else ""
        try:
            pub = parsedate_to_datetime(g("pubDate")).replace(tzinfo=None)
        except (TypeError, ValueError):
            pub = None
        no = NO_RX.search(title + " " + text)
        out.append({"title": title[:300], "published": pub, "deadline": None, "summary": text[:400],
                    "url": g("link") or base, "tender_no": no.group(1).strip() if no else "", "documents": ""})
    return out


def read_notices(html, base):
    if html.lstrip()[:200].lower().startswith(("<?xml", "<rss")):
        return feed_items(html, base)
    return template_items(html, base) or generic_items(html, base)
