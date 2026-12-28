"""CRM integration exercises in a disposable SQLite workspace."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
import acquisition
import crm
import crm_plus
import growth
import store


class LeadPoolTests(unittest.TestCase):
    def setUp(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(store,'ROOT',path))
        store.initialize()
        with store.db(True) as c:
            c.executemany('INSERT INTO users VALUES(?,?,?, ?,1)',
                          [(1,'管理员','','admin'),(2,'销售甲','','sales'),(3,'销售乙','','sales')])
            self.admin, self.a, self.b = (store.get(c,'users',i) for i in range(1,4))

    def make(self, user=None, **fields):
        return crm.batch({'rows':[fields]}, user or self.admin)['ids'][0]

    def read(self, i):
        return crm.detail(i,self.admin)['lead']

    def apply(self, action, *ids, user=None, **data):
        items = [dict(id=i,version=self.read(i)['version']) for i in ids]
        return crm.bulk(dict(action=action,items=items,**data),user or self.admin)

    def permit(self,i):
        crm.identity(i,dict(version=self.read(i)['version'],channel='短信',target='13800000000',
                             permission='已授权',scope='到店预约',proof='同意回访 #123',
                             expires=store.now()+86400),self.admin)

    def test_company_conflict_is_held_until_review(self):
        rows=[dict(company='示例商行',city='成都',note='实地拜访',source='展会'),
              dict(company='示例商行',city='成都',note='有批发需求',source='广告')]
        res=crm.batch(dict(rows=rows),self.admin)
        self.assertEqual(res['added'],1)
        old=res['ids'][0]
        self.assertEqual(self.read(old)['sources'],['展会'])
        i=res['reviews'][0]
        self.assertEqual(crm.batch(dict(rows=rows),self.admin)['reviews'],[i])
        info=growth.detail('candidate',i,self.admin)
        self.assertEqual(info['review']['kind'],'company')
        payload=dict(action='merge',version=info['version'],lead=old,lead_version=self.read(old)['version'])
        with self.assertRaises(HTTPException):
            growth.resolve_review(i,payload,self.a)
        with self.assertRaises(HTTPException):
            growth.resolve_review(i,dict(payload,lead_version=0),self.admin)
        growth.resolve_review(i,payload,self.admin)
        self.assertEqual(self.read(old)['sources'],['展会','广告'])
        self.assertIn('有批发需求',str(crm.detail(old,self.admin)['events']))
        self.assertNotIn('reviews',crm.batch(dict(rows=rows),self.admin))
        self.assertEqual(crm.items(u=self.admin)['total'],1)

    def test_shared_switchboard_is_not_a_second_delivery_address(self):
        rows=[dict(company='示例甲店',city='成都',phone='02800000000',source='展会'),
              dict(company='示例乙店',city='成都',phone='02800000000',source='广告',tags=['成都'])]
        res=crm.batch(dict(rows=rows,owner=self.a['id']),self.admin)
        self.assertEqual(res['added'],1)
        old=res['ids'][0]
        i=res['reviews'][0]
        info=growth.detail('candidate',i,self.admin)
        self.assertEqual(info['review']['kind'],'switchboard')
        result=growth.resolve_review(i,dict(action='separate',version=info['version'],lead=old,
            lead_version=self.read(old)['version']),self.admin)
        new=self.read(result['lead'])
        self.assertEqual(new['company'],'示例乙店')
        self.assertEqual(new['phone'],'')
        self.assertEqual(new['custom']['共用总机'],'02800000000')
        self.assertEqual(new['tags'],['成都'])
        self.assertEqual(new['owner'],self.a['id'])
        self.assertEqual(new['permission'],'待确认')
        self.assertEqual(new['sources'],['广告'])
        self.assertEqual(self.read(old)['sources'],['展会'])
        self.assertNotIn('reviews',crm.batch(dict(rows=rows),self.admin))
        self.assertEqual(crm.items(u=self.admin)['total'],2)
        with self.assertRaises(HTTPException):
            crm.identity(new['id'],dict(version=new['version'],channel='短信',target='02800000000',
                permission='待确认'),self.admin)

    def test_ordinary_repeat_has_no_review_or_contact_side_effect(self):
        row=dict(company='示例公司',city='成都',note='公司介绍',source='展会')
        i=self.make(**row)
        old=crm.detail(i,self.admin)
        again=crm.batch(dict(rows=[row]),self.admin)
        self.assertEqual(again,dict(added=0,skipped=1,ids=[]))
        self.assertEqual(old,crm.detail(i,self.admin))
        self.assertEqual(growth.listing(mode='review',u=self.admin)['items'],[])

    def test_repeated_sources_and_conflicts(self):
        i = self.make(self.a,name='陈',phone='＋８６（１３８） 0000-0000',source='社媒评论')
        j = self.make(self.b,name='罗',channel_id='ABC123',source='企微')
        rows = [dict(name='改名',phone='8613800000000',source='广告投放',permission='已授权'),
                dict(phone='13800000000',channel_id='abc123',source='身份冲突')]
        self.assertEqual(crm.batch({'rows':rows},self.admin)['skipped'],2)
        self.assertEqual(crm.batch({'rows':[dict(phone='13800000000',source='越权',note='请勿联系')]},self.b)['added'],0)
        customer = self.read(i)
        self.assertEqual(customer['phone'],'13800000000')
        self.assertEqual(customer['name'],'陈')
        self.assertEqual(customer['owner'],2)
        self.assertEqual(customer['version'],1)
        self.assertEqual(customer['permission'],'待确认')
        self.assertEqual(customer['sources'],['社媒评论','广告投放'])
        self.assertEqual(self.read(j)['sources'],['企微'])
        self.assertEqual(crm.items(source='广告',u=self.a)['total'],1)
        self.assertEqual(crm.items(q='广告',u=self.b)['total'],0)
        self.assertEqual(crm.items(q='广告',u=self.admin)['total'],1)
        with store.db() as c:
            self.assertEqual(crm.find_duplicate(c,crm.sanitize(rows[0])),i)
            self.assertIsNone(crm.find_duplicate(c,crm.sanitize(rows[1])))
        crm.change(i,dict(version=1,source='手工补录'),self.a)
        self.assertEqual(set(self.read(i)['sources']),{'手工补录','广告投放','社媒评论'})

    def test_bulk_tags_versions_and_ownership(self):
        i = self.make(self.a,name='甲',group_name='上海',tags=['甲','乙'],custom={'区域':'浦东'})
        j = self.make(self.b,name='乙')
        with self.assertRaises(HTTPException) as e:
            self.apply('segment',i,j,user=self.a,group_name='越权')
        self.assertEqual(e.exception.status_code,403)
        with self.assertRaises(HTTPException) as e:
            crm.bulk(dict(action='segment',items=[dict(id=i,version=1),dict(id=j,version=2)],
                          group_name='版本冲突'),self.admin)
        self.assertEqual(e.exception.status_code,409)
        self.assertEqual(self.read(i)['group_name'],'上海')
        self.assertEqual(self.read(i)['version'],1)
        result = self.apply('segment',i,j,i,group_name='华东',tags=['乙','丙'])
        self.assertEqual(result['count'],2)
        self.assertEqual(self.read(i)['tags'],['甲','乙','丙'])
        self.assertEqual(self.read(j)['tags'],['乙','丙'])
        self.assertEqual(self.read(i)['custom'],{'区域':'浦东'})
        self.assertEqual(self.read(i)['version'],2)
        with self.assertRaises(HTTPException):
            self.apply('segment',j,i,tags=[str(n) for n in range(18)])
        self.assertEqual(self.read(j)['tags'],['乙','丙'])

    def test_volunteered_wechat_matches_import_and_channel_registration(self):
        import growth
        i=self.make(channel_id='platform-user',source='抖音')
        j=self.make(name='其他联系人')
        with store.db(True) as c:
            growth.capture_contact(c,i,'可以加我，微信号 wx_ABC123')
            row=crm.sanitize(dict(channel_id='WX_abc123'))
            self.assertEqual(crm.find_duplicate(c,row),i)
            self.assertFalse(crm.duplicate(c,row,exclude=i))
        self.assertEqual(crm.batch(dict(rows=[row]),self.admin)['added'],0)
        self.assertEqual(self.read(i)['channel_id'],'platform-user')
        self.assertEqual(self.read(i)['custom']['微信号'],'wx_ABC123')
        with self.assertRaises(HTTPException):
            crm.identity(j,dict(version=1,channel='微信',target='wx_abc123',permission='待确认'),self.admin)

    def test_assignment_pool_and_task_transfer(self):
        i = self.make(self.a,name='甲')
        j = self.make(self.a,name='乙')
        result=self.apply('visit',i,j,user=self.a,title='演示产品',due=store.now()+3600)
        self.assertEqual(len(result['task_ids']),2)
        with self.assertRaises(HTTPException):
            self.apply('assign',i,user=self.a,owner=3)
        self.apply('assign',i,j,owner=3)
        self.assertFalse(crm.tasks(self.a))
        self.assertEqual(len(crm.tasks(self.b)),2)
        self.apply('pool',i,j)
        self.assertFalse(crm.tasks(self.b))
        self.assertEqual(crm.items(pool=True,u=self.admin)['total'],2)
        self.assertEqual(crm.claim(self.a)['id'],i)
        self.assertTrue(crm.tasks(self.a)[0]['title'].startswith('拜访'))
        with self.assertRaises(HTTPException):
            self.apply('follow',i,j,title='核实需求',due=store.now()+3600)
        self.assertEqual(len(crm.tasks(self.a)),1)
        self.apply('follow',i,user=self.a,title='核实需求',due=store.now()+3600)
        self.assertEqual(len(crm.tasks(self.a)),2)

    def test_customer_invalidation_blocks_grants_and_stops_waiting_jobs(self):
        i = self.make(name='甲',phone='13800000000')
        self.apply('customer',i)
        self.assertEqual(self.read(i)['stage'],'待联系')
        self.assertEqual(crm.items(lifecycle='customer',u=self.admin)['total'],1)
        self.permit(i)
        with store.db(True) as c:
            self.assertEqual(crm_plus.resolve_target(c,self.read(i),'短信'),'13800000000')
            c.execute("""INSERT INTO jobs(kind,lead,title,body,status,creator,due,created)
                         VALUES('contact',?,'回访','提醒','queued',1,1,1)""",(i,))
        self.apply('invalidate',i,proof='号码有误')
        self.assertEqual(crm.items(lifecycle='invalid',u=self.admin)['total'],1)
        self.assertEqual(crm.items(lifecycle='customer',u=self.admin)['total'],0)
        self.assertEqual(self.read(i)['invalid_reason'],'号码有误')
        with store.db() as c:
            self.assertEqual(store.one(c,'SELECT status FROM jobs')['status'],'cancelled')
            with self.assertRaises(HTTPException):
                crm_plus.resolve_target(c,self.read(i),'短信')
        with self.assertRaises(HTTPException):self.permit(i)
        with self.assertRaises(HTTPException):self.apply('pool',i)
        with self.assertRaises(HTTPException):crm.export(self.admin,ids=str(i))
        self.apply('restore',i)
        self.assertEqual(self.read(i)['lifecycle'],'customer')
        self.assertEqual(self.read(i)['permission'],'待确认')
        self.assertEqual(crm.items(channel='短信',u=self.admin)['total'],0)
        self.permit(i)
        self.apply('deny',i,proof='客户要求停止营销')
        self.apply('invalidate',i,proof='信息待复核')
        self.apply('restore',i)
        self.assertEqual(self.read(i)['permission'],'已拒绝')
        with self.assertRaises(HTTPException):crm.export(self.admin,ids=str(i))

    def test_refusal_on_import_duplicate_and_incoming(self):
        with store.db(True) as c:
            store.setting_set(c,'crm_follow_hours','8')
        rows = acquisition.parse_comments('甲：请 勿 再 联 系我\n乙：ＳＴＯＰ\n丙：退订')
        ids=crm.batch({'rows':rows},self.admin)['ids']
        self.assertEqual([self.read(i)['permission'] for i in ids],['已拒绝']*3)
        self.assertFalse(crm.tasks(self.admin))
        i = self.make(phone='13800000000')
        self.permit(i)
        crm.batch({'rows':[dict(phone='13800000000',note='不用再打电话')]},self.admin)
        self.assertEqual(self.read(i)['permission'],'已拒绝')
        self.assertEqual(self.read(i)['version'],3)
        j = self.make(name='丁')
        crm.activity(j,dict(kind='客户消息',body='我想询价，请停止发短信'),self.admin)
        self.assertEqual(self.read(j)['permission'],'已拒绝')
        self.assertEqual(self.read(j)['score'],0)

    def test_import_selection_sort_and_restricted_export(self):
        rows=acquisition.parse_table('客户姓名,广告渠道,表单留言\n=公式,广告投放,本周申请试用并咨询报价'.encode(),'客户.csv')
        i=crm.batch({'rows':rows},self.a)['ids'][0]
        j=self.make(self.b,name='其他销售')
        k=self.make(self.a,name='其他联系人')
        self.assertEqual(crm.items(sort='score',u=self.a)['items'][0]['id'],i)
        self.assertEqual(crm.items(ids=f'{i},{j}',u=self.a)['total'],1)
        csv=crm.export(self.a,ids=f'{i},{i}').body.decode('utf-8-sig')
        self.assertIn("'=公式",csv)
        self.assertIn('广告投放',csv)
        self.assertNotIn('其他联系人',csv)
        self.assertNotIn('permission',csv)
        for value in ('',f'{k},{j}','0','-1','1,','1 OR 1'):
            with self.assertRaises(HTTPException):crm.export(self.a,ids=value)

    def test_restricted_search_uses_the_plan_workflow(self):
        for source in ('social','company'):
            with self.assertRaises(HTTPException) as e:
                crm.search(dict(source=source,keyword='示例'),self.admin)
            self.assertEqual(e.exception.status_code,410)
        rows=crm.search(dict(source='comments',text='甲：想询价'),self.admin)
        self.assertEqual(rows[0]['name'],'甲')

    def test_stale_drafts_cannot_return_on_restore(self):
        import prospect
        import growth
        plan=prospect.create(dict(need='测试获客',source='social',platform='抖音',
                                  kind='comments',keywords=['产品'],intent_words=['报价']),self.admin)['id']
        with store.db(True) as c:
            prospect.collect(c, store.get(c,'prospect_plans',plan),
                             [dict(channel_id='example-id',text='请提供产品报价')])
        entry=growth.listing(mode='draft',u=self.admin)['items'][0]
        i=growth.detail('candidate',entry['id'],self.admin)['lead']
        self.apply('invalidate',i,proof='身份待核实')
        self.apply('restore',i)
        self.assertFalse(growth.listing(mode='draft',u=self.admin)['items'])
        with store.db(True) as c:
            prospect.collect(c, store.get(c,'prospect_plans',plan),
                             [dict(channel_id='example-id',text='请发新报价')])
        self.assertTrue(growth.listing(mode='draft',u=self.admin)['items'])
        self.apply('deny',i,proof='撤销授权')
        with store.db() as c:
            self.assertEqual(store.one(c,'SELECT draft FROM growth_marks WHERE candidate=?',entry['id'])['draft'],'')


if __name__=='__main__':
    unittest.main()
