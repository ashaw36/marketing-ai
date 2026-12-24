"""Isolated tests for plans, authorization, provenance and human review."""
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import httpx
import crm
import prospect as p
import release
import security
import store


class ProspectTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='prospect-')))
        self.enterContext(patch.object(store, 'ROOT', root))
        self.enterContext(patch.object(release, 'LEVEL', 3))
        self.enterContext(patch.object(security, 'attempts', defaultdict(deque)))
        self.enterContext(patch.dict(os.environ, dict(QCC_APP_KEY='test', QCC_SECRET_KEY='mock',
            FLOW_WORKER='1', SOCIAL_SEARCH_TOKEN='dummy', SOCIAL_SEARCH_URL='https://bridge.invalid',
            PROSPECT_DAILY_LIMIT='80')))
        self.enterContext(patch.object(httpx.HTTPTransport, 'handle_request', side_effect=AssertionError('network')))
        store.initialize()
        with store.db(True) as c:
            c.executemany("INSERT INTO users(name,role,password) VALUES(?,?,'-')",
                          [('主管','admin'),('销售','sales'),('同事','sales')])
            self.admin, self.staff, self.other = store.allrows(c, 'SELECT id,name,role FROM users ORDER BY id')

    def plan(self, source='local', u=None, **kwargs):
        data = dict(need='帮我找成都需要采购咖啡机的商家', keywords=['咖啡机'], region='成都',
                    kind='business' if source=='qcc' else 'comments', platform='测试平台', source=source)
        return p.create({**data, **kwargs}, u or self.admin)['id']

    def detail(self, i):
        return p.details(i, u=self.admin)

    def test_http_and_language(self):
        app = FastAPI()
        app.include_router(p.router)
        with TestClient(app) as client:
            self.assertEqual(client.get('/api/prospect').status_code, 401)
            app.dependency_overrides[security.current] = lambda: self.staff
            data = client.post('/api/prospect/suggest', json={'need':'请帮我找深圳的咖啡店和西餐厅'}).json()
            self.assertEqual(data['region'], '深圳')
            self.assertIn('咖啡店', data['keywords'])
            i = self.plan(u=self.admin)
            self.assertEqual(client.get('/api/prospect/plans/'+str(i)).status_code, 403)
            self.assertEqual(client.get('/api/prospect').json()['plans'], [])
            self.assertEqual(client.put(f'/api/prospect/plans/{i}/schedule',json={'interval_min':30}).status_code,403)

    def test_multiturn_review_and_import(self):
        i = self.plan()
        sample = {'text': '@演示账号：多少钱\n@演示账号：下周要采购十台，能否送到？\n同名：不需要\n同名：想了解'}
        self.assertEqual(p.local(i, sample, self.admin)['added'], 3)
        self.assertEqual(p.local(i, sample, self.admin)['skipped'], 4)
        detail = self.detail(i)
        self.assertEqual(detail['stats']['hot'], 1)
        first = detail['items'][0]
        self.assertEqual(len(first['turns']), 2)
        with self.assertRaises(HTTPException):
            p.review(i, dict(action='入库',items=[first]), self.admin)
        p.review(i, dict(action='有效',items=[first]), self.admin)
        detail = self.detail(i)
        self.assertEqual(detail['stats']['tp'], 1)
        with self.assertRaises(HTTPException):
            p.review(i, dict(action='入库',items=[first]), self.admin)
        result = p.review(i, dict(action='入库',items=detail['items'][:1]), self.admin)
        customer = crm.detail(result['ids'][0], self.admin)
        self.assertEqual(customer['lead']['permission'], '待确认')
        self.assertIn('商机来源', [event['kind'] for event in customer['events']])
        self.assertEqual(p.review(i, dict(action='入库',items=self.detail(i)['items'][:1]), self.admin)['added'], 0)

    def test_stop_and_label_reset(self):
        i = self.plan()
        p.local(i, dict(text='@A：确定采购'), self.admin)
        p.review(i, dict(action='有效',items=self.detail(i)['items']), self.admin)
        p.local(i, dict(text='@A：不要再联系\n@A：想了解'), self.admin)
        row = self.detail(i)['items'][0]
        self.assertEqual((row['score'],row['blocked'],row['label']), (0,1,''))
        result = p.review(i, dict(action='有效',items=[row]), self.admin)
        self.assertEqual(result['skipped'], 1)
        self.assertEqual(self.detail(i)['items'][0]['label'], '')
        with self.assertRaises(HTTPException):
            p.review(i, dict(action='入库',items=self.detail(i)['items']), self.admin)

    def test_qcc_quota_and_page(self):
        i = self.plan('qcc')
        payload = {'Status':'200','Result':[dict(Name='测试机构',CreditCode='示例编号',Address='示例地址')],
                   'Paging':{'TotalRecords':28}}
        with patch.dict(os.environ, {'PROSPECT_DAILY_LIMIT':'2'}), patch('acquisition._query', return_value=payload) as send:
            p.search(i, {'page':2}, self.admin)
            self.assertEqual(send.call_args.kwargs['params']['pageIndex'], 2)
            self.assertEqual(len(send.call_args.kwargs['headers']['Token']), 32)
            self.assertEqual(p.search(i, {'page':2}, self.admin)['skipped'], 1)
            detail = self.detail(i)
            self.assertEqual(detail['items'][0]['data']['phone'], '')
            self.assertEqual(detail['history'][0]['matches'], 28)
            self.assertNotIn('mock', str(detail))
            p.remove(i, self.admin)
            with self.assertRaises(HTTPException) as result:
                p.search(self.plan('qcc'), {}, self.admin)
            self.assertEqual(result.exception.status_code, 429)
            self.assertEqual(send.call_count, 2)

    def test_concurrent_budget(self):
        ids = [self.plan('qcc') for _ in range(8)]
        def run(i):
            try:
                p.search(i, {}, self.admin)
            except HTTPException as e:
                return e.status_code
            return 200
        with patch.dict(os.environ, {'PROSPECT_DAILY_LIMIT':'2'}), patch('acquisition._query', return_value={'Status':201}) as send:
            with ThreadPoolExecutor(max_workers=4) as pool:
                statuses = list(pool.map(run, ids))
            self.assertEqual((statuses.count(429),send.call_count),(6,2))

    def test_social_cursor_and_recovery(self):
        i = self.plan('social', kind='works',keywords=['店铺','开业'])
        with patch('acquisition._query',return_value=dict(items=[dict(title='开业记录',id='w1',url='https://demo.invalid/item?a=1')],next_cursor='marker')) as send:
            p.search(i, {}, self.admin)
            self.assertEqual(send.call_count,2)
            self.assertEqual(self.detail(i)['stats']['n'],1)
            p.schedule(i, {'interval_min':30}, self.admin)
            with store.db(True) as c:
                c.execute('UPDATE prospect_plans SET next_run=0')
            p.tick()
            self.assertEqual(send.call_args.kwargs['json']['cursor'],'marker')
            self.assertEqual(send.call_args.kwargs['json']['kind'],'works')
            self.assertNotIn('marker',str(self.detail(i)))
            self.assertNotIn('?a=1',str(self.detail(i)))
            with store.db(True) as c:
                c.execute('UPDATE prospect_plans SET running=1')
            store.initialize()
            self.assertEqual(self.detail(i)['plan']['running'],0)

    def test_social_failed_page_rollback(self):
        i = self.plan('social')
        with patch('acquisition._query',return_value=dict(items=[dict(note='有效咨询'),{}],next_cursor='x')):
            with self.assertRaises(HTTPException):
                p.search(i, {}, self.admin)
        self.assertEqual(self.detail(i)['stats']['n'],0)
        self.assertEqual(self.detail(i)['history'][0]['outcome'],'查询失败')
        with patch('acquisition._query',return_value=dict(items=[])) as send:
            p.search(i, {}, self.admin)
            self.assertEqual(send.call_args.kwargs['json']['cursor'],'')

    def test_won_sales_review(self):
        i = crm.batch({'rows':[dict(name='某甲',company='例子门店',phone='13800000000')]},self.staff)['ids'][0]
        payload = dict(lead=i, authorized=True,proof='内部复用许可-样例')
        with self.assertRaises(HTTPException):
            p.extract(payload,self.staff)
        crm.change(i, dict(version=1, stage='已成交'), self.staff)
        crm.activity(i,dict(kind='客户消息',body='某甲想知道报价，电话 13800000000'),self.staff)
        crm.activity(i,dict(kind='已人工回复',body='请发例子门店要求到a@example.invalid'),self.staff)
        with self.assertRaises(HTTPException):
            p.extract({**payload,'authorized':False},self.staff)
        play = p.extract(payload,self.staff)['id']
        draft = p.plays(self.admin)[0]
        self.assertEqual(p.plays(self.other), [])
        for token in ('例子门店','某甲','13800000000','example.invalid'):
            self.assertNotIn(token,draft['body'])
        approval = dict(action='通过',title=draft['title'],body=draft['body'],checked=True)
        with self.assertRaises(HTTPException):
            p.approve(play,approval,self.staff)
        with store.db() as c:
            self.assertFalse(store.one(c,'SELECT id FROM docs'))
        doc = p.approve(play,approval,self.admin)['doc']
        with store.db() as c:
            self.assertEqual(store.get(c,'docs',doc)['category'], '话术')
        with self.assertRaises(HTTPException):
            p.approve(play,approval,self.admin)
