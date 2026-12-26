# Text of every tender document already held -> corpus/<tender>.jsonl (doc, page, text). Read-only on the live folder.
import json,subprocess,re,sys,zipfile,unicodedata
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
RAW=Path.home()/"mnt/C:--tender-monitor/seneye/raw"; OUT=Path.home()/"work/oi/corpus"; OUT.mkdir(exist_ok=True)
def clean(t):
    t=unicodedata.normalize("NFKC",t); t=re.sub(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069\u0640]","",t)
    return re.sub(r"[ \t]+"," ",re.sub(r"\n\s*\n+","\n",t)).strip()
def doc(p):
    n=p.name; low=n.lower()
    ocr=p.parent.parent/"ocr"/(n+".txt")
    if ocr.exists():
        t=ocr.read_text(encoding="utf-8",errors="replace"); return [clean(x) for x in (t.split("\f") if "\f" in t else [t])],"ocr"
    head=open(p,"rb").read(8)
    if head.startswith(b"%PDF"):
        try: t=subprocess.run(["pdftotext","-layout",str(p),"-"],capture_output=True,timeout=120).stdout.decode("utf-8","replace")
        except Exception as e: return [],"error"
        pg=[clean(x) for x in t.split("\f")]; return pg,("pdf" if sum(map(len,pg))>200 else "scanned")
    if head.startswith(b"PK"):
        try:
            z=zipfile.ZipFile(p); names=z.namelist()
            if "word/document.xml" in names:
                x=z.read("word/document.xml").decode("utf-8","replace"); x=re.sub(r"</w:p>|</w:tr>","\n",x); x=re.sub(r"</w:tc>"," | ",x); return [clean(re.sub(r"<[^>]+>","",x))],"docx"
            if any(k.startswith("xl/") for k in names):
                x=z.read("xl/sharedStrings.xml").decode("utf-8","replace") if "xl/sharedStrings.xml" in names else ""; return [clean(re.sub(r"<[^>]+>"," ",x.replace("</si>","\n")))],"xlsx"
        except Exception: return [],"error"
        return [],"zip"
    if head.startswith(b"\xd0\xcf\x11\xe0"): return [],"old-office"
    return [],"other"
def one(d):
    o=OUT/(d.name+".jsonl")
    if o.exists(): return None
    rows=[]; st=[]
    for p in sorted((d/"docs").glob("*")) if (d/"docs").exists() else []:
        try: pg,k=doc(p)
        except Exception as e: pg,k=[],"error"
        st.append((p.name,k,sum(map(len,pg))))
        rows+= [{"doc":p.name,"kind":k,"page":i+1,"text":t} for i,t in enumerate(pg) if t]
    tmp=o.with_suffix(".tmp"); tmp.write_text("\n".join(json.dumps(r,ensure_ascii=False) for r in rows),encoding="utf-8"); tmp.rename(o)
    return st
import time; T=time.time()
ds=sorted(x for x in RAW.iterdir() if x.is_dir()); todo=[d for d in ds if not (OUT/(d.name+".jsonl")).exists()]
with ThreadPoolExecutor(4) as ex:
    futs=[]
    for i in range(0,len(todo),40):
        if time.time()-T>150: break
        list(ex.map(one,todo[i:i+40]))
print("done",len(list(OUT.glob("*.jsonl"))),"of",len(ds))
