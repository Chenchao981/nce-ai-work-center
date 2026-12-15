"""只读审阅、受限小样本回归和追加式盲评。运行历史独立于正式库和候选库。"""
import argparse
import json
import os
import platform
import sqlite3
import sys
from pathlib import Path
from time import perf_counter

from memory import DB, SECRET, Store, as_id, check, connection, digest, norm, now
import regression_cases as suite


PILOTS = {
    'DJ': ('DataStudio', '电基-完整子批次', 30),
    'CVTE': ('仓库标签自动化', '视源-未混批尾箱', 16),
}
# 经独立核对的版本、正文、主证据指纹和复核状态的联合摘要。不从当前库自动更新。
APPROVED_RULE_HASH = {
    'DJ': 'd02a71340752436f8feaabd7e23d7d4c5d2830f5c9af9dff6fc79d67961d938f',
    'CVTE': 'c5ce97f7c1213e49410bc4c78f97d37c0510ce6208f3faa6794002c2df7ceb9d',
}
OUTPUTS = {
    'A01':'差异总行数、单块最大差异行数、全量一致',
    'A05':'端到端退化、登记阶段退化（各按中位数）',
    'D10':'来源行错误或名称、旧秒数、新秒数、是否退化',
    'M07':'可比毛利变化、新品、退出、剩余差额',
    'Q08':'文件内容种数、唯一源行数',
    'DJ':'按文件及源行核对合成明细、规格、良率分子分母、回执行数与完整批号',
    'CVTE':'各步骤依次为扫码对象、PCS、外箱签、内盒签、铝箔袋签、隔离签。业务签合计不含隔离签。',
}
SCHEMA = (
    """CREATE TABLE IF NOT EXISTS runs (
       id INTEGER PRIMARY KEY, parent_id INTEGER UNIQUE REFERENCES runs(id),
       summary TEXT NOT NULL, results TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS fingerprints (
       case_id TEXT PRIMARY KEY, hash TEXT NOT NULL)""",
    """CREATE TRIGGER IF NOT EXISTS keep_runs BEFORE DELETE ON runs
       BEGIN SELECT RAISE(ABORT,'禁止删除历史'); END""",
    """CREATE TRIGGER IF NOT EXISTS freeze_runs BEFORE UPDATE ON runs
       BEGIN SELECT RAISE(ABORT,'只可追加评审'); END""",
)


def text_field(value, limit):
    check(isinstance(value,str) and 0<len(value.strip())<=limit and '\x00' not in value,
          '请填写长度适中的脱敏摘要')
    check(not SECRET.search(value), '疑似含凭据，请脱敏')
    return value.strip()


def elapsed(start):
    return round((perf_counter()-start)*1000,3)


def file_hash(path):
    try:
        return digest(path)
    except OSError:
        return ''


# A long-lived web process must not label cached Python functions as a newer build.
LOADED={Path(name):file_hash(Path(name)) for name in (__file__,suite.__file__)}


def check_build():
    check(all(file_hash(p)==seen and seen for p,seen in LOADED.items()),
          '复测程序文件已更新，请重开记忆中心再执行')


def display(value):
    return value if isinstance(value,str) else suite.encode(value)


def dependencies(family):
    if family=='D10':
        return [suite.PARSER]
    if family in ('A01','A05','DJ','M07'):
        return [suite.TOOLS]
    return []


def rule_info(store, family):
    if family not in PILOTS:
        return dict(scope='AI工作中心', rule_id=None, rule_version='合成判据 '+suite.BASELINE,
                    rule_hash='', gap='')
    scope, topic, baseline_id = PILOTS[family]
    row = None
    if store is not None and store.path.is_file():
        rows = store.search(topic,scope,history=True)
        row = next((r for r in rows if r['current'] and r['layer']=='L4' and
                    norm(r['scope'])==norm(scope) and norm(r['topic'])==norm(topic)), None)
    if not row:
        return dict(scope=scope, rule_id=None, rule_version='未匹配', rule_hash='',
                    gap='缺少同范围正式规则，仅展示脱敏模拟结果。')
    gap = ''
    if row['status']!='已确认' or row['needs_review'] or row['source_state']!='一致':
        gap = '规则待复核、失效、有争议或缺少一致的来源。'
    elif row['id']!=baseline_id:
        gap = '正式版本与原判据不一致，须另行复核预期。'
    state = {k:row.get(k) for k in ('id','version','status','body','source_hash','source_state',
                                     'needs_review','conflict_ids')}
    rule_hash=suite.fingerprint(suite.encode(state))
    if not gap and rule_hash!=APPROVED_RULE_HASH.get(family):
        gap='规则版本、正文或主证据与已复核基线不一致，仅展示合成输出。'
    return dict(scope=scope, rule_id=row['id'],rule_version=f"#{row['id']} v{row['version']}",
                rule_hash=rule_hash,gap=gap)


