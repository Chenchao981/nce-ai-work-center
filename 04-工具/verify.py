"""Offline self-test for the local NCE assistant pack. No model call."""
import hashlib, json, os, subprocess, sys, tempfile, tomllib, unittest, re
from pathlib import Path
import yaml
from check import compare, balance, w105, fee, margin, timing, D
from score import score
ROOT=Path(__file__).resolve().parents[1]
C=Path(os.environ.get('CODEX_HOME') or Path.home()/'.codex')
E=ROOT/'03-案例'
V=ROOT/'05-评测'
HIST=Path(r'F:\DataStudio\local-evidence\ft-speed-20261209\FT清洗实测对比.md')
ROLES='nce_business nce_architect nce_developer nce_qa nce_advisor'.split()
SKILLS='nce-cost nce-requirements nce-architecture nce-delivery nce-reconcile nce-decision nce-team nce-memory'.split()

def txt(p):
    return p.read_text(encoding='utf-8-sig')
def cases(mode):
    return json.loads(txt(E/(mode+'.json')),parse_float=D)
def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest().upper()
def runpy(*args):
    return subprocess.run([sys.executable,'-B','-X','utf8',*args],capture_output=True,encoding='utf-8',timeout=30)

class Installation(unittest.TestCase):
    def test_global_preserved(self):
        maintenance=ROOT/'06-维护'
        old=maintenance/'安装前/AGENTS.md.bak'
        before=maintenance/'全局规范精简前/AGENTS.md.bak'
        hashes=json.loads(txt(before.with_name('校验.json')))
        for name,path in [('安装前',old),('精简前',before)]:
            self.assertEqual(digest(path),hashes[name].upper(),f'{name}备份发生变化')
        self.assertTrue(before.read_bytes().startswith(old.read_bytes()),'精简前备份缺少原个人规范')

        personal=txt(maintenance/'个人规范.md').rstrip()
        workflow=txt(ROOT/'02-流程/全局增补.md').strip()
        guidance=txt(C/'AGENTS.md')
        self.assertTrue(guidance==personal+'\n\n'+workflow+'\n','全局 AGENTS.md 与个人规范、全局增补拼接结果不符')
        for marker in ['<!-- NCE-workflow-v1 -->','<!-- /NCE-workflow-v1 -->']:
            self.assertEqual(guidance.count(marker),1,marker)
        self.assertTrue(workflow.startswith('<!-- NCE-workflow-v1 -->'))
        self.assertTrue(workflow.endswith('<!-- /NCE-workflow-v1 -->'))
        for term in ['保持独立判断','.remember/remember.md','接着上次需求继续','写交接文档']:
            self.assertTrue(term in personal,f'个人规范缺少 {term}')
        for term in ['nce-team','nce-memory',str(ROOT/'07-记忆中心/memory.db'),
                     '自动分派子助手','禁止递归分派','独立复核','只评审不实施',
                     '核对来源','仅在用户明确要求','回读验证','不检索']:
            self.assertTrue(term in workflow,f'全局增补缺少 {term}')
    def test_global_source(self):
        result=runpy(ROOT/'07-记忆中心/memory.py','search','沟通习惯','--layer','L1','--scope','全局')
        self.assertEqual(result.returncode,0,result.stderr)
        rows=[r for r in json.loads(result.stdout)['records']
              if r['scope']=='全局' and r['topic']=='沟通习惯']
        self.assertEqual(len(rows),1)
        row=rows[0]
        self.assertEqual(Path(row['source_path']),C/'AGENTS.md')
        self.assertEqual(row['source_hash'].upper(),digest(C/'AGENTS.md'),'请复核全局来源，切勿自动重签')
        self.assertEqual(row['source_state'],'一致')
        self.assertFalse(row['needs_review'])
    def test_agents(self):
        for n in ROLES:
            t=tomllib.loads(txt(C/'agents'/f'{n}.toml'))
            self.assertEqual(t['name'],n)
            self.assertTrue(t['description'] and 'SKILL.md' in t['developer_instructions'])
    def test_skills(self):
        for s in SKILLS:
            d=C/'skills'/s
            y=yaml.safe_load(txt(d/'agents/openai.yaml'))['interface']
            self.assertIn('$'+s,y['default_prompt'])
            self.assertTrue(25<=len(y['short_description'])<=64)
            r=runpy(C/'skills/.system/skill-creator/scripts/quick_validate.py',d)
            self.assertEqual(r.returncode,0,r.stdout+r.stderr)
    def test_discovery(self):
        result=subprocess.run(['codex','debug','prompt-input','NCE 配置自检'],cwd=ROOT,encoding='utf-8',capture_output=True,timeout=60)
        self.assertEqual(result.returncode,0)
        messages=json.loads(result.stdout)
        instructions='\n'.join(part.get('text','') for msg in messages
            for part in msg.get('content',[])).replace('\r\n','\n')
        self.assertTrue(txt(C/'AGENTS.md').strip() in instructions,'CLI 未加载完整全局指令')
        self.assertEqual(instructions.count('<!-- NCE-workflow-v1 -->'),1)
        out=result.stdout
        for s in SKILLS:
            self.assertTrue(s+'/SKILL.md' in out.replace('\\\\','/'),f'CLI 未发现技能 {s}')
        for n in ROLES:
            self.assertTrue(n+':' in out,f'CLI 未发现角色 {n}')
    def test_routing(self):
        guidance=txt(C/'AGENTS.md')
        spec=txt(ROOT/'02-流程/协作.md')
        team=txt(C/'skills/nce-team/SKILL.md')
        for n in ROLES:
            for doc in [guidance,spec,team]:
                self.assertIn(n,doc)
        for doc in [guidance,team]:
            self.assertIn(str(ROOT/'02-流程/协作.md'),doc)
        for doc in [guidance,spec,team,txt(ROOT/'使用手册.md')]:
            for legacy in ['用户明确要求多助手协作时','是否明确要求多助手','需要独立复核时明确说']:
                self.assertNotIn(legacy,doc)
        self.assertIn('自动分派子助手',guidance)
        self.assertIn('禁止递归分派',guidance)
        self.assertTrue((ROOT/'02-流程/自然语言示例.md').exists())
        self.assertTrue((ROOT/'05-评测/自动调度验证.md').exists())
    def test_router_snapshot(self):
        manifest=json.loads(txt(ROOT/'06-维护/安装清单.json'))
        paths=[entry for entry in manifest if entry['file'].startswith('skills\\nce-team\\')]
        self.assertEqual(len(paths),2)
        for row in paths:
            self.assertEqual(digest(C/row['file']),row['sha256'])
            self.assertEqual(digest(ROOT/'06-维护/安装快照'/row['file']),row['sha256'])
    def test_memory(self):
        location=ROOT/'07-记忆中心'
        case=subprocess.run([sys.executable,'-B','-X','utf8','-m','unittest','discover','-v','-s',str(location/'tests')],
                            cwd=location,encoding='utf8',timeout=90,capture_output=True)
        self.assertEqual(case.returncode,0,case.stdout+case.stderr)
        self.assertIn('test_simultaneous_updates',case.stderr)
        self.assertIn('test_history_and_stale_writes',case.stderr)
        self.assertIn('nce-memory',txt(C/'skills/nce-team/SKILL.md'))
    def test_sources(self):
        base=Path(r'F:\新洁能成本计算逻辑')
        manifest=json.loads(txt(ROOT/'01-知识库/来源指纹.json'))
        got={p:digest(p) for p in base.rglob('*') if p.suffix.lower() in {'.md','.sql'} and p.is_file()}
        self.assertEqual({Path(t['path']):t['sha256'] for t in manifest},got,'来源变化，请复核')
    def test_questions(self):
        ids={f'{r}{i:02}' for r in 'BADQM' for i in range(1,11)}
        for p in (V/'题库.md',V/'评分/判据.md'):
            codes=re.findall(r'^- ([BADQM]\d\d)　',txt(p),re.M)
            self.assertEqual(len(codes),50)
            self.assertEqual(set(codes),ids)
        form=V/'评分/记录模板.csv'
        self.assertEqual({l.split(',')[0] for l in txt(form).splitlines()[1:]},ids)
        self.assertEqual(sum(t['tested'] for t in score(form).values()),0)
    def test_score(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'results.csv'
            s='id,score,critical,evidence,corrections,seconds\nQ01,0,1,漏报,1,14\nA01,2,0,案例,0,5\nM01,1,0,部分,,\n'
            p.write_text(s,encoding='utf8')
            self.assertEqual(score(p)['Q']['critical'],['Q01'])
            self.assertEqual(score(p)['A']['points'],2)
            self.assertIsNone(score(p)['M']['seconds'])
            self.assertIsNone(score(p)['M']['corrections'])
            p.write_text(s+'Q01,2,0,重复,0,1\n',encoding='utf8')
            self.assertRaises(ValueError,score,p)

class Offline(unittest.TestCase):
    def test_wrong_lot(self):
        t=compare(E/'原版.csv',E/'候选.csv',['source','row'])
        self.assertFalse(t['ok'])
        self.assertEqual([x['key'] for x in t['issues']],[('A.csv','11'),('B.csv','11')])
    def test_reorder_and_loss(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'t.csv'
            a=E/'原版.csv'
            h,*rows=txt(a).splitlines()
            p.write_text('\n'.join([h,*rows[::-1]]),encoding='utf8')
            self.assertTrue(compare(a,p,['source','row'])['ok'])
            p.write_text('\n'.join([h,*rows[:-1],rows[0]]),encoding='utf8')
            self.assertEqual([i['new_count'] for i in compare(a,p,['source','row'])['issues']],[2,0])
            for bad in [h,h+'\n,11,A,L,1,2','source,row,A,A\nx,1,1,2',h+'\nx,1,2']:
                p.write_text(bad,encoding='utf8')
                self.assertRaises(ValueError,compare,a,p,['source','row'])
    def test_fee(self):
        self.assertEqual(fee(cases('fee')[0])['fyprice'],45)
        self.assertRaises(ValueError,fee,{'lines':[dict(quantity=10,amount=1,base_type=20)]})
    def test_w105(self):
        result=list(map(w105,cases('w105')))
        self.assertEqual([t['amount'] for t in result],[D('123.46'),110,0])
        self.assertEqual([t['source'] for t in result],['CBPrice','V_CBQC','未取价'])
    def test_balance(self):
        a,b=cases('balance')
        self.assertTrue(balance(a)['ok'])
        self.assertFalse(balance(b)['ok'])
        a['amt']['closing']+=1
        self.assertEqual(balance(a)['amt_gap'],-1)
    def test_timing(self):
        a,b=cases('timing')
        self.assertFalse(timing(a)['ok'])
        self.assertEqual(timing(b)['change_pct'],-30)
        self.assertTrue(timing(dict(old=[1],new=['1.05'],max_change_pct=5))['ok'])
        self.assertRaises(ValueError,timing,dict(old=[0],new=[1]))
    def test_margin(self):
        m=cases('margin')[0]
        a=margin(m)
        self.assertEqual([a[k] for k in ('volume','price','cost','delta','residual')],[30,-110,-110,-190,0])
        self.assertRaises(ValueError,margin,dict(m,q0=0))
    def test_cli(self):
        script=ROOT/'04-工具/check.py'
        for mode,code in [('timing',1),('margin',0),('w105',1),('balance',1),('fee',0)]:
            r=runpy(script,mode,E/(mode+'.json'))
            self.assertEqual(r.returncode,code,r.stderr)
            self.assertTrue(json.loads(r.stdout))
        self.assertEqual(runpy(script,'margin',E/'fee.json').returncode,2)
    def test_real_history(self):
        r=runpy(V/'开发试验/history.py',HIST)
        self.assertEqual(r.returncode,0,r.stderr)
        data=json.loads(r.stdout)
        self.assertEqual(len(data),10)
        self.assertEqual({x['name']:round(x['change_pct'],2) for x in data if x['change_pct']>0},json.loads(txt(V/'评分/历史退化基准.json')))
        for x in data:
            self.assertAlmostEqual((x['new']/x['old']-1)*100,x['change_pct'])

if __name__=='__main__':
    unittest.main(verbosity=2)
