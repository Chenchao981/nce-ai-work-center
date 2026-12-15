"""回归中心的合成验收。所有数据库及模拟安装均在临时目录。"""
import concurrent.futures
import json
import sqlite3
import sys
import tempfile
import unittest
from collections import Counter
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import memory
import regression
import regression_cases as suite


class RegressionTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.store=memory.Store(self.root/'memory.db')
        self.skills=self.root/'skills'
        self.engine=regression.Regression(self.store,skills=self.skills)

    def test_empty_install_does_not_create_formal_db(self):
        path=self.root/'absent'/'memory.db'
        path.parent.mkdir()
        with patch.object(regression,'DB',path):
            isolated=regression.Regression(None,skills=self.skills)
            self.assertEqual(isolated.data()['impact'],isolated.impact())
            self.assertFalse(isolated.path.exists())
            self.assertEqual(isolated.run()['metrics']['insufficient'],6)
        self.assertFalse(path.exists())

    def test_coverage_and_missing_evidence(self):
        before=memory.digest(self.store.path)
        self.assertIsNone(self.engine.data()['latest'])
        self.assertFalse(self.engine.path.exists())
        run=self.engine.run()
        rows=run['results']
        self.assertEqual(len(rows),30)
        self.assertEqual(len({r['case_id'] for r in rows}),30)
        self.assertEqual(Counter(r['family'] for r in rows),
                         dict.fromkeys('A01 A05 A09 B06 M07 M09 D10 Q08 DJ CVTE'.split(),3))
        self.assertEqual(Counter(r['kind'] for r in rows),{'反例':10,'变体':10,'对照':10})
        m=run['metrics']
        self.assertEqual([m[k] for k in ('passed','failed','skipped','insufficient')],[15,0,9,6])
        self.assertEqual((m['simulation_reproduced'],m['simulation_executable']),(7,7))
        self.assertEqual((m['reproduced'],m['executable'],m['unseen_executed']),(0,0,0))
        for item in rows:
            self.assertTrue(item['input'] and item['expected'] and item['basis'])
            self.assertEqual(item['input_hash'],suite.fingerprint(item['input']))
            if item['mode']==suite.BLIND:
                self.assertFalse(item['actual'])
                self.assertIsNone(item['elapsed_ms'])
                self.assertIn(item['case_id'],m['blocked'])
            elif item['kind']=='对照':
                self.assertIs(item['original_passed'],True)
        self.assertEqual(self.engine.history(run['id']),run)
        self.assertEqual(memory.digest(self.store.path),before)
        self.assertIsNone(self.engine.run(changed_only=True))
        self.assertEqual(len(self.engine.data()['runs']),1)

    def test_changes_in_rule_and_evidence_are_scoped(self):
        evidence=self.root/'source.txt'
        evidence.write_text('合成依据',encoding='utf-8')
        self.engine.run()
        sample=dict(op='add',scope='其他范围',topic='视源-未混批尾箱',title='合成规则',
                    layer='L4',actor='测试',source='样例',source_path=str(evidence),
                    status='已确认',body='合成规则文本')
        self.store.change(sample)
        self.assertEqual(self.engine.impact(),[])
        for i in range(2,16):
            self.store.change(dict(sample,topic='其他'+str(i)))
        sample['scope']='仓库标签自动化'
        rule=self.store.change(sample)
        self.assertEqual(rule['id'],16)
        target=['CVTE-1','CVTE-2','CVTE-3']
        self.assertEqual(self.engine.impact(),target)
        unapproved=self.engine.run(changed_only=True)
        self.assertEqual(unapproved['metrics']['insufficient'],3)
        approved=unapproved['results'][0]['rule_hash']
        # 仅在临时库显式授权本测试样本。真实基线不改。
        with patch.dict(regression.APPROVED_RULE_HASH,{'CVTE':approved}):
            initial=self.engine.run(changed_only=True)
        self.assertEqual(initial['metrics']['passed'],3)
        self.assertTrue(all(r['rule_id']==16 for r in initial['results']))
        evidence.write_text('变更',encoding='utf-8')
        self.assertEqual(self.engine.impact(),target)
        drifted=self.engine.run(changed_only=True)
        self.assertEqual(drifted['metrics']['insufficient'],3)
        evidence.write_text('合成依据',encoding='utf-8')
        self.store.change(dict(sample,op='revise',id=16,body='新版本',reason='试验'))
        updated=self.engine.run(changed_only=True)
        self.assertEqual(updated['metrics']['insufficient'],3)
        self.assertTrue(all(r['rule_id']==17 for r in updated['results']))
        self.assertEqual(self.engine.history(initial['id']),initial)

    def test_reject_unrelated_pilots_at_matching_ids(self):
        evidence=self.root/'unrelated.txt'
        evidence.write_text('无关内容',encoding='utf-8')
        for number in range(1,31):
            scope,topic={16:('仓库标签自动化','视源-未混批尾箱'),
                         30:('DataStudio','电基-完整子批次')}.get(number,('模拟','模拟'+str(number)))
            self.store.change(dict(op='add',scope=scope,topic=topic,title='无关',body='无关',
                                   status='已确认',layer='L4',actor='测试',source='无关资料',
                                   source_path=str(evidence)))
        results=self.engine.run()['results']
        pilots=[r for r in results if r['family'] in ('CVTE','DJ')]
        self.assertEqual({r['rule_id'] for r in pilots},{16,30})
        self.assertEqual([r['status'] for r in pilots],['证据不足']*6)
        self.assertTrue(all(r['simulated_passed'] is True for r in pilots))

    def test_m07_keeps_fractional_change(self):
        sample=dict(comparable=dict(q0=1,p0=10,c0=5,q1=1,p1='10.99',c1=5),
                    total_change=1,new=0,exited=0)
        result=suite.execute('M07',sample)
        self.assertEqual(result,[Decimal('0.99'),0,0,Decimal('0.01')])
        self.assertEqual(suite.encode(result),'["0.99",0,0,"0.01"]')
        sample.update(total_change='1.005',new='0.025',exited='0.03')
        self.assertEqual(suite.execute('M07',sample)[3],Decimal('0.020'))

    def test_a01_empty_block_and_unmatched_keys(self):
        sample=dict(source=[['a','1','x'],['a','2','y'],['a','3','z']],
                    candidate=[['a','1','x']],chunk_size=1)
        self.assertEqual(suite.execute('A01',sample),[2,1,True])
        self.assertEqual([json.loads(x)['key'] for x in suite.chunk_observations(sample)],
                         [['a','2'],['a','3']])
        sample['candidate']=[]
        self.assertEqual(suite.execute('A01',sample),[3,1,True])
        sample['source'],sample['candidate']=sample['candidate'],sample['source']
        self.assertEqual(suite.execute('A01',sample),[3,1,True])
        self.assertEqual(json.loads(suite.chunk_observations(sample)[0])['new_count'],1)

    def test_dj_static_artifacts_detect_changes_and_missing_rows(self):
        case,variant,control=[(s,e) for f,s,e in suite.samples() if f=='DJ']
        for sample,expected in (case,variant,control):
            self.assertEqual(suite.execute('DJ',sample),expected)
        self.assertEqual({r['output'] for r in variant[1]['差异行']},{'回执','良率'})
        sample=case[0]
        sample['明细'][0][3]='9'
        sample['规格'][0][3]='S9'
        sample['良率'][0][4]='99'
        sample['回执']=[]
        changes=suite.execute('DJ',sample)['差异行']
        self.assertEqual([r['output'] for r in changes],['明细','规格','良率','回执'])
        self.assertEqual(changes[2]['diff']['denominator'],['2','99'])
        self.assertEqual(changes[3]['new_count'],0)

    def test_cvte_counts_by_pcs_and_scan_sequence(self):
        tail,variant,full=[(s,e) for f,s,e in suite.samples() if f=='CVTE']
        for sample,expected in (tail,variant,full):
            self.assertEqual(suite.execute('CVTE',sample),expected)
        self.assertNotEqual(suite.execute('CVTE',tail[0],legacy=True),tail[1])
        self.assertEqual(suite.execute('CVTE',full[0],legacy=True),full[1])
        current=suite.execute('CVTE',variant[0])
        old=suite.execute('CVTE',variant[0],legacy=True)
        self.assertEqual([i for i,pair in enumerate(zip(old,current)) if pair[0]!=pair[1]],[0,3])
        self.assertEqual([s[1] for s in current[0]['步骤'] if s[0]=='盘'],[2500,2500,2500,100])
        self.assertEqual(len(current[3]['步骤']),9)  # 8 盒，仍缺 100 PCS
        self.assertEqual(current[4]['隔离签'],0)
        mixed_full=dict(full[0]['cartons'][0],mixed=True)
        mixed_plan=suite.carton_plan(mixed_full,False)
        self.assertEqual(len(mixed_plan['步骤']),9)
        self.assertEqual(mixed_plan['隔离签'],8)

    def test_cvte_reject_unbalanced_reel_box_carton_before_planning(self):
        sample=list(s for f,s,e in suite.samples() if f=='CVTE')[1]['cartons'][0]
        for changes in [dict(pcs=7601),dict(boxes=[5001,2599]),dict(reels=[[2500,2500],[2500,99]]),
                        dict(reels=[[2500,2500],[2600]]),dict(reels=[[2500,2500],[1000,1000,600]]),
                        dict(mixed=0),dict(config=dict(sample['config'],full_pcs=7600)),
                        dict(config=dict(sample['config'],pack='未知')),dict(reels=None)]:
            with self.subTest(changes=changes):
                for legacy in [False,True]:
                    self.assertEqual(suite.carton_plan(dict(sample,**changes),legacy),'待核')

    def test_impact_skill_and_concurrent_run(self):
        skill=self.skills/'nce-reconcile/SKILL.md'
        skill.parent.mkdir(parents=True)
        skill.write_text('旧',encoding='utf-8')
        self.engine.run()
        skill.write_text('新',encoding='utf-8')
        self.assertEqual(set(self.engine.impact()),{f'{k}-{i}' for k in ['Q08','DJ'] for i in (1,2,3)})
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            results=list(pool.map(lambda _:self.engine.run(changed_only=True),range(2)))
        self.assertEqual(sum(r is not None for r in results),1)
        self.assertEqual(self.engine.impact(),[])

    def test_candidate_failure_and_baseline_freeze(self):
        initial=self.engine.run()
        original=suite.execute
        def mismatch(family,sample,legacy=False):
            if family=='A05' and not legacy:
                return ['异常结果']
            return original(family,sample,legacy)
        with patch.object(suite,'execute',mismatch),patch.object(suite,'BASELINE','1.6.1-test'):
            modified=self.engine.run(changed_only=True)
        self.assertEqual(modified['metrics']['regressions'],['A05-3'])
        self.assertEqual(modified['metrics']['failed'],3)
        self.assertTrue(all(r['diffs'] for r in modified['results'] if r['status']=='失败'))
        self.assertNotEqual(initial['results'][0]['baseline'],modified['results'][0]['baseline'])
        self.assertEqual(self.engine.history(initial['id']),initial)
        with memory.connection(self.engine.path) as con:
            with self.assertRaises(sqlite3.IntegrityError):
                con.execute("UPDATE runs SET results='[]'")

    def test_blind_review_appends_and_does_not_score_as_unseen(self):
        initial=self.engine.run()
        key=initial['id']
        for question in self.engine.blind(key):
            self.assertEqual(set(question),{'case_id','input','input_hash'})
        self.assertEqual(len(self.engine.blind(key)),9)
        review=dict(reviewer='评审员甲',evidence='隔离模拟 1',actual='按合成合同逐项核对',passed=True,
                    original='未核合同',original_passed=False,elapsed_ms=1234)
        for invalid in [dict(passed='true'),dict(original_passed=None),dict(evidence=''),
                        dict(actual='password=EXAMPLE'),dict(elapsed_ms=float('nan'))]:
            with self.assertRaises(ValueError):
                self.engine.assess(key,'B06-1',**dict(review,**invalid))
        with self.assertRaises(ValueError):
            self.engine.assess(key,'A01-1',**review)
        after=self.engine.assess(key,'B06-1',**review)
        self.assertEqual(len(self.engine.blind(after['id'])),8)
        self.assertEqual(after['parent_id'],key)
        self.assertEqual(after['metrics']['reproduced'],1)
        self.assertEqual(after['metrics']['unseen_executed'],0)
        self.assertEqual(after['metrics']['skipped'],8)
        self.assertEqual(self.engine.history(key),initial)
        with self.assertRaises(ValueError):
            self.engine.assess(key,'B06-2',**review)
        with self.assertRaises(ValueError):
            self.engine.assess(after['id'],'B06-1',**review)
        self.assertEqual(json.loads(json.dumps(self.engine.data()))['latest'],after)

    def test_assessment_rejects_stale_skill(self):
        key=self.engine.run()['id']
        skill=self.skills/'nce-requirements/SKILL.md'
        skill.parent.mkdir(parents=True)
        skill.write_text('已变更',encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'已变化'):
            self.engine.assess(key,'B06-1',reviewer='甲',evidence='模拟 1',actual='摘要',passed=True)
        self.assertEqual(len(self.engine.data()['runs']),1)

    def test_missing_parser_does_not_pass_or_block_other_cases(self):
        with patch.object(suite,'PARSER',self.root/'missing.py'):
            run=self.engine.run()
        results={r['case_id']:r['status'] for r in run['results']}
        self.assertEqual(results['D10-3'],'证据不足')
        self.assertEqual(results['A05-3'],'通过')


if __name__=='__main__':
    unittest.main()
