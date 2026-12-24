"""Private OSS integration tested with the real SDK and a fully local HTTP transport."""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import presenter_oss as storage


FAKE = {'PRESENTER_STORAGE': 'private_oss', 'PRESENTER_OSS_BUCKET': 'example-demo',
        'PRESENTER_OSS_REGION': 'cn-beijing', 'PRESENTER_OSS_ACCESS_KEY_ID': 'example-key',
        'PRESENTER_OSS_ACCESS_KEY_SECRET': 'example-secret', 'PRESENTER_OSS_TTL': '900',
        'PRESENTER_OSS_SECURITY_TOKEN': ''}


class Config(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, FAKE))

    def test_explicit_selection_and_no_downgrade(self):
        with patch.object(storage, '_sdk', side_effect=AssertionError()) as sdk:
            for setting in ('trial', ''):
                os.environ['PRESENTER_STORAGE'] = setting
                self.assertFalse(storage.enabled())
                with self.assertRaises(ValueError):
                    storage.upload(Path('face.jpg'))
            os.environ['PRESENTER_STORAGE'] = 'privte_oss'
            with self.assertRaises(ValueError):
                storage.enabled()
            sdk.assert_not_called()

    def test_bad_settings_and_missing_sdk(self):
        for name, value in [('ACCESS_KEY_ID', ''), ('ACCESS_KEY_SECRET', ''), ('BUCKET', 'bad.example'),
                            ('BUCKET', 'private/bucket'), ('REGION', 'cn-beijing/path'), ('TTL', '3601'),
                            ('TTL', '59'), ('SECURITY_TOKEN', 'x\ny')]:
            with patch.dict(os.environ, {'PRESENTER_OSS_'+name: value}), self.assertRaises(ValueError):
                storage.validate()
        with patch.dict('sys.modules', {'alibabacloud_oss_v2': None}), self.assertRaises(RuntimeError):
            storage.validate()

    def test_excludes_unselected_and_expired_inputs(self):
        with tempfile.TemporaryDirectory() as d, patch.object(storage, '_sdk') as sdk:
            for name in ('logo.png', 'product.jpg', 'sample.wav', 'speech.wav', 'private.csv', 'random.mp4'):
                path = Path(d)/name
                path.write_bytes(b'not approved')
                with self.assertRaises(ValueError):
                    storage.upload(path)
            with self.assertRaises(ValueError):
                storage.upload(Path(d)/'face.jpg', expires=int(time.time())-1)
            sdk.assert_not_called()


@unittest.skipUnless(importlib.util.find_spec('alibabacloud_oss_v2'), 'Install the optional Alibaba OSS v2 SDK')
class SignedUpload(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, FAKE))
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.face = self.folder/'face.jpg'
        self.face.write_bytes(b'only the supplied file')
        self.requests = []
        self.acl = 'private'
        self.enterContext(patch('socket.socket.connect', side_effect=AssertionError('no network in this test')))
        self.http = self.enterContext(patch('requests.Session.send', side_effect=self.handle))

    def handle(self, prepared, **kw):
        from requests import Response
        self.assertTrue(kw.get('verify'))
        self.assertFalse(kw.get('allow_redirects'))
        self.assertTrue(prepared.url.startswith('https://example-demo.oss-cn-beijing.aliyuncs.com/'))
        response = Response()
        response.request = prepared
        response.status_code = 200
        response.url = prepared.url
        response._content_consumed = True
        if prepared.method == 'GET':
            self.assertIn('acl', prepared.url)
            response._content = ('<AccessControlPolicy><AccessControlList><Grant>'+self.acl+
                                 '</Grant></AccessControlList></AccessControlPolicy>').encode()
            self.requests.append(('GET', prepared.headers, b''))
        elif prepared.method == 'PUT':
            body = prepared.body
            self.requests.append(('PUT', prepared.headers, body if isinstance(body, bytes) else b''.join(body)))
            response._content = b''
            response.headers['ETag'] = '"mock"'
        else:
            raise AssertionError('unexpected request')
        return response

    def test_only_https_private_object_with_real_v4_presigner(self):
        storage.validate()
        self.http.assert_not_called()
        url = storage.upload(self.face, expires=int(time.time())+90)
        self.assertEqual([e[0] for e in self.requests], ['GET', 'PUT'])
        _, headers, data = self.requests[1]
        self.assertEqual(data, self.face.read_bytes())
        self.assertEqual(headers['x-oss-object-acl'], 'private')
        self.assertEqual(headers['x-oss-forbid-overwrite'], 'true')
        self.assertEqual(headers['x-oss-server-side-encryption'], 'AES256')
        self.assertEqual(headers['Content-Type'], 'image/jpeg')
        self.assertEqual(headers['Cache-Control'], 'private, no-store')
        parts = urlsplit(url)
        self.assertEqual(parts.scheme, 'https')
        self.assertEqual(parts.netloc, 'example-demo.oss-cn-beijing.aliyuncs.com')
        self.assertRegex(parts.path, r'^/jianwei/presenter/[0-9a-f]{48}\.jpg$')
        query = parse_qs(parts.query)
        self.assertEqual(query['x-oss-signature-version'], ['OSS4-HMAC-SHA256'])
        self.assertLessEqual(int(query['x-oss-expires'][0]), 90)
        self.assertNotIn(FAKE['PRESENTER_OSS_ACCESS_KEY_SECRET'], url)

    def test_public_acl_or_bad_upload_never_signed(self):
        self.acl = 'public-read'
        with self.assertRaises(RuntimeError):
            storage.upload(self.face)
        self.assertEqual([e[0] for e in self.requests], ['GET'])
        self.http.side_effect = RuntimeError('example-secret')
        with self.assertRaises(RuntimeError) as error:
            storage.upload(self.face)
        self.assertNotIn('example-secret', str(error.exception))

    def test_sts_random_keys_and_media_types(self):
        os.environ['PRESENTER_OSS_SECURITY_TOKEN'] = 'fake-sts-token'
        for name, content_type in [('drive.wav', 'audio/wav'), ('face.mp4', 'video/mp4')]:
            path = self.folder/name
            path.write_bytes(b'test bytes')
            first = urlsplit(storage.upload(path))
            second = urlsplit(storage.upload(path))
            self.assertNotEqual(first.path, second.path)
            self.assertEqual(self.requests[-1][1]['Content-Type'], content_type)
            self.assertEqual(parse_qs(first.query)['x-oss-security-token'], ['fake-sts-token'])

    def test_bad_presigned_urls_not_returned(self):
        for value in ('http://example.invalid/a', 'https://example-demo.oss-cn-beijing.aliyuncs.com/path'):
            with patch('alibabacloud_oss_v2.Client.presign') as presign:
                presign.return_value.url = value
                presign.return_value.method = 'GET'
                with self.assertRaises(RuntimeError):
                    storage.upload(self.face)
