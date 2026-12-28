"""End-to-end document policy checks using temporary workspaces."""
from io import BytesIO
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile
from fastapi import HTTPException
from openpyxl import Workbook
from PIL import Image,ImageDraw,ImageFont

import documents,extraction,store,studio,sales_assist,maintenance,release


class DocumentTests(unittest.TestCase):
    def setUp(self):
        self.base=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(store,'ROOT',self.base/'data'))
        self.enterContext(patch.dict(os.environ,AI_MODEL='',AI_BASE_URL='',FLOW_WORKER='0'))
        store.initialize()
        with store.db(True) as c:
            c.executemany("INSERT INTO users(name,role,password) VALUES(?,?,'-')",[('主管','admin'),('销售','sales')])
            self.admin,self.sales=store.allrows(c,'SELECT * FROM users ORDER BY id')
        self.doc=dict(title='星云保修',body='星云保修三年，终身维护。',category='产品')

    def test_visible_scope_and_gaps(self):
        studio.newdoc({**self.doc,'scope':'unit','unit':'售后'},self.admin)
        self.assertEqual(studio.docs(self.sales),[])
        ask={'kind':'knowledge','prompt':'星云保修多久？'}
        for _ in range(2):self.assertFalse(studio.generate(ask,self.sales)['sources'])
        self.assertFalse(studio.generate({**ask,'kind':'sales'},self.sales)['sources'])
        self.assertEqual(documents.catalog(self.sales)['gaps'][0]['hits'],2)
        documents.assign(dict(user=2,unit='售后'),self.admin)
        self.assertTrue(studio.generate(ask,self.sales)['sources'])
        documents.resolve({'id':1},self.admin)
        self.assertFalse(documents.catalog(self.sales)['gaps'])
        with self.assertRaises(HTTPException):documents.history(1,self.sales)
        with self.assertRaises(HTTPException):documents.assign(dict(user=2,unit='总部'),self.sales)

    def test_versions_and_publication(self):
        studio.newdoc({**self.doc,'scope':'admin'},self.admin)
        with self.assertRaises(HTTPException):
            studio.savedoc(1,{**self.doc,'category':'公开客服'},self.admin)
        studio.savedoc(1,{**self.doc,'body':'新条款','version':1},self.admin)
        with self.assertRaises(HTTPException):
            studio.savedoc(1,{**self.doc,'version':1},self.admin)
        documents.rollback(dict(history=1,version=2),self.admin)
        self.assertEqual(studio.docs(self.admin)[0]['body'],self.doc['body'])
        self.assertEqual(studio.docs(self.sales),[])
        studio.savedoc(1,{**self.doc,'scope':'team','category':'公开客服','body':'可公开的内容'},self.admin)
        with self.assertRaises(HTTPException):documents.rollback(dict(history=1,version=4),self.admin)

    def test_expiry_blocks_public_answers_and_assignment(self):
        studio.newdoc({**self.doc,'category':'公开客服'},self.admin)
        documents.update(dict(id=1,scope='team',version=1,expires=store.now()-1),self.admin)
        self.assertEqual(len(documents.catalog(self.admin)['items']),1)
        self.assertFalse(studio.docs(self.admin))
        self.assertFalse(documents.catalog(self.sales)['items'])
        with store.db() as c:
            self.assertFalse(documents.visible(c))
            self.assertFalse(sales_assist.catalog(c,self.admin)['docs'])
            self.assertIsNone(sales_assist.public_reply(c,1,'星云保修多久？'))

    def test_office_extract(self):
        stream=BytesIO()
        book=Workbook()
        book.active.append(['保修',3])
        book.save(stream)
        self.assertIn('保修  3',extraction.extract(stream.getvalue(),'.xlsx'))
        stream=BytesIO()
        with zipfile.ZipFile(stream,'w') as z:
            for k in (10,2):
                z.writestr('ppt/slides/slide%d.xml'%k,'<sld xmlns="a"><p><r><t>条款%d</t></r></p></sld>'%k)
        self.assertEqual(extraction.extract(stream.getvalue(),'.pptx'),'条款2\n条款10')

    @unittest.skipUnless(os.name=='nt' and os.getenv('JW_TEST_OCR')=='1','Requires Windows Chinese OCR')
    def test_real_chinese_image_and_scan(self):
        image=Image.new('RGB',(1100,300),'white')
        ImageDraw.Draw(image).text((50,90),'企业知识库 营销服务合同 2026',
            font=ImageFont.truetype('C:/Windows/Fonts/msyh.ttc',56),fill='black')
        for ext in ['PNG','PDF']:
            raw=BytesIO()
            image.save(raw,ext)
            self.assertIn('企业知识库',extraction.extract(raw.getvalue(),'.'+ext.lower()))

    def test_sequential_migrations_and_restore(self):
        for version in range(2,release.LEVEL+1):
            with patch.object(release,'LEVEL',version),patch.object(store,'ROOT',self.base/'migrations'):
                store.initialize()
                with store.db(True) as c:
                    if version==2:c.execute("INSERT INTO docs VALUES(1,'兼容','历史资料','产品','原作者',1)")
                    self.assertEqual(c.execute('PRAGMA user_version').fetchone()[0],version)
                archive=maintenance.backup(store.ROOT,self.base/'backups')
                restored=self.base/('restored-'+str(version))
                maintenance.restore(archive,restored)
                with patch.object(store,'ROOT',restored):
                    with store.db() as c:self.assertEqual(store.get(c,'docs',1)['body'],'历史资料')

    def test_legacy_presenter_backup_upgrades_and_retains_strict_table_check(self):
        with patch.object(store,'ROOT',self.base/'v7'):
            with patch.object(release,'LEVEL',7):
                store.initialize()
                with store.db(True) as c:
                    c.execute('DROP TABLE presenter_registry')
                archive=maintenance.backup(store.ROOT,self.base/'snapshots')
                with store.db(True) as c:
                    c.execute('DROP TABLE presenter_jobs')
                with self.assertRaises(maintenance.BackupError):
                    maintenance.backup(store.ROOT,self.base/'incomplete')
            restored=self.base/'restored-v7'
            maintenance.restore(archive,restored)
            with patch.object(store,'ROOT',restored):
                store.initialize()
                with store.db() as c:
                    self.assertEqual(c.execute('PRAGMA user_version').fetchone()[0],release.LEVEL)
                    self.assertEqual(c.execute('SELECT count(*) FROM presenter_registry').fetchone()[0],0)
