"""Durable, private queue for marketing copy only. One inference process per job."""
import json
import logging
import os
import subprocess
import sys
import threading
import time
from fastapi import APIRouter, Depends
import intelligence
import documents
import local_model
from security import current, throttle
from store import BASE, allrows, choice, clean, db, fail, log, now, number, one

router = APIRouter(prefix='/api/generations')
KINDS = ('content','benchmark','geo','campaign')
ACTIVE = "('waiting','running')"
wake = threading.Event()


def migrate(c):
    c.execute("""CREATE TABLE IF NOT EXISTS generations(
        id INTEGER PRIMARY KEY AUTOINCREMENT, author INTEGER NOT NULL REFERENCES users(id),
        kind TEXT NOT NULL, prompt TEXT NOT NULL, opts TEXT NOT NULL,
        status TEXT NOT NULL, result TEXT, error TEXT, created INTEGER NOT NULL,
        updated INTEGER NOT NULL, destination TEXT NOT NULL)""")
    c.execute("CREATE INDEX IF NOT EXISTS gen_author ON generations(author,id)")
    c.execute("CREATE INDEX IF NOT EXISTS gen_queue ON generations(status,id)")
    c.execute("UPDATE generations SET status='failed',error='生成中断，请核对后重试' WHERE status='running'")


def destination():
    config = intelligence._config()
    if not config:
        return 'rules'
    endpoint, model, _ = config
    if model == 'Qwen3-4B' and endpoint.startswith('http://127.0.0.1:'):
        return 'local:'+model
    return endpoint+' '+model


def _model_options(raw):
    # Route metadata belongs to the editor, never to the model or keyword checks.
    options = json.loads(raw)
    options.pop('editor', None)
    return options


def insert(c, u, kind, prompt, opts):
    if documents.blocked(c,prompt,*_model_options(opts).values()):fail(documents.RESTRICTED)
    count = one(c, f"SELECT count(*) n,sum(author=?) mine FROM generations WHERE status IN {ACTIVE}",u['id'])
    if count['n']>=32 or (count['mine'] or 0)>=6:
        fail('生成队列已满，请稍后再试。',429)
    i = c.execute("""INSERT INTO generations(author,kind,prompt,opts,status,created,updated,destination)
                     VALUES(?,?,?,?,'waiting',?,?,?)""",
                   (u['id'],kind,prompt,opts,now(),now(),destination())).lastrowid
    log(c,u,'提交内容生成',i)
    wake.set()
    return {'id':i}


@router.post('')
def submit(b:dict,u=Depends(current)):
    throttle(('gen',u['id']),40,60)
    kind = choice(b.get('kind'),KINDS)
    prompt = clean(b.get('prompt'),10000,True)
    options = b.get('options',{})
    if not isinstance(options,dict):
        fail('请检查生成选项。')
    opts = {k:clean(options.get(k),120) for k in ('platform','tone')}
    if kind=='content' and options.get('editor')=='writing':
        opts['editor']='writing'
    with db(True) as c:
        return insert(c,u,kind,prompt,json.dumps(opts,ensure_ascii=False))


def mine(c,u,i):
    row = one(c,"SELECT * FROM generations WHERE id=? AND author=?",number(i),u['id'])
    if not row:
        fail('找不到这条生成任务。',404)
    return row


@router.get('')
def listing(u=Depends(current)):
    with db() as c:
        return allrows(c,"""SELECT id,kind,substr(prompt,1,70) summary,status,created,updated,error
                        FROM generations WHERE author=? ORDER BY id DESC LIMIT 100""",u['id'])


@router.get('/{i}')
def detail(i:int,u=Depends(current)):
    with db() as c:
        row = mine(c,u,i)
        row.pop('destination')
        row['options'] = json.loads(row.pop('opts'))
        row['result'] = json.loads(row['result']) if row['result'] else None
        if row['status']=='waiting':
            row['ahead'] = one(c,f"SELECT count(*) n FROM generations WHERE status IN {ACTIVE} AND id<?",i)['n']
        return row


@router.post('/{i}/{action}')
def change(i:int,action:str,u=Depends(current)):
    throttle(('gen-action',u['id']),60,60)
    with db(True) as c:
        row = mine(c,u,i)
        if action=='cancel' and row['status'] in ('waiting','running'):
            c.execute("UPDATE generations SET status='cancelled',updated=? WHERE id=?",(now(),i))
        elif action=='retry' and row['status'] in ('failed','cancelled'):
            if row['destination'] != destination():
                fail('模型服务已变化，请检查内容后在创作页重新提交。',409)
            return insert(c,u,row['kind'],row['prompt'],row['opts'])
        elif action=='delete' and row['status'] not in ('waiting','running'):
            c.execute("DELETE FROM generations WHERE id=?",(i,))
        else:
            fail('任务状态已变化，请刷新查看。',409)
        log(c,u,'内容任务 '+action,i)
    return {'ok':True}