def catalog(store, skills):
    hashes = {}
    def file_key(path):
        if path not in hashes:
            hashes[path]=file_hash(path)
        return hashes[path]

    rules = {family:rule_info(store,family) for family in suite.FAMILIES}
    counts = dict.fromkeys(suite.FAMILIES,0)
    cases = []
    for family, sample, expected in suite.samples():
        index = counts[family]
        counts[family]+=1
        title, role, limitation = suite.FAMILIES[family]
        skill = 'nce-'+role
        installed = skills/skill/'SKILL.md'
        template = suite.CENTER/'codex/skills'/skill/'SKILL.md'
        skill_hash = file_key(installed)
        template_hash = file_key(template)
        code = [file_key(Path(__file__)),file_key(Path(suite.__file__))]
        code.extend(file_key(p) for p in dependencies(family))
        mode = suite.BLIND if family in suite.QUESTIONS else suite.LOCAL
        basis = ('规则 #'+str(PILOTS[family][2])+' · 合成模拟' if family in PILOTS
                 else '首轮复盘与评分判据 '+family+' · 合成扩展')
        kind = suite.KINDS[index]
        item = dict(id=family+'-'+str(index+1),family=family,kind=kind,title=title+' · '+kind,
                    skill=skill,skill_hash=skill_hash,template_hash=template_hash,
                    critical=True,mode=mode,basis=basis,limitation=limitation,
                    input=display(sample),input_hash=suite.fingerprint(display(sample)),
                    output=OUTPUTS.get(family,'独立作答与评审依据'),expected=display(expected),
                    baseline=suite.BASELINE+'-'+suite.fingerprint(suite.encode([sample,expected,basis]))[:12],
                    engine_hash=suite.fingerprint(suite.encode(code)),**rules[family])
        if not all(code):
            item['gap']='缺少本次校验所需程序。'
        item['fingerprint']=suite.fingerprint(suite.encode(item))
        cases.append(item)
    return cases


def execute(item):
    result = dict(item, case_id=item['id'], status='未运行', original='', actual='', diffs=[],
                  reason='须在独立会话作答并由独立评审者登记结果。', elapsed_ms=None,
                  original_passed=None, original_type='未执行', simulated_passed=None)
    if item['mode']==suite.BLIND:
        if item['gap']:
            result.update(status='证据不足',reason=item['gap'])
        return result
    sample = item['input'] if item['family']=='D10' else json.loads(item['input'])
    start = perf_counter()
    result['original_type']='模拟旧错'
    try:
        result['original']=display(suite.execute(item['family'],sample,legacy=True))
        result['original_passed']=result['original']==item['expected']
        result['actual']=display(suite.execute(item['family'],sample))
        if item['family']=='A01':
            result['observations']=suite.chunk_observations(sample)
        result['simulated_passed']=result['actual']==item['expected']
        if not result['simulated_passed']:
            result['diffs']=['预期 '+item['expected'],'实际 '+result['actual']]
        if item['gap']:
            result.update(status='证据不足',reason=item['gap'])
        elif item['kind']=='反例' and result['original_passed'] and result['simulated_passed']:
            result.update(status='证据不足',reason='模拟旧错未复现，需核查样本与旧实现。')
        else:
            result.update(status='通过' if result['simulated_passed'] else '失败',reason=item['limitation'])
    except (OSError,ImportError) as exc:
        result.update(status='证据不足',reason='校验程序或样本不可访问 · '+type(exc).__name__)
    except Exception as exc:
        # 保留本题失败，其余独立题继续执行。不得将异常归为匹配。
        result.update(status='失败',reason='校验器异常 · '+type(exc).__name__,diffs=[str(exc)[:300]])
    result['elapsed_ms']=elapsed(start)
    return result


