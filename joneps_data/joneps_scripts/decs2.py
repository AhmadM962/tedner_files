import sys,re,os,json; sys.path.insert(0, sys.argv[1]); sys.stdout.reconfigure(encoding='utf-8')
from jn import *
OUT, DL = sys.argv[2], sys.argv[3]
T={'2024002541-00':(['2024002541','00','','EP1311','','EP0061','EP0021','EP0011'],'2024001778','001'),
   '1202000360-02':(['1202000360','02','','EP1311','','EP0061','EP0025','EP0011'],'1202000360-02-1','000'),
   '2026001768-01':(['2026001768','01','','EP1311','','EP0061','EP0021','EP0011'],'2026001506','001'),
   '2025002805-02':(['2025002805','02','','EP1311','','EP0061','EP0021','EP0012'],'2025002926','001'),
   '2026003937-02':(['2026003937','02','','EP1311','','EP0061','EP0025','EP0011'],'2026002650','001')}
c=Client(); files=[]
for no,(a,dn,ds) in T.items():
    page='GoodsDetails.do' if a[7]=='EP0011' else 'ServiceDetails.do'
    sh=c.get(BASE+f"/ep/invt/{page}?tendNo={a[0]}&tendSeq={a[1]}&frameworkAgreementSeq=&tendCategCd={a[3]}&workType=&intrlLocalTypeCd={a[5]}&tendMthodCd={a[6]}&invtYn=Y&searchConditions=").text
    f=re.search(r'<form id="frm_detail"[\s\S]*?</form>',sh).group(0)
    fields={n:v for n,v in re.findall(r'name="([^"]+)"\s+value="([^"]*)"',f)}
    for n in ['screenType','peTypeCd','searchConditions','tendNo','tendSeq','tendMthodCd','frameworkAgreementSeq','cache']: fields.setdefault(n,'')
    u=BASE+f"/ep/evaw/selectDetailAwardDecsn.do?awrdDcsionNo={dn}&awrdDcsionSeq={ds}&tendCategCd=EP1311&dtlTendCategCd=EP1311&tendTypeCd1={a[7]}&dtlTendMthodCd={a[6]}&tendMthodCd={a[6]}"
    r=c.s.post(u,files={k:(None,v) for k,v in fields.items()},timeout=120); h=r.text
    open(f"{OUT}/{no}_decision.html","w",encoding="utf-8").write(h)
    s=BeautifulSoup(h,'lxml')
    for x in s(['script','style']): x.decompose()
    t=re.sub(r'\s+',' ',s.get_text(' ')); i=t.find('رقم قرار الإحالة')
    print('\n#####',no,r.status_code,len(h)); print(t[i:i+300]); j=t.find('رقم المناقص'); print('...SUPPLIER:',t[j:j+1500] if j>=0 else 'NONE')
    att=open(f"{OUT}/{no}_tenderAttachmentTab.html",encoding='utf-8').read()
    for href,name in re.findall(r'<a id="fileURL_\d+" href="([^"]+)">([^<]+)<',att):
        files.append((no,href,name.replace('&nbsp;',' ')))
json.dump(files,open(f"{OUT}/files.json","w",encoding="utf-8"),ensure_ascii=False)
# anonymous download test: fresh session with NO cookies at all, then the existing session
import requests
for no,href,name in files:
    r0=requests.get(BASE+href,headers={"User-Agent":"Mozilla/5.0 tender-research"},timeout=120,allow_redirects=True)
    ct=r0.headers.get('Content-Type',''); ok=r0.content[:4]==b'%PDF'
    fn=os.path.join(DL,(no+'_'+re.sub(r'[^\w.\-]+','_',name.split(' (')[0]))[:120])
    if ok: open(fn,'wb').write(r0.content)
    print('DL',no,name,'| no-cookie status',r0.status_code,ct,len(r0.content),'PDF' if ok else 'NOT-PDF', r0.url if r0.url!=BASE+href else '')
