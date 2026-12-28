"""Authorized presenter production, including offline packaging and explicit paid submissions."""
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import secrets
import tempfile
import threading

from fastapi import APIRouter, Depends, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
import httpx

import avatars
import presenter_media as media
import presenter_provider as service
import presenter_story as story
import projects
import store
from security import current, throttle
from store import db, clean, choice, admin, number, fail, one, allrows, get, now, log

router=APIRouter(prefix='/api/presenter')
ACTIVE=('queued','submitting','rendering','packing')
SLOTS=threading.BoundedSemaphore(2)
LABELS={'bailian':'阿里云百炼 · 北京','selfhost':'自建口型服务','off':'尚未配置'}
TYPES={'face':('video','image'),'audio':('audio',),'reference':('audio',),'logo':('image',),'product':('image','video')}


def migrate(c):
    c.execute("""CREATE TABLE IF NOT EXISTS presenter_files(
        id INTEGER PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL, media TEXT NOT NULL,
        filename TEXT NOT NULL UNIQUE, bytes INTEGER NOT NULL, metadata TEXT NOT NULL, proof TEXT NOT NULL,
        expires INTEGER NOT NULL, revoked INTEGER NOT NULL DEFAULT 0, created INTEGER NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS presenter_voices(
        id INTEGER PRIMARY KEY,name TEXT NOT NULL,kind TEXT NOT NULL,voice_id TEXT NOT NULL,
        reference INTEGER REFERENCES presenter_files(id), proof TEXT NOT NULL,expires INTEGER NOT NULL,
        revoked INTEGER NOT NULL DEFAULT 0,created INTEGER NOT NULL,provider TEXT NOT NULL DEFAULT '')""")
    c.execute("""CREATE TABLE IF NOT EXISTS presenter_jobs(
        id INTEGER PRIMARY KEY,author INTEGER NOT NULL REFERENCES users(id),batch TEXT NOT NULL,
        request_id TEXT NOT NULL UNIQUE, signature TEXT NOT NULL, mode TEXT NOT NULL,title TEXT NOT NULL,
        script TEXT NOT NULL,face INTEGER NOT NULL REFERENCES presenter_files(id),
        voice INTEGER REFERENCES presenter_voices(id),audio INTEGER REFERENCES presenter_files(id),
        product INTEGER REFERENCES presenter_files(id), logo INTEGER REFERENCES presenter_files(id),
        expires INTEGER NOT NULL,options TEXT NOT NULL,budget INTEGER NOT NULL,estimate INTEGER NOT NULL,
        provider TEXT NOT NULL,remote TEXT NOT NULL DEFAULT '',state TEXT NOT NULL,
        message TEXT NOT NULL DEFAULT '',progress INTEGER NOT NULL DEFAULT 0,attempts INTEGER NOT NULL DEFAULT 0,
        due INTEGER NOT NULL,created INTEGER NOT NULL,run INTEGER UNIQUE REFERENCES avatar_runs(id),
        retry_of INTEGER UNIQUE REFERENCES presenter_jobs(id))""")
    c.execute('CREATE INDEX IF NOT EXISTS presenter_due ON presenter_jobs(state,due)')
    c.execute('CREATE INDEX IF NOT EXISTS presenter_batch ON presenter_jobs(batch)')
    c.execute("""CREATE TABLE IF NOT EXISTS presenter_registry(
        kind TEXT NOT NULL,asset INTEGER NOT NULL,owner INTEGER NOT NULL REFERENCES users(id),
        scope TEXT NOT NULL,PRIMARY KEY(kind,asset))""")
    c.execute("""UPDATE presenter_jobs SET state='review',message='服务中断，请核对平台订单，未重复提交'
        WHERE state='submitting' OR (state='packing' AND mode<>'pack')""")
    c.execute("UPDATE presenter_jobs SET state='failed',message='本地包装中断，可重新制作' WHERE state='packing'")


