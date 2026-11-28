import json
out=[]
for f in ['2026-11-27','2026-11-28']:
    for line in open(f'/Users/user/MomentoArchive/momento-ncaab/ladder/{f}.jsonl'):
        if 'UCSBLEH' not in line[:120]: continue
        r=json.loads(line)
        if r['event'].endswith('UCSBLEH'): out.append(r)
json.dump(out, open('out/ucsb_ladder.json','w'))
print(len(out), out[0]['ts'], out[-1]['ts'])
