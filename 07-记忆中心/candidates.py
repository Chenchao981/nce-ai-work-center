"""本地候选队列。只接收经筛选的摘要，CLI 不能批准入库。"""
import argparse
import hashlib
import json
import re
import sqlite3
import sys
from contextlib import contextmanager
from datetime import date
from uuid import UUID, uuid4

from memory import (Store, as_id, check, connection, field, norm, now, verify, SECRET,
                    identity, inbox_path, status_of)

PROJECTS = ('AI工作中心', 'DataStudio', 'PYMS', '仓库标签自动化', '运营分析agent',
            'caoxiao-excel', 'cp_data_ansys', 'data_IGBT_multiple')
FIELDS = 'scope layer topic title body source event_date thread_id turn_id'.split()
PRIVATE = re.compile(
    r'[\w.+-]+@[\w.-]+\.\w+|(?<!\d)(?:\+?86[ -]?)?1[3-9](?:[ -]?\d){9}(?!\d)|'
    r'(?<!\d)(?:\+?86[ -]?)?0\d{2,3}[ -]?\d{7,8}(?!\d)|'
    r'(?:身份证(?:号码?)?|银行卡(?:号码?)?|信用卡(?:号码?)?|验证码|动态码|OTP)[\s:为是=-]*\d{3,}|'
    r'(?<!\d)(?:\d[ -]?){15,18}[\dx](?!\d)|'
    r'(?:密码|口令|私钥|密钥|token|secret|password|passwd|pwd|api[_-]?key)(?:\s+|\s*[为是:=]\s*)\S|'
    r'gh[pousr]_[a-z0-9]+|github_pat_\w+|://[^/\s]+:[^/\s]+@',re.I)
SCHEMA = """
CREATE TABLE IF NOT EXISTS candidates(
 id INTEGER PRIMARY KEY, ticket TEXT NOT NULL UNIQUE,
 scope TEXT NOT NULL, layer TEXT NOT NULL, topic TEXT NOT NULL, title TEXT NOT NULL,
 body TEXT NOT NULL, source TEXT NOT NULL, event_date TEXT NOT NULL,
 thread_id TEXT NOT NULL, turn_id TEXT NOT NULL, created_at TEXT NOT NULL,
 topic_key TEXT NOT NULL, body_key TEXT NOT NULL,
 state TEXT NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','accepted','ignored')),
 actor TEXT, reason TEXT, reviewed_at TEXT, record_id INTEGER,
 conditions TEXT NOT NULL DEFAULT '{}'
);
CREATE UNIQUE INDEX IF NOT EXISTS one_pending ON candidates(scope,layer,topic_key) WHERE state='pending';
CREATE TABLE IF NOT EXISTS conflicts(
 id INTEGER PRIMARY KEY, identity TEXT NOT NULL, state TEXT NOT NULL CHECK(state IN ('open','waiting','resolved')),
 kind TEXT NOT NULL, candidate_id INTEGER REFERENCES candidates(id), record_id INTEGER, history_id INTEGER,
 original TEXT NOT NULL, feedback TEXT NOT NULL, conditions TEXT NOT NULL, missing TEXT NOT NULL,
 created_at TEXT NOT NULL, content_key TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS conflict_identity ON conflicts(identity,state);
CREATE TABLE IF NOT EXISTS evidence(
 id INTEGER PRIMARY KEY, identity TEXT NOT NULL, candidate_id INTEGER REFERENCES candidates(id),
 record_id INTEGER, conflict_id INTEGER REFERENCES conflicts(id),
 fingerprint TEXT NOT NULL UNIQUE, item TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS evidence_identity ON evidence(identity);
CREATE TABLE IF NOT EXISTS decisions(
 id INTEGER PRIMARY KEY, conflict_id INTEGER NOT NULL REFERENCES conflicts(id),
 action TEXT NOT NULL, actor TEXT NOT NULL, reason TEXT NOT NULL, at TEXT NOT NULL, record_id INTEGER,
 basis_id INTEGER, details TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS lock_decisions_update BEFORE UPDATE ON decisions
 BEGIN SELECT RAISE(ABORT,'裁决历史只可追加'); END;
CREATE TRIGGER IF NOT EXISTS lock_decisions_delete BEFORE DELETE ON decisions
 BEGIN SELECT RAISE(ABORT,'裁决历史只可追加'); END;
CREATE TRIGGER IF NOT EXISTS lock_evidence_update BEFORE UPDATE ON evidence
 BEGIN SELECT RAISE(ABORT,'依据只可追加'); END;
CREATE TRIGGER IF NOT EXISTS lock_evidence_delete BEFORE DELETE ON evidence
 BEGIN SELECT RAISE(ABORT,'依据只可追加'); END;
"""