def _live(record):
    return bool(record and not record['revoked'] and record['expires']>now())


def _backend():
    name,url,_=service.config()
    return name+'|'+url+('|'+os.getenv('PRESENTER_STORAGE','trial')+'|'+os.getenv('PRESENTER_OSS_BUCKET','') if name=='bailian' else '')


def _register(c,kind,i,u,scope):
    c.execute('INSERT INTO presenter_registry(kind,asset,owner,scope) VALUES(?,?,?,?)',
              (kind,i,u['id'],scope))


def _access(c,kind,i,uid):
    # Pre-registry materials already belonged to the enterprise's administrator pool.
    item=one(c,'SELECT owner,scope FROM presenter_registry WHERE kind=? AND asset=?',kind,i)
    if item and item['owner']!=uid and item['scope']!='public':
        fail('仅可使用自己登记或已明确共享的数字人素材',403)


def _file(c,i,kind,uid):
    _access(c,'file',i,uid)
    row=get(c,'presenter_files',i)
    if row['kind']!=kind or not _live(row):fail('素材类型不匹配、已到期或授权已撤销',409)
    return row


def _resources(c,j,uid):
    assets={}
    expires=[]
    voice=None
    for field in ('face','audio','product','logo'):
        if field=='face' and j['options'].get('layout')=='voice':
            i=j['product']
            row=_file(c,i,'product',uid)
            assets[field]=projects._path(row['filename'])
            expires.append(row['expires'])
            continue
        # Voice-only productions use the product as visual primary key, never a face.
        if field=='face' and j['face']==j['product'] and j['mode']!='pack':continue
        if j[field]:
            row=_file(c,j[field],field,uid)
            assets[field]=projects._path(row['filename'])
            expires.append(row['expires'])
    if j['voice']:
        _access(c,'voice',j['voice'],uid)
        voice=get(c,'presenter_voices',j['voice'])
        if not _live(voice):fail('音色已过期或撤销',409)
        expires.append(voice['expires'])
        if voice['reference']:
            ref=_file(c,voice['reference'],'reference',uid)
            assets['reference']=projects._path(ref['filename'])
            expires.append(ref['expires'])
    return assets,voice,min(expires)


def _catalog(c,kind,uid):
    table='presenter_voices' if kind=='voice' else 'presenter_files'
    return allrows(c,f"""SELECT t.*,COALESCE(r.scope,'legacy') scope,r.owner,
             COALESCE(r.owner=?,0) mine FROM {table} t
             LEFT JOIN presenter_registry r ON r.kind=? AND r.asset=t.id
             WHERE r.owner IS NULL OR r.owner=? OR r.scope='public' ORDER BY t.id DESC""",uid,kind,uid)


@router.get('')
def index(u=Depends(current)):
    admin(u)
    name=service.config()[0]
    with db() as c:
        files=_catalog(c,'file',u['id'])
        voices=_catalog(c,'voice',u['id'])
        for f in files:
            f.pop('filename')
            f['metadata']=json.loads(f['metadata'])
            f['active']=_live(f)
        valid={r['id'] for r in files if r['active']}
        for v in voices:
            v['active']=_live(v) and (not v['reference'] or v['reference'] in valid)
            v.pop('provider')
        rows=allrows(c,"""SELECT j.id,j.face,j.voice,j.mode,j.title,j.script,j.state,j.progress,j.message,
                 j.options,j.provider='local' offline,
                 j.created,j.remote,j.estimate,j.budget,j.expires,j.run,r.video,r.state decision_state,r.decision,
                 EXISTS(SELECT id FROM presenter_jobs k WHERE k.retry_of=j.id) retried
                 FROM presenter_jobs j LEFT JOIN avatar_runs r ON j.run=r.id ORDER BY j.id DESC LIMIT 150""")
        for row in rows:
            row['layout']=json.loads(row.pop('options')).get('layout','insert')
            row['active']=row['expires']>now() and not row['retried']
            status=row.pop('decision_state')
            if status:row['state']=status
    return dict(files=files,voices=voices,jobs=rows,provider=name,provider_name=LABELS[name],storage=os.getenv('PRESENTER_STORAGE','trial'),
                gpu=name!='off',worker=os.getenv('FLOW_WORKER','1')!='0',presets=service.PRESETS)