def active(i):
    with db() as c:
        return bool(one(c,"""SELECT g.id FROM generations g JOIN users u ON u.id=g.author
                             WHERE g.id=? AND g.status='running' AND u.active=1""",i))


def run_task(row,stop):
    i = row['id']
    if row['destination'] != destination():
        raise RuntimeError('模型服务已变化，未发送请求，请重新提交。')
    if not active(i):
        raise RuntimeError('任务已取消或成员已停用。')
    with db() as c:
        opts = _model_options(row['opts'])
        if documents.blocked(c,row['prompt'],*opts.values()):raise RuntimeError(documents.RESTRICTED)
        row['documents'] = documents.for_usage(c,None,row['kind'])
    args = (row['kind'],row['prompt'],row['documents'],opts)
    if row['destination']=='rules':
        return json.dumps(intelligence.generate(*args),ensure_ascii=False)
    data = json.dumps(args,ensure_ascii=False).encode()
    # Use a separate, cancellable client so abort closes a running HTTP request,
    # including when local llama.cpp has not produced its first token.
    keys = ('PATH','SYSTEMROOT','TEMP','TMP','WINDIR','USERPROFILE','COMSPEC',
            'LOCALAPPDATA','APPDATA','AI_BASE_URL','AI_MODEL','AI_API_KEY')
    env = {key:os.environ[key] for key in keys if key in os.environ}
    proc = subprocess.Popen([sys.executable,'-B','-X','utf8','writer_process.py'],cwd=BASE,
            env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    try:
        local_model._bind_lifetime(proc)
        start = time.monotonic()
        while True:
            try:
                result,_ = proc.communicate(data,timeout=0.65)
                break
            except subprocess.TimeoutExpired:
                data = None
                if stop.is_set() or not active(i):
                    raise RuntimeError('任务中断，请核实后重试。')
                if time.monotonic()-start>930:
                    raise RuntimeError('模型服务超时。')
        if proc.returncode or not result:
            raise RuntimeError('生成进程未完成，请检查服务状态。')
        payload = json.loads(result)
        if 'error' in payload:
            raise RuntimeError(payload['error'])
        return result.decode()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        for f in (proc.stdin,proc.stdout):
            if f: f.close()
        if hasattr(proc,'flow_job'):
            import ctypes
            ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(proc.flow_job))


def tick(stop):
    with db() as c:
        if not one(c,"SELECT id FROM generations WHERE status='waiting' LIMIT 1"):
            return False
    with db(True) as c:
        row = one(c,"SELECT * FROM generations WHERE status='waiting' ORDER BY id LIMIT 1")
        if not row:
            return False
        c.execute("UPDATE generations SET status='running',updated=? WHERE id=?",(now(),row['id']))
    result, msg = None, None
    try:
        result = run_task(row,stop)
    except RuntimeError as exc:
        msg = str(exc)[:240]
    except Exception as exc:
        logging.error('Content job failed: %s',type(exc).__name__)
        msg = '生成失败，请检查模型配置并重试。'
    with db(True) as c:
        if result:
            answer = json.loads(result)
            if documents.blocked(c,row['prompt'],*_model_options(row['opts']).values(),answer.get('text','')):
                result,msg = None,documents.RESTRICTED
            elif not documents.references_current(c,row.get('documents',[]),answer,None,row['kind']):
                result,msg = None,'引用资料已变化，请重新生成。'
        c.execute("""UPDATE generations SET result=?,error=?,status=?,updated=?
                     WHERE id=? AND status='running'""",
                  (result,msg,'failed' if msg else 'done',now(),row['id']))
    return True


def worker(stop):
    expire_at = 0
    while not stop.is_set():
        try:
            if now()>=expire_at:
                with db(True) as c:
                    c.execute(f"DELETE FROM generations WHERE updated<? AND status NOT IN {ACTIVE}",(now()-86400*7,))
                expire_at = now()+3600
            if tick(stop):
                continue
        except Exception as exc:
            logging.error('Generation queue unavailable: %s',type(exc).__name__)
        wake.wait(1)
        wake.clear()
