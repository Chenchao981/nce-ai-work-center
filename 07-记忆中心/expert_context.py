"""Read existing evidence separately from per-expert work and A/B experiments."""
import csv
import importlib.util
import json
from memory import DB,ROOT,check

def prior_scores(store):
    if store.path.resolve()!=DB.resolve():
        return {}
    folder=ROOT.parent/'05-评测'/'评分'
    csv_path=folder/'首次记录.csv'
    summary=folder/'首次汇总.json'
    if not csv_path.is_file() or not summary.is_file():
        return {}
    spec=importlib.util.spec_from_file_location('legacy_score',ROOT.parent/'04-工具'/'score.py')
    legacy=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(legacy)
    calculated=legacy.score(csv_path)
    check(calculated==json.loads(summary.read_text(encoding='utf-8-sig')),'首轮成绩与原汇总不一致')
    for role in calculated.values():
        role['gaps']=[]
    with csv_path.open(encoding='utf-8-sig',newline='') as f:
        for row in csv.DictReader(f):
            if row['score'] in ('0','1'):
                calculated[row['id'][0]]['gaps'].append(row['id'])
    return calculated


def context(store,engine):
    result={'prior':{},'gaps':[],'warnings':[]}
    try:
        result['prior']=prior_scores(store)
    except (ValueError,KeyError,OSError,ImportError,csv.Error):
        result['warnings'].append('首轮材料未通过核对，已隐藏历史成绩')
    if not engine.path.is_file():
        return result
    # Only the most recent observation of each question. No inference of which expert answered.
    from memory import connection
    seen=set()
    with connection(engine.path,True) as con:
        for run in con.execute('SELECT id,results FROM runs ORDER BY id DESC'):
            for r in json.loads(run['results']):
                key=r['case_id']
                if key in seen:
                    continue
                seen.add(key)
                if r['status']=='失败' and r['mode']=='隔离盲评':
                    result['gaps'].append(dict(id=key,run=run['id'],skill=r['skill'],title=r['title'],
                                               evidence=r.get('evidence',''),expected=r['expected']))
    return result
