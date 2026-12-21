import re, json, sys
L=open(sys.argv[1]).read().split('\n')
idx=[(i,re.match(r'^\s*Se[çc][ãa]o ([IVXLC]+)\s*$',l).group(1)) for i,l in enumerate(L) if re.match(r'^\s*Se[çc][ãa]o ([IVXLC]+)\s*$',l)]
sec={}
for k,(i,n) in enumerate(idx):
    j=idx[k+1][0] if k+1<len(idx) else len(L)
    sec[n]=' '.join(L[i:j])
def cods(t):
    out=set()
    for m in re.finditer(r'(?<![\d./])(\d{4})(?:\.(\d{1,2})(?:\.(\d{1,4}))?)?(?![\d/])', t):
        a,b,c=m.groups()
        antes=t[max(0,m.start()-8):m.start()]
        if re.search(r'(Alt\.?|n[º°o]|Lei|Dec\.?|Decreto)\s*$', antes, re.I) or a[:2] in ('19','20'):
            continue
        if not b:
            out.add(a); continue
        if c and len(c)==4: out.add(a+b); continue     # NBM de 10 dígitos: subposição
        out.add(a+b+(c or ''))
    return sorted(out)
res={n:cods(sec[n]) for n in ('XI','XIX','XXXII')}
for n,v in res.items(): print(n,len(v),v[:15])
json.dump(res, open(sys.argv[2],'w'))
