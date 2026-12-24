"""Private records and human review, with no external access."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

import security
import services
import store


class Services(unittest.TestCase):
    def setUp(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory(prefix='jw-services-')))
        self.enterContext(patch.object(store,'ROOT',root))
        self.enterContext(patch.object(httpx.HTTPTransport,'handle_request',side_effect=AssertionError('No network')))
        with store.db(True) as c:
            c.executescript(store.SCHEMA)
            services.migrate(c)
            services.migrate(c)
            c.execute("INSERT INTO users(id,name,password,role) VALUES(1,'管理员','-','admin')")
            self.user=store.get(c,'users',1)
        app=FastAPI()
        app.include_router(services.router)
        app.dependency_overrides[security.current]=lambda:self.user
        self.client=self.enterContext(TestClient(app))
        self.role=self.create('role',body='负责新媒体内容运营')
        self.candidate=dict(kind='candidate',title='应聘者',parent=self.role,source='主动投递',authorized=True,
                            proof='内部处理授权 01',body='工作经历：三年内容运营')
        self.law=dict(article='示例条文',region='测试地区',source='https://example.invalid/terms',
                      effective='2020-01-01',body='示例文字只用于测试')
        self.contract=dict(reference='资料 01',body='服务交付。\n合同自动续期一年。',authorized=True,proof='合同审查授权')

    def request(self,path,b=None,code=200,method=None):
        r=self.client.request(method or ('GET' if b is None else 'POST'),'/api/services'+path,json=b)
        self.assertEqual(r.status_code,code,r.text[:500])
        return r.json()

    def create(self,kind,**data):
        return self.request('/cases',{'kind':kind,'title':'示例','body':'测试',**data})['id']

    def detail(self,i):
        return self.request('/cases/'+str(i))

    def update(self,i,action,code=200,**b):
        data=dict(action=action,version=self.detail(i)['version'],body='经办人记录',confirm=True)
        return self.request('/cases/'+str(i)+'/progress',{**data,**b},code)

    def test_access_and_consent(self):
        self.request('/cases',{**self.candidate,'authorized':False},400)
        self.user['role']='agent'
        self.request('/cases?kind=role',code=403)
        self.request('/cases/1',code=403)
        self.request('/cases',self.candidate,403)
        self.request('/cases/1/progress',{},403)
        self.request('/ats',{},403)
        self.request('/cases/1?version=1',code=403,method='DELETE')

    def test_ats_preview_dedup_and_rollback(self):
        b=dict(parent=self.role,source='ATS',authorized=True,proof='处理授权 02',
               csv='候选人编号,姓名,简历,联系电话\n01,甲,客户开发,忽略此列\n02,乙,项目管理,忽略此列')
        self.assertEqual(self.request('/ats',b)['created'],0)
        self.request('/ats',{**b,'authorized':False,'confirm':True},400)
        self.request('/ats',{**b,'csv':b['csv']+'\n01,甲,客户开发,重复','confirm':True},400)
        self.assertEqual(self.detail(self.role)['candidates'],0)
        rows=self.request('/ats',{**b,'confirm':True})
        self.assertEqual(rows['created'],2)
        self.assertNotIn('忽略此列',str(self.detail(rows['items'][0]['id'])))
        self.assertEqual(self.request('/ats',{**b,'confirm':True})['created'],0)
        self.assertEqual(self.request('/cases?kind=candidate&q=客户开发')['total'],1)

    def test_human_appointment_with_archive(self):
        i=self.create(**self.candidate)
        self.assertIn('内容运营',self.detail(i)['analysis'])
        self.update(i,'draft')
        self.assertEqual(self.detail(i)['status'],'待沟通')
        self.update(i,'status',400,status='已录用')
        self.update(i,'status',409,status='沟通中',version=1)
        due=store.now()+3600
        self.update(i,'appointment',400,confirm=False,due=due)
        self.update(i,'appointment',due=due)
        self.assertEqual(self.detail(i)['due'],due)
        self.update(self.role,'status',400,status='已关闭')
        self.update(i,'status',status='已归档')
        self.assertIsNone(self.detail(i)['due'])
        self.request(f'/cases/{i}?version=4',method='DELETE')
        self.assertEqual(self.detail(self.role)['candidates'],0)
        with store.db() as c:
            self.assertFalse(store.one(c,'SELECT * FROM service_events WHERE item=?',i))
            self.assertFalse(store.one(c,'SELECT * FROM jobs'))

    def test_contract_evidence_and_review(self):
        i=self.create('contract',**self.contract)
        law=self.create('law',**self.law)
        expired=self.create('law',**self.law,until='2020-02-10')
        self.assertIn('自动续期',self.detail(i)['analysis'])
        record=dict(law=law,quote='合同自动续期一年',citation='示例文字')
        self.update(i,'review',400,decision='复核已记录')
        for change in ({'law':expired},{'quote':'不存在'},{'citation':'未引用'}):
            self.update(i,'evidence',400,**{**record,**change})
        self.update(i,'evidence',**record)
        self.assertEqual(self.detail(i)['events'][0]['meta']['line'],2)
        self.update(law,'status',status='已撤回')
        self.update(i,'review',400,decision='复核已记录')
        self.update(i,'review',decision='需补充')
        law2=self.create('law',**self.law)
        self.update(i,'evidence',**{**record,'law':law2})
        self.update(i,'review',decision='复核已记录')
        self.assertEqual(self.detail(i)['status'],'复核已记录')

    def test_bad_law_metadata(self):
        b={'title':'法规','kind':'law',**self.law}
        for change in ({'source':'javascript:void(0)'},{'until':'2019-02-20'},{'effective':'错误日期'}):
            self.request('/cases',{**b,**change},400)


if __name__=='__main__':
    unittest.main()
