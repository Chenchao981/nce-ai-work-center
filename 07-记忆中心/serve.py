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
from candidates import Inbox
import pair_backup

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

    def route(self):
        srv=self.server
        origin='http://127.0.0.1:'+str(srv.server_port)
        if self.headers.get('Host')!=origin[7:] or self.headers.get('Origin',origin)!=origin or self.headers.get('Sec-Fetch-Site','none') not in ('none','same-origin'):
            return self.answer(403,{'error':'仅允许本机同源访问'})
        if self.path=='/' and self.command=='GET':
            srv.last=time.monotonic()
            return self.answer(200,(ROOT/'web/index.html').read_bytes(),'text/html')
        if self.command=='GET' and self.path in ('/conflicts',):
            srv.last=time.monotonic()
            page=(ROOT/'web/workspace.html').read_text(encoding='utf8')
            script=(ROOT/'web'/(self.path[1:]+'.js')).read_text(encoding='utf8')
            return self.answer(200,page.replace('/*PAGE*/',script).encode('utf8'),'text/html')
        if self.command=='GET' and self.path=='/api/conflicts':
            srv.last=time.monotonic()
            rows=srv.inbox.conflicts()
            records=srv.store.data()['records']
            for row in rows:
                ids={i for i in (row.get('record_id'),row.get('latest_id')) if i}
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
            if d.get('op')=='backup':
                return self.answer(200,dict(ok=True,path=str(pair_backup.snapshot(srv.store))))
            if d.get('op')=='resolve_conflict':
                return self.answer(200,srv.inbox.resolve(d))
            if d.get('op') in ('accept_candidate','ignore_candidate'):
                return self.answer(200,srv.inbox.review(d))
            return self.answer(200,srv.store.change(d))
        self.answer(404,{'error':'无此操作'})

    def do_GET(self):
        try:
            self.route()
        except (TypeError,ValueError) as e:
            self.answer(400,{'error':str(e)})
        except (sqlite3.Error,OSError):
            self.answer(500,{'error':'本机文件或数据库异常，请检查自检结果后刷新'})
    do_POST=do_GET

def make_server(store,port=0):
    srv=ThreadingHTTPServer(('127.0.0.1',port),Handler)
    srv.timeout=3
    srv.token=secrets.token_hex(32)
    srv.store=store
    srv.inbox=Inbox(store)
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
        if not a.headless and not webbrowser.open(url):
            raise RuntimeError('无法打开默认浏览器')
        # New launches always use an independent port. All share the same transactional store.
        while time.monotonic()-srv.last < 1800:
            srv.handle_request()

if __name__=='__main__':
    try:
        main()
    except Exception as e:
        if sys.stderr:
            raise
        ctypes.windll.user32.MessageBoxW(0,str(e),'新洁能记忆中心',16)
