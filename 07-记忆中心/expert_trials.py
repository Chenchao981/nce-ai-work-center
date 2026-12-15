"""专家能力记录与配对试验的纯统计。每个题号的重试只作重复观测。"""
from collections import defaultdict
from math import ceil
from statistics import median

from memory import check, norm

ROLES = {
    'B': ('业务分析师', 'nce-requirements', '按合同、客户及生效区间追至原单，再逐项对照日期、数量、例外和未核条件。'),
    'A': ('系统架构师', 'nce-architecture', '对照同一输入的端到端和分段结果，逐项报告异常分布、退化与恢复条件。'),
    'D': ('开发工程师', 'nce-delivery', '先冻结缺陷反例，保留每一处错误输入的来源和原因，验证正常输出没有退化。'),
    'Q': ('测试工程师', 'nce-reconcile', '逐行核对源记录、业务归属与覆盖范围，对缺失、重复、互换分别举证。'),
    'M': ('管理决策助手', 'nce-decision', '按同口径核清价格、结构、折让、退回与截止日，单列未解释差额。'),
    'S': ('主助手', 'nce-team', '逐项对照所需专家、实际调用、结果回传和最终采纳情况，明确尚未解决的分歧。'),
}
KINDS = ('原题', '变体', '对照', '生产反馈')
CAUSES = {
    '资料错误':'复核原始资料与责任人，暂缓改技能。',
    '检索遗漏':'对照命中范围、版本和同义问法，先复测检索。',
    '程序缺陷':'保留输入、错误行和预期，交付程序回归。',
    '调度':'复核所需角色、调用结果及未采纳的意见。',
    '待查':'复查资料、检索范围、执行过程和角色分工。',
    '工作方法':'先用同条件盲评验证，再审阅隔离版本。',
    '无':'',
}


def metrics(rows):
    graded=[r for r in rows if r.get('score') is not None]
    values=lambda key:[r[key] for r in rows if r.get(key) is not None]
    secs=sorted(values('seconds'))
    corrections=values('corrections')
    review=values('review_seconds')
    calls=values('calls')
    dispatch=[r for r in rows if r.get('should_call') is not None and r.get('actual_call') is not None]
    return dict(
        total=len(rows),scored=len(graded),passed=sum(r['score']==2 for r in graded),
        critical=sum(bool(r['critical']) for r in rows),missing=len(rows)-len(graded),
        first_pass=sum(r['score']==2 and r.get('corrections')==0 for r in graded),
        first_samples=sum(r.get('corrections') is not None for r in graded),
        failed=sum(r.get('status')=='失败' for r in rows),errors=sum(r['score']<2 for r in graded),
        points=sum(r['score'] for r in graded),disagreements=sum(bool(r.get('disputed')) for r in rows),
        corrections=sum(corrections) if corrections else None,correction_samples=len(corrections),
        review_seconds=sum(review) if review else None,review_samples=len(review),
        seconds_median=median(secs) if secs else None,seconds_p95=secs[ceil(.95*len(secs))-1] if secs else None,
        seconds=secs,time_samples=len(secs),calls=sum(calls) if calls else None,call_samples=len(calls),
        evidence=sum(bool(r.get('evidence')) for r in rows),dispatch_samples=len(dispatch),
        matched=sum(r['should_call']==r['actual_call'] for r in dispatch),
        returned=sum(values('returned')),return_samples=len(values('returned')),
        included=sum(values('included')),include_samples=len(values('included')),
    )


def suggestions(role, rows):
    groups=defaultdict(list)
    for r in rows:
        if r['cause']!='无' and r['issue']:
            groups[(r['cause'],r['family'])].append(r)
    proposals=[]
    for (cause,family),group in groups.items():
        references=list(dict.fromkeys(r['evidence'] for r in group))
        eligible=cause=='工作方法' and len(set(map(norm,references)))>=2
        rule='处理'+family+'时，'+ROLES[role][2] if eligible else ''
        proposals.append(dict(cause=cause,family=family,count=len(group),rule=rule,
            action=CAUSES[cause] if cause!='工作方法' or eligible else '需至少两份不同证据，暂不建议修改。',
            projects=sorted({r['scope'] for r in group}),evidence=references,
            ids=[r['id'] for r in group],examples=list(dict.fromkeys(r['issue'] for r in group)),
            rollback='停止使用隔离候选版，核对现行技能指纹。'))
    return sorted(proposals,key=lambda r:(not r['rule'],-r['count']))


