"""v0.2 integration checks. No real credentials, real customer data or platform access."""
import json
import os
import secrets
import sqlite3
import tempfile
import threading
import time
import unittest
from collections import defaultdict, deque
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
import app, contacts, store, operations, generations, maintenance, security


class Pilot(unittest.TestCase):
    def setUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='见微试点-')))
        self.root = self.temp/'testing'
        self.enterContext(patch.dict(os.environ,dict(FLOW_LOCAL='0',FLOW_WORKER='0',FLOW_DATA=str(self.root),
            FLOW_BACKUP_DIR='',AMAP_KEY='x',AMAP_DAILY_LIMIT='2',WECOM_CORP_ID='wwSample', WECOM_CONTACT_SECRET='test',
            AI_BASE_URL='',AI_API_KEY='',AI_MODEL='',SETUP_CODE='',COOKIE_SECURE='0',PYTHON_DOTENV_DISABLED='1')))
        for module in (app,app.crm,app.security,store,app.studio,app.delivery,app.local_model):
            self.enterContext(patch.object(module,'ROOT',self.root))
        self.enterContext(patch.object(security,'attempts',defaultdict(deque)))
        self.enterContext(patch.object(contacts,'_cache',{}))
        self.enterContext(patch.object(httpx.HTTPTransport,'handle_request',side_effect=AssertionError('external HTTP forbidden')))
        self.enterContext(patch.object(generations,'worker',lambda stop:None))
        self.client=self.enterContext(TestClient(app.app,headers={'X-Flow':'1'}))
        self.post('/setup',dict(org='隔离试点',name='主管',password=secrets.token_urlsafe(16)))

    def post(self,path,body=None,status=200):
        r=self.client.post('/api'+path,json=body or {})
        self.assertEqual(r.status_code,status,r.text[:200])
        return r.json()

    def test_budget_history_and_legacy_endpoint(self):
        payload={'source':'amap','keyword':'汽车维修','region':'南山区'}
        with patch('acquisition._query',return_value={'status':'1','pois':[{'name':'测试门店','address':'示例路'}]}) as lookup:
            rows=self.post('/amap/search',payload)
            self.assertEqual(rows[0]['phone'],'')
            self.assertEqual(self.post('/leads/batch',{'rows':rows})['added'],1)
            again=self.post('/search',payload)
            self.assertEqual(self.post('/leads/batch',{'rows':again})['skipped'],1)
            self.post('/amap/search',payload,429)
            self.assertEqual(lookup.call_count,2)
        data=self.client.get('/api/amap/history').json()
        self.assertEqual((data['remaining'],len(data['recent'])),(0,2))
        self.assertNotIn('测试门店',str(data))

    def test_concurrent_import_and_quota(self):
        payload = {'keyword':'门店','region':'武侯区'}
        with ThreadPoolExecutor(max_workers=6) as pool:
            with patch('acquisition._query', return_value={'status':'1','pois':[]}) as requests:
                statuses=list(pool.map(lambda n:self.client.post('/api/amap/search',json=payload).status_code, range(10)))
                self.assertEqual((statuses.count(200),statuses.count(429),requests.call_count),(2,8,2))
            rows=[{'company':'测试工厂','phone':'1234567890'}]
            results=list(pool.map(lambda n:self.post('/leads/batch',{'rows':rows}), range(12)))
            self.assertEqual(sum(r['added'] for r in results),1)
            self.assertEqual(sum(r['skipped'] for r in results),11)

    def test_contacts_token_refresh_and_no_marketing_consent(self):
        customer={'external_contact':dict(external_userid='woSample',name='样例客户',corp_name='演示企业')}
        page={'errcode':0,'external_contact_list':[customer],'next_cursor':'next'}
        responses=[dict(access_token='token1',expires_in=7200),dict(errcode=42001),
                   dict(access_token='token2',expires_in=7200),page,page]
        with patch('acquisition._query',side_effect=responses) as upstream:
            self.assertEqual(self.post('/contacts/sync',dict(staff='sales01'))['added'],1)
            self.assertEqual(self.post('/contacts/sync',dict(staff='sales01',cursor='next'))['skipped'],1)
            self.assertEqual(upstream.call_args.args[0],'POST')
            self.assertTrue(upstream.call_args.args[1].endswith('/externalcontact/batch/get_by_user'))
            self.assertEqual(upstream.call_args.kwargs['json']['userid_list'],['sales01'])
        with store.db() as c:
            self.assertEqual(contacts.verified_lead(c,'wwSample','woSample'),1)
            self.assertIsNone(contacts.verified_lead(c,'wwOther','woSample'))
            self.assertEqual(store.one(c,'SELECT permission FROM leads')['permission'],'待确认')
            self.assertEqual(store.one(c,'SELECT permission FROM crm_identities')['permission'],'待确认')
        with patch.dict(os.environ,WECOM_CORP_ID='wwOther'):
            self.post('/contacts/sync',dict(staff='sales01'),409)

    def test_no_access_for_sales(self):
        pw=secrets.token_urlsafe(16)
        self.post('/users',dict(role='sales',name='销售',password=pw))
        i=self.post('/generations',dict(kind='content',prompt='测试文案'))['id']
        self.post('/logout')
        self.post('/login',dict(name='销售',password=pw))
        self.assertEqual(self.client.get('/api/contacts').status_code,403)
        self.assertEqual(self.client.get('/api/ops').status_code,403)
        self.post('/contacts/sync',dict(staff='sales01'),403)
        self.assertEqual(self.client.get('/api/generations').json(),[])
        self.post(f'/generations/{i}/cancel',{},404)

    def test_cancel_retry_and_local_completion(self):
        self.post('/generations',dict(kind='legal',prompt='不允许后台保存合同原文'),400)
        i=self.post('/generations',dict(kind='content',prompt='门店试饮活动'))['id']
        self.post(f'/generations/{i}/cancel')
        retry=self.post(f'/generations/{i}/retry')['id']
        self.assertTrue(generations.tick(threading.Event()))
        r=self.client.get(f'/api/generations/{retry}').json()
        self.assertEqual(r['status'],'done',r.get('error'))
        self.assertIn('【口播】',r['result']['text'])
        self.post(f'/generations/{retry}/delete')
        self.assertEqual(self.client.get(f'/api/generations/{retry}').status_code,404)

    def test_running_cancel_and_config_drift(self):
        i=self.post('/generations',dict(kind='content',prompt='示例内容'))['id']
        entered=threading.Event()
        finish=threading.Event()
        def slow(*args):
            entered.set()
            finish.wait(10)
            return json.dumps({'text':'should not be stored'})
        with patch.object(generations,'run_task',slow):
            worker=threading.Thread(target=generations.tick,args=(threading.Event(),))
            worker.start()
            self.assertTrue(entered.wait(8))
            self.post(f'/generations/{i}/cancel')
            finish.set()
            worker.join(10)
        saved=self.client.get(f'/api/generations/{i}').json()
        self.assertEqual((saved['status'],saved['result']),('cancelled',None))
        with patch.dict(os.environ,AI_BASE_URL='https://example.invalid/v1',AI_MODEL='a',AI_API_KEY='test'):
            self.post(f'/generations/{i}/retry',{},409)

    def test_verified_snapshot_and_restore(self):
        self.post('/generations',dict(kind='content',prompt='中断后不自动重发'))
        self.post('/ops/backup',{},400)
        folder=self.temp/'snapshots'
        with patch.dict(os.environ,FLOW_BACKUP_DIR=str(folder)):
            name=self.post('/ops/backup')['name']
            operations.snapshot('系统',scheduled=True)
            self.assertEqual(len(list(folder.glob('*.zip'))),1)
            report=self.client.get('/api/ops').json()
            self.assertGreater(report['backup'],0)
            new=self.temp/'restored'
            maintenance.restore(folder/name,new)
            with closing(sqlite3.connect(new/'flow.sqlite3')) as db:
                self.assertEqual(db.execute('SELECT status FROM generations').fetchone(),('failed',))
                self.assertEqual(db.execute('SELECT count(*) FROM sessions').fetchone(),(0,))

    def test_migrate_previous_snapshot_repeatedly(self):
        old=self.temp/'legacy'
        old.mkdir()
        with closing(sqlite3.connect(old/'flow.sqlite3')) as c,c:
            c.executescript(store.SCHEMA+'PRAGMA user_version=1;')
            c.execute("INSERT INTO users VALUES(1,'A','test','admin',1)")
            c.execute("INSERT INTO leads(name,company,phone,city,source,note,channel_id,stage,owner,score,reason,permission,proof,created,updated) VALUES('示例','','','','导入','','','待联系',1,0,'','已授权','旧版依据',1,1)")
            c.execute("INSERT INTO accounts VALUES(1,'短信','测试','test')")
            c.execute("INSERT INTO jobs(key,kind,account,lead,title,body,status,creator,due,created) VALUES('job','contact',1,1,'标题','内容','queued',1,1,1)")
        with patch.object(store,'ROOT',old):
            store.initialize()
            store.initialize()
            with store.db() as c:
                self.assertEqual(store.one(c,'SELECT status FROM jobs')['status'],'uncertain')
                self.assertEqual(store.one(c,'SELECT name FROM leads')['name'],'示例')
                self.assertEqual(c.execute('PRAGMA user_version').fetchone()[0],store.release.LEVEL)
        maintenance.backup(old,self.temp/'safe')
