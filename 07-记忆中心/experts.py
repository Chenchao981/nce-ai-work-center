"""本机专家质量记录与隔离对照，不安装技能，不调用模型或访问正式业务数据。"""
import argparse
from collections import defaultdict
from difflib import unified_diff
from hashlib import sha256
import json
from math import isfinite
import os
from pathlib import Path
import random
import re
from secrets import token_hex
import sqlite3
import sys

from case_drafts import clean
from expert_trials import ROLES, CAUSES, KINDS, compare, metrics, suggestions
from memory import ROOT, SECRET, Store, as_id, check, connection, digest, now, norm

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS work_records(
       id INTEGER PRIMARY KEY, payload TEXT NOT NULL, fingerprint TEXT UNIQUE NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS trials(
       id INTEGER PRIMARY KEY, version TEXT UNIQUE NOT NULL, payload TEXT NOT NULL,
       skill_a BLOB NOT NULL, skill_b BLOB NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS slots(
       token TEXT PRIMARY KEY, blind TEXT UNIQUE NOT NULL, trial INTEGER NOT NULL REFERENCES trials(id),
       arm TEXT NOT NULL, qid TEXT NOT NULL, round INTEGER NOT NULL, sequence INTEGER NOT NULL,
       UNIQUE(trial,arm,qid,round), UNIQUE(trial,sequence))""",
    """CREATE TABLE IF NOT EXISTS answers(
       token TEXT PRIMARY KEY REFERENCES slots(token), answer TEXT NOT NULL,
       seconds REAL, calls INTEGER, status TEXT NOT NULL, at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS scores(
       blind TEXT NOT NULL REFERENCES slots(blind), reviewer TEXT NOT NULL, reviewer_key TEXT NOT NULL,
       score INTEGER NOT NULL, critical INTEGER NOT NULL, evidence TEXT NOT NULL, review_seconds REAL,
       at TEXT NOT NULL, PRIMARY KEY(blind, reviewer_key))""",
)
TABLES=('work_records','trials','slots','answers','scores')
LOCKS=tuple(f"""CREATE TRIGGER IF NOT EXISTS {name}_{op} BEFORE {op} ON {name}
                 BEGIN SELECT RAISE(ABORT,'记录只允许追加'); END""" for name in TABLES for op in ('UPDATE','DELETE'))


def encoded(data):
    return json.dumps(data,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(',',':'))


def hash_value(data):
    return sha256(data if isinstance(data,bytes) else encoded(data).encode()).hexdigest()


def text(d,key,limit=120,optional=False):
    value=clean(d.get(key,''),limit)
    check(optional or value, '缺少 '+key)
    return value


def validate(d,keys):
    check(isinstance(d,dict) and set(d)<=set(keys.split()),'包含不支持的字段')


def number(d,key,integer=False):
    value=d.get(key)
    if value is not None:
        check((type(value) is int or (not integer and type(value) is float))
              and 0<=value<=10**9 and isfinite(value),key+' 须为有效的非负数')
    return value


def grade(d,allow_missing=False):
    score=d.get('score')
    critical=d.get('critical',False)
    check((score is None and allow_missing) or (type(score) is int and score in (0,1,2)), '仅支持 0、1、2 分')
    check(type(critical) is bool and (not critical or score==0),'重大错误须计 0 分')
    return score,critical


def common(d):
    check(d.get('role') in tuple(ROLES),'未知角色')
    out=dict(role=d['role'],actor=text(d,'actor',80),evidence=text(d,'evidence',500))
    for k in ('model','reasoning','materials'):
        out[k]=text(d,k,500,d['op']=='expert_record') or '未记录'
    return out


def dispatch(value):
    if value is None:
        return None
    if isinstance(value,str):
        return clean(value,120) or None
    check(isinstance(value,list) and all(v in tuple(ROLES)[:-1] for v in value),'调度角色无效')
    return ','.join(sorted(set(value)))


def pending_fields(d):
    result={}
    for k in ('should_call','actual_call'):
        result[k]=dispatch(d.get(k))
    for k in ('returned','included'):
        check(d.get(k) is None or type(d[k]) is bool, '调度状态无效')
        result[k]=d.get(k)
    return result


def questions_of(d):
    items=d.get('questions')
    check(isinstance(items,list) and 1<=len(items)<=50,'题单需提供 1 到 50 道题')
    questions=[]
    for q in items:
        validate(q,'id family prompt rubric kind')
        item={k:text(q,k,n) for k,n in [('id',40),('family',80),('prompt',2000),('rubric',1200),('kind',12)]}
        check(item['kind'] in KINDS,'场景分类无效')
        questions.append(item)
    for key in ('id','prompt'):
        check(len({re.sub(r'\s+','',norm(q[key])) for q in questions})==len(items),'题号或题面重复')
    return questions


def timestamp():
    return now().isoformat(timespec='seconds')


def profile(skill,root):
    installed=root/skill/'SKILL.md'
    template=ROOT.parent/'codex'/'skills'/skill/'SKILL.md'
    snapshot=ROOT.parent/'06-维护'/'安装快照'/'skills'/skill/'SKILL.md'
    def fingerprint(p):
        try:
            return digest(p) if p.is_file() and not p.is_symlink() else ''
        except OSError:
            return ''
    info=dict(skill=skill,skill_hash=fingerprint(installed),template_hash=fingerprint(template),
              snapshot_hash=fingerprint(snapshot))
    info['snapshot_match']=info['skill_hash']==info['snapshot_hash'] if info['snapshot_hash'] else None
    info['template_match']=None
    if info['template_hash'] and info['skill_hash']:
        body=installed.read_text(encoding='utf-8-sig')
        for path,key in [(root.parent,'{{CODEX_HOME}}'),(ROOT.parent,'{{WORK_CENTER}}'),
                         (ROOT.parent.parent/'新洁能成本计算逻辑','{{COST_DIR}}')]:
            body=body.replace(str(path),key)
        info['template_match']=template.read_text(encoding='utf-8-sig')==body
    return info


def summary_question_map(trial):
    return {q['id']:q for q in trial['questions']}


class Experts:
    def __init__(self,store,skills=None):
        p=store.path
        self.path=p.with_name('experts.db' if p.name.lower()=='memory.db' else p.name+'.experts.db')
        self.skills=Path(skills) if skills else Path(os.getenv('CODEX_HOME') or Path.home()/'.codex')/'skills'

    def _record(self,con,d):
        validate(d,'op role actor evidence model reasoning materials scope family kind score critical '
                 'status cause issue corrections seconds calls review_seconds should_call actual_call returned included')
        item=common(d)
        score,critical=grade(d,True)
        check(d.get('kind') in KINDS and d.get('status') in ('已返回','失败','未测'),'场景或状态无效')
        check(d['status']=='已返回' or score is None,'未返回的样本不得评分')
        cause=d.get('cause','无')
        check(cause in tuple(CAUSES),'未知归因')
        item.update(kind=d['kind'],score=score,critical=critical,status=d['status'],
                    scope=text(d,'scope',80),family=text(d,'family',100),
                    cause=cause,issue=text(d,'issue',500,True))
        if cause not in ('无','待查'):
            check(item['issue'],'归因时请填写问题摘要')
        item.update({k:number(d,k,k in ('corrections','calls')) for k in ('corrections','calls','seconds','review_seconds')})
        if item['role']=='S':
            item.update(pending_fields(d))
        info=profile(ROLES[item['role']][1],self.skills)
        item.update(skill_hash=info['skill_hash'])
        key=hash_value(item)
        existing=con.execute('SELECT id FROM work_records WHERE fingerprint=?',(key,)).fetchone()
        if existing:
            return existing[0]
        item['created_at']=timestamp()
        return con.execute('INSERT INTO work_records(payload,fingerprint) VALUES(?,?)',(encoded(item),key)).lastrowid

    def _trial(self,con,d):
        validate(d,'op role title model reasoning materials permissions actor rule reason evidence repeats questions')
        trial=common(d)
        check(type(d.get('repeats')) is int and 1<=d['repeats']<=10,'重复次数应在 1 到 10 次之间')
        trial.update(title=text(d,'title',120),permissions=text(d,'permissions',500),
                     reason=text(d,'reason',500),rule=text(d,'rule',500),repeats=d['repeats'],
                     questions=questions_of(d))
        check(len(trial['rule'].splitlines())==1 and not re.search(r'[<>\x00-\x1f]|^#',trial['rule']),
              '一次只能增加一项单行工作要求')
        info=profile(ROLES[trial['role']][1],self.skills)
        check(info['skill_hash'],'当前技能缺失，不能建立对照')
        a=(self.skills/info['skill']/'SKILL.md').read_bytes()
        check(hash_value(a)==info['skill_hash'],'当前技能已变化，请重新核对')
        old=a.decode('utf-8-sig').replace('\r\n','\n')
        check(not SECRET.search(old),'技能疑似含凭据，不可导出')
        check(trial['rule'] not in old,'新增要求已包含在现行技能中')
        candidate=old.rstrip()+'\n\n## 试验补充\n\n'+trial['rule']+'\n'
        b=candidate.encode()
        trial.update(skill=info['skill'],hash_a=info['skill_hash'],hash_b=hash_value(b),
                     template_hash=info['template_hash'],snapshot_hash=info['snapshot_hash'],
                     diff='\n'.join(unified_diff(old.splitlines(),candidate.splitlines(),
                         fromfile='A/SKILL.md',tofile='B/SKILL.md',n=0,lineterm='')))
        version=hash_value(trial)
        existing=con.execute('SELECT id FROM trials WHERE version=?',(version,)).fetchone()
        if existing:
            return existing[0]
        root=self.path.parent/'专家试验'
        check(not root.is_symlink() and root.resolve().parent==self.path.parent.resolve(),'隔离目录不安全')
        folder_key=token_hex(12)
        folder=root/folder_key
        folder.mkdir(parents=True,exist_ok=False)
        for name,content in (('A',a),('B',b)):
            path=folder/name/info['skill']/'SKILL.md'
            path.parent.mkdir(parents=True)
            with path.open('xb') as f:
                f.write(content)
        trial.update(created_at=timestamp(),folder='专家试验/'+folder_key,folder_key=folder_key,
                     version=version)
        key=con.execute('INSERT INTO trials(version,payload,skill_a,skill_b) VALUES(?,?,?,?)',
                        (version,encoded(trial),a,b)).lastrowid
        slots=[(q['id'],i,arm) for q in trial['questions'] for i in range(1,d['repeats']+1) for arm in ('A','B')]
        random.SystemRandom().shuffle(slots)
        con.executemany('INSERT INTO slots(token,blind,trial,arm,qid,round,sequence) VALUES(?,?,?,?,?,?,?)',
                        [(token_hex(16),token_hex(16),key,arm,qid,i,seq) for seq,(qid,i,arm) in enumerate(slots)])
        return key

    @staticmethod
    def _fetch(con,key):
        row=con.execute('SELECT * FROM trials WHERE id=?',(as_id(key),)).fetchone()
        check(row,'试验不存在')
        trial=json.loads(row['payload'])
        trial['id']=key
        check(all(hash_value(row['skill_'+arm])==trial['hash_'+arm] for arm in ('a','b')),
              '冻结版本不完整，请核对原始快照')
        return trial,row

    def _same(self,trial):
        info=profile(trial['skill'],self.skills)
        return bool(trial['hash_a']==info['skill_hash'] and
                    trial['snapshot_hash']==info['snapshot_hash'] and trial['template_hash']==info['template_hash'])

    @staticmethod
    def _ready(con,key):
        check(not con.execute('''SELECT 1 FROM slots s LEFT JOIN answers a ON s.token=a.token
                                 WHERE s.trial=? AND a.token IS NULL''',(key,)).fetchone(),'全部作答登记后才能盲评')

    def _submit(self,con,d):
        grading=d['op']=='expert_scores'
        validate(d,'op id reviewer rows' if grading else 'op id rows')
        trial,_=self._fetch(con,d.get('id'))
        check(self._same(trial),'本机技能、模板或快照已变化，须建立新试验')
        rows=d.get('rows')
        check(isinstance(rows,list) and 1<=len(rows)<=1000,'请提供有效的登记行')
        if grading:
            self._ready(con,d['id'])
            reviewer=text(d,'reviewer',80)
            check(norm(reviewer)!=norm(trial['actor']),'请交独立评审者匿名评分')
        for row in rows:
            validate(row,'token score critical evidence review_seconds' if grading else 'token answer seconds calls status')
            token=row.get('token')
            check(isinstance(token,str) and re.fullmatch('[0-9a-f]{32}',token),'试验凭据无效')
            column='blind' if grading else 'token'
            check(con.execute(f'SELECT 1 FROM slots WHERE trial=? AND {column}=?',(d['id'],token)).fetchone(),
                  '凭据与试验或阶段不一致')
            if grading:
                score,critical=grade(row)
                if score:
                    status=con.execute('SELECT a.status FROM answers a JOIN slots s ON s.token=a.token WHERE s.blind=?',
                                       (token,)).fetchone()[0]
                    check(status=='已返回','执行失败不可登记正分')
                con.execute('INSERT INTO scores VALUES(?,?,?,?,?,?,?,?)',
                            (token,reviewer,norm(reviewer),score,critical,text(row,'evidence',500),
                             number(row,'review_seconds'),timestamp()))
            else:
                status=row.get('status','已返回')
                check(status in ('已返回','失败'),'返回状态无效')
                con.execute('INSERT INTO answers VALUES(?,?,?,?,?,?)',
                            (token,text(row,'answer',2000),number(row,'seconds'),number(row,'calls',True),status,timestamp()))
        return d['id']

    def change(self,d):
        check(isinstance(d,dict) and d.get('op') in ('expert_record','expert_trial','expert_answers','expert_scores'),
              '无效的专家操作')
        with connection(self.path) as con:
            con.execute('BEGIN IMMEDIATE')
            for ddl in SCHEMA+LOCKS:
                con.execute(ddl)
            try:
                if d['op']=='expert_record':
                    key=self._record(con,d)
                elif d['op']=='expert_trial':
                    key=self._trial(con,d)
                else:
                    key=self._submit(con,d)
            except sqlite3.IntegrityError as exc:
                raise ValueError('请勿重复提交同一作答或评分') from exc
        return dict(ok=True,id=key)

    def _read(self):
        check(self.path.is_file() and self.path.stat().st_size>0,'试验不存在')
        return connection(self.path,True)

    def packet(self,key):
        """仅交运行者。作答者只应收到本题题面、冻结技能及已准许的材料。"""
        with self._read() as con:
            con.execute('BEGIN')
            trial,row=self._fetch(con,key)
            check(self._same(trial),'本机技能或核对依据已变化')
            questions=summary_question_map(trial)
            result=[]
            for slot in con.execute('''SELECT s.* FROM slots s LEFT JOIN answers a ON a.token=s.token
                          WHERE s.trial=? AND a.token IS NULL ORDER BY s.sequence''',(key,)):
                arm=slot['arm'].lower()
                result.append(dict(token=slot['token'],arm=slot['arm'],round=slot['round'],qid=slot['qid'],
                    prompt=questions[slot['qid']]['prompt'],skill_hash=trial['hash_'+arm],
                    skill=row['skill_'+arm].decode('utf-8-sig')))
            return result

    def blind(self,key,reviewer=None):
        """匿名码与作答码分别生成，不暴露作答顺序、人员、题号、耗时、版本和已有分数。"""
        with self._read() as con:
            con.execute('BEGIN')
            trial,_=self._fetch(con,key)
            self._ready(con,key)
            questions=summary_question_map(trial)
            result=[]
            if reviewer is not None:
                reviewer=norm(clean(reviewer,80))
                check(reviewer and reviewer!=norm(trial['actor']),'请指定独立评审者')
            for r in con.execute('''SELECT s.blind,s.qid,a.answer FROM slots s JOIN answers a ON s.token=a.token
                            WHERE s.trial=? AND NOT EXISTS (SELECT 1 FROM scores sc
                            WHERE sc.blind=s.blind AND sc.reviewer_key=?) ORDER BY s.blind''',(key,reviewer)):
                q=questions[r['qid']]
                result.append(dict(token=r['blind'],prompt=q['prompt'],answer=r['answer'],rubric=q['rubric']))
            return result

    def _summary(self,con,key,detail):
        trial,_=self._fetch(con,key)
        questions=summary_question_map(trial)
        slots=[]
        for row in con.execute('''SELECT s.*,a.seconds,a.calls,a.status FROM slots s
                             LEFT JOIN answers a ON s.token=a.token WHERE s.trial=?''',(key,)):
            q=questions[row['qid']]
            slots.append(dict(row,kind=q['kind'],family=q['family']))
        grades=defaultdict(list)
        for row in con.execute('SELECT scores.* FROM scores JOIN slots USING(blind) WHERE trial=?',(key,)):
            grades[row['blind']].append(dict(row))
        return compare(trial,slots,grades,self._same(trial),detail)

    def detail(self,key):
        with self._read() as con:
            con.execute('BEGIN')
            return self._summary(con,key,True)

    def data(self):
        records=defaultdict(list)
        trials=[]
        if self.path.is_file() and self.path.stat().st_size:
            with self._read() as con:
                con.execute('BEGIN')
                for row in con.execute('SELECT * FROM work_records ORDER BY id DESC'):
                    item=json.loads(row['payload'])
                    records[item['role']].append(dict(item,id=row['id']))
                trials=[self._summary(con,row['id'],False) for row in con.execute('SELECT id FROM trials ORDER BY id DESC')]
        roles=[]
        for role,(name,skill,_) in ROLES.items():
            rows=records[role]
            versions=defaultdict(list)
            for r in rows:
                versions[(r['model'],r['reasoning'],r['skill_hash'])].append(r)
            groups=[dict(model=k[0],reasoning=k[1],skill_hash=k[2],metrics=metrics(items))
                    for k,items in versions.items()]
            roles.append(dict(role=role,name=name,records=rows,metrics=metrics(rows),versions=groups,
                              suggestions=suggestions(role,rows),**profile(skill,self.skills)))
        return dict(roles=roles,trials=trials)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest='op',required=True)
    for op in ('list','detail','packet','blind','change'):
        action=commands.add_parser(op)
        if op in ('detail','packet','blind'):
            action.add_argument('id',type=int)
        if op=='blind':
            action.add_argument('--reviewer')
    args=parser.parse_args()
    experts=Experts(Store(create=False))
    if args.op=='list':
        return experts.data()
    if args.op=='change':
        return experts.change(json.loads(sys.stdin.buffer.read().decode('utf-8-sig')))
    if args.op=='blind':
        return experts.blind(args.id,args.reviewer)
    if args.op=='packet':
        return experts.packet(args.id)
    return experts.detail(args.id)


if __name__=='__main__':
    try:
        print(json.dumps(main(),ensure_ascii=False,indent=2))
    except (ValueError,sqlite3.Error,OSError) as exc:
        print(json.dumps(dict(error=str(exc)),ensure_ascii=False))
        sys.exit(2)
