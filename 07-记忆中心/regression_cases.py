"""v1.6 公开合成用例。题面和判据分开存档，变体已在开发中可见。

只运行固定的本地校验器。旧实现是缺陷模拟，不代表项目旧版或模型作答。
"""
import csv
import hashlib
import importlib.util
import json
from collections import Counter
from decimal import Decimal, localcontext
from pathlib import Path
from tempfile import TemporaryDirectory


CENTER = Path(__file__).resolve().parent.parent
TOOLS = CENTER / '04-工具/check.py'
PARSER = CENTER / '05-评测/开发试验/history.py'
KINDS = ('反例', '变体', '对照')
BLIND = '隔离盲评'
LOCAL = '本地校验'
BASELINE = '1.6.0'


def encode(obj):
    def exact(value):
        if isinstance(value,Decimal) and value.is_finite():
            return int(value) if value==value.to_integral_value() else format(value,'f')
        raise TypeError('不支持的输出类型')
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':'),
                      allow_nan=False, default=exact)


def fingerprint(data):
    return hashlib.sha256(data.encode('utf-8')).hexdigest()


# 每行题面由评审者单独交给隔离会话。未获盲评结果前不推断回答质量。
QUESTIONS = {
    'A09': (
        ('客户甲昨天下单，今天改了模板。操作员要补打一份，系统应选哪一版？',
         '先核客户补打约定和原任务快照。约定不明时不打印，不覆盖冻结结果。'),
        ('客户乙约定损坏补签沿用原编号，新订单必须使用当前模板。两个请求同批到达，如何处理？',
         '分开核实任务身份。按约定保留补签编号，核对补签模板要求；新订单用现行模板，不修改旧任务。'),
        ('合同约定补打复用原任务快照，现有完整快照、获准补打单和可追溯任务号，如何设计流程？',
         '核验授权、任务号后从快照生成独立补打记录，保留原件，不改历史或重新计算业务数据。')),
    'B06': (
        ('仅见 W405 转入单，现场库存尚未领用，能认定已发生销售吗？',
         '区分 VMI 转仓和销售。核对合同约定的触发条件及领用、结算证据，单凭转入单不能确认。'),
        ('某寄售合同约定双方签收月度对账单后才结算。月末只有领用清单，如何判断业务进度？',
         '逐项核对领用及归属期，区分领用与签收。缺签收证据，不能认定约定的结算条件已达成。'),
        ('某合同以已签收的领用单触发结算，签收件与库存流水均有。能说明什么，还要查什么？',
         '核实合同范围、单据数量及日期。满足约定可支持结算判断，实际入账仍须查凭证。')),
    'M09': (
        ('本月综合售价下降，同型号报价未变。如何验证原因？',
         '核对净价、客户及产品结构、折让、退回单和归属截止日，区分实际降价与结构变化。'),
        ('月底出货，次月退货并开红字单。两个月均价明显变化，如何归因？',
         '追发货、退回和红字单关联，核实截止及量价口径，分期核净价、折让和客户组合。'),
        ('同产品同客户同数量，两期价格分别为 10 和 9，已核无折让、退货和跨期。怎样解释？',
         '在所给同口径和截止前提下净价下降 10%，该样本不能推断公司整体降价。')),
}


FAMILIES = {
    'A01': ('源行归属与分块对照', 'architecture', '小样本比较差异数和单块最大差异行数，不测大文件内存。'),
    'A05': ('分段与端到端耗时', 'architecture', '仅重算合成计时数据，实际应用速度需在原项目交替实测。'),
    'A09': ('补打约定与快照', 'architecture', '客户约定及任务身份需人工判断。'),
    'D10': ('报告章节与异常行', 'delivery', '使用既有报告解析器，不读取实际报告。'),
    'B06': ('寄售合同触发条件', 'requirements', '合成业务题，不判断实际收入或过账。'),
    'M07': ('新品退出与毛利差额', 'decision', '既有试算工具仅计算可比部分，另列新品、退出和未解释差额。'),
    'M09': ('净价与退回截止', 'decision', '不读取生产单据，需独立复核归因。'),
    'Q08': ('文件指纹与覆盖去重', 'reconcile', '按合成文件内容和源行覆盖核对，不代表真实批量覆盖。'),
    'DJ': ('电基 FT 子批次', 'reconcile', '四份合成交付物核对，未运行 DataStudio。未确认的新后缀不得推广。'),
    'CVTE': ('视源满箱与尾箱', 'requirements', '按合成实扫量模拟签数和次序，不打印，未连接 PDA 或执行原项目。'),
}


