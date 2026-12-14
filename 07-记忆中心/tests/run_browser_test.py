from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
import threading, sys, os, subprocess
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from memory import Store,ROOT
from candidates import Inbox
from serve import make_server

def run():
    folder=ROOT/'验收'/'模拟界面'/uuid4().hex
    folder.mkdir(parents=True)
    print('本次截图',folder,flush=True)
    with TemporaryDirectory() as t:
        db=Path(t)/'ui-sandbox.db'
        store=Store(db)
        sample=dict(op='add',scope='模拟',topic='示例',layer='L2',title='W105 模拟记录',body='仅用于页面复测',actor='模拟人员',source='隔离样本')
        store.change(sample)
        source=Path(t)/'source.txt'
        source.write_text('原始证据',encoding='utf-8')
        store.change(dict(sample,topic='来源变更',title='来源已改的规则',body='正文引用 #1',
                          status='已确认',source_path=str(source)))
        source.write_text('修改后证据',encoding='utf-8')
        store.change(dict(sample,topic='引用变更',title='引用变更来源',related_id=2))
        rule=dict(sample,topic='修订',title='样本规则',status='已确认')
        old=store.change(rule)['id']
        store.change(dict(rule,op='revise',id=old,reason='修订说明',body='修订正文'))
        store.change(dict(sample,topic='引用旧版',title='引用旧版规则',related_id=old))
        for i in range(7,11):
            store.change(dict(sample,topic=f'样本{i}',title=f'样本 {i}',status='文档记载'))
        for i in (1,2):
            Inbox(store).propose(dict(layer='L6',scope='AI工作中心',topic=f'合成经验{i}',
                title=f'核对规则前先查看历史记录 {i}',body=f'测试建议 {i} <script>bad()</script>',
                source='模拟的人工反馈',thread_id=str(uuid4()),turn_id=str(uuid4()),event_date='2025-01-01'))
        with make_server(store) as srv:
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
