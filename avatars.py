"""Authorized presenter profiles, external render receipts and on-device MP4 review."""
import json
import logging
import os
import re
import secrets
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Depends, Form, HTTPException, UploadFile

import projects
import store
from security import current
from store import admin, allrows, clean, db, fail, get, log, now, number, one

router = APIRouter(prefix='/api/avatars')
MAX_MP4 = 100 * 1024**2
MAX_FEN = 100_000_000
REMOTE_ID = re.compile(r'[a-zA-Z0-9_-]{1,128}')
PENDING = ('queued', 'submitting', 'rendering', 'fetching')


def migrate(c):
    c.execute("""CREATE TABLE IF NOT EXISTS avatar_profiles(
        id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
        face_id TEXT NOT NULL, voice_id TEXT NOT NULL,
        face_proof TEXT NOT NULL, voice_proof TEXT NOT NULL, expires INTEGER NOT NULL,
        creator INTEGER NOT NULL REFERENCES users(id), created INTEGER NOT NULL, revoked INTEGER NOT NULL DEFAULT 0)""")
    c.execute("""CREATE TABLE IF NOT EXISTS avatar_runs(
        id INTEGER PRIMARY KEY AUTOINCREMENT, client_id TEXT NOT NULL UNIQUE,
        profile INTEGER NOT NULL REFERENCES avatar_profiles(id), author INTEGER NOT NULL REFERENCES users(id),
        title TEXT NOT NULL, script TEXT NOT NULL, state TEXT NOT NULL, source TEXT NOT NULL,
        budget INTEGER NOT NULL, cost INTEGER, provider TEXT NOT NULL, remote_id TEXT,
        video INTEGER UNIQUE REFERENCES videos(id), has_audio INTEGER, duration REAL,
        reviewer INTEGER REFERENCES users(id), decision TEXT NOT NULL DEFAULT '',
        message TEXT NOT NULL DEFAULT '', attempts INTEGER NOT NULL DEFAULT 0, next_poll INTEGER NOT NULL DEFAULT 0,
        created INTEGER NOT NULL, updated INTEGER NOT NULL, UNIQUE(provider,remote_id))""")
    c.execute("CREATE INDEX IF NOT EXISTS avatar_queue ON avatar_runs(state,next_poll)")
    c.execute("""UPDATE avatar_runs SET state='review',message='服务中断，请与服务商核对任务和费用'
                 WHERE state IN ('submitting','fetching')""")


def _gateway():
    base = os.getenv('AVATAR_BASE_URL', '').strip().rstrip('/')
    key = os.getenv('AVATAR_API_KEY', '').strip()
    if not key or not base:
        return None
    try:
        url = urlsplit(base)
        if url.scheme != 'https' or not url.hostname or url.username or url.password or url.query or url.fragment:
            return None
        return base, key
    except ValueError:
        return None


def _authorized(profile):
    return not profile['revoked'] and profile['expires'] > now()


def _active(c, i):
    profile = get(c, 'avatar_profiles', i)
    if not _authorized(profile):
        fail('形象或音色授权已失效，请重新登记授权。', 409)
    return profile


def check_publish(c, video_id):
    """Only allow reviewed videos with current rights. Unrelated videos need no profile."""
    if not video_id:
        return
    row = one(c, 'SELECT state,profile FROM avatar_runs WHERE video=?', video_id)
    if row:
        if row['state'] != 'approved':
            fail('该数字人成片尚未通过人工口型核验。', 409)
        _active(c, row['profile'])


def _money(value):
    if type(value) is not int:
        fail('费用请用整数分填写。')
    return number(value, 0, MAX_FEN)


def _remote(value):
    if not isinstance(value, str) or not REMOTE_ID.fullmatch(value):
        fail('服务商标识只支持 1 至 128 位英文字母、数字、下划线或短横线。')
    return value


