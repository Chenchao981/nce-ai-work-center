"""独立案例草稿。无评分、执行、审批、正式记忆写入或外发入口。"""
import json
import re
from uuid import UUID

from candidates import Inbox, PROJECTS, PRIVATE, pack, stamp
from memory import SECRET, as_id, check, connection, norm, verify

KINDS={'original':'原始反例','variant':'独立变体','normal':'正常对照'}
LABELS={'phenomenon':'现象','reason':'原因','conditions':'适用条件',
        'basis':'正确依据','output':'受影响输出','severity':'严重程度'}
ACTIONS={'keep':'维持原结论','supplement':'补充依据','exception':'限定例外','replace':'替代原规则'}
ISSUES={'conditional':'适用条件不同','opposite':'同主题处理口径不一致',
        'historical':'历史口径被再次引用','insufficient':'适用条件或依据不完整'}
FIELDS={'scope','actor','thread_id','turn_id','record_id','samples',*LABELS}
SCHEMA="""
CREATE TABLE IF NOT EXISTS drafts(
 id INTEGER PRIMARY KEY, previous_id INTEGER UNIQUE REFERENCES drafts(id),
 version INTEGER NOT NULL CHECK(version>0), created_at TEXT NOT NULL,
 conflict_id INTEGER, decision_id INTEGER, payload TEXT NOT NULL,
 CHECK((previous_id IS NULL)=(version=1))
);
CREATE UNIQUE INDEX IF NOT EXISTS origin ON drafts(decision_id) WHERE previous_id IS NULL;
CREATE TRIGGER IF NOT EXISTS drafts_no_update BEFORE UPDATE ON drafts
 BEGIN SELECT RAISE(ABORT,'草稿只可追加修订'); END;
CREATE TRIGGER IF NOT EXISTS drafts_no_delete BEFORE DELETE ON drafts
 BEGIN SELECT RAISE(ABORT,'草稿保留历史'); END;
"""
SELECT="""SELECT d.*, NOT EXISTS(SELECT 1 FROM drafts n WHERE n.previous_id=d.id) AS current
          FROM drafts d"""
ADDRESS=re.compile(r'https?://|[a-z]:[\\/]|\\\\|(?<!\d)(?:\d{1,3}\.){3}\d{1,3}(?!\d)',re.I)


def clean(value,limit=600):
    check(isinstance(value,str) and len(value)<=limit and '\x00' not in value,'草稿字段格式错误或过长')
    key=norm(value)
    check(not (SECRET.search(key) or PRIVATE.search(key) or ADDRESS.search(key)),
          '疑似含个人信息、凭据或地址，请先脱敏')
    return value.strip()


def masked(value):
    # 自动提取不复制正式正文、原始对话、文件位置、凭据或人员信息。
    try:
        return clean(value)
    except ValueError:
        return ''


def unpack(row):
    data=dict(row)
    data.update(json.loads(data.pop('payload')))
    data['current']=bool(data['current'])
    return data


def samples_of(values,old):
    check(isinstance(values,dict) and set(values)<=KINDS.keys(),'仅支持原始反例、独立变体、正常对照')
    result={}
    for kind in KINDS:
        fields=values.get(kind,{})
        check(isinstance(fields,dict) and set(fields)<={'input','expected'},'样本仅允许输入和预期')
        prior=old.get(kind,{})
        result[kind]={name:clean(fields.get(name,prior.get(name,''))) for name in ('input','expected')}
    return result


def gaps(data):
    missing=[label for k,label in LABELS.items() if not data[k] or data[k]=='待评估']
    if not data['thread_id']:
        missing.append('原始线程与轮次')
    seen=set()
    for kind,label in KINDS.items():
        item=data['samples'][kind]
        if not item['input']:
            missing.append(label+'输入')
        elif norm(item['input']) in seen:
            missing.append(label+'需独立输入')
        if not item['expected']:
            missing.append(label+'预期')
        seen.add(norm(item['input']))
    return missing


