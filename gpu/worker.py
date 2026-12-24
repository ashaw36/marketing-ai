"""Single-process, single-GPU FIFO. The queue never stores face or voice bytes in SQLite."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import logging
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import wave

from fastapi import HTTPException
from PIL import Image

if __package__:
    from . import install_models
else:
    import install_models

ROOT = Path('/var/lib/jianwei')
RUNNER = Path('/opt/jianwei/musetalk_runner.py')
IDENT = re.compile(r'[a-f0-9]{32}')
DAY = 86400
MAX_AUDIO = 12 * 1024**2
MAX_FACE = 48 * 1024**2
MAX_OUTPUT = 100 * 1024**2
QUEUE_LIMIT = 20


def now():
    return int(time.time())


def fail(status, message):
    raise HTTPException(status, message)


def available():
    """Probe outside the server process to avoid keeping CUDA memory allocated."""
    if not RUNNER.is_file():
        return False
    try:
        install_models.check_ready()
        cmd = [sys.executable,'-c','import torch,sys; sys.exit(0 if torch.cuda.is_available() else 1)']
        result = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=25)
        return result.returncode == 0
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired):
        return False


def _save(file, target, limit):
    size=0
    digest=hashlib.sha256()
    with target.open('xb') as out:
        while chunk:=file.read(1024**2):
            size+=len(chunk)
            if size>limit:
                fail(413,'上传素材超出大小限制。')
            digest.update(chunk)
            out.write(chunk)
        if not size:
            fail(400,'请上传非空素材。')
    return digest.hexdigest()


def _face(path):
    with path.open('rb') as f:
        signature=f.read(16)
    if signature[4:8]==b'ftyp':
        return 'face.mp4'
    try:
        with Image.open(path, formats=['JPEG']) as im:
            if im.width*im.height>16_000_000:
                fail(400,'请上传 1600 万像素以内的照片。')
            im.verify()
    except (OSError, ValueError, Image.DecompressionBombError):
        fail(400,'形象素材需要标准 JPEG 或 MP4。')
    return 'face.jpg'


def _audio(path):
    try:
        with wave.open(str(path),'rb') as audio:
            rate=audio.getframerate()
            count=audio.getnframes()
            if (audio.getnchannels()!=1 or audio.getsampwidth()!=2 or audio.getcomptype()!='NONE'
                    or not 8000<=rate<=48000 or not .25*rate<=count<=119*rate):
                fail(400,'需要 8–48 kHz 的单声道 16 位 PCM WAV，时长 0.25–119 秒。')
            while count:
                n=min(count,65536)
                if len(audio.readframes(n))!=n*2:
                    fail(400,'上传的音频不完整。')
                count-=n
    except (OSError, ValueError, wave.Error, EOFError):
        fail(400,'无法读取 WAV 音频。')


def _stop_process(proc):
    if proc.poll() is not None:
        return
    if os.name=='posix':
        try:
            os.killpg(proc.pid,signal.SIGKILL)
        except ProcessLookupError:
            pass
    else:
        proc.kill()
    proc.wait(timeout=10)


def render(folder, face, until, stop):
    timeout=max(30,min(3600,int(os.getenv('MUSETALK_TIMEOUT') or '1800')))
    cmd=[sys.executable,str(RUNNER),'--face',str(folder/face),
         '--audio',str(folder/'audio.wav'),'--output',str(folder/'output.mp4')]
    deadline=time.monotonic()+timeout
    # Do not pass the HTTP credential to the inference program or any of its children.
    env={k:v for k,v in os.environ.items() if k!='JW_GPU_KEY'}
    env.update(TMPDIR=str(folder),TEMP=str(folder),TMP=str(folder),HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1')
    proc=subprocess.Popen(cmd,env=env,cwd=RUNNER.parent,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL,start_new_session=os.name=='posix')
    try:
        while proc.poll() is None:
            if stop.wait(.5):
                raise RuntimeError('服务停止，本次计算已中止。')
            if now()>=until:
                raise RuntimeError('素材授权或保存期限已结束。')
            if time.monotonic()>=deadline:
                raise RuntimeError('口型计算超时，请缩短素材。')
        if proc.returncode!=0:
            raise RuntimeError('口型计算失败，请核对形象、音频、模型和显存。')
    finally:
        _stop_process(proc)


class Queue:
    def __init__(self, root=ROOT, probe=available, runner=render):
        self.root=Path(root).resolve()
        self.probe=probe
        self.runner=runner
        self.stopping=threading.Event()
        self.wake=threading.Event()
        self.ready_lock=threading.Lock()
        self.ready_until=0
        self.thread=None
        self.cleaner=None
        self.lock=None
        self.maintenance=threading.RLock()

    @contextmanager
    def db(self,write=False):
        conn=sqlite3.connect(self.root/'queue.sqlite3',timeout=10)
        conn.row_factory=sqlite3.Row
        try:
            with conn:
                conn.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
                yield conn
        finally:
            conn.close()

    def ready(self):
        with self.ready_lock:
            if time.monotonic()<self.ready_until:
                return True
            ok=self.probe()
            if ok:
                self.ready_until=time.monotonic()+45
            return ok

    def start(self, *, background=True):
        self.root.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.stopping.clear()
        self.thread=None
        self.cleaner=None
        self.lock=sqlite3.connect(self.root/'instance.lock',timeout=0,check_same_thread=False)
        try:
            self.lock.execute('BEGIN EXCLUSIVE')
        except sqlite3.OperationalError:
            self.lock.close()
            self.lock=None
            raise RuntimeError('此目录已有口型服务，请只运行一个 worker。') from None
        try:
            with self.db(True) as c:
                c.execute("""CREATE TABLE IF NOT EXISTS jobs(
                    id TEXT PRIMARY KEY, client_id TEXT NOT NULL UNIQUE, signature TEXT NOT NULL,
                    face TEXT NOT NULL, created INTEGER NOT NULL, expires INTEGER NOT NULL,
                    state TEXT NOT NULL, message TEXT NOT NULL)""")
                c.execute("CREATE INDEX IF NOT EXISTS jobs_pick ON jobs(state,created)")
                c.execute("""UPDATE jobs SET state='failed',message='服务中断，未自动重算，请确认后重新提交。'
                           WHERE state='rendering'""")
            self.clean(startup=True)
            if background:
                self.thread=threading.Thread(target=self.loop,daemon=True,name='musetalk-worker')
                self.thread.start()
                self.cleaner=threading.Thread(target=self.sweep,daemon=True,name='musetalk-cleaner')
                self.cleaner.start()
        except BaseException:
            self.close()
            raise

    def close(self):
        self.stopping.set()
        self.wake.set()
        if self.cleaner:
            self.cleaner.join(timeout=15)
        if self.thread:
            self.thread.join(timeout=35)
            if self.thread.is_alive():
                raise RuntimeError('GPU worker 未能及时停止。')
        if self.lock:
            self.lock.close()
            self.lock=None

    def _purge(self, job_id, preserve_output=False):
        if not IDENT.fullmatch(job_id):
            return
        path=self.root/job_id
        if not path.exists() or path.is_symlink():
            return
        if not preserve_output:
            shutil.rmtree(path)
            return
        for child in path.iterdir():
            if child.name=='output.mp4':
                continue
            if child.is_symlink() or not child.is_dir():
                child.unlink(missing_ok=True)
            else:
                shutil.rmtree(child)

    def clean(self, startup=False):
        with self.maintenance:
            instant=now()
            with self.db(True) as c:
                # Expired metadata retains a one-way client id but never a media fingerprint.
                c.execute("""UPDATE jobs SET state='failed',message='素材授权或保存期限已结束。',signature=''
                          WHERE expires<=? AND state!='rendering' AND signature!=''""",(instant,))
                c.execute("DELETE FROM jobs WHERE created<=? AND signature=''",(instant-7*DAY,))
                state={r['id']:r['state'] for r in c.execute("SELECT id,state FROM jobs WHERE signature!=''")}
            for path in self.root.iterdir():
                if not path.is_dir() or path.is_symlink():
                    continue
                if startup and path.name.startswith('.upload-'):
                    shutil.rmtree(path)
                elif IDENT.fullmatch(path.name):
                    current=state.get(path.name)
                    if current in (None,'failed'):
                        self._purge(path.name)
                    elif current=='done':
                        self._purge(path.name, True)

    def submit(self,client_id,expires,face,audio):
        if not isinstance(client_id,str) or not IDENT.fullmatch(client_id):
            fail(400,'client_id 需要 32 位小写十六进制字符。')
        if type(expires) is not int or not now()<expires<=4102444800:
            fail(410,'素材授权已到期或截止时间无效。')
        dedupe=hashlib.sha256(client_id.encode()).hexdigest()
        with tempfile.TemporaryDirectory(prefix='.upload-',dir=self.root) as tmp:
            folder=Path(tmp)
            face_sig=_save(face,folder/'face',MAX_FACE)
            face_name=_face(folder/'face')
            audio_sig=_save(audio,folder/'audio.wav',MAX_AUDIO)
            _audio(folder/'audio.wav')
            signature=hashlib.sha256(f'{face_sig}/{audio_sig}/{expires}'.encode()).hexdigest()
            with self.db() as c:
                prior=c.execute('SELECT * FROM jobs WHERE client_id=?',(dedupe,)).fetchone()
                if prior:
                    return self._existing(prior,signature)
            if not self.ready():
                fail(503,'CUDA 或口型模型尚未就绪。')
            job_id=secrets.token_hex(16)
            dest=self.root/job_id
            with self.maintenance:
                created=False
                try:
                    with self.db(True) as c:
                        prior=c.execute('SELECT * FROM jobs WHERE client_id=?',(dedupe,)).fetchone()
                        if prior:
                            return self._existing(prior,signature)
                        active=c.execute("SELECT count(*) FROM jobs WHERE state IN ('queued','rendering')").fetchone()[0]
                        if active>=QUEUE_LIMIT:
                            fail(429,'口型队列已满，请稍后再试。')
                        if expires<=now():
                            fail(410,'素材授权已到期。')
                        dest.mkdir(mode=0o700)
                        created=True
                        (folder/'face').replace(dest/face_name)
                        (folder/'audio.wav').replace(dest/'audio.wav')
                        instant=now()
                        c.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?,'queued','等待口型计算。')",
                                  (job_id,dedupe,signature,face_name,instant,min(instant+DAY,expires)))
                except BaseException:
                    if created:
                        self._purge(job_id)
                    raise
        self.wake.set()
        return job_id

    @staticmethod
    def _existing(row,signature):
        if row['expires']<=now():
            fail(410,'原任务已过期，请重新核对授权。')
        if row['signature']!=signature:
            fail(409,'相同请求编号不能更换素材或授权期限。')
        return row['id']

    def status(self,job_id,download=False):
        if not IDENT.fullmatch(job_id):
            fail(404,'未找到任务。')
        with self.db() as c:
            row=c.execute('SELECT * FROM jobs WHERE id=?',(job_id,)).fetchone()
        if not row:
            fail(404,'未找到任务。')
        if row['expires']<=now():
            fail(410,'授权或保存期限已结束，无法再访问该任务。')
        if download:
            if row['state']!='done':
                fail(409,'成片尚不可用。')
            path=self.root/job_id/'output.mp4'
            if path.is_symlink() or not path.is_file():
                fail(410,'成片已清理。')
            return path
        return dict(job_id=job_id,state=row['state'],message=row['message'])

    def step(self):
        with self.db(True) as c:
            row=c.execute("""SELECT * FROM jobs WHERE state='queued' AND expires>?
                           ORDER BY created,rowid LIMIT 1""",(now(),)).fetchone()
            if not row:
                return False
            job_id=row['id']
            c.execute("UPDATE jobs SET state='rendering',message='正在计算口型。' WHERE id=?",(job_id,))
        folder=self.root/job_id
        state,message='failed','本次口型计算未完成，请检查环境与素材。'
        try:
            if (not self.ready() or row['expires']<=now() or self.stopping.is_set()
                    or not (folder/row['face']).is_file() or not (folder/'audio.wav').is_file()):
                raise RuntimeError
            self.runner(folder,row['face'],row['expires'],self.stopping)
            path=folder/'output.mp4'
            if path.is_symlink() or not path.is_file() or not 12<=path.stat().st_size<=MAX_OUTPUT:
                raise RuntimeError
            with path.open('rb') as f:
                if f.read(12)[4:8]!=b'ftyp':
                    raise RuntimeError
            if row['expires']>now() and not self.stopping.is_set():
                state,message='done','已生成，请在授权有效期内下载并人工核验。'
        except Exception as exc:
            logging.error('Inference failed (%s)',type(exc).__name__)
        finally:
            with self.maintenance:
                with self.db(True) as c:
                    c.execute('UPDATE jobs SET state=?,message=? WHERE id=?',(state,message,job_id))
                self._purge(job_id,state=='done')
        return True

    def sweep(self):
        while not self.stopping.wait(15):
            try:
                self.clean()
            except Exception as exc:
                logging.error('GPU queue cleanup failed (%s)',type(exc).__name__)

    def loop(self):
        while not self.stopping.is_set():
            try:
                if self.step():
                    continue
            except Exception as exc:
                logging.error('GPU queue maintenance failed (%s)',type(exc).__name__)
            self.wake.wait(15)
            self.wake.clear()
