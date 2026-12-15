"""Read-only scoped evidence search and explicit refresh of the derived local index."""
import argparse
import json
from pathlib import Path
import re
import sqlite3
import sys
from time import perf_counter

from memory import Store, SECRET, check, connection, disputes, norm, public, verify
import knowledge_index as idx

UNAVAILABLE='索引不可用，已回退至正式记忆。请核对清单与索引后重建。'
EMPTY='未找到可核实的当前依据。请补充项目、对象、版本或原始资料。'
HASH_ID=re.compile(r'#\s*([0-9]+)')


def check_scope(scope):
    check(isinstance(scope,str) and 0<len(scope.strip())<=64,'须明确指定一个项目范围')
    return norm(scope)


def criteria(query):
    check(isinstance(query,str) and 0<len(query.strip())<=240 and not SECRET.search(query),
          '请填写 1 至 240 个字的非敏感检索词')
    normal=idx.normalized(query)
    numbers=HASH_ID.findall(normal)
    check(len(numbers)<=1 and ('#' not in normal or len(numbers)==1),'请一次查询一个正式记忆编号')
    if numbers:
        check(re.search(r'#\s*[0-9]+(?:[a-z]|[.-][a-z0-9])',normal) is None,'正式记忆编号无效')
        return numbers[0],set(),[]
    ids=set(idx.ASCII_RE.findall(normal))
    fragments=idx.question_terms(normal)
    # Avoid matching questions solely on an interrogative particle.
    check(ids or fragments,'请提供实际检索对象或编号')
    return None,ids,fragments


def relevance(ids,fragments,title,content):
    text=idx.normalized(title+' '+content)
    if not ids<=set(idx.ASCII_RE.findall(text)):
        return None
    topic=idx.normalized(title)
    points=10*len(ids)
    for term in fragments:
        if term=='混批' and not re.search('(?<!未)混批',text):
            return None
        related={'打印':'联打|出签|出外箱签|补打|逐盒扫','扫码':'逐盒扫|实扫',
                 '分组':'分轮|分批|分开统计','算':'计算|公式|分母|分子',
                 '保留':'保存|留存','保存':'保留|留存'}
        if term in related and term not in text and re.search(related[term],text):
            points+=1
            continue
        if term in text:
            points+=len(term)*3+(5 if term in topic else 0)
            continue
        # Require informative adjacent pairs, not isolated characters from two unrelated words.
        if len(term)<4:
            return None
        pairs={term[i:i+2] for i in range(len(term)-1)}
        hits={p for p in pairs if p in text}
        if len(hits)*3<len(pairs)*2 or term[:2] not in hits or term[-2:] not in hits:
            return None
        points+=len(hits)
    return points


def entry_ref(item,body,prefix):
    return prefix+'-'+idx.key([item,body])


def excerpt(text):
    return text[:430]+('…' if len(text)>430 else '')


def focus_excerpt(item,terms):
    # Return an excerpt of the original text around the strongest matching line.
    # Reference identity and original range always bind the full unmodified passage.
    text=item.get('text','')
    if len(text)<=430:
        return
    _,ids,parts=terms
    lines=text.splitlines(keepends=True)
    def strength(line):
        line=idx.normalized(line)
        return 20*len(ids.intersection(idx.ASCII_RE.findall(line)))+sum(len(t) for t in parts if t in line)
    best=max(range(len(lines)),key=lambda i:strength(lines[i]))
    pos=sum(map(len,lines[:best]))
    if len(lines[best])>430:
        offset=min((m.start() for m in idx.ASCII_RE.finditer(norm(lines[best])) if m[0] in ids),default=0)
        pos+=offset
    start=min(len(text)-430,max(0,pos-95))
    item['excerpt']=('…' if start else '')+text[start:start+430]+('…' if start+430<len(text) else '')


def without_text(item):
    return {k:v for k,v in item.items() if k!='text'}


