"""Create, validate or restore a consistent local memory/inbox snapshot. Never replace live files."""
import argparse
import json
import shutil
import sqlite3
import sys
from pathlib import Path
from uuid import uuid4

from memory import Store, check, connection, digest, integrity, now, verify, norm
from candidates import Inbox
from regression import Regression
from case_drafts import Drafts
from experts import Experts

NAMES = ('memory.db', 'candidates.db', 'regression.db', 'case_drafts.db', 'experts.db', 'learning.db')


def tables(con):
    return {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def audit(folder):
    folder = Path(folder)
    stats = integrity(folder / NAMES[0])
    with connection(folder / NAMES[0], True) as con:
        records = {r[0]: r[1] for r in con.execute('SELECT id,scope FROM records')}
        check(not con.execute("""SELECT 1 FROM records r LEFT JOIN actions a ON a.record_id=r.id
              WHERE a.id IS NULL OR a.actor!=r.actor OR a.reason!=r.reason OR a.at!=r.created_at""").fetchone(),
              '正式库审计记录不一致')
    for name,table in zip(NAMES[2:],('runs','drafts')):
        if not (folder/name).exists():
            continue
        with connection(folder/name,True) as con:
            check(con.execute('PRAGMA integrity_check').fetchone()[0]=='ok' and
                  not con.execute('PRAGMA foreign_key_check').fetchone(), '案例或复测库损坏')
            stats[table]=con.execute('SELECT count(*) FROM '+table).fetchone()[0]
            if table=='drafts':
                decisions={}
                if (folder/NAMES[1]).exists():
                    with connection(folder/NAMES[1],True) as q:
                        if 'decisions' in tables(q):
                            decisions=dict(q.execute('SELECT id,conflict_id FROM decisions'))
                for row in con.execute('SELECT * FROM drafts'):
                    payload=json.loads(row['payload'])
                    if row['decision_id'] is not None:
                        check(decisions.get(row['decision_id'])==row['conflict_id'],'草稿裁决不匹配')
                    if payload['record_id'] is not None:
                        check(records.get(payload['record_id'])==payload['scope'],'草稿正式记录不匹配')
    if (folder/NAMES[4]).exists():
        with connection(folder/NAMES[4],True) as con:
            check(con.execute('PRAGMA integrity_check').fetchone()[0]=='ok' and
                  not con.execute('PRAGMA foreign_key_check').fetchone(),'专家库校验失败')
            for table in ('work_records','trials','slots','answers','scores'):
                stats[table]=con.execute('SELECT count(*) FROM '+table).fetchone()[0]
    if (folder / NAMES[5]).exists():
        from learning import audit as audit_observations
        with connection(folder/NAMES[5], True) as con:
            stats.update(audit_observations(con))
    if not (folder / NAMES[1]).exists():
        return stats
    with connection(folder / NAMES[1], True) as con:
        check(con.execute('PRAGMA integrity_check').fetchone()[0] == 'ok' and
              not con.execute('PRAGMA foreign_key_check').fetchone(), '候选库完整性错误')
        names = tables(con)
        check('candidates' in names, '缺少候选表')
        ids = {r[0] for r in con.execute('SELECT id FROM candidates')}
        stats['candidates'] = len(ids)
        stats['pending'] = con.execute("SELECT count(*) FROM candidates WHERE state='pending'").fetchone()[0]
        for r in con.execute('SELECT * FROM candidates'):
            check((r['state']=='accepted') == (r['record_id'] is not None), '候选与正式记录不一致')
            if r['record_id'] is not None:
                check(norm(records.get(r['record_id'],'')) == norm(r['scope']), '候选审核关联错误')
        if names & {'conflicts','decisions','evidence'}:
            check({'conflicts','decisions','evidence'} <= names, '冲突审计表缺失')
            issues = {r[0] for r in con.execute('SELECT id FROM conflicts')}
            for table in ('conflicts','decisions','evidence'):
                rows = con.execute('SELECT * FROM '+table)
                stats[table] = 0
                for r in rows:
                    stats[table] += 1
                    for key, valid in [('candidate_id',ids), ('conflict_id',issues),
                                       ('record_id',records), ('history_id',records), ('basis_id',records)]:
                        if key in r.keys() and r[key] is not None:
                            check(r[key] in valid, table+' 关联记录缺失 '+key)
            check(not con.execute("""SELECT 1 FROM conflicts c WHERE c.state='resolved'
              AND NOT EXISTS (SELECT 1 FROM decisions d WHERE d.conflict_id=c.id)""").fetchone(),
                  '已裁决冲突缺少审核历史')
    return stats


def validate(folder):
    folder = Path(folder)
    manifest = json.loads((folder / 'manifest.json').read_text(encoding='utf8'))
    hashes = manifest['sha256']
    check(manifest.get('schema') == 1 and {NAMES[0]} <= set(hashes) <= set(NAMES), '快照清单格式错误')
    for name in NAMES:
        p = folder / name
        check(not p.is_symlink() and p.exists() == (name in hashes), '快照文件不匹配')
        if name in hashes:
            check(p.is_file() and digest(p)==hashes[name], name+' 校验失败')
    check(audit(folder) == manifest['counts'], '快照计数或关系不一致')
    return manifest


def snapshot(store):
    inbox = Inbox(store).path
    stamp = now().strftime('%Y%m%d-%H%M%S-%f')+'-'+uuid4().hex[:8]
    out = store.backups / '配套' / stamp
    out.mkdir(parents=True)
    sources = {'main':NAMES[0]}
    extra={'scores':Regression(store).path,'examples':Drafts(store).path,'experiments':Experts(store).path}
    extra['observed'] = store.path.with_name(NAMES[5])
    # One read transaction pins the rollback-journal databases for the full copy.
    with connection(store.path,True) as con:
        verify(con)
        if inbox.exists():
            con.execute('ATTACH DATABASE ? AS queue', (inbox.as_uri()+'?mode=ro',))
            sources['queue'] = NAMES[1]
        for schema,path in extra.items():
            if path.exists():
                con.execute('ATTACH DATABASE ? AS '+schema,(path.as_uri()+'?mode=ro',))
                sources[schema]=NAMES[{'scores':2,'examples':3,'experiments':4,'observed':5}[schema]]
        con.execute('BEGIN')
        for schema in sources:
            check(con.execute('PRAGMA '+schema+'.journal_mode').fetchone()[0] in ('delete','truncate','persist'),
                  '配套备份只支持本机回滚日志模式')
            con.execute('SELECT count(*) FROM '+schema+'.sqlite_master').fetchone()
        for schema, name in sources.items():
            with connection(out/name) as dest:
                con.backup(dest, name=schema)
        check(all(p.exists()==(key in sources) for key,p in extra.items()),'备份时出现新复测或草稿库，请重试')
        check(inbox.exists()==('queue' in sources), '备份时出现新候选库，请重试')
    manifest = dict(schema=1, created_at=now().isoformat(timespec='seconds'), counts=audit(out),
                    sha256={name:digest(out/name) for name in sources.values()})
    (out/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf8')
    validate(out)
    return out


def restore(folder, dest):
    folder, dest = Path(folder), Path(dest)
    manifest = validate(folder)
    check(not dest.exists() and not dest.is_symlink(),'只允许恢复到全新目录')
    dest.mkdir(parents=True)
    for name in (*manifest['sha256'],'manifest.json'):
        with (folder/name).open('rb') as src, (dest/name).open('xb') as target:
            shutil.copyfileobj(src,target)
    check(validate(dest)==manifest, '恢复内容与备份不符')
    return dest


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='op',required=True)
    sub.add_parser('backup')
    sub.add_parser('verify').add_argument('folder',type=Path)
    action=sub.add_parser('restore-copy')
    action.add_argument('folder',type=Path)
    action.add_argument('destination',type=Path)
    args=parser.parse_args()
    if args.op=='backup':
        path=snapshot(Store(create=False))
    elif args.op=='restore-copy':
        path=restore(args.folder,args.destination)
    else:
        path=args.folder
    print(json.dumps(dict(path=str(path),**validate(path)),ensure_ascii=False,indent=2))


if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    try:
        main()
    except (OSError,KeyError,TypeError,ValueError,sqlite3.Error) as exc:
        sys.exit('快照未通过，请保留原始数据并检查。'+str(exc))