def safe_text(item,key):
    value=field(item,key)
    text=norm(value)
    check(not PRIVATE.search(text) and not SECRET.search(text),'疑似含个人信息或凭据，请先脱敏')
    return value

def validate(d):
    check(isinstance(d,dict) and set(d)-{'conditions','target_id','missing'}==set(FIELDS),'候选字段不完整或包含额外数据')
    item={k:safe_text(d,k) for k in ('scope','topic','title','body','source')}
    check(item['scope'] in PROJECTS,'仅支持指定项目，不能写入公共范围')
    check(len(item['body'])<=1000 and len(item['source'])<=300,'请缩短正文或来源摘要')
    check(d['layer'] in ('L3','L4','L6'),'候选只支持 L3、L4、L6')
    item['layer']=d['layer']
    day=d['event_date']
    check(isinstance(day,str) and re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}',day)
          and date.fromisoformat(day)<=now().date(),'候选日期无效')
    item['event_date']=day
    for name in ('thread_id','turn_id'):
        value=d[name]
        check(isinstance(value,str) and re.fullmatch(r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}',value)
              and UUID(value).int,'须提供有效的线程和轮次编号')
        item[name]=value.lower()
    conditions=d.get('conditions',{})
    missing=d.get('missing',[])
    check(isinstance(conditions,dict) and len(conditions)<=12 and isinstance(missing,list) and len(missing)<=12,
          '适用条件或待补证列表无效')
    def clean(value):
        value=safe_text({'topic':value},'topic')
        check(len(value)<=60 and '\n' not in value,'请精简适用条件')
        return value
    item['conditions']={clean(k):clean(v) for k,v in conditions.items()}
    check(len(item['conditions'])==len(conditions) and len(pack(item['conditions']))<=400,'请精简适用条件')
    item['missing']=sorted({clean(v) for v in missing})
    if 'target_id' in d:
        item['target_id']=as_id(d['target_id'])
    return item

def body_key(text):
    return ' '.join(norm(text).split())

