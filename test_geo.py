import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

import geo
import store


class GeoTests(unittest.TestCase):
    def setUp(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='geo-')))
        self.enterContext(patch.object(store,'ROOT',path))
        self.enterContext(patch.object(geo,'today',lambda:geo.date(2026,4,1)))
        with store.db() as c:
            c.executescript(store.SCHEMA)
            geo.migrate(c)
            geo.migrate(c)
            c.executemany("INSERT INTO users(name,role,password) VALUES(?,?,'-')",
                          [('主管','admin'),('员工','sales'),('同事','sales')])
            self.admin,self.u,self.other = store.allrows(c,'SELECT id,name,role FROM users ORDER BY id')
        self.i = geo.create_brand(dict(name='晨露',aliases='Morning',competitors='友商甲，友商乙',domains='demo.invalid'), self.u)['id']
        geo.add_questions(self.i,dict(text='如何选购咖啡机？\n如何选购咖啡机？'),self.u)
        self.q = self.report()['questions'][0]['id']
        self.sample = dict(day='2026-03-02',engine='样本平台',answer='Morning 咖啡机，友商甲，晨露。',
                           citations='https://a.demo.invalid/article https://demo.invalid/brand')

    def report(self,**kwargs):
        return geo.report(self.i,u=self.u,**kwargs)

    def test_dates_and_matching(self):
        p = geo.post(self.q,dict(day='2026-03-01',platform='官网',title='咖啡机',url='https://a.demo.invalid/article'),self.u)
        geo.add_observations(self.q,self.sample,self.u)
        geo.add_observations(self.q,{**self.sample,'day':'2026-03-01','answer':'Goodmorning，友商乙',
                                     'citations':'https://demo.invalid.fake.com/ https://notdemo.invalid/'},self.u)
        report = self.report(start='2026-03-02',end='2026-03-02')
        self.assertEqual(report['dates']['previous'],'2026-03-01')
        self.assertEqual(report['summary']['current'],dict(count=1,mentions=1,citations=1,competitors={'友商甲':1,'友商乙':0}))
        self.assertEqual(report['summary']['previous'],dict(count=1,mentions=0,citations=0,competitors={'友商甲':0,'友商乙':1}))
        self.assertEqual(report['posts'][0]['id'],p['id'])
        self.assertEqual(report['posts'][0]['matches'],1)
        self.assertEqual(self.report(engine='无数据')['total'],0)
        self.assertEqual(len(report['questions']),1)

    def test_csv_import_export_and_rollback(self):
        csv='日期,平台,回答原文,引用链接\n2026-03-03,样本平台,=晨露,https://demo.invalid/'
        geo.add_observations(self.q,dict(csv=csv),self.u)
        self.assertEqual(geo.add_observations(self.q,dict(csv=csv),self.u)['skipped'],1)
        output=self.report(export=True).body.decode('utf-8-sig')
        self.assertIn("'=晨露",output)
        with self.assertRaises(HTTPException):
            geo.add_observations(self.q,dict(csv=csv.replace('晨露','新记录')+'\n2027-01-01,平台,异常,'),self.u)
        self.assertEqual(self.report()['total'],1)

    def test_permissions(self):
        geo.add_observations(self.q,self.sample,self.u)
        self.assertEqual(geo.index(self.other)['brands'],[])
        with self.assertRaises(HTTPException):
            geo.add_observations(self.q,self.sample,self.other)
        with self.assertRaises(HTTPException):
            geo.report(self.i,export=True,u=self.other)
        with self.assertRaises(HTTPException):
            geo.remove('questions',self.q,self.other)
        geo.remove('brands',self.i,self.admin)
        with store.db() as c:
            self.assertFalse(store.one(c,'SELECT id FROM geo_observations'))

    def test_validation(self):
        for item in [dict(source='javascript:alert(123)'),dict(citations='ftp://demo.invalid/'),
                     dict(source='https://ignored@demo.invalid/private'),dict(day='2026-02-30')]:
            with self.assertRaises(HTTPException):
                geo.add_observations(self.q,{**self.sample,**item},self.u)
        with self.assertRaises(HTTPException):
            self.report(start='2026-03-31',end='2026-03-30')
        with self.assertRaises(HTTPException):
            self.report(start='2021-01-01',end='2026-02-02')
