"""隔离的工作观察诊断题，不接触本机工作库。"""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from diagnostics import analyze, allowed


DAY = 86400
NOW = DAY * 20000 - 8 * 3600 + 10  # 北京时间 00:00:10


def event(*signals, kind='交付', at=NOW, **kw):
    return dict(at=at, type=kind, signals=list(signals), summary='合成摘要', turn_id='turn-1', **kw)


def task(name, *events, **extra):
    if not events:
        events = (event(),)
    row = dict(id=name, version='1', scope='甲', topic='客户甲·合成主题', kind='核验',
               start=events[0]['at'], end=events[-1]['at'], events=events,
               corrections=None, review=None, reviews=[])
    row.update(extra)
    return row


def result(*tasks):
    return analyze(list(tasks), [], NOW)


class DiagnosisTests(unittest.TestCase):
    def test_signal_with_counterexample(self):
        pairs = [
            (event('原要求遗漏', kind='纠正'), event('新增要求', kind='纠正')),
            (event('未收录'), event('无权限', '未收录')),
            (event('检索遗漏'), event('无权限', '检索遗漏')),
            (event('条件误用'), event(hit='#101', opened='#101')),
            (event('数据矛盾'), event('已核实无误', kind='纠正')),
            (event('来源变化'), event(cited='#102')),
            (event('效率下降'), event(seconds=100)),
        ]
        groups = set()
        for pos, neg in pairs:
            with self.subTest(signal=pos['signals']):
                issue, = result(task('k', pos))['issues']
                groups.add(issue['category'])
                self.assertEqual(issue['risk'], '低')
                self.assertTrue(issue['reason'] and issue['counter'] and issue['action'])
                self.assertEqual(issue['evidence'][0]['turn_id'], 'turn-1')
                self.assertEqual(result(task('k', neg))['issues'], [])
        self.assertEqual(len(groups), 7)

    def test_multiple_causes_and_counter_evidence(self):
        r = event('条件误用', '程序异常', counter='新增范围尚未确认', evidence='凭据甲')
        issues = result(task('k', r))['issues']
        self.assertEqual(len(issues), 2)
        for issue in issues:
            self.assertIn(r['counter'], issue['counter'])
            self.assertEqual(issue['evidence'][0]['source'], '凭据甲')

    def test_no_assumed_failures_or_successes(self):
        rows = [task('x'), task('y', event(kind='需求变化')),
                task('z', event('疑问'), event('已核实无误', kind='补证'))]
        out = result(*rows)
        self.assertFalse(out['issues'])
        self.assertEqual(out['weekly']['unknown'], 3)
        self.assertFalse(out['weekly']['required'])
        self.assertEqual(result()['weekly']['total'], 0)

    def test_late_counter_is_visible_without_overwriting_the_prior_signal(self):
        first = event('未收录', at=NOW-20)
        later = event('已核实无误', kind='补证', evidence='合成库已有记录', counter='已找到有效原文')
        issue, = result(task('a', first, later))['issues']
        self.assertIn('已找到有效原文', issue['counter'])
        self.assertIn('合成库已有记录', issue['counter'])
        self.assertEqual(issue['state'], '待核实')

    def test_critical_and_withdrawn(self):
        for signal in ('错批号', '错客户', '金额依据错误', '误用旧版'):
            row = task('k', event(signal))
            self.assertEqual(result(row)['issues'][0]['risk'], '高')
            self.assertEqual(result(row)['weekly']['required'], ['k'])
        withdrawn = task('z', event('错客户'), event(kind='撤回'))
        out = result(withdrawn)
        self.assertFalse(out['issues'])
        self.assertEqual(out['weekly']['total'], 0)
        self.assertEqual(result(task('k', event(critical=True)))['issues'][0]['risk'], '高')

    def test_independence_and_scope(self):
        a = task('a', event('原要求遗漏'), event('原要求遗漏', kind='纠正'))
        b = task('b', event('原要求遗漏', at=NOW-31*DAY))
        c = task('c', event('原要求遗漏'), scope='乙')
        self.assertEqual([x['risk'] for x in result(a, b, c)['issues']], ['低', '低'])
        b = task('b', event('原要求遗漏', at=NOW-29*DAY))
        out = result(a, b)['issues'][0]
        self.assertEqual(out['risk'], '中')
        self.assertEqual(set(out['tasks']), {'a', 'b'})
        self.assertEqual(result(b, a)['issues'], [out])

    def test_reopen_and_history(self):
        before = task('1', event('调度遗漏', at=NOW-100))
        initial = result(before)['issues'][0]
        self.assertIn('已确认', allowed('待核实'))
        self.assertNotIn('关闭', allowed('待核实'))
        self.assertIn('有措施', allowed('已确认'))
        self.assertIn('复测通过', allowed('有措施'))
        self.assertIn('新任务观察', allowed('复测通过'))
        self.assertIn('关闭', allowed('新任务观察'))
        review = [dict(at=NOW-50, issue=initial['id'], related=['1'],
                       last=NOW-100, state='复测通过', note='已复测，版本甲')]
        fixed = analyze([before], review, NOW)['issues'][0]
        self.assertEqual(fixed['state'], '复测通过')
        self.assertNotEqual(fixed['version'], initial['version'])
        after = task('2', event('调度遗漏'))
        reopened = analyze([before, after], review, NOW)['issues'][0]
        self.assertTrue(reopened['reopened'])
        self.assertEqual(reopened['state'], '待核实')
        self.assertEqual(reopened['history'], review)
        self.assertNotEqual(reopened['version'], fixed['version'])
        updated = task('1', before['events'][0], event('调度遗漏'))
        self.assertTrue(analyze([updated], review, NOW)['issues'][0]['reopened'])

    def test_new_receipt_from_same_task_same_second_or_late(self):
        prior = event('数据矛盾', at=NOW-30)
        initial = task('x', event(at=NOW-100), prior)
        issue = result(initial)['issues'][0]
        actions = [dict(at=NOW-20, issue=issue['id'], related=['x'], last=NOW-30,
                        state='关闭', signals_seen=issue['signals_seen'])]
        for delta in (30, 40):
            new = dict(prior, turn_id='turn-2', at=NOW-delta)
            updated = task('x', initial['events'][0], new, prior)
            again = analyze([updated], actions, NOW)['issues'][0]
            self.assertEqual(again['state'], '待核实')
            self.assertTrue(again['reopened'])
            completed = dict(actions[0], signals_seen=again['signals_seen'])
            replay = analyze([updated], actions+[completed], NOW)['issues'][0]
            self.assertEqual(replay['state'], '关闭')
            self.assertFalse(replay['reopened'])
        neutral = task('x', *initial['events'], event(kind='验收通过'))
        self.assertEqual(analyze([neutral], actions, NOW)['issues'][0]['state'], '关闭')

    def test_sampling_is_stable_stratified_and_blind(self):
        rows = [task(str(i), event(), scope='乙' if i<5 else '甲') for i in range(103)]
        rows[0] = task('0', event('错批号'))
        rows[1] = task('1', event(kind='退回'))
        rows[2] = task('2', event(kind='纠正'))
        original = deepcopy(rows)
        out = result(*rows)['weekly']
        self.assertEqual(original, rows)
        self.assertEqual(set(out['required']), {'0', '1', '2'})
        self.assertEqual(len(set(out['sample'])), 11)
        self.assertEqual(out['total'], 103)
        self.assertEqual(sum(s['total'] for s in out['strata']), 103)
        self.assertTrue(all(s['sampled'] for s in out['strata']))
        self.assertTrue(set(out['sample']) - set(out['required']))
        for row in rows:
            row['review'] = dict(verdict='有问题', first='未知')
            row['reviews'] = [row['review']]
        self.assertEqual(result(*reversed(rows))['weekly']['sample'], out['sample'])

    def test_metrics_and_missing(self):
        no = dict(verdict='无问题', first='通过', minutes=0)
        yes = dict(verdict='有问题', first='未通过', minutes=2)
        unsure = dict(verdict='待核', first='未知', minutes=None)
        rows = [task('a', event('检索遗漏'), review=no, reviews=[no], corrections=0),
                task('b', review=yes, reviews=[yes], corrections=1),
                task('c', event('未收录'), review=unsure, reviews=[unsure]),
                task('d', event('程序异常'), review=yes, reviews=[yes]),
                task('e', event(at=NOW-6*DAY-11))]
        weekly = result(*rows)['weekly']
        self.assertEqual(weekly['unknown'], 1)
        self.assertEqual(weekly['total'], 4)
        self.assertEqual(weekly['minutes'], 4)
        self.assertEqual(weekly['timed'], 3)
        scores = {s['label']: (s['num'], s['den']) for s in weekly['metrics']}
        self.assertEqual(scores['首答通过率'], (1, 2))
        self.assertEqual(scores['误报占比'], (1, 2))
        self.assertEqual(scores['抽样漏报率'], (1, 2))
        empty = result()['weekly']
        self.assertIsNone(empty['minutes'])
        self.assertTrue(all(m['den'] in (None, 0) for m in empty['metrics']))

    def test_sample_includes_non_alert_and_does_not_learn_from_review(self):
        rows = [task(str(i), event('未收录')) for i in range(30)]
        rows[0] = task('0')
        before = result(*rows)['weekly']['sample']
        self.assertIn('0', before)
        self.assertEqual(len(set(before)), 10)
        rows[0]['review'] = dict(verdict='有问题', first='未知', note='漏掉一个步骤')
        after = result(*rows)
        self.assertEqual(before, after['weekly']['sample'])
        self.assertIn('复核发现遗漏', {i['category'] for i in after['issues']})
        self.assertEqual(sum(s['missed'] for s in after['weekly']['strata']), 1)

    def test_candidate_and_alert_are_separate(self):
        rows = [task(str(i), event('条件误用'), candidate=True) for i in range(30)]
        rows[0] = task('0', event('条件误用'), candidate=False)
        rows[1] = task('1', event('条件误用'), candidate=None)
        rows[2] = task('2', candidate=True)
        out = result(*rows)['weekly']
        self.assertEqual({s['candidate']:s['total'] for s in out['strata']},
                         {True:28, False:1, None:1})
        self.assertTrue({'0','1','2'} <= set(out['sample']))

    def test_required_uses_signal_date_not_original_delivery(self):
        old = event(at=NOW-30*DAY)
        start = NOW-6*DAY-10
        rows = [task('a', old, event('错客户', at=start), event(kind='补证')),
                task('b', old, event(kind='退回'), event(kind='纠正')),
                task('c', old, event(kind='验收失败')),
                task('d', old, event(critical=True)),
                task('e', old, event(kind='纠正')),
                task('f', old, event('错批号', at=start-1), event(kind='补证')),
                task('g', old, event(kind='退回'), event(kind='撤回'))]
        weekly = result(*rows)['weekly']
        self.assertEqual(weekly['required'], list('abcde'))
        self.assertEqual(weekly['carryover'], weekly['required'])
        self.assertEqual(weekly['total'], 0)
        self.assertEqual(weekly['sample'], [])
        new = task('h', event(kind='退回'))
        combined = result(*rows, new)['weekly']
        self.assertEqual(combined['required'], list('abcdeh'))
        self.assertEqual(combined['carryover'], list('abcde'))
        for name in ('total', 'sample', 'strata', 'metrics', 'unknown', 'minutes', 'timed'):
            self.assertEqual(combined[name], result(new)['weekly'][name])


if __name__ == '__main__':
    unittest.main()
