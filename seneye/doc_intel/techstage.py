"""Two-envelope tenders: who opened technically and who reached the price stage. -> tech_stage.csv (one row per bidder)"""
import pandas as pd,re,sys
from pathlib import Path
from bs4 import BeautifulSoup
R=Path.home()/"mnt/C:--tender-monitor/seneye"
t=pd.read_csv("tender-monitor/seneye/intel/tenders.csv",dtype=str,encoding="utf-8-sig").fillna("").set_index("tender_no")
b=pd.read_csv(R/"data/bids.csv",dtype=str,encoding="utf-8-sig").fillna(""); fin=b.groupby("tender_no").bidder_no.agg(set).to_dict()
a=pd.read_csv(R/"data/awards.csv",dtype=str,encoding="utf-8-sig").fillna(""); win=a.groupby("tender_no").winner_no.agg(set).to_dict()
rows=[]
for d in sorted((R/"raw").iterdir()):
    p=d/"tab_open.html"
    if not p.exists(): continue
    raw=p.read_text(encoding="utf-8",errors="replace")
    if "العروض الفنية" not in raw: continue
    tx=re.sub(r"\s+"," ",BeautifulSoup(raw,"lxml").get_text(" "))
    i=tx.find("نتائج فتح العروض الفنية"); j=tx.find("نتائج فتح العروض المالية"); 
    if i<0: continue
    seg=tx[i:j if j>i else None]
    for no,name,sub in re.findall(r"\[(\d{9})\]\s*(.+?)\s+(20\d\d-\d\d-\d\d) \d\d:\d\d",seg):
        rows.append(dict(tender_no=d.name,bidder_no=no,bidder=name,submitted=sub,price_opened="yes" if no in fin.get(d.name,set()) else "no",price_stage_published="yes" if (j>i and fin.get(d.name)) else "no",won="yes" if no in win.get(d.name,set()) else ""))
x=pd.DataFrame(rows).drop_duplicates(["tender_no","bidder_no"]); x["fit"]=x.tender_no.map(t.fit).fillna(""); x["entity"]=x.tender_no.map(t.entity); x["title"]=x.tender_no.map(t.title); x["area"]=x.tender_no.map(t.area)
x.to_csv("tech_stage.csv",index=False,encoding="utf-8-sig")
s=x[x.fit.isin(["core","adjacent"])]; print("two-envelope tenders",x.tender_no.nunique(),"in scope",s.tender_no.nunique(),"| price stage published",s[s.price_stage_published=="yes"].tender_no.nunique())
p=s[s.price_stage_published=="yes"]; print("bidders",len(p),"dropped before price",(p.price_opened=="no").sum(),"| tenders with a drop",p[p.price_opened=="no"].tender_no.nunique())
g=p.groupby("tender_no").agg(tech=("bidder_no","nunique"),fin=("price_opened",lambda v:(v=="yes").sum())); print("looked single, had more technically",((g.fin==1)&(g.tech>1)).sum()); 
new=s[s.price_stage_published=="no"]; print("only technical opening published (new bidder info)",new.tender_no.nunique(),"tenders",len(new),"bidders")
me=s[s.bidder_no=="200123160"]; print("Seniors IT rows",me[["tender_no","title","price_opened","price_stage_published","won"]].to_string()); known=set(b[b.bidder_no=="200123160"].tender_no); print("new Seniors IT bids:",set(me.tender_no)-known)
q=p.groupby("bidder").agg(n=("tender_no","nunique"),dropped=("price_opened",lambda v:(v=="no").sum())).query("n>=5").sort_values("n",ascending=False); print(q.to_string())
# corrected counts
allb={n:set(v) for n,v in fin.items()}
for r in x.itertuples(): allb.setdefault(r.tender_no,set()).add(r.bidder_no)
ins=t[t.fit.isin(["core","adjacent"])]; c=pd.Series({n:len(allb[n]-{""}) for n in ins.index if n in allb}); print("in scope with bids",len(c),"single",(c==1).sum(),round((c==1).mean(),3)); c.to_csv("true_bidders.csv")
rp=pd.read_csv("repeat_contracts.csv",dtype=str,encoding="utf-8-sig"); v=rp.new_tender.map(c); print("repeats single bidder corrected",(v==1).sum(),"of",len(v))
