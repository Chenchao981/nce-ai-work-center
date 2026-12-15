"""Observation store tests. No live history, installations or production databases."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import tempfile
import time
from unittest import TestCase
from uuid import uuid4

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from learning import Learning, audit
from memory import Store, connection, digest
import pair_backup


class WorkTests(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name)/'memory.db')
        self.obs = Learning(self.store)
        self.t = int(time.time())-600
        self.a = dict(thread_id=str(uuid4()),turn_id=str(uuid4()),part='主任务',at=self.t,
                      topic='样例厂标识核查',scope='AI工作中心',kind='验收',title='验收标识',
                      signals=[],critical=False,type='交付',summary='待独立验收')
        self.link = dict(root_thread=self.a['thread_id'],root_turn=self.a['turn_id'],root_part='主任务')

    def batch(self,*rows,start=None,end=None):
        return dict(start=start or self.t-10,end=end or self.t+10,threads=len(rows),
                    turns=len(rows),events=list(rows),complete=True)

    def feedback(self,kind='纠正',delta=3,**values):
        return dict(self.a,**self.link,turn_id=str(uuid4()),at=self.t+delta,type=kind,**values)

    def test_no_change_empty(self):
        self.assertEqual(self.obs.data()['tasks'],[])
        self.assertFalse(self.obs.path.exists())
        self.obs.ingest(self.batch())
        self.assertEqual(self.obs.plan()['start'],self.t+10-3600)
        self.assertEqual(self.obs.data()['window']['events'],0)

    def test_independent_deliverables_late_cross_session(self):
        a = self.a
        first = self.batch(a,dict(a,part='附表'))
        self.obs.ingest(first)
        self.assertIsNone(self.obs.data()['tasks'][0]['corrections'])
        f = self.feedback()
        g = self.feedback('验收通过',6)
        g['thread_id'] = str(uuid4())
        self.obs.ingest(self.batch(g,f,end=self.t+20))
        self.assertEqual(self.obs.ingest(first)['added'],0)
        work = self.obs.data()['tasks']
        self.assertEqual(len(work),2)
        self.assertEqual([e['type'] for e in work[0]['events']],['交付','纠正','验收通过'])
        self.assertEqual(work[0]['corrections'],1)
        self.assertEqual(work[1]['outcome'],'未知')
        self.assertNotIn('skill_hash',work[0]['events'][0])

    def test_source_once(self):
        f = self.feedback()
        g = dict(f,type='补证')
        b = self.batch(f,g,self.a,f)
        self.assertEqual(self.obs.ingest(b)['added'],3)
        self.assertEqual(self.obs.ingest(self.batch(f,g,end=self.t+30))['added'],0)
        self.assertEqual(self.obs.data()['tasks'][0]['corrections'],1)
        self.assertRaises(ValueError,self.obs.ingest,self.batch(dict(f,summary='改变原始内容'),end=self.t+40))
        self.assertEqual(self.obs.data()['window']['end'],self.t+30)

    def test_scope_time_and_links(self):
        self.obs.ingest(self.batch(self.a))
        f = self.feedback()
        for bad in [dict(f,scope='仓库标签自动化'),dict(f,root_turn=str(uuid4())),
                    dict(f,root_part='未建立'),dict(f,topic='不同主题'),dict(f,at=self.t-1),
                    dict(f,at=self.t+200), dict(f,scope='其他项目'),dict(f,root_part='')]:
            self.assertRaises(ValueError,self.obs.ingest,self.batch(dict(self.a,part='新任务'),bad,end=self.t+20))
        self.assertEqual(len(self.obs.data()['tasks']),1)
        self.assertEqual(self.obs.data()['window']['end'],self.t+10)

    def test_rejection_and_redaction(self):
        for k,v in [('title','客户单号：A123'),('summary','token=example'),('reviewer','不允许字段'),
                    ('summary','内部地址 10.23.12.23'),('conditions','测试 user@example.org'),
                    ('signals',['非预期类型']),('critical',1),('at',False),('calls',-1),
                    ('checked','用户：请看'),('summary','多行\n不可以'),('secret','raw'),('model','D:\\path')]:
            self.assertRaises(ValueError,self.obs.ingest,self.batch(self.a|{k:v}))
        self.assertFalse(self.obs.path.exists())

    def test_window_gaps_and_pause(self):
        self.obs.ingest(self.batch(self.a))
        self.obs.fail(self.t+15,'分页不全')
        self.assertIn('分页不全',self.obs.data()['warning'])
        self.assertRaises(ValueError,self.obs.ingest,self.batch(start=self.t+11,end=self.t+15))
        self.assertRaises(ValueError,self.obs.ingest,dict(self.batch(),complete=False))
        self.obs.flag.touch()
        self.assertRaises(ValueError,self.obs.ingest,self.batch(end=self.t+20))
        self.assertTrue(self.obs.data()['paused'])
        self.obs.flag.unlink()
        self.obs.ingest(self.batch(end=self.t+20))
        self.assertFalse(self.obs.data()['warning'])

    def test_snapshot_and_replay(self):
        prev = digest(self.store.path)
        old = pair_backup.snapshot(self.store)
        self.obs.ingest(self.batch(self.a))
        self.assertNotIn('learning.db',pair_backup.validate(old)['sha256'])
        copy = pair_backup.restore(pair_backup.snapshot(self.store),self.store.path.parent/'restored')
        other = Learning(Store(copy/'memory.db',create=False))
        for k in ('window','tasks','warning'):
            self.assertEqual(other.data()[k],self.obs.data()[k])
        with connection(other.path,True) as con:
            self.assertEqual(audit(con)['observed_tasks'],1)
        self.assertEqual(digest(self.store.path),prev)

    def test_retention_only_on_copy(self):
        old = self.t-93*86400
        self.obs.ingest(self.batch(self.a,dict(self.a,at=old,turn_id=str(uuid4())),start=old))
        out = self.store.path.parent/'preview'/'learning.db'
        before = digest(self.obs.path)
        stats = self.obs.retention_copy(out)
        self.assertEqual((stats['expired'], stats['observed_tasks']),(1,1))
        self.assertEqual(before,digest(self.obs.path))
        self.assertRaises(ValueError,self.obs.retention_copy,out)

    def test_concurrent(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            added=list(pool.map(lambda _:self.obs.ingest(self.batch(self.a))['added'],range(4)))
        self.assertEqual(sum(added),1)
        self.assertEqual(len(self.obs.data()['tasks']),1)
