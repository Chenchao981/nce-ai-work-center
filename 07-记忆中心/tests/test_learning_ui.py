"""Run directly with local Edge. Test data goes to a temporary directory."""
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
import threading
import time
import sys
import subprocess
import os

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from serve import make_server
from memory import Store,ROOT,digest


def run():
    with TemporaryDirectory() as tmp:
        store=Store(Path(tmp)/'memory.db')
        before=digest(store.path)
        with make_server(store) as srv:
            t=int(time.time())-2
            ev=dict(thread_id=str(uuid4()),turn_id=str(uuid4()),part='主任务',at=t,
                    topic='样例厂标识核查',scope='AI工作中心',kind='验收',title='验收标识',
                    signals=['错批号'],critical=False,type='风险',summary='示例 <b>原文</b> 需核对')
            srv.learning.ingest(dict(start=t,end=t,threads=1,turns=1,events=[ev],complete=True))
            thread=threading.Thread(target=srv.serve_forever,daemon=True)
            thread.start()
            try:
                env=os.environ.copy()
                env.setdefault('NODE_PATH',str(Path.home()/'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules'))
                subprocess.run(['node',str(ROOT/'tests/learning.cjs'),f'http://127.0.0.1:{srv.server_port}'],
                               check=True,env=env,timeout=60)
            finally:
                srv.shutdown()
                thread.join()
            data=srv.learning.data()
            assert data['tasks'][0]['review']['minutes']==3
            assert data['issues'][0]['state']=='已确认'
            assert digest(store.path)==before


if __name__=='__main__':
    run()
