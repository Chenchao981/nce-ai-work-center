"""Observation store tests. No live history, installations or production databases."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import tempfile
import time
from unittest import TestCase
from uuid import uuid4

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from learning import Learning, audit, encode, key
from memory import Store, connection, digest, now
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

    def legacy_snapshot(self, events):
        """Build a v2.1.0 observation snapshot without invoking the current writer or audit."""
        folder = self.store.path.parent/'v210'
        Store(folder/'memory.db')
        start, end = self.t-10, self.t+10
        n = len(events)
        receipt = dict(start=start,end=end,threads=n,turns=n,events=n)
        receipt.update(added=n,saved=end,fingerprint=key([receipt,sorted(map(encode,events))]))
        with connection(folder/'learning.db') as con:
            con.executescript("""
                CREATE TABLE observations(source TEXT PRIMARY KEY, task TEXT NOT NULL,
                    at INTEGER NOT NULL, payload TEXT NOT NULL);
                CREATE INDEX by_task ON observations(task,at);
                CREATE TABLE observation_runs(id INTEGER PRIMARY KEY, start INTEGER NOT NULL,
                    end INTEGER NOT NULL, payload TEXT NOT NULL);
                CREATE TABLE assessments(id INTEGER PRIMARY KEY, object TEXT NOT NULL, payload TEXT NOT NULL);
            """)
            for e in events:
                anchor = [e['thread_id'],e['turn_id'],e['part']]
                con.execute('INSERT INTO observations VALUES(?,?,?,?)',
                            (key([*anchor,e['type']]),'W'+key([e['scope'],*anchor])[:20],e['at'],encode(e)))
            con.execute('INSERT INTO observation_runs(start,end,payload) VALUES(?,?,?)',
                        (start,end,encode(receipt)))
        counts = dict(integrity='ok',versions=0,active=0,observed_tasks=n,
                      observations=n,observation_runs=1,assessments=0)
        manifest = dict(schema=1,created_at=now().isoformat(timespec='seconds'),counts=counts,
                        sha256={name:digest(folder/name) for name in ('memory.db','learning.db')})
        (folder/'manifest.json').write_text(encode(manifest),encoding='utf8')
        return folder, manifest, receipt

    def test_v210_incomplete_success_restore_and_backup(self):
        events = [dict(self.a,type='成功经验',thread_id=str(uuid4()),turn_id=str(uuid4()),**fields)
                  for fields in ({'conditions':'适用样例'}, {'evidence':'核对样例'}, {})]
        old, manifest, receipt = self.legacy_snapshot(events)
        self.assertEqual(pair_backup.validate(old),manifest)
        dest = pair_backup.restore(old,old.parent/'restored')
        store = Store(dest/'memory.db',create=False)
        obs = Learning(store)
        self.assertEqual(obs.plan()['previous'],receipt)
        panel = obs.data()
        self.assertEqual(panel['incomplete_successes'],3)
        weekly = panel['weekly']
        self.assertEqual((weekly['total'],weekly['unknown']),(3,3))
        first = next(m for m in weekly['metrics'] if m['label']=='首答通过率')
        self.assertEqual((first['num'],first['den']),(0,0))
        before = digest(obs.path)
        preview = old.parent/'preview'/'learning.db'
        result = obs.retention_copy(preview)
        self.assertEqual((result['expired'],result['observations']),(0,3))
        self.assertEqual(digest(obs.path),before)
        again = pair_backup.snapshot(store)
        self.assertEqual(pair_backup.validate(again)['counts'],manifest['counts'])
        for folder in (old,dest,again,preview.parent):
            with connection(folder/'learning.db',True) as con:
                rows = [r[0] for r in con.execute('SELECT payload FROM observations ORDER BY rowid')]
                self.assertEqual(rows,list(map(encode,events)))
                self.assertEqual(con.execute('SELECT payload FROM observation_runs').fetchone()[0],encode(receipt))
        self.assertEqual(pair_backup.validate(old),manifest)

    def test_v210_incomplete_success_still_checked(self):
        old, _, _ = self.legacy_snapshot([dict(self.a,type='成功经验',evidence='测试 user@example.org')])
        with self.assertRaisesRegex(ValueError,'脱敏'):
            pair_backup.validate(old)

    def test_v210_incomplete_success_mismatched_source(self):
        old, _, _ = self.legacy_snapshot([dict(self.a,type='成功经验')])
        with connection(old/'learning.db') as con:
            con.execute("UPDATE observations SET source='wrong'")
        with self.assertRaisesRegex(ValueError,'来源与任务标识'):
            pair_backup.audit(old)
        dest = old.parent/'invalid'
        self.assertRaises(ValueError,pair_backup.restore,old,dest)
        self.assertFalse(dest.exists())

    def test_success_replay_and_atomic_rescan_after_restore(self):
        complete = dict(self.a,type='成功经验',evidence='复测通过',conditions='仅限样例')
        incomplete = dict(self.a,type='成功经验')
        for legacy, first in [(True,incomplete), (False,complete)]:
            with self.subTest(legacy=legacy):
                if legacy:
                    old, _, _ = self.legacy_snapshot([first])
                else:
                    self.obs.ingest(self.batch(first))
                    old = pair_backup.snapshot(self.store)
                dest = pair_backup.restore(old,old.parent/'rescan')
                obs = Learning(Store(dest/'memory.db',create=False))
                before = digest(obs.path)
                replay = obs.ingest(self.batch(first))
                self.assertTrue(replay['replay'])
                self.assertEqual(replay['added'],0)
                changed = dict(first,summary='内容变化')
                self.assertRaises(ValueError,obs.ingest,self.batch(changed))
                self.assertEqual(digest(obs.path),before)
                new = dict(complete,turn_id=str(uuid4()),at=self.t+15)
                overlap = self.batch(first,new,end=self.t+20)
                self.assertEqual(obs.ingest(overlap)['added'],1)
                self.assertEqual(obs.data()['incomplete_successes'],1 if legacy else 0)
                window = obs.plan()['previous']
                self.assertEqual(window['end'],self.t+20)
                before = digest(obs.path)
                bad = dict(incomplete,turn_id=str(uuid4()),at=self.t+25)
                valid = dict(complete,turn_id=str(uuid4()),at=self.t+25)
                for rows in [(bad,), (changed,), (first,valid,bad), (valid,changed)]:
                    with self.assertRaises(ValueError):
                        obs.ingest(self.batch(*rows,end=self.t+30))
                    self.assertEqual(obs.plan()['previous'],window)
                    self.assertEqual(digest(obs.path),before)
                with connection(obs.path,True) as con:
                    self.assertEqual(audit(con)['observation_runs'],2)
                    rows = [r[0] for r in con.execute('SELECT payload FROM observations ORDER BY rowid')]
                    self.assertEqual(rows,[encode(first),encode(new)])

    def test_new_success_requires_evidence_and_conditions(self):
        e = dict(self.a,type='成功经验')
        for fields in ({}, {'evidence':'已核对'}, {'conditions':'样例范围'},
                       {'evidence':'  ','conditions':'样例范围'}, {'evidence':'已核对','conditions':None}):
            with self.subTest(fields=fields):
                self.assertRaises(ValueError,self.obs.ingest,self.batch(e|fields))
                self.assertIsNone(self.obs.plan()['previous'])
        valid = dict(e,evidence='已核对',conditions='样例范围')
        self.assertEqual(self.obs.ingest(self.batch(valid))['added'],1)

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