@router.get('/check')
def check(u=Depends(current)):
    admin(u)
    throttle(('presenter_check',u['id']),6,60)
    try:ready,message=service.connection()
    except (httpx.HTTPError,KeyError,RuntimeError,ValueError,TypeError):
        ready,message=False,'鉴权或连接失败，请核对北京地域密钥、工作空间与服务权限'
    return dict(ready=ready,message=message)


@router.post('/files')
def upload(file:UploadFile,kind:str=Form(...),name:str=Form(...),proof:str=Form(...),
           expires:int=Form(...),authorized:bool=Form(False),u=Depends(current),scope:str=Form('mine')):
    admin(u)
    if not authorized:fail('请核实本人授权及营销使用范围')
    choice(kind,TYPES)
    if not isinstance(scope,str):scope='mine'
    choice(scope,('mine','public','custom') if kind=='face' else ('mine',))
    expires=number(expires,now()+1,4102444800)
    ext=Path(file.filename or '').suffix.lower().lstrip('.')
    if ext=='jpeg':ext='jpg'
    filetype=next((k for k,allowed in projects.EXTENSIONS.items() if ext in allowed),None)
    if filetype not in TYPES[kind]:fail('文件类型与素材用途不匹配')
    name,proof=clean(name,80,True),clean(proof,500,True)
    path=projects._path(secrets.token_hex(16)+'.'+ext)
    if not SLOTS.acquire(False):fail('素材读取繁忙，请稍后再试',429)
    try:
        path.parent.mkdir(exist_ok=True)
        with path.open('xb') as out:
            while chunk:=file.file.read(media.MB):
                if out.tell()+len(chunk)>100*media.MB:fail('单文件不得超过 100 MB',413)
                out.write(chunk)
            size=out.tell()
        if not size:fail('上传文件为空')
        if kind in ('product','logo') and size>40*media.MB:fail('产品素材和标志限 40 MB 以内')
        info=media.inspect(path,kind,filetype)
        with db(True) as c:
            used=one(c,'SELECT count(*) n,coalesce(sum(bytes),0) b FROM presenter_files')
            if used['n']>=1000 or used['b']+size>10*1024**3:fail('数字人素材总量已达上限（1000 个或 10 GB）')
            i=c.execute("""INSERT INTO presenter_files(name,kind,media,filename,bytes,metadata,proof,expires,created)
                VALUES(?,?,?,?,?,?,?,?,?)""",(name,kind,filetype,path.name,size,json.dumps(info),proof,expires,now())).lastrowid
            _register(c,'file',i,u,scope)
            log(c,u,'保存数字人授权素材',i)
        return dict(id=i,name=name,kind=kind,media=filetype,metadata=info,active=True,expires=expires,scope=scope)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    finally:SLOTS.release()


@router.post('/project-file')
def import_asset(b:dict,u=Depends(current)):
    admin(u)
    if b.get('authorized') is not True:fail('请重新核实数字人制作授权')
    with db() as c:
        item=projects._mine(c,'project_assets',number(b.get('asset')),u['id'])
        path=projects._path(item['filename'])
    if not path.is_file():fail('素材文件不存在或已删除',404)
    with path.open('rb') as src:
        return upload(UploadFile(src,filename=path.name),b.get('kind'),b.get('name') or item['name'],
                      b.get('proof'),b.get('expires'),True,u,b.get('scope','mine'))


