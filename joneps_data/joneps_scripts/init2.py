import sys,json; sys.path.insert(0, sys.argv[1]); sys.stdout.reconfigure(encoding='utf-8')
from jn import *
c=Client()
r=c.get(BASE+"/ep/tender/initialReferral/initialInvitationResults?tenderNumber=2024002541&tenderSequence=00&currentPageNo=1&tenderInitialNumber=2024002541-00-INIT1&company.nationalId=&frameworkAgreementSeq=")
for x in r.json()['list']: print({k:v for k,v in x.items() if v not in (None,'')})
r=c.get(BASE+"/ep/tender/initialReferral/initialInvitationResults?tenderNumber=2024002541&tenderSequence=00&currentPageNo=1&tenderInitialNumber=2024002541-00-INIT1&company.nationalId=&frameworkAgreementSeq=,")
print('with trailing comma total=',r.json().get('total'))
