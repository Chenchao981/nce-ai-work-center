"""Real browser, synthetic database and synthetic skills. Run directly."""
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
import threading
import sys
import subprocess
import os

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from serve import make_server
from experts import Experts
from memory import Store,ROOT,digest
from knowledge import Knowledge
from pair_backup import snapshot,restore


def run():
    out=ROOT/'验收'/'模拟界面'/uuid4().hex
    out.mkdir(parents=True)
    print(out,flush=True)
    with TemporaryDirectory() as tmp:
        base=Path(tmp)
        store=Store(base/'memory.db')
        skill=base/'skills/nce-requirements/SKILL.md'
        skill.parent.mkdir(parents=True)
        skill.write_text('合成题仅据合同计算',encoding='utf8')
        with make_server(store) as srv:
            srv.experts=Experts(store,skills=base/'skills')
            doc=base/'demo.md'
            doc.write_text('# 合成仓库\n\n模拟客户的物料 A01 逐盒扫描 <b>只读</b>。',encoding='utf8')
            srv.knowledge=Knowledge(store,[dict(id='D1',scope='模拟仓库',title='合成仓库',path=str(doc),
                owner='甲',version='v1',effective='',expires='',sha256=digest(doc),kind='项目规范')])
            thread=threading.Thread(target=srv.serve_forever,daemon=True)
            thread.start()
            try:
                env=os.environ.copy()
                env.setdefault('NODE_PATH',str(Path.home()/'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules'))
                subprocess.run(['node',str(ROOT/'tests/new_pages.cjs'),f'http://127.0.0.1:{srv.server_port}',str(out)],
                               check=True,env=env,timeout=80)
            finally:
                srv.shutdown()
                thread.join()
        backup=restore(snapshot(store),base/'restored')
        copy=Experts(Store(backup/'memory.db',create=False),skills=base/'skills')
        assert copy.detail(1)==srv.experts.detail(1)
        assert copy.detail(1)['scored']==2
        assert skill.read_text(encoding='utf8')=='合成题仅据合同计算'


if __name__=='__main__':
    run()