@router.get('')
def index(u=Depends(current)):
    with db() as c:
        full = u['role'] == 'admin'
        columns = '*' if full else 'id,name,expires,revoked'
        profiles = allrows(c, 'SELECT '+columns+" FROM avatar_profiles WHERE face_id NOT LIKE 'local-face-%' ORDER BY id DESC")
        for p in profiles:
            p['active'] = _authorized(p)
        condition = "r.source<>'presenter'" if full else "r.source<>'presenter' AND r.author=?"
        args = () if full else (u['id'],)
        runs = allrows(c, """SELECT r.*,p.name profile_name,users.name reviewer_name
            FROM avatar_runs r JOIN avatar_profiles p ON p.id=r.profile
            LEFT JOIN users ON users.id=r.reviewer WHERE """+condition+' ORDER BY r.id DESC LIMIT 100', *args)
        for row in runs:
            row.pop('provider')
        totals = one(c, """SELECT coalesce(sum(cost),0) total,count(*) FILTER (WHERE cost IS NULL) pending
                           FROM avatar_runs r WHERE """+condition, *args)
    return {'profiles': profiles, 'runs': runs, 'totals': totals, 'gateway': bool(_gateway()),
            'worker': os.getenv('FLOW_WORKER', '1') != '0'}


@router.post('/profiles')
def register(b: dict, u=Depends(current)):
    admin(u)
    if b.get('authorized') is not True:
        fail('请确认已取得形象、音色及其营销用途的授权。')
    fields = (clean(b.get('name'), 80, True), _remote(b.get('face_id')), _remote(b.get('voice_id')),
              clean(b.get('face_proof'), 500, True), clean(b.get('voice_proof'), 500, True),
              number(b.get('expires'), now()+1, 4102444800), u['id'], now())
    with db(True) as c:
        i = c.execute("""INSERT INTO avatar_profiles(name,face_id,voice_id,face_proof,voice_proof,expires,creator,created)
                       VALUES(?,?,?,?,?,?,?,?)""", fields).lastrowid
        log(c, u, '登记数字人形象与音色授权', i)
    return {'id': i}


@router.post('/profiles/{i}/revoke')
def revoke(i: int, u=Depends(current)):
    admin(u)
    with db(True) as c:
        get(c, 'avatar_profiles', i)
        c.execute("UPDATE avatar_profiles SET revoked=1 WHERE id=?", (i,))
        c.execute("""UPDATE avatar_runs SET state='review',updated=?,message='授权已撤销，请核对外部任务情况'
                   WHERE profile=? AND state IN ('queued','rendering','submitting','fetching')""", (now(), i))
        log(c, u, '撤销数字人授权', i)
    return {'ok': True}