def memory_hit(row,category):
    text=row['body']
    item=dict(record_id=row['id'],source_id='#'+str(row['id']),title=row['title'],
              scope=row['scope'],version='v'+str(row['version']),heading=row['topic'],
              kind='正式记忆 · '+row['layer'],filename=Path(row['source_path']).name,
              line_start=0,line_end=0,status=row['status'],owner=row['actor'],
              source_state=row['source_state'],sha256=row['source_hash'],
              source_note=row['source'] if category!='pending' else '',
              event_date=row['event_date'],use=row['use'],category=category,
              conflict_ids=row['conflict_ids'],reason='正式记忆正文或主题')
    if category=='pending':
        item.update(ref='',excerpt='',text='')
    else:
        item.update(ref=entry_ref(item,text,'M'+str(row['id'])),excerpt=excerpt(text),text=text)
    return item


def document_hit(doc,start,end,heading,part,category):
    historical=category=='historical'
    item=dict(record_id=None,source_id=doc['id'],title=doc['title'],scope=doc['scope'],
              version=doc['version'],heading=heading,kind=doc['kind'],filename=Path(doc['path']).name,
              line_start=start,line_end=end,status='仅历史' if historical else '文档记载',
              sha256=doc['sha256'],owner=doc['owner'],effective=doc['effective'],expires=doc['expires'],
              source_state='一致',category=category,conflict_ids=[],reason='原文、标题或版本',
              use='仅作历史追溯' if historical else '仅证明该版本资料记载，适用条件及现状需核实')
    token=entry_ref(item,part,'D'+idx.stamp(doc)[:24]+'-'+str(start))
    return dict(item,ref=token,excerpt=excerpt(part),text=part)


