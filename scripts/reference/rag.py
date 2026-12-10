import pymupdf, re, ollama, numpy as np, time
def norm(t):
    t=re.sub(r'[ً-ْـ]','',t)       # tashkeel/tatweel
    t=re.sub(r'[أإآ]','ا',t); t=t.replace('لا','ال').replace('ى','ي').replace('ة','ه')
    return re.sub(r'\s+',' ',t)
chunks=[]
for f,name in [('/tmp/feas/dl/pdf/d4.pdf','نظام محطات شحن المركبات الكهربائية 7/2022'),('/tmp/feas/dl/pdf/d1.pdf','نظام الأبنية خارج المخططات الهيكلية 1/2016'),('/tmp/feas/dl/pdf/d3.pdf','قانون الهيئات المحلية 1/1997')]:
    d=pymupdf.open(f)
    for i,p in enumerate(d):
        t=p.get_text()
        for part in re.split(r'\n(?=\)\d+\( مادة)',t):
            if len(part.strip())>80: chunks.append((name,i+1,part.strip()))
print('chunks',len(chunks))
t0=time.time()
E=np.array(ollama.embed(model='bge-m3',input=[norm(c[2]) for c in chunks]).embeddings); print('embed time %.1fs'%(time.time()-t0))
qs=['شو نصف قطر منطقة الخطورة حوالين محطة الشحن؟','مين الجهة اللي بتعطي ترخيص تشغيل محطة شحن؟','What documents are needed to apply for a charging station permit?','شو أسعار الكهربا للشحن بنابلس؟']
for q in qs:
    v=np.array(ollama.embed(model='bge-m3',input=[norm(q)]).embeddings[0]); s=E@v/(np.linalg.norm(E,axis=1)*np.linalg.norm(v))
    top=np.argsort(-s)[:2]
    print('\nQ:',q); [print(f'  {s[j]:.3f} [{chunks[j][0]} ص{chunks[j][1]}] {chunks[j][2][:110].replace(chr(10)," ")}') for j in top]