@router.get('/files/{i}')
def preview(i:int,u=Depends(current)):
    admin(u)
    with db() as c:
        _access(c,'file',i,u['id'])
        row=get(c,'presenter_files',i)
        if not _live(row):fail('该素材授权失效',409)
        p=projects._path(row['filename'])
    if not p.is_file():fail('素材缺失',404)
    return FileResponse(p,filename='media'+p.suffix,content_disposition_type='inline')


@router.post('/voices')
def create_voice(b:dict,u=Depends(current)):
    admin(u)
    if b.get('authorized') is not True:fail('请确认音色授权')
    kind=choice(b.get('kind'),('personal','commercial'))
    voice_id=clean(b.get('voice_id'),128)
    ref=number(b['reference']) if b.get('reference') else None
    if ref and (kind!='personal' or voice_id):fail('请选择本人的授权参考音频或已登记音色编号之一')
    if not ref and not service.VOICE_ID.fullmatch(voice_id):fail('请填写合法的授权音色编号')
    expires=number(b.get('expires'),now()+1,4102444800)
    with db(True) as c:
        if ref:expires=min(expires,_file(c,ref,'reference',u['id'])['expires'])
        i=c.execute("""INSERT INTO presenter_voices(name,kind,voice_id,reference,proof,expires,created)
            VALUES(?,?,?,?,?,?,?)""",(clean(b.get('name'),80,True),kind,voice_id,ref,
            clean(b.get('proof'),500,True),expires,now())).lastrowid
        _register(c,'voice',i,u,'mine')
        log(c,u,'保存口播音色授权',i)
    return dict(id=i)


@router.post('/revoke')
def revoke(b:dict,u=Depends(current)):
    admin(u)
    kind=choice(b.get('kind'),['file','voice'])
    i=number(b.get('id'))
    table='presenter_files' if kind=='file' else 'presenter_voices'
    temporary=[]
    with db(True) as c:
        _access(c,kind,i,u['id'])
        get(c,table,i)
        c.execute(f'UPDATE {table} SET revoked=1 WHERE id=?',(i,))
        if kind=='file':
            c.execute('UPDATE presenter_voices SET revoked=1 WHERE reference=?',(i,))
            condition='(? IN (face,product,logo,audio) OR voice IN (SELECT id FROM presenter_voices WHERE reference=?))'
            params=(i,i)
        else:condition='voice=?';params=(i,)
        temporary=allrows(c,f"SELECT remote FROM presenter_jobs WHERE {condition} AND remote LIKE 'localv_%'",*params)
        c.execute(f"""UPDATE presenter_jobs SET expires=0,state=CASE WHEN state IN ('queued','rendering','submitting','packing')
            THEN 'cancelled' ELSE state END,message='授权已撤销，已发往平台的任务请另行核对' WHERE {condition}""",params)
        c.execute("""UPDATE avatar_profiles SET revoked=1 WHERE id IN
            (SELECT r.profile FROM avatar_runs r JOIN presenter_jobs j ON j.run=r.id WHERE j.expires=0)""")
        log(c,u,'撤销数字人授权 '+kind,i)
    for row in temporary:service.discard_voice(row['remote'])
    return {'ok':True}


def _options(values):
    if not isinstance(values,dict):fail('包装参数无效')
    opts=dict(layout=choice(values.get('layout','insert'),story.LAYOUTS),
        cuts=clean(values.get('cuts'),16),ratio=choice(values.get('ratio','9:16'),['9:16','16:9']),
        resolution=number(values.get('resolution',720)),photo_resolution=choice(values.get('photo_resolution','480P'),['480P','720P']),
        accent=clean(values.get('accent','#46E2BA'),7,True),highlight=clean(values.get('highlight'),120))
    if opts['resolution'] not in (720,1080) or not re.fullmatch('#[A-Fa-f0-9]{6}',opts['accent']):fail('分辨率或主题色无效')
    for k in ('subtitles','headline'):
        opts[k]=values.get(k,True)
        if type(opts[k]) is not bool:fail('包装开关无效')
    from presenter_pack import _options as validate_pack
    validate_pack(opts)
    return opts