def pack(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'))

def fingerprint(value):
    return hashlib.sha256(pack(value).encode('utf-8')).hexdigest()

def stamp():
    return now().isoformat(timespec='seconds')

def key_for(item):
    return identity(item['layer'],item['scope'],item['topic'])

def same_object(left,right):
    return left['layer']==right['layer'] and norm(left['scope'])==norm(right['scope'])

def content(item):
    return fingerprint([body_key(item['body']),{norm(k):norm(v) for k,v in item['conditions'].items()},
                        item.get('missing',[])])

def source_key(item):
    return fingerprint([key_for(item),item['thread_id'],item['turn_id'],content(item),item.get('target_id')])

def candidate(row):
    result={k:row[k] for k in row.keys() if k not in ('body_key','topic_key')}
    result['conditions']=json.loads(result.get('conditions','{}'))
    return result

def snapshot(row):
    return {k:v for k,v in row.items() if k in FIELDS+['id','conditions','status','version','source_hash','source_path','raw_body']}

def formal(con,row):
    item=dict(row)
    item.update(conditions={},thread_id='',turn_id='')
    # 正式来源不做文本推断，只复用明确入库的结构化条件。
    original=con.execute('SELECT * FROM inbox.candidates WHERE record_id=?',(row['id'],)).fetchone()
    if original:
        item['raw_body']=original['body']
        for k in ('thread_id','turn_id','conditions'):
            item[k]=candidate(original)[k]
    decision=con.execute("""SELECT c.feedback,d.details FROM inbox.decisions d
        JOIN inbox.conflicts c ON c.id=d.conflict_id WHERE d.record_id=?
        AND d.action IN ('replace','exception')""",(row['id'],)).fetchone()
    if decision:
        feedback=json.loads(decision['feedback'])
        item['raw_body']=feedback['body']
        for k in ('thread_id','turn_id','conditions'):
            item[k]=feedback[k]
        extra=json.loads(decision['details']).get('condition')
        if extra:
            item['conditions']['例外']=extra
    return snapshot(item)

def matches_body(left,item):
    body=body_key(item['body'])
    return body in (body_key(left['body']),body_key(left.get('raw_body',left['body'])))

def history_match(con,key,current,item):
    for row in con.execute('SELECT * FROM records WHERE identity=? ORDER BY id DESC',(key,)):
        if row['id']==current['id']:
            continue
        if matches_body(formal(con,row),item):
            return row['id']

def latest(con,key):
    return con.execute('SELECT * FROM timeline WHERE identity=? AND current=1',(key,)).fetchone()

UNKNOWN={'未知','不明','未提供','待核实','?','待确认'}

def alias_match(con,item):
    # 跨主题只对完全相同的正文查历史。条件已标明且不同的业务对象各自保存。
    for row in con.execute('SELECT * FROM records WHERE layer=? ORDER BY id DESC',(item['layer'],)):
        if not same_object(row,item):
            continue
        left=formal(con,row)
        if not matches_body(left,item):
            continue
        a,b=left['conditions'],item['conditions']
        if any(a[k] not in UNKNOWN and b[k] not in UNKNOWN and norm(a[k])!=norm(b[k])
               for k in a.keys() & b.keys()):
            continue
        return row

def conditions_diff(left,right):
    a,b=left['conditions'],right['conditions']
    return [f"{k}：{a.get(k,'未知')} → {b.get(k,'未知')}" for k in sorted(set(a)|set(b))
            if norm(a.get(k,''))!=norm(b.get(k,''))]

def classify(left,right,history_id):
    a,b=left['conditions'],right['conditions']
    missing=set(right.get('missing',[]))
    missing.update(k for k,v in b.items() if v in UNKNOWN)
    missing.update(k for k in a if k not in b or a[k] in UNKNOWN)
    missing.update('原规则'+k for k in b if k not in a and b[k] not in UNKNOWN)
    if history_id:
        kind='historical'
    elif missing:
        kind='insufficient'
    elif any(norm(a[k])!=norm(b[k]) for k in a.keys() & b.keys()):
        kind='conditional'
    else:
        kind='opposite'
    return kind,sorted(missing)

def register(con,key,item,candidate_id,record_id,conflict_id=None):
    con.execute("""INSERT INTO inbox.evidence
        (identity,candidate_id,record_id,conflict_id,fingerprint,item,created_at) VALUES(?,?,?,?,?,?,?)""",
        (key,candidate_id,record_id,conflict_id,source_key(item),pack(item),stamp()))

def add_formal(store,con,item,actor,reason,ref,*,old=None,topic=None,condition=None,related_id=None):
    saved=validate({k:item[k] for k in FIELDS+['conditions']})
    location=f"{ref} · Codex 线程 {saved.pop('thread_id')} · 轮次 {saved.pop('turn_id')}"
    conditions=saved.pop('conditions')
    saved.pop('missing')
    if conditions:
        saved['body']+='\n适用条件　'+'、'.join(k+'='+v for k,v in conditions.items())
    if condition:
        saved['body']+='\n限定例外　'+condition
    saved.update(op='add',actor=actor,reason=reason,status='已确认',source=saved['source']+'\n'+location)
    if old:
        saved.update(op='revise',id=old['id'],topic=old['topic'],scope=old['scope'])
    if topic:
        saved.update(topic=topic,related_id=related_id)
    record_id=store.append(con,saved)['id']
    row=con.execute('SELECT * FROM active WHERE id=?',(record_id,)).fetchone()
    check(row and all(row[k]==v for k,v in saved.items() if k not in ('op','id')),'入库回读不一致')
    return record_id

class Inbox:
    def __init__(self,store):
        self.store=store
        self.path=inbox_path(store.path)

    def migrate(self):
        # 先取得写锁再判断列版本，避免两个首次投递同时重建队列。
        with connection(self.path) as con:
            con.execute('BEGIN IMMEDIATE')
            columns=[r[1] for r in con.execute('PRAGMA table_info(candidates)')]
            upgrade=bool(columns and 'conditions' not in columns)
            if upgrade:
                con.execute('DROP INDEX IF EXISTS one_pending')
                con.execute('ALTER TABLE candidates RENAME TO candidates_v14')
            statement=''
            for line in SCHEMA.splitlines(True):
                statement+=line
                if sqlite3.complete_statement(statement):
                    con.execute(statement)
                    statement=''
            if upgrade:
                names=','.join(columns)
                con.execute(f'INSERT INTO candidates({names}) SELECT {names} FROM candidates_v14')
                con.execute('DROP TABLE candidates_v14')
                for row in con.execute('SELECT * FROM candidates'):
                    item=snapshot(candidate(row))
                    con.execute("""INSERT INTO evidence
                        (identity,candidate_id,record_id,fingerprint,item,created_at) VALUES(?,?,?,?,?,?)""",
                        (key_for(row),row['id'],row['record_id'],source_key(item),pack(item),row['created_at']))
            return dict(ok=True,upgraded=upgrade)

    @contextmanager
    def transaction(self,write=True):
        if write:
            self.migrate()
        with connection(self.store.path,not write) as con:
            verify(con)
            con.execute('ATTACH DATABASE ? AS inbox',
                        (str(self.path) if write else self.path.as_uri()+'?mode=ro',))
            if write:
                for schema in ('main','inbox'):
                    check(con.execute('PRAGMA '+schema+'.journal_mode').fetchone()[0] in
                          ('delete','truncate','persist'),'数据库日志模式不支持联合提交')
            con.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield con

    def propose(self,d):
        item=validate(d)
        with self.transaction() as con:
            key=key_for(item)
            target=item.get('target_id')
            if target:
                chosen=con.execute('SELECT * FROM records WHERE id=?',(target,)).fetchone()
                check(chosen and same_object(chosen,item),'目标不存在或不在同一项目和层级')
                key=chosen['identity']
            replay=con.execute('SELECT * FROM inbox.evidence WHERE fingerprint=?',(source_key(item),)).fetchone()
            current=latest(con,key)
            if replay:
                replay_current=latest(con,replay['identity'])
                ids=dict(latest_id=replay_current['id'] if replay_current else None,
                         history_id=history_match(con,replay['identity'],replay_current,item) if replay_current else None)
                if replay['conflict_id']:
                    return dict(ok=True,outcome='duplicate',id=replay['candidate_id'],
                                conflict_id=replay['conflict_id'],record_id=replay['record_id'],**ids)
                return dict(ok=True,outcome='existing' if replay_current else 'duplicate',id=replay['candidate_id'],
                            record_id=ids['latest_id'] or replay['record_id'],**ids)
            candidate_row=con.execute("""SELECT * FROM inbox.candidates WHERE scope=? AND layer=?
                AND topic_key=? AND state='pending'""",(item['scope'],item['layer'],json.loads(key)[2])).fetchone()
            body=body_key(item['body'])
            # 同轮次重复提交已采纳摘要时不通过切换层级重复入库。
            accepted=con.execute("""SELECT record_id FROM inbox.candidates WHERE scope=? AND layer<>? AND thread_id=?
                AND turn_id=? AND body_key=? AND state='accepted'""",
                (item['scope'],item['layer'],item['thread_id'],item['turn_id'],body)).fetchone()
            if accepted and not current and not candidate_row and not item['conditions'] and not target:
                return dict(ok=True,outcome='existing',id=None,record_id=accepted[0])
            if not current and not candidate_row:
                # 换标题后的旧版重现仍按原版本链处理。新项目、不同层级各自独立。
                match=alias_match(con,item)
                if match:
                    key=match['identity']
                    current=latest(con,key)
            if not current and not candidate_row:
                previous=con.execute("""SELECT * FROM inbox.candidates WHERE scope=? AND layer=? AND
                    ((body_key=? AND conditions=?) OR (state='ignored' AND topic_key=? AND thread_id=? AND turn_id=?))
                    ORDER BY id DESC LIMIT 1""",(item['scope'],item['layer'],body,pack(item['conditions']),
                                               norm(item['topic']),item['thread_id'],item['turn_id'])).fetchone()
                if previous:
                    register(con,key_for(previous),item,previous['id'],previous['record_id'])
                    return dict(ok=True,outcome='duplicate',id=previous['id'],state=previous['state'])
                params=dict(item,topic_key=norm(item['topic']),body_key=body,created_at=stamp(),
                            ticket=uuid4().hex,conditions=pack(item['conditions']))
                cid=con.execute("""INSERT INTO inbox.candidates
                    (scope,layer,topic,title,body,source,event_date,thread_id,turn_id,
                     topic_key,body_key,created_at,ticket,conditions) VALUES
                    (:scope,:layer,:topic,:title,:body,:source,:event_date,:thread_id,:turn_id,
                     :topic_key,:body_key,:created_at,:ticket,:conditions)""",params).lastrowid
                if not item['missing'] and not any(v in UNKNOWN for v in item['conditions'].values()):
                    register(con,key,item,cid,None)
                    return dict(ok=True,outcome='created',id=cid)
                candidate_row=con.execute('SELECT * FROM inbox.candidates WHERE id=?',(cid,)).fetchone()
            cid=candidate_row['id'] if candidate_row else None
            rid=current['id'] if current else None
            left=formal(con,current) if current else snapshot(candidate(candidate_row))
            history_id=None
            if current:
                history_id=history_match(con,key,current,item)
                if current['status']=='已失效' or (target and target!=rid):
                    history_id=history_id or target or rid
            kind,missing=classify(left,item,history_id)
            same=matches_body(left,item) and not conditions_diff(left,item)
            if same and current and current['status']!='已失效' and not target:
                history_id=None
            if same and not history_id and not missing:
                register(con,key,item,cid,rid)
                return dict(ok=True,outcome='existing' if current else 'duplicate',id=cid,record_id=rid)
            conflict=con.execute("""SELECT id FROM inbox.conflicts WHERE identity=? AND content_key=?
                    AND state!='resolved' ORDER BY id DESC LIMIT 1""",(key,content(item))).fetchone()
            if conflict:
                did=conflict[0]
                con.execute("UPDATE inbox.conflicts SET revision=revision+1,state='open' WHERE id=?",(did,))
            else:
                did=con.execute("""INSERT INTO inbox.conflicts
                    (identity,state,kind,candidate_id,record_id,history_id,original,feedback,
                     conditions,missing,created_at,content_key) VALUES(?,'open',?,?,?,?,?,?,?,?,?,?)""",
                    (key,kind,cid,rid,history_id,pack(left),pack(item),pack(item['conditions']),
                     pack(missing),stamp(),content(item))).lastrowid
            register(con,key,item,cid,rid,did)
            if cid:
                con.execute('UPDATE inbox.candidates SET ticket=? WHERE id=?',(uuid4().hex,cid))
            return dict(ok=True,outcome='conflict',id=cid,record_id=rid,conflict_id=did,kind=kind,
                        history_id=history_id,latest_id=rid)

    def records(self,scope=None,history=False):
        if not self.path.exists():
            return []
        with connection(self.path,True) as con:
            con.execute('BEGIN')
            modern=any(r[1]=='conditions' for r in con.execute('PRAGMA table_info(candidates)'))
            rows=con.execute("""SELECT * FROM candidates WHERE (? IS NULL OR scope=?)
                AND (? OR state='pending') ORDER BY id DESC""",(scope,scope,history)).fetchall()
            result=[]
            for row in rows:
                r=candidate(row)
                ids=[]
                evidence=[]
                if modern:
                    ids=[x[0] for x in con.execute("SELECT id FROM conflicts WHERE candidate_id=? AND state!='resolved'",(r['id'],))]
                    evidence=[json.loads(x[0]) for x in con.execute(
                        'SELECT item FROM evidence WHERE candidate_id=? AND conflict_id IS NULL ORDER BY id',(r['id'],))]
                r.update(conflict_ids=ids,frozen=bool(ids),evidence=evidence)
                result.append(r)
            return result

    @staticmethod
    def finish(con,cid,actor,reason,record_id):
        changed=con.execute("""UPDATE inbox.candidates SET state=?,actor=?,reason=?,reviewed_at=?,record_id=?
            WHERE id=? AND state='pending'""",('accepted' if record_id else 'ignored',actor,reason,stamp(),record_id,cid))
        check(changed.rowcount==1,'候选已处理，请刷新')

    def review(self,d):
        check(isinstance(d,dict) and set(d)=={'op','id','ticket','actor','reason'}
              and d['op'] in ('accept_candidate','ignore_candidate'),'无效的审核请求')
        actor=safe_text(d,'actor')
        reason=safe_text(d,'reason')
        key=as_id(d['id'])
        check(isinstance(d['ticket'],str) and self.path.is_file(),'候选队列不可用，请刷新')
        accept=d['op']=='accept_candidate'
        record_id=None
        if accept:
            self.store.backup_before_write()
        with self.transaction() as con:
            row=con.execute("SELECT * FROM inbox.candidates WHERE id=? AND ticket=? AND state='pending'",
                            (key,d['ticket'])).fetchone()
            check(row,'候选已处理或已变化，请刷新')
            check(not con.execute("SELECT 1 FROM inbox.conflicts WHERE candidate_id=? AND state!='resolved'",
                                  (key,)).fetchone(),'候选有未决冲突，请先裁决')
            if accept:
                item=candidate(row)
                check(not latest(con,key_for(item)) and not alias_match(con,item),
                      '已有相同主题或内容，请核对正式记录，候选仍待审')
                record_id=add_formal(self.store,con,item,actor,reason,f'候选 C{key}')
            self.finish(con,key,actor,reason,record_id)
        return dict(ok=True,id=record_id,candidate_id=key)

    @staticmethod
    def view(con,row):
        key=row['identity']
        layer,scope,topic=json.loads(key)
        current=latest(con,key)
        original=json.loads(row['original'])
        left=formal(con,current) if current else original
        right=json.loads(row['feedback'])
        cid=row['candidate_id']
        candidate_row=con.execute('SELECT * FROM inbox.candidates WHERE id=?',(cid,)).fetchone()
        source_state=status_of(current,{}) if current else '无文件'
        latest_id=current['id'] if current else None
        blocked=''
        if source_state in ('已变化','未找到'):
            blocked='当前正式记录来源已变或缺失，请先核实原文件。'
        elif not current and (not candidate_row or candidate_row['state']!='pending'):
            blocked='原候选不可用，请核实两库版本。'
        elif current and current['status']=='已失效':
            blocked='正式主题已失效，不能由候选直接恢复。'
        actions=[dict(r) for r in con.execute('SELECT * FROM inbox.decisions WHERE conflict_id=? ORDER BY id',(row['id'],))]
        for a in actions:
            a.update(json.loads(a.pop('details')))
        evidence=[]
        for r in con.execute('SELECT * FROM inbox.evidence WHERE identity=? ORDER BY id',(key,)):
            evidence.append(dict(json.loads(r['item']),fingerprint=r['fingerprint'],conflict_id=r['conflict_id']))
        kind,missing=classify(left,right,row['history_id'])
        if row['state']=='resolved':
            left=original
            kind=row['kind']
            missing=json.loads(row['missing'])
        ticket=fingerprint([dict(row),latest_id,source_state,left,
                            candidate_row['ticket'] if candidate_row else None,
                            [e['fingerprint'] for e in evidence]])
        return dict(id=row['id'],ticket=ticket,scope=left['scope'],layer=layer,topic=left['topic'],
                    state=row['state'],kind=kind,candidate_id=cid,record_id=row['record_id'],
                    latest_id=latest_id,history_id=row['history_id'],original=original,left=left,
                    right=right,missing=missing,differences=conditions_diff(left,right),evidence=evidence,
                    actions=actions,created_at=row['created_at'],source_state=source_state,
                    source_count=len({(e['thread_id'],e['turn_id']) for e in evidence}),
                    can_replace=not blocked and kind=='opposite' and row['state']!='resolved',
                    blocked_reason=blocked)

    def conflicts(self):
        if not self.path.is_file():
            return []
        with self.transaction(write=False) as con:
            if not con.execute("SELECT 1 FROM inbox.sqlite_master WHERE type='table' AND name='conflicts'").fetchone():
                return []
            rows=con.execute("SELECT * FROM inbox.conflicts ORDER BY state='resolved',id DESC").fetchall()
            return [self.view(con,r) for r in rows]

    def resolve(self,d):
        check(isinstance(d,dict) and d.get('op')=='resolve_conflict','无效裁决')
        action=d.get('decision')
        check(action in ('keep','supplement','exception','replace','wait'),'未知裁决操作')
        required={'op','id','ticket','decision','actor','reason'}
        extras={'exception':{'exception_topic','condition'},'supplement':{'source'}}.get(action,set())
        check(set(d)==required|extras,'请填写裁决所需字段，不允许改写候选')
        actor=safe_text(d,'actor')
        reason=safe_text(d,'reason')
        did=as_id(d['id'])
        details={k:safe_text({'topic':d[k]},'topic') if k=='exception_topic'
                   else safe_text({'source':d[k]},'source') for k in extras}
        check(self.path.is_file(),'无可用候选库')
        if action in ('exception','replace'):
            self.store.backup_before_write()
        with self.transaction() as con:
            row=con.execute("SELECT * FROM inbox.conflicts WHERE id=? AND state!='resolved'",(did,)).fetchone()
            check(row,'冲突已处理或不存在，请刷新')
            view=self.view(con,row)
            check(view['ticket']==d['ticket'],'冲突证据、版本或来源已变化，请刷新重审')
            check(not view['blocked_reason'] or action=='wait' or
                  (action=='keep' and view['left'].get('status')=='已失效'),view['blocked_reason'])
            old=latest(con,row['identity'])
            cid=row['candidate_id']
            rid=view['latest_id']
            state='waiting' if action=='wait' else 'resolved'
            if action=='replace':
                check(view['can_replace'],'条件不同、证据不足或历史规则不能直接替代')
                rid=add_formal(self.store,con,view['right'],actor,reason,f'冲突 D{did} 替代',old=old)
                if cid and not old:
                    self.finish(con,cid,actor,reason,rid)
            elif action=='exception':
                check(norm(details['exception_topic'])!=norm(view['topic']),'例外必须另设主题')
                check(view['kind'] not in ('insufficient','historical'),'证据不足或历史规则不能直接形成例外')
                rid=add_formal(self.store,con,view['right'],actor,reason,f'冲突 D{did} 例外',
                               topic=details['exception_topic'],condition=details['condition'],related_id=rid)
            elif action=='supplement':
                # 人工证据仅附在原条目。保留提出者及原始轮次，不虚增独立来源数。
                supplement=dict(view['right'],source=details['source'],actor=actor,reason=reason)
                con.execute("""INSERT INTO inbox.evidence
                    (identity,candidate_id,record_id,conflict_id,fingerprint,item,created_at)
                    VALUES(?,?,?,?,?,?,?)""",(row['identity'],cid,rid,did,
                        fingerprint(['supplement',did,details]),pack(supplement),stamp()))
            con.execute('UPDATE inbox.conflicts SET state=?,revision=revision+1 WHERE id=?',(state,did))
            con.execute("""INSERT INTO inbox.decisions(conflict_id,action,actor,reason,at,record_id,basis_id,details)
                VALUES(?,?,?,?,?,?,?,?)""",(did,action,actor,reason,stamp(),rid,view['latest_id'],pack(details)))
            if cid:
                if not old and row['kind']=='insufficient' and action in ('keep','supplement'):
                    feedback=json.loads(row['feedback'])
                    initial=json.loads(row['original'])
                    has_original=con.execute("""SELECT 1 FROM inbox.evidence
                        WHERE candidate_id=? AND conflict_id IS NULL""",(cid,)).fetchone()
                    if not has_original and all(initial[k]==feedback[k] for k in FIELDS+['conditions']):
                        self.finish(con,cid,actor,reason,None)
                con.execute('UPDATE inbox.candidates SET ticket=? WHERE id=?',(uuid4().hex,cid))
            return dict(ok=True,conflict_id=did,id=rid,state=state)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    actions=p.add_subparsers(dest='command',required=True)
    actions.add_parser('propose',help='标准输入一条 UTF-8 JSON 摘要，不接收原始对话')
    listing=actions.add_parser('list',help='只读查询候选，默认仅待审')
    listing.add_argument('--all',action='store_true')
    listing.add_argument('--scope',choices=PROJECTS)
    conflicts=actions.add_parser('conflicts',help='只读查看冲突证据与裁决')
    conflicts.add_argument('--scope',choices=PROJECTS,required=True)
    args=p.parse_args()
    inbox=Inbox(Store(create=False))
    if args.command=='propose':
        raw=sys.stdin.buffer.read(16385)
        check(len(raw)<=16384,'输入过长，请只提交摘要')
        return inbox.propose(json.loads(raw.decode('utf-8-sig')))
    if args.command=='conflicts':
        rows=[row for row in inbox.conflicts() if row['scope']==args.scope]
    else:
        rows=inbox.records(args.scope,args.all)
    for r in rows:
        del r['ticket']
    return dict(total=len(rows),records=rows)

if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    try:
        print(json.dumps(main(),ensure_ascii=False,indent=2))
    except (UnicodeError,json.JSONDecodeError,RecursionError):
        print('{"error":"请提供合法 UTF-8 JSON 摘要"}')
        sys.exit(2)
    except (OSError,sqlite3.Error):
        print('{"error":"本机数据库或文件异常"}')
        sys.exit(2)
    except ValueError as exc:
        print(json.dumps(dict(error=str(exc)),ensure_ascii=False))
        sys.exit(2)
