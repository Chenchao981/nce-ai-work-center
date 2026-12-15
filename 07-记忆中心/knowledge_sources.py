"""Local, explicitly reviewed source list. The HTTP service never accepts paths."""
import argparse
import json
from pathlib import Path
from uuid import uuid4
from memory import DB,ROOT,check,digest
from knowledge_index import read_document, registry

CATALOG=ROOT.parent/'01-知识库'/'资料清单.json'


def parse(path):
    data=json.loads(path.read_text(encoding='utf-8-sig'))
    check(isinstance(data,list),'资料清单应为数组')
    docs=list(registry(data).values())
    seen=set()
    for doc in docs:
        p=Path(doc['path'])
        check(p.is_absolute() and not doc['path'].startswith(('//','\\\\')) and '..' not in p.parts,
              '仅支持本机完整路径')
        check(p not in seen,'同一文件不能重复或跨范围登记')
        seen.add(p)
    return docs


def sources_for(store):
    # Clones, temporary stores and restored copies must not pull records from this machine.
    if store.path.resolve()!=DB.resolve() or not CATALOG.exists():
        return []
    check(not CATALOG.is_symlink(),'请核对本机资料清单位置')
    return parse(CATALOG)


def check_source_list(docs):
    for row in docs:
        state,reason,_=read_document(row)
        check(not state,row['id']+' '+state+' '+reason)


def install(path,previous):
    docs=parse(path)
    check_source_list(docs)
    CATALOG.parent.mkdir(exist_ok=True)
    check(not CATALOG.is_symlink(),'清单位置异常')
    tmp=CATALOG.with_name('清单-'+uuid4().hex+'.tmp')
    with tmp.open('x',encoding='utf8') as f:
        json.dump(docs,f,ensure_ascii=False,indent=2)
    try:
        if CATALOG.exists():
            check(previous==digest(CATALOG),'原清单已变化，请重新复核')
            archive=CATALOG.parent/'清单历史'
            archive.mkdir(exist_ok=True)
            backup=archive/(previous+'.json')
            if not backup.exists():
                with backup.open('xb') as f:
                    f.write(CATALOG.read_bytes())
            check(digest(backup)==previous and digest(CATALOG)==previous,'旧清单校验失败')
            tmp.replace(CATALOG)
        else:
            check(previous=='new','首次登记须明确 new')
            # Hard link provides create-if-absent semantics on the local volume.
            CATALOG.hardlink_to(tmp)
        return {'registered':len(docs),'sha256':digest(CATALOG)}
    finally:
        tmp.unlink(missing_ok=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('file',type=Path)
    parser.add_argument('--apply-reviewed',metavar='PREVIOUS_SHA256_OR_new')
    args=parser.parse_args()
    if args.apply_reviewed:
        print(install(args.file,args.apply_reviewed))
    else:
        rows=parse(args.file)
        check_source_list(rows)
        print('仅检查通过',len(rows),'原清单',digest(CATALOG) if CATALOG.exists() else 'new')