class Drafts:
    def __init__(self,store):
        self.store=store
        p=store.path
        self.path=p.with_name('case_drafts.db' if p.name.lower()=='memory.db' else p.name+'.case_drafts.db')

    def records(self,history=False):
        if not self.path.exists():
            return []
        with connection(self.path,True) as con:
            return [unpack(r) for r in con.execute(SELECT+' WHERE (? OR current) ORDER BY d.id DESC',(history,))]

    def version(self,record_id,scope):
        if record_id is None:
            return None
        with connection(self.store.path,True) as con:
            verify(con)
            row=con.execute('SELECT scope,version FROM records WHERE id=?',(as_id(record_id),)).fetchone()
            check(row and norm(row['scope'])==norm(scope),'关联记忆不存在或不属于本项目')
            return row['version']

    def append(self,con,d,previous=None,origin=None):
        old=previous or {}
        origin=origin or old
        data={key:d.get(key,old.get(key,'')) for key in FIELDS-{'samples'}}
        data['actor']=clean(d.get('actor'),80)
        check(data['actor'],'请填写操作人')
        check(data['scope'] in PROJECTS and (not old or old['scope']==data['scope']),'项目未知或变更了适用范围')
        for key in LABELS:
            data[key]=clean(data[key])
        check(data['phenomenon'],'请填写问题现象')
        check(data['severity'] in ('高','中','低') or
              (data['severity']=='待评估' and origin.get('decision_id')),'请选择严重程度')
        for key in ('thread_id','turn_id'):
            value=data[key]
            check(isinstance(value,str) and (not value or
                  (re.fullmatch(r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}',value) and UUID(value).int)),
                  '无效的 Codex 线程或轮次编号')
            data[key]=value.lower()
        check(bool(data['thread_id'])==bool(data['turn_id']),'原始线程和轮次须成对提供')
        if old and old['thread_id']:
            check(all(data[k]==old[k] for k in ('thread_id','turn_id')),'不可更换原始线程或轮次')
        data['record_id']=d.get('record_id',old.get('record_id'))
        if old and old['decision_id'] and old['record_id'] is not None:
            check(old['record_id']==data['record_id'],'不可更换裁决关联的正式编号')
        data['record_version']=self.version(data['record_id'],data['scope'])
        data['basis_id']=origin.get('basis_id')
        data['action']=origin.get('action')
        data['samples']=samples_of(d.get('samples',{}),old.get('samples',{}))
        data['missing']=gaps(data)
        data['state']='缺依据' if data['missing'] else '待复核'
        version=old.get('version',0)+1
        cur=con.execute("""INSERT INTO drafts(previous_id,version,created_at,conflict_id,decision_id,payload)
                           VALUES(?,?,?,?,?,?)""",(old.get('id'),version,stamp(),origin.get('conflict_id'),
                                                   origin.get('decision_id'),pack(data)))
        return dict(ok=True,id=cur.lastrowid,version=version,state=data['state'])

    def create(self,d):
        check(isinstance(d,dict) and d.get('op') in ('create_draft','revise_draft'),'无效的草稿操作')
        revise=d['op']=='revise_draft'
        allowed=FIELDS|{'op'}|({'id'} if revise else set())
        check(set(d)<=allowed,'草稿字段不受支持')
        if revise:
            check(self.path.is_file(),'草稿库不存在')
        with connection(self.path) as con:
            con.executescript(SCHEMA)
            con.execute('BEGIN IMMEDIATE')
            old=None
            if revise:
                row=con.execute(SELECT+' WHERE d.id=? AND current',(as_id(d.get('id')),)).fetchone()
                check(row,'草稿不存在或已有更新版本，请刷新')
                old=unpack(row)
            return self.append(con,d,previous=old)

    def sync(self):
        resolved=[r for r in Inbox(self.store).conflicts() if r['state']=='resolved']
        ids=[]
        if not resolved:
            return dict(ok=True,created=0,ids=ids)
        with connection(self.path) as con:
            con.executescript(SCHEMA)
            con.execute('BEGIN IMMEDIATE')
            for r in resolved:
                decision=r['actions'][-1]
                check(decision['action'] in ACTIONS,'裁决状态异常，请先复核')
                if con.execute('SELECT 1 FROM drafts WHERE decision_id=?',(decision['id'],)).fetchone():
                    continue
                right=r['right']
                conditions='、'.join(k+'='+v for k,v in right['conditions'].items())
                if decision.get('condition'):
                    conditions+=' '+decision['condition']
                topic=masked(r['topic']) or '主题待核'
                basis=f"D{r['id']} 第 {decision['id']} 号裁决，{ACTIONS[decision['action']]}"
                item=dict(scope=right['scope'],actor='本机裁决同步',record_id=decision['record_id'],
                          thread_id=right['thread_id'],turn_id=right['turn_id'],
                          phenomenon=topic+' · '+ISSUES[r['kind']],conditions=masked(conditions),
                          basis=basis,severity='待评估')
                origin=dict(decision_id=decision['id'],conflict_id=r['id'],action=decision['action'],
                            basis_id=decision['basis_id'])
                ids.append(self.append(con,item,origin=origin)['id'])
        return dict(ok=True,created=len(ids),ids=ids)
