"""Isolated project, API and real FFmpeg tests using synthetic stills without audio."""
import io
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

import media_engine as engine
import projects
import store


class VideoProjects(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='项目测试')))
        self.enterContext(patch.object(store, 'ROOT', self.root))
        self.enterContext(patch.object(projects, 'throttle'))
        (self.root/'videos').mkdir()
        with store.db(True) as c:
            c.executescript(store.SCHEMA)
            projects.migrate(c)
            projects.migrate(c)
            c.execute("INSERT INTO users(name,password,role) VALUES ('one','','admin'),('two','','sales')")
        api = FastAPI()
        api.include_router(projects.router)
        self.user = dict(id=1, name='one', role='admin')
        api.dependency_overrides[projects.current] = lambda: self.user
        self.client = self.enterContext(TestClient(api, base_url='http://testserver/api/projects/'))

    def upload(self, data, name, status=200, ok=True):
        r = self.client.post('assets', files={'file': (name, data)}, data={'authorized': ok})
        self.assertEqual(r.status_code, status, r.text[:200])
        return r.json()

    def still(self, color='black'):
        raw = io.BytesIO()
        Image.new('RGB', (180, 320), color).save(raw, format='PNG')
        return self.upload(raw.getvalue(), '示例.png')['id']

    def post(self, body, endpoint='', status=200):
        r = self.client.post(endpoint, json=body)
        self.assertEqual(r.status_code, status, r.text[:250])
        return r.json()

    def project(self, title='店铺演示'):
        return dict(title=title, content=dict(scenes=[dict(asset=self.still(), seconds=1, caption='开场')]))

    def test_assets_validated_and_private(self):
        self.upload(b'not an image', 'x.png', 400)
        self.upload(b'not a video', 'x.mp4', 400)
        self.upload(b'x', 'x.txt', 400)
        self.upload(b'x', 'x.jpg', 400, ok=False)
        self.assertFalse(list((self.root/'assets').iterdir()))
        a = self.still()
        self.assertEqual(self.client.get(f'assets/{a}/file').status_code, 200)
        self.user['id'] = 2
        self.assertFalse(self.client.get('').json()['assets'])
        self.assertEqual(self.client.get(f'assets/{a}/file').status_code, 404)
        self.assertEqual(self.client.delete(f'assets/{a}').status_code, 404)
        self.post(dict(title='私密', content=dict(scenes=[dict(asset=a, seconds=5)])), status=404)

    def test_save_reopen_version_and_validation(self):
        p = self.project()
        for seconds in (0, -1, 181, 5.9):
            p['content']['scenes'][0]['seconds'] = seconds
            self.post(p, status=400)
        p['content']['scenes'][0]['seconds'] = 2
        p['content']['scenes'][0]['offset'] = 1
        self.post(p, status=400)
        p['content']['scenes'][0]['offset'] = 0
        saved = self.post(p)
        self.assertEqual(self.client.get('').json()['projects'][0], saved)
        self.assertEqual(self.post(saved)['version'], 2)
        self.post(saved, status=409)
        self.assertEqual(self.client.delete(f"{saved['id']}?version=1").status_code, 409)
        self.user['id'] = 2
        self.assertFalse(self.client.get('').json()['projects'])
        self.post({'projects': [saved]}, 'exports', 404)

    def test_atomic_batch_and_immutable_export(self):
        a, b = self.post(self.project()), self.post(self.project('另一条'))
        self.post({'projects': [a, dict(b, version=2)]}, 'exports', 409)
        self.assertEqual(self.client.get('exports').json(), [])
        ids = self.post({'projects': [a, b]}, 'exports')['videos']
        self.post({'projects': [a]}, 'exports', 409)
        self.post({}, f'exports/{ids[1]}/cancel')
        old = a['content']['scenes'][0]['asset']
        self.post(dict(a, content=b['content']))
        self.assertEqual(self.client.delete(f'assets/{old}').status_code, 409)
        with patch.object(engine, 'render_video', side_effect=ValueError('错误信息')) as render:
            self.assertTrue(projects.tick())
            self.assertFalse(projects.tick())
            self.assertEqual(render.call_args.kwargs['scenes'][0]['asset'], old)
        self.assertEqual(self.client.delete(f'assets/{old}').status_code, 200)
        history = self.client.get('exports').json()
        self.assertEqual([r['error'] for r in history], ['用户已取消排队', '错误信息'])

    def test_editable_benchmark(self):
        payload = dict(product='自烘咖啡', titles='咖啡豆怎么选\n冲泡教程\n这款豆子的价格', text='在家怎么冲？用秤复核。')
        self.post(payload, 'analyze', 400)
        data = self.post(dict(payload, authorized=True), 'analyze')
        self.assertIn('价格与选择 2 条', data['report'])
        self.assertIn('自烘咖啡', data['prompt'])
        self.assertNotIn('咖啡豆怎么选', data['prompt'])
        self.assertEqual(data['text'], payload['text'])

    def test_real_scene_timing_subtitles_cuts_and_trim(self):
        p = self.project()
        p['content']['scenes'].append(dict(asset=self.still('white'), seconds=2, caption='第二幕字幕'))
        p = self.post(p)
        i = self.post({'projects': [p]}, 'exports')['videos'][0]
        self.assertTrue(projects.tick())
        history = self.client.get('exports').json()[0]
        self.assertEqual(history['status'], 'done', history)
        path = self.root/'videos'/f'{i}.mp4'
        vid = self.upload(path.read_bytes(), '成片.mp4')
        self.assertAlmostEqual(vid['metadata']['duration'], 3, delta=.06)
        self.assertFalse(vid['metadata']['audio'])
        result = self.post(dict(asset=vid['id'], authorized=True, product='店铺', transcribe=True), 'analyze')
        self.assertIn('未检测到音轨', result['report'])
        self.assertTrue(any(abs(x-1) < .21 for x in result['cuts']), result)
        for t, expected in (('0.8', 0), ('1.2', 255)):
            raw = subprocess.check_output([engine._ffmpeg(), '-v', 'error', '-ss', t, '-i', str(path),
                '-frames:v', '1', '-f', 'rawvideo', '-pix_fmt', 'gray', '-'], creationflags=engine._NO_WINDOW)
            self.assertAlmostEqual(raw[640*720+360], expected, delta=5)
            subtitle = raw[990*720:1070*720]
            self.assertGreater(max(subtitle)-min(subtitle), 120)
        trimmed = dict(title='裁剪', content=dict(scenes=[dict(asset=vid['id'], seconds=1, offset=1)]))
        project = self.post(trimmed)
        self.post({'projects': [project]}, 'exports')
        self.assertTrue(projects.tick())
        self.assertEqual(self.client.get('exports').json()[0]['status'], 'done')
        trimmed['content']['scenes'][0]['offset'] = 4
        self.post(trimmed, status=400)
