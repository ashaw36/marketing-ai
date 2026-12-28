"""Offline content planning, reference safety and reviewed delivery tests."""
from datetime import date, timedelta
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from PIL import Image
from io import BytesIO

import avatars, delivery, documents, knowledge_policy, planner, planner_content, planner_references, projects, remix, store
import intelligence, presenter_media as media


class PlannerTests(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory(prefix='planner-test-')))
        self.enterContext(patch.object(store,'ROOT',self.root))
        for mod in (projects,remix,planner):self.enterContext(patch.object(mod,'throttle'))
        (self.root/'videos').mkdir()
        with store.db(True) as c:
            c.executescript(store.SCHEMA)
            projects.migrate(c);remix.migrate(c);avatars.migrate(c);planner.migrate(c)
            documents.migrate(c);knowledge_policy.migrate(c)
            c.execute("INSERT INTO users(name,password,role) VALUES('owner','','admin'),('other','','admin'),('sales','','sales')")
            c.executemany('INSERT INTO accounts(channel,name,remote_id) VALUES(?,?,?)',[
                ('抖音','品牌主账号','dy-1'),('小红书','品牌笔记号','xhs-1'),('视频号','企业视频号','wx-1')])
        self.user=dict(id=1,name='owner',role='admin')
        self.other=dict(id=2,name='other',role='admin')
        self.sales=dict(id=3,name='sales',role='sales')
        app=FastAPI()
        for mod in (projects,remix,planner):
            app.include_router(mod.router)
            app.dependency_overrides[mod.current]=lambda:self.user
        self.client=self.enterContext(TestClient(app,base_url='http://testserver/api/'))
        self.asset=self.image()
        self.plan=self.create_plan()

    def image(self,name='产品画面'):
        out=BytesIO();Image.new('RGB',(360,640),'#407866').save(out,format='PNG')
        r=self.client.post('projects/assets',files={'file':(name+'.png',out.getvalue(),'image/png')},data={'authorized':'true'})
        self.assertEqual(r.status_code,200,r.text[:200])
        return r.json()['id']

    def request(self,path,body=None,method='post',status=200):
        r=getattr(self.client,method)(path,json=body) if body is not None else getattr(self.client,method)(path)
        self.assertEqual(r.status_code,status,r.text[:400])
        return r.json() if r.content else {}

    def create_plan(self):
        return self.request('planner',dict(company='青木家居',product='橡木餐桌',audience='准备装修的家庭',
            facts='橡木桌面，提供上门测量。',start_date=date.today().isoformat()))['plan']

    def script(self,day):
        self.request(f'planner/{day}/script',{'mode':'rules'})

    def test_calendar_contains_thirty_editable_topics_and_is_author_scoped(self):
        plan=self.plan
        self.assertEqual(len(plan['days']),30)
        self.assertEqual(len({d['topic'] for d in plan['days']}),30)
        self.assertEqual(plan['days'][0]['day'],1)
        self.assertEqual(len(plan['strategy']),10)
        self.assertTrue(plan['advice'])
        self.user=self.sales
        self.assertEqual(self.client.get('planner').json()['plans'],[])
        self.request(f"planner/{plan['days'][0]['id']}/save",dict(topic='越权',script='x',post='x'),status=403)
        self.request('planner',dict(company='店',product='物品'),status=403)

    def test_rules_model_failure_and_reference_evidence(self):
        item=self.plan['days'][0]
        self.script(item['id'])
        with store.db() as c:
            saved=store.get(c,'creative_days',item['id'])
        self.assertIn('橡木餐桌',saved['script'])
        with patch.object(intelligence,'generate',side_effect=HTTPException(503,'model unavailable')):
            self.request(f"planner/{item['id']}/script",{'mode':'model'},status=503)
        result=self.request('planner/references',dict(authorized=True,kind='video',name='获授权样例',product='橡木餐桌',
            text='怎么挑餐桌？先看桌面材料。欢迎咨询。',samples='怎么挑餐桌 | 32 | 2026-05-02 | 120 | 真人出镜'))
        self.assertIn('口播文本',result['evidence'])
        self.assertTrue(any(row[0]=='营销逻辑' for row in result['report']))
        self.request('planner/references',dict(authorized=False,kind='video'),status=400)

    def test_failed_script_recovers_and_plan_day_saves_account_schedule(self):
        day=self.plan['days'][0]
        with store.db(True) as c:c.execute("UPDATE creative_days SET work='failed',error='temporary error' WHERE id=?",(day['id'],))
        self.request(f"planner/{day['id']}/script",{'mode':'rules'})
        due=store.now()+3600
        self.request(f"planner/{day['id']}/save",dict(topic=day['topic'],script='已核实的口播',post='平台发布文案',account=1,due=due))
        with store.db() as c:
            row=store.get(c,'creative_days',day['id'])
        self.assertEqual((row['work'],row['account'],row['due'],row['error']),('planned',1,due,''))

    def test_redirect_cannot_leave_allowed_platform_hosts(self):
        seen=[]
        def handler(req):
            seen.append(str(req.url))
            return httpx.Response(302,headers={'location':'http://127.0.0.1:8765/private'})
        real=httpx.Client
        with patch.object(httpx,'Client',side_effect=lambda **kw:real(transport=httpx.MockTransport(handler),**kw)):
            with self.assertRaises(HTTPException):
                planner_references.fetch('video','https://www.douyin.com/video/1','sample')
        self.assertEqual(len(seen),1)

    def test_render_queue_has_limit_owner_checks_and_no_readiness_flag_dependency(self):
        days=self.plan['days'][:2]
        for d in days:self.script(d['id'])
        out=self.request('planner/render',dict(items=[{'day':d['id']} for d in days],
            assets={str(d['id']):[self.asset] for d in days},confirmed=True))
        self.assertEqual(len(out['items']),2)
        with store.db() as c:
            self.assertEqual(store.one(c,'SELECT count(*) n FROM creative_days WHERE work=\'rendering\'')['n'],2)
            for item in out['items']:
                recipe=json.loads(store.one(c,'SELECT content FROM project_exports WHERE video=?',item['video'])['content'])
                self.assertFalse(recipe['original'])
                self.assertTrue(all(s['asset']==self.asset and not s['has_audio'] for s in recipe['scenes']))
        self.user=self.other
        foreign=self.image('another-person')
        self.user=dict(id=1,name='owner',role='admin')
        other_day=self.plan['days'][2]
        self.script(other_day['id'])
        self.request('planner/render',dict(items=[{'day':other_day['id']}],assets={str(other_day['id']):[foreign]},confirmed=True),status=404)
        self.user=self.sales
        self.request('planner/render',dict(items=[{'day':other_day['id']}],assets=[self.asset],confirmed=True),status=403)
        self.user=dict(id=1,name='owner',role='admin')
        self.request('planner/render',dict(items=[{'day':d['id']} for d in self.plan['days'][:11]],assets=[self.asset],confirmed=True),status=400)

    def test_calendar_audio_follows_actual_shots_and_keeps_silent_gaps(self):
        def video(name,sound):
            path=self.root/(name+'.mp4')
            track=['-f','lavfi','-i','sine=frequency=440:duration=4','-c:a','aac'] if sound else ['-an']
            media.ffmpeg('-f','lavfi','-i','color=c=blue:s=360x640:d=4',*track,'-c:v','libx264',path)
            r=self.client.post('projects/assets',files={'file':(path.name,path.read_bytes(),'video/mp4')},
                               data={'authorized':'true'})
            self.assertEqual(r.status_code,200,r.text[:200])
            return r.json()['id']
        silent=video('门店实景',False)
        audio=video('咖啡烘焙',True)
        # The fourth plan has a voiced candidate, but only the still matches its single line.
        samples=[('产品画面',[self.asset],False),('门店实景',[silent],False),
                 ('产品画面\n门店实景\n咖啡烘焙',[self.asset,silent,audio],True),
                 ('产品画面',[self.asset,audio],False),('咖啡烘焙',[audio],True)]
        days=[d['id'] for d in self.plan['days'][:len(samples)]]
        for day,(text,_,_) in zip(days,samples):
            self.request(f'planner/{day}/save',dict(topic=f'样片{day}',script=text))
        out=self.request('planner/render',dict(items=[{'day':day} for day in days],confirmed=True,
            assets={str(day):sample[1] for day,sample in zip(days,samples)},modes={str(day):'custom' for day in days}))
        self.assertEqual(len(out['items']),len(samples))
        for index,(item,(_,assets,audible)) in enumerate(zip(out['items'],samples)):
            with store.db() as c:
                recipe=json.loads(store.one(c,'SELECT content FROM project_exports WHERE video=?',item['video'])['content'])
            self.assertEqual(recipe['original'],audible)
            self.assertEqual([s['asset'] for s in recipe['scenes']],assets[:1] if index==3 else assets)
            self.assertTrue(projects.tick())
            self.assertTrue(planner.tick())
            with store.db() as c:
                day=store.get(c,'creative_days',item['day'])
            self.assertEqual(day['work'],'review',day['error'])
            path=self.root/'videos'/f"{item['video']}.mp4"
            self.assertEqual(projects._inspect(path)['audio'],audible)
            if index==2:
                def peak(start):
                    pcm=media.ffmpeg('-ss',start,'-i',path,'-t','1','-ac','1','-f','s16le','pipe:1',capture=True)
                    return max(map(abs,memoryview(pcm).cast('h')))
                self.assertLess(peak(1),30)
                self.assertLess(peak(4),30)
                self.assertGreater(peak(7),300)

    def test_calendar_silent_images_still_require_anchor_or_beat_music(self):
        day=self.plan['days'][0]['id']
        self.script(day)
        for mode in ('presenter','avatar','beat'):
            self.request('planner/render',dict(items=[{'day':day}],assets=[self.asset],
                modes={str(day):mode},confirmed=True),status=400)
        with store.db() as c:
            self.assertEqual(store.get(c,'creative_days',day)['work'],'planned')
            self.assertFalse(store.one(c,'SELECT video FROM project_exports'))

    def test_manual_review_and_matrix_delivery_deduplicate_per_account(self):
        day=self.plan['days'][0]
        with store.db(True) as c:
            c.execute("INSERT INTO videos(title,script,status,author,created) VALUES('样片','口播','done',1,?)",(store.now(),))
            vid=store.one(c,'SELECT max(id) id FROM videos')['id']
            c.execute("UPDATE creative_days SET script='脚本',work='review',video=? WHERE id=?",(vid,day['id']))
        self.request('planner/publish',{'items':[{'day':day['id'],'account':1,'due':store.now()}],'confirmed':True},status=409)
        self.request(f"planner/{day['id']}/approve",{'video':vid,'confirmed':True})
        result=self.request('planner/publish',{'items':[{'day':day['id'],'account':1,'due':store.now()},
            {'day':day['id'],'account':2,'due':store.now()}],'confirmed':True})
        self.assertEqual(len(result['jobs']),2)
        with store.db() as c:
            self.assertEqual(store.one(c,'SELECT count(*) n FROM creative_deliveries WHERE day=?',day['id'])['n'],2)
            self.assertEqual(store.one(c,'SELECT count(*) n FROM jobs WHERE id IN (?,?)',*result['jobs'])['n'],2)
        self.request('planner/publish',{'items':[{'day':day['id'],'account':1,'due':store.now()}],'confirmed':True},status=409)


if __name__=='__main__':
    unittest.main()
