"""Exercise the incremental trigger in an isolated workspace."""
import os
import sys
import unittest
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from memory import Store,digest
from regression import Regression
from candidates import Inbox
from case_drafts import Drafts
from auto_check import check_updates
from pair_backup import snapshot,restore,audit
from serve import make_server,refresh_checks


class Automatic(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)
        patcher=patch.dict(os.environ,{'CODEX_HOME':tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.store=Store(self.folder/'memory.db')
        self.engine=Regression(self.store)

    def test_change_and_pause(self):
        original=digest(self.store.path)
        flag=self.folder/'暂停自动复测.flag'
        flag.touch()
        held=check_updates(self.store)
        self.assertEqual(len(held['impact']),30)
        self.assertTrue(held['paused'])
        self.assertFalse(self.engine.path.exists())
        flag.unlink()
        self.assertEqual(check_updates(self.store)['run'],1)
        self.assertIsNone(check_updates(self.store)['run'])
        skill=self.folder/'skills/nce-reconcile/SKILL.md'
        skill.parent.mkdir(parents=True)
        skill.write_text('测试',encoding='utf8')
        result=check_updates(self.store)
        self.assertEqual(set(result['impact']),{f'{s}-{i}' for s in ['Q08','DJ'] for i in range(1,4)})
        self.assertEqual(result['metrics']['planned'],6)
        self.assertEqual(self.engine.impact(),[])
        self.assertEqual(original,digest(self.store.path))

    def test_changed_build(self):
        with patch('regression.LOADED',{self.folder/'missing.py':'before'}):
            self.assertRaisesRegex(ValueError,'重开',self.engine.run)
        self.assertFalse(self.engine.path.exists())

    def test_recover_all(self):
        Inbox(self.store).migrate()
        check_updates(self.store)
        Drafts(self.store).create(dict(op='create_draft',severity='高',actor='甲',scope='PYMS',phenomenon='合成异常'))
        path=restore(snapshot(self.store),self.folder/'restored')
        restored=Store(path/'memory.db',create=False)
        self.assertEqual(Regression(restored).history(1),self.engine.history(1))
        self.assertEqual(Drafts(restored).records(),Drafts(self.store).records())
        self.assertEqual(audit(self.folder),audit(path))

    def test_fault_isolation(self):
        with make_server(self.store) as srv,patch.object(Regression,'impact',side_effect=OSError()):
            self.assertIn('自动复测未完成',refresh_checks(srv,'测试'))
            self.assertEqual(self.store.data()['records'],[])
