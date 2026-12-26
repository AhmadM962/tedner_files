import pandas as pd,numpy as np
from pathlib import Path
from entity_names import build
R=Path.home()/"mnt/C:--tender-monitor/seneye"
rd=lambda p:pd.read_csv(R/p,dtype=str,encoding="utf-8-sig").fillna("")
p=rd("intel/pipeline.csv"); p["rq"]=pd.to_datetime(p.request_date,format="mixed",dayfirst=True,errors="coerce"); p["tp"]=pd.to_datetime(p.tender_published,errors="coerce")
print(p.status.value_counts().to_dict()); print(p.groupby("fiscal_year").agg(n=("item","size"),dated=("rq","count"),matched=("tender_no",lambda s:(s!="").sum())))
m=p[(p.tender_no!="")&p.rq.notna()&p.tp.notna()].copy(); m["slip"]=(m.tp-m.rq).dt.days; print("matched with both dates",len(m),m.slip.describe().round().to_dict())
print(m.sort_values("match_score",ascending=False)[["entity","item","request_date","tender_published","slip","match_score"]].to_string(max_colwidth=50))
m.to_csv("plan_slippage.csv",index=False,encoding="utf-8-sig")
# whole-plan measure: all items (IT or not) - did not run
f=rd("intel/pipeline.csv"); 
B=rd("budget/2027/it_budget.csv"); t=rd("intel/tenders.csv"); fn=build(t)
t["v"]=pd.to_numeric(t.awarded_value,errors="coerce").fillna(0); t["code"]=[fn(a,b)[0] for a,b in zip(t.entity_code,t.entity)]
it=t[t.fit!="non_it"]
num=lambda c:pd.to_numeric(B[c],errors="coerce").fillna(0)
rows=[]
for i,r in B.iterrows():
    if not r.entity_code: 
        rows.append(dict(entity=r.entity,code="",b25=num("it_2025_actual")[i],b26=num("it_2026_reest")[i],b27=num("it_2027")[i])); continue
    g=it[it.code==r.entity_code]; s=g[g.fit.isin(["core","adjacent"])]
    rows.append(dict(entity=r.entity_name_joneps or r.entity,code=r.entity_code,b25=num("it_2025_actual")[i],b26=num("it_2026_reest")[i],b27=num("it_2027")[i],it_pub_2025=(g.year=="2025").sum(),it_pub_2026=(g.year=="2026").sum(),scope_pub_2526=s.year.isin(["2025","2026"]).sum(),awarded_25=g[g.award_date.str[:4]=="2025"].v.sum(),awarded_26=g[g.award_date.str[:4]=="2026"].v.sum()))
d=pd.DataFrame(rows).fillna(0); d["b2526"]=d.b25+d.b26; d["aw2526"]=d.awarded_25+d.awarded_26; d["share"]=(d.aw2526/d.b2526.replace(0,np.nan)).round(3)
d.to_csv("budget_vs_tenders.csv",index=False,encoding="utf-8-sig")
print("no JONEPS code",(d.code=="").sum(),"their 2027 IT",d[d.code==""].b27.sum()); q=d[d.b26+d.b27>0].sort_values("b27",ascending=False); print(q.head(45)[["entity","b25","b26","b27","it_pub_2025","it_pub_2026","scope_pub_2526","aw2526","share"]].to_string(max_colwidth=42))
print("codes shared by several chapters",d[d.code!=""].code.duplicated().sum()); z=d.drop_duplicates("code") if False else d
print("sum 25-26 budget",d.b2526.sum(),"awards",it[it.award_date.str[:4].isin(["2025","2026"])].v.sum())
