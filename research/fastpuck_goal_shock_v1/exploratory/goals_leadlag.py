import json,glob,os,collections,statistics
D=os.path.expanduser('~/MomentoArchive/divergence/nhl')
dec=[json.loads(l) for l in open(D+'/bot/decisions.jsonl') if l.strip()]
goals=[d for d in dec if d['kind']=='SCORE_CHANGE']
ev=[]
for p in sorted(glob.glob(D+'/bot/events/*.jsonl')):
    for l in open(p):
        try: ev.append(json.loads(l))
        except: pass
pin=collections.defaultdict(list)       # key -> [(rt,p_home,feed)]
for e in ev:
    if e['src']=='pin': pin[e['key']].append((e['rt'],e['p_home'],e['feed']))
for v in pin.values(): v.sort()
tape=collections.defaultdict(list)
for p in sorted(glob.glob(D+'/bot/tape/*.jsonl')):
    for l in open(p):
        r=json.loads(l); tape[r['ev']].append(r)
def f(side,p): return p if side=='home' else 1-p
def mid(q): return None if not q or q['b']<=0 or q['a']<=q['b'] else (q['a']+q['b'])/2
rows=[]
for g in goals:
    key=g['game']; scorer=g.get('scorer'); 
    if not scorer or g['category']=='MULTI_OR_REVERSAL': continue
    side='home' if key.endswith(scorer) else 'away'
    te=g['espn_seen_ts']
    ps=pin.get(key,[]); 
    # pinnacle: first time inside [te-90, te+30] that scorer fair is >=3pp above its min over the previous 20s
    t_pin=None
    for i,(t,p,fd) in enumerate(ps):
        if not (te-90<=t<=te+30): continue
        base=min([f(side,q) for (u,q,_) in ps[:i] if t-20<=u<t] or [f(side,p)])
        if f(side,p)-base>=0.03: t_pin=t; break
    t_k=None; ser=tape.get(key,[])
    for r in ser:
        if not (te-90<=r['t']<=te+60): continue
        base=[mid(x['k'].get(side)) for x in ser if r['t']-20<=x['t']<r['t']-5]
        base=[b for b in base if b is not None]
        m=mid(r['k'].get(side))
        if base and m is not None and m-min(base)>=3: t_k=r['t']; break
    rows.append((key[-9:],g['category'],te,t_pin,t_k))
print("goal rows",len(rows))
lp=[];lk=[];pk=[]
for k,c,te,tp,tk in rows:
    a=None if tp is None else round(te-tp,1); b=None if tk is None else round(te-tk,1); d=None if (tp is None or tk is None) else round(tk-tp,1)
    print(k,c,'espn-pin',a,'espn-kalshi',b,'kalshi-pin',d)
    if a is not None: lp.append(a)
    if b is not None: lk.append(b)
    if d is not None: pk.append(d)
def s(x): return (len(x),statistics.median(x),min(x),max(x)) if x else None
print('espn minus pin (s):',s(lp)); print('espn minus kalshi (s):',s(lk)); print('kalshi minus pin (s):',s(pk))
# SSE live frames
dr=[json.loads(l) for l in open(D+'/ingest/run/drops.jsonl') if l.strip()]
print('drops',len(dr),collections.Counter(d['src'] for d in dr), 'with score', sum(1 for d in dr if d.get('home_score') is not None))
live=[d for d in dr if d['src']=='live'][:2]
for d in live: print(json.dumps(d)[:420])
lat=[(d['recv']*1000-d['alerted_ms']) for d in dr if d.get('alerted_ms')]
print('recv-minus-alerted ms: n',len(lat),'median',statistics.median(lat) if lat else None,'p90',sorted(lat)[int(.9*len(lat))] if lat else None)
fl=[(d['flushed_ms']-d['alerted_ms']) for d in dr if d.get('flushed_ms') and d.get('alerted_ms')]
print('flushed-minus-alerted ms (provider side):',statistics.median(fl) if fl else None, len(fl))
# feed compare: SSE vs REST first-seen
fc=[d for d in dec if d['kind']=='FEED_COMPARE' and d.get('sse_minus_rest_ms') is not None]
print('FEED_COMPARE with both sources',len(fc),'median sse-minus-rest ms',statistics.median([d['sse_minus_rest_ms'] for d in fc]) if fc else None)