def metrics(rows):
    scored=[r for r in rows if r['status'] in ('通过','失败')]
    examples=[r for r in rows if r['kind']=='反例' and r['original_passed'] is not None]
    simulation=[r for r in examples if r['original_type']=='模拟旧错']
    evaluated=[r for r in examples if r['original_type']=='独立评审']
    regressions=[r['case_id'] for r in scored if r['kind']=='对照' and
                 r['original_passed'] is True and r['status']=='失败']
    blocked=[r['case_id'] for r in rows if r['critical'] and r['status']!='通过']
    by_kind={}
    for kind in suite.KINDS:
        selected=[r for r in rows if r['kind']==kind]
        by_kind[kind]=dict(planned=len(selected),
                           executed=sum(r['status'] in ('通过','失败') for r in selected),
                           passed=sum(r['status']=='通过' for r in selected))
    return dict(planned=len(rows),executed=len(scored),passed=sum(r['status']=='通过' for r in scored),
                failed=sum(r['status']=='失败' for r in scored),
                skipped=sum(r['status']=='未运行' for r in rows),
                insufficient=sum(r['status']=='证据不足' for r in rows),
                simulation_reproduced=sum(not r['original_passed'] for r in simulation),
                simulation_executable=len(simulation),
                reproduced=sum(not r['original_passed'] for r in evaluated),executable=len(evaluated),
                unseen_passed=0,unseen_executed=0,regressions=regressions,blocked=blocked,
                by_kind=by_kind,simulated=sum(r['simulated_passed'] is not None for r in rows),
                scope='本轮所选案例。公开变体不计未见题，模拟旧错不计真实原版，不替代原项目验收。')


