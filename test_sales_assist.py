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
        self.api('sales/site','PUT',{'agent':profile})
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
