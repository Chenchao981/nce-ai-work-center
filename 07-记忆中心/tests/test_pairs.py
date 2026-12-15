"""Backup and verify both databases using simulated local review decisions."""
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from candidates import Inbox
from memory import Store, connection
from pair_backup import snapshot, restore, validate, audit


class PairedTests(unittest.TestCase):
    def setUp(self):
        d=TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root=Path(d.name)
        self.store=Store(self.root/'memory.db')
        self.inbox=Inbox(self.store)

    def test_empty_and_nonoverwrite(self):
        backup=snapshot(self.store)
        self.assertEqual(validate(backup)['counts']['active'],0)
        self.assertRaises(ValueError,restore,backup,self.root)
        dest=restore(backup,self.root/'restored')
        self.assertFalse((dest/'candidates.db').exists())

    def test_resolved_pair(self):
        a=dict(scope='DataStudio',layer='L4',topic='模拟审核',title='模拟',body='甲厂按原值',
               source='合成',thread_id=str(uuid4()),turn_id=str(uuid4()),event_date='2026-01-01')
        self.inbox.propose(a)
        self.inbox.propose(dict(a,turn_id=str(uuid4()),body='甲厂按新值'))
        conflict=self.inbox.conflicts()[0]
        self.inbox.resolve(dict(op='resolve_conflict',id=conflict['id'],ticket=conflict['ticket'],
                                actor='合成',decision='replace',reason='合成裁决'))
        backup=snapshot(self.store)
        restored=restore(backup,self.root/'new')
        self.assertEqual(audit(restored),audit(self.root))
        q=Inbox(Store(restored/'memory.db',create=False))
        self.assertEqual(q.conflicts()[0]['state'],'resolved')
        self.assertEqual(q.records(history=True)[0]['record_id'],1)
        self.assertEqual(len(q.conflicts()[0]['actions']),1)
        with connection(restored/'candidates.db') as db:
            db.execute('UPDATE candidates SET record_id=99')
        self.assertRaises(ValueError,audit,restored)
        with (backup/'memory.db').open('ab') as f:
            f.write(b'bad')
        self.assertRaises(ValueError,restore,backup,self.root/'other')
        self.assertFalse((self.root/'other').exists())
