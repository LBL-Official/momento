import json,glob,os,collections,statistics
D=os.path.expanduser('~/MomentoArchive/divergence/nhl')
dec=[json.loads(l) for l in open(D+'/bot/decisions.jsonl') if l.strip()]
goals=[d for d in dec if d['kind']=='SCORE_CHANGE' and d['category']!='MULTI_OR_REVERSAL' and d.get('scorer')]
ev=[]
for p in sorted(glob.glob(D+'/bot/events/*.jsonl')):
    for l in open(p):
        try: ev.append(json.loads(l))
        except: pass
tape=collections.defaultdict(list)
for p in sorted(glob.glob(D+'/bot/tape/*.jsonl')):
    for l in open(p):
        r=json.loads(l); tape[r['ev']].append(r)
def mid(q): return None if not q or q['b']<=0 or q['a']<=q['b'] else (q['a']+q['b'])/2
res=[]
for g in goals:
    key=g['game']; te=g['espn_seen_ts']; side='home' if key.endswith(g['scorer']) else 'away'
    ser=tape[key]
    # Kalshi: first tape row in [te-90, te+20] whose scorer mid is >= 5c above the median of rows 20-40 s earlier
    tk=None
    for r in ser:
        if not (te-90<=r['t']<=te+20): continue
        base=[mid(x['k'].get(side)) for x in ser if r['t']-40<=x['t']<=r['t']-20]; base=[b for b in base if b is not None]
        m=mid(r['k'].get(side))
        if base and m is not None and m-statistics.median(base)>=5: tk=r['t']; break
    pins=sorted((e['rt'],e['p_home'] if side=='home' else 1-e['p_home'],e['feed']) for e in ev if e['src']=='pin' and e['key']==key)
    tp=None
    if tk:
        for i in range(1,len(pins)):
            t,p,fd=pins[i]
            if tk-60<=t<=tk+180 and p-pins[i-1][1]>=0.03: tp=(t,fd); break
    res.append((key[-9:],g['category'],tk,tp))
n=0;lat=[]
for k,c,tk,tp in res:
    if tk is None: print(k,c,'kalshi: no >=5c jump in window'); continue
    n+=1
    if tp: lat.append(tp[0]-tk); print(k,c,'Pinnacle repriced',round(tp[0]-tk,1),'s AFTER Kalshi (',tp[1],')')
    else: print(k,c,'Kalshi jumped; no >=3pp Pinnacle rise within 180 s')
print('goals with a clear Kalshi jump:',n,'| Pinnacle responded:',len(lat),'| median Pinnacle-after-Kalshi (s):',statistics.median(lat) if lat else None,'| min',min(lat) if lat else None,'| any Pinnacle-first (<0)?',any(x<0 for x in lat))
