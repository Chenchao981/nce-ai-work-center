"""Synthetic source manifests and stores only. No installed directories or real memory."""
from pathlib import Path
import json
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from candidates import Inbox
from memory import Store, connection, digest
from knowledge import Knowledge
import knowledge_index as idx


class KnowledgeTests(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.store=Store(self.root/'memory.db')
        self.docs=[]
        self.k=Knowledge(self.store,self.docs)

    def file(self,text,scope='甲',suffix='.md',encoding='utf-8',**fields):
        tag=str(len(self.docs)+1)
        path=self.root/(tag+suffix)
        path.write_bytes(text.encode(encoding))
        row=dict(id='D'+tag,path=str(path),title='试验材料'+tag,kind='规范',version='v1.2.3',
                 owner='复核员',effective='',expires='',scope=scope,sha256=digest(path))
        self.docs.append(dict(row,**fields))
        return path

    def add(self,topic,body,**fields):
        d=dict(op='add',topic=topic,body=body,title=topic,scope='甲',layer='L4',actor='复核员',
               source='合成说明',status='已确认',event_date='2025-03-01')
        return self.store.change(dict(d,**fields))['id']

    def test_baseline_and_exact_identifiers(self):
        for tag in ('FT-001-A','FT-001-A.1','FT-001-AB','FT-001-A1','FT-1-A'):
            self.add(tag,tag)
        self.file('FT-001-AX\nFT-001-A.9')
        self.k.refresh()
        self.assertEqual(len(self.k.search('FT-001-A','甲',mode='baseline')['results']),4)
        self.assertEqual([r['record_id'] for r in self.k.search('FT-001-A','甲')['results']],[1])
        self.assertEqual(self.k.search('FT-01-A','甲')['results'],[])
        self.assertEqual(self.k.search('v1.2','甲')['results'],[])
        self.assertEqual(len(self.k.search('v1.2.3','甲')['results']),1)
        self.assertEqual(self.k.search('#01','甲')['results'],[])
        self.assertRaises(ValueError,self.k.search,'#1.2','甲')

    def test_approved_file_lifecycle_and_position(self):
        p=self.file('# 工厂\n## 逐盒扫描\n未混批尾箱逐盒扫描\n## 其他\n内容')
        self.docs[0]['title']='视源'
        self.assertEqual(self.k.status()['indexed'],0)
        self.assertFalse(self.k.path.exists())
        self.assertFalse(self.k.search('尾箱','甲')['results'])
        self.assertEqual(self.k.refresh()['updated'],1)
        self.assertEqual(self.k.refresh()['updated'],0)
        row=self.k.search('视源没有混批，为什么还要一盒一盒扫？','甲')['results'][0]
        ref=row['ref']
        self.assertEqual((row['line_start'],row['line_end']),(2,3))
        self.assertEqual(row['heading'],'工厂 / 逐盒扫描')
        self.assertEqual(self.k.evidence(ref,'甲')['text'],'## 逐盒扫描\n未混批尾箱逐盒扫描')
        self.assertRaises(ValueError,self.k.evidence,ref,'乙')
        self.assertRaises(ValueError,self.k.evidence,ref[:-1]+'X','甲')
        self.assertEqual(self.k.refresh(force=True)['updated'],1)
        self.assertEqual(self.k.evidence(ref,'甲')['ref'],ref)
        p.write_text('另一份资料',encoding='utf8')
        self.assertFalse(self.k.search('尾箱','甲')['results'])
        self.assertRaises(ValueError,self.k.evidence,ref,'甲')
        self.assertEqual(self.k.refresh()['sources'][0]['state'],'来源变化')
        self.assertFalse(self.k.search('另一份资料','甲')['results'])
        self.docs[0]['sha256']=digest(p)
        self.assertEqual(self.k.status()['sources'][0]['state'],'待索引')
        self.assertEqual(self.k.refresh()['indexed'],1)
        self.assertFalse(self.k.search('尾箱','甲')['results'])
        self.assertTrue(self.k.search('另一份资料','甲')['results'])
        p.unlink()
        self.assertEqual(self.k.status()['sources'][0]['state'],'缺失')
        self.assertFalse(self.k.search('另一份资料','甲')['results'])

    def test_scope_is_applied_before_open_and_scope_change_invalidates(self):
        a=self.file('甲厂前导零')
        b=self.file('乙厂前导零','乙')
        self.add('样本','甲厂前导零')
        self.add('样本','乙厂前导零',scope='乙')
        self.add('其他','公共前导零',scope='新洁能')
        self.k.refresh()
        read=idx.read_document
        with patch.object(idx,'read_document',side_effect=read) as reads:
            result=self.k.search('前导零','甲')
        self.assertEqual({c.args[0]['path'] for c in reads.call_args_list},{str(a)})
        self.assertEqual(len(result['results']),2)
        self.assertNotIn('乙厂',json.dumps(result,ensure_ascii=False))
        self.assertNotIn(str(self.root),json.dumps(result,ensure_ascii=False))
        self.assertFalse(self.k.search('前导零','丙')['results'])
        self.assertRaises(ValueError,self.k.search,'前导零','')
        ref=next(h['ref'] for h in result['results'] if not h['record_id'])
        self.docs[0]['scope']='乙'
        self.assertRaises(ValueError,self.k.evidence,ref,'甲')
        self.assertRaises(ValueError,self.k.evidence,ref,'乙')
        self.assertFalse(self.k.search('甲厂前导零','乙')['results'])
        self.k.refresh()
        self.assertTrue(self.k.search('甲厂前导零','乙')['results'])
        self.docs.clear()
        self.assertEqual(self.k.refresh()['updated'],2)
        self.assertTrue(a.is_file() and b.is_file())

    def test_revisions_retirement_and_older_dates(self):
        first=self.add('混批','早期约定')
        ref=self.k.search('#1','甲')['results'][0]['ref']
        second=self.add('混批','现行约定',op='revise',id=first,reason='修正',event_date='2025-04-01')
        self.assertRaises(ValueError,self.k.evidence,ref,'甲')
        self.assertFalse(self.k.search('#1','甲')['results'])
        result=self.k.search('#1','甲',history=True)
        self.assertEqual(result['results'][0]['record_id'],second)
        self.assertEqual(result['historical'][0]['record_id'],first)
        self.assertEqual(self.k.search('#1','甲',True,'2025-03-15')['results'],[])
        ref=result['historical'][0]['ref']
        self.assertRaises(ValueError,self.k.evidence,ref,'甲')
        self.assertIn('早期',self.k.evidence(ref,'甲',True)['text'])
        self.store.change(dict(op='retire',id=second,reason='已废弃',actor='测试'))
        self.assertFalse(self.k.search('混批','甲')['results'])
        self.assertFalse(self.k.search('#1','甲',True)['results'])
        self.assertEqual(len(self.k.search('混批','甲',True)['historical']),3)
        self.add('验收','过去事件',layer='L5',status='已验证')
        self.assertFalse(self.k.search('过去事件','甲')['results'])
        self.assertTrue(self.k.search('过去事件','甲',True)['historical'])

    def test_disputes_and_bound_source_drift(self):
        p=self.root/'proof.txt'
        p.write_text('首次',encoding='utf8')
        rid=self.add('批号','保留前导零',scope='DataStudio',source_path=str(p))
        self.add('其他','待核事项',status='待核实')
        self.add('假设','待核事项',status='合理推断')
        self.assertEqual(len(self.k.search('待核事项','甲')['pending']),2)
        ref=self.k.search('前导零','DataStudio')['results'][0]['ref']
        p.write_text('改变',encoding='utf8')
        self.assertRaises(ValueError,self.k.evidence,ref,'DataStudio')
        result=self.k.search('前导零','DataStudio')
        self.assertFalse(result['results'])
        self.assertEqual(result['pending'][0]['source_state'],'已变化')
        p.write_text('首次',encoding='utf8')
        Inbox(self.store).propose(dict(scope='DataStudio',title='批号',topic='批号',body='删除前导零',
            source='模拟',event_date='2025-01-01',layer='L4',target_id=rid,
            thread_id=str(uuid4()),turn_id=str(uuid4())))
        result=self.k.search('前导零','DataStudio')
        self.assertEqual(result['pending'][0]['conflict_ids'],[1])
        self.assertFalse(result['results'])
        self.assertRaises(ValueError,self.k.evidence,ref,'DataStudio')
        self.assertFalse(self.k.search('删除前导零','DataStudio')['results'])

    def test_non_text_and_encoded_text(self):
        self.file('SELECT 1\n-- 合成标签',suffix='.sql',encoding='utf-16')
        self.file('print("合成标签")',suffix='.py',encoding='utf-8-sig')
        self.file('示例',suffix='.pdf')
        self.file('password=Example',suffix='.txt')
        self.file('甲\x00乙')
        self.file('坏码',encoding='gbk')
        status=self.k.refresh()
        self.assertEqual(status['indexed'],2)
        self.assertEqual(len(self.k.search('合成标签','甲')['results']),2)

    def test_time_windows(self):
        self.file('过往口径',effective='2024-10-01',expires='2024-12-31')
        self.file('未生效口径',effective='2099-01-01')
        self.k.refresh()
        self.assertFalse(self.k.search('口径','甲')['results'])
        self.assertFalse(self.k.search('口径','甲',True,'2024-09-01')['historical'])
        past=self.k.search('口径','甲',True,'2024-12-31')
        self.assertFalse(past['results'])
        self.assertEqual(len(past['historical']),1)
        self.assertFalse(self.k.search('未生效口径','甲',True)['historical'])
        self.assertRaises(ValueError,self.k.search,'口径','甲',False,'foo')

    def test_disable_corrupt_and_rebuild(self):
        self.file('批号必须完整保留')
        self.add('标识','保留批号')
        before=digest(self.store.path)
        self.k.refresh()
        flag=self.root/idx.PAUSE
        flag.touch()
        self.assertFalse(self.k.refresh(True)['enabled'])
        self.assertEqual(len(self.k.search('批号','甲')['results']),1)
        flag.unlink()
        with connection(self.k.path) as c:
            c.execute('UPDATE chunks SET checksum=?',('corrupt',))
        result=self.k.search('批号','甲')
        self.assertEqual(len(result['results']),1)
        self.assertTrue(result['warnings'])
        self.k.refresh(True)
        self.assertEqual(len(self.k.search('批号','甲')['results']),2)
        self.k.path.write_bytes(b'not a database')
        self.assertFalse(self.k.status()['ok'])
        self.assertEqual(len(self.k.search('批号','甲')['results']),1)
        self.assertEqual(digest(self.store.path),before)

    def test_no_scope_or_secret_and_unknown_questions(self):
        self.file('尾箱逐盒扫')
        self.k.refresh()
        for q in ('','   ','password=DO_NOT_STORE','#1 #2'):
            with self.assertRaises(ValueError):
                self.k.search(q,'甲')
        self.assertRaises(ValueError,self.k.evidence,'../../other.md','甲')
        result=self.k.search('尾箱能否安排空运','甲')
        self.assertFalse(result['results'])
        self.assertIn('未找到',result['answer'])

    def test_concurrent_refresh_idempotent(self):
        self.file('合成问题')
        with ThreadPoolExecutor(3) as pool:
            counts=list(pool.map(lambda _:self.k.refresh()['updated'],range(3)))
        self.assertEqual(sum(counts),1)
        self.assertTrue(self.k.search('合成问题','甲')['results'])

    def test_question_words_and_condition_guards(self):
        self.file('花桥夜班交接签收凭据是纸质双联单，原件保留八周。')
        self.file('花桥早班交接签收凭据是电子单，原件保留五周。')
        self.k.refresh()
        first=self.k.search('花桥夜班交接用什么凭据','甲')['results']
        self.assertEqual(len(first),1)
        self.assertIn('纸质双联单',first[0]['excerpt'])
        self.assertFalse(self.k.search('南山夜班交接用什么凭据','甲')['results'])

    def test_long_passage_keeps_matching_line(self):
        self.file('说明文字。'*98+'\n核验 00037.01-B，保留原批次号。')
        self.k.refresh()
        hit=self.k.search('00037.01-B','甲')['results'][0]
        self.assertIn('00037.01-B',hit['excerpt'])
        self.assertIn('说明文字',self.k.evidence(hit['ref'],'甲')['text'])

    def test_wording_changes_do_not_erase_other_conditions(self):
        self.file('北岸未混批尾箱逐个扫描内盒。')
        self.file('青禾片号须保留前导零。')
        self.add('复测','试验一厂复测分轮统计')
        self.k.refresh()
        for q in ['北岸的箱子明明没有混批，为什么还需要一个盒子一个盒子扫？',
                  '青禾晶圆编号开头的零','试验一厂重测如何分组']:
            with self.subTest(query=q):
                self.assertEqual(len(self.k.search(q,'甲')['results']),1)
        for q in ['北岸混批尾箱','南岸未混批尾箱','青禾晶圆编号尾缀','试验二厂重测如何分组']:
            with self.subTest(query=q):
                self.assertFalse(self.k.search(q,'甲')['results'])

    def test_version_registration_rotation_while_original_is_unchanged(self):
        self.file('访谈指南',version='R1')
        self.k.refresh()
        item=self.k.search('R1','甲')['results'][0]
        self.docs[0]['version']='R2'
        self.assertRaises(ValueError,self.k.evidence,item['ref'],'甲')
        self.assertFalse(self.k.search('访谈指南','甲')['results'])
        self.assertEqual(self.k.refresh()['updated'],1)
        hit=self.k.search('R2','甲')['results'][0]
        self.assertNotEqual(item['ref'],hit['ref'])
        self.assertEqual(self.k.evidence(hit['ref'],'甲')['version'],'R2')

    def test_explicit_document_registry_no_directory_scan(self):
        self.file('# 规范\n第一章')
        unknown=self.root/'unregistered.md'
        unknown.write_text('不得召回索引',encoding='utf8')
        self.assertEqual(self.k.refresh()['indexed'],1)
        self.assertFalse(self.k.search('不得召回索引','甲')['results'])
        self.docs.append(self.docs[0].copy())
        self.assertRaises(ValueError,self.k.refresh)
        self.docs.pop()
        self.assertTrue(self.k.search('第一章','甲')['results'])
