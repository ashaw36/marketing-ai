"""Offline isolation, plan, re-match, per-user cache and MP4 export tests."""
from contextlib import closing
from io import BytesIO
from pathlib import Path
import json
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

import media_engine as engine
import projects
import remix
import remix_analysis
import remix_plan
import remix_render
import store


class SmartRemix(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory(prefix='smart-remix-')))
        self.enterContext(patch.object(store,'ROOT',self.root))
        self.enterContext(patch.object(projects,'throttle'))
        self.enterContext(patch.object(remix,'throttle'))
        (self.root/'videos').mkdir()
        with store.db(True) as c:
            c.executescript(store.SCHEMA)
            projects.migrate(c)
            remix.migrate(c)
            c.execute("INSERT INTO users(name,password,role) VALUES ('owner','','admin'),('other','','sales')")
        self.u=dict(id=1,name='owner',role='admin')
        self.other=dict(id=2,name='other',role='sales')
        app=FastAPI()
        app.include_router(projects.router)
        app.include_router(remix.router)
        app.dependency_overrides[projects.current]=lambda:self.u
        app.dependency_overrides[remix.current]=lambda:self.u
        self.client=self.enterContext(TestClient(app,base_url='http://testserver/api/'))
        self.images=[self._image('深色产品 设备外观 '+str(i),color) for i,color in enumerate(('black','#666666','white','#204070'))]
        self.plan_request=dict(title='产品介绍',script='采购之前，先看产品做工。\\n这款设备适合车间使用。\\n需要详细规格，请在评论区留言。',
            assets=self.images,mode='semantic',seconds=2,count=2)

    def _image(self,name,color):
        out=BytesIO()
        Image.new('RGB',(720,1280),color).save(out,format='PNG')
        response=self.client.post('projects/assets',files={'file':(name+'.png',out.getvalue(),'image/png')},
                                  data={'authorized':'true'})
        self.assertEqual(response.status_code,200,response.text[:300])
        return response.json()['id']

    def post(self,path,body,status=200):
        response=self.client.post(path,json=body)
        self.assertEqual(response.status_code,status,response.text[:480])
        return response.json() if response.content else {}

    def test_analysis_is_local_cached_author_scoped_and_marks_duplicates(self):
        self.assertEqual(len(self.client.get('remix').json()['assets']),len(self.images))
        duplicate=self._image('产品设备副本','#204070')
        result=self.post('remix/analyze',{'assets':[self.images[-1],duplicate]})
        rows={row['id']:row for row in result['assets']}
        self.assertEqual(rows[self.images[-1]]['analysis']['digest'],rows[duplicate]['analysis']['digest'])
        self.assertEqual(rows[duplicate]['analysis']['duplicate_of'],self.images[-1])
        self.assertGreater(rows[self.images[-1]]['analysis']['quality'],0)
        self.assertIn('设备',rows[self.images[-1]]['analysis']['tags'])
        self.u=self.other
        self.assertEqual(self.client.get('remix').json()['assets'],[])
        self.post('remix/analyze',{'assets':[self.images[0]]},404)

    def test_plan_batch_constraints_templates_and_respects_labels(self):
        result=self.post('remix/plan',self.plan_request)
        self.assertEqual(len(result['plans']),2)
        for plan in result['plans']:
            content=plan['content']
            self.assertEqual(content['remix'],True)
            self.assertEqual(sum(x['seconds'] for x in content['scenes']),content['seconds'])
            self.assertEqual(len(content['scenes']),3)
            self.assertEqual(content['transition'],'cut')
            self.assertTrue(all(len(s['reason'])>0 for s in content['scenes']))
        first=[x['asset'] for x in result['plans'][0]['content']['scenes']]
        second=[x['asset'] for x in result['plans'][1]['content']['scenes']]
        self.assertNotEqual(first,second)
        self.post('remix/assets/'+str(self.images[0]),{'category':'scene','tags':['门店场景']})
        self.post('remix/assets/'+str(self.images[1]),{'category':'product','tags':['产品展示']})
        self.post('remix/assets/'+str(self.images[2]),{'category':'brand','tags':['品牌信息']})
        template=self.post('remix/plan',{**self.plan_request,'mode':'template','template':'story','count':1})
        self.assertEqual([s['reason'] for s in template['plans'][0]['content']['scenes']],
                         ['符合模板的镜头类型']*3)
        self.post('remix/plan',{**self.plan_request,'mode':'beat'},400)
        self.post('remix/plan',{**self.plan_request,'assets':[]},400)
        self.post('remix/plan',{**self.plan_request,'count':9},400)
        self.post('remix/plan',{**self.plan_request,'assets':[self.images[0]],'repeat':1},400)

    def test_rematch_change_one_scene_and_reject_other_owner(self):
        result=self.post('remix/plan',{**self.plan_request,'count':1})
        entry=result['plans'][0]
        old=[s.copy() for s in entry['content']['scenes']]
        changed=self.post('remix/rematch',{'plan':entry,'index':0,'assets':self.images})
        self.assertEqual(changed['scene']['caption'],old[0]['caption'])
        self.assertEqual(changed['scene']['seconds'],old[0]['seconds'])
        self.assertNotEqual(changed['scene']['asset'],old[0]['asset'])
        self.assertEqual(entry['content']['scenes'],old)
        self.u=self.other
        self.post('remix/rematch',{'plan':entry,'index':0,'assets':self.images},404)

    def test_enqueue_is_immutable_reviewable_and_integrates_native_export(self):
        planned=self.post('remix/plan',{**self.plan_request,'count':1})
        out=self.post('remix/exports',{'plans':planned['plans'],'confirmed':True})
        self.assertEqual(len(out['videos']),1)
        with store.db() as c:
            row=store.one(c,'SELECT * FROM videos WHERE id=?',out['videos'][0])
            export=store.one(c,'SELECT * FROM project_exports WHERE video=?',out['videos'][0])
        self.assertEqual(row['status'],'waiting')
        content=json.loads(export['content'])
        self.assertTrue(content['remix'])
        self.assertTrue(projects.tick())
        with store.db() as c:row=store.one(c,'SELECT * FROM videos WHERE id=?',out['videos'][0])
        self.assertEqual(row['status'],'done',row['error'])
        history=self.client.get('projects/exports').json()[0]
        path=self.root/'videos'/f'{row["id"]}.mp4'
        inspected=projects._inspect(path)
        self.assertEqual(history['status'],'done')
        self.assertFalse(inspected['audio'])
        self.assertEqual(round(inspected['duration']),content['seconds'])
        self.assertTrue(path.is_file())

    def test_reuse_unchanged_segments_and_delete_source_clears_user_cache(self):
        generated=self.post('remix/plan',{**self.plan_request,'count':1})['plans'][0]
        with store.db() as c:
            rows=store.allrows(c,'SELECT id,filename FROM project_assets WHERE author=?',self.u['id'])
        paths={str(row['id']):str(projects._path(row['filename'])) for row in rows}
        content=generated['content']
        output=self.root/'first.mp4'
        with patch.object(engine,'render_video',wraps=engine.render_video) as render:
            remix_render.render(content,paths,generated['title'],'',str(output),self.u['id'])
            self.assertEqual(render.call_count,3)
            self.assertTrue(output.is_file())
            second=self.root/'second.mp4'
            remix_render.render(content,paths,generated['title'],'',str(second),self.u['id'])
            self.assertEqual(render.call_count,3)
            modified=json.loads(json.dumps(content))
            modified['scenes'][1]['caption']='这是已修改的一幕。'
            third=self.root/'third.mp4'
            remix_render.render(modified,paths,generated['title'],'',str(third),self.u['id'])
            self.assertEqual(render.call_count,4)
        files=list(remix_render.cache_dir(self.u['id']).glob('*.mp4'))
        self.assertEqual(len(files),4)
        unused=next(x for x in self.images if x not in {s['asset'] for s in content['scenes']})
        self.assertEqual(self.client.delete('projects/assets/'+str(unused)).status_code,200)
        self.assertFalse(remix_render.cache_dir(self.u['id']).exists())

    def test_windows_ffmpeg_renders_both_transitions_at_expected_duration(self):
        entry=self.post('remix/plan',{**self.plan_request,'count':1})['plans'][0]
        with store.db() as c:
            rows=store.allrows(c,'SELECT id,filename FROM project_assets WHERE author=?',self.u['id'])
        paths={str(row['id']):str(projects._path(row['filename'])) for row in rows}
        for transition in ('fade','flash'):
            content=json.loads(json.dumps(entry['content']))
            content['transition']=transition
            output=self.root/(transition+'.mp4')
            remix_render.render(content,paths,entry['title'],'',str(output),self.u['id'])
            self.assertTrue(output.is_file())
            inspected=projects._inspect(output)
            self.assertAlmostEqual(inspected['duration'],content['seconds'],delta=.25)
            self.assertFalse(inspected['audio'])

    def test_tag_edit_validates_owner_and_category(self):
        result=self.post('remix/assets/'+str(self.images[0]),{'tags':['新品','设备'],'category':'product'})
        self.assertIn('新品',result['analysis']['tags'])
        self.assertEqual(result['analysis']['category'],'product')
        self.post('remix/assets/'+str(self.images[0]),{'category':'admin'},400)
        self.u=self.other
        self.post('remix/assets/'+str(self.images[0]),{'tags':['bad']},404)
        self.assertEqual(self.client.delete('remix/items/1').status_code,404)


if __name__=='__main__':
    unittest.main()