def _prepare(c,b,u):
    mode=choice(b.get('mode'),('pack','drive','render'))
    items=b.get('items')
    if not isinstance(items,list) or not 1<=len(items)<=(10 if mode=='render' else 1):fail('每批文稿限 1–10 条，已有录音或视频每次限 1 条')
    options=_options(b.get('options',{}))
    if mode!='render':options['layout']='full'
    voice_only=options['layout']=='voice'
    refs={k:number(b[k]) if b.get(k) else None for k in ('face','audio','voice','product','logo')}
    if mode=='render' and options['layout']!='full' and not refs['product']:
        fail('当前出镜方式需要已授权的产品图片或视频，或选择全程出镜')
    if voice_only:
        if mode!='render' or not refs['product']:fail('只用声音时请选择产品图或视频及授权音色')
        # The existing presenter job/profile schema requires a primary visual asset. Its kind remains product.
        refs['face']=refs['product']
    if not refs['face'] or bool(refs['voice'])!=(mode=='render') or bool(refs['audio'])!=(mode=='drive'):
        fail('请核对形象、音色和驱动模式')
    refs['options']=options
    assets,voice,expires=_resources(c,refs,u['id'])
    if not all(p.is_file() for p in assets.values()):fail('素材文件缺失')
    row=get(c,'presenter_files',refs['product'] if voice_only else refs['face'])
    shape='voice' if voice_only else row['media']
    meta=json.loads(row['metadata'])
    if mode=='pack':
        if shape!='video' or not meta.get('audio'):fail('原片包装需要含音轨的视频')
    elif not voice_only:
        if meta.get('max_faces',0)>1:fail('疑似多人，请裁剪为单人近景再提交')
        if shape=='video' and not 2<meta['duration']<=119:fail('真人视频母版需超过 2 秒且最多 119 秒')
        if shape=='image':media.photo_size(meta['width'],meta['height'])
    audio_duration=json.loads(get(c,'presenter_files',refs['audio'])['metadata'])['duration'] if mode=='drive' else None
    lines=[]
    for item in items:
        if not isinstance(item,dict):fail('文稿格式无效')
        script=clean(item.get('script'),800,True)
        title=clean(item.get('title'),100,True)
        seconds=audio_duration or (meta['duration'] if mode=='pack' else service.estimate_seconds(script))
        if mode=='render' and len(script)>600:fail('百炼语音单条最多 600 字，请分段制作')
        price=0
        if mode!='pack' and service.config()[0]!='selfhost':
            service.validate_length(shape,seconds)
            price=service.pricing(shape,seconds,script if mode=='render' else '',options['photo_resolution'])
        lines.append(dict(title=title,script=script,seconds=seconds,estimate=price))
    return refs,expires,mode,options,lines


@router.post('/estimate')
def estimate(b:dict,u=Depends(current)):
    admin(u)
    with db() as c:
        *_,lines=_prepare(c,b,u)
    return dict(count=len(lines),seconds=round(sum(i['seconds'] for i in lines),1),
                total_fen=sum(i['estimate'] for i in lines),
                notes=['按文稿约 4 字/秒或实际录音时长向上取整。音色复刻、语音与视频按平台账单核对。单条最高估算 ¥%.2f'%(max(i['estimate'] for i in lines)/100)])


