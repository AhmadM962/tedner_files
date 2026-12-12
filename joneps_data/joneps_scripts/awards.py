import sys,re,json,os; sys.path.insert(0, sys.argv[1]); sys.stdout.reconfigure(encoding='utf-8')
from jn import *
OUT=sys.argv[2]
T=[['2024002541','00','','EP1311','','EP0061','EP0021','EP0011'],
   ['1202000360','02','','EP1311','','EP0061','EP0025','EP0011'],
   ['2026001768','01','','EP1311','','EP0061','EP0021','EP0011'],
   ['2025002805','02','','EP1311','','EP0061','EP0021','EP0012'],
   ['2026003937','02','','EP1311','','EP0061','EP0025','EP0011']]
def txt(h): return re.sub(r'\s+',' ',BeautifulSoup(h,'lxml').get_text(' ')).strip()
c=Client()
for a in T:
    no=a[0]+'-'+a[1]; page='GoodsDetails.do' if a[7]=='EP0011' else 'ServiceDetails.do'
    sh=c.get(BASE+f"/ep/invt/{page}?tendNo={a[0]}&tendSeq={a[1]}&frameworkAgreementSeq=&tendCategCd={a[3]}&workType=&intrlLocalTypeCd={a[5]}&tendMthodCd={a[6]}&invtYn=Y&searchConditions=").text
    csrf=re.search(r'name="_csrf"\s+value="([^"]+)"',sh).group(1)
    tabs=re.findall(r"tabClick_notice\('(\w+)'\);fn_selectAllData\('[^']*','[^']*','[^']*',\s*'([^']+)'[^)]*?(?:,'(EP\d+)')?\)",sh)
    print('\n#####',no,page,'tabs:',[(t,u) for t,u,_ in tabs])
    for tid,u,t1 in tabs:
        if not re.search(r'openRsult|awrdRsult|attachment',u): continue
        r=c.post(BASE+u,{"tendNo":a[0],"tendSeq":a[1],"frameworkAgreementSeq":"","tendTypeCd1":t1 or a[7],"searchConditions":"","isFrameworkAgreementYn":"N","_csrf":csrf})
        open(f"{OUT}/{no}_{tid}.html","w",encoding="utf-8").write(r.text)
        print('--',tid,u,r.status_code,len(r.text)); print('  TEXT:',txt(r.text)[:1500])
        print('  JS links:',sorted(set(re.findall(r"(fn_\w+\([^)]{0,140}\))",r.text)))[:15])
