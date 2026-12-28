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

    def test_plan_suggestions_and_model_fallback(self):
        kwargs = dict(need='我卖咖啡机，想找成都的咖啡店', use_model=True)
        model = dict(upstream=['上游甲'], downstream=['采购方乙'], region='成都', industry='餐饮',
                     intent_words=['想试用'], keywords=['新店筹备'], channels=['amap', 'company'])
        with patch('intelligence._config', return_value=('mock', 'model', '')), \
                patch('intelligence._request_model', return_value=json.dumps(model)) as ask:
            result = p.suggest(kwargs, self.staff)
            self.assertEqual(result['origin'], 'model')
            self.assertEqual(result['keywords'], model['keywords'])
            self.assertEqual(ask.call_args.args[4], [])  # no CRM/customer records or documents
            i = self.plan(brief=result, intent_words=result['intent_words'])
            self.assertEqual(self.detail(i)['plan']['brief']['downstream'], ['采购方乙'])
            ask.return_value = json.dumps({**model, 'channels':['malformed-channel']})
            fallback = p.suggest(kwargs, self.staff)
            self.assertEqual(fallback['origin'], 'local')
            self.assertIn('咖啡店', fallback['downstream'])
            self.assertIn('amap', fallback['channels'])
            self.assertIn('报价', fallback['intent_words'])
            with patch.dict(os.environ, {'FLOW_PREVIEW':'1'}):
                self.assertEqual(p.suggest(kwargs, self.staff)['origin'], 'local')
                self.assertFalse(p.configured()['social'])
            self.assertEqual(ask.call_count, 2)

    def test_company_industry_filters_and_quota(self):
        i = self.plan('company', kind='business', industry='餐饮')
        with patch.dict(os.environ, dict(COMPANY_SEARCH_URL='https://example.invalid', COMPANY_SEARCH_TOKEN='dummy')), \
                patch('acquisition._query', return_value={'items':[{'company':'演示', 'can_export':False}]}) as send:
            p.search(i, {}, self.admin)
            self.assertEqual(send.call_args.kwargs['json'], dict(region='成都', industry='餐饮', keyword='咖啡机',
                                                                page=1, page_size=20))
            self.assertEqual(self.detail(i)['items'][0]['data']['company'], '演示')
            send.return_value = {'Status':'201'}
            p.search(self.plan('qcc',industry='餐饮'), {}, self.admin)
            self.assertEqual(send.call_args.kwargs['params']['searchKey'], '成都 餐饮 咖啡机')

    def test_intent_matches_and_sticky_refusal(self):
        i = self.plan(intent_words=['报 价','预约'])
        p.local(i, {'text':'@A：请报 价\n@A：预约演示，微信 testwx1\n@B：不需要报价'}, self.admin)
        result = p.details(i, mode='matched', u=self.admin)
        self.assertEqual(result['stats']['matched'], 1)
        self.assertEqual(result['items'][0]['intent_hits'], ['报 价', '预约'])
        self.assertEqual(result['items'][0]['data']['channel_id'], 'A')
        self.assertEqual(result['items'][0]['data']['wechat'], 'testwx1')
        p.local(i, {'text':'@A：不考虑了\n@B：不用再联系\n@B：报价'}, self.admin)
        self.assertEqual(p.details(i, mode='matched', u=self.admin)['total'], 0)
        self.assertEqual(p.details(i, mode='blocked', u=self.admin)['total'], 1)

    def test_benchmark_bridge_and_nested_comments(self):
        i = self.plan('social', mode='benchmark', target='rival-1', keywords=['a','b'], intent_words=['询价'])
        result = dict(mode='benchmark', target='rival-1', next_cursor='page2', items=[
            dict(id='work-1', comments=[dict(id='c1', channel_id='test-id', text='询价 电话13800000000 微信 abcdef')]),
            dict(id='work-2', comments=[dict(id='c2', channel_id='test-id', text='暂不采购')])])
        with patch('acquisition._query', return_value=result) as send:
            self.assertEqual(p.search(i, {}, self.admin)['added'], 2)
            payload = send.call_args.kwargs['json']
            self.assertEqual(payload['mode'], 'benchmark')
            self.assertEqual(payload['keywords'], ['a','b'])
            self.assertEqual(send.call_count, 1)
            self.assertEqual(self.detail(i)['stats']['matched'], 1)
            self.assertNotIn('13800000000', str(self.detail(i)))
            self.assertNotIn('abcdef', str(self.detail(i)))
            send.return_value = dict(result, target='unexpected', next_cursor='unsafe')
            with self.assertRaises(HTTPException):
                p.search(i, {}, self.admin)
            send.return_value = result
            self.assertEqual(p.search(i, {}, self.admin)['skipped'], 2)
            self.assertEqual(send.call_args.kwargs['json']['cursor'], 'page2')

    def test_video_and_follower_scope(self):
        with self.assertRaises(HTTPException):
            self.plan('social', mode='video', target='https://localhost/private')
        i = self.plan('social', mode='video', target='https://v.douyin.com/test/?token=hidden#query')
        self.assertEqual(self.detail(i)['plan']['target'], 'https://v.douyin.com/test/')
        i = self.plan('social', mode='followers', target='rival', keywords=[], intent_words=['报价'])
        result = dict(mode='followers', target='rival', items=[dict(channel_id='abc', note='报价，确定采购')])
        with patch('acquisition._query', return_value=result) as send:
            p.search(i, {}, self.admin)
            self.assertEqual(send.call_args.kwargs['json']['types'], ['follower'])
            row = self.detail(i)['items'][0]
            self.assertEqual((row['score'],row['intent_hits']), (0,[]))

    def test_unlicensed_contact_data_is_masked(self):
        plan = dict(mode='keyword',kind='comments')
        for label in ('微信号是', '微信是', 'vx是', '微 信 号为', 'WeChat ID:', 'ＷＸ：'):
            row = dict(note=label+' private_abc，电话 13800001111', can_store_contact=False)
            record = p.social_record(plan, row)
            self.assertNotIn('private_abc', str(record))
            self.assertNotIn('13800001111', str(record))
        record = p.social_record(plan, dict(wechat='test_code', title='欢迎联系 TEST_CODE',
                                            channel_id='test_code', note='wxid_example'))
        self.assertEqual(record['channel_id'], '')
        self.assertNotIn('test_code',str(record).lower())
        self.assertNotIn('wxid_example',str(record))

    def test_own_account_and_contact_permissions(self):
        fields = dict(mode='own', target='own-account', platform='抖音', keywords=[])
        with self.assertRaises(HTTPException):
            self.plan('social', **fields)
        with store.db(True) as c:
            c.execute("INSERT INTO accounts(channel,name,remote_id) VALUES('抖音','本店','own-account')")
        i = self.plan('social', **fields)
        inquiry = dict(type='form', id='form-101', phone='13800000000', wechat='testwx1', note='想问问价格')
        response = dict(mode='own', target='own-account', items=[inquiry])
        with patch('acquisition._query', return_value=response) as send:
            p.search(i, {}, self.admin)
            self.assertEqual(send.call_args.kwargs['json']['types'], ['comment','message','form'])
            self.assertNotIn('13800000000', str(self.detail(i)))
            inquiry['can_store_contact'] = True
            self.assertEqual(p.search(i, {}, self.admin)['updated'], 1)
            data = self.detail(i)['items'][0]['data']
            self.assertEqual((data['channel_id'],data['wechat'],data['phone']), ('','testwx1','13800000000'))
            inquiry['opt_out'] = True
            self.assertEqual(p.search(i, {}, self.admin)['updated'], 1)
            self.assertEqual(self.detail(i)['items'][0]['blocked'], 1)
            with store.db(True) as c:
                c.execute('DELETE FROM accounts')
            with self.assertRaises(HTTPException):
                p.search(i, {}, self.admin)
            self.assertEqual(send.call_count, 3)

    def test_existing_plans_migrate_idempotently(self):
        i = self.plan()
        p.local(i, {'text':'@A：想了解'}, self.admin)
        with store.db(True) as c:
            for field in ('intent_words', 'mode', 'target', 'industry', 'brief'):
                c.execute('ALTER TABLE prospect_plans DROP COLUMN '+field)
            c.execute('ALTER TABLE prospect_candidates DROP COLUMN intent_hits')
        store.initialize()
        store.initialize()
        old = self.detail(i)
        self.assertEqual(old['plan']['keywords'], ['咖啡机'])
        self.assertEqual(old['plan']['mode'], 'keyword')
        self.assertEqual(old['plan']['intent_words'], [])
        self.assertEqual(old['items'][0]['intent_hits'], [])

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
