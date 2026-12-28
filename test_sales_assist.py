"""Customer scope, source revocation, handoff and agent settings in an isolated app."""
import secrets
import unittest
from unittest.mock import patch
import test_inbox
from fastapi.testclient import TestClient


class SalesAssistTests(unittest.TestCase):
    # Reuse the isolated first-party chat fixtures without running the inherited test suite twice.
    setUpClass = classmethod(test_inbox.InboxTests.setUpClass.__func__)
    setUp = test_inbox.InboxTests.setUp
    check = test_inbox.InboxTests.check
    enable = test_inbox.InboxTests.enable
    ask = test_inbox.InboxTests.ask
    items = test_inbox.InboxTests.items
    docs = test_inbox.InboxTests.docs
    public = test_inbox.InboxTests.public

    def api(self, path, method='GET', body=None, expect=200, client=None):
        response = (client or self.staff).request(method, '/api/'+path, json=body)
        return self.check(response, expect)

    def profile(self, docs, name='试用助手', status=200):
        data = dict(name=name, product='星云版', goal='内部目标甲', persona='内部角色乙', docs=docs)
        return self.api('sales/agents','POST',data,status).get('id')

    def new_rep(self):
        login = {"name":"测试销售","password":secrets.token_urlsafe(18)}
        self.api('users','POST', {**login,'role':'sales'})
        rep = TestClient(self.backend.app, headers={'X-Flow':'1'})
        self.addCleanup(rep.close)
        self.api('login','POST',login,client=rep)
        return rep

    def test_multi_turn_separate_topics_and_revocation(self):
        self.enable()
        self.docs('公开客服', '青苹果礼包', '青苹果礼包售价 79 元。青苹果礼包 2 天发货。')
        pear = self.docs('公开客服', '香梨礼包', '香梨礼包售价 39 元。香梨礼包 7 天发货。')
        self.assertTrue(self.ask('多少钱？')['takeover'])
        a = self.ask('青苹果礼包多少钱？')
        b = self.ask('香梨礼包多少钱？')
        self.assertFalse(a['takeover'] or b['takeover'])
        for before, days in ((a,'2'),(b,'7')):
            response = self.ask('那多久发货呢？', before['token'])
            last = response['messages'][-1]['text']
            self.assertIn('刚才', last)
            self.assertIn(days+' 天发货', last)
        self.api('docs/'+str(pear),'PUT',{'category':'产品','title':'内部梨','body':'内部价 88 元'})
        latest = self.ask('那价格呢？', b['token'])
        self.assertTrue(latest['takeover'])
        self.assertNotIn('青苹果',str(latest))
        self.assertNotIn('内部价',str(latest))
        self.assertTrue(self.ask('香蕉多少钱？')['takeover'])

    def test_distinct_faq_entries_do_not_confuse_public_prices(self):
        self.enable()
        self.library_doc('faq','门店礼包',
                         '问：青苹果礼包多少钱？\n答：79 元。\n问：香梨礼包多少钱？\n答：39 元。',audience='support')
        self.assertTrue(self.ask('价格多少？')['takeover'])
        specific = self.ask('香梨礼包多少钱？')
        self.assertFalse(specific['takeover'])
        self.assertIn('39 元',specific['messages'][-1]['text'])
        self.assertNotIn('79 元',str(specific))
        self.assertTrue(self.ask('那多少钱呢？',specific['token'])['takeover'])

    def test_current_question_beats_earlier_delivery_topic(self):
        self.enable()
        self.docs('公开客服','青苹果礼包','青苹果礼包售价 79 元。青苹果礼包 2 天发货。')
        first = self.ask('青苹果礼包多久发货？')
        self.ask('我要在下周之前收到货',first['token'])
        item = self.items()[0]
        output = self.api('generate','POST',dict(kind='sales',prompt='价格如何？',
            options={'lead_id':item['lead'],'include_memory':True}))
        self.assertIn('79 元',output['text'])
        self.assertNotIn('2 天发货',output['text'])

    def test_contact_fields_are_not_mistaken_for_product_codes(self):
        self.enable()
        self.docs()
        self.ask('微信号是 wx_demo123，我的电话 13800001111，demo@example.com')
        lead=self.items()[0]['lead']
        body=dict(kind='sales',prompt='门店几点营业？',options={'lead_id':lead,'include_memory':True})
        reply=self.api('generate','POST',body)
        self.assertIn('早上九点',reply['text'])
        with patch.object(self.backend.studio.intelligence,'generate',return_value=dict(
                text='回复',model='测试',mode='local',sources=[])) as generate:
            self.api('generate','POST',body)
            prompt=generate.call_args.args[1]
            for contact in ('wx_demo123','13800001111','demo@example.com'):
                self.assertNotIn(contact,prompt)

    def test_agent_scope_admin_and_sales_knowledge(self):
        self.enable()
        public = self.docs('公开客服','星云试用','星云版提供 3 天试用。')
        internal = self.docs('产品','星云试用说明','星云版内部销售参考。')
        other = self.docs('公开客服','新叶试用','新叶版提供 9 天试用。')
        private = self.docs('制度','星云内部制度','隐藏员工制度')
        self.profile([private],status=409)
        profile = self.profile([public, internal])
        self.profile([public],status=409)
        limited = self.profile([internal],'产品说明')
        self.api('sales/site','PUT',{'agent':limited},400)
        self.api(f'sales/agents/{profile}/simulate','POST',{'questions':['星云版试用多久？'],'version':1})
        self.api('sales/site','PUT',{'agent':profile,'version':1,'confirmed':True})
        self.api('sales/agents/'+str(profile),'DELETE',expect=409)
        thread = self.ask('星云版试用多久？')
        self.assertFalse(thread['takeover'])
        for restricted in ('员工制度','内部','参考','新叶','insight'):
            self.assertNotIn(restricted,str(thread))
            self.assertNotIn(restricted,str(self.public(thread['token'])))
        idx = self.items()[0]['lead']
        card = self.api('sales/clients/'+str(idx))
        self.assertEqual(card['selected'], profile)
        self.assertTrue(self.ask('新叶版试用多久？')['takeover'])
        body = dict(kind='sales',prompt='星云版试用多久？',options={'lead_id':idx})
        seen = {}
        def fake(kind,prompt,docs,opts):
            seen.update(ids={d['id'] for d in docs},opts=opts,question=prompt)
            return dict(text='草稿',mode='local',model='测试',sources=[])
        with patch.object(self.backend.studio.intelligence,'generate',side_effect=fake):
            self.api('generate','POST',body)
            self.assertEqual(seen['ids'], {public,internal})
            self.assertNotIn(other, seen['ids'])
            self.assertEqual(seen['opts']['agent'],'内部角色乙')
            self.assertEqual(seen['opts']['goal'],'内部目标甲')
            self.assertNotIn('客户此前', seen['question'])
            body.update(prompt='再问一下价格？',options={'lead_id':idx,'include_memory':True})
            self.api('generate','POST',body)
            self.assertIn('星云版试用多久', seen['question'])
            self.api('docs/'+str(internal),'DELETE')
            self.api('docs/'+str(public),'DELETE')
            self.api('generate','POST',body)
            self.assertEqual(seen['ids'],set())
        self.assertTrue(self.ask('星云版试用多久？')['takeover'])

    def library_doc(self, library, title, body, **opts):
        data = dict(library=library, title=title, body=body, audience='internal', scope='team')
        return self.api('docs','POST',{**data, **opts})['id']

    def test_library_sales_permissions_follow_current_owner_and_expiry(self):
        self.enable()
        rep = self.new_rep()
        faq = self.library_doc('faq','门店营业时间','门店营业时间为早上九点至下午五点。',audience='support')
        unit = self.library_doc('aftercare','售后细则','区域规则甲',scope='unit',unit='北区')
        private = self.library_doc('sales','销售指南','管理员参考乙',scope='admin')
        ignored = self.library_doc('company','未勾选的公司资料','公司简介')
        restricted = [self.library_doc(lib,'内部记录 '+lib,'不可用于销售',scope='admin')
                      for lib in ('price','hiring','policy','contract')]
        restricted.append(self.library_doc('blocked','禁止自动报价','交给负责人',scope='admin',triggers=['折扣上限']))
        restricted.append(self.library_doc('product','过期产品','过期版本',expires=1))
        for source in restricted:
            self.profile([faq,source],status=409)
        catalog = self.api('sales/agents')['docs']
        self.assertEqual({d['id'] for d in catalog},{faq,unit,private,ignored})
        self.assertEqual([d['id'] for d in catalog if d['site_available']],[faq])
        self.assertNotIn('管理员参考乙',str(catalog))
        profile = self.profile([faq,unit,private])
        with self.backend.db(True) as c:
            self.backend.setting_set(c,'crm_routing','round_robin')
        self.assertFalse(self.ask('门店几点营业？')['takeover'])
        lead = self.items(rep)[0]['lead']
        self.api('sales/clients/'+str(lead),'PUT',dict(agent=profile,previous=0),client=rep)
        request = dict(kind='sales',prompt='门店几点营业？',options=dict(lead_id=lead))
        def received_by_model(client):
            with patch.object(self.backend.studio.intelligence,'generate',return_value=dict(
                    text='回复',model='测试',mode='local',sources=[])) as generate:
                self.api('generate','POST',request,client=client)
                return {d['id'] for d in generate.call_args.args[2]}
        self.assertEqual(received_by_model(self.staff),{faq,unit,private})
        self.assertEqual(received_by_model(rep),{faq})
        self.api('documents/units','POST',dict(user=2,unit='北区'))
        self.assertEqual(received_by_model(rep),{faq,unit})
        self.api('documents/policy','POST',dict(id=unit,scope='unit',unit='北区',expires=1,version=1))
        self.assertEqual(received_by_model(rep),{faq})
        self.assertEqual(received_by_model(self.staff),{faq,private})

    def test_sales_assignment_rechecked_before_returning_generated_text(self):
        self.enable()
        faq = self.library_doc('faq','营业时间','门店营业时间为上午九点至下午五点。',audience='support')
        first = self.profile([faq])
        second = self.profile([faq],name='第二位员工')
        self.ask('门店几点营业？')
        lead = self.items()[0]['lead']
        route = 'sales/clients/'+str(lead)
        self.api(route,'PUT',dict(agent=first,previous=0))
        def transfer(*args):
            self.api(route,'PUT',dict(agent=second,previous=first))
            return dict(text='旧员工草稿',mode='local',model='测试',sources=[dict(id=faq)])
        with patch.object(self.backend.studio.intelligence,'generate',side_effect=transfer):
            self.api('generate','POST',dict(kind='sales',prompt='几点营业？',options=dict(lead_id=lead)),409)

    def test_blocked_question_and_reply_never_reach_visitor_or_model_memory(self):
        self.enable()
        faq = self.library_doc('faq','门店营业时间','门店营业时间为早上九点至下午五点。',audience='support')
        rule = self.library_doc('blocked','特殊咨询处理','仅主管可知的处置说明',
                                scope='admin',triggers=['折扣上限'])
        profile = self.api('sales/agents','POST',dict(name='门店',product='试饮',persona='亲切',goal='确认预约',
                           keywords=['折扣上限'],docs=[faq]))['id']
        trial = f'sales/agents/{profile}/simulate'
        ask = '门店几点营业？'
        sensitive = '能告知折扣上限吗？'
        first = self.api(trial,'POST',dict(version=1,questions=[sensitive]))
        self.assertIn('禁止回答',first['handoff'])
        self.assertFalse(first['tested'])
        self.assertNotIn('折扣上限',first['handoff'])
        self.assertNotIn('仅主管可知',str(first))
        self.assertTrue(self.api(trial,'POST',dict(version=1,questions=[ask]))['tested'])
        self.api('sales/site','PUT',dict(agent=profile,confirmed=True,version=1))
        customer = self.ask(sensitive)
        self.assertTrue(customer['takeover'])
        self.assertEqual(customer['messages'][-1]['text'],first['answers'][0])
        self.assertNotIn('禁止回答',str(customer))
        self.assertNotIn('仅主管可知',str(customer))
        item = self.items()[0]
        self.assertEqual(self.api('inbox/'+str(item['id']))['handoff'], first['handoff'])
        request = dict(kind='sales',prompt=ask,options=dict(lead_id=item['lead'],include_memory=True))
        with patch.object(self.backend.studio.intelligence,'generate',return_value=dict(
                text='回复',model='测试',mode='local',sources=[])) as generate:
            self.api('generate','POST',request)
            self.assertNotIn('折扣上限',str(generate.call_args))
            self.assertNotIn('仅主管可知',str(generate.call_args))
        with patch.object(self.backend.studio.intelligence,'generate',side_effect=AssertionError('不应访问模型')):
            self.assertTrue(self.api('generate','POST',{**request,'prompt':sensitive})['blocked'])
        with patch.object(self.backend.studio.intelligence,'generate',return_value=dict(
                text='折扣上限为机密',model='测试',mode='local',sources=[])):
            restricted = self.api('generate','POST',request)
            self.assertTrue(restricted['blocked'])
            self.assertNotIn('折扣上限',str(restricted))
        # Even text added after retrieval must pass the same check as the initial question.
        suffix = self.library_doc('blocked','暂停自动追问','请人工核实',scope='admin',triggers=['其他问题可以继续留言'])
        for result in (self.api(trial,'POST',dict(version=1,questions=[ask])), self.ask(ask)):
            self.assertNotIn('早上九点',str(result))
            self.assertIn('等待工作人员接手',str(result))
        self.api('documents/policy','POST',dict(id=suffix,scope='admin',expires=1,version=1))
        self.assertIn('早上九点',self.ask(ask)['messages'][-1]['text'])
        self.api('documents/policy','POST',dict(id=rule,scope='admin',expires=1,version=1))
        self.assertIn('转人工关键词',self.api(trial,'POST',dict(version=1,questions=[sensitive]))['handoff'])

    def test_public_library_expiry_pauses_live_employee_and_requires_new_trial(self):
        self.enable()
        main = self.library_doc('faq','门店营业时间','门店营业时间为早上九点至下午五点。',audience='support')
        other = self.library_doc('aftercare','维修政策','维修服务期为三年。',audience='support')
        profile = self.profile([main,other])
        trial = f'sales/agents/{profile}/simulate'
        ask = '门店几点营业？'
        enable = dict(agent=profile,confirmed=True,version=1)
        self.api(trial,'POST',dict(version=1,questions=[ask]))
        self.api('sales/site','PUT',enable)
        self.assertFalse(self.ask(ask)['takeover'])
        self.api('documents/policy','POST',dict(id=other,scope='team',expires=1,version=1))
        self.assertTrue(self.ask(ask)['takeover'])
        self.assertFalse(self.api('sales/agents')['agents'][0]['tested'])
        self.api('sales/site','PUT',enable,409)
        self.api(trial,'POST',dict(version=1,questions=[ask]))
        self.api('sales/site','PUT',enable)
        self.assertFalse(self.ask(ask)['takeover'])
        self.assertTrue(self.ask('维修服务期几年？')['takeover'])

    def test_agent_access_control_and_conflicting_updates(self):
        self.enable()
        rep = self.new_rep()
        profile = self.profile([self.docs()])
        other = self.profile([self.docs()],'试用助手乙')
        self.api('sales/agents',expect=403,client=rep)
        self.api('sales/agents','POST',{},403,rep)
        self.api('sales/site','PUT',{'agent':profile},403,rep)
        self.api('sales/agents/'+str(profile),'DELETE',expect=403,client=rep)
        cfg = self.api('sales/agents')['agents'][0]
        self.api('sales/agents/'+str(profile),'PUT',{**cfg,'product':'新版'})
        self.api('sales/agents/'+str(profile),'PUT',cfg,409)
        self.ask('门店几点营业？')
        lead = self.items()[0]['lead']
        url = 'sales/clients/'+str(lead)
        self.api(url, expect=403,client=rep)
        self.api(url,'PUT',{'agent':profile,'previous':0},403,rep)
        self.api(url+'/task','POST',{},403,rep)
        self.api('generate','POST',{'kind':'sales','prompt':'问价','options':{'lead_id':lead}},403,rep)
        self.api(url,'PUT',{'agent':profile,'previous':0})
        self.api(url,'PUT',{'agent':other,'previous':0},409)
        self.api('sales/agents/'+str(profile),'DELETE',expect=409)
        self.api(url,'PUT',{'agent':0,'previous':profile})
        self.api('sales/agents/'+str(profile),'DELETE')
        self.assertEqual(len(self.api('sales/agents')['agents']),1)

    def test_employee_trial_and_handoff(self):
        self.enable()
        product=self.docs()
        entry=dict(name='预约顾问',role='预约接待',product='到店服务',persona='内部身份',goal='内部目标',
                   fields=['quantity','budget','when'],ask_missing=True,threshold=95,
                   keywords=['团体预约'],docs=[product])
        for invalid in (dict(role='无效'),dict(fields=['秘密']),dict(threshold=102),dict(keywords='*')):
            self.api('sales/agents','POST',{**entry,**invalid},400)
        i=self.api('sales/agents','POST',entry)['id']
        trial=f'sales/agents/{i}/simulate'
        enable=dict(agent=i,version=1,confirmed=True)
        question='门店几点营业？'
        body=dict(questions=[question,'我们需要 2 人','预算 500 元','团体预约'],version=1)
        self.api('sales/site','PUT',enable,409)
        self.api(trial,'POST',body,403,self.new_rep())
        self.assertFalse(self.api(trial,'POST',dict(questions=['转人工'],version=1))['tested'])
        self.api('sales/site','PUT',enable,409)
        result=self.api(trial,'POST',body)
        self.assertTrue(result['tested'])
        self.assertIn('团体预约',result['handoff'])
        self.assertIn('多少人',result['answers'][0])
        self.assertIn('预算范围',result['answers'][1])
        self.assertIn('什么时候安排',result['answers'][2])
        self.assertIn('500',result['insight']['fields']['budget'])
        self.assertEqual(result['insight']['missing'],['时间'])
        with self.backend.db() as c:
            for table in ('messages','inbox','chat_topics','tasks','leads','events'):
                self.assertEqual(c.execute('SELECT count(*) FROM '+table).fetchone()[0],0)
        self.api('sales/site','PUT',{**enable,'confirmed':False},400)
        self.api('sales/site','PUT',enable)
        token=''
        for ask,answer in zip(body['questions'],result['answers']):
            reply=self.ask(ask,token)
            token=reply['token']
            self.assertEqual(reply['messages'][-1]['text'],answer)
            self.assertNotIn('handoff',reply)
            self.assertNotIn('内部身份',str(reply))
        item=self.items()[0]
        staff=self.api('inbox/'+str(item['id']))
        self.assertEqual(staff['handoff'],result['handoff'])
        self.assertEqual(staff['insight']['fields'],result['insight']['fields'])
        self.assertEqual(staff['insight']['employee'],entry['name'])
        self.assertTrue(self.ask('需要下周购买，门店几点营业？预约 20 人')['takeover'])
        second=self.api('inbox/'+str(self.items()[0]['id']))
        self.assertIn('95',second['handoff'])

    def test_trial_does_not_survive_edits_or_knowledge_updates(self):
        self.enable()
        public=self.docs()
        i=self.profile([public])
        trial=f'sales/agents/{i}/simulate'
        questions=['门店几点营业？']
        enable=dict(agent=i,version=1,confirmed=True)
        self.api(trial,'POST',dict(version=1,questions=questions))
        self.api('sales/site','PUT',enable)
        self.assertFalse(self.ask(questions[0])['takeover'])
        self.api('docs/'+str(public),'PUT',dict(category='公开客服',title='门店营业时间',body='门店营业时间为晚上七点。'))
        self.assertTrue(self.ask(questions[0])['takeover'])
        self.api('sales/site','PUT',enable,409)
        cfg=self.api('sales/agents')['agents'][0]
        self.assertFalse(cfg['live'] or cfg['tested'])
        self.api(trial,'POST',dict(version=1,questions=questions))
        self.api('sales/site','PUT',enable)
        self.api('sales/agents/'+str(i),'PUT',{**cfg,'role':'售后客服'})
        self.api(trial,'POST',dict(version=1,questions=questions),409)
        self.api('sales/site','PUT',{**enable,'version':2},409)
        self.assertTrue(self.ask(questions[0])['takeover'])
        self.api(trial,'POST',dict(version=2,questions=questions))
        self.api('sales/site','PUT',{**enable,'version':2})
        self.assertIn('晚上七点',self.ask(questions[0])['messages'][-1]['text'])

    def test_legacy_site_employee_migration_is_idempotent(self):
        self.enable()
        public=self.docs()
        i=self.profile([public])
        with self.backend.db(True) as c:
            self.backend.setting_set(c,'site_sales_agent',str(i))
            for column in ('workflow','trial','published'):
                c.execute('ALTER TABLE sales_agents DROP COLUMN '+column)
            c.execute('ALTER TABLE inbox DROP COLUMN handoff_reason')
            self.backend.inbox.sales_assist.migrate(c)
        self.assertTrue(self.api('sales/agents')['agents'][0]['live'])
        self.assertFalse(self.ask('门店几点营业？')['takeover'])
        self.api('docs/'+str(public),'PUT',dict(category='公开客服',title='门店营业时间',body='门店营业时间为晚上七点。'))
        with self.backend.db(True) as c:
            self.backend.inbox.sales_assist.migrate(c)
        self.assertFalse(self.api('sales/agents')['agents'][0]['live'])
        self.assertTrue(self.ask('门店几点营业？')['takeover'])

    def test_consent_to_answer_individual_questions_is_optional(self):
        i=self.api('sales/agents','POST',dict(
            name='门店',product='试饮',persona='简短友好',goal='确认预约',fields=['budget','when'],
            ask_missing=True,docs=[self.docs()]))['id']
        trial=f'sales/agents/{i}/simulate'
        for answer in ('跳过','先跳过','不方便'):
            result=self.api(trial,'POST',dict(version=1,questions=['门店几点营业？',answer]))
            self.assertFalse(result['handoff'])
            self.assertIn('已跳过',result['answers'][-1])
            self.assertNotIn('什么时候安排',result['answers'][-1])
        for budget in ('2,000 元','预算 2000 元','预算 2，000 元'):
            result=self.api(trial,'POST',dict(version=1,questions=['门店几点营业？',budget]))
            self.assertIn('2000 元',result['insight']['fields']['budget'])
            self.assertIn('什么时候安排',result['answers'][-1])
            self.assertNotIn('预算范围',result['answers'][-1])
        self.api(trial,'POST',dict(version=1,questions=['门店几点营业？']*9),400)
        self.api(trial,'POST',dict(version=1,questions=['转人工','门店几点营业？']),400)

    def test_visitor_contact_requires_new_independent_consent(self):
        self.enable()
        text='本人手机 +86 138-0000-1234，微信号 wx_test123'
        token=self.ask(text)['token']
        i=self.items()[0]['lead']
        def register(message,visitor=token):
            return self.check(self.visitor.post('/api/chat',headers={'X-Visitor':visitor},
                json=dict(text=message,consent=True,register_contact=True)))
        def lead():
            return self.api('leads/'+str(i))['lead']
        self.assertEqual(lead()['phone'],'')
        register('本条消息没有联系方式')
        self.assertEqual(lead()['phone'],'')
        register(text)
        self.assertEqual(lead()['phone'],'13800001234')
        self.assertEqual(lead()['channel_id'],'wx_test123')
        self.assertEqual(lead()['permission'],'待确认')
        register('本人手机 13900001234')
        self.assertEqual(lead()['phone'],'13800001234')
        self.ask('退订',token)
        again=register(text,'')
        self.assertNotIn('重复',str(again))
        second=self.items()[0]['lead']
        self.assertNotEqual(i,second)
        self.assertEqual(self.api('leads/'+str(second))['lead']['phone'],'')
        self.assertEqual(lead()['permission'],'已拒绝')
        self.assertEqual(lead()['phone'],'13800001234')
        register('退订，微信号 wx_test999',again['token'])
        stopped=self.api('leads/'+str(second))['lead']
        self.assertEqual(stopped['permission'],'已拒绝')
        self.assertNotEqual(stopped['channel_id'],'wx_test999')

    def test_multi_turn_intent_followup_and_optout(self):
        self.enable()
        token = self.ask('我想买 2 台，预算 5000 元。')['token']
        item = self.items()[0]
        first = self.api('sales/clients/'+str(item['lead']))
        self.assertLess(first['score'],70)
        self.assertIn('5000',first['fields']['budget'])
        self.assertIn('2 台',first['fields']['need'])
        self.ask('下周要到货。价格太贵了',token)
        self.ask('我再确认一下',token)
        url = 'sales/clients/'+str(item['lead'])
        card = self.api(url)
        self.assertGreaterEqual(card['score'],70)
        self.assertIn('下周',card['fields']['when'])
        self.assertIn('太贵',card['fields']['concern'])
        self.assertIn('优惠',card['suggestion'])
        self.assertTrue(self.api(url+'/task','POST',{})['created'])
        self.assertFalse(self.api(url+'/task','POST',{})['created'])
        staff = self.api('inbox/'+str(item['id']))
        self.assertEqual(staff['insight']['count'],3)
        self.assertNotIn('suggestion',str(self.public(token)))
        lead = self.api('leads/'+str(item['lead']))
        self.assertEqual(sum(t['title'].startswith('高意向') for t in lead['tasks']),1)
        self.assertEqual(sum(t['title'].startswith('跟进建议') for t in lead['tasks']),1)
        self.ask('退订，请勿联系',token)
        self.assertTrue(self.api(url)['blocked'])
        self.api(url+'/task','POST',{},400)
        self.api('generate','POST',{'kind':'sales','prompt':'报价','options':{'lead_id':item['lead']}},400)

    def test_assignment_and_clearing_history_on_manual_takeover(self):
        self.enable()
        rep = self.new_rep()
        self.docs('公开客服', 'A21 说明', 'A21 售价 30 元。7 天发货。')
        self.docs('公开客服', 'B21 说明', 'B21 售价 40 元。2 天发货。')
        with self.backend.db(True) as c:
            self.backend.setting_set(c,'crm_routing','round_robin')
        token = self.ask('A21 售价是多少？')['token']
        item = self.items(rep)[0]
        url = 'inbox/'+str(item['id'])
        self.api(url,'PUT',{'takeover':True},client=rep)
        self.assertEqual(self.ask('报价', token)['messages'][-1]['role'],'visitor')
        self.api(url,'PUT',{'takeover':False},client=rep)
        self.assertTrue(self.ask('那多久发货？',token)['takeover'])
        self.api(url,'PUT',{'takeover':False},client=rep)
        self.assertTrue(self.ask('投诉',token)['takeover'])
        lead = self.api('leads/'+str(item['lead']))
        self.assertEqual(sum(t['title'].startswith('待人工接待') for t in lead['tasks']),1)
