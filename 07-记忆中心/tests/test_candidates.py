"""合成样本验证，临时目录隔离正式库和候选库。"""
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from memory import ROOT, Store, connection, digest, integrity
from candidates import Inbox


class Tests(unittest.TestCase):
    def setUp(self):
        sandbox=tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.root=Path(sandbox.name)
        self.store=Store(self.root/'memory.db')
        self.inbox=Inbox(self.store)
        self.sample=dict(scope='AI工作中心',layer='L6',topic='示例主题',title='测试摘要',
                         body='验证密码登录的模拟流程',source='合成反馈',event_date='2025-10-01',
                         thread_id=str(uuid4()),turn_id=str(uuid4()))

    def propose(self,**changes):
        return self.inbox.propose(dict(self.sample,**changes))

    def decision(self,op='accept_candidate'):
        item=self.inbox.records()[0]
        return dict(op=op,id=item['id'],ticket=item['ticket'],actor='测试员',reason='测试复核')

    def test_isolated_proposals(self):
        before=digest(self.store.path)
        self.assertEqual(self.inbox.records(),[])
        self.assertFalse(self.inbox.path.exists())
        self.assertEqual(self.propose()['outcome'],'created')
        for changes in [dict(),dict(topic='换名',body='  验证密码登录的模拟流程  ')]:
            self.assertEqual(self.propose(**changes)['outcome'],'duplicate')
        self.propose(scope='PYMS')
        self.assertEqual(len(self.inbox.records()),2)
        self.assertEqual(len(self.inbox.records('PYMS')),1)
        self.assertEqual(self.store.search('','AI工作中心',True),[])
        self.assertEqual(Inbox(Store(self.root/'other.db')).records(),[])
        self.assertEqual(digest(self.store.path),before)
        self.assertIsNone(self.store.latest())

    def test_pending_conflict_is_reported(self):
        first=self.propose()
        for changes in [dict(source='另一版摘要'),dict(turn_id=str(uuid4()))]:
            conflict=self.propose(body='相反的处理方式',**changes)
            self.assertEqual((conflict['outcome'],conflict['id']),('conflict',first['id']))
        self.assertEqual([row['body'] for row in self.inbox.records()],[self.sample['body']])

    def test_reject_untrusted_or_personal_data(self):
        for bad in [dict(scope='全局'),dict(scope='新洁能'),dict(scope='临时项目'),dict(layer='L5'),
                    dict(status='已确认'),dict(thread_id='未知线程'),dict(turn_id='invalid'),
                    dict(source_path='示例'),dict(body='x'*1001),dict(source='x'*301),
                    dict(event_date='9999-01-01'),dict(event_date='2023-02-29')]:
            with self.assertRaises(ValueError):
                self.propose(**bad)
        for value in ('密码=样例','密钥 模拟','token:example','验证码为123456','test@example.invalid',
                      '身份证号 11000020000101000X','银行卡号 6222 2222 2222 2222',
                      '手机号 13800000000','+8613800000000','１３８－００００－００００'):
            for key in ('title','body','topic','source'):
                with self.assertRaises(ValueError) as error:
                    self.propose(**{key:value})
                self.assertNotIn(value,str(error.exception))
        self.assertFalse(self.inbox.path.exists())

    def test_ignore_deduplication(self):
        self.propose()
        ignore=self.decision('ignore_candidate')
        self.inbox.review(ignore)
        self.assertEqual(self.inbox.records(),[])
        self.assertEqual(self.inbox.records(history=True)[0]['state'],'ignored')
        self.assertEqual(self.propose(body='同一轮次的改写')['outcome'],'duplicate')
        self.assertEqual(self.propose(turn_id=str(uuid4()))['outcome'],'duplicate')
        self.assertEqual(self.propose(turn_id=str(uuid4()),body='新的建议')['outcome'],'created')
        self.assertIsNone(self.store.latest())
        self.assertEqual(integrity(self.store.path)['versions'],0)

    def test_approval_and_audit(self):
        self.propose(layer='L4')
        accept=self.decision()
        for changes in [dict(actor=' '),dict(reason=''),dict(ticket='stale'),
                        dict(body='替换内容'),dict(actor='test@example.invalid')]:
            self.assertRaises(ValueError,self.inbox.review,dict(accept,**changes))
        n=self.inbox.review(accept)['id']
        self.assertRaises(ValueError,self.inbox.review,accept)
        self.assertEqual(integrity(self.store.latest())['versions'],0)
        self.assertEqual(integrity(self.store.path)['versions'],1)
        self.assertEqual(self.inbox.records(),[])
        reviewed=self.inbox.records(history=True)[0]
        self.assertEqual((reviewed['record_id'],reviewed['state']),(n,'accepted'))
        row=self.store.search('#'+str(n),'AI工作中心')[0]
        for k in ('thread_id','turn_id','source'):
            self.assertIn(self.sample[k],row['source'])
        self.assertEqual((row['status'],row['actor'],row['reason']),('已确认','测试员','测试复核'))
        self.assertEqual(self.propose()['outcome'],'existing')
        self.assertEqual(self.propose(topic='换主题')['outcome'],'existing')

    def test_formal_conflict_during_review(self):
        self.propose()
        self.store.change(dict(self.sample,op='add',actor='模拟',status='已确认',body='之后新增的正式内容'))
        self.assertRaises(ValueError,self.inbox.review,self.decision())
        self.assertEqual(self.store.data()['records'][0]['body'],'之后新增的正式内容')
        self.assertEqual(len(self.inbox.records()),1)

    def test_atomic_rollback(self):
        self.propose()
        with connection(self.inbox.path) as con:
            con.execute("""CREATE TRIGGER fail BEFORE UPDATE ON candidates
                           BEGIN SELECT RAISE(ABORT,'模拟故障'); END""")
        self.assertRaises(sqlite3.IntegrityError,self.inbox.review,self.decision())
        self.assertEqual(integrity(self.store.path)['versions'],0)
        self.assertEqual(len(self.inbox.records()),1)

    def test_racing_approvals(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            created=list(pool.map(lambda _:self.propose()['outcome'],range(2)))
            self.assertCountEqual(created,['created','duplicate'])
            request=self.decision()
            def submit(_):
                try:
                    return self.inbox.review(request)['ok']
                except ValueError:
                    return False
            self.assertCountEqual(list(pool.map(submit,range(2))),[False,True])
        self.assertEqual(integrity(self.store.path)['versions'],1)

    def test_cli_does_not_publish(self):
        for filename in ('candidates.py','memory.py'):
            shutil.copyfile(ROOT/filename,self.root/filename)
        def call(*args,entry=None,rc=0):
            run=subprocess.run([sys.executable,'-B','-X','utf8',*args],cwd=self.root,encoding='utf-8',
                               input=json.dumps(entry,ensure_ascii=False),capture_output=True,timeout=10)
            self.assertEqual(run.returncode,rc,run.stderr)
            return json.loads(run.stdout)
        invalid=call('candidates.py','propose',entry=dict(self.sample,source='验证码为123456'),rc=2)
        self.assertNotIn('123456',invalid['error'])
        self.assertEqual(call('candidates.py','propose',entry=self.sample)['outcome'],'created')
        self.assertEqual(call('candidates.py','list','--scope','AI工作中心')['total'],1)
        self.assertEqual(call('memory.py','pending'),[])
        self.assertEqual(call('memory.py','export','--scope','AI工作中心','--history')['rows'],0)
