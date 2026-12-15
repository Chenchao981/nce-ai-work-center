from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import tempfile
import time
from unittest import TestCase
from uuid import uuid4

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from candidates import Inbox
from learning import Learning
from memory import Store,digest
from pair_backup import snapshot,restore


class ReviewTests(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name)/'memory.db')
        self.work = Learning(self.store)
        self.t = int(time.time())-60
        self.ev = dict(thread_id=str(uuid4()),turn_id=str(uuid4()),part='主任务',at=self.t,
                       topic='样例厂标识核查',scope='AI工作中心',kind='验收',title='验收标识',
                       signals=['错批号'],critical=False,type='交付',summary='示例，尚待核验')
        self.put(self.ev)
        self.info = dict(reviewer='测试人员',note='核对隔离样本')

    def put(self,e,offset=0):
        self.work.ingest(dict(start=self.t-60,end=self.t+offset,threads=1,turns=1,complete=True,events=[e]))

    def review(self):
        row = self.work.data()['tasks'][0]
        return dict(self.info,op='learn_review',task=row['id'],version=row['version'],
                    first='未通过',verdict='有问题',minutes=2)

    def move(self,state):
        issue = self.work.data()['issues'][0]
        return dict(self.info,op='learn_issue',issue=issue['id'],version=issue['version'],state=state)

    def test_validation(self):
        req = self.review()
        for bad in [dict(req,first=''),dict(req,note=''),dict(req,verdict='待核'),dict(req,minutes=True),
                    dict(req,minutes=-10),dict(req,reviewer=''),dict(req,extra='x'),dict(req,task='x'),
                    dict(req,note='内部地址 10.0.2.1'),self.move('关闭')]:
            self.assertRaises(ValueError,self.work.change,bad)
        self.assertIsNone(self.work.data()['tasks'][0]['review'])

    def test_recheck_and_restore(self):
        before = digest(self.store.path)
        req = self.review()
        self.work.change(req)
        self.assertRaises(ValueError,self.work.change,req)
        stale = self.move('已确认')
        for state in ['已确认','有措施','复测通过','新任务观察','关闭']:
            self.work.change(self.move(state))
        self.assertRaises(ValueError,self.work.change,stale)
        self.put(dict(self.ev,root_thread=self.ev['thread_id'],root_turn=self.ev['turn_id'],
                      root_part='主任务',turn_id=str(uuid4()),type='纠正'),2)
        results = self.work.data()
        self.assertIsNone(results['tasks'][0]['review'])
        self.assertEqual(len(results['tasks'][0]['reviews']),1)
        self.assertTrue(results['issues'][0]['reopened'])
        self.assertEqual(results['issues'][0]['state'],'待核实')
        restored = restore(snapshot(self.store),self.store.path.parent/'restored')
        copy = Learning(Store(restored/'memory.db',create=False)).data()
        self.assertEqual(copy['issues'],results['issues'])
        self.assertEqual(copy['tasks'],results['tasks'])
        self.assertEqual(digest(self.store.path),before)

    def test_review_race(self):
        req = self.review()
        def write(i):
            try:
                return self.work.change(dict(req,note='依据'+str(i)))['ok']
            except ValueError:
                return False
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sum(pool.map(write,range(2))),1)

    def test_candidate_crosscheck(self):
        box = Inbox(self.store)
        box.propose(dict(scope='AI工作中心',layer='L4',topic='样例约定',title='示例',body='样例条件',
                         event_date='2026-01-01',source='示例',thread_id=self.ev['thread_id'],turn_id=self.ev['turn_id']))
        before = digest(box.path)
        self.put(dict(self.ev,part='附录',turn_id=str(uuid4()),signals=[]),2)
        view = self.work.data()
        self.assertEqual({t['candidate'] for t in view['tasks']},{True,False})
        self.assertEqual(len(view['weekly']['sample']),2)
        self.assertEqual(digest(box.path),before)