def _enqueue(c,b,u,retry=None):
    if b.get('confirmed') is not True:fail('请确认素材授权、文稿及外部费用')
    batch=clean(b.get('client_id'),32,True)
    if not re.fullmatch('[0-9a-f]{32}',batch):fail('请求编号无效')
    digest=hashlib.sha256(json.dumps([u['id'],b,retry],sort_keys=True).encode()).hexdigest()
    prior=allrows(c,'SELECT id,signature FROM presenter_jobs WHERE batch=? ORDER BY id',batch)
    if prior:
        if prior[0]['signature']!=digest:fail('请求编号已用于不同内容',409)
        return {'ids':[r['id'] for r in prior],'duplicate':True}
    refs,expires,mode,options,lines=_prepare(c,b,u)
    provider=_backend() if mode!='pack' else 'local'
    kind=service.config()[0]
    if mode!='pack' and (kind=='off' or os.getenv('FLOW_WORKER','1')=='0'):fail('数字人服务未配置或渠道任务已关闭',409)
    if mode!='pack' and kind=='bailian' and service.oss.enabled():service.oss.validate()
    if mode=='render' and kind!='bailian':fail('文案驱动需使用百炼服务')
    budget=number(b.get('budget'),1,10000000) if mode!='pack' and kind=='bailian' else 0
    if any(r['estimate']>budget for r in lines):fail('有文稿预计费用超出单条预算，本批未提交')
    if one(c,"SELECT count(*) n FROM presenter_jobs WHERE state IN ('queued','rendering','packing','submitting')")['n']+len(lines)>30:
        fail('同时处理最多 30 条，请稍后提交',429)
    ids=[]
    for item in lines:
        args=(u['id'],batch,secrets.token_hex(16),digest,mode,item['title'],item['script'],
              refs['face'],refs['voice'],refs['audio'],refs['product'],refs['logo'],expires,json.dumps(options),
              budget,item['estimate'],provider,now(),now(),retry)
        ids.append(c.execute("""INSERT INTO presenter_jobs(author,batch,request_id,signature,mode,title,script,face,voice,
            audio,product,logo,expires,options,budget,estimate,provider,due,created,retry_of,state)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'queued')""",args).lastrowid)
    log(c,u,'提交数字人制作 '+mode,','.join(map(str,ids)))
    return {'ids':ids}


@router.post('/jobs')
def queue(b:dict,u=Depends(current)):
    admin(u)
    with db(True) as c:return _enqueue(c,b,u)


@router.post('/jobs/{i}/cancel')
def cancel(i:int,u=Depends(current)):
    admin(u)
    with db(True) as c:
        row=one(c,'SELECT remote FROM presenter_jobs WHERE id=?',i)
        if not c.execute("""UPDATE presenter_jobs SET state='cancelled',message='已停止接收，已提交的外部费用请另行核对'
            WHERE id=? AND state IN ('queued','rendering','packing')""",(i,)).rowcount:fail('当前状态不可撤销',409)
        if row:service.discard_voice(row['remote'])
        log(c,u,'停止数字人任务',i)
    return {'ok':True}


@router.post('/jobs/{i}/retry')
def retry(i:int,b:dict,u=Depends(current)):
    admin(u)
    with db(True) as c:
        j=get(c,'presenter_jobs',i)
        if j['state']!='failed' or one(c,'SELECT 1 FROM presenter_jobs WHERE retry_of=? AND batch<>?',i,b.get('client_id')):
            fail('仅可重试尚未重新提交的失败任务',409)
        if j['mode']!='pack' and j['provider']!=_backend():fail('服务已变更，请新建任务',409)
        saved_options=json.loads(j['options'])
        if j['mode']!='pack' and saved_options.get('layout')=='voice' and j['provider']!=_backend():
            fail('服务已变更，请重新估价后新建语音任务')
        body={k:j[k] for k in ('face','voice','audio','product','logo','mode','budget')}
        body.update(options=saved_options,items=[dict(title=j['title'],script=j['script'])],
                    client_id=b.get('client_id'),confirmed=b.get('confirmed'))
        return _enqueue(c,body,u,i)


