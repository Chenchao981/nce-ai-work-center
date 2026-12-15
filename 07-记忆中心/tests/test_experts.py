"""专家工作及试验仅写临时目录，不调用模型、不读正式结果。"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import runpy
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from memory import ROOT, Store, connection, digest
from experts import Experts, ROLES


class ExpertTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.store=Store(self.root/'memory.db')
        self.skills=self.root/'installed'/'skills'
        for role,(_,skill,_) in ROLES.items():
            path=self.skills/skill/'SKILL.md'
            path.parent.mkdir(parents=True)
            path.write_bytes(('---\r\nname: '+skill+'\r\n---\r\n原版\r\n').encode())
        self.x=Experts(self.store,self.skills)
        self.base=dict(op='expert_record',role='B',scope='合成项目',family='寄售签收',kind='生产反馈',
                       status='已返回',cause='工作方法',issue='遗漏签收条件',actor='审核甲',
                       evidence='对照一',model='测试',reasoning='固定',materials='脱敏卡片')
        self.data=dict(op='expert_trial',role='B',title='签收条件',actor='出题人',model='测试',
                       reasoning='固定',materials='脱敏卡片',permissions='仅此题',repeats=3,rule='核对签收与归属期。',
                       reason='漏项',evidence='合成复核',
                       questions=[dict(id='X'+str(i),family='寄售',kind='变体' if i<5 else '对照',
                                       prompt='场景'+str(i),rubric='判据'+str(i)) for i in range(10)])

    def role(self,code='B'):
        return next(r for r in self.x.data()['roles'] if r['role']==code)

    def trial(self):
        key=self.x.change(self.data)['id']
        return key,self.x.packet(key)

    def submit(self,key,slots):
        rows=[dict(token=r['token'],answer='核实' if r['arm']=='B' or int(r['qid'][1:])>=5 else '缺项',
                   seconds=6,calls=1) for r in slots]
        self.x.change(dict(op='expert_answers',id=key,rows=rows))
        return rows

    def score(self,key,reviewer='独立者'):
        return dict(op='expert_scores',id=key,reviewer=reviewer,
                    rows=[dict(token=r['token'],score=2 if r['answer']=='核实' else 1,
                               critical=False,evidence='核对结果') for r in self.x.blind(key)])

    def test_no_db_side_effects_and_missing_skill(self):
        self.assertEqual(len(self.x.data()['roles']),6)
        self.assertFalse(self.x.path.exists())
        other=Experts(self.store,self.root/'missing')
        self.assertEqual(other.data()['roles'][0]['skill_hash'],'')
        self.assertRaises(ValueError,other.change,self.data)
        self.assertEqual(other.data()['trials'],[])

    def test_legacy_score_template_unchanged(self):
        template=ROOT.parent/'05-评测/评分/记录模板.csv'
        old=digest(template)
        score=runpy.run_path(str(ROOT.parent/'04-工具/score.py'))['score']
        rows=score(template)
        self.assertEqual(sum(r['untested'] for r in rows.values()),50)
        self.assertEqual(digest(template),old)

    def test_metrics_missing_and_versions(self):
        self.assertIsNone(self.role()['metrics']['seconds_median'])
        result=self.x.change(self.base)
        self.assertEqual(self.x.change(self.base),result)
        self.x.change(dict(self.base,score=1,corrections=1,seconds=4,review_seconds=12,evidence='对照二'))
        self.x.change(dict(self.base,score=2,cause='无',corrections=0,seconds=7,evidence='对照三'))
        self.x.change(dict(self.base,status='失败',model='新模型',cause='程序缺陷',evidence='对照四'))
        role=self.role()
        self.assertEqual(len(role['versions']),2)
        m=role['metrics']
        self.assertEqual((m['total'],m['scored'],m['missing'],m['failed']),(4,2,2,1))
        self.assertEqual((m['passed'],m['first_pass'],m['first_samples']),(1,1,2))
        self.assertEqual((m['seconds_median'],m['seconds_p95'],m['corrections']),(5.5,7,1))
        self.assertEqual(m['review_seconds'],12)
        self.assertIsNone(m['calls'])
        s=role['suggestions']
        self.assertTrue(s[0]['rule'])
        self.assertFalse(s[1]['rule'])

    def test_bad_work_rows(self):
        for item in [dict(role='X'),dict(score=False),dict(status='未测',score=2),dict(calls=.2),
                     dict(score=1,critical=True),dict(evidence='password=FAKE'),dict(seconds=float('inf')),
                     dict(secret='非法字段'),dict(scope='https://example.org'),dict(actor='')]:
            self.assertRaises(ValueError,self.x.change,dict(self.base,**item))
        self.assertEqual(self.role()['metrics']['total'],0)

    def test_dispatch(self):
        task=dict(self.base,role='S',should_call=['B','Q'],actual_call=['Q','B'],returned=True,included=False)
        self.x.change(task)
        self.x.change(dict(task,should_call=[],actual_call=[],returned=None,included=None,evidence='简单问答'))
        self.x.change(dict(task,actual_call=['Q'],returned=False,evidence='未交回'))
        self.x.change(dict(task,should_call='',actual_call='',returned=None,included=None,evidence='未记录'))
        m=self.role('S')['metrics']
        self.assertEqual((m['matched'],m['dispatch_samples'],m['returned'],m['return_samples']),(2,3,1,2))
        self.assertEqual(m['included'],0)
        self.assertRaises(ValueError,self.x.change,dict(task,actual_call=['未知']))

    def test_freeze_isolation_and_control(self):
        original=digest(self.store.path)
        installed=self.skills/'nce-requirements/SKILL.md'
        baseline=digest(installed)
        key,slots=self.trial()
        self.assertEqual(self.x.change(self.data)['id'],key)
        self.assertEqual(self.x.packet(key),slots)
        trial=self.x.detail(key)
        self.assertEqual((trial['count'],trial['families'],trial['planned']),(10,1,60))
        self.assertNotIn('原版',trial['diff'])
        self.assertNotIn(str(self.root),str(self.x.data()))
        self.assertEqual(len({s['token'] for s in slots}),60)
        self.assertEqual(len({(s['qid'],s['round'],s['arm']) for s in slots}),60)
        for s in slots:
            self.assertNotIn('判据',str(s))
            self.assertEqual(s['skill_hash'],digest(self.root/trial['folder']/s['arm']/'nce-requirements/SKILL.md'))
            self.assertEqual(self.data['rule'] in s['skill'],s['arm']=='B')
        self.assertRaises(ValueError,self.x.blind,key)
        self.submit(key,slots)
        self.assertFalse(self.x.packet(key))
        blind=self.x.blind(key)
        self.assertTrue(all(set(r)=={'token','prompt','answer','rubric'} for r in blind))
        self.assertFalse({r['token'] for r in blind}&{s['token'] for s in slots})
        self.assertEqual(self.x.detail(key)['decision'],'待盲评')
        score=self.score(key)
        self.x.change(score)
        self.assertFalse(self.x.blind(key,'独立者'))
        after=self.x.detail(key)
        self.assertEqual(after['decision'],'可提交人工审阅')
        self.assertEqual((after['A']['passed'],after['B']['passed']),(15,30))
        self.assertEqual(len(after['pairs']),30)
        self.assertEqual(digest(installed),baseline)
        self.assertEqual(digest(self.store.path),original)
        self.assertRaises(ValueError,self.x.change,score)
        with connection(self.x.path) as con:
            for table in ('trials','slots','answers','scores'):
                self.assertRaises(sqlite3.IntegrityError,con.execute,'DELETE FROM '+table)

    def test_duplicate_and_invalid_fields(self):
        q=self.data['questions'][0]
        for changes in [dict(repeats=0),dict(repeats=True),dict(rule='要求甲\n要求乙'),
                        dict(rule='原版'),dict(questions=[]),dict(questions=[q,dict(q,id='不同')]),
                        dict(questions=[q,dict(q,prompt='不同')]),dict(questions=[dict(q,rubric='')]),
                        dict(questions=[dict(q,kind='未知')]),dict(permissions='')]:
            self.assertRaises(ValueError,self.x.change,dict(self.data,**changes))

    def test_atomic_batch_and_cross_trial(self):
        key,slots=self.trial()
        another=self.x.change(dict(self.data,title='新试验'))['id']
        row=dict(token=slots[0]['token'],answer='作答')
        self.assertRaises(ValueError,self.x.change,dict(op='expert_answers',id=another,rows=[row]))
        for bad in [row,dict(row,token='无效'),dict(row,seconds=-5),dict(row,answer='')]:
            self.assertRaises(ValueError,self.x.change,dict(op='expert_answers',id=key,rows=[row,bad]))
            self.assertEqual(len(self.x.packet(key)),60)
        self.submit(key,slots[:1])
        self.assertEqual(len(self.x.packet(key)),59)
        self.assertRaises(ValueError,self.x.blind,key)
        self.submit(key,slots[1:])
        score=self.score(key)
        self.assertRaises(ValueError,self.x.change,dict(score,reviewer='出题人'))
        self.assertRaises(ValueError,self.x.change,dict(score,rows=[dict(score['rows'][0],token=row['token'])]))
        self.assertRaises(ValueError,self.x.change,dict(score,rows=[dict(score['rows'][0],score=2,critical=True)]))
        self.x.change(dict(score,rows=score['rows'][:1]))
        self.assertEqual(len(self.x.blind(key,'独立者')),59)
        self.assertFalse(self.x.detail(key)['pairs'])
        self.assertEqual(self.x.detail(key)['A']['scored'],0)

    def test_disagreement_preserved(self):
        key,slots=self.trial()
        self.submit(key,slots)
        score=self.score(key)
        self.x.change(score)
        other=dict(score,reviewer='独立乙',rows=[dict(score['rows'][0],score=0,critical=True)])
        self.x.change(other)
        t=self.x.detail(key)
        self.assertEqual((t['scored'],t['disagreements'],t['reviews']),(59,1,61))
        self.assertEqual(t['decision'],'待复核')

    def test_normal_regression_blocks_upgrade(self):
        key,slots=self.trial()
        self.submit(key,slots)
        score=self.score(key)
        with connection(self.x.path,True) as con:
            bad=con.execute("SELECT blind FROM slots WHERE qid='X5' AND arm='B' LIMIT 1").fetchone()[0]
        next(r for r in score['rows'] if r['token']==bad).update(score=0,critical=True)
        self.x.change(score)
        t=self.x.detail(key)
        self.assertEqual(t['decision'],'保持现行版')
        self.assertIn('X5 对照退化',t['blocks'])
        self.assertIn('X5 新增重大错误',t['blocks'])

    def test_concurrent_and_stale(self):
        key,slots=self.trial()
        def submit(_):
            try:
                self.submit(key,slots)
                return True
            except ValueError:
                return False
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(submit,range(2))),1)
        score=self.score(key)
        (self.skills/'nce-requirements/SKILL.md').write_text('新规则',encoding='utf8')
        self.assertRaises(ValueError,self.x.change,score)
        self.assertRaises(ValueError,self.x.packet,key)
        self.assertIn('现行技能或核对依据已变化',self.x.detail(key)['blocks'])
