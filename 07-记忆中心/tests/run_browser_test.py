from pathlib import Path
from tempfile import TemporaryDirectory
import threading, sys, os, subprocess
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from memory import Store,ROOT
from serve import make_server

def run():
    folder=ROOT/'验收'/'模拟界面'
    folder.mkdir(exist_ok=True)
    with TemporaryDirectory() as t:
        db=Path(t)/'ui-sandbox.db'
        Store(db).change(dict(op='add',scope='模拟',topic='示例',layer='L2',title='W105 模拟记录',body='仅用于页面复测',actor='模拟人员',source='隔离样本'))
        with make_server(Store(db,create=False)) as srv:
            thread=threading.Thread(target=srv.serve_forever,daemon=True)
            thread.start()
            try:
                env=os.environ.copy()
                env['NODE_PATH']=str(Path.home()/'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules')
                subprocess.run(['node',str(ROOT/'tests/browser_test.cjs'),f'http://127.0.0.1:{srv.server_port}/',str(folder)],check=True,env=env,timeout=65)
            finally:
                srv.shutdown()
                thread.join()

if __name__=='__main__':
    run()