def _insert(c, u, profile, title, script, source, budget, provider, key):
    _active(c, profile)
    return c.execute("""INSERT INTO avatar_runs(client_id,profile,author,title,script,state,source,budget,provider,created,updated)
                        VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                     (key, profile, u['id'], clean(title, 100, True), clean(script, 6000, True),
                      'queued' if source == 'gateway' else 'fetching', source, budget, provider, now(), now())).lastrowid


@router.post('/runs')
def queue(b: dict, u=Depends(current)):
    admin(u)
    gateway = _gateway()
    if not gateway:
        fail('请先配置授权渲染网关，或改用导入已有成片。', 409)
    if os.getenv('FLOW_WORKER', '1') == '0':
        fail('渠道工作线程已关闭，无法新建渲染任务。', 409)
    if b.get('confirmed') is not True:
        fail('请确认有权提交口播文稿及授权编号，并核对费用上限。')
    key = clean(b.get('client_id'), 64, True)
    if not re.fullmatch('[0-9a-f]{32}', key):
        fail('请求编号格式错误。')
    profile, budget = number(b.get('profile')), _money(b.get('budget'))
    with db(True) as c:
        prior = one(c, 'SELECT * FROM avatar_runs WHERE client_id=?', key)
        if prior:
            if (prior['author'], prior['profile'], prior['title'], prior['script'], prior['budget']) != (
                    u['id'], profile, clean(b.get('title'), 100), clean(b.get('script'), 6000), budget):
                fail('请求编号已使用，请重新核对任务。', 409)
            return {'id': prior['id'], 'duplicate': True}
        if one(c, "SELECT count(*) n FROM avatar_runs WHERE state IN ('queued','submitting','rendering','fetching')")['n'] >= 16:
            fail('待处理的口播任务过多，请稍后再试。', 429)
        i = _insert(c, u, profile, b.get('title'), b.get('script'), 'gateway', budget, gateway[0], key)
        log(c, u, '提交授权口播任务', i)
    return {'id': i}


def _write(path, chunks):
    started = time.monotonic()
    with path.open('xb') as out:
        for data in chunks:
            if out.tell()+len(data) > MAX_MP4:
                fail('成片不得大于 100 MB。', 413)
            if time.monotonic()-started > 180:
                fail('成片传输超时，请稍后人工导入。')
            out.write(data)
    with path.open('rb') as src:
        if src.read(12)[4:8] != b'ftyp':
            fail('请提供有效的 MP4 成片。')
    return projects._inspect(path)


def _store(c, i, path, cost, info):
    row = get(c, 'avatar_runs', i)
    if row['state'] != 'fetching':
        fail('任务已停止，无法写入成片。', 409)
    _active(c, row['profile'])
    video = c.execute("INSERT INTO videos(title,script,status,author,created) VALUES(?,?,'done',?,?)",
                      (row['title'], row['script'], row['author'], now())).lastrowid
    c.execute("""UPDATE avatar_runs SET state='verify',video=?,has_audio=?,duration=?,cost=?,message='',updated=?
                 WHERE id=?""", (video, int(info['audio']), info.get('duration'), cost, now(), i))
    log(c, '数字人口播', '已回库，待人工核验', video)
    path.replace(store.ROOT/'videos'/f'{video}.mp4')
    return {'id': i, 'video': video}


@router.post('/import')
def import_mp4(file: UploadFile, profile: int = Form(...), title: str = Form(...), script: str = Form(...),
               cost: int = Form(...), authorized: bool = Form(False), u=Depends(current)):
    if not authorized:
        fail('请确认该文件及口播文稿已获授权。')
    with db() as c:
        _active(c, profile)
    cost = _money(cost)
    if not projects.ANALYSIS_SLOTS.acquire(False):
        fail('其他素材正在处理中，请稍后再试。', 429)
    try:
        with tempfile.TemporaryDirectory(dir=store.ROOT, prefix='avatar-') as folder:
            path = Path(folder)/'in.mp4'
            info = _write(path, iter(lambda: file.file.read(1024**2), b''))
            with db(True) as c:
                i = _insert(c, u, profile, title, script, 'import', cost, '', secrets.token_hex(16))
                log(c, u, '导入授权口播成片', i)
                return _store(c, i, path, cost, info)
    finally:
        projects.ANALYSIS_SLOTS.release()


@router.post('/runs/{i}/verify')
def verify(i: int, b: dict, u=Depends(current)):
    admin(u)
    result = b.get('approve')
    if type(result) is not bool:
        fail('请明确核验结论。')
    memo = clean(b.get('memo'), 500, True)
    with db(True) as c:
        row = get(c, 'avatar_runs', i)
        if row['state'] != 'verify':
            fail('本任务无需核验或其他管理员已完成核验。', 409)
        if result:
            _active(c, row['profile'])
            if not row['has_audio'] or not (store.ROOT/'videos'/f"{row['video']}.mp4").is_file():
                fail('缺少可核验的音轨或成片。')
        c.execute('UPDATE avatar_runs SET state=?,reviewer=?,decision=?,updated=? WHERE id=?',
                  ('approved' if result else 'rejected', u['id'], memo, now(), i))
        log(c, u, '口型与文稿核验通过' if result else '口播核验未通过', i)
    return {'ok': True}


@router.post('/runs/{i}/reconcile')
def reconcile(i: int, b: dict, u=Depends(current)):
    """Explicit accounting closure after an uncertain request, never resubmit automatically."""
    admin(u)
    cost, memo = _money(b.get('cost')), clean(b.get('memo'), 500, True)
    with db(True) as c:
        row = get(c, 'avatar_runs', i)
        if row['state'] not in ('review', 'failed'):
            fail('该任务不需要人工核账。', 409)
        c.execute("""UPDATE avatar_runs SET state='closed',cost=?,decision=?,reviewer=?,updated=?
                     WHERE id=?""", (cost, memo, u['id'], now(), i))
        log(c, u, '人工核对口播费用', i)
    return {'ok': True}


def _receipt(client, method, endpoint, **kwargs):
    with client.stream(method, endpoint, **kwargs) as result:
        result.raise_for_status()
        data = bytearray()
        for piece in result.iter_bytes(65536):
            data.extend(piece)
            if len(data) > 65536:
                fail('网关回执过大。')
        obj = json.loads(data)
        if not isinstance(obj, dict):
            fail('无效的网关回执。')
        return obj


def _review(i, message):
    with db(True) as c:
        c.execute("""UPDATE avatar_runs SET state='review',message=?,updated=?
                     WHERE id=? AND state IN ('queued','submitting','rendering','fetching')""",
                  (message, now(), i))


def tick():
    with db(True) as c:
        row = one(c, """SELECT * FROM avatar_runs WHERE state IN ('queued','rendering') AND next_poll<=?
                        ORDER BY next_poll,id LIMIT 1""", now())
        if not row:
            return False
        i = row['id']
        gateway = _gateway()
        profile = get(c, 'avatar_profiles', row['profile'])
        if not gateway or gateway[0] != row['provider'] or not _authorized(profile) or not get(c, 'users', row['author'])['active']:
            c.execute("UPDATE avatar_runs SET state='review',message='授权或网关配置已变化，已暂停',updated=? WHERE id=?", (now(), i))
            return True
        submitting = row['state'] == 'queued'
        c.execute("UPDATE avatar_runs SET state=?,next_poll=?,updated=? WHERE id=?",
                  ('submitting' if submitting else 'rendering', now()+120, now(), i))
    base, token = gateway
    try:
        with httpx.Client(timeout=httpx.Timeout(30, connect=8), trust_env=False, follow_redirects=False,
                          headers={'Authorization': 'Bearer '+token, 'Accept-Encoding':'identity'}) as client:
            if submitting:
                payload = {'client_id': row['client_id'], 'face_id': profile['face_id'], 'voice_id': profile['voice_id'],
                           'script': row['script'], 'budget_fen': row['budget']}
                response = _receipt(client, 'POST', base+'/renders', json=payload,
                                    headers={'Idempotency-Key': row['client_id']})
                ref = _remote(response.get('job_id'))
                with db(True) as c:
                    c.execute("""UPDATE avatar_runs SET state='rendering',remote_id=?,next_poll=?,updated=?
                                 WHERE id=? AND state='submitting'""", (ref, now()+15, now(), i))
                return True
            ref = _remote(row['remote_id'])
            endpoint = base+'/renders/'+ref
            response = _receipt(client, 'GET', endpoint)
            if response.get('job_id') != ref:
                fail('任务编号不匹配。')
            state = response.get('state')
            if state in ('queued', 'rendering'):
                if now()-row['created'] > 86400:
                    _review(i, '服务商超过 24 小时未返回成片，需核对进度和费用。')
                else:
                    with db(True) as c:
                        c.execute("UPDATE avatar_runs SET next_poll=?,attempts=0,updated=? WHERE id=? AND state='rendering'",
                                  (now()+30, now(), i))
                return True
            if state not in ('failed', 'done'):
                fail('网关状态不明确。')
            cost = _money(response.get('cost_fen'))
            if cost > row['budget']:
                state, message = 'review', '服务商回执费用超出上限，需人工核对。'
            elif state == 'failed':
                message = '服务商返回失败，请核对任务与费用。'
            else:
                state, message = 'fetching', ''
            with db(True) as c:
                _active(c, row['profile'])
                claimed = c.execute("""UPDATE avatar_runs SET state=?,cost=?,message=?,updated=?
                                    WHERE id=? AND state='rendering'""", (state, cost, message, now(), i))
                if not claimed.rowcount or state != 'fetching':
                    return True
            with tempfile.TemporaryDirectory(dir=store.ROOT, prefix='avatar-') as folder:
                path = Path(folder)/'out.mp4'
                with client.stream('GET', endpoint+'/file') as result:
                    result.raise_for_status()
                    info = _write(path, result.iter_bytes(1024**2))
                with db(True) as c:
                    _store(c, i, path, cost, info)
    except (httpx.HTTPError, OSError, ValueError, HTTPException, RuntimeError):
        if not submitting and row['attempts'] < 3:
            with db(True) as c:
                if c.execute("""UPDATE avatar_runs SET next_poll=?,attempts=attempts+1,updated=?
                                WHERE id=? AND state='rendering'""", (now()+60, now(), i)).rowcount:
                    return True
        _review(i, '未收到可确认的回执或成片，请凭请求编号核对。系统不会自动重复下单。')
    except Exception:
        _review(i, '本地任务处理异常，请核对网关记录。')
        logging.error('Avatar processing error for run %s', i)
    return True


def worker(stop):
    while not stop.wait(2):
        try:
            tick()
        except Exception:
            logging.error('Could not process avatar queue.')
