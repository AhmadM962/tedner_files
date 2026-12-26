"""Repeat contracts, paired by hand from the full list of awarded maintenance/renewal tenders (same entity, same product or service).
note: 'scope' = the new tender visibly changed scope or term, kept for incumbency but left out of the price test."""
import pandas as pd,re
from pathlib import Path
from entity_names import build
R=Path.home()/"mnt/C:--tender-monitor/seneye"
t=pd.read_csv(R/"intel/tenders.csv",dtype=str,encoding="utf-8-sig").fillna(""); f=build(t); T=t.set_index("tender_no")
a=pd.read_csv(R/"data/awards.csv",dtype=str,encoding="utf-8-sig").fillna(""); W=a.groupby("tender_no").winner_no.agg(lambda s:frozenset(x for x in s if x))
P=[("2024003192-00","2025003837-01","Adobe licences","scope"),("2025003837-01","2026003457-01","Adobe licences","scope"),("2025000475-03","2026001399-01","Trend Micro endpoint",""),("2022000348-01","2025003252-01","Citrix ADC maintenance","scope"),
("2023000027-06","2025000525-02","Central servers maintenance",""),("2024002383-02","2025003283-02","Central network maintenance",""),("2023001086-01","2026004460-01","Oracle database maintenance",""),("2024002254-01","2025001369-01","FortiGate firewalls","scope"),
("2024002607-01","2025001959-05","VMware licences and support",""),("2023000411-00","2024000829-01","Fortinet UTM licences and support",""),("1202000067-01","2024000985-01","Oracle licences and support",""),("2024000985-01","2025002805-02","Oracle licences and support",""),
("2022000308-02","2023001079-02","Server maintenance",""),("2022000243-00","2024001488-00","Crowd-sourcing licence",""),("2023001146-02","2026003112-01","School network firewalls","scope"),("2024003592-03","2025004038-01","Splunk Enterprise",""),
("2023000732-00","2024001765-02","Cisco network and IPT support",""),("2024001765-02","2025002623-02","Cisco network and IPT support",""),("2025000153-01","2025003846-01","Forcepoint DLP",""),("2025001411-00","2026001518-00","Nutanix support",""),
("2024001633-00","2026001605-00","Sophos e-services firewall","scope"),("2024001179-01","2025001062-02","Tableau licences",""),("2025001585-01","2026001279-01","Oracle databases and applications",""),("2024001802-01","2026001445-02","Veeam licences",""),
("2024002897-02","2026002723-02","Juniper switches maintenance",""),("2023001643-02","2024002895-02","UPS maintenance",""),("2024002705-01","2025003585-02","Oracle support",""),("2022000261-03","2023000688-02","Oracle licences",""),("2024000900-05","2026002303-01","Cabling points on request","")]
rows=[]
for o,n,what,note in P:
    x,y=T.loc[o],T.loc[n]; wo,wn=W.get(o,frozenset()),W.get(n,frozenset())
    rows.append(dict(entity=f(y.entity_code,y.entity)[1],contract=what,old_tender=o,new_tender=n,old_award=x.award_date[:10],new_award=y.award_date[:10],old_value=float(x.awarded_value),new_value=float(y.awarded_value),ratio=round(float(y.awarded_value)/float(x.awarded_value),3),old_winner=x.winners,new_winner=y.winners,same_winner="yes" if wo&wn else "no",new_bidders=y.bidders,note=note))
d=pd.DataFrame(rows); d.to_csv("repeat_contracts.csv",index=False,encoding="utf-8-sig")
print(d[["entity","contract","old_value","new_value","ratio","same_winner","new_bidders","note"]].to_string(max_colwidth=36))
nb=pd.to_numeric(d.new_bidders,errors="coerce"); print("pairs",len(d),"same winner",(d.same_winner=="yes").sum(),"| single bidder at repeat",(nb==1).sum(),"of",nb.notna().sum())
c=d[d.note==""]; r=c.ratio; e=(1-1/r).abs(); print("price test n",len(c),"median ratio",r.median(),"within 10%",((r-1).abs()<=.1).sum(),"within 25%",((r-1).abs()<=.25).sum(),"within 50%",((r-1).abs()<=.5).sum(),"range",r.min(),r.max())
allr=t[t.fit.isin(["core","adjacent"])&(t.bidders!="")]; b=pd.to_numeric(allr.bidders); print("all in-scope opened",len(allr),"single",(b==1).sum(),round((b==1).mean(),3))
print(d[d.same_winner=="no"][["contract","old_winner","new_winner"]].to_string())
