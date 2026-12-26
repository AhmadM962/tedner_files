"""One display name per entity code; names without a code are matched to a code by normalised name."""
import re
def _n(s):
    s=re.sub("[\u064b-\u0652\u0640]","",str(s))
    for a,b in (("أ","ا"),("إ","ا"),("آ","ا"),("ى","ي"),("ة","ه")): s=s.replace(a,b)
    return re.sub(r"\s+"," ",re.sub(r"\s*/\s*","/",s)).strip()
def build(df):
    """df has entity_code, entity -> dict (code,name)->canonical name, preferring the shortest most common name of the code"""
    byc={}
    for c,n in zip(df.entity_code,df.entity):
        if c: byc.setdefault(c,{}); byc[c][n]=byc[c].get(n,0)+1
    canon={}
    for c,names in byc.items():
        canon[c]=sorted(names,key=lambda n:(("/" in n),-names[n]))[0]
    nm={}
    for c,names in byc.items():
        for n in names: nm[_n(n)]=c
    def f(c,n):
        c=c or nm.get(_n(n),"") or nm.get(_n(n).split("/")[0],"")
        return (c,canon.get(c,n))
    return f
