"""Aggregate reviewed cases. Blank rows stay untested."""
import csv, json, sys
from pathlib import Path

def score(path):
    ids={f'{r}{i:02}' for r in 'BADQM' for i in range(1,11)}
    seen=set()
    out={k:dict(tested=0,points=0,critical=[],corrections=0,seconds=0,correction_samples=0,time_samples=0) for k in 'BADQM'}
    with Path(path).open(encoding='utf-8-sig', newline='') as f:
        rows=csv.reader(f, strict=True)
        if next(rows,[])!='id score critical evidence corrections seconds'.split():
            raise ValueError('表头不符')
        for key,s,b,e,n,t in rows:
            if key not in ids or key in seen:
                raise ValueError('无效或重复题号 '+key)
            seen.add(key)
            if not any([s,b,e,n,t]):
                continue
            if s not in ['0','1','2'] or b not in ['0','1'] or not e.strip() or (n and not n.isdecimal()) or (t and not t.isdecimal()) or (b=='1' and s!='0'):
                raise ValueError('该行不完整或标记不合法 '+key)
            x=out[key[0]]
            x['tested']+=1
            x['points']+=int(s)
            if t:
                x['seconds']+=int(t)
                x['time_samples']+=1
            if n:
                x['corrections']+=int(n)
                x['correction_samples']+=1
            if b=='1':
                x['critical'].append(key)
    for x in out.values():
        if not x['correction_samples']:
            x['corrections']=None
        if not x['time_samples']:
            x['seconds']=None
        x['untested']=10-x['tested']
        x['max_tested_points']=2*x['tested']
    return out

if __name__=='__main__':
    results=score(sys.argv[1])
    print(json.dumps(results,ensure_ascii=False,indent=2))
    sys.exit(1 if any(x['critical'] for x in results.values()) else 0)
