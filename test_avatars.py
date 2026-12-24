"""Local presenter checks using a repository sample and MockTransport only."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

import avatars
import delivery
import store


class Avatars(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='见微口播')))
        self.enterContext(patch.object(store, 'ROOT', self.root))
        self.enterContext(patch.dict(os.environ, {'AVATAR_BASE_URL': 'https://avatar.invalid/v1',
                                                 'AVATAR_API_KEY': 'demo', 'FLOW_WORKER': '1'}))
        (self.root/'videos').mkdir()
        with store.db(True) as c:
            c.executescript(store.SCHEMA)
            avatars.migrate(c)
            c.execute("INSERT INTO users(name,password,role) VALUES ('one','','admin'),('two','','sales')")
        api = FastAPI()
        api.include_router(avatars.router)
        self.user = dict(id=1, name='one', role='admin')
        api.dependency_overrides[avatars.current] = lambda: self.user
        self.client = self.enterContext(TestClient(api, base_url='http://testserver/api/avatars/'))
        self.profile = dict(name='样例主播', face_id='face_1', voice_id='voice_1', expires=store.now()+5000,
                            face_proof='形象凭证', voice_proof='音色凭证', authorized=True)
        self.post('profiles', self.profile)
        self.run_body = dict(client_id='a'*32, profile=1, title='试饮样片', script='示例口播', budget=500, confirmed=True)
        self.file = (Path(__file__).parent/'示例'/'咖啡店试饮.mp4').read_bytes()

    def post(self, endpoint, data, status=200):
        r = self.client.post(endpoint, json=data)
        self.assertEqual(r.status_code, status, r.text[:240])
        return r.json()

    def upload(self, data, status=200):
        result = self.client.post('import', files={'file': ('sample.mp4', data)},
                                  data=dict(profile=1, title='样例', script='口播', authorized=True, cost=88))
        self.assertEqual(result.status_code, status, result.text[:240])
        return result.json()

    def mock_gateway(self, handler):
        client = httpx.Client
        self.enterContext(patch.object(httpx, 'Client', side_effect=lambda **kwargs:
                                      client(transport=httpx.MockTransport(handler), **kwargs)))

    def test_user_permissions_and_expiry(self):
        self.post('profiles', dict(self.profile, expires=store.now()-1), 400)
        self.post('profiles', dict(self.profile, authorized=False), 400)
        self.post('profiles', dict(self.profile, face_proof=''), 400)
        self.post('profiles', dict(self.profile, voice_proof=''), 400)
        self.user.update(id=2, role='sales')
        self.post('profiles', self.profile, 403)
        self.post('runs', self.run_body, 403)
        self.assertNotIn('voice_proof', self.client.get('').text)
        self.post('profiles/1/revoke', {}, 403)
        self.post('runs/1/verify', dict(approve=True, memo='已审核'), 403)
        self.user.update(id=1, role='admin')
        self.post('profiles/1/revoke', {})
        self.post('runs', self.run_body, 409)
        self.upload(self.file, 409)

    def test_import_check_publish_and_revoke(self):
        self.upload(b'x', 400)
        output = self.upload(self.file)
        self.assertEqual((self.root/'videos'/'1.mp4').read_bytes(), self.file)
        self.assertEqual(self.client.get('').json()['totals']['total'], 88)
        with store.db() as c:
            with self.assertRaises(HTTPException):
                avatars.check_publish(c, output['video'])
        verdict = dict(approve=True, memo='已对照样片确认口播')
        self.post('runs/1/verify', verdict)
        self.post('runs/1/verify', verdict, 409)
        with store.db() as c:
            avatars.check_publish(c, output['video'])
            avatars.check_publish(c, 99)
        self.post('profiles/1/revoke', {})
        with store.db() as c:
            with self.assertRaises(HTTPException):
                avatars.check_publish(c, output['video'])

    def test_publication_rechecks_rights_after_submission(self):
        output = self.upload(self.file)
        with store.db(True) as c:
            c.execute("INSERT INTO accounts(channel,name,remote_id) VALUES('视频号','测试','local')")
        job = dict(kind='publish', title='业务演示', body='样片', accounts=[1], video_id=output['video'])
        with self.assertRaises(HTTPException) as denied:
            delivery.create_jobs(job, self.user)
        self.assertEqual(denied.exception.status_code, 409)
        self.post('runs/1/verify', dict(approve=True, memo='核对样片'))
        [task] = delivery.create_jobs(job, self.user)['ids']
        self.post('profiles/1/revoke', {})
        with self.assertRaises(HTTPException) as denied:
            delivery.review(dict(action='manual', ids=[task]), self.user)
        self.assertEqual(denied.exception.status_code, 409)
        with store.db() as c:
            self.assertEqual(store.get(c, 'jobs', task)['status'], 'pending')

    def test_remote_acknowledgement_poll_file_and_rejection(self):
        requests = []

        def handle(req):
            requests.append(req)
            if req.method == 'POST':
                return httpx.Response(201, json=dict(job_id='abc'))
            if req.url.path.endswith('/file'):
                return httpx.Response(200, content=self.file)
            return httpx.Response(200, json=dict(job_id='abc', state='done', cost_fen=20))

        self.mock_gateway(handle)
        self.post('runs', self.run_body)
        self.assertTrue(self.post('runs', self.run_body)['duplicate'])
        self.post('runs', dict(self.run_body, title='不同内容'), 409)
        avatars.tick()
        with store.db(True) as c:
            c.execute('UPDATE avatar_runs SET next_poll=0')
        avatars.tick()
        self.assertEqual([str(r.url.path) for r in requests], ['/v1/renders', '/v1/renders/abc', '/v1/renders/abc/file'])
        self.assertEqual(requests[0].headers['Idempotency-Key'], 'a'*32)
        self.assertNotIn('voice_proof', json.loads(requests[0].content))
        data = self.client.get('').json()
        self.assertEqual((data['runs'][0]['state'], data['totals']['total']), ('verify', 20))
        self.post('runs/1/verify', dict(approve=False, memo='未通过'))
        with store.db() as c:
            with self.assertRaises(HTTPException):
                avatars.check_publish(c, 1)

    def test_unknown_result_no_resubmit_and_reconcile(self):
        def offline(req):
            raise httpx.ConnectError('unavailable')
        self.mock_gateway(offline)
        self.post('runs', self.run_body)
        self.assertTrue(avatars.tick())
        self.assertFalse(avatars.tick())
        self.assertEqual(self.client.get('').json()['runs'][0]['state'], 'review')
        self.post('runs/1/reconcile', dict(cost=26, memo='按回执核账'))
        self.assertEqual(self.client.get('').json()['totals']['total'], 26)

    def test_limits_and_interrupted_submission(self):
        self.post('runs', dict(self.run_body, confirmed=False), 400)
        self.post('runs', dict(self.run_body, budget=-1), 400)
        with patch.dict(os.environ, {'AVATAR_BASE_URL': 'http://avatar.invalid'}):
            self.post('runs', self.run_body, 409)
        self.post('runs', self.run_body)
        with store.db(True) as c:
            c.execute("UPDATE avatar_runs SET state='submitting'")
            avatars.migrate(c)
        self.assertFalse(avatars.tick())
        self.assertEqual(self.client.get('').json()['runs'][0]['state'], 'review')

    def test_over_budget_receipt_does_not_download(self):
        def handle(req):
            if req.method == 'POST':
                return httpx.Response(200, json=dict(job_id='abc'))
            return httpx.Response(200, json=dict(job_id='abc', state='done', cost_fen=501))
        self.mock_gateway(handle)
        self.post('runs', self.run_body)
        avatars.tick()
        with store.db(True) as c:
            c.execute('UPDATE avatar_runs SET next_poll=0')
        avatars.tick()
        data = self.client.get('').json()
        self.assertEqual(data['runs'][0]['state'], 'review')
        self.assertEqual(data['totals']['total'], 501)
        self.assertIsNone(data['runs'][0]['video'])
