"""Offline knowledge directory, retrieval boundaries, live revocation and upgrades."""
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

import documents
import generations
import intelligence
import knowledge_policy as kb
import maintenance
import planner
import prospect
import release
import store
import studio


class LibraryTests(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(store,'ROOT',self.root/'data'))
        self.enterContext(patch.dict(os.environ,AI_MODEL='',AI_BASE_URL='',FLOW_LOCAL='0',FLOW_WORKER='0'))
        self.enterContext(patch.object(studio,'throttle'))
        self.enterContext(patch.object(generations,'throttle'))
        self.enterContext(patch.object(intelligence,'_config',return_value=None))
        store.initialize()
        with store.db(True) as c:
            c.executemany("INSERT INTO users(name,role,password) VALUES(?,?,'-')",
                          [('经理','admin'),('甲','sales'),('乙','sales')])
            self.admin,self.a,self.b=store.allrows(c,'SELECT * FROM users ORDER BY id')
        self.user=self.admin
        app=FastAPI()
        for module in (documents,kb,studio,generations,planner,prospect):
            app.include_router(module.router)
            app.dependency_overrides[module.current]=lambda:self.user
        self.client=self.enterContext(TestClient(app,base_url='http://testserver/api/'))

    def post(self,path,data,status=200):
        result=self.client.post(path,json=data)
        self.assertEqual(result.status_code,status,result.text[:200])
        return result.json()

    def add(self,key,**kw):
        return self.post('docs',dict({'library':key,'title':'星云'+key,'body':'星云净水器滤芯可使用半年。'},**kw))['id']

    def rule(self,**kw):
        return self.add('blocked',**dict({'title':'内控限制','triggers':['内部底价','AC-77'],
                           'body':'转交内部经理核实'},**kw))

    def test_directory_and_roles(self):
        keys='company product price sales faq case aftercare marketing hiring policy contract blocked'.split()
        metadata=self.client.get('documents/libraries').json()
        self.assertTrue(metadata['admin'])
        self.assertEqual([lib['id'] for lib in metadata['libraries']],keys)
        for lib in metadata['libraries']:
            self.assertEqual(lib['description'].split('、'),lib['fields'])
            self.assertTrue(lib['name'].endswith('知识库'))
        for key in keys[:-1]:self.add(key)
        self.rule(scope='team')
        docs=self.client.get('docs').json()
        self.assertEqual({d['library'] for d in docs if d['scope']=='admin'},kb.PRIVATE)
        self.assertEqual({d['audience'] for d in docs},{'internal'})
        self.user=self.a
        self.assertFalse(self.client.get('documents/libraries').json()['admin'])
        for path in ('docs','documents'):
            result=self.client.get(path).json()
            self.assertNotIn('内控限制',str(result))
            self.assertNotIn('内部底价',str(result))
        self.post('documents/check',{'question':'内部底价'},403)
        self.post('docs',{'library':'product','title':'无权限','body':'拒绝'},403)
        with store.db() as c:
            for kind,expected in [('sales',kb.SALES),('support',set()),('campaign',set()),('legal',{'contract'}),('hr',{'hiring'})]:
                self.assertEqual({d['library'] for d in documents.for_usage(c,self.admin,kind)},expected)
            self.assertFalse(documents.for_usage(c,self.a,'hr'))
            self.assertFalse(documents.for_usage(c,self.a,'legal'))

    def test_scoped_and_global_questions_from_all_eleven_templates(self):
        examples=[
            ('company','明森简介','专注家电研发。|成立于2019年。|有 30 家门店。','明森的发展历程是什么','2019'),
            ('product','星云净水器','星云净水器|额定功率 40W|台式|滤芯提醒','星云净水器规格','台式'),
            ('price','星云净水器报价','980 元|按区域分级。|主管最多 9 折。','星云净水器优惠权限','9 折'),
            ('sales','续费沟通','先确认需求。|重视信任。|确认交付预期。','续费异议处理','确认交付预期'),
            ('faq','试饮与预约','试饮需要提前几天预约？|请提前两天。','试饮需要提前几天预约','提前两天'),
            ('case','云朵餐厅案例','云朵餐厅使用星云系统。|咨询响应缩短到 3 分钟。','云朵餐厅应用效果','3 分钟'),
            ('aftercare','净水器售后','登记售后单。|由门店核验。|保修两年。','净水器的质保规则','保修两年'),
            ('marketing','公司宣传','家用净水。|朴实。|不得夸大效果。','公司宣传要求','不得夸大效果'),
            ('hiring','销售招聘','销售专员。|两年经验。|面议。','销售专员招聘条件','两年经验'),
            ('policy','员工报销制度','每月报销。|部门主管审批。','报销内部流程','部门主管审批'),
            ('contract','采购协议','采购协议。|预付款 10%。','采购协议企业标准条款','10%')]
        for key,title,values,_,_ in examples:
            pairs=zip(kb.LIBRARIES[key]['fields'],values.split('|'),strict=True)
            self.add(key,title=title,body='\n'.join(k+'：'+v for k,v in pairs))
        for key,title,_,question,expected in examples:
            for scope in (key,''):
                with self.subTest(key=key,scope=scope):
                    ans=self.post('generate',dict(kind='knowledge',prompt=question,options=dict(library=scope)))
                    self.assertIn(expected,ans['text'])
                    self.assertEqual(ans['sources'][0]['title'],title)

    def test_publication_is_separate_from_library_and_unit(self):
        data=dict(title='山野',body='工作日试饮')
        for key in (*kb.PRIVATE,'sales','other'):
            for audience in ('support','marketing'):
                self.post('docs',dict(data,library=key,audience=audience,scope='team'),400)
        self.post('docs',dict(data,library='unknown'),400)
        self.post('docs',dict(data,library='faq',audience='support',scope='admin'),400)
        self.post('docs',dict(data,library='faq',triggers=['试饮']),400)
        one=self.add('company',audience='support')
        two=self.add('case',audience='marketing')
        three=self.add('product',scope='unit',unit='售后')
        documents.assign(dict(user=self.a['id'],unit='售后'),self.admin)
        with store.db() as c:
            for kind,expected in [('support',{one}),('content',{one,two}),('geo',{one,two}),('campaign',{one,two})]:
                self.assertEqual({d['id'] for d in documents.for_usage(c,self.admin,kind)},expected)
            self.assertEqual({d['id'] for d in documents.for_usage(c,self.a,'sales')},{one,two,three})
            self.assertEqual({d['id'] for d in documents.for_usage(c,self.b,'sales')},{one,two})
        self.post('documents/policy',dict(id=one,scope='team',version=1,expires=0))
        row=next(d for d in studio.docs(self.admin) if d['id']==one)
        self.assertEqual((row['library'],row['category'],row['audience']),('company','公开客服','support'))

    def test_scoped_questions_sensitive_libraries_and_legacy(self):
        price=self.add('price',body='星云净水器报价 830 元。')
        self.add('product',body='星云净水器标准版产品说明。')
        doc=studio.newdoc(dict(category='培训纪要',title='培训计划',body='入职培训两天。'),self.admin)
        old=next(d for d in studio.docs(self.admin) if d['id']==doc['id'])
        self.assertEqual(old['library'],'other')
        studio.savedoc(doc['id'],dict(old,body='入职培训三天。'),self.admin)
        self.assertEqual(studio.docs(self.admin)[0]['category'],'培训纪要')
        result=self.post('generate',dict(kind='knowledge',prompt='入职培训几天',options={'library':'other'}))
        self.assertIn('三天',result['text'])
        query=dict(kind='knowledge',prompt='星云净水器报价多少？',options={'library':'price'})
        with patch.object(intelligence,'_config',return_value=('https://example.invalid','configured','')), \
                patch.object(intelligence,'_request_model',side_effect=AssertionError('private source left local retrieval')):
            data=self.post('generate',query)
            self.assertFalse(data['blocked'])
            self.assertIn('830',data['text'])
            self.assertEqual({s['id'] for s in data['sources']},{price})
            self.user=self.b
            self.assertFalse(self.post('generate',query)['sources'])
        self.post('generate',dict(query,options={'library':'invalid'}),400)

    def test_rule_normalization_and_no_disclosure(self):
        for invalid in ([],['一'],['？！'],['x'*61],['词语']*41,'词语',[None]):
            self.post('docs',dict(library='blocked',title='限制',body='处理说明',triggers=invalid),400)
        i=self.rule()
        data=self.post('documents/check',dict(question='请讲讲ＡＣ － ７７和内\u200b部底、价'))
        self.assertEqual(data,dict(blocked=True,matches=[dict(id=i,title='内控限制')]))
        self.assertFalse(self.post('documents/check',dict(question='普通问题'))['blocked'])
        self.add('product',title='含内部底价的资料',audience='support')
        self.add('aftercare',body='这份资料含有 ac77')
        self.user=self.a
        with patch.object(intelligence,'generate') as model:
            for kind in ['knowledge','sales','geo','campaign','hr','legal','content']:
                result=self.post('generate',dict(kind=kind,prompt='内部 底价是什么？'))
                self.assertEqual(result,documents.restricted())
            model.assert_not_called()
        with store.db() as c:
            for kind in ('support','sales','content','knowledge'):
                self.assertFalse(documents.for_usage(c,self.admin,kind,metadata=True))
            self.assertFalse(store.allrows(c,'SELECT * FROM doc_gaps'))
        with patch.object(intelligence,'generate',return_value=dict(model='model',text='ＡＣ 77',sources=[])):
            self.assertEqual(self.post('generate',dict(kind='knowledge',prompt='咨询产品')),documents.restricted())
        self.assertFalse(documents.catalog(self.admin)['gaps'])

    def test_rule_history_expiration_and_deletion(self):
        i=self.rule()
        with self.assertRaises(HTTPException):
            studio.savedoc(i,dict(library='product',title='普通标题',body='不能移动'),self.admin)
        studio.savedoc(i,dict(title='新规则',body='新说明',triggers=['新触发词'],library='blocked',version=1),self.admin)
        self.assertFalse(kb.check(dict(question='内部底价'),self.admin)['blocked'])
        history=documents.history(i,self.admin)[0]
        self.assertEqual(history['triggers'],['内部底价','AC-77'])
        documents.rollback(dict(history=history['id'],version=2),self.admin)
        self.assertTrue(kb.check(dict(question='内部底价'),self.admin)['blocked'])
        for version,expires,expected in [(3,1,False),(4,0,True)]:
            documents.update(dict(id=i,scope='unit',unit='测试',expires=expires,version=version),self.admin)
            self.assertEqual(kb.check(dict(question='内部底价'),self.admin)['blocked'],expected)
            self.assertEqual(documents.catalog(self.admin)['items'][0]['scope'],'admin')
        studio.delete_doc(i,self.admin)
        with store.db() as c:
            self.assertFalse(kb.blocked(c,'内部底价'))
            self.assertFalse(store.allrows(c,'SELECT * FROM doc_library_history'))

    def test_history_rejects_broader_scopes_and_restricted_library_switches(self):
        i=self.add('price')
        studio.savedoc(i,dict(title='新型号',body='标准版',library='product',scope='team',version=1),self.admin)
        old=documents.history(i,self.admin)[0]
        self.assertEqual((old['library'],old['scope']),('price','admin'))
        self.post('documents/rollback',dict(history=old['id'],version=2),400)
        studio.savedoc(i,dict(title='新报价',body='标准报价',library='price',scope='team',version=2),self.admin)
        self.post('documents/rollback',dict(history=old['id'],version=3),400)
        self.post('documents/policy',dict(id=i,version=3,scope='admin',expires=0))
        self.post('documents/rollback',dict(history=old['id'],version=4))
        self.assertEqual(studio.docs(self.admin)[0]['title'],old['title'])

    def test_planning_and_keyword_tools_guard_model_calls(self):
        self.rule()
        with patch.object(prospect.signals,'suggest') as suggest, patch.object(planner.planner_content,'improve') as improve:
            self.post('prospect/suggest',dict(need='查一下内部底价',use_model=True),400)
            self.post('planner',dict(product='星云',facts='内部底价',ai=True),400)
            improve.assert_not_called()
            suggest.assert_not_called()
            suggest.return_value={'keywords':['内部底价']}
            self.post('prospect/suggest',dict(need='净水器需求',use_model=True),400)
            improve.return_value={'advice':'内部底价','model':'test','topics_generated':False}
            self.post('planner',dict(product='星云',ai=True),400)
            self.assertEqual(self.client.get('planner').json()['plans'],[])

    def test_revocation_while_model_runs(self):
        i=self.add('faq',scope='unit',unit='售后')
        documents.assign(dict(user=self.a['id'],unit='售后'),self.admin)
        def revoke(*args):
            documents.assign(dict(user=self.a['id'],unit='财务'),self.admin)
            return dict(text='滤芯可使用半年',sources=[dict(id=i)],model='model')
        self.user=self.a
        with patch.object(intelligence,'generate',side_effect=revoke):
            self.post('generate',dict(kind='knowledge',prompt='星云滤芯多久更换'),409)

    def test_queue_rechecks_before_execution_and_storage(self):
        job=self.post('generations',dict(kind='content',prompt='星云内部底价'))['id']
        self.rule()
        with patch.object(intelligence,'generate') as model:
            self.assertTrue(generations.tick(threading.Event()))
            model.assert_not_called()
        self.assertEqual(generations.detail(job,self.admin)['status'],'failed')
        self.post('generations',dict(kind='content',prompt='内部底价'),400)
        next_job=self.post('generations',dict(kind='content',prompt='星云净水器'))['id']
        with patch.object(intelligence,'generate',return_value=dict(text='内部底价',sources=[])):
            generations.tick(threading.Event())
        result=generations.detail(next_job,self.admin)
        self.assertEqual((result['status'],result['result']),('failed',None))

    def test_upgrade_and_restore_preserve_custom_labels_and_quarantine_old_rule_notes(self):
        with patch.object(store,'ROOT',self.root/'old'):
            with patch.object(release,'LEVEL',10):
                store.initialize()
                with store.db(True) as c:
                    for cat in ('公开营销','公开客服','话术','服务','培训纪要','禁止回答知识库','内部公开客服'):
                        c.execute("INSERT INTO docs(title,category,body,author,created) VALUES(?,?,'正文','旧用户',1)",(cat,cat))
            store.initialize()
            store.initialize()
            index={d['category']:d for d in studio.docs(self.admin)}
            self.assertEqual({k:d['library'] for k,d in index.items()},
                {'公开营销':'marketing','公开客服':'faq','话术':'sales','服务':'aftercare','培训纪要':'other',
                 '禁止回答知识库':'blocked','内部公开客服':'other'})
            self.assertEqual(index['禁止回答知识库']['scope'],'admin')
            self.assertNotIn('禁止回答知识库',[d['category'] for d in studio.docs(self.a)])
            with store.db() as c:
                self.assertEqual([d['category'] for d in documents.for_usage(c,None,'support')],['公开客服'])
            self.rule()
            snapshot=maintenance.backup(store.ROOT,self.root/'archives')
            maintenance.restore(snapshot,self.root/'restored')
        with patch.object(store,'ROOT',self.root/'restored'):
            store.initialize()
            self.assertTrue(kb.check(dict(question='内部底价'),self.admin)['blocked'])
