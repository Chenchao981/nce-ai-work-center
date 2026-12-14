"""Local deployment, integrity and data isolation checks."""
import sys, tempfile, unittest, sqlite3, json, threading, urllib.request, urllib.error
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from memory import Store, ROOT, DB, digest, copy_verified, connection, integrity
from serve import make_server

class Tests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.db=self.root/'memory.db'
        self.store=Store(self.db)
        self.base=dict(op='add',scope='合成数据',topic='模拟',title='示例',layer='L4',source='合成材料',actor='测试员',body='一条普通记忆')

    def test_source_change(self):
        p=self.root/'test.md'
        p.write_text('初版',encoding='utf8')
        a=self.store.change(dict(self.base,source_path=str(p)))
        self.assertEqual(self.store.data()['records'][0]['source_state'],'一致')
        p.write_text('已变',encoding='utf8')
        s=self.store.search('普通','合成数据')[0]
        self.assertTrue(s['needs_review'])
        self.assertEqual(s['source_state'],'已变化')
        cmd=dict(op='confirm',id=a['id'],source='新证据',reason='复查',actor='测试')
        self.assertRaises(ValueError,self.store.change,cmd)
        self.store.change(dict(cmd,reviewed_hash=digest(p)))
        a,b=self.store.data()['records']
        self.assertEqual([a['source_state'],b['source_state']],['一致','已变化'])
        p.unlink()
        self.assertEqual(self.store.data()['records'][0]['source_state'],'未找到')

    def test_database_immutable(self):
        self.store.change(self.base)
        with connection(self.db) as c:
            for table in ('records','actions'):
                for cmd in ('DELETE FROM '+table,'UPDATE '+table+' SET actor="X"'):
                    self.assertRaises(sqlite3.IntegrityError,c.execute,cmd)
        self.assertEqual(integrity(self.db)['versions'],1)

    def test_simultaneous_updates(self):
        k=self.store.change(self.base)['id']
        gate=threading.Barrier(2)
        def write(i):
            gate.wait(timeout=10)
            try:
                self.store.change(dict(self.base,id=k,op='revise',body=str(i),reason='race'))
                return True
            except ValueError:
                return False
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(list(pool.map(write,[1,2])),[True,False])
        self.assertEqual(integrity(self.db)['versions'],2)
        self.assertEqual(integrity(self.db)['active'],1)

    def test_restore_nonoverwrite(self):
        self.store.change(self.base)
        b=self.store.backup()
        self.assertRaises(ValueError,copy_verified,b,self.db)
        path=copy_verified(b,self.root/'copy.db')
        self.assertEqual(Store(path).data()['records'],self.store.data()['records'])
        self.assertRaises(ValueError,Store,self.root/'absent.db',create=False)

    def test_reject_invalid(self):
        for bad in [dict(body='password=EXAMPLE'),dict(event_date='9999-12-31'),dict(status='已失效')]:
            self.assertRaises(ValueError,self.store.change,dict(self.base,**bad))
        k=self.store.change(self.base)['id']
        self.assertRaises(ValueError,self.store.change,dict(self.base,related_id=k,scope='其他项目'))
        self.assertRaises(ValueError,self.store.change,dict(self.base,topic=' 模拟  '))

    def test_web_guards(self):
        with make_server(self.store) as server:
            t=threading.Thread(target=server.serve_forever,daemon=True)
            t.start()
            try:
                origin=f'http://127.0.0.1:{server.server_port}'
                fetch=urllib.request.build_opener(urllib.request.ProxyHandler({})).open
                with fetch(origin+'/api/data',timeout=5) as res:
                    payload=json.load(res)
                for token,site in [('invalid',origin),(payload['token'],'https://example.invalid'),(payload['token'],origin)]:
                    req=urllib.request.Request(origin+'/api/change',data=json.dumps(self.base).encode(),
                        headers={'Origin':site,'Content-Type':'application/json','X-NCE-Token':token})
                    if token=='invalid' or site!=origin:
                        with self.assertRaises(urllib.error.HTTPError) as exc:
                            fetch(req,timeout=5)
                        self.assertEqual(exc.exception.code,403)
                        exc.exception.close()
                    else:
                        with fetch(req,timeout=5) as res:
                            self.assertTrue(json.load(res)['ok'])
                self.assertEqual(integrity(self.db)['versions'],1)
            finally:
                server.shutdown()
                t.join()

class Deployment(unittest.TestCase):
    def test_installed(self):
        stats=integrity(DB)
        self.assertEqual(stats['integrity'],'ok')
        self.assertTrue(Store(DB,create=False).latest())
        self.assertIn('/api/change',(ROOT/'web/index.html').read_text(encoding='utf8'))
        self.assertIn('nce-memory',(ROOT.parent/'02-流程/全局增补.md').read_text(encoding='utf8'))

if __name__=='__main__':
    unittest.main()
