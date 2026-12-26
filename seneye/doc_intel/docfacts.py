"""Facts from tender documents, each with the line it came from. Offline.
-> facts_models.csv (vendor, model/version, qty if on the line), facts_terms.csv, facts_requirements.csv"""
import json,re,csv,collections,sys
from pathlib import Path
import pandas as pd
C=Path("corpus"); R=Path.home()/"mnt/C:--tender-monitor/seneye"
AR=str.maketrans("٠١٢٣٤٥٦٧٨٩","0123456789")
def fix(s):
    s=s.translate(AR)
    s=re.sub(r"(?<!\w)اال","الا",s); s=re.sub(r"األ","الأ",s); s=re.sub(r"اإل","الإ",s); s=re.sub(r"اآل","الآ",s)
    s=re.sub(r"(?<!\w)لأل","للأ",s); s=re.sub(r"(?<!\w)لإل","للإ",s); s=re.sub(r"(?<!\w)([وفب])اال",r"\1الا",s)
    return s
def norm(s):
    s=re.sub("[\u064b-\u0652]","",s.lower())
    for a,b in (("أ","ا"),("إ","ا"),("آ","ا"),("ى","ي"),("ة","ه")): s=s.replace(a,b)
    return s
# ------------------------------------------------------------------ models: (vendor, family, regex, canonical)
M=[
("Palo Alto","firewall",r"\bPA[- ]?(\d{3,4})\b(?!\s*(?:kw|v\b))",lambda m:"PA-"+m[1]),
("Palo Alto","firewall OS",r"\bPAN-?OS\s*v?(\d{1,2}\.\d)",lambda m:"PAN-OS "+m[1]),
("Palo Alto","management",r"\bPanorama\b",lambda m:"Panorama"),
("Palo Alto","XDR",r"\bCortex\s*(XDR|XSOAR|XSIAM)\b",lambda m:"Cortex "+m[1].upper()),
("Fortinet","firewall",r"\b(?:Forti\s?Gate|FG|FGT)[- ]?(\d{2,4}[A-G])\b",lambda m:"FortiGate "+m[1].upper()),
("Fortinet","other",r"\bForti\s?(Analyzer|Manager|Mail|Web|Client|EDR|SIEM|Sandbox|Switch|AP|ADC|NAC|Authenticator|Token)\b",lambda m:"Forti"+{"ap":"AP","edr":"EDR","siem":"SIEM","adc":"ADC","nac":"NAC"}.get(m[1].lower(),m[1].capitalize())),
("Fortinet","firewall OS",r"\bFortiOS\s*v?(\d\.\d)",lambda m:"FortiOS "+m[1]),
("Sophos","firewall",r"\bXGS?\s?-?(\d{2,4})\b",lambda m:("XGS " if m[0].upper().startswith("XGS") else "XG ")+m[1]),
("F5","ADC",r"\bBIG-?IP\s*(i?\d{4,5}|r\d{4,5}|VE|LTM|ASM)?",lambda m:("BIG-IP "+(m[1] or "").upper()).strip().replace("BIG-IP I","BIG-IP i").replace("BIG-IP R","BIG-IP r")),
("Cisco","switch",r"\b(?:Catalyst|WS-C|C)[- ]?((?:9[2-6]\d{2}|29\d{2}|35\d{2}|36\d{2}|37\d{2}|38\d{2}|45\d{2}|65\d{2}|68\d{2}))(?:[A-Z]{0,3})\b",lambda m:"Catalyst "+m[1]),
("Cisco","data-centre switch",r"\bNexus\s*(\d{4,5})",lambda m:"Nexus "+m[1]),
("Cisco","router",r"\b(?:ISR|ASR)\s*-?\s?(\d{4})",lambda m:m[0][:3].upper()+" "+m[1]),
("Cisco","firewall",r"\b(?:ASA|FPR|Firepower)\s*-?\s?(\d{4})",lambda m:("ASA " if m[0].upper().startswith("ASA") else "Firepower ")+m[1]),
("Cisco","security",r"\bCisco\s+(ISE|Umbrella|AnyConnect|Secure Endpoint|AMP|DNA Center|Prime)\b",lambda m:"Cisco "+m[1]),
("Juniper","switch/firewall",r"\b(EX|QFX|SRX|MX)\s?-?(\d{2,5})\b",lambda m:m[1].upper()+m[2]),
("HPE","server",r"\b(DL|ML|BL)\s?-?(\d{2,3})[a-z]?\s*(?:G|Gen)\s?(\d{1,2})",lambda m:f"ProLiant {m[1].upper()}{m[2]} Gen{m[3]}"),
("HPE","server (no generation)",r"\bProLiant\s+(DL|ML|BL)\s?-?(\d{2,3})\b(?!\s*(?:G|Gen))",lambda m:f"ProLiant {m[1].upper()}{m[2]}"),
("HPE","storage",r"\b(MSA\s?\d{4}|3PAR\s*\d{0,5}|Primera\s*\w?\d{0,3}|Alletra\s*\w{0,5}|Nimble\s*\w{0,5}|StoreOnce\s*\d{0,4}|StoreEver\s*\w{0,6})",lambda m:re.sub(r"\s+"," ",m[1]).strip()),
("Aruba","switch/wireless",r"\bAruba\s*(?:CX\s*)?(\d{3,4}[A-Z]?)\b",lambda m:"Aruba "+m[1].upper()),
("Aruba","NAC",r"\bClear\s?Pass\b",lambda m:"ClearPass"),
("Dell","server",r"\bPowerEdge\s*(R|T|M|C)?\s?(\d{3,4})\b",lambda m:f"PowerEdge {(m[1] or 'R').upper()}{m[2]}"),
("Dell","storage/HCI",r"\b(VxRail|PowerStore|PowerScale|PowerVault|Unity|Data\s?Domain|PowerProtect|EMC\s?VNX\w*|Isilon)\s*([A-Z]{0,2}\d{3,4}[A-Z]{0,2})?",lambda m:(m[1]+" "+(m[2] or "")).strip()),
("IBM","server/storage",r"\b(Power\s?[789]|Power\s?10|Storwize\s*V?\d{0,4}|FlashSystem\s*\d{0,4}|DS\d{4}|TS\d{4}|System\s?x\d{4})\b",lambda m:re.sub(r"\s+"," ",m[1])),
("Lenovo","server",r"\bThinkSystem\s*([A-Z]{2}\d{3})?",lambda m:("ThinkSystem "+(m[1] or "")).strip()),
("Huawei","network",r"\b(CloudEngine\s*S?\d{4}|S[5-7]7\d{2}|CE\s?\d{4}|USG\s?\d{4}|OceanStor\s*\d{0,4})",lambda m:re.sub(r"\s+","",m[1])),
("Oracle","engineered system",r"\bExadata\s*(X\d{1,2}(?:-\d)?M?)?|\bExaCC\b",lambda m:("Exadata "+(m[1] or "")).strip()),
("Oracle","database",r"\bOracle\s*(?:Database|DB)\s*(?:Enterprise|Standard)?\s*(?:Edition)?\s*(\d{2}c|\d{2}ai|\d{2}g)\b",lambda m:"Oracle Database "+m[1].lower()),
("Microsoft","server OS",r"\bWindows\s*Server\s*(20\d\d)(\s*R2)?",lambda m:"Windows Server "+m[1]+(" R2" if m[2] else "")),
("Microsoft","database",r"\b(?:MS\s*)?SQL\s*Server\s*(20\d\d)",lambda m:"SQL Server "+m[1]),
("Microsoft","mail",r"\bExchange\s*(?:Server)?\s*(20\d\d)",lambda m:"Exchange "+m[1]),
("VMware","virtualisation",r"\b(?:vSphere|ESXi?|vCenter)\s*(?:Server|Standard|Enterprise|Foundation|Plus|Ent\.?)*\s*v?\.?\s*([5-9])(?:\.(\d))?(?!\d)",lambda m:"vSphere "+m[1]+("."+m[2] if m[2] else "")),
("VMware","other",r"\bVMware\s*(NSX|vSAN|Horizon|SRM|Site Recovery Manager|Aria|vRealize)\b",lambda m:"VMware "+m[1]),
("Nutanix","HCI",r"\bNutanix\s*(NX-?\d{4}\w*|AOS|AHV|Prism|NCI|NCM)?",lambda m:("Nutanix "+(m[1] or "")).strip()),
("Veeam","backup",r"\bVeeam\s*(?:Backup\s*(?:&|and)\s*Replication|Availability Suite|Data Platform|ONE)?\s*v?(\d{1,2})?\b",lambda m:("Veeam "+("v"+m[1] if m[1] and 7<=int(m[1])<=13 else "")).strip()),
("Commvault","backup",r"\bCommvault\b",lambda m:"Commvault"),
("Red Hat","OS",r"\b(?:RHEL|Red\s?Hat\s*Enterprise\s*Linux)\s*v?(\d{1,2})?",lambda m:("RHEL "+(m[1] or "")).strip()),
("Citrix","ADC/VDI",r"\b(?:Citrix\s*ADC|NetScaler)\s*(MPX|SDX|VPX)?\s*(\d{4,5})?",lambda m:("Citrix ADC "+" ".join(x for x in (m[1],m[2]) if x)).strip()),
("Splunk","SIEM",r"\bSplunk\b",lambda m:"Splunk"),("IBM","SIEM",r"\bQRadar\b",lambda m:"QRadar"),
("Kaspersky","endpoint",r"\bKaspersky\b",lambda m:"Kaspersky"),("Trend Micro","endpoint",r"\b(Deep Security|Apex One|Vision One|Trend\s?Micro)\b",lambda m:{"trend micro":"Trend Micro","trendmicro":"Trend Micro"}.get(m[1].lower(),m[1])),
("Trellix","endpoint",r"\b(?:McAfee|Trellix|FireEye)\b",lambda m:"Trellix/McAfee"),("Forcepoint","DLP/web",r"\bForcepoint\b",lambda m:"Forcepoint"),
("Barracuda","WAF/ADC/mail",r"\bBarracuda\s*(?:ADC|WAF|Load Balancer)?\s*(\d{3,4})?",lambda m:("Barracuda "+(m[1] or "")).strip()),
("Tenable","vulnerability",r"\b(?:Tenable|Nessus)\b",lambda m:"Tenable"),("Imperva","WAF",r"\bImperva\b",lambda m:"Imperva"),
("ManageEngine","IT mgmt",r"\bManage\s?Engine\b",lambda m:"ManageEngine"),("CyberArk","PAM",r"\bCyberArk\b",lambda m:"CyberArk"),
("Delinea","PAM",r"\b(?:Thycotic|Delinea|Centrify)\b",lambda m:"Delinea"),("WALLIX","PAM",r"\bWallix\b",lambda m:"WALLIX"),
]
M=[(v,f,re.compile(r,re.I),c) for v,f,r,c in M]
NEED_CTX={("Sophos","firewall"):r"sophos|سوفوس",("Juniper","switch/firewall"):r"juniper|جونيبر|srx|qfx",("Cisco","router"):r"cisco|سيسكو",("Cisco","switch"):r"cisco|سيسكو|catalyst",("Huawei","network"):r"huawei|هواوي|cloudengine|oceanstor|usg",("IBM","server/storage"):r"ibm",("Palo Alto","firewall"):r"palo|بالو|pan-?os|panorama",("Palo Alto","management"):r"palo|بالو|pa-\d",("Dell","storage/HCI"):r"dell|emc|vxrail|powerstore|powervault|powerscale",("HPE","storage"):r"hpe?\b|hewlett|msa|3par|alletra|storeonce|nimble"}
NEED_CTX={k:re.compile(v,re.I) for k,v in NEED_CTX.items()}
QTY=re.compile(r"(?:عدد|qty\.?|quantity|count)\s*[:\(]?\s*(\d{1,4})\b|\b(\d{1,3})\s*[x×]\s*(?=[A-Z])|^\s*\d{0,2}\s*(\d{1,3})\s+(?:EA|Each|جهاز|رخصة|رخصه)\b",re.I)
OLD=re.compile(r"existing|current(?:ly)?|installed|renew|تجديد|الحالي|حاليا|العامل|الموجود|القائم|المستخدم|صيانة|صيانه|extend support|under support",re.I)
EQ=re.compile(r"or equivalent|equivalent or|or similar|او ما يعادل|أو ما يعادل|ما يعادله|او مكافئ|أو مكافئ",re.I)
COMPAT=re.compile(r"compatib|support(?:s|ed|ing)?\b|integrat|such as|e\.g\.|like\b|must be able|متوافق|يدعم|التكامل|مثل|certified by|interoperab|works? with|hypervisor",re.I)
t=pd.read_csv(R/"intel/tenders.csv",dtype=str,encoding="utf-8-sig").fillna("").set_index("tender_no")
rows=[]
for f in sorted(C.glob("*.jsonl")):
    no=f.stem
    if no not in t.index or t.fit[no] not in ("core","adjacent"): continue
    seen={}
    for l in open(f,encoding="utf-8"):
        if not l.strip(): continue
        r=json.loads(l); full=fix(r["text"])
        for line in full.split("\n"):
            if len(line)<3: continue
            for v,fam,rx,can in M:
                for m in rx.finditer(line):
                    cx=NEED_CTX.get((v,fam))
                    if cx and not cx.search(full): continue
                    try: name=can(m)
                    except Exception: continue
                    k=(v,name); a=max(0,m.start()-110); q=line[a:m.end()+110].strip()
                    e=seen.setdefault(k,{"tender_no":no,"vendor":v,"family":fam,"model":name,"mentions":0,"qty":"","existing_words":0,"compat_only":1,"doc":r["doc"],"page":r["page"],"quote":q})
                    e["mentions"]+=1
                    if OLD.search(q): e["existing_words"]+=1
                    if not COMPAT.search(q):
                        if e["compat_only"]: e.update(doc=r["doc"],page=r["page"],quote=q)
                        e["compat_only"]=0
                    if not e["qty"]:
                        mq=QTY.search(line)
                        if mq: e["qty"]=next(x for x in mq.groups() if x)
    for e in seen.values():
        x=t.loc[no]; e.update(entity=x.entity,entity_code=x.entity_code,title=x.title,published=x.published[:10],awarded="yes" if x.award_date else "",award_date=x.award_date[:10],winners=x.winners,fit=x.fit)
        rows.append(e)
d=pd.DataFrame(rows); d.to_csv("facts_models.csv",index=False,encoding="utf-8-sig")
print(len(d),"tender-model pairs |",d.tender_no.nunique(),"tenders |",d.entity.nunique(),"entities | compat-only",(d.compat_only==1).sum())
print(d[d.compat_only==0].groupby("vendor").agg(models=("model","nunique"),tenders=("tender_no","nunique"),entities=("entity","nunique")).sort_values("tenders",ascending=False).head(35).to_string())