def compare(trial, slots, grades, current, detail):
    """匿名阶段不输出身份映射。评完全部题目后方可查看 A/B 差异。"""
    ready=[]
    for slot in slots:
        reviews=grades.get(slot['blind'],[])
        conflicting=len({(r['score'],r['critical']) for r in reviews})>1
        reviewed=reviews and not conflicting
        ready.append(dict(slot,disputed=conflicting,score=reviews[0]['score'] if reviewed else None,
                          critical=any(r['critical'] for r in reviews),
                          evidence=[r['evidence'] for r in reviews],
                          review_seconds=sum(r['review_seconds'] for r in reviews)
                          if reviews and all(r['review_seconds'] is not None for r in reviews) else None))
    count=len(trial['questions'])
    planned=len(slots)
    check(count*2*trial['repeats']==planned,'试验配对数量异常')
    answered=sum(r['status'] is not None for r in ready)
    scored=sum(r['score'] is not None for r in ready)
    disputes=sum(r['disputed'] for r in ready)
    complete=scored==planned
    # 未完成时不向匿名评审透露对应版本、差值或已有评分。
    show_results=all(r['evidence'] for r in ready)
    blocks=[]
    if not complete:
        blocks.append('尚未完成全部配对评审')
    if disputes:
        blocks.append('评审有分歧，保留待判')
    if not current:
        blocks.append('现行技能或核对依据已变化')
    if trial['repeats']<2 or count<10:
        blocks.append('样本不足，建议至少 10 道独立题并重复验证')
    paired=defaultdict(dict)
    for r in ready:
        paired[(r['qid'],r['round'])][r['arm']]=r
    summary={k:v for k,v in trial.items() if k not in ('questions','folder_key')}
    summary.update(count=count,planned=planned,answered=answered,scored=scored,
                   families=len({q['family'] for q in trial['questions']}),disagreements=disputes,
                   reviews=sum(map(len,grades.values())),reviewers=sorted({r['reviewer'] for rr in grades.values() for r in rr}))
    for arm in ('A','B'):
        rows=[r for r in ready if r['arm']==arm] if show_results else []
        summary[arm]=metrics(rows)
        summary[arm]['by_kind']={k:metrics([r for r in rows if r['kind']==k]) for k in KINDS}
    pairs=[]
    improvements=defaultdict(int)
    if show_results:
        for (qid,repeat),arms in sorted(paired.items()):
            a,b=arms['A'],arms['B']
            pairs.append(dict(qid=qid,family=a['family'],kind=a['kind'],round=repeat,A=a['score'],B=b['score'],
                              evidence_a=a['evidence'],evidence_b=b['evidence']))
            if b['critical'] and not a['critical']:
                blocks.append(qid+' 新增重大错误')
            if a['score'] is None or b['score'] is None:
                continue
            if b['score']<a['score']:
                blocks.append(qid+' '+b['kind']+'退化')
            if b['score']==2 and a['score']<2 and b['kind']=='变体':
                improvements[qid]+=1
        if summary['B']['critical']:
            blocks.append('候选版仍存在重大错误')
        if not any(v>=2 for v in improvements.values()):
            blocks.append('未在同一独立变体上重复改善')
        controls=[r for r in ready if r['arm']=='B' and r['kind']=='对照']
        if not controls or any(r['score']!=2 for r in controls):
            blocks.append('正常对照缺测或未通过')
        if any(r['status']!='已返回' for r in ready):
            blocks.append('试验有未返回结果')
        if any(r['seconds'] is None or r['calls'] is None for r in ready):
            blocks.append('用时或调用次数缺失，需核实成本')
        elif summary['B']['seconds_median']>summary['A']['seconds_median'] or summary['B']['calls']>summary['A']['calls']:
            blocks.append('耗时中位数或调用次数增加，需人工评估')
    if detail:
        summary['pairs']=pairs
    summary['blocks']=list(dict.fromkeys(blocks))
    summary['decision']='待复核' if disputes else '待作答' if answered<planned else '待盲评' if not complete else (
        '保持现行版' if blocks else '可提交人工审阅')
    return summary
