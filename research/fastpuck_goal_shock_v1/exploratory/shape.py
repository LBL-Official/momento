import json,glob,os,collections,sys
D=os.path.expanduser('~/MomentoArchive/divergence/nhl')
dec=[json.loads(l) for l in open(D+'/bot/decisions.jsonl') if l.strip()]
goals=[d for d in dec if d['kind']=='SCORE_CHANGE' and d['category']!='MULTI_OR_REVERSAL']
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
for gi in (1,2,6):
    g=goals[gi]; key=g['game']; te=g['espn_seen_ts']; side='home' if key.endswith(g['scorer']) else 'away'
    print('\nGOAL',gi,g['category'],g['from'],'->',g['to'],'scorer',g['scorer'],'(side',side,') espn_seen at t=0')
    pins=[(e['rt'],e['p_home'] if side=='home' else 1-e['p_home'],e['feed']) for e in ev if e['src']=='pin' and e['key']==key and te-100<=e['rt']<=te+40]
    pins.sort()
    ser=[r for r in tape[key] if te-100<=r['t']<=te+40]
    last=None
    print(' t_rel  pin_fair(src)   kalshi_mid')
    for r in ser[::5]:
        pf=[x for x in pins if x[0]<=r['t']]
        print(f" {r['t']-te:6.0f}  {('%.3f %s'%(pf[-1][1],pf[-1][2])) if pf else '   -   '}   {mid(r['k'].get(side))}")
