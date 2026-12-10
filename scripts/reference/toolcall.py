import ollama, time, json, sys
tools=[
 {"type":"function","function":{"name":"top_sites","description":"Return the top N candidate EV charger sites in Nablus ranked by MCDA score","parameters":{"type":"object","properties":{"n":{"type":"integer","description":"number of sites"}},"required":["n"]}}},
 {"type":"function","function":{"name":"count_features","description":"Count OSM features of a type inside Nablus city (fuel, parking, mall, charging_station)","parameters":{"type":"object","properties":{"kind":{"type":"string","enum":["fuel","parking","mall","charging_station"]}},"required":["kind"]}}},
 {"type":"function","function":{"name":"search_docs","description":"Search Palestinian planning regulations and EV charging rules; returns passages with citations","parameters":{"type":"object","properties":{"query":{"type":"string"}},"required":["query"]}}},
]
tests=[("شو أفضل 5 مواقع لشواحن السيارات الكهربائية بنابلس؟","top_sites",{"n":5}),
       ("كم محطة وقود في مدينة نابلس؟","count_features",{"kind":"fuel"}),
       ("شو بيحكي النظام الفلسطيني عن منطقة الخطورة حوالين محطة الشحن؟","search_docs",None),
       ("How many parking lots are in Nablus?","count_features",{"kind":"parking"})]
sysmsg="You are a GIS assistant for Nablus. Always use a tool to answer. Reply in the user's language."
for m in sys.argv[1:]:
    ok=0; tt=[]
    for q,exp_name,exp_args in tests:
        t=time.time()
        try:
            r=ollama.chat(model=m,messages=[{"role":"system","content":sysmsg},{"role":"user","content":q}],tools=tools,options={"temperature":0,"num_ctx":4096,"num_predict":200},think=False if 'qwen3' in m else None)
        except Exception as e:
            print(m,'ERR',e); continue
        dt=time.time()-t; tt.append(dt)
        calls=r.message.tool_calls or []
        got=[(c.function.name,dict(c.function.arguments)) for c in calls]
        good= bool(got) and got[0][0]==exp_name and (exp_args is None or all(got[0][1].get(k)==v for k,v in exp_args.items()))
        ok+=good; print(f'  {m} | {"OK " if good else "BAD"} | {dt:5.1f}s | {got} | {"" if got else (r.message.content or "")[:80]}')
    print(f'== {m}: {ok}/{len(tests)} correct, mean {sum(tt)/max(len(tt),1):.1f}s (CPU-only)')
