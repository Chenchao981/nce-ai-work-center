"""Single-user local viewer. Run on demand. No cloud, no model calls."""
import argparse
import ctypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import sqlite3
import sys
import time
import webbrowser
from memory import DB, ROOT, Store
from candidates import Inbox, PROJECTS
from regression import Regression
from case_drafts import Drafts
from auto_check import check_updates, paused
import pair_backup
from experts import Experts
from knowledge import Knowledge
from learning import Learning
from expert_context import context

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(10)

    def answer(self,code,body,typ='application/json'):
        if typ=='application/json':
            body=json.dumps(body,ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type',typ+'; charset=utf-8')
        self.send_header('Content-Length',str(len(body)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('X-Frame-Options','DENY')
        self.send_header('Cross-Origin-Resource-Policy','same-origin')
        self.send_header('Content-Security-Policy',"default-src 'none'; connect-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(body)

    def saved(self,result):
        # The business transaction has already committed. Never signal a reason to submit it twice.
        warning=refresh_checks(self.server,'审核或规则变更')
        if warning:
            result['warning']=warning
        self.answer(200,result)

    def route(self):
        srv=self.server
        origin='http://127.0.0.1:'+str(srv.server_port)
        if self.headers.get('Host')!=origin[7:] or self.headers.get('Origin',origin)!=origin or self.headers.get('Sec-Fetch-Site','none') not in ('none','same-origin'):
            return self.answer(403,{'error':'仅允许本机同源访问'})
        if self.path=='/' and self.command=='GET':
            srv.last=time.monotonic()
            return self.answer(200,(ROOT/'web/index.html').read_bytes(),'text/html')
        if self.command=='GET' and self.path in ('/conflicts','/regression','/experts','/knowledge','/learning'):
            srv.last=time.monotonic()
            page=(ROOT/'web/workspace.html').read_text(encoding='utf8')
            script=(ROOT/'web'/(self.path[1:]+'.js')).read_text(encoding='utf8')
            return self.answer(200,page.replace('/*PAGE*/',script).encode('utf8'),'text/html')
        if self.command=='GET' and self.path=='/api/learning':
            srv.last=time.monotonic()
            return self.answer(200,dict(token=srv.token,**srv.learning.data()))
        if self.command=='GET' and self.path=='/api/knowledge':
            srv.last=time.monotonic()
            return self.answer(200,dict(token=srv.token,**srv.knowledge.status()))
        if self.command=='GET' and self.path=='/api/experts':
            srv.last=time.monotonic()
            return self.answer(200,dict(token=srv.token,projects=PROJECTS,
                context=context(srv.store,srv.engine),**srv.experts.data()))
        if self.command=='GET' and self.path.startswith('/api/experts/trial/'):
            srv.last=time.monotonic()
            return self.answer(200,srv.experts.detail(int(self.path.split('/')[-1])))
        if self.command=='GET' and self.path=='/api/regression':
            srv.last=time.monotonic()
            return self.answer(200,dict(token=srv.token,projects=PROJECTS,paused=paused(srv.store),
                warning=srv.warning,drafts=srv.drafts.records(history=True),**srv.engine.data()))
        if self.command=='GET' and self.path.startswith('/api/regression/run/'):
            srv.last=time.monotonic()
            return self.answer(200,srv.engine.history(int(self.path.split('/')[-1])))
        if self.command=='GET' and self.path=='/api/conflicts':
            srv.last=time.monotonic()
            rows=srv.inbox.conflicts()
            records=srv.store.data()['records']
            cases=srv.engine.cases() if rows else []
            for row in rows:
                ids={i for i in (row.get('record_id'),row.get('latest_id')) if i}
                row['tests']=[c['id'] for c in cases if c['rule_id'] in ids]
                row['references']=[r['id'] for r in records if r['current'] and r['related_id'] in ids]
            return self.answer(200,dict(token=srv.token,items=rows))
        if self.path=='/api/data' and self.command=='GET':
            srv.last=time.monotonic()
            payload=dict(token=srv.token,**srv.store.data())
            try:
                payload['candidates']=srv.inbox.records()
                payload['open_conflicts']=sum(r['state']!='resolved' for r in srv.inbox.conflicts())
                snaps=sorted((srv.store.backups/'配套').glob('*/manifest.json'))
                if snaps:
                    payload['pair_time']=snaps[-1].parent.name[:15]
            except (sqlite3.Error,OSError,ValueError):
                payload.update(candidates=[],inbox_error='候选库读取失败，请检查本机文件后刷新。')
            return self.answer(200,payload)
        if self.path=='/api/change' and self.command=='POST':
            if self.headers.get('Origin')!=origin or not secrets.compare_digest(self.headers.get('X-NCE-Token',''),srv.token):
                return self.answer(403,{'error':'会话已过期，请重新打开页面'})
            if self.headers.get_content_type()!='application/json':
                return self.answer(415,{'error':'需要 JSON'})
            size=int(self.headers.get('Content-Length','0'))
            if not 0<size<=65536:
                return self.answer(413,{'error':'请求大小不符'})
            d=json.loads(self.rfile.read(size))
            if not isinstance(d,dict) or {'source_path','reviewed_hash'} & d.keys():
                return self.answer(400,{'error':'请通过本机命令行核验文件来源'})
            srv.last=time.monotonic()
            if d.get('op') in ('learn_review','learn_issue'):
                return self.answer(200,srv.learning.change(d))
            if d.get('op')=='knowledge_refresh':
                return self.answer(200,srv.knowledge.refresh(force=d.get('force',False)))
            if d.get('op') in ('knowledge_search','knowledge_evidence'):
                params=dict(scope=d.get('scope'),history=d.get('history',False),at=d.get('at'))
                if d['op']=='knowledge_search':
                    result=srv.knowledge.search(d.get('query'),**params)
                else:
                    result=srv.knowledge.evidence(d.get('ref'),**params)
                return self.answer(200,result)
            if d.get('op') in ('expert_record','expert_trial','expert_answers','expert_scores'):
                return self.answer(200,srv.experts.change(d))
            if d.get('op') in ('expert_packet','expert_blind'):
                fn=srv.experts.packet if d['op']=='expert_packet' else srv.experts.blind
                return self.answer(200,dict(rows=fn(d.get('id'))))
            if d.get('op')=='run_regression':
                run=srv.engine.run('页面复测',changed_only=d.get('changed_only'))
                return self.answer(200,dict(ok=True,id=run and run['id']))
            if d.get('op') in ('create_draft','revise_draft'):
                return self.answer(200,srv.drafts.create(d))
            if d.get('op')=='assess':
                run=srv.engine.assess(d.get('run_id'),d.get('case_id'),reviewer=d.get('reviewer'),
                        evidence=d.get('evidence'),actual=d.get('actual'),passed=d.get('passed'),
                        original=d.get('original',''),original_passed=d.get('original_passed'),
                        elapsed_ms=d.get('elapsed_ms'))
                return self.answer(200,dict(ok=True,id=run['id']))
            if d.get('op')=='backup':
                return self.answer(200,dict(ok=True,path=str(pair_backup.snapshot(srv.store))))
            if d.get('op')=='resolve_conflict':
                return self.saved(srv.inbox.resolve(d))
            if d.get('op') in ('accept_candidate','ignore_candidate'):
                return self.saved(srv.inbox.review(d))
            return self.saved(srv.store.change(d))
        self.answer(404,{'error':'无此操作'})

    def do_GET(self):
        try:
            self.route()
        except (TypeError,ValueError) as e:
            self.answer(400,{'error':str(e)})
        except (sqlite3.Error,OSError):
            self.answer(500,{'error':'本机文件或数据库异常，请检查自检结果后刷新'})
    do_POST=do_GET

def refresh_checks(srv,trigger):
    try:
        srv.warning='。'.join(check_updates(srv.store,trigger)['warnings'])
    except Exception:
        srv.warning='增量检查异常，请在复测页核对。已保存的业务操作无需重复提交。'
    return srv.warning


def refresh_index(srv):
    # Index failure must never prevent access to memories and conflict review.
    try:
        if srv.knowledge.enabled and srv.knowledge.status()['sources']:
            srv.knowledge.refresh()
    except (ValueError,OSError,sqlite3.Error,TypeError):
        srv.warning='资料索引刷新失败，请在企业知识页检查清单。'


def make_server(store,port=0):
    srv=ThreadingHTTPServer(('127.0.0.1',port),Handler)
    srv.timeout=3
    srv.token=secrets.token_hex(32)
    srv.store=store
    srv.inbox=Inbox(store)
    srv.engine=Regression(store)
    srv.experts=Experts(store)
    srv.knowledge=Knowledge(store)
    srv.learning=Learning(store)
    srv.drafts=Drafts(store)
    srv.warning=''
    srv.last=time.monotonic()
    return srv

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--headless',action='store_true')
    a=p.parse_args()
    with make_server(Store(DB,create=False)) as srv:
        url=f'http://127.0.0.1:{srv.server_port}/'
        if sys.stdout:
            print(url,flush=True)
        refresh_checks(srv,'启动检查')
        refresh_index(srv)
        checked=time.monotonic()
        if not a.headless and not webbrowser.open(url):
            raise RuntimeError('无法打开默认浏览器')
        # New launches always use an independent port. All share the same transactional store.
        while time.monotonic()-srv.last < 1800:
            srv.handle_request()
            if time.monotonic()-checked>=60:
                refresh_checks(srv,'运行中检查')
                refresh_index(srv)
                checked=time.monotonic()

if __name__=='__main__':
    try:
        main()
    except Exception as e:
        if sys.stderr:
            raise
        ctypes.windll.user32.MessageBoxW(0,str(e),'新洁能记忆中心',16)
