"""Price behaviour from opened bids and awards. In-scope tenders only. Every rate carries its n."""
import pandas as pd,numpy as np,re,json
from pathlib import Path
from difflib import SequenceMatcher
from entity_names import build
R=Path.home()/"mnt/C:--tender-monitor/seneye"
rd=lambda p:pd.read_csv(R/p,dtype=str,encoding="utf-8-sig").fillna("")
b,a,t=rd("data/bids.csv"),rd("data/awards.csv"),rd("intel/tenders.csv"); f=build(t); T=t.set_index("tender_no")
b["v"]=pd.to_numeric(b.offered_total,errors="coerce"); a["tot"]=pd.to_numeric(a.awarded_total,errors="coerce")
b=b[b.tender_no.map(T.fit).isin(["core","adjacent"])]
rows=[]
for no,g in b.groupby("tender_no"):
    x=a[a.tender_no==no]; g=g[g.v>0].sort_values("v").drop_duplicates("bidder_no"); 
    if not len(g): continue
    w=set(x.winner_no)-{""}; r=dict(tender_no=no,area=T.area[no],fit=T.fit[no],year=T.year[no],n=len(g),low=g.v.iloc[0],second=g.v.iloc[1] if len(g)>1 else np.nan,med=g.v.median(),winners=len(w),award=x.tot.sum() if len(x) else np.nan)
    if len(w)==1:
        wn=next(iter(w)); k=g[g.bidder_no==wn]
        if len(k): r.update(win_bid=k.v.iloc[0],win_rank=int((g.v<k.v.iloc[0]).sum()+1),winner=k.bidder.iloc[0])
    rows.append(r)
d=pd.DataFrame(rows); d.to_csv("price_tenders.csv",index=False,encoding="utf-8-sig")
print("tenders with bids",len(d),"| single bidder",(d.n==1).sum(),"| awarded to one company",(d.winners==1).sum(),"| to several",(d.winners>1).sum())
# implausible: totals that are clearly unit prices (award far from the bid)
s=d[(d.winners==1)&(d.n>=2)&d.win_bid.notna()&(d.award>0)].copy(); s["ok"]=(s.award/s.win_bid).between(.9,1.1)
print("contested, one winner:",len(s),"award within 10% of winner's total:",s.ok.sum()); c=s[s.ok&(s.low>s.med*.02)].copy(); print("usable",len(c))
print("winner was cheapest:",(c.win_rank==1).sum(),"of",len(c),round((c.win_rank==1).mean(),3),"| 2nd",(c.win_rank==2).sum(),"| 3rd+",(c.win_rank>=3).sum())
c["prem"]=c.win_bid/c.low-1; print("premium when not cheapest: median",c[c.win_rank>1].prem.median().round(3),"IQR",c[c.win_rank>1].prem.quantile([.25,.75]).round(3).tolist())
c["gap2"]=c.second/c.low-1
def summ(g): return pd.Series(dict(n=len(g),cheapest_won=round((g.win_rank==1).mean(),2),gap_to_second_median=round(g.gap2.median(),3),p25=round(g.gap2.quantile(.25),3),p75=round(g.gap2.quantile(.75),3)))
print(c.groupby("fit").apply(summ)); print(c.groupby("area").apply(summ).sort_values("n",ascending=False)); c["nb"]=c.n.clip(upper=5); print(c.groupby("nb").apply(summ)); print(c.groupby("year").apply(summ))
c.to_csv("price_contested.csv",index=False,encoding="utf-8-sig")
# successive contracts
N=lambda s:re.sub(r"\d{4}|عطاء|شراء|لعام|\W+"," ",s).split()
aw=t[(t.fit.isin(["core","adjacent"]))&(t.awarded_value!="")].copy(); aw["val"]=pd.to_numeric(aw.awarded_value); aw["ent"]=[f(x,y)[1] for x,y in zip(aw.entity_code,aw.entity)]; aw["w"]=[set(N(x)) for x in aw.title]
P=[]
for e,g in aw.sort_values("award_date").groupby("ent"):
    L=list(g.itertuples())
    for i,q in enumerate(L):
        best=None
        for p in L[:i]:
            if p.award_date>=q.award_date or not p.w or not q.w: continue
            dd=(pd.Timestamp(q.award_date)-pd.Timestamp(p.award_date)).days
            if dd<200: continue
            br=set((p.partner_brands+" | "+p.other_brands).split(" | "))&set((q.partner_brands+" | "+q.other_brands).split(" | "))-{""}
            o=len(p.w&q.w)/min(len(p.w),len(q.w)); 
            if o>=.75 or (br and o>=.5):
                if best is None or (o,p.award_date)>(best[0],best[1].award_date): best=(o,p,dd,br)
        if best: P.append(dict(entity=e,new=q.tender_no,old=best[1].tender_no,new_title=q.title[:90],old_title=best[1].title[:90],old_val=best[1].val,new_val=q.val,ratio=q.val/best[1].val,days=best[2],overlap=round(best[0],2),old_winner=best[1].winners,new_winner=q.winners,brands="|".join(best[3])))
P=pd.DataFrame(P); P.to_csv("successive.csv",index=False,encoding="utf-8-sig"); print("pairs",len(P)); 
for r in P.itertuples(): print(r.new,r.old,r.entity[:16],"|",r.new_title[:55],"|",r.old_title[:55],"|",round(r.old_val),"->",round(r.new_val),round(r.ratio,2),r.days,"SAME" if r.old_winner==r.new_winner else "CHANGED")