class Knowledge:
    def __init__(self,store,sources=None):
        self.store=store
        p=store.path
        self.path=p.with_name('knowledge.db' if p.name.lower()=='memory.db' else p.name+'.knowledge.db')
        self.sources=sources

    @property
    def enabled(self):
        return not (self.path.parent/idx.PAUSE).exists()

    def _docs(self):
        if self.sources is not None:
            return idx.registry(self.sources)
        from knowledge_sources import sources_for
        return idx.registry(sources_for(self.store))

    def status(self):
        docs=self._docs()
        enabled=self.enabled
        scopes={doc['scope'] for doc in docs.values()}
        with connection(self.store.path,True) as con:
            verify(con)
            scopes.update(r[0] for r in con.execute('SELECT DISTINCT scope FROM records'))
        registered={}
        warning=''
        if not enabled:
            warning='已暂停知识索引，仍可查正式记忆。'
        elif self.path.exists():
            try:
                with connection(self.path,True) as con:
                    registered=idx.indexed(con)
            except (ValueError,sqlite3.Error,OSError):
                warning=UNAVAILABLE
        sources=[]
        for doc in docs.values():
            previous=registered.get(doc['id'])
            same=previous and previous[0]==idx.stamp(doc)
            state,reason,_=idx.read_document(doc,decode=not same)
            if not state:
                state=idx.interval(doc,idx.day(None))
                if not enabled:
                    state='已暂停'
                elif not state:
                    state=idx.APPROVED if same else '待索引'
            item={k:v for k,v in doc.items() if k!='path'}
            sources.append(dict(item,filename=Path(doc['path']).name,state=state,reason=reason,
                                chunks=previous[1] if same and state in (idx.APPROVED,'已过期') else 0))
        return dict(ok=warning!=UNAVAILABLE,enabled=enabled,scopes=sorted(scopes),sources=sources,
                    indexed=sum(s['state']==idx.APPROVED for s in sources),
                    chunks=sum(s['chunks'] for s in sources),updated=0,warning=warning)

    def refresh(self,force=False):
        check(type(force) is bool,'重建参数错误')
        if not self.enabled:
            return self.status()
        count=idx.build(self.path,self._docs(),force)
        result=self.status()
        result['updated']=count
        return result

    def _rows(self,scope,history,at,record_id=None):
        index=disputes(self.store.path)
        with connection(self.store.path,True) as con:
            verify(con)
            con.create_function('scope_key',1,norm)
            params=[scope,at]
            where='scope_key(scope)=? AND event_date<=?'
            if not history:
                where+=" AND current AND status!='已失效'"
            if record_id is not None:
                where+=' AND identity=(SELECT identity FROM records WHERE id=? AND scope_key(scope)=?)'
                params.extend([record_id,scope])
            rows=con.execute('SELECT * FROM timeline WHERE '+where+' ORDER BY id DESC',params)
            cache={}
            for row in rows:
                historical=not row['current'] or row['status']=='已失效' or row['layer']=='L5'
                if historical and not history:
                    continue
                item=public(row,cache,index)
                category='historical' if historical else 'results'
                if item['needs_review']:
                    category='pending'
                yield item,category

    def _memory(self,query,scope,history,at,terms,mode):
        number,ids,fragments=terms
        for row,category in self._rows(scope,history,at,number):
            title=row['topic']+' '+row['title']
            content=row['body']+' '+row['event_date']
            if number:
                exact=number==str(row['id'])
                if not exact and not (history and row['current']):
                    continue
                score=200 if exact else 100
                reason='编号精确命中' if exact else '同一主题的最新版本'
            elif mode=='baseline':
                old=norm(' '.join(row[k] for k in ('title','topic','scope','body','source','event_date','status','layer')))
                if not all(token in old for token in norm(query).split()):
                    continue
                score=1
                reason='原关键词检索对照'
            else:
                score=relevance(ids,fragments,title,content)
                if score is None:
                    continue
                score+=12 if row['status']=='已确认' else 4
                reason='正式记忆 · '+('精确标识' if ids else '主题或正文')
            item=memory_hit(row,category)
            item['reason']=reason
            yield score,item

    def _documents(self,scope,history,at,terms,warnings,ref=None):
        if not self.enabled:
            warnings.append('已暂停知识索引，仅查正式记忆。')
            return
        docs=[doc for doc in self._docs().values() if norm(doc['scope'])==scope]
        if not docs:
            return
        if not self.path.exists():
            warnings.append('本范围资料尚未建立索引，当前仅查正式记忆。')
            return
        _,ids,fragments=terms
        anchors=ids or set(idx.grams(' '.join(fragments)))
        today=idx.day(None)
        with connection(self.path,True) as con:
            con.execute('BEGIN')
            registered=idx.indexed(con)
            for doc in docs:
                if ref and not ref.startswith('D'+idx.stamp(doc)[:24]+'-'):
                    continue
                interval=idx.interval(doc,at)
                category='results'
                if doc['kind']=='历史验收' or interval or idx.interval(doc,today):
                    if not history or interval=='未到期' or idx.interval(doc,today)=='未到期':
                        continue
                    category='historical'
                state,reason,lines=idx.read_document(doc)
                if state:
                    warnings.append(doc['title']+' · '+state+' · '+reason)
                    continue
                current=registered.get(doc['id'])
                if not current or current[0]!=idx.stamp(doc):
                    warnings.append(doc['title']+' · 待索引')
                    continue
                if ref:
                    first=int(ref.split('-')[1])
                    row=con.execute('SELECT last,checksum FROM chunks WHERE doc=? AND first=?',
                                    (doc['id'],first)).fetchone()
                    positions={first:tuple(row)} if row else {}
                else:
                    positions=idx.matching(con,doc,anchors)
                if not positions:
                    continue
                for start,end,heading in idx.chunks(doc,lines):
                    if start not in positions:
                        continue
                    part='\n'.join(lines[start-1:end])
                    check(positions[start]==(end,idx.key([heading,part])),'索引位置不符')
                    title=' '.join((doc['title'],doc['version'],heading))
                    score=1 if ref else relevance(ids,fragments,title,part)
                    if score is None:
                        continue
                    hit=document_hit(doc,start,end,heading,part,category)
                    hit['reason']='登记资料 · '+('精确标识' if ids else '标题、章节或正文')
                    yield score,hit

    def search(self,query,scope,history=False,at=None,limit=10,mode='indexed'):
        start=perf_counter()
        scope_key=check_scope(scope)
        check(type(history) is bool and type(limit) is int and 1<=limit<=100,'检索参数错误')
        check(mode in ('indexed','baseline','memory'),'检索方式无效')
        at=idx.day(at)
        terms=criteria(query)
        rows=list(self._memory(query,scope_key,history,at,terms,mode))
        warnings=[]
        if not terms[0] and mode=='indexed':
            try:
                docs=list(self._documents(scope_key,history,at,terms,warnings))
                rows.extend(docs)
            except (ValueError,sqlite3.Error,OSError):
                warnings.append(UNAVAILABLE)
        groups={'results':[],'historical':[],'pending':[]}
        for _,row in sorted(rows,key=lambda r:-r[0]):
            group=groups[row['category']]
            if len(group)<limit:
                focus_excerpt(row,terms)
                group.append(without_text(row))
        answer=EMPTY
        if groups['pending']:
            warnings.append('存在需要复核的记忆或依据。请核对缺项、争议和适用条件。')
        if groups['results']:
            first=groups['results'][0]
            loc=first['source_id'] if first['record_id'] else first['filename']+' 第 '+str(first['line_start'])+' 行起'
            answer='匹配证据摘录（'+loc+'）\n'+first['excerpt']+'\n'+first['use']
        elif groups['historical']:
            answer='仅查到历史资料，不能据此认定现行做法。'
        return dict(query=query,scope=scope,history=history,at=at,**groups,
                    warnings=warnings,answer=answer,elapsed_ms=round((perf_counter()-start)*1000,3))

    def evidence(self,ref,scope,history=False,at=None):
        scope=check_scope(scope)
        at=idx.day(at)
        check(type(history) is bool and isinstance(ref,str) and
              re.fullmatch(r'(M[1-9][0-9]{0,18}|D[a-f0-9]{24}-[1-9][0-9]{0,12})-[0-9a-f]{64}',ref),
              '引用格式无效')
        if ref.startswith('M'):
            number=ref.split('-')[0][1:]
            for row,category in self._rows(scope,history,at,number):
                if row['id']==int(number) and category!='pending':
                    item=memory_hit(row,category)
                    if ref==item['ref']:
                        return item
        else:
            for _,item in self._documents(scope,history,at,(None,set(),[]),[],ref):
                if ref==item['ref']:
                    return item
        raise ValueError('该引用已变更、超出范围或无法验证，请重新检索')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='command',required=True)
    sub.add_parser('status')
    sub.add_parser('refresh').add_argument('--force',action='store_true')
    for k in ('search','evidence'):
        cmd=sub.add_parser(k)
        cmd.add_argument('value')
        cmd.add_argument('--scope',required=True)
        cmd.add_argument('--history',action='store_true')
        cmd.add_argument('--at')
        if k=='search':
            cmd.add_argument('--mode',choices=('indexed','memory','baseline'),default='indexed')
    a=parser.parse_args()
    k=Knowledge(Store(create=False))
    if a.command=='refresh':
        return k.refresh(a.force)
    if a.command=='status':
        return k.status()
    if a.command=='evidence':
        return k.evidence(a.value,a.scope,a.history,a.at)
    return k.search(a.value,a.scope,a.history,a.at,mode=a.mode)


if __name__=='__main__':
    try:
        print(json.dumps(main(),ensure_ascii=False,indent=2))
    except (OSError,sqlite3.Error,ValueError) as e:
        print(json.dumps({'error':str(e) if isinstance(e,ValueError) else '本机文件或数据库异常'},ensure_ascii=False))
        sys.exit(2)
