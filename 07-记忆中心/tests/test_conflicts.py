"""v1.5 候选与正式争议。所有样本与数据库均在临时目录生成。"""
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from memory import ROOT, Store, connection, digest, integrity
from candidates import Inbox


class Conflicts(unittest.TestCase):
    def setUp(self):
        directory=tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root=Path(directory.name)
        self.store=Store(self.root/'memory.db')
        self.queue=Inbox(self.store)
        self.item=dict(scope='DataStudio',layer='L4',topic='甲厂编号',title='模拟规则',
                       body='保留前导零',source='模拟原始口径',thread_id=str(uuid4()),
                       turn_id=str(uuid4()),event_date='2025-01-01')

    def add(self,**changes):
        return self.store.change(dict(self.item,op='add',actor='测试员',status='已确认',**changes))['id']

    def proposal(self,**changes):
        return self.queue.propose(dict(self.item,**changes))

    def counter(self,**changes):
        return self.queue.propose(dict(dict(self.item,body='不保留前导零',source='模拟相反反馈'),**changes))

    def approval(self):
        entry=self.queue.records()[0]
        return dict(op='accept_candidate',id=entry['id'],ticket=entry['ticket'],actor='审核甲',reason='模拟审批')

    def decision(self,action,**extra):
        row=self.queue.conflicts()[0]
        return dict(op='resolve_conflict',id=row['id'],ticket=row['ticket'],decision=action,
                    actor='审核乙',reason='合成证据核实',**extra)

    def test_both_sides_and_repeat(self):
        before=digest(self.store.path)
        self.proposal()
        stale=self.approval()
        cid=self.counter()['conflict_id']
        self.assertEqual(self.counter()['outcome'],'duplicate')
        self.assertEqual(self.counter(turn_id=str(uuid4()))['conflict_id'],cid)
        conflict,=self.queue.conflicts()
        self.assertEqual([conflict[k]['body'] for k in ('left','right')],['保留前导零','不保留前导零'])
        self.assertEqual(len(conflict['evidence']),3)
        self.assertEqual(len({x['turn_id'] for x in conflict['evidence']}),2)
        for d in (stale,self.approval(),dict(self.approval(),op='ignore_candidate')):
            self.assertRaises(ValueError,self.queue.review,d)
        self.assertEqual(before,digest(self.store.path))
        pending=self.decision('wait')
        self.queue.resolve(pending)
        self.assertEqual(self.queue.conflicts()[0]['state'],'waiting')
        self.assertRaises(ValueError,self.queue.resolve,pending)
        self.assertTrue(self.queue.records()[0]['frozen'])
        self.queue.resolve(self.decision('keep'))
        self.assertFalse(self.queue.records()[0]['frozen'])
        self.assertRaises(ValueError,self.queue.review,stale)
        self.queue.review(self.approval())
        self.assertEqual(self.store.search('','DataStudio')[0]['body'],self.item['body'])
        self.assertEqual([x['action'] for x in self.queue.conflicts()[0]['actions']],['wait','keep'])

    def test_project_layer_and_explicit_target(self):
        old=self.add()
        self.assertEqual(self.counter(scope='PYMS')['outcome'],'created')
        self.assertEqual(self.counter(layer='L3')['outcome'],'created')
        self.assertRaises(ValueError,self.counter,target_id=old,scope='PYMS')
        self.assertRaises(ValueError,self.counter,target_id=old,layer='L3')
        self.assertRaises(ValueError,self.counter,target_id=old+999)
        self.assertEqual(self.counter(topic='甲厂产品编码',target_id=old)['record_id'],old)
        self.assertEqual(self.store.search('','PYMS'),[])
        change=self.decision('replace')
        result=self.queue.resolve(change)
        latest,previous=self.store.trace(old,'DataStudio')['versions']
        self.assertEqual((latest['id'],latest['previous_id'],latest['topic']),(result['id'],old,self.item['topic']))
        self.assertEqual(previous['body'],self.item['body'])
        self.assertIn(self.item['turn_id'],latest['source'])
        self.assertRaises(ValueError,self.queue.resolve,change)

    def test_conditions_and_exception(self):
        self.proposal(conditions={'工厂':'甲厂','格式':'旧版'})
        original=self.queue.review(self.approval())['id']
        self.counter(conditions={'工厂':'甲厂','格式':'新版'})
        conflict=self.queue.conflicts()[0]
        self.assertEqual(conflict['kind'],'conditional')
        self.assertEqual(conflict['differences'],['格式：旧版 → 新版'])
        self.assertRaises(ValueError,self.queue.resolve,self.decision('replace'))
        result=self.queue.resolve(self.decision('exception',exception_topic='甲厂新版例外',condition='仅新版'))
        new=self.store.trace(result['id'],'DataStudio')['versions'][0]
        self.assertEqual((new['related_id'],new['version']),(original,1))
        self.assertIn('仅新版',new['body'])
        self.assertEqual(len(self.store.trace(original,'DataStudio')['versions']),1)

    def test_old_version_and_missing(self):
        old=self.add()
        new=self.store.change(dict(self.item,id=old,op='revise',status='已确认',actor='甲',
                                   body='按模板保留',reason='修订'))['id']
        self.proposal()
        case=self.queue.conflicts()[0]
        self.assertEqual((case['kind'],case['history_id'],case['latest_id']),('historical',old,new))
        self.assertRaises(ValueError,self.queue.resolve,self.decision('replace'))
        self.queue.resolve(self.decision('keep'))
        self.counter(missing=['工序'],conditions={'工厂':'未知'})
        case=self.queue.conflicts()[0]
        self.assertEqual(case['kind'],'insufficient')
        self.assertCountEqual(case['missing'],['工序','工厂'])
        self.assertFalse(case['can_replace'])

    def test_supplement_and_stale_decision(self):
        self.add()
        self.counter()
        decision=self.decision('keep')
        self.counter(turn_id=str(uuid4()))
        self.assertRaises(ValueError,self.queue.resolve,decision)
        self.queue.resolve(self.decision('supplement',source='补充模拟原件'))
        case=self.queue.conflicts()[0]
        self.assertEqual(case['actions'][0]['source'],'补充模拟原件')
        self.assertEqual(case['evidence'][-1]['source'],'补充模拟原件')
        self.assertEqual(integrity(self.store.path)['versions'],1)

    def test_structured_history_and_alias(self):
        cond={'工厂':'甲厂','工序':'FT'}
        self.proposal(conditions=cond)
        old=self.queue.review(self.approval())['id']
        current=self.store.change(dict(self.item,op='revise',id=old,status='已确认',actor='甲',
                                       body='按模板处理',reason='更正'))['id']
        replay=self.proposal(conditions=cond)
        self.assertEqual((replay['history_id'],replay['latest_id']),(old,current))
        self.assertFalse(self.queue.conflicts())
        for topic in (self.item['topic'],'异名提议'):
            result=self.proposal(topic=topic,turn_id=str(uuid4()),conditions=cond)
            self.assertEqual((result['kind'],result['history_id'],result['latest_id']),
                             ('historical',old,current))
        current=self.store.change(dict(op='retire',id=current,actor='甲',reason='停止使用'))['id']
        result=self.proposal(topic='再次异名',turn_id=str(uuid4()),conditions=cond)
        self.assertEqual((result['history_id'],result['latest_id']),(old,current))

    def test_adopted_feedback_is_used_for_future_matches(self):
        cond={'工厂':'甲厂','工序':'FT'}
        self.proposal(conditions=cond)
        self.counter(conditions=cond)
        self.queue.resolve(self.decision('replace'))
        self.assertEqual(self.counter(conditions=cond,turn_id=str(uuid4()))['outcome'],'existing')
        self.assertEqual(self.proposal(conditions=cond,turn_id=str(uuid4()))['kind'],'opposite')

    def test_missing_first_or_later(self):
        self.proposal(missing=['客户'])
        self.queue.resolve(self.decision('keep'))
        self.assertFalse(self.queue.records())
        self.proposal(turn_id=str(uuid4()),conditions={'客户':'甲'})
        self.proposal(turn_id=str(uuid4()),missing=['客户'])
        self.queue.resolve(self.decision('keep'))
        entry,=self.queue.records()
        self.assertEqual(entry['conditions'],{'客户':'甲'})
        self.assertFalse(entry['frozen'])

    def test_unknown_original_cannot_be_replaced(self):
        self.add()
        self.counter(conditions={'工厂':'乙厂'})
        view=self.queue.conflicts()[0]
        self.assertIn('原规则工厂',view['missing'])
        self.assertRaises(ValueError,self.queue.resolve,self.decision('replace'))

    def test_distinct_objects_keep_identical_words_separate(self):
        self.proposal(conditions={'工厂':'甲厂'})
        self.queue.review(self.approval())
        self.assertEqual(self.proposal(topic='乙厂编号',conditions={'工厂':'乙厂'})['outcome'],'created')
        self.queue.review(self.approval())
        self.assertEqual(integrity(self.store.path)['active'],2)
        self.assertEqual(self.queue.conflicts(),[])

    def test_source_and_version_drift(self):
        source=self.root/'proof.md'
        source.write_text('原始口径',encoding='utf-8')
        old=self.add(source_path=str(source))
        self.counter()
        stale=self.decision('replace')
        source.write_text('内容已变',encoding='utf-8')
        self.assertRaises(ValueError,self.queue.resolve,stale)
        self.assertRaises(ValueError,self.queue.resolve,self.decision('replace'))
        source.write_text('原始口径',encoding='utf-8')
        current=self.store.change(dict(self.item,id=old,op='revise',status='已确认',actor='甲',
                                       body='新批准口径',reason='修订'))['id']
        self.assertRaises(ValueError,self.queue.resolve,stale)
        self.assertEqual(self.queue.conflicts()[0]['latest_id'],current)
        self.assertTrue(self.store.search('','DataStudio')[0]['needs_review'])
        self.assertEqual(len(self.queue.conflicts()[0]['actions']),0)

    def test_decision_rollback(self):
        self.add()
        self.counter()
        with connection(self.queue.path) as con:
            con.execute("""CREATE TRIGGER fail BEFORE INSERT ON decisions
                        BEGIN SELECT RAISE(ABORT,'模拟故障'); END""")
        self.assertRaises(sqlite3.IntegrityError,self.queue.resolve,self.decision('replace'))
        self.assertEqual(integrity(self.store.path)['versions'],1)
        self.assertEqual(self.queue.conflicts()[0]['state'],'open')
        self.assertEqual(self.queue.conflicts()[0]['actions'],[])

    def test_concurrent_approval_and_counter(self):
        self.proposal()
        accept=self.approval()
        gate=threading.Barrier(2)
        def run(action):
            gate.wait(timeout=10)
            try:
                return self.queue.review(accept) if action=='approve' else self.counter()
            except ValueError:
                if action=='approve':
                    return None
                raise
        with ThreadPoolExecutor(max_workers=2) as pool:
            approval,conflict=pool.map(run,['approve','counter'])
        self.assertEqual(conflict['outcome'],'conflict')
        case=self.queue.conflicts()[0]
        if approval:
            self.assertEqual(case['record_id'],approval['id'])
            self.assertTrue(self.store.search('','DataStudio')[0]['needs_review'])
        else:
            self.assertTrue(self.queue.records()[0]['frozen'])
            self.assertEqual(integrity(self.store.path)['versions'],0)

    def test_conflict_visibility(self):
        original=self.add()
        issue=self.counter(conditions={'工序':'FT'})['conflict_id']
        row=self.store.search('#'+str(original),'DataStudio')[0]
        self.assertEqual(row['status'],'已确认')
        self.assertIn('工序=FT',row['use'])
        self.assertEqual(row['conflict_ids'],[issue])
        self.assertEqual(self.store.trace(original,'DataStudio')['versions'][0],row)
        for filename in ('memory.py','candidates.py'):
            shutil.copyfile(ROOT/filename,self.root/filename)
        def cli(*args):
            result=subprocess.run([sys.executable,'-B','-X','utf8','memory.py',*args],cwd=self.root,
                                  capture_output=True,encoding='utf-8',check=True)
            return json.loads(result.stdout)
        self.assertEqual(cli('pending')[0]['conflict_ids'],[issue])
        report=Path(cli('export','--scope','DataStudio')['path']).read_text(encoding='utf8')
        self.assertIn('未决争议',report)
        self.assertNotIn('不保留前导零',report)
        self.queue.resolve(self.decision('keep'))
        self.assertEqual(cli('pending'),[])

    def test_read_only_legacy_and_idempotent_migration(self):
        with connection(self.queue.path) as con:
            con.executescript("""CREATE TABLE candidates(
                id INTEGER PRIMARY KEY, ticket TEXT,scope TEXT, layer TEXT,topic TEXT,title TEXT,
                body TEXT,source TEXT,event_date TEXT,thread_id TEXT,turn_id TEXT,created_at TEXT,
                topic_key TEXT,body_key TEXT,state TEXT,actor TEXT,reason TEXT,reviewed_at TEXT,record_id INTEGER,
                UNIQUE(scope,body_key),UNIQUE(scope,topic_key,thread_id,turn_id));
                CREATE UNIQUE INDEX one_pending ON candidates(scope,topic_key) WHERE state='pending';""")
            con.execute("""INSERT INTO candidates VALUES (
                9,'old',:scope,:layer,:topic,:title,:body,:source,:event_date,:thread_id,:turn_id,
                '2025-01-01',:topic,:body,'pending',NULL,NULL,NULL,NULL)""",self.item)
        initial=digest(self.queue.path)
        self.assertEqual(self.queue.records()[0]['id'],9)
        self.assertEqual(self.queue.conflicts(),[])
        self.assertEqual(digest(self.queue.path),initial)
        self.assertTrue(self.queue.migrate()['upgraded'])
        self.assertFalse(self.queue.migrate()['upgraded'])
        self.assertEqual(self.queue.records()[0]['id'],9)
        self.assertEqual(self.counter()['id'],9)
        self.assertEqual(len(self.queue.conflicts()[0]['evidence']),2)
