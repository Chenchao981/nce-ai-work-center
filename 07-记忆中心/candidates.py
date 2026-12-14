"""本地候选队列。只接收经筛选的摘要，CLI 不能批准入库。"""
import argparse
import json
import re
import sqlite3
import sys
from datetime import date
from uuid import UUID, uuid4

from memory import Store, as_id, check, connection, field, norm, now, verify, SECRET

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
 UNIQUE(scope,body_key), UNIQUE(scope,topic_key,thread_id,turn_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS one_pending ON candidates(scope,topic_key) WHERE state='pending';
"""

def safe_text(item,key):
    value=field(item,key)
    text=norm(value)
    check(not PRIVATE.search(text) and not SECRET.search(text),'疑似含个人信息或凭据，请先脱敏')
    return value

def validate(d):
    check(isinstance(d,dict) and set(d)==set(FIELDS),'候选字段不完整或包含额外数据')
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
    return item

def body_key(text):
    return ' '.join(norm(text).split())

def existing(con,item):
    # 包含历史及失效版本，防止换名后重新引入废弃结论。
    key=body_key(item['body'])
    for r in con.execute('SELECT id,scope,topic,body FROM records ORDER BY id DESC'):
        if norm(r['scope'])==norm(item['scope']) and (
                norm(r['topic'])==norm(item['topic']) or body_key(r['body'])==key):
            return r['id']

class Inbox:
    def __init__(self,store):
        self.store=store
        p=store.path
        self.path=p.with_name('candidates.db' if p.name.lower()=='memory.db' else p.name+'.candidates.db')

    def propose(self,d):
        item=validate(d)
        with connection(self.store.path,True) as con:
            verify(con)
            old=existing(con,item)
            if old:
                return dict(ok=True,outcome='existing',id=None,record_id=old)
        item.update(topic_key=norm(item['topic']),body_key=body_key(item['body']),
                    created_at=now().isoformat(timespec='seconds'),ticket=uuid4().hex)
        with connection(self.path) as con:
            con.executescript(SCHEMA)
            con.execute('BEGIN IMMEDIATE')
            old=con.execute("""SELECT id,state,body_key FROM candidates WHERE scope=:scope AND
                (body_key=:body_key OR (topic_key=:topic_key AND
                 (state='pending' OR (thread_id=:thread_id AND turn_id=:turn_id))))
                ORDER BY (topic_key=:topic_key AND state='pending') DESC,id DESC LIMIT 1""",item).fetchone()
            if old:
                conflict=old['state']=='pending' and old['body_key']!=item['body_key']
                return dict(ok=True,outcome='conflict' if conflict else 'duplicate',
                            id=old['id'],state=old['state'])
            cur=con.execute("""INSERT INTO candidates
                (scope,layer,topic,title,body,source,event_date,thread_id,turn_id,
                 topic_key,body_key,created_at,ticket) VALUES
                (:scope,:layer,:topic,:title,:body,:source,:event_date,:thread_id,:turn_id,
                 :topic_key,:body_key,:created_at,:ticket)""",item)
            return dict(ok=True,outcome='created',id=cur.lastrowid)

    def records(self,scope=None,history=False):
        if not self.path.exists():
            return []
        with connection(self.path,True) as con:
            rows=con.execute("""SELECT * FROM candidates WHERE (? IS NULL OR scope=?)
                AND (? OR state='pending') ORDER BY id DESC""",(scope,scope,history)).fetchall()
        return [{k:r[k] for k in r.keys() if k not in ('body_key','topic_key')} for r in rows]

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
        # 采用 SQLite 默认回滚日志，同一事务提交两库。忽略只触及候选库。
        with connection(self.store.path if accept else self.path) as con:
            if accept:
                verify(con)
                con.execute('ATTACH DATABASE ? AS inbox',(str(self.path),))
                for schema in ('main','inbox'):
                    check(con.execute('PRAGMA '+schema+'.journal_mode').fetchone()[0] in
                          ('delete','truncate','persist'),'数据库日志模式不支持联合提交')
            con.execute('BEGIN IMMEDIATE')
            table='inbox.candidates' if accept else 'main.candidates'
            row=con.execute('SELECT * FROM '+table+" WHERE id=? AND ticket=? AND state='pending'",
                            (key,d['ticket'])).fetchone()
            check(row,'候选已处理或已变化，请刷新')
            if accept:
                item=validate({k:row[k] for k in FIELDS})
                check(not existing(con,item),'已有相同主题或内容，请核对正式记录，候选仍待审')
                ref=f"候选 C{key} · Codex 线程 {item.pop('thread_id')} · 轮次 {item.pop('turn_id')}"
                item.update(op='add',actor=actor,reason=reason,status='已确认',
                            source=item['source']+'\n'+ref)
                record_id=self.store.append(con,item)['id']
                saved=con.execute('SELECT * FROM active WHERE id=?',(record_id,)).fetchone()
                check(saved and all(saved[k]==v for k,v in item.items() if k!='op'),'入库回读不一致')
            con.execute('UPDATE '+table+' SET state=?,actor=?,reason=?,reviewed_at=?,record_id=? WHERE id=?',
                        ('accepted' if accept else 'ignored',actor,reason,now().isoformat(timespec='seconds'),record_id,key))
        return dict(ok=True,id=record_id,candidate_id=key)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    actions=p.add_subparsers(dest='command',required=True)
    actions.add_parser('propose',help='标准输入一条 UTF-8 JSON 摘要，不接收原始对话')
    listing=actions.add_parser('list',help='只读查询候选，默认仅待审')
    listing.add_argument('--all',action='store_true')
    listing.add_argument('--scope',choices=PROJECTS)
    args=p.parse_args()
    inbox=Inbox(Store(create=False))
    if args.command=='propose':
        raw=sys.stdin.buffer.read(16385)
        check(len(raw)<=16384,'输入过长，请只提交摘要')
        return inbox.propose(json.loads(raw.decode('utf-8-sig')))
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
