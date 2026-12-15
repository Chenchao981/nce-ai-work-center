"""Derived local index. Only the reviewed manifest authorizes reads, never index rows or queries."""
import hashlib
import json
from datetime import date
from pathlib import Path
import re

from memory import SECRET, check, connection, norm, now

INDEX_ID = 0x4e43454b
PARSER_VERSION = 3
FIELDS = 'id scope path title owner kind version effective expires sha256'.split()
ALLOWED = {'.md','.txt','.sql','.py','.toml','.js','.ts','.cs','.ps1'}
APPROVED = '已索引'
PAUSE = '暂停知识索引.flag'


def key(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True).encode()).hexdigest()


def day(value):
    if value in ('',None):
        return now().date().isoformat()
    check(isinstance(value,str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}',value),'日期需为 YYYY-MM-DD')
    return date.fromisoformat(value).isoformat()


def registry(sources):
    result={}
    for source in sources:
        check(isinstance(source,dict) and all(isinstance(source.get(k),str) for k in FIELDS),
              '资料清单字段不完整')
        doc={k:source[k].strip() for k in FIELDS}
        check(all(doc[k] for k in FIELDS if k not in ('effective','expires')), '登记资料字段为空')
        check(doc['id'] not in result and re.fullmatch('[0-9a-fA-F]{64}',doc['sha256']),
              '资料编号重复或缺少有效指纹')
        doc['sha256']=doc['sha256'].lower()
        for k in ('effective','expires'):
            if doc[k]:
                day(doc[k])
        check(not doc['expires'] or doc['effective']<=doc['expires'],'资料日期范围错误')
        result[doc['id']]=doc
    return result


def stamp(doc):
    """Bind all metadata including scope and approved digest."""
    return key([PARSER_VERSION,doc])


def interval(doc,at):
    if doc['effective'] and at<doc['effective']:
        return '未到期'
    if doc['expires'] and at>doc['expires']:
        return '已过期'
    return ''


def read_document(doc,decode=True):
    p=Path(doc['path'])
    if not p.is_absolute() or str(p).startswith(('//','\\\\')) or p.suffix.lower() not in ALLOWED:
        return '解析失败','只支持本机登记的文本、Markdown 与源代码文件',None
    try:
        resolved=p.resolve(strict=True)
        if resolved!=p or not p.is_file():
            return '来源变化','来源路径不一致或不是普通文件',None
        data=p.read_bytes()
    except (OSError,RuntimeError,ValueError):
        return '缺失','原文件缺失或不可读取',None
    if hashlib.sha256(data).hexdigest()!=doc['sha256']:
        return '来源变化','指纹与已复核版本不同，暂停引用，需重新审核',None
    if not decode:
        return '','',None
    try:
        text=data.decode('utf-16' if data.startswith((b'\xff\xfe',b'\xfe\xff')) else 'utf-8-sig')
    except UnicodeError:
        return '解析失败','仅支持 UTF-8 或带字节序标记的 UTF-16',None
    if not text.strip() or '\x00' in text or SECRET.search(text):
        return '解析失败','文件为空、非文本或含疑似凭据，需复核资料',None
    return '','',text.splitlines()


# Only explicit aliases are canonicalized. ASCII identifiers still require a full-token match.
ALIASES={
    '未混批':('没有混批','无混批','不混批','非混批','单一批次'),
    '混批':('不同批次合装','多个批次混装','不同批号合装','多批混装','跨批混装'),
    '尾箱':('未装满的箱子','最后一箱','最后一箱子','不足整箱','不是满箱','不满箱','未满箱','非满箱','尾数箱',
          '没装满','未装满','外箱不足容量','未达到满箱数量','不足满箱'),
    '满箱':('满整箱','已经装满','装满的箱子'),
    '逐盒扫':('一盒一盒扫描','一盒一盒扫','逐个内盒扫描','每盒扫描','逐个扫内盒','逐盒扫描','逐盒扫码',
           '逐箱内盒扫码','一个盒子一个盒子扫','逐个盒子扫','逐个扫描内盒','逐一扫描内盒'),
    '联打':('一起打印','一次打印','合并打印','整箱连打','整箱联打','合打','连打'),
    '扫码':('扫描','读码','扫描条码'),
    '补打':('重打','重新打印','再次打印','补签','重印'),
    '前导零':('开头的零','前面的零','前置零','起始零','开头的0','最前面的0','前导0'),
    '批号':('批次编号','批次号','批次号码','批次'),
    '工序':('工艺步骤',),
    '片号':('晶圆编号','晶圆号'),
    '良率':('良品率','合格率'),
    '上限':('规格上限','上限值','规格高限','规格上线'),
    '下限':('规格下限','下限值','规格低限'),
    '复测':('重测','重新测试'),
    '全流程':('端到端','整个流程','全程'),
    '耗时':('总时长','用时','花费时间','需要多久','需要多长时间','计时'),
    '回执':('回单','处理回执'),
    '寄售':('寄销',),
    '毛利率':('毛利润率',),
    '均价':('平均销售价格','平均销售单价','平均售价','平均单价','综合销售均价'),
    '折让':('销售折让','价格折让'),
    '失效':('已作废','作废'),
}
WORDS={v:k for k,values in ALIASES.items() for v in (k,*values)}
ALIAS_RE=re.compile('|'.join(map(re.escape,sorted(WORDS,key=len,reverse=True))))
ASCII_RE=re.compile(r'[a-z0-9]+(?:[._/-][a-z0-9]+)*')
CHINESE_RE=re.compile(r'[\u3400-\u9fff]+')
STOP=re.compile('为什么|能不能|可不可以|还需要|需要|请问|帮我|查询|查一下|查找|告诉我|有没有|怎么|怎样|如何|什么|是否|哪些|可以|必须|应该|依据是什么|规定|规则|要求|现在|以前|目前|请|吗|呢|的|了|还要|是|要|就|能|在|与|和|对|去|也|并|都|把|该')


def normalized(value):
    return ALIAS_RE.sub(lambda m:WORDS[m[0]],norm(value))


def question_terms(normal):
    # Descriptive phrases in long questions must not erase the client or missing condition.
    normal=normal.replace('箱子明明','').replace('单独扫','逐盒扫')
    normal=re.sub('(?<!补)打标签|打印标签|标签打印','打印',normal)
    # Interrogative determiners are slots for the answer. Preserve their subject and measure.
    normal=re.sub(r'哪(?:一)?(?:张|个|份|条|种|家|位)?|多少|几(?=位|天|次|轮|周|年|月|列|份|张|条|个)|多久|多长时间|谁|何人|何时',' ',normal)
    normal=re.sub(r'(?:根据|参照|查看|看|取|找|选择|用)(?=\s|什么|哪)|(?:选用|使用|采用|依据|按照)(?=\s|什么)',' ',normal)
    normal=re.sub(r'计算时|具体|请帮忙|想知道|想问一下|可否|能否|的时候',' ',normal)
    normal=re.sub(r'尾箱(?:不满|不足)?时','尾箱 ',normal)
    normal=re.sub(r'(?<=标签)(?:丢失|丢|遗失|破损)(?=了?补打)',' ',normal)
    normal=re.sub(r'(?<=复测)(?:看|查)(?=[\u3400-\u9fff])',' ',normal)
    normal=re.sub('标签|分母|分子|保留|保存|确认|签收|凭据|判定|记录|交接|归档|结算|样本|预警',
                  lambda m:' '+m[0]+' ',normal)
    normal=re.sub('能否|我想知道|想了解|有什么|有何|查阅|请给出|还需|这次|本次|那种',' ',normal)
    normal=re.sub('(?:怎么|如何|怎样)(?:处理|选择|选|显示|理解|操作|办|进行)',' ',normal)
    normal=re.sub('未混批|混批|逐盒扫|尾箱|满箱|打印|扫码|联打|补打|前导零|批号|片号|良率|上限|下限|复测|全流程|耗时|寄售|毛利率|均价|折让',
                  lambda m:' '+m[0]+' ',normal)
    return CHINESE_RE.findall(STOP.sub(' ',normal))


def grams(value):
    # Single-character project/customer prefixes are not discarded.
    for block in CHINESE_RE.findall(value):
        yield from block
        yield from (block[i:i+2] for i in range(len(block)-1))


def lexemes(value):
    s=normalized(value)
    return set(ASCII_RE.findall(s))|set(grams(s))


def chunks(doc,lines):
    """Never merge headings. Store only positions and hashes, not full source text."""
    markdown=Path(doc['path']).suffix.lower()=='.md'
    headings={}
    start=None
    size=0
    fenced=None
    for i,raw in enumerate(lines,1):
        stripped=raw.strip()
        fence=re.match(r'^(\x60{3,}|~{3,})',stripped) if markdown else None
        h=re.match(r'^(#{1,6})\s+(.+)$',stripped) if markdown and not fenced else None
        if start and (h or size+len(raw)>760 or i-start>=18 or (not stripped and not fenced and size>200)):
            yield start,i-1,' / '.join(headings.values())
            start=None
            size=0
        if h:
            level=len(h[1])
            headings={k:v for k,v in headings.items() if k<level}
            headings[level]=h[2].strip()
        if fence:
            if not fenced:
                fenced=fence[1][0]
            elif fenced==fence[1][0]:
                fenced=None
        if stripped and start is None:
            start=i
        size+=len(raw)
    if start:
        yield start,len(lines),' / '.join(headings.values())


def initialize(con):
    app=con.execute('PRAGMA application_id').fetchone()[0]
    if not app:
        check(not con.execute('SELECT 1 FROM sqlite_master').fetchone(),'索引文件已有未识别内容')
        con.execute('PRAGMA application_id='+str(INDEX_ID))
        con.execute('CREATE TABLE docs(doc TEXT PRIMARY KEY, stamp TEXT NOT NULL, chunks INTEGER NOT NULL)')
        con.execute('CREATE TABLE chunks(doc TEXT REFERENCES docs ON DELETE CASCADE,first INTEGER,last INTEGER,'
                    'checksum TEXT NOT NULL,PRIMARY KEY(doc,first)) WITHOUT ROWID')
        con.execute('CREATE TABLE terms(token TEXT,doc TEXT,first INTEGER, PRIMARY KEY(token,doc,first),'
                    'FOREIGN KEY(doc,first) REFERENCES chunks ON DELETE CASCADE) WITHOUT ROWID')
        con.execute('CREATE INDEX chunk_terms ON terms(doc,first)')
    check(con.execute('PRAGMA application_id').fetchone()[0]==INDEX_ID,'非本工作中心索引')


def indexed(con):
    check(con.execute('PRAGMA application_id').fetchone()[0]==INDEX_ID,'索引不匹配')
    return {r['doc']:(r['stamp'],r['chunks']) for r in con.execute('SELECT * FROM docs')}


def build(path,docs,force):
    updated=0
    with connection(path) as con:
        con.execute('BEGIN IMMEDIATE')
        initialize(con)
        previous=indexed(con)
        for removed in previous.keys()-docs.keys():
            con.execute('DELETE FROM docs WHERE doc=?',(removed,))
            updated+=1
        for identifier,doc in docs.items():
            prior=previous.get(identifier)
            same=prior and prior[0]==stamp(doc)
            state,_,lines=read_document(doc,decode=force or not same)
            if same and not force and not state:
                continue
            if prior:
                con.execute('DELETE FROM docs WHERE doc=?',(identifier,))
            if state:
                updated+=int(bool(prior))
                continue
            positions=list(chunks(doc,lines))
            check(positions,'未生成有效片段')
            con.execute('INSERT INTO docs VALUES(?,?,?)',(identifier,stamp(doc),len(positions)))
            for start,end,heading in positions:
                part='\n'.join(lines[start-1:end])
                con.execute('INSERT INTO chunks VALUES(?,?,?,?)',(identifier,start,end,key([heading,part])))
                terms=lexemes(' '.join((doc['title'],doc['version'],heading,part)))
                con.executemany('INSERT INTO terms VALUES(?,?,?)',
                                ((t,identifier,start) for t in terms))
            updated+=1
        check(not con.execute('PRAGMA foreign_key_check').fetchone(), '索引引用异常')
        check(not con.execute('SELECT 1 FROM docs d WHERE chunks!=(SELECT count(*) FROM chunks c WHERE c.doc=d.doc)').fetchone(),
              '索引片段数不一致')
    return updated


def matching(con,doc,terms):
    """Intersect identifier anchors or gather lexical candidates only inside this registered document."""
    if not terms:
        return {}
    placeholders=','.join('?' for _ in terms)
    sql=('SELECT DISTINCT c.* FROM terms t JOIN chunks c USING (doc,first) '
         'WHERE t.doc=? AND t.token IN ('+placeholders+') ORDER BY first')
    rows=con.execute(sql,(doc['id'],*terms))
    return {r['first']:(r['last'],r['checksum']) for r in rows}
