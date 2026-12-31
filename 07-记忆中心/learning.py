"""Isolated task observations. Only the local CLI accepts scanned events."""
import argparse
from collections import defaultdict
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import re
import sqlite3
import sys
import time
import unicodedata
from uuid import UUID

from candidates import PRIVATE
from diagnostics import analyze
from memory import SECRET, Store, check, connection, norm

SCOPES = ('AI工作中心', '仓库标签自动化')
TYPES = '交付 纠正 退回 验收失败 验收通过 补证 需求变化 成功经验 风险 撤回 未判定'.split()
SIGNALS = ('原要求遗漏 未收录 无权限 检索遗漏 条件误用 未采用 程序异常 数据矛盾 来源变化 '
           '效率下降 调度遗漏 缺少证据 疑问 已核实无误 新增要求 错客户 错批号 金额依据错误 误用旧版').split()
SHORT = dict(topic=100, title=100, kind=32, part=48, summary=240)
EXTRA = dict(evidence=200, counter=200, conditions=150, model=64, role=32,
             hit=140, opened=140, cited=140, checked=140)
LINK = {'root_thread', 'root_turn', 'root_part'}
REQ = set(SHORT) | {'scope', 'thread_id', 'turn_id', 'at', 'type', 'signals', 'critical'}
OPTION = set(EXTRA) | LINK | {'skill_hash', 'seconds', 'calls'}
REJECT = re.compile(
    r'(?:https?://|[a-z]:[\\/]|\\\\|(?:\d{1,3}\.){3}\d{1,3}|-----begin |'
    r'原始(?:生产数据|单据)|(?:客户单号|发票号|订单号|身份证|手机号码|联系人|家庭住址|银行账号)\s*[:为是=]\s*\S|'
    r'(?:user|assistant|system|用户|助手|系统消息)\s*[:：]|<\|.*?\|>|[a-z0-9+/_-]{40,})', re.I)
SCHEMA = (
    'CREATE TABLE IF NOT EXISTS observations('
    'source TEXT PRIMARY KEY, task TEXT NOT NULL, at INTEGER NOT NULL, payload TEXT NOT NULL)',
    'CREATE INDEX IF NOT EXISTS by_task ON observations(task,at)',
    'CREATE TABLE IF NOT EXISTS observation_runs('
    'id INTEGER PRIMARY KEY, start INTEGER NOT NULL, end INTEGER NOT NULL, payload TEXT NOT NULL)',
    'CREATE TABLE IF NOT EXISTS assessments('
    'id INTEGER PRIMARY KEY, object TEXT NOT NULL, payload TEXT NOT NULL)',
)
FAILURES = ('分页不全', '来源不可用', '脱敏校验未通过', '投递失败', '任务关联待核', '进度异常')


