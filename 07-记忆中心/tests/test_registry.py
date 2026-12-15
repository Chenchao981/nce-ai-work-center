"""A catalog is a local reviewed input. Changing source bytes never advances it."""
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from memory import Store,digest
from knowledge import Knowledge
import knowledge_sources as src
from serve import make_server,refresh_index


class CatalogTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name)
        self.store=Store(self.base/'memory.db')
        self.path=self.base/'catalog.json'
        self.catalog=self.base/'catalog-in.json'
        self.doc=self.base/'note.md'
        self.doc.write_text('# 模拟规范\n\n物料 M003 检查签收凭据',encoding='utf8')
        self.item=dict(id='X01',scope='项目甲',path=str(self.doc.resolve()),owner='甲',
             title='规范',version='v1',effective='',expires='',kind='项目规范',sha256=digest(self.doc))
        patcher=patch.multiple(src,DB=self.store.path,CATALOG=self.path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def register(self,rows,old='new'):
        self.catalog.write_text(json.dumps(rows),encoding='utf8')
        return src.install(self.catalog,old)['sha256']

    def test_isolation_drift_and_recovery(self):
        initial=self.register([self.item])
        self.assertEqual(src.sources_for(Store(self.base/'other.db')),[])
        engine=Knowledge(self.store)
        with make_server(self.store) as srv:
            refresh_index(srv)
            self.assertEqual(srv.warning,'')
        hit=engine.search('M003','项目甲')['results'][0]
        self.assertIn('签收',engine.evidence(hit['ref'],'项目甲')['text'])
        self.assertRaises(ValueError,self.register,[self.item],'new')
        self.doc.write_text('物料 M003 核对票据',encoding='utf8')
        self.assertRaises(ValueError,self.register,[self.item],initial)
        self.assertEqual(engine.search('M003','项目甲')['results'],[])
        self.assertRaises(ValueError,engine.evidence,hit['ref'],'项目甲')
        updated=self.register([dict(self.item,version='v2',sha256=digest(self.doc))],initial)
        self.assertNotEqual(updated,initial)
        self.assertEqual(digest(self.base/'清单历史'/(initial+'.json')),initial)
        self.assertEqual(engine.refresh()['updated'],1)
        self.assertIn('票据',engine.search('M003','项目甲')['results'][0]['excerpt'])
        self.register([],updated)
        self.assertEqual(engine.search('M003','项目甲')['results'],[])
        self.assertEqual(engine.refresh()['indexed'],0)

    def test_only_historical(self):
        self.register([dict(self.item,kind='历史验收')])
        k=Knowledge(self.store)
        k.refresh()
        self.assertEqual(k.search('M003','项目甲')['results'],[])
        old=k.search('M003','项目甲',history=True)['historical'][0]
        self.assertRaises(ValueError,k.evidence,old['ref'],'项目甲')
        self.assertEqual(k.evidence(old['ref'],'项目甲',history=True)['category'],'historical')

    def test_reject_unknown_or_repeated(self):
        for entry in [dict(self.item,path='../relative.md'),dict(self.item,sha256=''),dict(self.item,scope='')]:
            self.assertRaises(ValueError,self.register,[entry])
        self.assertRaises(ValueError,self.register,[self.item,dict(self.item,id='X02',scope='项目乙')])
        self.assertFalse(self.path.exists())