@router.post('/jobs/{i}/recheck')
def recheck(i:int,u=Depends(current)):
    """Resume retrieval of an existing order. This path never re-enters submission."""
    admin(u)
    with db(True) as c:
        j=_check(c,i,'review')
        if j['mode']=='pack' or not (service.ID.fullmatch(j['remote']) or
                (j['remote'].startswith('localv_') and service.VOICE_ID.fullmatch(j['remote']))):fail('没有可查询的任务编号，请先核实',409)
        if os.getenv('FLOW_WORKER','1')=='0':fail('外部任务已关闭',409)
        if now()-j['created']>=86400:fail('已超出查询时限，请到服务商控制台核实',409)
        j['options']=json.loads(j['options'])
        _resources(c,j,u['id'])
        c.execute("""UPDATE presenter_jobs SET state='rendering',attempts=0,due=?,progress=55,
                     message='正在重新查询原订单，未重新下单' WHERE id=?""",(now(),i))
        log(c,u,'重新查询原数字人任务',i)
    return {'ok':True}


def _check(c,i,expected):
    row=get(c,'presenter_jobs',i)
    if row['state']!=expected or row['expires']<=now():fail('任务已停止或授权失效',409)
    user=get(c,'users',row['author'])
    if not user['active'] or user['role']!='admin':fail('提交人权限已变化',409)
    if row['mode']!='pack' and row['provider']!=_backend():fail('服务配置已改变，已停止外部处理',409)
    return row


def _finish(c,i,state,message):
    c.execute("""UPDATE presenter_jobs SET state=?,message=? WHERE id=? AND state IN
        ('queued','submitting','rendering','packing')""",(state,message[:240],i))


def _save(c,j,path,info):
    _check(c,j['id'],'packing')
    if not info.get('audio'):fail('成片缺少声音轨道')
    i=j['id']
    face=get(c,'presenter_files',j['face'])
    voice=get(c,'presenter_voices',j['voice']) if j['voice'] else get(c,'presenter_files',j['audio'] or j['face'])
    profile=c.execute("""INSERT INTO avatar_profiles(name,face_id,voice_id,face_proof,voice_proof,expires,creator,created)
        VALUES(?,?,?,?,?,?,?,?)""",(face['name'],'local-face-'+str(j['face']),
        ('local-voice-' if j['voice'] else 'local-file-')+str(voice['id']),face['proof'],voice['proof'],j['expires'],j['author'],now())).lastrowid
    run=c.execute("""INSERT INTO avatar_runs(client_id,profile,author,title,script,state,source,budget,cost,provider,created,updated)
        VALUES(?,?,?,?,?,'fetching','presenter',?,?,?,?,?)""",
        (j['request_id'],profile,j['author'],j['title'],j['script'],j['budget'],0 if j['mode']=='pack' else None,j['provider'],now(),now())).lastrowid
    avatars._store(c,run,path,None if j['mode']!='pack' else 0,info)
    c.execute("UPDATE presenter_jobs SET state='verify',run=?,message='已完成，请核对口型、字幕和音轨',progress=100 WHERE id=?",(run,i))
    log(c,'系统','数字人制作完成',i)