def encode(d):
    return json.dumps(d, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def key(d):
    return sha256(encode(d).encode()).hexdigest()


def number(n, top=10**10):
    check(type(n) is int and 0 <= n <= top, '需要非负整数或时间超界')
    return n


def clean(s, limit):
    check(isinstance(s, str) and 0 < len(s.strip()) <= limit and
          not any(unicodedata.category(c).startswith('C') for c in s), '请使用限定长度的单行脱敏文字')
    v = norm(s)
    check(not any(pattern.search(v) for pattern in (PRIVATE, SECRET, REJECT)),
          '可能含个人信息、内部地址、对话或凭据，请先脱敏')
    return s.strip()


def uuid_field(s):
    check(isinstance(s, str) and re.fullmatch(r'[\da-fA-F-]{36}', s), '请使用标准轮次或线程编号')
    try:
        v = UUID(s)
    except ValueError:
        raise ValueError('线程或轮次编号无效') from None
    check(v.int and str(v) == s.lower(), '请使用有效的来源编号')
    return str(v)


def incomplete_success(e):
    return e['type'] == '成功经验' and not (e.get('evidence') and e.get('conditions'))


def validate_event(item, start, end, *, require_details=True):
    check(isinstance(item, dict) and REQ <= item.keys() <= REQ | OPTION, '事件字段缺失或含未允许字段')
    e = item.copy()
    check(e['scope'] in SCOPES and e['type'] in TYPES, '不在试点范围或事件类型无效')
    check(start <= number(e['at']) <= end, '事件不在当前窗口')
    check(type(e['critical']) is bool and isinstance(e['signals'], list) and
          all(s in SIGNALS for s in e['signals']), '风险或问题信号无效')
    e['signals'] = sorted(set(e['signals']))
    for name, limit in (SHORT | EXTRA).items():
        if name in e:
            e[name] = clean(e[name], limit)
    if require_details:
        check(not incomplete_success(e), '成功经验需填写验证依据和适用条件')
    if 'skill_hash' in e:
        check(isinstance(e['skill_hash'], str) and re.fullmatch('[0-9a-f]{64}', e['skill_hash']),
              '技能版本必须使用当时的 SHA-256')
    if 'seconds' in e:
        sec = e['seconds']
        check(type(sec) in (float, int) and 0 <= sec <= 10**9 and isfinite(sec), '耗时无效')
    if 'calls' in e:
        number(e['calls'])
    e['thread_id'] = uuid_field(e['thread_id'])
    e['turn_id'] = uuid_field(e['turn_id'])
    if LINK & e.keys():
        check(LINK <= e.keys(), '需要完整的原任务定位')
        e['root_thread'] = uuid_field(e['root_thread'])
        e['root_turn'] = uuid_field(e['root_turn'])
        e['root_part'] = clean(e['root_part'], SHORT['part'])
        check(anchor(e) != root(e), '不能自关联')
    return e


def anchor(e):
    return (e['thread_id'], e['turn_id'], e['part'])


def root(e):
    if 'root_turn' in e:
        return (e['root_thread'], e['root_turn'], e['root_part'])
    return anchor(e)


def task_id(e):
    return 'W' + key([e['scope'], *root(e)])[:20]


def event_id(e):
    return key([*anchor(e), e['type']])


def records(con):
    # A task may span multiple sessions. Its first unlinked event fixes its identity.
    groups = defaultdict(list)
    linked = {}
    threads = {}
    for row in con.execute('SELECT * FROM observations ORDER BY at,rowid'):
        e = json.loads(row['payload'])
        check(task_id(e) == row['task'] and event_id(e) == row['source'] and e['at'] == row['at'],
              '工作来源与任务标识不一致')
        check(threads.setdefault(e['thread_id'], e['scope']) == e['scope'], '同一线程不能跨项目归属')
        check(linked.setdefault(anchor(e), row['task']) == row['task'], '同一来源不能重复分派')
        groups[row['task']].append(e)
    for items in groups.values():
        first = items[0]
        check(anchor(first) == root(first), '原任务不存在、时间倒置或跨范围关联，请核实')
        check(all(i['topic'] == first['topic'] and i['kind'] == first['kind'] for i in items),
              '关联任务的主题或类型不一致')
    return groups


def aggregate(wid, events, reviews):
    first = events[0]
    result = {k:first[k] for k in ('scope','topic','kind','title','thread_id','turn_id','part')}
    stamp = key(events)
    review = reviews[-1] if reviews and reviews[-1]['stamp'] == stamp else None
    corrections = len({(e['thread_id'], e['turn_id']) for e in events if e['type'] == '纠正'})
    if not corrections and not (review and review['first'] == '通过'):
        corrections = None
    outcome = '未知'
    for e in events:
        if outcome != '撤回' and e['type'] in ('验收通过','验收失败','退回','撤回','纠正'):
            outcome = e['type']
    return dict(result, id=wid, version=key([stamp, reviews]), events=events, outcome=outcome,
                corrections=corrections, start=first['at'], end=events[-1]['at'],
                review=review, reviews=reviews, candidate=None)


def last_window(con):
    row = con.execute('SELECT payload FROM observation_runs ORDER BY end DESC,id DESC LIMIT 1').fetchone()
    return json.loads(row[0]) if row else None


def audit(con):
    check(con.execute('PRAGMA integrity_check').fetchone()[0] == 'ok', '工作观察库完整性异常')
    groups = records(con)
    for events in groups.values():
        for e in events:
            # v2.1.0 allowed absent success details. Validate every supplied field
            # without changing the payload, review stamp or schema-1 manifest counts.
            check(validate_event(e, 0, 10**10, require_details=False) == e, '观察数据格式错误')
    return dict(observed_tasks=len(groups), observations=sum(map(len,groups.values())),
                observation_runs=con.execute('SELECT count(*) FROM observation_runs').fetchone()[0],
                assessments=con.execute('SELECT count(*) FROM assessments').fetchone()[0])


class Learning:
    def __init__(self, store):
        self.path = Path(store.path).with_name('learning.db')
        self.flag = self.path.with_name('暂停工作观察.flag')
        self.failure = self.path.with_name('观察异常.json')

    def retention_copy(self, dest, days=90):
        """Preview expiry in a new isolated DB. Never delete or replace the source."""
        check(90 <= number(days) <= 3650, '预演期限至少为 90 天')
        dest = Path(dest)
        check(dest.name == 'learning.db' and not dest.parent.exists(), '只可在新目录演练')
        cutoff = int(time.time())-days*86400
        dest.parent.mkdir(parents=True)
        with connection(self.path,True) as src, connection(dest) as con:
            src.backup(con)
            con.execute('PRAGMA secure_delete=ON')
            con.execute('BEGIN IMMEDIATE')
            expired = {w for w,rows in records(con).items() if rows[-1]['at'] < cutoff}
            reviews = [(i,json.loads(s)) for i,s in con.execute('SELECT id,payload FROM assessments')]
            for _,item in reviews:
                if item['at'] >= cutoff:
                    expired.difference_update(item.get('related',[item.get('task')]))
            # Keep entire reviewed groups if even one linked task is still active.
            while True:
                size = len(expired)
                for _,item in reviews:
                    linked = set(item.get('related',[]))
                    if linked-expired:
                        expired -= linked
                if size == len(expired):
                    break
            for i,item in reviews:
                if expired.intersection(item.get('related',[item.get('task')])):
                    con.execute('DELETE FROM assessments WHERE id=?',(i,))
            con.executemany('DELETE FROM observations WHERE task=?',[(w,) for w in expired])
            con.execute('DELETE FROM observation_runs WHERE end<? AND id<>(SELECT max(id) FROM observation_runs)',(cutoff,))
            return dict(expired=len(expired),**audit(con))

    def plan(self):
        current = int(time.time())
        last = None
        if self.path.is_file():
            with connection(self.path, True) as con:
                last = last_window(con)
        check(not last or last['end'] <= current, '上次窗口超出本机时间')
        return dict(paused=self.flag.exists(), start=max(0,last['end']-3600) if last else current-259200,
                    end=current, previous=last, scopes=SCOPES)

    def _warning(self, last):
        if self.failure.exists():
            try:
                issue = json.loads(self.failure.read_text(encoding='utf8'))
                if issue['reason'] in FAILURES and (not last or issue['end'] > last['end']):
                    return '观察未完成，保留上次成功记录。'+issue['reason']
            except (ValueError, KeyError, TypeError, OSError):
                return '请检查本机观察异常记录'
        if not last:
            return '尚无成功扫描窗口'
        if int(time.time())-last['end'] > 26*3600:
            return '超过 26 小时没有完成新扫描，请检查本机自动任务'
        return ''

    def fail(self, end, reason):
        check(reason in FAILURES, '未知异常类型')
        check(not self.flag.exists(), '已暂停工作观察')
        self.failure.write_text(encode(dict(end=number(end, int(time.time())),reason=reason)), encoding='utf8')
        return dict(ok=False,reason=reason)

    def ingest(self, batch):
        check(not self.flag.exists(), '已暂停工作观察')
        check(isinstance(batch,dict) and set(batch)=={'start','end','threads','turns','complete','events'}
              and batch['complete'] is True, '只接收完整扫描，不推进进度')
        end = number(batch['end'], int(time.time()))
        start = number(batch['start'], end)
        threads, turns = number(batch['threads']), number(batch['turns'])
        check(isinstance(batch['events'],list) and len(batch['events']) <= 5000,'请输入完整的事件数组')
        # Overlapping windows can repeat old events. Defer only the presence
        # check until we can verify an exact match in the same transaction.
        new_db = not self.path.is_file()
        events = [validate_event(e,start,end,require_details=new_db) for e in batch['events']]
        check(len({e['thread_id'] for e in events}) <= threads and
              len({(e['thread_id'],e['turn_id']) for e in events}) <= turns,'扫描计数少于事件来源')
        receipt = dict(start=start,end=end,threads=threads,turns=turns,events=len(events))
        fingerprint = key([receipt,sorted(map(encode,events))])
        with connection(self.path) as con:
            for sql in SCHEMA:
                con.execute(sql)
            con.execute('BEGIN IMMEDIATE')
            for e in events:
                if incomplete_success(e):
                    check(con.execute('SELECT 1 FROM observations WHERE source=? AND payload=?',
                                      (event_id(e), encode(e))).fetchone(),
                          '成功经验需填写验证依据和适用条件')
            previous = last_window(con)
            if previous:
                check(start <= previous['end'], '扫描窗口有缺口，请补扫')
                prior = con.execute('SELECT payload FROM observation_runs WHERE start=? AND end=?',
                                    (start,end)).fetchone()
                if prior:
                    check(json.loads(prior[0])['fingerprint']==fingerprint, '同一窗口内容已变，请重查来源')
                    return dict(ok=True,added=0,replay=True,window=previous)
                check(end >= previous['end'], '不能回退扫描进度')
            added = 0
            for e in events:
                eid, payload = event_id(e), encode(e)
                row = con.execute('SELECT payload FROM observations WHERE source=?',(eid,)).fetchone()
                if row:
                    check(row[0]==payload, '同一事件内容冲突，请复用原摘要或用新的反馈轮次补充')
                    continue
                con.execute('INSERT INTO observations VALUES(?,?,?,?)',(eid,task_id(e),e['at'],payload))
                added += 1
            groups = records(con)
            check(not self.flag.exists(), '已暂停工作观察')
            receipt.update(added=added, fingerprint=fingerprint, saved=int(time.time()))
            con.execute('INSERT INTO observation_runs(start,end,payload) VALUES(?,?,?)',(start,end,encode(receipt)))
        return dict(ok=True,added=added,tasks=len(groups),window=receipt)

    def change(self, data):
        check(isinstance(data,dict) and data.get('op') in ('learn_review','learn_issue'),
              '仅支持人工复核或问题进展')
        review = data['op']=='learn_review'
        fields = {'task','verdict','first','minutes'} if review else {'issue','state'}
        check(set(data)==fields | {'op','version','reviewer','note'}, '表单字段不完整或有多余项')
        item = dict(data,reviewer=clean(data['reviewer'],32),note=clean(data['note'],240))
        if review:
            check(item['verdict'] in ('有问题','无问题','待核') and item['first'] in ('通过','未通过','未知'),
                  '复核结论不完整')
            check(item['verdict']!='待核' or item['first']=='未知','待核时首答需标为未知')
            if item['minutes'] is not None:
                number(item['minutes'],100000)
        check(self.path.is_file(),'尚无工作观察')
        with connection(self.path) as con:
            con.execute('BEGIN IMMEDIATE')
            view = self._data(con)
            target = item['task' if review else 'issue']
            matches = [r for r in view['tasks' if review else 'issues'] if r['id']==target]
            check(matches and item['version']==matches[0]['version'],'记录已变更，请刷新后复核')
            obj = matches[0]
            item['at'] = int(time.time())
            if review:
                check(obj['outcome']!='撤回','任务已撤回')
                item['stamp'] = key(obj['events'])
            else:
                check(item['state'] in obj['allowed'],'问题状态不能跳步，请重新核实')
                item.update(related=obj['tasks'],last=obj['last'],signals_seen=obj['signals_seen'])
            con.execute('INSERT INTO assessments(object,payload) VALUES(?,?)',(target,encode(item)))
        return dict(ok=True,id=target)

    def _candidates(self, tasks):
        """Read source identities only, never give a candidate the status of a fact."""
        if not tasks:
            return ''
        path = self.path.with_name('candidates.db')
        refs = set()
        try:
            if not path.is_file():
                return '未找到候选库，是否关联候选保持未知'
            with connection(path, True) as con:
                con.execute('BEGIN')
                refs.update(map(tuple,con.execute(
                    'SELECT scope,thread_id,turn_id FROM candidates WHERE scope IN (?,?)',SCOPES)))
                if con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='evidence'").fetchone():
                    refs.update(map(tuple,con.execute("""
                        SELECT c.scope,json_extract(e.item,'$.thread_id'),json_extract(e.item,'$.turn_id')
                        FROM evidence e JOIN candidates c ON e.candidate_id=c.id
                        WHERE c.scope IN (?,?)""", SCOPES)))
        except (sqlite3.Error, OSError):
            return '候选来源无法核对，关联保持未知'
        for t in tasks:
            t['candidate'] = any((e['scope'],e['thread_id'],e['turn_id']) in refs for e in t['events'])
        return ''

    def _data(self, con):
        groups, actions, reviews = {}, [], defaultdict(list)
        window = None
        if con is not None:
            groups = records(con)
            window = last_window(con)
            for row in con.execute('SELECT payload FROM assessments ORDER BY id'):
                item = json.loads(row[0])
                if item['op']=='learn_review':
                    reviews[item['task']].append(item)
                else:
                    actions.append(item)
        tasks = [aggregate(wid,items,reviews[wid]) for wid,items in groups.items()]
        tasks.sort(key=lambda t:(-t['end'],t['id']))
        incomplete = sum(incomplete_success(e) for task in tasks for e in task['events'])
        return dict(scopes=SCOPES,paused=self.flag.exists(),window=window,warning=self._warning(window),
                    candidate_warning=self._candidates(tasks),incomplete_successes=incomplete,
                    tasks=tasks,**analyze(tasks, actions, int(time.time())))

    def data(self):
        if not self.path.exists():
            return self._data(None)
        with connection(self.path, True) as con:
            con.execute('BEGIN')
            return self._data(con)

def main():
    cmd = argparse.ArgumentParser(description=__doc__)
    cmd.add_argument('action', choices=['plan','ingest','report','fail','lookup','retention-copy'])
    cmd.add_argument('--dest',type=Path)
    args = cmd.parse_args()
    engine = Learning(Store(create=False))
    if args.action=='retention-copy':
        check(args.dest is not None,'请指定新目录')
        return engine.retention_copy(args.dest/'learning.db')
    if args.action=='plan':
        return engine.plan()
    if args.action=='report':
        panel = engine.data()
        return {k:panel[k] for k in ('paused','window','warning','incomplete_successes')} | {
            'tasks':len(panel['tasks']), 'issues':len(panel['issues']),
            'priority':[dict(id=i['id'],scope=i['scope'],category=i['category'],risk=i['risk'])
                        for i in panel['issues'] if i['state'] not in ('关闭','误报')][:3],
            'week_total':panel['weekly']['total'], 'week_unknown':panel['weekly']['unknown']}
    d = json.load(sys.stdin)
    check(isinstance(d,dict), '需要 JSON 对象')
    if args.action=='fail':
        return engine.fail(d.get('end'),d.get('reason'))
    if args.action=='lookup':
        check(d.get('scope') in SCOPES, '仅限试点范围')
        uid = uuid_field(d.get('thread_id'))
        return [dict(task=t['id'],topic=t['topic'],kind=t['kind'],root_thread=t['thread_id'],
                     root_turn=t['turn_id'],root_part=t['part'],sources=[
                         [e['turn_id'],e['part'],e['type']] for e in t['events'] if e['thread_id']==uid])
                for t in engine.data()['tasks'] if t['scope']==d['scope'] and
                any(e['thread_id']==uid for e in t['events'])]
    return engine.ingest(d)


if __name__=='__main__':
    try:
        print(encode(main()))
    except (ValueError, TypeError, OSError, sqlite3.Error) as exc:
        msg = str(exc) if isinstance(exc, ValueError) and not isinstance(exc, json.JSONDecodeError) else '请检查输入或本机观察库'
        print(encode(dict(ok=False,error=msg)),file=sys.stderr)
        raise SystemExit(1)
