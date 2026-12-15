"""V2.2 旁路诊断。只分析已校验的脱敏事件，不读数据库或修改业务规则。"""
from collections import defaultdict
from hashlib import sha256
from math import ceil
import json


DAY = 86400
OFFSET = 8 * 3600
HIGH = {'错客户', '错批号', '金额依据错误', '误用旧版'}
FEEDBACK = {'纠正', '退回', '验收失败'}
FLOW = {
    '待核实': ('已确认', '误报'),
    '已确认': ('有措施', '待核实'),
    '有措施': ('复测通过', '待核实'),
    '复测通过': ('新任务观察', '待核实'),
    '新任务观察': ('关闭', '待核实'),
    '关闭': ('待核实',),
    '误报': ('待核实',),
}
# 每项分别给出初判、需排除的其他解释及下一步。它们不是自动业务裁决。
RULES = {
    '原要求遗漏': ('原要求可能未被满足', '后来追加的要求不属于原任务遗漏',
               '对照最初约定、交付版本和纠正时间，区分新增范围。'),
    '资料缺口': ('本范围内可能尚未登记需要的原件', '也可能受权限或有效期限制',
             '核对清单、适用时间和授权范围，记录缺少的资料，不扩大检索。'),
    '检索遗漏': ('已登记的依据可能没有被检出', '原件不可见或失效时不能判为漏检',
             '在原范围用完整编号、标题和原句复查，保留相邻编号作反例。'),
    '条件误用': ('可能漏用已有依据或套用了错误条件', '检索命中不能证明已采用，现场条件也可能不全',
             '回查引用和适用范围，逐项核对客户、批次、单位及例外。'),
    '程序或数据异常': ('输出与输入或验证结果可能不一致', '输入版本或统计口径不同也会造成差异',
                 '保留失败样本位置，核对原始身份、程序版本与输出明细。'),
    '来源变化': ('依据可能已换版或失效', '历史追溯及单纯排版变化需单独判断',
             '核对原件指纹、引用时间和受影响的任务，未核实前不沿用旧结论。'),
    '效率下降': ('出现重复返工或耗时增加的线索', '规模或必要校验增加可能影响耗时',
             '同类同规模比较端到端耗时与返工，不删减必要校验。'),
    '调度遗漏': ('可能未安排必要的协作或复核', '简单任务或受限材料可能无需分派',
              '核对当次授权、角色分工、调用与结果采纳。'),
    '证据待补': ('当前证据不足以判定', '无权访问或材料受限不能推断原件缺失',
              '列出仍缺的证明和确认范围，不推定答案正确或错误。'),
    '反馈待核': ('出现纠正、退回或验收失败，原因未定', '可能是建议、增加范围或验收条件变化',
              '对照原任务和独立证据，确认差异、原因及影响。'),
    '风险待核': ('出现未分类风险线索', '提示本身不能证明实际发生了错误',
              '核对当次依据、风险影响和独立验证结果。'),
    '复核发现遗漏': ('任务复核指出问题，原观察没有预警', '需排除新增要求或样本归属不一致',
                  '回查原任务和复核意见，补查遗漏的信号。'),
}
CAUSES = {
    '原要求遗漏': '原要求遗漏', '未收录': '资料缺口', '检索遗漏': '检索遗漏',
    '条件误用': '条件误用', '未采用': '条件误用', '错客户': '条件误用',
    '金额依据错误': '条件误用', '错批号': '程序或数据异常', '程序异常': '程序或数据异常',
    '数据矛盾': '程序或数据异常', '误用旧版': '来源变化', '来源变化': '来源变化',
    '效率下降': '效率下降', '调度遗漏': '调度遗漏', '缺少证据': '证据待补',
}


def allowed(state):
    return list(FLOW.get(state, ()))


def _critical(event):
    return bool(event.get('critical') or HIGH.intersection(event['signals']))


def _causes(event):
    signals = set(event['signals'])
    kind = event['type']
    if not _critical(event) and (kind == '需求变化' or signals & {'已核实无误', '新增要求'}):
        return set()
    if '无权限' in signals:
        signals -= {'检索遗漏', '未收录', '缺少证据'}
    if '未收录' in signals:
        signals.discard('检索遗漏')
    causes = {CAUSES[s] for s in signals if s in CAUSES}
    if causes:
        return causes
    if _critical(event):
        return {'风险待核'}
    if signals & {'疑问', '无权限'}:
        return set()
    if kind in FEEDBACK:
        return {'反馈待核'}
    return {'风险待核'} if kind == '风险' else set()