class Regression:
    def __init__(self,store,*,skills=None):
        self.store=store
        primary=store.path if store is not None else DB
        self.path=primary.with_name('regression.db' if primary.name.lower()=='memory.db'
                                    else primary.name+'.regression.db')
        self.skills=Path(skills) if skills else Path(os.getenv('CODEX_HOME') or Path.home()/'.codex')/'skills'

    def cases(self):
        return catalog(self.store,self.skills)

    @staticmethod
    def _changes(con,cases):
        previous=dict(con.execute('SELECT case_id,hash FROM fingerprints')) if con else {}
        return [r['id'] for r in cases if previous.get(r['id'])!=r['fingerprint']]

    def impact(self):
        cases=self.cases()
        if not self.path.exists():
            return self._changes(None,cases)
        with connection(self.path,True) as con:
            return self._changes(con,cases)

    @staticmethod
    def _read(con,key):
        row=con.execute('SELECT * FROM runs WHERE id=?',(as_id(key),)).fetchone()
        check(row,'运行记录不存在')
        return dict(json.loads(row['summary']),id=row['id'],results=json.loads(row['results']))

    def history(self,run_id):
        check(self.path.exists(),'运行记录不存在')
        with connection(self.path,True) as con:
            return self._read(con,run_id)

    def blind(self,run_id):
        """仅导出脱敏题面，不能直接将完整运行历史交给作答者。"""
        return [{k:r[k] for k in ('case_id','input','input_hash')}
                for r in self.history(run_id)['results']
                if r['mode']==suite.BLIND and r['status']=='未运行']

    def data(self):
        cases=self.cases()
        if not self.path.exists():
            return dict(cases=cases,runs=[],latest=None,impact=self._changes(None,cases))
        with connection(self.path,True) as con:
            con.execute('BEGIN')
            summaries=[dict(json.loads(row['summary']),id=row['id']) for row in
                       con.execute('SELECT id,summary FROM runs ORDER BY id DESC LIMIT 50')]
            latest=self._read(con,summaries[0]['id']) if summaries else None
            return dict(cases=cases,runs=summaries,latest=latest,impact=self._changes(con,cases))

    @staticmethod
    def _append(con,rows,trigger,changes,start,parent_id=None):
        summary=dict(created_at=now().isoformat(timespec='seconds'),trigger=trigger,parent_id=parent_id,
                     metrics=metrics(rows),elapsed_ms=elapsed(start),changes=changes,
                     environment=f'{platform.system()} · Python {platform.python_version()} · SQLite {sqlite3.sqlite_version}')
        key=con.execute('INSERT INTO runs(parent_id,summary,results) VALUES(?,?,?)',
                        (parent_id,suite.encode(summary),suite.encode(rows))).lastrowid
        return dict(summary,id=key,results=rows)

    def run(self,trigger='手动',changed_only=False):
        check_build()
        check(type(changed_only) is bool,'变更标志无效')
        trigger=text_field(trigger,80)
        start=perf_counter()
        with connection(self.path) as con:
            con.execute('BEGIN IMMEDIATE')
            for ddl in SCHEMA:
                con.execute(ddl)
            cases=self.cases()
            changes=self._changes(con,cases)
            if changed_only and not changes:
                return None
            rows=[execute(item) for item in cases if not changed_only or item['id'] in changes]
            check_build()
            check([c['fingerprint'] for c in cases]==[c['fingerprint'] for c in self.cases()],
                  '运行期间依据发生变化，请重新检查影响范围')
            result=self._append(con,rows,trigger,changes,start)
            con.executemany('INSERT OR REPLACE INTO fingerprints(case_id,hash) VALUES(?,?)',
                            [(r['case_id'],r['fingerprint']) for r in rows])
            return result

    def assess(self,run_id,case_id,*,reviewer,evidence,actual,passed,original='',original_passed=None,
               elapsed_ms=None):
        check_build()
        check(type(passed) is bool and (original_passed is None or type(original_passed) is bool),
              '需明确的评审结论')
        check(isinstance(original,str) and bool(original.strip())==(original_passed is not None),
              '原版作答和评审结论必须同时提供')
        check(elapsed_ms is None or (type(elapsed_ms) in (float,int) and 0<elapsed_ms<sys.float_info.max),
              '耗时应为毫秒数或留空')
        check(self.path.exists(),'运行记录不存在')
        start=perf_counter()
        with connection(self.path) as con:
            con.execute('BEGIN IMMEDIATE')
            parent=self._read(con,run_id)
            check(not con.execute('SELECT 1 FROM runs WHERE parent_id=?',(run_id,)).fetchone(),
                  '已有续评，请刷新')
            rows=parent['results']
            row=next((r for r in rows if r['case_id']==case_id),None)
            check(row and row['mode']==suite.BLIND and row['status']=='未运行','仅允许登记待盲评题')
            current={item['id']:item['fingerprint'] for item in self.cases()}
            check(current.get(case_id)==row['fingerprint'],
                  '本题的题面、程序、规则或技能已变化，请重跑再评审')
            check(all(current.get(r['case_id'])==r['fingerprint'] for r in rows),
                  '本批次另有依据变化，请保留历史并重新执行')
            row.update(status='通过' if passed else '失败', reviewer=text_field(reviewer,80),
                       evidence=text_field(evidence,500),actual=text_field(actual,2000),
                       original=text_field(original,2000) if original_passed is not None else '',
                       original_type='独立评审' if original_passed is not None else '未执行',
                       original_passed=original_passed, elapsed_ms=elapsed_ms,
                       reason='独立评审者登记，仅针对本轮冻结题面，未自动核验人工证据。')
            if not passed:
                row['diffs']=['预期 '+row['expected'],'实际 '+row['actual']]
            return self._append(con,rows,'追加盲评',[],start,run_id)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    actions=parser.add_subparsers(dest='op',required=True)
    actions.add_parser('list')
    actions.add_parser('impact')
    actions.add_parser('history').add_argument('id',type=int)
    actions.add_parser('blind').add_argument('id',type=int)
    actions.add_parser('run').add_argument('--changed-only',action='store_true')
    args=parser.parse_args()
    regression=Regression(Store(DB,create=False) if DB.exists() else None)
    if args.op=='run':
        return regression.run('命令行',args.changed_only)
    if args.op=='history':
        return regression.history(args.id)
    if args.op=='blind':
        return regression.blind(args.id)
    if args.op=='impact':
        return regression.impact()
    return regression.data()


if __name__=='__main__':
    try:
        print(json.dumps(main(),ensure_ascii=False,indent=2))
    except (ValueError,OSError,sqlite3.Error) as exc:
        print(json.dumps(dict(error=str(exc)),ensure_ascii=False))
        sys.exit(2)