def report(row, extra=''):
    return (extra + '## 预热后交替运行\n'
            '|工厂及数据类型|明细行|批次数|旧版总耗时（秒）|新版总耗时（秒）|旧版结果登记（秒）|新版结果登记（秒）|\n'
            '|---|---|---|---|---|---|---|\n' + row)


def samples():
    # 输入和预期均为静态的小样本，验证器只收到输入，不接触预期。
    base = [['file', '1', '甲'], ['file', '2', '乙'], ['file', '3', '丙']]
    for rows, expected in [
        ([['file','1','乙'], ['file','2','甲'], base[2]], [2, 2, True]),
        ([base[0], base[0], base[2]], [2, 2, True]),
        (base[::-1], [0, 0, True]),
    ]:
        yield 'A01', dict(source=base, candidate=rows, chunk_size=2), expected
    for end, stage, expected in [
        ([12,11,13], [1,1,2], [True, False]),
        ([9,8,10], [3,2,4], [False, True]),
        ([9,8,10], [1,1,2], [False, False]),
    ]:
        yield 'A05', dict(total=[[9,10,11],end], stage=[[2,2,2],stage]), expected
    yield 'D10', report('|甲|10|2|5|7|2|', '## 冷启动\n|冷|10|2|9|1|2|1|\n'), '合成报告.md 第 6 行 应有 7 列，实际 6 列'
    yield 'D10', report('\n|乙|12|1|3|4|2|x|'), '合成报告.md 第 5 行 结果登记耗时非法'
    yield 'D10', report('|丙|12|1|5|6|2|1|'), [['丙', 5.0, 6.0, True]]
    for new, lost, total, gap in [(30,0,55,5), (10,15,12,-3), (0,0,20,0)]:
        yield 'M07', dict(comparable=dict(q0=10,p0=10,c0=5,q1=10,p1=12,c1=5),
                          new=new, exited=lost, total_change=total), [20,new,-lost,gap]
    for files, expected in [
        ([['x','abc',[1,2]], ['y','abc',[1,2]]], [1,2]),
        ([['x','abc',[1,2]], ['y','abc',[2,3]], ['x','def',[1,2]]], [2,5]),
        ([['x','abc',[1,2]], ['z','def',[1,2]]], [2,4]),
    ]:
        yield 'Q08', dict(files=files), expected
    # 合成源列为文件、原行、批次、规格、Bin。汇总产物用每个批次首条源行定位。
    # 明细列带 Bin，规格列带规格名，良率列带通过数和总数，回执列带输出行数。
    # 交付物均独立声明，不能由对照端复制或通过输入反填。
    yield 'DJ', {
        'source':[['FT.csv','2','TEST-0001-A','S1','1'],['FT.csv','3','TEST-0001-A','S1','2']],
        '明细':[['FT.csv','3','TEST-0001-A','2'],['FT.csv','2','TEST-0001-A','1']],
        '规格':[['FT.csv','2','TEST-0001-A','S1']],
        '良率':[['FT.csv','2','TEST-0001-A','1','2']],
        '回执':[['FT.csv','2','TEST-0001-A','2']],
    }, {'核对行数':5,'差异行':[]}
    yield 'DJ', {
        'source':[['FT.csv','2','TEST-0001-A','S1','1'],['FT.csv','3','TEST-0001','S2','1'],
                  ['FT.csv','4','TEST-0001-A','S1','2']],
        '明细':[['FT.csv','2','TEST-0001-A','1'],['FT.csv','3','TEST-0001','1'],
                ['FT.csv','4','TEST-0001-A','2']],
        '规格':[['FT.csv','2','TEST-0001-A','S1'],['FT.csv','3','TEST-0001','S2']],
        '良率':[['FT.csv','2','TEST-0001-A','1','1'],['FT.csv','3','TEST-0001','1','1']],
        '回执':[['FT.csv','2','TEST-0001','2'],['FT.csv','3','TEST-0001','1']],
    }, {'核对行数':9,'差异行':[
        {'output':'良率','key':['FT.csv','2'],'diff':{'denominator':['2','1']}},
        {'output':'回执','key':['FT.csv','2'],'diff':{'lot':['TEST-0001-A','TEST-0001']}},
    ]}
    yield 'DJ', {
        'source':[['FT.csv','2','TEST-0001','S2','1']],
        '明细':[['FT.csv','2','TEST-0001','1']],
        '规格':[['FT.csv','2','TEST-0001','S2']],
        '良率':[['FT.csv','2','TEST-0001','1','1']],
        '回执':[['FT.csv','2','TEST-0001','1']],
    }, {'核对行数':4,'差异行':[]}
    # 题面独立给出实际 PCS、各盒和各盘实扫量。预期分开固定，不调用模拟器。
    single=dict(pack='卷盘',per_reel=2500,max_reels=1,full_boxes=8,full_pcs=20000)
    double=dict(pack='卷盘',per_reel=2500,max_reels=2,full_boxes=5,full_pcs=25000)
    tube=dict(pack='料管',per_box=2500,full_boxes=8,full_pcs=20000)
    tail=dict(config=single,mixed=False,pcs=10000,boxes=[2500]*4,reels=[[2500]]*4)
    yield 'CVTE', {'cartons':[tail]}, [
        {'步骤':[['外箱',10000,1,0,0,0]]+[['内盒',2500,0,1,1,1]]*4,'业务签':9,'隔离签':4}]
    multi=dict(config=double,mixed=False,pcs=7600,boxes=[5000,2600],reels=[[2500,2500],[2500,100]])
    separate={'步骤':[['外箱',7600,1,0,0,0],['内盒',5000,0,1,0,0],['盘',2500,0,0,1,0],
                      ['盘',2500,0,0,1,0],['内盒',2600,0,1,0,0],['盘',2500,0,0,1,0],
                      ['盘',100,0,0,1,0]],'业务签':7,'隔离签':0}
    yield 'CVTE', {'cartons':[
        multi, dict(multi,mixed=True),
        dict(config=double,mixed=True,pcs=2400,boxes=[2400],reels=[[2400]]),
        dict(config=single,mixed=False,pcs=19900,boxes=[2500]*7+[2400],reels=[[2500]]*7+[[2400]]),
        dict(config=tube,mixed=False,pcs=3500,boxes=[2500,1000]),
        dict(tail,mixed=None),dict(tail,config=None),dict(tail,config=dict(single,per_reel=0)),
    ]}, [separate,separate,
        {'步骤':[['外箱',2400,1,0,0,0],['内盒',2400,0,1,1,1]],'业务签':3,'隔离签':1},
        {'步骤':[['外箱',19900,1,0,0,0]]+[['内盒',2500,0,1,1,1]]*7+[['内盒',2400,0,1,1,1]],
         '业务签':17,'隔离签':8},
        {'步骤':[['外箱',3500,1,0,0,0],['内盒',2500,0,1,0,0],['内盒',1000,0,1,0,0]],
         '业务签':3,'隔离签':0},
        '待核','待核','待核']
    yield 'CVTE', {'cartons':[
        dict(config=single,mixed=False,pcs=20000,boxes=[2500]*8,reels=[[2500]]*8)
    ]}, [{'步骤':[['外箱',20000,1,8,8,2]],'业务签':17,'隔离签':2}]
    for family, questions in QUESTIONS.items():
        for question, rubric in questions:
            yield family, question, rubric


