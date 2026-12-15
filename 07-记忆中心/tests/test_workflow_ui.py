"""Run directly with Edge and Playwright, using synthetic data only."""
import os
from pathlib import Path
import subprocess
import sys
import threading
from tempfile import TemporaryDirectory
from uuid import uuid4

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from case_drafts import Drafts
from regression import Regression
from candidates import Inbox
from memory import ROOT,Store
from serve import make_server


def run():
    folder=ROOT/'验收'/'模拟界面'/uuid4().hex
    folder.mkdir(parents=True)
    print('本次截图',folder,flush=True)
    with TemporaryDirectory() as tmp:
        store=Store(Path(tmp)/'memory.db')
        q=Inbox(store)
        base=dict(scope='DataStudio',layer='L4',topic='模拟厂 · 前导零',title='合成样本的批号格式',
                  body='完整保留前导零',conditions={'工厂':'模拟甲厂','工序':'FT'},source='初次核对的合成资料',
                  thread_id=str(uuid4()),turn_id=str(uuid4()),event_date='2026-01-01')
        q.propose(base)
        q.propose(dict(base,turn_id=str(uuid4()),body='去除前导零',source='第二次模拟反馈'))
        formal=store.change(dict(op='add',layer='L4',scope='PYMS',title='合成查询',topic='批次展示',
                            status='已确认',body='按查询结果排序',source='对照样例',actor='模拟人员'))
        q.propose(dict(base,scope='PYMS',topic='批次展示',title='合成查询',body='按全量结果排序',
                       conditions={},turn_id=str(uuid4()),target_id=formal['id']))
        with make_server(store) as srv:
            thread=threading.Thread(target=srv.serve_forever,daemon=True)
            thread.start()
            try:
                env=os.environ.copy()
                env.setdefault('NODE_PATH',str(Path.home()/'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules'))
                subprocess.run(['node',str(ROOT/'tests/workflow.cjs'),f'http://127.0.0.1:{srv.server_port}',str(folder)],
                               check=True,env=env,timeout=80)
            finally:
                srv.shutdown()
                thread.join()
        assert len(Drafts(store).records())==3
        assert len(Drafts(store).records(history=True))==4
        assert Regression(store).data()['latest']['metrics']['failed']==1
        assert len(q.records())==0
        assert len(store.data()['records'])==2
        assert all(r['state']=='resolved' for r in q.conflicts())


if __name__=='__main__':
    run()
