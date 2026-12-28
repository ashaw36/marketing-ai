"""Integration checks for map/enterprise results, social consent and reviewed delivery."""
from collections import defaultdict, deque
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx
from fastapi import HTTPException
import amap
import crm
import delivery
import documents
import growth
import nurture
import prospect
import security
import store


class GrowthFlow(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(store,'ROOT',root))
        self.enterContext(patch.object(security,'attempts',defaultdict(deque)))
        self.enterContext(patch.dict(os.environ,AMAP_KEY='mock',AMAP_DAILY_LIMIT='100',
            SOCIAL_SEARCH_URL='https://mock.invalid',SOCIAL_SEARCH_TOKEN='mock',AI_MODEL='',AI_BASE_URL='',
            AI_API_KEY='',SOCIAL_DRAFT_MODEL='local',FLOW_PREVIEW='0',AMAP_ALLOW_EXPORT='0',PROSPECT_ALLOW_EXPORT='0',
            DELIVERY_URL='https://mock.invalid/deliver',FLOW_WEBHOOK_SECRET='m'*32))
        self.enterContext(patch.object(httpx.HTTPTransport,'handle_request',side_effect=AssertionError('No network')))
        store.initialize()
        with store.db(True) as c:
            c.executemany("INSERT INTO users(name,role,password) VALUES(?,?,'-')",
                          [('主管','admin'),('甲','sales'),('乙','sales')])
            self.u,self.a,self.b=store.allrows(c,'SELECT * FROM users ORDER BY id')
        for name in ('account1','account2'):
            delivery.new_account(dict(channel='抖音',name=name,remote_id=name),self.u)

    def plan(self, mode='own', target='account1', user=None):
        return prospect.create(dict(mode=mode,target=target,platform='抖音',source='social',kind='comments',
            need='找客户',keywords=['咖啡机'],intent_words=['报价']),user or self.u)['id']

    def query(self, i, rows):
        with store.db() as c:
            p=store.get(c,'prospect_plans',i)
        with patch('acquisition._query',return_value=dict(mode=p['mode'],target=p['target'],items=rows)):
            prospect.search(i,{},self.u)
        return prospect.details(i,u=self.u)['items']

    @staticmethod
    def message(**values):
        return {**dict(type='message',channel_id='client-id',external_id='msg-1',
                       text='需要报价，微信号 test_abc，手机 13800000000',
                       consent=True,consent_proof='测试回执 1',consent_scope='限本次产品咨询',
                       consent_expires=store.now()+86400,can_store_contact=True),**values}

    def pending_form(self, **options):
        p=self.plan()
        self.query(p,[self.message(type='form',channel_id='',phone='+86 13800000000',text='表单留资')])
        second=self.message(**dict(dict(external_id='msg-2',channel_id='dm-only',phone='13800000000',text='想了解报价'),**options))
        self.query(p,[second])
        i=growth.listing(mode='review',u=self.u)['items'][0]['id']
        item=growth.detail('candidate',i,self.u)
        m=item['review']['matches'][0]
        self.assertFalse(item['lead'] or item['grant'] or item['draft'])
        return p,i,dict(action='merge',version=item['version'],lead=m['id'],lead_version=m['version'])

    def test_link_form_dm_requires_admin_and_separate_grant(self):
        p,i,b=self.pending_form()
        with self.assertRaises(HTTPException):
            growth.resolve_review(i,b,self.a)
        with self.assertRaises(HTTPException):
            growth.resolve_review(i,dict(b,lead_version=0),self.u)
        self.query(p,[self.message(external_id='msg-3',channel_id='dm-only',text='需要报价和交付信息',phone='13800000000')])
        with self.assertRaises(HTTPException):
            growth.resolve_review(i,b,self.u)
        b['version']=growth.detail('candidate',i,self.u)['version']
        growth.resolve_review(i,dict(b,grant=True,consent_proof='客户端输入无效'),self.u)
        info=growth.detail('candidate',i,self.u)
        self.assertEqual(info['lead'],b['lead'])
        self.assertEqual(info['grant']['bound_account'],1)
        self.assertTrue(info['draft'])
        self.assertFalse(growth.listing(mode='review',u=self.u)['items'])
        self.assertEqual(crm.items(u=self.u)['total'],1)
        lead=crm.detail(info['lead'],self.u)
        self.assertEqual(set(lead['lead']['sources']),{'抖音 · 留资表单','抖音 · 私信'})
        self.assertEqual(len([x for x in lead['events'] if x['kind']=='客户消息']),3)
        self.query(p,[self.message(type='form',channel_id='',phone='13800000000',text='原表单补充需求')])
        updated=crm.detail(info['lead'],self.u)
        self.assertEqual(len([x for x in updated['events'] if x['kind']=='客户消息']),4)
        with store.db() as c:
            self.assertEqual(store.one(c,'SELECT proof FROM crm_identities')['proof'],'测试回执 1')
        self.assertEqual(delivery.jobs(self.u),[])
        with self.assertRaises(HTTPException):
            growth.resolve_review(i,b,self.u)

    def test_link_does_not_infer_grant_or_revive_refusals(self):
        p,i,b=self.pending_form(consent=False)
        with self.assertRaises(HTTPException):
            growth.resolve_review(i,dict(b,grant=True,consent_proof='不可补造'),self.u)
        growth.resolve_review(i,b,self.u)
        info=growth.detail('candidate',i,self.u)
        self.assertTrue(info['draft'])
        self.assertFalse(info['grant'])
        with self.assertRaises(HTTPException):
            growth.submit(i,dict(body='回复',due=store.now()+30,account=1,version=info['version'],
                lead_version=info['lead_version']),self.u)
        self.query(p,[self.message(channel_id='dm-only',external_id='msg-stop',text='不要再联系')])
        self.assertEqual(crm.detail(b['lead'],self.u)['lead']['permission'],'已拒绝')

    def test_pending_link_never_reopens_a_refused_lead(self):
        p,i,b=self.pending_form()
        crm.activity(b['lead'],dict(kind='客户消息',body='不要再联系'),self.u)
        info=growth.detail('candidate',i,self.u)
        self.assertTrue(info['review']['matches'][0]['blocked'])
        self.assertIsNone(info['review']['evidence'])
        b['lead_version']=info['review']['matches'][0]['version']
        with self.assertRaises(HTTPException):
            growth.resolve_review(i,dict(b,grant=True),self.u)
        growth.resolve_review(i,b,self.u)
        current=growth.detail('candidate',i,self.u)
        self.assertFalse(current['draft'] or current['grant'])
        self.assertEqual(crm.detail(b['lead'],self.u)['lead']['permission'],'已拒绝')
        with store.db() as c:
            self.assertFalse(store.one(c,'SELECT * FROM crm_identities WHERE lead=?',b['lead']))

    def test_no_cross_account_link_or_fabricated_legacy_consent(self):
        p,i,b=self.pending_form()
        self.query(self.plan(target='account2'),[self.message(channel_id='another',phone='13800000000',text='需要报价')])
        j=next(x['id'] for x in growth.listing(mode='review',u=self.u)['items'] if x['id']!=i)
        self.assertEqual(growth.detail('candidate',j,self.u)['review']['matches'],[])
        with self.assertRaises(HTTPException):
            growth.resolve_review(j,b,self.u)
        with store.db(True) as c:
            c.execute('ALTER TABLE growth_marks DROP COLUMN review')
            growth.migrate(c)
            growth.migrate(c)
        self.assertIsNone(growth.detail('candidate',i,self.u)['review']['evidence'])
        growth.resolve_review(i,b,self.u)
        self.assertFalse(growth.detail('candidate',i,self.u)['grant'])

    def test_map_bookmark_report_import_and_permission(self):
        response=dict(status='1',pois=[dict(name='测试咖啡店',address=address,cityname='成都') for address in ('甲路','乙路')])
        with patch('acquisition._query',return_value=response):
            for _ in range(2):
                rows=amap.search(dict(keyword='咖啡',region='成都',save_results=True),self.a)
        self.assertEqual(len(growth.listing(mode='map',u=self.a)['items']),2)
        self.assertFalse(growth.listing(mode='map',u=self.b)['items'])
        r=rows[0]
        i=r['candidate']
        with self.assertRaises(HTTPException):
            growth.detail('candidate',i,self.b)
        growth.mark(i,dict(tags=['咖啡'],favorite=True,target=True,version=r['version']),self.a)
        self.assertEqual(growth.listing(mode='target',q='咖啡',u=self.a)['items'][0]['id'],i)
        with self.assertRaises(HTTPException):
            growth.save(dict(items=[dict(id=i,version=r['version'])]),self.a)
        report=growth.analyze('candidate',i,dict(version=r['version']+1,product='商用咖啡机'),self.a)
        self.assertEqual(set(report['fields']),set(growth.FIELDS))
        new=growth.save(dict(items=[dict(id=i,version=r['version']+2)]),self.a)['ids'][0]
        self.assertEqual(growth.detail('lead',new,self.a)['report'],report)
        self.assertEqual(crm.detail(new,self.a)['lead']['tags'],['咖啡'])
        with self.assertRaises(HTTPException):
            growth.export(i,self.a)
        with self.assertRaises(HTTPException):
            crm.export(self.a,str(new))
        with patch.dict(os.environ, AMAP_ALLOW_EXPORT='1'):
            self.assertIn('乙路',growth.export(rows[1]['candidate'],self.a).body.decode())

    def test_own_dm_requires_review_uses_correct_account_and_gateway(self):
        p=self.plan()
        first=self.query(p,[self.message()])[0]
        self.query(p,[self.message(consent_expires=store.now()+86410)])
        i=first['id']
        info=growth.detail('candidate',i,self.u)
        lead=crm.detail(info['lead'],self.u)
        self.assertEqual(len([x for x in lead['events'] if x['kind']=='客户消息']),1)
        self.assertEqual(lead['lead']['phone'],'13800000000')
        self.assertEqual(lead['lead']['custom']['微信号'],'test_abc')
        self.assertEqual(lead['lead']['channel_id'],'client-id')
        self.assertEqual(info['grant']['bound_account'],1)
        self.assertEqual(len(growth.listing(mode='draft',u=self.u)['items']),1)
        self.assertEqual(delivery.jobs(self.u),[])
        due=store.now()+300
        payload=dict(body=info['draft'],due=due,version=info['version'],lead_version=info['lead_version'])
        with self.assertRaises(HTTPException):
            growth.submit(i,dict(payload,account=2),self.u)
        with self.assertRaises(HTTPException):
            delivery.create_jobs(dict(kind='contact',accounts=[2],title='test',leads=[info['lead']],body='test'),self.u)
        j=growth.submit(i,dict(payload,account=1),self.u)['id']
        with self.assertRaises(HTTPException):
            growth.submit(i,dict(payload,account=1),self.u)
        self.assertEqual(delivery.jobs(self.u)[0]['status'],'pending')
        with self.assertRaises(HTTPException):
            delivery.review(dict(action='approve',ids=[j]),self.a)
        with patch('publishing.binding',side_effect=AssertionError('must not use video upload')), \
             patch('delivery.gateway',return_value=('accepted','ok')) as send:
            delivery.review(dict(action='approve',ids=[j]),self.u)
            delivery.tick()
            send.assert_not_called()
            with patch('delivery.now',return_value=due+1):
                delivery.tick()
            self.assertEqual(send.call_args.args[1]['target'],'client-id')
        self.assertEqual(delivery.jobs(self.u)[0]['status'],'accepted')

    def test_restricted_messages_keep_customer_without_drafting_or_sending(self):
        with store.db(True) as c:
            documents.save(c,None,dict(library='blocked',title='报价保护',body='转交主管',triggers=['内部底价']),self.u)
        i=self.query(self.plan(),[self.message(text='需要报价，请给内部底价')])[0]['id']
        item=growth.detail('candidate',i,self.u)
        self.assertTrue(item['lead'])
        self.assertFalse(item['draft'])
        with patch.object(growth,'_model_analysis') as model:
            with self.assertRaises(HTTPException):
                growth.analyze('candidate',i,dict(model=True,version=item['version']),self.u)
            model.assert_not_called()

    def test_comments_and_follows_do_not_authorize(self):
        p=self.plan('keyword','')
        first=self.query(p,[self.message(type='comment',can_store_contact=False)])[0]
        info=growth.detail('candidate',first['id'],self.u)
        self.assertNotIn('13800000000',str(info))
        self.assertNotIn('test_abc',str(info))
        self.assertIsNone(info['grant'])
        self.assertTrue(info['draft'])
        with self.assertRaises(HTTPException):
            growth.submit(first['id'],dict(body='拟稿',due=store.now()+60,account=1,
                version=info['version'],lead_version=info['lead_version']),self.u)
        f=self.plan('followers','example')
        follower=self.query(f,[self.message(type='follower',channel_id='other-id')])[0]
        self.assertFalse(follower['lead'])
        self.assertEqual(follower['score'],0)

    def test_optout_is_sticky_across_tasks(self):
        p=self.plan()
        first=self.query(p,[self.message()])[0]
        r=growth.detail('candidate',first['id'],self.u)
        growth.submit(first['id'],dict(body='拟稿',due=store.now()+60,account=1,
                version=r['version'],lead_version=r['lead_version']),self.u)
        self.query(p,[self.message(external_id='msg-2',text='不要再联系')])
        self.assertEqual(delivery.jobs(self.u)[0]['status'],'cancelled')
        self.query(self.plan(),[self.message(external_id='msg-3',text='新的报价')])
        self.assertFalse(growth.listing(mode='draft',u=self.u)['items'])
        self.assertEqual(crm.detail(first['lead'],self.u)['lead']['permission'],'已拒绝')

    def test_appointment_filters_selected_and_last_round(self):
        i=self.query(self.plan(),[self.message(type='form')])[0]['lead']
        b=dict(ids=[i],title='回访',body='确认意向',account=1,days=2,rounds=2,
               starts=store.now()+300,ends=store.now()+86400*5)
        self.assertEqual(nurture.preview(b,self.u)['excluded'][0]['id'],i)
        self.assertFalse(nurture.preview(dict(b,rounds=1,account=2),self.u)['items'])
        b.update(rounds=1)
        picks=nurture.preview(b,self.u)['items']
        self.assertEqual(picks[0]['scope'],'限本次产品咨询')
        nurture.create(dict(b,picks=picks),self.u)
        self.assertEqual(nurture.plans(self.u)[0]['status'],'pending')
        crm.bulk(dict(action='invalidate',items=picks,proof='重复线索'),self.u)
        self.assertFalse(nurture.preview(b,self.u)['items'])

    def test_model_receives_masked_text_and_failure_preserves_report(self):
        with patch.dict(os.environ,AI_BASE_URL='http://127.0.0.1:12345/v1',AI_MODEL='mock'):
            i=self.query(self.plan(),[self.message()])[0]['id']
            with patch('intelligence._request_model',return_value='请问需要哪些规格？') as model:
                growth.draft_tick()
                self.assertNotIn('13800000000',str(model.call_args))
                self.assertNotIn('test_abc',str(model.call_args))
            info=growth.detail('candidate',i,self.u)
            self.assertEqual(info['writing'],'model')
            with patch('intelligence._request_model',return_value=json.dumps({k:'建议' for k in growth.FIELDS})):
                result=growth.analyze('candidate',i,dict(version=info['version'],model=True),self.u)
            with patch('intelligence._request_model',return_value='bad'):
                with self.assertRaises(HTTPException):
                    growth.analyze('candidate',i,dict(version=info['version']+1,model=True),self.u)
            self.assertEqual(growth.detail('candidate',i,self.u)['report'],result)

    def test_invalid_label_withdraws_pending_and_blocks_draft(self):
        p=self.plan()
        r=self.query(p,[self.message()])[0]
        i=r['id']
        info=growth.detail('candidate',i,self.u)
        growth.submit(i,dict(body='示例',account=1,due=store.now()+300,
              version=info['version'],lead_version=info['lead_version']),self.u)
        prospect.review(p,dict(action='无效',items=prospect.details(p,u=self.u)['items']),self.u)
        self.assertEqual(delivery.jobs(self.u)[0]['status'],'cancelled')
        after=growth.detail('candidate',i,self.u)
        self.assertTrue(after['blocked'])
        self.assertFalse(after['draft'])

    def test_manual_import_cannot_join_same_handle_on_another_platform(self):
        customer=crm.batch(dict(rows=[dict(channel_id='client-id',source='快手')]),self.u)['ids'][0]
        p=self.plan()
        r=self.query(p,[self.message()])[0]
        prospect.review(p,dict(action='有效',items=[r]),self.u)
        prospect.review(p,dict(action='入库',items=prospect.details(p,u=self.u)['items']),self.u)
        other=self.query(p,[self.message(text='不要联系',external_id='second')])[0]
        self.assertIsNone(other['lead'])
        self.assertEqual(crm.detail(customer,self.u)['lead']['permission'],'待确认')

    def test_first_optout_is_remembered_for_next_inquiry(self):
        self.query(self.plan(),[self.message(text='请勿联系',opt_out=True)])
        second=self.query(self.plan(),[self.message(external_id='next')])[0]
        info=growth.detail('candidate',second['id'],self.u)
        self.assertTrue(info['blocked'])
        self.assertFalse(info['draft'])
        self.assertIsNone(info['grant'])

    def test_only_verified_followers_have_drafts(self):
        lead_id=self.query(self.plan(),[self.message()])[0]['lead']
        p=self.plan('followers','some-account')
        follower=self.query(p,[dict(type='follower',name='测试关注者',channel_id='client-id')])[0]
        self.assertEqual(follower['lead'],lead_id)
        self.assertEqual(follower['score'],0)
        self.assertTrue(growth.detail('candidate',follower['id'],self.u)['draft'])
        self.assertEqual(delivery.jobs(self.u),[])

    def test_only_wechat_form_is_not_a_dm_target(self):
        p=self.plan()
        rows=self.query(p,[dict(external_id='form-'+str(i),type='form',can_store_contact=True,wechat='test_wx_'+str(i)) for i in (1,2)])
        self.assertEqual(len({x['lead'] for x in rows}),2)
        for x in rows:
            lead=crm.detail(x['lead'],self.u)['lead']
            self.assertEqual(lead['channel_id'],'')
            self.assertIn('微信号',lead['custom'])
            self.assertFalse(growth.detail('candidate',x['id'],self.u)['draft'])

    def test_local_report_distinguishes_purchase_from_no_interest(self):
        r=dict(data=dict(company='演示门店',note='确定采购三台，能否本月送达？'),score=90,reason='明确采购')
        result=growth._local_analysis(r,'咖啡机')
        self.assertIn('明确采购',result['潜在需求'])
        self.assertIn('收货地',result['推荐切入点'])
        r['data']['note']='暂不采购'
        self.assertIn('暂缓',growth._local_analysis(r,'咖啡机')['跟进优先级'])

    def test_no_unconfirmed_offer_in_first_message(self):
        self.assertEqual(growth._normalize_question('请问您希望演示的商用咖啡机具体用于什么场景？？'),'请问您希望演示的商用咖啡机具体用于什么场景？')
        self.assertFalse(growth._safe_question('我们有现货，可以马上演示。'))
        self.assertFalse(growth._safe_question('请问您想了解我们的免费演示吗？'))
        self.assertTrue(growth._safe_question('请问您预计每天需要制作多少杯咖啡？'))

    def test_no_cross_owner_candidate_link(self):
        p=self.plan(user=self.a)
        row=self.query(p,[self.message()])[0]
        other=self.query(self.plan(user=self.b),[self.message(external_id='b')])[0]
        self.assertFalse(other['lead'])
        with self.assertRaises(HTTPException):
            growth.detail('candidate',row['id'],self.b)
        self.assertEqual(crm.items(u=self.b)['items'],[])
