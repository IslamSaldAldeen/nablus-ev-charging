import sys, fitz, re
for p in sys.argv[1:]:
    doc=fitz.open(p); n=len(doc); chars=0; imgs=0; sample=''
    for pg in doc:
        t=pg.get_text(); chars+=len(t.strip()); imgs+=len(pg.get_images())
        if not sample and len(t.strip())>200: sample=t
    ar=len(re.findall(r'[؀-ۿ]',sample)); pres=len(re.findall(r'[ﭐ-﷿ﹰ-﻿]',sample))
    print(f'## {p}: pages={n} chars={chars} chars/page={chars//max(n,1)} images={imgs} arabic={ar} presentation-forms={pres}')
    print(sample[:500].replace('\n',' | '))