def tick():
    service.cleanup_voice()
    allow=os.getenv('FLOW_WORKER','1')!='0'
    with db() as c:
        if not one(c,"SELECT id FROM presenter_jobs WHERE state IN ('queued','rendering') AND due<=? AND (mode='pack' OR ?) LIMIT 1",now(),allow):
            return False
    with db(True) as c:
        j=one(c,"""SELECT * FROM presenter_jobs WHERE state IN ('queued','rendering') AND due<=? AND (mode='pack' OR ?)
            ORDER BY (state='rendering') DESC,due,id LIMIT 1""",now(),allow)
        if not j:return False
        i=j['id']
        external=j['mode']!='pack'
        polling=j['state']=='rendering'
        try:
            j['options']=json.loads(j['options'])
            _check(c,i,j['state'])
            paths,voice,_=_resources(c,j,j['author'])
            if voice and voice['provider'] and voice['provider']!=j['provider']:fail('音色与当前服务空间不一致')
            j['media']=get(c,'presenter_files',j['face'])['media']
        except HTTPException as e:
            _finish(c,i,'review' if polling else 'cancelled',e.detail)
            service.discard_voice(j.get('remote'))
            return True
        if polling:
            if now()-j['created']>86400:
                _finish(c,i,'review','超过平台任务保留时限，请到服务商控制台核对')
                return True
            c.execute('UPDATE presenter_jobs SET due=? WHERE id=?',(now()+240,i))
        else:
            c.execute('UPDATE presenter_jobs SET state=?,progress=5,message=? WHERE id=?',
                      ('submitting' if external else 'packing','准备处理素材',i))
    def guard(message,progress):
        with db(True) as c:
            _check(c,i,'submitting')
            c.execute('UPDATE presenter_jobs SET progress=?,message=? WHERE id=?',(progress,message,i))
    def save_voice(voice_id):
        with db(True) as c:
            _check(c,i,'submitting')
            c.execute('UPDATE presenter_voices SET voice_id=?,provider=? WHERE id=?',(voice_id,j['provider'],voice['id']))
    try:
        with tempfile.TemporaryDirectory(dir=store.ROOT,prefix='presenter-') as d:
            tmp=Path(d)
            source=paths['face']
            if external and not polling:
                ref,estimated=service.submit(j,paths,voice,tmp,guard,save_voice)
                with db(True) as c:
                    c.execute('UPDATE presenter_jobs SET remote=?,estimate=? WHERE id=?',(ref,estimated,i))
                    local_voice=ref.startswith('localv_')
                    c.execute("""UPDATE presenter_jobs SET state='rendering',progress=55,message=?,
                        due=? WHERE id=? AND state='submitting'""",('语音已生成，等待合成产品画面' if local_voice else '已受理，等待口型渲染',
                        now() if local_voice else now()+15,i))
                return True
            if polling:
                source=tmp/('render.wav' if j['remote'].startswith('localv_') else 'render.mp4')
                if not service.poll(j,source):
                    with db(True) as c:c.execute('UPDATE presenter_jobs SET due=?,attempts=0 WHERE id=?',(now()+20,i))
                    return True
                with db(True) as c:
                    _check(c,i,'rendering')
                    c.execute("UPDATE presenter_jobs SET state='packing' WHERE id=?",(i,))
            with db(True) as c:
                _check(c,i,'packing')
                c.execute("UPDATE presenter_jobs SET progress=82,message='正在合成字幕和品牌画面' WHERE id=?",(i,))
            from presenter_pack import package
            path=tmp/'final.mp4'
            package(source,path,j['script'],j['title'],j['options'],product=paths.get('product'),logo=paths.get('logo'))
            info=projects._inspect(path)
            with db(True) as c:_save(c,j,path,info)
    except service.Uncertain:
        with db(True) as c:_finish(c,i,'review','平台受理结果不明，请先核对服务商订单。系统不会重复提交')
        service.discard_voice(j.get('remote'))
    except Exception as e:
        with db(True) as c:
            state=get(c,'presenter_jobs',i)['state']
            if state=='rendering' and isinstance(e,(httpx.HTTPError,KeyError,OSError,TypeError,RuntimeError)) and j['attempts']<5:
                c.execute('UPDATE presenter_jobs SET attempts=attempts+1,due=?,message=? WHERE id=?',
                          (now()+60,'查询暂时失败，将再次查询原任务',i))
            else:
                message=str(e.detail) if isinstance(e,HTTPException) else str(e) if type(e) is ValueError else '处理失败，请核对素材及平台状态'
                review=external and (state=='packing' or not isinstance(e,(ValueError,HTTPException)) or
                                     (state=='rendering' and not message.startswith(('视频生成失败','自建口型渲染失败'))))
                _finish(c,i,'review' if review else 'failed',message)
                if review or not external:service.discard_voice(j.get('remote'))
                logging.warning('Presenter job %s ended in %s: %s',i,state,type(e).__name__)
    return True


def worker(stop):
    while not stop.wait(1):
        try:tick()
        except Exception:logging.exception('Presenter queue error')