def _fingerprint(data):
    return sha256(json.dumps(data, ensure_ascii=False, sort_keys=True).encode('utf8')).hexdigest()


def _collect(tasks):
    # 复核意见不参与原始报警或抽样分层，避免人工发现的遗漏被补计成自动命中。
    groups = defaultdict(list)
    rows = []
    for task in tasks:
        events = task['events']
        if any(e['type'] == '撤回' for e in events):
            continue
        key = task['scope'], task['topic']
        risk, required_at = '普通', None
        alerted = False
        for e in events:
            critical = _critical(e)
            if critical:
                risk = '高'
            if critical or e['type'] in FEEDBACK:
                required_at = e['at']
            for cause in _causes(e):
                groups[(*key, cause)].append((task, e))
                alerted = True
        review = task.get('review') or {}
        verdict = review.get('verdict')
        if not alerted and verdict == '有问题':
            evidence = dict(type='人工复核', signals=[], summary=review.get('note', ''),
                            at=review.get('at', task['end']), turn_id=task.get('turn_id', ''))
            groups[(*key, '复核发现遗漏')].append((task, evidence))
        rows.append(dict(id=task['id'], scope=task['scope'], kind=task['kind'], start=task['start'],
                         required_at=required_at, alerted=alerted, risk=risk,
                         verdict=verdict, reviewed=verdict in ('有问题', '无问题'),
                         first=review.get('first'), corrections=task.get('corrections'),
                         reviews=task.get('reviews', []), candidate=task.get('candidate')))
    return groups, rows


def _issue(key, pairs, actions, now):
    scope, topic, category = key
    code = 'I' + _fingerprint(key)[:20]
    history = actions.get(code, [])
    pairs.sort(key=lambda pair: (-pair[1]['at'], pair[0]['id']))
    versions = {task['id']: task['version'] for task, _ in pairs}
    recent = {task['id'] for task, e in pairs if now - 30 * DAY < e['at'] <= now}
    high = any(_critical(e) for _, e in pairs)
    risk = '高' if high else '中' if len(recent) >= 2 else '低'
    last = pairs[0][1]['at']
    prior = history[-1] if history else {}
    state = prior.get('state', '待核实')
    # 时间不能区分同秒回执或迟到证据。仅比较本问题的线索，验收通过等不会触发重开。
    signals_seen = sorted(_fingerprint([task['id'], e]) for task, e in pairs)
    reopened = False
    if state in {'新任务观察', '复测通过', '误报', '关闭'}:
        if 'signals_seen' in prior:
            reopened = bool(set(signals_seen) - set(prior['signals_seen']))
        else:
            reopened = last > prior.get('last', prior['at']) or bool(versions.keys() - set(prior['related']))
    if reopened:
        state = '待核实'
    reason, check, action = RULES[category]
    evidence = [dict(task=t['id'], at=e['at'], turn_id=e['turn_id'], type=e['type'],
                     summary=e['summary'], source=e.get('evidence', ''), signals=e['signals'])
                for t, e in pairs]
    counters = {}
    for task in {t['id']: t for t, _ in pairs}.values():
        for e in task['events']:
            if e.get('counter'):
                counters[e['counter']] = None
            if '已核实无误' in e['signals']:
                counters['另有核实无误的记录，' + (e.get('evidence') or e['summary'])] = None
        review = task.get('review') or {}
        if review.get('verdict') == '无问题' and review.get('note'):
            counters['复核未见问题，' + review['note']] = None
    counter = '。'.join(counters) if counters else '待核。' + check
    if high:
        action = '优先复核，暂停采纳相关建议。' + action
    if reopened:
        reason = '新增未核线索，重新核实。' + reason
    if state == '复测通过':
        reason += '。尚无经确认的复用机会'
    return dict(id=code, version=_fingerprint([key, versions, history, risk, evidence]),
                scope=scope, topic=topic, category=category, risk=risk, state=state,
                reason=reason, counter=counter, action=action, tasks=list(versions),
                last=last, history=history, allowed=allowed(state), evidence=evidence,
                reopened=reopened, recent=len(recent), signals_seen=signals_seen)


def _stratum(row):
    return row['scope'], row['kind'], row['risk'], row['candidate']


def _rank(seed, value):
    return sha256(f'{seed}|{value}'.encode('utf8')).digest()


