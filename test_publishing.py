"""Isolated publishing integration and asset recovery."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import httpx
from fastapi import HTTPException
import delivery, maintenance, publishing, store, studio


class PublishingTests(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        for mod in (store,studio):
            self.enterContext(patch.object(mod,'ROOT',self.root/'source'))
        self.enterContext(patch.dict(os.environ,DOUYIN_TOKEN_MAIN='offline',DELIVERY_URL=''))
        store.initialize()
        with store.db(True) as c:
            c.execute("INSERT INTO users(name,password,role) VALUES('主管','','admin')")
            self.u=store.get(c,'users',1)
            c.execute("INSERT INTO videos(title,script,status,author,created) VALUES('样例','','done',1,1)")
        studio.video_path(1).write_bytes(b'media')
        delivery.new_account(dict(name='样例',channel='抖音',remote_id='open_id'),self.u)
        publishing.bind(dict(account=1,slot='main',expires=store.now()+600),self.u)
        delivery.create_jobs(dict(kind='publish',title='样例',body='正文',video_id=1,accounts=[1]),self.u)

    def approve(self):
        delivery.review(dict(action='approve',ids=[1]),self.u)

    def test_upload_approval_and_manual_check(self):
        self.assertNotIn('offline',str(publishing.overview(self.u)))
        self.assertEqual(delivery.jobs(self.u)[0]['route'],'抖音直连')
        self.approve()
        with self.assertRaises(HTTPException):publishing.bind({'account':1},self.u)
        calls=[]
        def respond(transport,req):
            calls.append(req.url.path)
            self.assertEqual(req.headers['access-token'],'offline')
            self.assertEqual(req.url.params['open_id'],'open_id')
            key='item_id' if len(calls)==2 else 'video_id'
            return httpx.Response(200,json={'data':{'error_code':0,key:'abc'}})
        with patch.object(httpx.HTTPTransport,'handle_request',respond):
            delivery.tick()
            delivery.tick()
        self.assertEqual(calls,['/video/upload/','/video/create/'])
        self.assertEqual(delivery.jobs(self.u)[0]['status'],'accepted')
        publishing.check(dict(job=1,published=True,evidence='已核对'),self.u)
        self.assertEqual(delivery.jobs(self.u)[0]['status'],'completed')

    def test_expired_token_does_not_fallback(self):
        with patch.dict(os.environ,DOUYIN_TOKEN_MAIN='',DELIVERY_URL='https://example.invalid',FLOW_WEBHOOK_SECRET='x'*32):
            with self.assertRaises(HTTPException):self.approve()
        self.approve()
        with store.db(True) as c:c.execute('UPDATE publish_bindings SET expires=1')
        with patch.object(httpx.HTTPTransport,'handle_request',side_effect=AssertionError):
            delivery.tick()
        self.assertEqual(delivery.jobs(self.u)[0]['status'],'cancelled')

    def test_timeout_never_retries(self):
        self.approve()
        with patch.object(httpx.HTTPTransport,'handle_request',side_effect=httpx.ReadTimeout('timeout')) as call:
            delivery.tick()
            delivery.tick()
            self.assertEqual(call.call_count,1)
        self.assertEqual(delivery.jobs(self.u)[0]['status'],'uncertain')

    def test_asset_recovery(self):
        name='a'*32+'.jpg'
        path=store.ROOT/'assets'/name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b'asset')
        (path.parent/'extra.jpg').write_bytes(b'unreferenced')
        with store.db(True) as c:
            c.execute("INSERT INTO project_assets VALUES(1,1,?,'test','image',5,'{}',1)",(name,))
        archive=maintenance.backup(store.ROOT,self.root/'out')
        dest=self.root/'restore'
        dest.mkdir()
        report=maintenance.restore(archive,dest)
        self.assertEqual((report['assets'],report['videos']),(1,1))
        self.assertEqual((dest/'assets'/name).read_bytes(),b'asset')
        self.assertFalse((dest/'assets/extra.jpg').exists())
        path.write_bytes(b'changed')
        with self.assertRaises(maintenance.BackupError):maintenance.backup(store.ROOT,self.root/'out')
        with store.db(True) as c:c.execute("UPDATE project_assets SET filename='../other.jpg'")
        with self.assertRaises(maintenance.BackupError):maintenance.backup(store.ROOT,self.root/'out')
