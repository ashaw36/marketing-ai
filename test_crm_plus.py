"""Exercise routing and consent against a disposable ASGI workspace."""
from collections import defaultdict, deque
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
import tempfile
import os
import secrets
import sqlite3
import unittest
import httpx
from fastapi.testclient import TestClient
import app
import crm_plus
import delivery
import security
import store


class SalesCRM(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='jw-crm-test-')))
        self.enterContext(patch.dict(os.environ, dict(
            FLOW_DATA=str(root), FLOW_LOCAL='0',FLOW_WORKER='0',SETUP_CODE='',COOKIE_SECURE='0',
            DELIVERY_URL='',FLOW_WEBHOOK_SECRET='',AI_BASE_URL='',AI_MODEL='',AI_API_KEY='')))
        for module in (store,app,app.crm,delivery,security,app.studio):
            self.enterContext(patch.object(module,'ROOT',root))
        self.enterContext(patch.object(httpx.HTTPTransport,'handle_request',
                           side_effect=AssertionError('No external request allowed')))
        self.enterContext(patch.object(security,'attempts',defaultdict(deque)))
        self.client=self.enterContext(TestClient(app.app,headers={'X-Flow':'1'}))
        self.password=secrets.token_hex(12)
        self.post('/setup',dict(org='示范',name='管理员',password=self.password))
        self.aid=self.post('/accounts',dict(channel='短信',name='本地',remote_id='test'))['id']
        self.i=self.post('/leads/batch',dict(rows=[dict(name='甲',phone='00000000001')]))['ids'][0]
        self.path='/leads/'+str(self.i)

    def request(self,method,url,data,expected=200):
        r=self.client.request(method,'/api'+url,json=data)
        self.assertEqual(r.status_code,expected,(url,r.text[:400]))
        return r.json()

    def post(self,url,data,expected=200):
        return self.request('POST',url,data,expected)

    def put(self,url,data,expected=200):
        return self.request('PUT',url,data,expected)

    def get(self,url,expected=200):
        return self.request('GET',url,None,expected)

    def row(self):
        return self.get(self.path)['lead']

    def identity(self,code=200,**changes):
        data=dict(version=self.row()['version'],channel='短信',target='00000000001',
                  permission='已授权',scope='回访',proof='客户签字授权 01',expires=store.now()+3600)
        return self.put(self.path+'/identity',{**data,**changes},code)

    def contact(self,code=200,**changes):
        data=dict(kind='contact',leads=[self.i],accounts=[self.aid],title='回访',body='测试')
        return self.post('/jobs',{**data,**changes},code)

    def test_channel_isolation_expiry_and_reassignment(self):
        self.put(self.path,dict(version=1,permission='已授权',proof='无指定渠道'),400)
        self.identity(400,channel=None)
        self.identity(400,expires=None)
        self.identity(400,proof='')
        self.identity(400,expires=store.now()-1)
        self.identity(400,scope='')
        self.identity()
        self.identity(409,version=1)
        self.assertEqual(self.get('/leads?channel=短信')['total'],1)
        self.assertEqual(self.get('/leads?channel=企业微信')['total'],0)
        appid=self.post('/accounts',dict(channel='企业微信',name='企微',remote_id='test'))['id']
        self.contact(400,accounts=[appid])
        self.contact(400,due=store.now()+7200)
        self.contact(409,versions={str(self.i):1})
        self.identity(channel='企业微信',target='example-01')
        self.assertEqual(self.get('/leads?q=example-01')['total'],1)
        self.assertEqual(self.post('/leads/batch',dict(rows=[dict(channel_id='example-01')]))['added'],0)
        self.contact(accounts=[appid])
        sms=self.contact()['ids'][0]
        self.post('/jobs/review',dict(ids=[sms],action='manual'))
        with patch.object(crm_plus,'now',return_value=store.now()+7200):
            self.contact(400)
            self.post('/jobs/review',dict(ids=[sms],action='complete',result='测试'),400)
            delivery.tick()
        self.assertEqual(self.row()['permission'],'待确认')
        self.assertTrue(all(x['status']=='cancelled' for x in self.get('/jobs')))
        self.assertEqual(self.get('/leads?channel=短信')['total'],0)

    def test_specific_and_global_refusals(self):
        self.identity()
        self.identity(channel='企业微信',target='wx-demo')
        wx=self.post('/accounts',dict(channel='企业微信',name='企微',remote_id='test'))['id']
        self.contact()
        self.contact(accounts=[wx])
        self.identity(permission='已拒绝',proof='不接受手机联系')
        self.contact(400)
        self.assertEqual(self.get('/jobs')[0]['status'],'pending')
        self.assertEqual(self.get('/jobs')[1]['status'],'cancelled')
        self.post(self.path+'/events',dict(kind='客户消息',body='请勿联系'))
        self.assertTrue(all(x['status']=='cancelled' for x in self.get('/jobs')))
        self.assertEqual(self.row()['permission'],'已拒绝')
        self.identity(400,proof='客户退订')
        self.identity(proof='新授权书 02')
        self.contact()
        self.contact(400,accounts=[wx])

    def test_identity_trust_and_ownership(self):
        channel='微信客服'
        self.identity(400,channel=channel,target='external-A')
        self.identity(channel='企业微信',target='external-user')
        with store.db(True) as c:
            crm_plus.bind_identity(c,self.i,channel,'external-A')
            crm_plus.bind_identity(c,self.i,channel,'external-A')
            self.assertEqual(crm_plus.find_identity(c,channel,'external-A'),self.i)
            self.assertIsNone(crm_plus.find_identity(c,'企业微信','external-user'))
            with self.assertRaises(store.HTTPException):
                crm_plus.bind_identity(c,self.i,'企业微信','external-user')
        self.post('/users',dict(role='sales',name='试用销售',password=self.password))
        self.post('/login',dict(name='试用销售',password=self.password))
        self.get(self.path,403)
        self.put(self.path+'/identity',{},403)
        self.assertEqual(self.get('/leads?q=external')['total'],0)

    def test_route_claim_and_timeout(self):
        for name in ['甲销售','乙销售']:
            self.post('/users',dict(role='sales',name=name,password=self.password))
        self.put('/crm/routing',dict(mode='round_robin',hours=24))
        ids=self.post('/leads/batch',dict(rows=[{'name':n} for n in ('a','a','b','c')]))['ids']
        leads=[self.get('/leads/'+str(i)) for i in ids]
        self.assertEqual([r['lead']['owner'] for r in leads],[2,3,2])
        t=leads[0]['tasks'][0]
        self.assertAlmostEqual(t['due']-store.now(),86400,delta=5)
        with store.db(True) as c:
            c.execute('UPDATE tasks SET due=1 WHERE id=?',(t['id'],))
        self.assertEqual(self.get('/leads?overdue=true')['total'],1)
        self.post('/leads/'+str(ids[0])+'/pool',{'version':1})
        self.assertEqual(self.get('/crm/routing')['pool'],1)
        self.post('/login',dict(name='乙销售',password=self.password))
        self.get('/leads/'+str(ids[0]),403)
        self.get('/leads?pool=true',403)
        self.put('/crm/routing',dict(mode='manual',hours=0),403)
        self.assertEqual(self.post('/crm/claim',{})['id'],ids[0])
        self.assertEqual(self.get('/leads/'+str(ids[0]))['tasks'][0]['owner'],3)
        self.post('/crm/claim',{},409)

    def test_profile_and_amount(self):
        self.put(self.path,dict(version=1,stage='已成交',deal_cents=1917,tags=['工业','工业'],
                                group_name='经销商',custom={'规格':'大号'}))
        row=self.row()
        self.assertEqual(row['tags'],['工业'])
        self.assertEqual(row['deal_cents'],1917)
        self.assertGreater(row['won_at'],0)
        for term in ('工业','经销商','大号'):
            self.assertEqual(self.get('/leads?q='+term)['total'],1)
        self.put(self.path,dict(version=2,deal_cents=4.12),400)
        self.put(self.path,dict(version=2,won_at=store.now()+300),400)
        self.put(self.path,dict(version=2,stage='暂缓'))
        self.assertIsNone(self.row()['deal_cents'])

    def test_uncertain_task_reconciliation(self):
        self.identity()
        j = self.contact()['ids'][0]
        self.assertEqual(self.get('/jobs')[0]['consent_scope'],'回访')
        self.post('/jobs/review',dict(action='archive',ids=[j],result='未执行'),400)
        with store.db(True) as c:
            c.execute("UPDATE jobs SET status='uncertain',result='升级前状态 queued' WHERE id=?",(j,))
        self.post('/jobs/review',dict(action='archive',ids=[j]),400)
        self.post('/jobs/review',dict(action='archive',ids=[j],result='已核实渠道没有收到任务'))
        self.assertEqual(self.get('/jobs')[0]['status'],'cancelled')
        self.assertIn('queued',self.get('/jobs')[0]['result'])

    def test_migration_preserves_legacy_evidence(self):
        with closing(sqlite3.connect(':memory:')) as c:
            c.row_factory=sqlite3.Row
            c.executescript(store.SCHEMA)
            c.execute("""INSERT INTO leads(name,company,phone,city,source,note,channel_id,stage,owner,
                      score,reason,permission,proof,created,updated)
                      VALUES('甲','','00000000001','','','','','待联系',1,0,'','已授权','旧证据',1,1)""")
            c.execute("""INSERT INTO jobs(key,kind,account,lead,title,body,status,creator,due,created)
                      VALUES('abc','contact',1,1,'','','queued',1,1,1)""")
            crm_plus.migrate(c)
            crm_plus.migrate(c)
            r=store.get(c,'leads',1)
            crm_plus.enrich(c,[r])
            self.assertEqual((r['legacy_permission'],r['legacy_proof']),('已授权','旧证据'))
            self.assertEqual(r['permission'],'待确认')
            self.assertEqual(store.get(c,'jobs',1)['status'],'uncertain')
            self.assertIn('queued',store.get(c,'jobs',1)['result'])
            with self.assertRaises(store.HTTPException):
                crm_plus.resolve_target(c,r,'短信')
