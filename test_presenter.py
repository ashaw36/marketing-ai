"""Isolated presenter and official provider contract tests. No real account, upload or TTS."""
from contextlib import closing
from io import BytesIO
import json
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from fastapi import HTTPException, UploadFile
import httpx
from PIL import Image

import avatars, configure_presenter, delivery, maintenance, presenter as p
import presenter_provider as svc
import presenter_media as media
import projects
import store


class Presenter(unittest.TestCase):
    def setUp(self):
        self.tmp=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root=self.tmp/'runtime'
        self.enterContext(patch.object(store,'ROOT',self.root))
        self.enterContext(patch.dict(os.environ,FLOW_WORKER='1',PRESENTER_PROVIDER='bailian',
            PRESENTER_BAILIAN_KEY='offline-contract-test',PRESENTER_WORKSPACE='llm-fake',PRESENTER_STORAGE='trial'))
        self.enterContext(patch.object(httpx.HTTPTransport,'handle_request',side_effect=AssertionError('no web')))
        store.initialize()
        with store.db(True) as c:
            c.execute("INSERT INTO users(name,password,role) VALUES ('owner','','admin'),('staff','','sales')")
            self.u,self.other=store.allrows(c,'SELECT * FROM users ORDER BY id')
        self.sample=store.BASE/'示例'/'咖啡店试饮.mp4'
        self.exp=store.now()+3600
        self.clip=self.upload('face','avatar.mp4',self.sample.read_bytes())
        self.voice=p.create_voice(dict(kind='commercial',name='商用',voice_id='Cherry',proof='测试',authorized=True,expires=self.exp),self.u)['id']
        self.data=dict(items=[{'title':'原片','script':'工作日来喝一杯咖啡，提前两天预约。'}],client_id='a'*32,
            voice=self.voice,mode='render',budget=5000,face=self.clip,options={'layout':'full'},confirmed=True)
        self.calls=[]

    def upload(self,kind,name,body):
        return p.upload(UploadFile(BytesIO(body),filename=name),kind,name,'测试',self.exp,True,self.u)['id']

    def current(self):
        return p.index(self.u)['jobs'][0]

    def immediate(self):
        with store.db(True) as c:c.execute('UPDATE presenter_jobs SET due=0')
        p.tick()

    def mock(self,fn):
        client=httpx.Client
        self.enterContext(patch.object(httpx,'Client',side_effect=lambda **kwargs:client(transport=httpx.MockTransport(fn),**kwargs)))

    def provider(self,r):
        path=r.url.path
        self.calls.append(path)
        if r.url.host.endswith('.aliyuncs.com') and '.oss-' in r.url.host:
            self.assertNotIn('Authorization',r.headers)
            if r.method=='POST':return httpx.Response(200)
            return httpx.Response(200,content=self.sample.read_bytes())
        self.assertEqual(r.headers['Authorization'],'Bearer offline-contract-test')
        if path.endswith('/uploads'):
            self.assertEqual(r.headers['content-type'],'application/json')
            return httpx.Response(200,json={'data':{'upload_dir':'test','upload_host':'https://up.oss-cn-beijing.aliyuncs.com',
              'oss_access_key_id':'fixture','policy':'policy','x_oss_object_acl':'private','x_oss_forbid_overwrite':'true','signature':'fixture'}})
        if path.endswith('/customization'):
            if json.loads(r.content)['input']['action']=='create_voice':
                return httpx.Response(200,json={'output':{'voice_id':'cosyvoice-v3.5-flash-jwvoice-abc'}})
            return httpx.Response(200,json={'output':{'status':'OK'}})
        if path.endswith(('/generation','/SpeechSynthesizer')):
            return httpx.Response(200,json={'output':{'audio':{'url':'https://audio.oss-cn-beijing.aliyuncs.com/clip'}}})
        if path.endswith('/video-synthesis'):
            body=json.loads(r.content)
            self.assertEqual(r.headers['X-DashScope-Async'],'enable')
            self.assertEqual(r.headers['X-DashScope-OssResourceResolve'],'enable')
            self.assertTrue(body['input']['audio_url'].startswith('oss://'))
            if body['model']=='videoretalk':
                self.assertTrue(body['parameters']['video_extension'])
                self.assertIn('video_url',body['input'])
            else:
                self.assertEqual(body['model'],'wan2.2-s2v')
                self.assertIn('image_url',body['input'])
                self.assertEqual(body['parameters']['resolution'],'480P')
            return httpx.Response(200,json={'output':{'task_id':'sample-1','task_status':'PENDING'}})
        if path.endswith('/tasks/sample-1'):
            return httpx.Response(200,json={'output':{'task_id':'sample-1','task_status':'SUCCEEDED',
                'results':{'video_url':'http://out.oss-cn-beijing.aliyuncs.com/movie'}}})
        raise AssertionError(path)

    def test_contract_for_video_and_approved_publication(self):
        self.mock(self.provider)
        self.assertTrue(p.check(self.u)['ready'])
        body=self.data
        self.assertEqual(p.queue(body,self.u)['ids'],[1])
        self.assertTrue(p.queue(body,self.u)['duplicate'])
        self.assertTrue(p.tick())
        self.assertEqual(self.current()['state'],'rendering',self.current())
        self.immediate()
        row=self.current()
        self.assertEqual(row['state'],'verify',row)
        self.assertTrue((self.root/'videos/1.mp4').is_file())
        self.assertNotIn('offline-contract-test',str(p.index(self.u)))
        with store.db() as c:
            with self.assertRaises(HTTPException):avatars.check_publish(c,row['video'])
        avatars.verify(row['run'],dict(approve=True,memo='已核对'),self.u)
        with store.db() as c:avatars.check_publish(c,row['video'])
        self.assertEqual(self.current()['state'],'approved')
        p.revoke(dict(kind='voice',id=self.voice),self.u)
        with store.db() as c:
            with self.assertRaises(HTTPException):avatars.check_publish(c,row['video'])
        self.assertFalse(self.current()['active'])
        self.assertEqual(avatars.index(self.u)['runs'],[])

    def test_personal_enrollment_reused_and_photo_limit(self):
        self.mock(self.provider)
        image=BytesIO()
        Image.new('RGB',(600,700),'white').save(image,format='PNG')
        photo=self.upload('face','face.png',image.getvalue())
        wav=self.tmp/'a.wav'
        media.audio(self.sample,wav)
        reference=self.upload('reference','ref.wav',wav.read_bytes())
        v=p.create_voice(dict(name='本人',kind='personal',proof='测试',reference=reference,expires=self.exp,authorized=True),self.u)['id']
        data={**self.data,'face':photo,'voice':v,'items':self.data['items']*2}
        data['items'][1]=dict(title='第二条',script='周末到店免费体验')
        p.queue(data,self.u)
        p.tick()
        p.tick()
        self.assertEqual(self.calls.count('/api/v1/services/audio/tts/customization'),3,self.current())
        self.assertEqual(self.calls.count('/api/v1/services/aigc/image2video/video-synthesis'),2,self.current())
        with self.assertRaises(ValueError):svc.validate_length('image',20)
        p.revoke({'id':reference,'kind':'file'},self.u)
        self.assertFalse(p.index(self.u)['voices'][0]['active'])
        self.assertEqual(self.current()['state'],'cancelled')

    def test_drive_only_and_budget(self):
        self.mock(self.provider)
        wav=self.tmp/'drive.wav'
        seconds=media.audio(self.sample,wav)
        audio=self.upload('audio','drive.wav',wav.read_bytes())
        data={**self.data,'voice':None,'audio':audio,'mode':'drive'}
        estimate=p.estimate(data,self.u)
        self.assertEqual(estimate['total_fen'],svc.pricing('video',seconds))
        with self.assertRaises(HTTPException):p.queue({**data,'budget':1},self.u)
        self.assertFalse(self.calls)
        p.queue(data,self.u)
        p.tick()
        self.assertEqual(self.current()['state'],'rendering',self.current())
        self.assertFalse(any(s.endswith('/generation') for s in self.calls))

    def test_access_and_batch_and_recovery(self):
        with self.assertRaises(HTTPException):p.index(self.other)
        with self.assertRaises(HTTPException):p.preview(1,self.other)
        with self.assertRaises(HTTPException):p.queue(self.data,self.other)
        with self.assertRaises(HTTPException):p.queue({**self.data,'items':self.data['items']*11},self.u)
        with self.assertRaises(HTTPException):p.queue({**self.data,'items':[{},{}]},self.u)
        with self.assertRaises(HTTPException):p.estimate({**self.data,'options':{'layout':'insert'}},self.u)
        p.queue(self.data,self.u)
        with self.assertRaises(HTTPException):p.queue({**self.data,'budget':9000},self.u)
        folder=self.tmp/'restored'
        report=maintenance.restore(maintenance.backup(self.root,self.tmp/'backup'),folder)
        self.assertEqual(report['assets'],1)
        with patch.object(store,'ROOT',folder):
            self.assertEqual(self.current()['state'],'review')
            self.assertFalse(p.tick())
        p.cancel(1,self.u)
        self.assertFalse(p.tick())
        self.assertEqual(self.current()['state'],'cancelled')

    def test_no_blind_resubmit_after_timeout(self):
        def respond(r):
            if r.url.path.endswith('video-synthesis'):
                self.calls.append('timeout')
                raise httpx.ReadTimeout('no receipt')
            return self.provider(r)
        self.mock(respond)
        p.queue(self.data,self.u)
        p.tick()
        self.immediate()
        self.assertEqual(self.calls.count('timeout'),1)
        self.assertEqual(self.current()['state'],'review')
        with self.assertRaises(HTTPException):p.retry(1,{'client_id':'b'*32,'confirmed':True},self.u)

        with self.assertRaises(HTTPException):p.recheck(1,self.u)

    def test_recover_original_order_no_extra_submission(self):
        self.mock(self.provider)
        p.queue(self.data,self.u)
        p.tick()
        with patch('presenter_pack.package',side_effect=ValueError('interrupted')):self.immediate()
        self.assertEqual(self.current()['state'],'review')
        with self.assertRaises(HTTPException):p.recheck(1,self.other)
        p.recheck(1,self.u)
        with self.assertRaises(HTTPException):p.recheck(1,self.u)
        p.tick()
        self.assertEqual(self.current()['state'],'verify')
        self.assertEqual(self.calls.count('/api/v1/services/aigc/image2video/video-synthesis'),1)
        self.assertEqual(self.calls.count('/api/v1/tasks/sample-1'),2)

    def test_image_constraints_and_voice_id(self):
        self.assertTrue(svc.VOICE_ID.fullmatch('cosyvoice-v3.5-flash-jwvoice-t1'))
        self.assertFalse(svc.ID.fullmatch('job.1'))
        with self.assertRaises(ValueError):media.photo_size(400,3000)
        media.photo_size(600,1000)

    def test_pack_when_offline_and_revoke(self):
        with patch.dict(os.environ,FLOW_WORKER='0',PRESENTER_BAILIAN_KEY=''):
            with self.assertRaises(HTTPException):p.queue(self.data,self.u)
            body={**self.data,'mode':'pack','voice':None}
            p.queue(body,self.u)
            with patch('presenter_pack.package',side_effect=ValueError('bad input')):p.tick()
            self.assertEqual(self.current()['state'],'failed')
            again={'client_id':'b'*32,'confirmed':True}
            p.retry(1,again,self.u)
            self.assertTrue(p.retry(1,again,self.u)['duplicate'])
            with self.assertRaises(HTTPException):p.retry(1,{**again,'client_id':'c'*32},self.u)
            p.revoke({'kind':'file','id':self.clip},self.u)
            self.assertFalse(p.tick())

    def test_private_storage_no_temporary_handoff(self):
        sent=[]
        def respond(r):
            if r.url.path.endswith('/video-synthesis'):
                self.assertNotIn('X-DashScope-OssResourceResolve',r.headers)
                body=json.loads(r.content)
                self.assertEqual(body['input']['audio_url'],'https://media.invalid/drive.wav')
                sent.append('private')
                return httpx.Response(200,json={'output':{'task_id':'private-1'}})
            if r.url.path.endswith('/uploads'):raise AssertionError('unexpected trial storage')
            return self.provider(r)
        self.mock(respond)
        with patch.dict(os.environ,PRESENTER_STORAGE='private_oss'),patch.object(svc.oss,'validate'),patch.object(svc.oss,'upload',side_effect=lambda path,expires:'https://media.invalid/'+path.name):
            p.queue(self.data,self.u)
            p.tick()
            self.assertEqual(sent,['private'])
            self.assertEqual(self.current()['remote'],'private-1')

    def test_voice_only_skips_lip_sync_video_api(self):
        speech=self.tmp/'speech.wav'
        media.ffmpeg('-f','lavfi','-i','sine=frequency=450:duration=25','-ar','24000',speech)
        def provider(request):
            if request.url.path=='/clip':
                return httpx.Response(200,content=speech.read_bytes())
            return self.provider(request)
        self.mock(provider)
        product=self.upload('product','product.mp4',self.sample.read_bytes())
        script='企业采购请提前预约。'*10
        body={**self.data,'face':None,'product':product,'options':{'layout':'voice'},
              'items':[dict(title='产品实拍',script=script)]}
        estimate=p.estimate(body,self.u)
        self.assertEqual((estimate['seconds'],estimate['total_fen']),(25,2))
        with self.assertRaises(HTTPException):p.queue({**body,'budget':1},self.u)
        self.assertFalse(self.calls)
        body['budget']=2
        p.queue(body,self.u)
        self.assertTrue(p.tick())
        self.assertTrue(self.current()['remote'].startswith('localv_'),self.current())
        self.assertEqual(self.current()['estimate'],2)
        self.assertEqual(self.calls,['/api/v1'+svc.TTS])
        self.assertTrue(p.tick())
        self.assertEqual(self.current()['state'],'verify',self.current())
        output=projects._inspect(self.root/'videos/1.mp4')
        self.assertTrue(output['audio'])
        self.assertAlmostEqual(output['duration'],25,delta=.25)
        self.assertFalse(list(self.root.glob('presenter-*')))

    def test_voice_only_uses_audio_duration_limits_even_for_image_products(self):
        self.mock(self.provider)
        image=BytesIO()
        Image.new('RGB',(600,700),'white').save(image,format='PNG')
        product=self.upload('product','product.png',image.getvalue())
        photo=self.upload('face','face.png',image.getvalue())
        def inputs(seconds):
            return {**self.data,'face':None,'product':product,'options':{'layout':'voice'},
                    'items':[dict(title='产品静图',script='测试文稿'*seconds)]}
        for seconds in (19,20,25,119):
            self.assertEqual(p.estimate(inputs(seconds),self.u)['seconds'],seconds)
            svc.validate_length('voice',seconds)
        for op in (p.estimate,p.queue):
            with self.assertRaisesRegex(ValueError,'119'):op(inputs(120),self.u)
            with self.assertRaisesRegex(ValueError,'照片驱动'):
                op({**inputs(20),'face':photo,'options':{'layout':'full'}},self.u)
        with self.assertRaises(ValueError):svc.validate_length('voice',2)
        with self.assertRaises(ValueError):svc.validate_length('voice',120)
        self.assertFalse(self.calls)
        self.assertFalse(p.index(self.u)['jobs'])

    def test_real_audio_duration_stops_video_before_charging(self):
        self.mock(self.provider)
        price=p.estimate(self.data,self.u)['total_fen']
        p.queue({**self.data,'budget':price},self.u)
        p.tick()
        self.assertEqual(self.current()['state'],'failed')
        self.assertIn('超出预算',self.current()['message'])
        self.assertFalse(any(path.endswith('video-synthesis') for path in self.calls))

    def test_restricted_oss_and_key_config(self):
        for url in ('file:///C:/a','https://example.invalid/x','https://user:secret@oss.aliyuncs.com/'):
            with self.assertRaises(ValueError):svc._oss(url)
        path=self.tmp/'.env'
        path.write_text('PORT=8765\n# 原有配置\nPRESENTER_PROVIDER=selfhost\n',encoding='utf8')
        configure_presenter.save(path,'llm-unit','testing-only-abcdefghijkl')
        self.assertIn('PORT=8765',path.read_text('utf8'))
        self.assertEqual(path.read_text('utf8').count('PRESENTER_PROVIDER='),1)
        with self.assertRaises(ValueError):configure_presenter.save(path,'https://bad','test')
