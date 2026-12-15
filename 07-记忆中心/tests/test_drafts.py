"""只在临时库验证案例抽取、脱敏、逐版修订及与正式记忆的隔离。"""
import sqlite3
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from candidates import Inbox
from case_drafts import Drafts
from memory import Store, connection, digest, integrity


class Tests(unittest.TestCase):
    def setUp(self):
        sandbox=tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.root=Path(sandbox.name)
        self.store=Store(self.root/'memory.db')
        self.cases=Drafts(self.store)
        self.inbox=Inbox(self.store)
        self.item=dict(scope='AI工作中心',thread_id=str(uuid4()),turn_id=str(uuid4()),
                       op='create_draft',actor='模拟复核员',severity='中',phenomenon='编号错位')
        self.samples={name:dict(input='合成'+name,expected='编号保持完整')
                      for name in ('original','variant','normal')}

    def conflict(self):
        p=dict(scope='AI工作中心',layer='L4',topic='模拟编号',title='脱敏复核规则',
               body='不复制到草稿的左侧正文',source='模拟原始口径',thread_id=str(uuid4()),
               turn_id=str(uuid4()),event_date='2025-01-01',conditions={'工厂':'模拟工厂'})
        self.inbox.propose(p)
        row=self.inbox.records()[0]
        self.inbox.review(dict(op='accept_candidate',id=row['id'],ticket=row['ticket'],actor='模拟审核人',reason='模拟审批'))
        self.inbox.propose(dict(p,body='不复制到草稿的右侧正文',turn_id=self.item['turn_id']))

    def resolve(self,action):
        row=self.inbox.conflicts()[0]
        return self.inbox.resolve(dict(op='resolve_conflict',id=row['id'],ticket=row['ticket'],
                                       actor='模拟人员',reason='不复制到草稿的理由',decision=action))

    def test_empty_and_pending_not_synced(self):
        self.assertEqual(self.cases.records(),[])
        self.assertEqual(self.cases.sync()['created'],0)
        self.assertFalse(self.cases.path.exists())
        self.conflict()
        self.assertEqual(self.cases.sync()['created'],0)
        self.resolve('wait')
        self.assertEqual(self.cases.sync()['created'],0)
        self.assertFalse(self.cases.path.exists())

    def test_automatic_drafts_are_idempotent_and_minimal(self):
        self.conflict()
        self.resolve('wait')
        new=self.resolve('replace')
        before=[digest(p) for p in (self.store.path,self.inbox.path)]
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(list(pool.map(lambda _:self.cases.sync()['created'],range(2))),[0,1])
        row,=self.cases.records()
        self.assertEqual((row['decision_id'],row['conflict_id'],row['action']),(2,1,'replace'))
        self.assertEqual((row['basis_id'],row['record_id'],row['record_version']),(1,new['id'],2))
        self.assertEqual(row['turn_id'],self.item['turn_id'])
        self.assertEqual(row['conditions'],'工厂=模拟工厂')
        self.assertNotIn('不复制到草稿',str(row))
        self.assertEqual(row['state'],'缺依据')
        self.assertIn('严重程度',row['missing'])
        self.cases.create(dict(op='revise_draft',id=row['id'],actor='审核乙',severity='高'))
        self.assertEqual(self.cases.sync()['ids'],[])
        self.assertEqual(len(self.cases.records(True)),2)
        self.assertEqual(before,[digest(p) for p in (self.store.path,self.inbox.path)])

    def test_manual_revision_and_three_samples(self):
        self.assertEqual(self.cases.create(self.item)['state'],'缺依据')
        change=dict(op='revise_draft',id=1,actor='模拟复核员',reason='列错位',conditions='仅模拟表格',
                    output='编号列',basis='模拟依据',samples=self.samples)
        self.assertEqual(self.cases.create(change)['state'],'待复核')
        self.assertRaises(ValueError,self.cases.create,change)
        latest,=self.cases.records()
        self.assertEqual(latest['samples'],self.samples)
        self.assertEqual(latest['missing'],[])
        self.assertNotIn('score',latest)
        self.assertEqual((latest['previous_id'],latest['version']),(1,2))
        self.assertFalse(self.cases.records(history=True)[-1]['current'])
        with connection(self.cases.path) as con:
            for sql in ["UPDATE drafts SET payload='{}'","DELETE FROM drafts"]:
                self.assertRaises(sqlite3.IntegrityError,con.execute,sql)
        self.assertEqual(integrity(self.store.path)['versions'],0)

    def test_cross_scope_personal_data_and_forced_scoring_blocked(self):
        self.conflict()
        for bad in (dict(scope='PYMS',record_id=1),dict(scope='全局'),dict(record_id=987),
                    dict(actor=''),dict(turn_id=''),dict(state='已确认'),dict(decision_id=9),
                    dict(phenomenon='电话 +8613800000000'),dict(output='https://example.invalid'),
                    dict(samples={'variant':dict(input='密钥=样例')}),
                    dict(samples={'normal':dict(input='test@example.invalid')}),
                    dict(samples={'original':dict(command='示意')}),
                    dict(samples={'unknown':{}})):
            with self.subTest(fields=list(bad)):
                self.assertRaises(ValueError,self.cases.create,dict(self.item,**bad))
        self.assertEqual(self.cases.records(),[])

    def test_variant_requires_separate_input_and_expectation(self):
        self.samples['variant']['input']=self.samples['original']['input']
        self.samples['normal']['expected']=''
        self.cases.create(dict(self.item,samples=self.samples))
        row,=self.cases.records()
        self.assertIn('独立变体需独立输入',row['missing'])
        self.assertIn('正常对照预期',row['missing'])
        self.assertEqual(row['state'],'缺依据')