def _sample(rows, week):
    """同一周同一批任务可重现。每层先保留一条，再按各层缺额分配。"""
    groups = defaultdict(list)
    for row in rows:
        groups[_stratum(row)].append(row['id'])
    size = min(len(rows), max(10, ceil(len(rows)/10), len(groups)))
    order = sorted(groups, key=lambda group: _rank(week, group))
    quota = dict.fromkeys(groups, 1)
    for _ in range(size - len(groups)):
        key = max((g for g in order if quota[g] < len(groups[g])),
                  key=lambda g: size * len(groups[g]) - len(rows) * quota[g])
        quota[key] += 1
    # 抽查不能只选预警。给一个随机选定的无预警任务保留本层名额。
    # 这只表示系统未给出线索，不能据此推断候选记忆状态。
    anchor = min((r for r in rows if not r['alerted']),
                 key=lambda r: _rank(week, r['id']), default=None)
    result = []
    for group in order:
        chosen = sorted(groups[group], key=lambda k: _rank(week, k))[:quota[group]]
        if anchor and _stratum(anchor) == group and anchor['id'] not in chosen:
            chosen[-1] = anchor['id']
        result.extend(chosen)
    return result


def _week(rows, issues, now):
    start = (now + OFFSET) // DAY * DAY - OFFSET - 6 * DAY
    # 必查按触发事件计入。跨周任务不进入新任务抽样或复核指标的分母。
    due = [r for r in rows if r['required_at'] is not None and start <= r['required_at'] <= now]
    required = sorted(r['id'] for r in due)
    carryover = sorted(r['id'] for r in due if r['start'] < start)
    rows = [r for r in rows if start <= r['start'] <= now]
    sample = _sample(rows, start)
    sampled = set(sample)
    strata = {}
    for row in rows:
        key = _stratum(row)
        layer = strata.setdefault(key, dict(scope=key[0], kind=key[1], risk=key[2], candidate=key[3],
                                           total=0, sampled=0, reviewed=0, missed=0, problems=0))
        layer['total'] += 1
        if row['id'] in sampled:
            layer['sampled'] += 1
            layer['reviewed'] += row['reviewed']
            if row['verdict'] == '有问题':
                layer['problems'] += 1
                layer['missed'] += not row['alerted']
    reviewed = [r for r in rows if r['reviewed']]
    first = [r for r in reviewed if r['corrections'] is not None and r['first'] in ('通过', '未通过')]
    alerts = [r for r in reviewed if r['alerted']]
    missed = sum(g['missed'] for g in strata.values())
    problems = sum(g['problems'] for g in strata.values())
    unreviewed = len(sample) - sum(g['reviewed'] for g in strata.values())
    metrics = [
        dict(label='复核覆盖率', num=len(reviewed), den=len(rows),
             hint='明确判定的任务 / 已观察任务。完整任务清单未独立核实。'),
        dict(label='首答通过率', num=sum(r['first'] == '通过' and r['corrections'] == 0 for r in first),
             den=len(first), hint=f"首答通过且零纠正 / 已复核且两项可判的任务。另有 {len(rows)-len(first)} 件未判。"),
        dict(label='误报占比', num=sum(r['verdict'] == '无问题' for r in alerts), den=len(alerts),
             hint=f"复核无问题 / 已判定预警任务。按任务去重，另有 {sum(r['alerted'] for r in rows)-len(alerts)} 件预警未判。"),
        dict(label='抽样漏报率', num=missed, den=problems,
             hint=f"样本内未预警的真问题 / 已复核的真问题。另有 {unreviewed} 件样本未判。未预警的任务至少抽一件（如有），不外推。"),
    ]
    times = [review['minutes'] for row in rows for review in row['reviews']
             if review.get('minutes') is not None]
    top = [i['id'] for i in issues if i['state'] not in ('关闭', '误报') and i['last'] >= start][:3]
    return dict(start=start, end=now, total=len(rows), sample=sample, required=required, carryover=carryover,
                strata=[strata[k] for k in sorted(strata, key=str)], top=top, metrics=metrics,
                minutes=sum(times) if times else None, timed=len(times), unknown=len(rows)-len(reviewed))


def analyze(tasks, actions, now):
    """输入单次快照，输出待核事项与最近七个北京时间自然日的周报预览。"""
    groups, rows = _collect(tasks)
    history = defaultdict(list)
    for action in actions:
        history[action['issue']].append(action)
    issues = [_issue(key, pairs, history, now) for key, pairs in groups.items()]
    issues.sort(key=lambda i: (i['state'] in ('关闭', '误报'), '高中低'.index(i['risk']),
                               -i['last'], i['id']))
    return dict(issues=issues, weekly=_week(rows, issues, now))
