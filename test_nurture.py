"""Disposable workspaces and simulated providers. No production contacts or requests."""
import os
import sys
import tempfile
import unittest
from collections import defaultdict, deque
from datetime import datetime, timezone, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from twilio.request_validator import RequestValidator
import crm
import crm_plus
import nurture
import nurture_twilio
import security
import store


class Nurture(unittest.TestCase):
    def setUp(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory(prefix='jw-nurture-')))
        self.enterContext(patch.object(store,'ROOT',root))
        self.enterContext(patch.object(security,'attempts',defaultdict(deque)))
        self.enterContext(patch.object(httpx.HTTPTransport,'handle_request',side_effect=AssertionError('No network')))
        self.enterContext(patch.dict(os.environ,{'TWILIO_ENABLED':'0'}))
        self.ts=store.now()
        self.day=datetime.fromtimestamp(self.ts,timezone(timedelta(hours=8))).date().isoformat()
        with store.db(True) as c:
            c.executescript(store.SCHEMA)
            crm_plus.migrate(c)
            nurture.migrate(c)
            nurture.migrate(c)
            c.executemany("INSERT INTO users(id,name,password,role) VALUES(?,?,'-',?)",
                          [(1,'管理员','admin'),(2,'销售甲','agent'),(3,'销售乙','agent')])
            c.execute("INSERT INTO accounts VALUES(1,'短信','提醒','sms')")
            for uid in (2,3):
                c.execute("""INSERT INTO leads(id,name,company,phone,city,source,note,channel_id,
                             stage,owner,score,reason,created,updated) VALUES(?,?,'',?,'','展会','','','待联系',?,75,'',?,?)""",
                          (uid,'客户'+str(uid),'+1202555010'+str(uid),uid,self.ts,self.ts))
            c.execute("""INSERT INTO crm_identities(lead,channel,target,permission,scope,proof,expires,updated)
                         VALUES(2,'短信','+12025550102','已授权','服务通知','已确认',?,?)""",(self.ts+86400,self.ts))
            self.admin=store.get(c,'users',1)
            self.agent=store.get(c,'users',2)
        app=FastAPI()
        app.include_router(nurture.router)
        self.user=self.admin
        app.dependency_overrides[security.current]=lambda:self.user
        self.client=self.enterContext(TestClient(app))
        self.b=dict(title='展会回访',body='感谢来访',starts=self.ts,ends=self.ts+4*86400,days=1,rounds=2)

    def request(self,method,path,body=None,code=200):
        r=self.client.request(method,'/api/nurture'+path,json=body)
        self.assertEqual(r.status_code,code,r.text[:500])
        return r.json()

    def post(self,path,body=None,code=200):
        return self.request('POST',path,body,code)

    def plan(self,account=None):
        b={**self.b,'account':account}
        picks=self.post('/preview',b)['items']
        self.assertEqual([r['id'] for r in picks],[2])
        return '/plans/'+str(self.post('/plans',{**b,'picks':picks})['id'])

    def test_reminders_respect_ownership_schedule_and_replies(self):
        self.user=self.agent
        p=self.plan()
        self.post(p+'/approve',{},403)
        self.user=self.admin
        self.post(p+'/approve')
        self.post(p+'/run')
        with store.db(True) as c:
            self.assertEqual(store.one(c,'SELECT count(*) n FROM tasks')['n'],1)
            c.execute('UPDATE tasks SET done=1')
            c.execute('UPDATE nurture_targets SET due=0')
        nurture.tick()
        with store.db(True) as c:
            self.assertGreaterEqual(store.one(c,'SELECT due FROM nurture_targets')['due'],self.ts+86400)
            crm.incoming(c,2,'客户','客户消息','你好')
            c.execute('UPDATE nurture_targets SET due=0')
        nurture.tick()
        result=self.request('GET',p)
        self.assertEqual(result['plan']['status'],'finished')
        self.assertEqual(result['items'][0]['state'],'stopped')
        self.assertEqual(result['items'][0]['step'],1)

    def test_reapproval_and_consent(self):
        p=self.plan(1)
        self.post(p+'/approve')
        self.post(p+'/approve',{},409)
        with store.db(True) as c:
            j=store.one(c,'SELECT * FROM jobs')
            self.assertEqual(j['status'],'pending')
            nurture.verify_job(c,j)
            c.execute("UPDATE crm_identities SET scope='已变化'")
            with self.assertRaises(HTTPException):
                nurture.verify_job(c,j)
        self.post(p+'/pause')
        self.assertEqual(self.request('GET',p)['items'][0]['delivery'],'cancelled')
        self.post(p+'/resume')
        self.assertEqual(len(self.request('GET','/plans')),1)

    def test_calls_and_optout(self):
        self.user=self.agent
        b=dict(kind='客户来电',lead=2,version=1,handoff=True,text='客户：请明天回电',token='1')
        self.post('/calls',{**b,'lead':3},403)
        saved=self.post('/calls',b)
        self.assertTrue(saved['task'])
        self.assertIn('回电',saved['summary'])
        self.assertTrue(self.post('/calls',b)['duplicate'])
        self.assertEqual(len(self.request('GET','/calls')),1)
        result=self.post('/calls',{**b,'text':'请退订','token':'2','version':2})
        self.assertTrue(result['refused'])
        self.assertFalse(result['task'])
        self.assertFalse(self.post('/preview',{**self.b,'account':1})['items'])

    def test_transcript_needs_consent_and_is_ephemeral(self):
        saved=[]
        def transcribe(path):
            saved.append(path)
            self.assertEqual(path.read_bytes(),b'example')
            return '已确认回访'
        with patch.dict(sys.modules,{'transcript':SimpleNamespace(transcribe=transcribe)}):
            def upload(consent):
                return self.client.post('/api/nurture/transcribe?lead_id=2&consent='+consent,
                                        files={'file':('example.wav',b'example','audio/wav')})
            self.assertEqual(upload('false').status_code,400)
            self.assertEqual(upload('true').json(),{'text':'已确认回访'})
        self.assertFalse(saved[0].exists())
        self.assertEqual(self.request('GET','/calls'),[])

    def test_cohort_and_cost(self):
        with store.db(True) as c:
            c.execute("UPDATE leads SET stage='已成交' WHERE id=2")
            c.execute("INSERT OR REPLACE INTO crm_profiles(lead,group_name,tags,custom,deal_cents,won_at) VALUES(2,'甲','[]','{}',10002,?)",
                      (self.ts-31*86400,))
        self.assertEqual([x['id'] for x in self.post('/preview',{**self.b,'repurchase':30})['items']],[2])
        b=dict(owner=2,source='展会',date=self.day,cents=1001)
        path='/report?start='+self.day+'&end='+self.day+'&metric=won'
        oid=self.post('/costs',b)['id']
        report=self.request('GET',path)
        self.assertEqual(report['total']['revenue'],10002)
        self.assertEqual(report['total']['conversion'],50)
        self.assertEqual(report['total']['valid'],2)
        self.assertEqual(report['matched'],1)
        self.assertEqual(report['by_source'][0]['cost'],1001)
        self.user=self.agent
        self.assertEqual(self.request('GET',path)['total']['conversion'],100)
        self.request('GET',path+'&owner=3',code=403)
        self.post('/costs',b,403)
        self.user=self.admin
        self.request('DELETE','/costs/'+str(oid))
        self.assertEqual(self.request('GET',path)['total']['cost'],0)

    def submit(self,sms):
        self.config=dict(TWILIO_ENABLED='1',TWILIO_ACCOUNT_SID='AC'+'a'*32,TWILIO_AUTH_TOKEN='b'*32,
                         TWILIO_FROM='+12025550101',TWILIO_CALLBACK_BASE='https://app.example.invalid',
                         TWILIO_TRANSFER_TO='+12025550108')
        self.enterContext(patch.dict(os.environ,self.config))
        channel='短信' if sms else 'AI 外呼'
        with store.db(True) as c:
            c.execute("UPDATE accounts SET channel=?,remote_id='twilio:main'",(channel,))
            c.execute("UPDATE crm_identities SET channel=?",(channel,))
        p=self.plan(1)
        self.post(p+'/approve')
        with store.db(True) as c:
            c.execute("UPDATE jobs SET tries=1,status='sending'")
            job=store.one(c,'SELECT * FROM jobs')
            account=store.one(c,'SELECT * FROM accounts')
            nurture.verify_job(c,job)
        sid=('SM' if sms else 'CA')+'c'*32
        with patch.object(httpx.Client,'post',return_value=httpx.Response(201,json={'sid':sid})) as post:
            self.assertEqual(nurture.dispatch(job,account,{})[0],'accepted')
            self.assertEqual(nurture.dispatch(job,account,{})[0],'uncertain')
            self.assertEqual(post.call_count,1)
            data=post.call_args.kwargs['data']
            self.status=data['StatusCallback']
            self.form={'AccountSid':self.config['TWILIO_ACCOUNT_SID'],'To':data['To'],'From':data['From'],
                       'MessageSid' if sms else 'CallSid':sid}

    def callback(self,url,form,valid=True):
        sig=RequestValidator(self.config['TWILIO_AUTH_TOKEN']).compute_signature(url,form)
        result=self.client.post(url.replace(self.config['TWILIO_CALLBACK_BASE'],''),data=form,
                                headers={'X-Twilio-Signature':sig if valid else 'incorrect'})
        self.assertEqual(result.status_code,200 if valid else 403,result.text)
        return result.text

    def test_signed_sms_status_and_reply(self):
        self.submit(True)
        form={**self.form,'MessageStatus':'delivered'}
        self.callback(self.status,form,False)
        self.callback(self.status,form)
        self.callback(self.status,form)
        reply={**self.form,'MessageSid':'SM'+'d'*32,'From':form['To'],'To':form['From'],'Body':'stop'}
        self.callback(self.config['TWILIO_CALLBACK_BASE']+'/api/nurture/twilio',reply)
        with store.db() as c:
            self.assertEqual(store.get(c,'leads',2)['permission'],'已拒绝')
            self.assertEqual(store.one(c,'SELECT count(*) n FROM events WHERE kind=?','短信已送达')['n'],1)

    def test_mainland_number_sms_send_status_and_reply(self):
        phone = crm_plus.normalize_phone('+86 138-0000-0000')
        self.assertEqual(phone,'13800000000')
        with store.db(True) as c:
            c.execute("UPDATE crm_identities SET target=?", (phone,))
            c.execute("UPDATE leads SET phone=? WHERE id=2", (phone,))
        self.submit(True)
        self.assertEqual(self.form['To'],'+8613800000000')
        self.callback(self.status,{**self.form,'MessageStatus':'delivered'})
        reply={**self.form,'MessageSid':'SM'+'d'*32,'From':self.form['To'],'To':self.form['From'],'Body':'stop'}
        with store.db(True) as c:
            self.assertEqual(store.one(c,'SELECT status FROM jobs')['status'],'delivered')
            c.execute("UPDATE jobs SET sent_to=?", (self.form['To'],))  # pre-normalization history
        self.callback(self.config['TWILIO_CALLBACK_BASE']+'/api/nurture/twilio',reply)
        with store.db() as c:
            self.assertEqual(store.get(c,'leads',2)['permission'],'已拒绝')

    def test_mainland_voice_callback_and_unambiguous_targets(self):
        for raw in ['13800000000','+8613800000000','0086 13800000000','8613800000000']:
            self.assertEqual(nurture_twilio.destination(raw),'+8613800000000')
        self.assertEqual(nurture_twilio.destination('+12025550102'),'+12025550102')
        for raw in ['02800000000','+868613800000000','+86138000000','2025550102']:
            with self.assertRaises(HTTPException):
                nurture_twilio.validate(dict(sent_to=raw,body='测试'),dict(channel='短信'))
        with store.db(True) as c:
            c.execute("UPDATE crm_identities SET target='13800000000'")
        self.submit(False)
        self.assertEqual(self.form['To'],'+8613800000000')
        self.callback(self.status, {**self.form,'CallStatus':'completed'})
        with store.db() as c:
            self.assertEqual(store.one(c,'SELECT status FROM jobs')['status'],'delivered')

    def test_signed_voice_handoff(self):
        self.submit(False)
        url=self.status.replace('kind=status','kind=gather')
        form={**self.form,'Digits':'1'}
        self.assertIn('<Dial',self.callback(url,form))
        self.assertNotIn('<Dial',self.callback(url,form))
        self.assertEqual(len(self.request('GET','/calls')),1)
        self.callback(self.status,{**self.form,'CallStatus':'completed'})
        with store.db() as c:
            self.assertEqual(store.one(c,'SELECT status FROM jobs')['status'],'delivered')


if __name__=='__main__':
    unittest.main()
