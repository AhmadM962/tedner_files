import sys,re,os,glob,json; sys.stdout.reconfigure(encoding='utf-8')
from bs4 import BeautifulSoup
AW,DL=sys.argv[1],sys.argv[2]
# winners per decision page
for f in sorted(glob.glob(AW+'/*_decision.html')):
    s=BeautifulSoup(open(f,encoding='utf-8').read(),'lxml')
    for x in s(['script','style']): x.decompose()
    t=re.sub(r'\s+',' ',s.get_text(' '))
    sup=re.findall(r'رقم المناقص (\d+) اسم المناقص (.*?) الجهة المستفيدة',t)
    tot=re.findall(r'الكمية المحالة القيمة الكلية سبب الإحالة.*?(\d[\d.]*) (\d[\d.]*) \[JOD\] (\S+ ?\S* ?\S*)',t)
    print(os.path.basename(f), 'suppliers:',sup, '| first qty/total/reason:',tot[:4])
# the non-pdf
import requests
files=json.load(open(AW+'/files.json',encoding='utf-8'))
for no,href,name in files:
    if no=='1202000360-02':
        r=requests.get('https://www.joneps.gov.jo'+href,headers={"User-Agent":"Mozilla/5.0 tender-research"},timeout=60)
        print('\n1202000360-02 Conditions:',r.status_code,re.sub(r'\s+',' ',BeautifulSoup(r.text,'lxml').get_text(' '))[:400])
# brands
import subprocess
B=r'(Fortinet|FortiGate|Forti\w+|Cisco|Palo ?Alto|Check ?Point|Sophos|Juniper|Huawei|Oracle|Microsoft|VMware|Veeam|Dell|HPE?\b|Hewlett|Lenovo|IBM|Red ?Hat|WebLogic|Kaspersky|Trend ?Micro|Symantec|Broadcom|F5|Aruba|Equivalent|equivalent|او ما يعادل|أو ما يعادل|ما يعادله|مكافئ|اوراكل|أوراكل|فورتي|سيسكو|سوفوس)'
for f in sorted(glob.glob(DL+'/*.pdf')):
    try:
        txt=subprocess.run(['pdftotext','-layout',f,'-'],capture_output=True).stdout.decode('utf-8','replace'); rd=type('R',(),{'pages':txt.split('\f')})()
    except Exception as e: print(f,'ERR',e); continue
    hits={}
    for m in re.finditer(B,txt,re.I): hits[m.group(0)]=hits.get(m.group(0),0)+1
    print('\n==',os.path.basename(f),'pages',len(rd.pages),'chars',len(txt),'hits',hits)
    for m in list(re.finditer(B,txt,re.I))[:6]:
        print('   ...',re.sub(r'\s+',' ',txt[max(0,m.start()-90):m.end()+90]))
