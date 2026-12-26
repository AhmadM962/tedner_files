"""What buyers demand, per in-scope tender, with the source line: contract term, bonds, validity, delivery, penalties,
partner/authorisation, experience, certificates, staff, technical weighting."""
import json,re,csv
from pathlib import Path
import pandas as pd
exec(open("docfacts.py",encoding="utf-8").read().split("# ------------------------------------------------------------------ models")[0])
t=pd.read_csv(R/"intel/tenders.csv",dtype=str,encoding="utf-8-sig").fillna("").set_index("tender_no")
P=r"[\(\)]*\s*(\d{1,2}(?:\.\d)?)\s*[\(\)]*\s*[%٪]|[%٪]\s*[\(\)]*\s*(\d{1,2}(?:\.\d)?)"
RX={
"bid_bond_pct":r"(?:كفال[هة]\s*(?:ال)?دخول|تامين\s*(?:ال)?دخول|bid\s*(?:bond|security)|كفاله\s*(?:ال)?مناقصه).{0,140}?(?:"+P+")",
"performance_bond_pct":r"(?:حسن\s*(?:ال)?تنفيذ|حسن\s*(?:ال)?اداء|performance\s*(?:bond|guarantee|security)).{0,140}?(?:"+P+")",
"maintenance_bond_pct":r"(?:كفال[هة]\s*(?:ال)?صيانه|سوء\s*(?:ال)?مصنعيه|عيوب\s*(?:ال)?تصنيع|maintenance\s*(?:bond|guarantee)).{0,140}?(?:"+P+")",
"price_validity_days":r"(?:(?:العرض|العروض|الاسعار|سعره)\s*(?:ملزم|ساري|سار|صالح|نافذ).{0,80}?|(?:مده|فتره)\s*(?:سريان|صلاحيه)\s*(?:العرض|العروض|الاسعار).{0,60}?|(?:valid|validity).{0,60}?)(\d{2,3})\s*[\)\(]*\s*(?:يوم|day)",
"delivery_days":r"(?:مده\s*(?:ال)?(?:توريد|تنفيذ|تسليم)|(?:خلال|فتره)\s*(?:التوريد|التسليم)|deliver\w*\s*(?:period|time|within)).{0,80}?(\d{1,3})\s*[\)\(]*\s*(يوم|اسبوع|شهر|day|week|month)",
"tech_weight":r"(?:(?:العرض|التقييم|الوزن|العلامه)\s*(?:ال)?(?:فني|الفنيه|الفني)|technical\s*(?:score|weight|evaluation|proposal)).{0,60}?(?:"+P+")",
}
FLAG={
"manufacturer_authorisation":r"manufactur\w*\s*(?:'s)?\s*authori[sz]ation|\bMAF\b|authori[sz]ation\s*letter|(?:كتاب|تفويض|شهاده|رساله)[^\n]{0,30}(?:الشركه\s*(?:الصانعه|المصنعه|الام)|المصنع|الصانع|vendor)|مفوض[^\n]{0,30}(?:الصانع|المصنع)|وكيل\s*معتمد|موزع\s*معتمد|موزعا?\s*معتمد|وكيلا?\s*معتمد",
"partner_level":r"\b(?:gold|platinum|premier|silver|titanium|diamond|expert|elite|advanced|authori[sz]ed|certified)\s*(?:level\s*)?(?:partner|reseller)|partner(?:ship)?\s*level|شريك\s*(?:معتمد|ذهبي|بلاتيني|استراتيجي)|شراكه[^\n]{0,20}(?:ذهبي|بلاتيني|معتمد)",
"similar_projects":r"(?:مشاريع|اعمال|عقود|خبرات)\s*(?:سابقه\s*)?(?:مشابهه|مماثله)|similar\s*(?:projects?|works?|contracts?|experience|assignments?)|reference\s*(?:list|projects|sites?|customers?)|خبره\s*(?:سابقه|عمليه)",
"certified_engineers":r"certified\s*(?:engineer|professional|expert|staff|personnel)|\b(?:CCIE|CCNP|CCNA|NSE\s?[4-8]|PCNSE|CISSP|CISM|CEH|OSCP|PMP|VCP|MCSE|RHCE|OCP)\b|مهندس(?:ين)?\s*(?:معتمد|مؤهل|حاصل)|شهادات?\s*(?:فنيه|مهنيه|معتمده)[^\n]{0,30}(?:مهندس|كوادر|فريق|موظف)",
"iso_27001":r"iso\s*(?:/\s*iec)?\s*-?\s*27001",
"iso_9001":r"iso\s*-?\s*9001",
"ncsc_licence":r"(?:مرخص|ترخيص|رخصه|معتمد|اعتماد)[^\n]{0,60}(?:المركز\s*الوطني\s*للامن\s*السيبراني)|(?:المركز\s*الوطني\s*للامن\s*السيبراني)[^\n]{0,60}(?:مرخص|ترخيص|رخصه)|licen[sc]ed\s*by[^\n]{0,30}(?:ncsc|national\s*cyber)",
"support_24x7":r"24\s*[x×*/\\]\s*7|7\s*[x×*/\\]\s*24|على\s*مدار\s*الساعه",
"local_presence":r"(?:مكتب|فرع|مركز\s*(?:صيانه|خدمه))[^\n]{0,30}(?:في\s*(?:المملكه|الاردن|عمان))|local\s*(?:office|presence|support|partner)",
"local_partner_foreign":r"joint\s*venture|ائتلاف|consortium",
"training":r"\btraining\b|تدريب",
"saudization":r"$^",
}
RX={k:re.compile(v,re.I|re.S) for k,v in RX.items()}; FLAG={k:re.compile(v,re.I) for k,v in FLAG.items()}
YEARS=re.compile(r"(?:خبره|experience)[^\n]{0,60}?(\d{1,2})\s*[\)\(]*\s*(?:سنوات|سنه|عام|years?)|(\d{1,2})\s*\+?\s*(?:years?|سنوات)\s*(?:of\s*)?(?:relevant\s*|minimum\s*)?(?:experience|خبره)|(?:لا\s*تقل\s*عن|at\s*least|minimum(?:\s*of)?)\s*[\(\)]*\s*(\d{1,2})\s*[\(\)]*\s*(?:سنوات|years)[^\n]{0,40}(?:خبره|experience|مجال|field)",re.I)
rows=[];req=[]
for f in sorted(C.glob("*.jsonl")):
    no=f.stem
    if no not in t.index or t.fit[no] not in ("core","adjacent"): continue
    x=t.loc[no]; base={"tender_no":no,"entity":x.entity,"title":x.title,"fit":x.fit,"area":x.area,"published":x.published[:10]}
    pages=[json.loads(l) for l in open(f,encoding="utf-8") if l.strip()]; chars=sum(len(p["text"]) for p in pages); base["chars"]=chars
    got={}
    for p in pages:
        s=norm(fix(p["text"]))
        for k,rx in RX.items():
            if k in got: continue
            m=rx.search(s)
            if m:
                val=next((g for g in m.groups() if g),""); unit=m.groups()[-1] if k=="delivery_days" else ""
                got[k]=val+(" "+unit if unit and unit!=val else ""); req.append(dict(base,fact=k,value=got[k],doc=p["doc"],page=p["page"],quote=re.sub(r"\s+"," ",s[max(0,m.start()-20):m.end()+40])[:260]))
        for k,rx in FLAG.items():
            if k in got: continue
            m=rx.search(s)
            if m: got[k]="yes"; req.append(dict(base,fact=k,value="yes",doc=p["doc"],page=p["page"],quote=re.sub(r"\s+"," ",s[max(0,m.start()-80):m.end()+120])))
        if "years_experience" not in got:
            m=YEARS.search(s)
            if m: got["years_experience"]=next(g for g in m.groups() if g); req.append(dict(base,fact="years_experience",value=got["years_experience"],doc=p["doc"],page=p["page"],quote=re.sub(r"\s+"," ",s[max(0,m.start()-60):m.end()+60])))
    rows.append(dict(base,**got))
pd.DataFrame(req).to_csv("facts_requirements.csv",index=False,encoding="utf-8-sig"); d=pd.DataFrame(rows).fillna(""); d.to_csv("requirements_wide.csv",index=False,encoding="utf-8-sig")
print(len(d)); print({k:int((d[k]!="").sum()) for k in d.columns if k not in base})