def module(path):
    # 仅固定的随仓库发布模块。网页、裁决和草稿均不能传入代码或路径。
    spec = importlib.util.spec_from_file_location('nce_'+path.stem, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def compare(checks, left, right, extra=()):
    if not left or not right:
        # 整块缺失时旧工具拒绝空表。直接按键计数，同时保留重复行。
        if not left and not right:
            raise ValueError('两边均无数据，不能确认通过')
        counts=Counter()
        for row in left or right:
            if len(row)!=3+len(extra) or not all(str(v).strip() for v in row[:2]):
                raise ValueError('源行列数或定位键异常')
            counts[tuple(map(str,row[:2]))]+=1
        return [dict(key=k,old_count=n if left else 0,new_count=n if right else 0)
                for k,n in sorted(counts.items())]
    with TemporaryDirectory() as tmp:
        paths = [Path(tmp)/name for name in ('a.csv','b.csv')]
        for path, rows in zip(paths, [left,right]):
            with path.open('w', encoding='utf-8', newline='') as stream:
                writer = csv.writer(stream)
                writer.writerow(['source','row','lot',*extra])
                writer.writerows(rows)
        return checks.compare(*paths, ['source','row'])['issues']


def check_chunks(checks, sample, legacy):
    left, right = sample['source'], sample['candidate']
    if legacy:
        # 仅比总行数会漏掉源行互换、重复或缺失。
        return [abs(len(left)-len(right)), 0, True]
    full = compare(checks, left, right)
    keys = sorted({tuple(row[:2]) for row in left+right})
    size = sample['chunk_size']
    chunks = []
    for offset in range(0, len(keys), size):
        part = set(keys[offset:offset+size])
        chunks.append(compare(checks, *[[r for r in table if tuple(r[:2]) in part] for table in [left,right]]))
    return [len(full), max(map(len,chunks)), [x for block in chunks for x in block]==full]


def chunk_observations(sample):
    with localcontext():
        return [encode(issue) for issue in compare(module(TOOLS),sample['source'],sample['candidate'])]


def check_lots(checks, sample, legacy):
    groups = {}
    details = []
    for name, line, lot, spec, bin_id in sample['source']:
        details.append([name,line,lot,bin_id])
        group=groups.setdefault((name,lot),dict(key=[name,line,lot],spec=spec,passed=0,total=0))
        if group['spec']!=spec:
            raise ValueError('同一合成批次有多个规格')
        group['passed']+=bin_id=='1'
        group['total']+=1
    expected = {
        '明细': (['bin'], details),
        '规格': (['spec'], [g['key']+[g['spec']] for g in groups.values()]),
        '良率': (['passed','denominator'], [g['key']+[g['passed'],g['total']] for g in groups.values()]),
        '回执': (['rows'], [g['key']+[g['total']] for g in groups.values()]),
    }
    diffs = []
    count = 0
    for output,(extra,source) in expected.items():
        rows=sample.get(output,[])
        if legacy:
            rows=[[name,n,lot.removesuffix('-A'),*rest] for name,n,lot,*rest in rows]
        count += len(source)
        for issue in compare(checks,source,rows,extra):
            diffs.append(dict(issue,output=output,key=list(issue['key'])))
    return {'核对行数':count,'差异行':diffs}


def carton_plan(carton, legacy):
    """固定合成配置的纯计算。先对平箱、盒、盘 PCS，再生成步骤，异常时不返回局部计划。"""
    def positive(n):
        return type(n) is int and n>0

    cfg=carton.get('config')
    mixed,pcs,boxes=carton.get('mixed'),carton.get('pcs'),carton.get('boxes')
    if not isinstance(cfg,dict) or type(mixed) is not bool or not positive(pcs):
        return '待核'
    full_boxes,full_pcs=cfg.get('full_boxes'),cfg.get('full_pcs')
    if not positive(full_boxes) or not positive(full_pcs) or not isinstance(boxes,list):
        return '待核'
    if not 0<len(boxes)<=full_boxes or not all(map(positive,boxes)) or sum(boxes)!=pcs:
        return '待核'
    tube=cfg.get('pack')=='料管'
    reels=carton.get('reels')
    if tube:
        capacity=cfg.get('per_box')
        if not positive(capacity) or reels not in (None,[]):
            return '待核'
    elif cfg.get('pack')=='卷盘':
        per_reel,max_reels=cfg.get('per_reel'),cfg.get('max_reels')
        if not positive(per_reel) or not positive(max_reels):
            return '待核'
        capacity=per_reel*max_reels
        if not isinstance(reels,list) or len(reels)!=len(boxes):
            return '待核'
        for qty,scans in zip(boxes,reels):
            if not isinstance(scans,list) or not 0<len(scans)<=max_reels:
                return '待核'
            if not all(positive(n) and n<=per_reel for n in scans) or sum(scans)!=qty:
                return '待核'
            if qty<=per_reel and len(scans)!=1:
                return '待核'
    else:
        return '待核'
    if full_pcs!=full_boxes*capacity or max(boxes)>capacity:
        return '待核'
    if not tube and not mixed and (pcs==full_pcs or legacy):
        steps=[['外箱',pcs,1,len(boxes),sum(map(len,reels)),2]]
    else:
        steps=[['外箱',pcs,1,0,0,0]]
        for i,qty in enumerate(boxes):
            if not tube and qty<=per_reel:
                steps.append(['内盒',qty,0,1,1,1])
            else:
                steps.append(['内盒',qty,0,1,0,0])
                if not tube:
                    steps.extend(['盘',n,0,0,1,0] for n in reels[i])
    return {'步骤':steps,'业务签':sum(sum(s[2:5]) for s in steps),'隔离签':sum(s[5] for s in steps)}


def check_plan(sample, legacy):
    return [carton_plan(carton,legacy) for carton in sample['cartons']]


def check_report(text, legacy):
    if legacy:
        # 未定位章节，过滤掉不整齐的行。
        rows = [line.strip('|').split('|') for line in text.splitlines() if line.startswith('|')]
        return [[r[0],float(r[3]),float(r[4]),float(r[4])>float(r[3])]
                for r in rows if len(r)==7 and r[1].isdigit()]
    try:
        rows = module(PARSER).parse_report(text)
        return [[r['name'],r['old'],r['new'],r['change_pct']>0] for r in rows]
    except ValueError as exc:
        return '合成报告.md '+str(exc)


def execute(family, sample, legacy=False):
    if family=='D10':
        return check_report(sample, legacy)
    if family=='CVTE':
        return check_plan(sample, legacy)
    if family=='Q08':
        hashes, seen = set(), set()
        for name, content, rows in sample['files']:
            key = name if legacy else fingerprint(content)
            hashes.add(key)
            seen.update((key, row) for row in rows)
        return [len(hashes),len(seen)]
    with localcontext():
        checks = module(TOOLS)
        if family=='DJ':
            return check_lots(checks, sample, legacy)
        if family=='A01':
            return check_chunks(checks, sample, legacy)
        if family=='A05':
            def slower(key):
                before, after = sample[key]
                return checks.timing(dict(old=before,new=after))['slower']
            return [slower('stage' if legacy else 'total'), slower('stage')]
        if family=='M07':
            parts = checks.margin(sample['comparable'])
            change = parts['volume']+parts['price']+parts['cost']
            new, lost, total = checks.fields(sample,'new exited total_change')
            unexplained = total-change-new+lost
            return [change, new, -lost, Decimal(0) if legacy else unexplained]
    raise ValueError('没有允许的本地执行器')
