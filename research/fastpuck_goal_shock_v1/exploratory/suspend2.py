import json,glob,os,gzip,collections,statistics
D=os.path.expanduser('~/MomentoArchive/divergence/nhl')
dec=[json.loads(l) for l in open(D+'/bot/decisions.jsonl') if l.strip()]
goals=[d for d in dec if d['kind']=='SCORE_CHANGE' and d['category']!='MULTI_OR_REVERSAL' and d.get('scorer')]
tape=collections.defaultdict(list)
for p in sorted(glob.glob(D+'/bot/tape/*.jsonl')):
    for l in open(p):
        r=json.loads(l); tape[r['ev']].append(r)
def mid(q): return None if not q or q['b']<=0 or q['a']<=q['b'] else (q['a']+q['b'])/2
codes={'Tampa Bay':'TB','Buffalo':'BUF','New York Rangers':'NYR','Calgary':'CGY','Utah':'UTA','Vegas':'VGK','Philadelphia':'PHI','Edmonton':'EDM','Nashville':'NSH','Anaheim':'ANA','Pittsburgh':'PIT','San Jose':'SJ'}
def code(n):
    for k,v in codes.items():
        if k in n: return v
rows=collections.defaultdict(list)
for p in sorted(glob.glob(D+'/ingest/data/pinnacle_hockey/*.jsonl.gz')):
    with gzip.open(p,'rt') as f:
        for l in f:
            try: r=json.loads(l)
            except: continue
            if r.get('k')!='live' or r['ev'].get('league_name')!='NHL': continue
            ev=r['ev']; h,a=code(ev['home']),code(ev['away'])
            if not h or not a: continue
            p0=(ev.get('periods') or {}).get('num_0') or {}
            ok=p0.get('status')=='open' and bool((p0.get('money_line') or {}).get('home'))
            rows[(a+h)].append((r['rt'],ok))
onsets=collections.defaultdict(list)
for g,ser in rows.items():
    ser.sort(); prev=True
    for t,ok in ser:
        if prev and not ok: onsets[g].append(t)
        prev=ok
n_on=sum(len(v) for v in onsets.values()); print('suspension onsets (open -> not open) across the slate:',n_on,'| goals:',len(goals))
# Kalshi jumps >=5c (either side's mid vs 20-40 s earlier) = candidate "repricing events"
def jumps(key):
    ser=tape[key]; out=[]; last=-1e9
    for r in ser:
        for side in ('home','away'):
            base=[mid(x['k'].get(side)) for x in ser if r['t']-40<=x['t']<=r['t']-20]; base=[b for b in base if b is not None]; m=mid(r['k'].get(side))
            if base and m is not None and abs(m-statistics.median(base))>=5 and r['t']-last>60: out.append(r['t']); last=r['t']
    return out
tp=0;lead=[];allj=0
for key,ser in tape.items():
    ons=[t for g,v in onsets.items() if key.endswith(g) for t in v]
    for tj in jumps(key):
        allj+=1
        cand=[t for t in ons if tj-60<=t<=tj+5]
        if cand: tp+=1; lead.append(tj-max(cand))
print('Kalshi >=5c repricing events:',allj,'| preceded by a Pinnacle suspension onset within 60 s:',tp,'| lead of the latest onset before the jump (s) median',statistics.median(lead) if lead else None,'range',(min(lead),max(lead)) if lead else None)
# precision: onsets followed by a Kalshi jump within 60 s
hit=0
for suf,ts in onsets.items():
    keys=[k for k in tape if k.endswith(suf)]
    js=[tj for k in keys for tj in jumps(k)]
    for t in ts:
        if any(t<=tj<=t+60 for tj in js): hit+=1
print('suspension onsets followed by a Kalshi >=5c jump within 60 s:',hit,'of',n_on,'=> precision',round(hit/max(1,n_on),2))
