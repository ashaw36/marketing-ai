"""Protocol and queue tests: substitute runner, no GPU, real footage or generated sound."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import io
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import MagicMock,patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

from gpu import server,worker


class GPUQueue(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory(prefix='gpu-test-')))
        self.clock=1800000000
        self.enterContext(patch.object(worker,'now',side_effect=lambda:self.clock))
        self.key='test_'+'X'*32
        self.enterContext(patch.dict(os.environ,JW_GPU_KEY=self.key))
        self.enterContext(patch.object(worker,'_audio'))
        self.face=b'\x00\x00\x00\x20ftypisom-face-fixture'
        self.audio=b'non-audio-fixture'
        self.out=b'\x00\x00\x00\x20ftypisom-result-fixture'
        self.calls=[]
        self.client_id='a'*32
        self.expires=self.clock+worker.DAY*2
        self.bearer={'Authorization':'Bearer '+self.key}

    def fake(self,folder,face,until,stop):
        self.assertEqual(folder.parent,self.root)
        self.assertEqual((folder/face).read_bytes(),self.face)
        self.assertEqual((folder/'audio.wav').read_bytes(),self.audio)
        self.calls.append(folder.name)
        (folder/'output.mp4').write_bytes(self.out)
        (folder/'private-temp').write_bytes(b'fixture')

    def queue(self,probe=lambda:True,runner=None):
        return worker.Queue(self.root,probe,runner or self.fake)

    def call(self,client,expires=None,key=None):
        return client.post('/renders',headers=self.bearer if key is None else key,
            files={'face':('ignored.mp4',self.face),'audio':('ignored.wav',self.audio)},
            data={'client_id':self.client_id,'expires':str(expires or self.expires)})

    def submit(self,q):
        return q.submit(self.client_id,self.expires,io.BytesIO(self.face),io.BytesIO(self.audio))

    def test_http_auth_upload_poll_download_and_expiry(self):
        q=self.queue()
        with TestClient(server.create_app(q,background=False)) as client:
            self.assertEqual(client.get('/health').status_code,401)
            self.assertEqual(client.get('/health',headers=self.bearer).json(),{'ready':True})
            self.assertEqual(self.call(client,key={}).status_code,401)
            self.assertEqual(self.call(client,self.clock).status_code,410)
            job=self.call(client).json()['job_id']
            path=f'/renders/{job}'
            self.assertEqual(self.call(client).json(),dict(job_id=job))
            self.assertEqual(client.get(path,headers=self.bearer).json()['state'],'queued')
            self.assertEqual(client.get(path+'/file',headers=self.bearer).status_code,409)
            self.assertTrue(q.step())
            self.assertFalse(q.step())
            self.assertEqual(self.calls,[job])
            self.assertEqual([f.name for f in (self.root/job).iterdir()],['output.mp4'])
            self.assertEqual(client.get(path+'/file').status_code,401)
            self.assertEqual(client.get(path+'/file',headers=self.bearer).content,self.out)
            self.assertEqual(client.get(path,headers=self.bearer).json()['state'],'done')
            self.assertEqual(self.call(client).json(),dict(job_id=job))
            self.assertEqual(self.call(client,self.expires+1).status_code,409)
            self.clock+=worker.DAY
            self.assertEqual(client.get(path+'/file',headers=self.bearer).status_code,410)
            q.clean()
            self.assertFalse((self.root/job).exists())
            self.assertEqual(self.call(client).status_code,410)
            self.assertFalse(list(self.root.glob('.upload-*')))

    def test_config_and_unready(self):
        with patch.dict(os.environ,JW_GPU_KEY='too-short'):
            with self.assertRaises(RuntimeError),TestClient(server.create_app(self.queue())):
                pass
        with TestClient(server.create_app(self.queue(lambda:False),background=False)) as client:
            self.assertEqual(client.get('/health',headers=self.bearer).json(),{'ready':False})
            self.assertEqual(self.call(client).status_code,503)
            self.client_id='malformed'
            self.assertEqual(self.call(client).status_code,400)
            self.assertFalse(list(self.root.glob('.upload-*')))

    def test_simultaneous_duplicate_requests(self):
        q=self.queue()
        q.start(background=False)
        self.addCleanup(q.close)
        with ThreadPoolExecutor(max_workers=4) as pool:
            ids=list(pool.map(lambda _:self.submit(q),range(8)))
        self.assertEqual(len(set(ids)),1)
        self.assertTrue(q.step())
        self.assertFalse(q.step())
        self.assertEqual(self.calls,[ids[0]])
        self.assertFalse(list(self.root.glob('.upload-*')))

    def test_restart_never_retries_in_progress(self):
        q=self.queue()
        q.start(background=False)
        try:
            with self.assertRaises(RuntimeError):
                self.queue().start(background=False)
            old=self.submit(q)
            with q.db(True) as c:
                c.execute("UPDATE jobs SET state='rendering'")
            self.client_id='b'*32
            pending=self.submit(q)
            (self.root/'.upload-crashed').mkdir()
        finally:
            q.close()
        next_q=self.queue()
        next_q.start(background=False)
        self.addCleanup(next_q.close)
        self.assertEqual(next_q.status(old)['state'],'failed')
        self.assertFalse((self.root/old).exists())
        self.assertFalse((self.root/'.upload-crashed').exists())
        self.assertTrue(next_q.step())
        self.assertEqual(self.calls,[pending])
        self.client_id='a'*32
        self.assertEqual(self.submit(next_q),old)
        self.assertFalse(next_q.step())

    def test_failure_and_expired_job_cleanup(self):
        def bad(folder,*args):
            (folder/'output.mp4').write_bytes(self.out)
            raise RuntimeError('private-detail')
        q=self.queue(runner=bad)
        q.start(background=False)
        self.addCleanup(q.close)
        i=self.submit(q)
        with self.assertLogs(level='ERROR'):
            self.assertTrue(q.step())
        self.assertEqual(q.status(i)['state'],'failed')
        self.assertNotIn('private-detail',str(q.status(i)))
        self.assertFalse((self.root/i).exists())
        self.client_id='c'*32
        self.expires=self.clock+30
        expired=self.submit(q)
        self.clock+=31
        self.assertFalse(q.step())
        q.clean()
        self.assertFalse((self.root/expired).exists())
        with self.assertRaises(HTTPException) as raised:
            q.status(expired,download=True)
        self.assertEqual(raised.exception.status_code,410)

    def test_gpu_probe_and_subprocess_contract(self):
        with patch.object(worker,'RUNNER',self.root/'musetalk_runner.py'), \
             patch.object(worker.install_models,'check_ready') as ready, \
             patch.object(worker.subprocess,'run') as cmd:
            worker.RUNNER.touch()
            ready.side_effect=RuntimeError
            self.assertFalse(worker.available())
            cmd.assert_not_called()
            ready.side_effect=None
            cmd.return_value.returncode=0
            self.assertTrue(worker.available())
        proc=MagicMock(returncode=0)
        proc.poll.return_value=0
        with patch.object(worker.subprocess,'Popen',return_value=proc) as run:
            worker.render(self.root,'face.mp4',self.expires,MagicMock())
            args=run.call_args.args[0]
            self.assertEqual(args[2:],['--face',str(self.root/'face.mp4'),'--audio',str(self.root/'audio.wav'),
                                       '--output',str(self.root/'output.mp4')])
            self.assertNotIn('JW_GPU_KEY',run.call_args.kwargs['env'])

    def test_background_runner_transitions(self):
        started=threading.Event()
        release=threading.Event()
        def pause(folder,*args):
            started.set()
            if not release.wait(3):
                raise RuntimeError
            self.fake(folder,*args)
        q=self.queue(runner=pause)
        with TestClient(server.create_app(q)) as client:
            job=self.call(client).json()['job_id']
            self.assertTrue(started.wait(3))
            try:
                self.assertEqual(client.get('/renders/'+job,headers=self.bearer).json()['state'],'rendering')
                self.assertEqual(self.call(client).json()['job_id'],job)
            finally:
                release.set()
            for _ in range(100):
                if q.status(job)['state']=='done':
                    break
                q.stopping.wait(.03)
            self.assertEqual(q.status(job)['state'],'done')
        self.assertFalse(q.thread.is_alive())
        self.assertFalse(q.cleaner.is_alive())
        self.assertEqual(self.calls,[job])
