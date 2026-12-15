"""增量复测入口。除本地草稿和回归记录外，不写其他库。"""
import json
import sqlite3
from memory import Store
from regression import Regression
from case_drafts import Drafts


def paused(store):
    return (store.path.parent/'暂停自动复测.flag').exists()


def check_updates(store, trigger='自动检查'):
    result={'ok':True,'warnings':[],'impact':[],'drafts':0,'run':None,'paused':paused(store)}
    try:
        result['drafts']=Drafts(store).sync()['created']
    except (ValueError,TypeError,KeyError,OSError,sqlite3.Error):
        result['warnings'].append('案例草稿同步失败，请检查裁决记录及草稿库')
    try:
        engine=Regression(store)
        result['impact']=engine.impact()
        if result['impact'] and not result['paused']:
            run=engine.run(trigger,changed_only=True)
            if run:
                result.update(run=run['id'],impact=run['changes'],metrics=run['metrics'])
    except (ValueError,TypeError,KeyError,OSError,sqlite3.Error):
        result['warnings'].append('自动复测未完成，请检查规则和运行记录')
    result['ok']=not result['warnings']
    return result


if __name__=='__main__':
    summary=check_updates(Store(create=False),'命令行增量检查')
    print(json.dumps(summary,ensure_ascii=False))
    raise SystemExit(0 if summary['ok'] else 1)
