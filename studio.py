"""Knowledge, assisted writing, private drafts, local video jobs."""
import io, zipfile, math, wave, shutil, tempfile, threading
from concurrent.futures import ThreadPoolExecutor
from fastapi import APIRouter, Depends,UploadFile,File,Form
from fastapi.responses import FileResponse
import documents
from docx import Document
import intelligence, media_engine
from store import *
from security import current,throttle

router=APIRouter(prefix='/api')
kinds=['content','benchmark','geo','keywords','sales','knowledge','campaign','hr','legal','call']
media_pool=ThreadPoolExecutor(max_workers=1)
media_slots=threading.BoundedSemaphore(4)
model_slots=threading.BoundedSemaphore(3)

@router.post('/extract')
def extract(file:UploadFile,u=Depends(current)):
    raw=file.file.read(8388609)
    if len(raw)>8388608:fail('文件不能超过 8 MB')
    ext=Path(file.filename or '').suffix.lower()
    try:
        if ext in ('.md','.txt'):
            try:text=raw.decode('utf-8-sig')
            except UnicodeDecodeError:text=raw.decode('gb18030')
        elif ext=='.docx':
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                if len(z.infolist())>1500 or sum(x.file_size for x in z.infolist())>50_000_000: fail('文档解压后过大')
            d=Document(io.BytesIO(raw))
            parts=[p.text for p in d.paragraphs]
            for table in d.tables:
                parts.extend('  '.join(x.text for x in row.cells) for row in table.rows)
            text='\n'.join(parts)
        elif ext in ('.pdf','.xlsx','.pptx','.jpg','.jpeg','.png','.webp'):
            import extraction
            text=extraction.extract(raw,ext)
        else:fail('仅支持 TXT、MD、DOCX、PDF、XLSX、PPTX 和图片')
    except HTTPException:raise
    except Exception:fail('文件解析失败，请检查内容与文件格式')
    if not text.strip():fail('没有可提取的文字，扫描件请先转文字')
    return {'text':clean(text,100000)}

@router.get('/docs')
def docs(u=Depends(current)):
    with db() as c:return documents.visible(c,u)

@router.post('/docs')
def newdoc(b:dict,u=Depends(current)):return savedoc(None,b,u)
@router.put('/docs/{i}')
def savedoc(i:int,b:dict,u=Depends(current)):
    admin(u)
    with db(True) as c:
        return documents.save(c,i,b,u)

@router.delete('/docs/{i}')
def delete_doc(i:int,u=Depends(current)):
    admin(u)
    with db(True) as c:
        c.execute('DELETE FROM docs WHERE id=?',(i,))
        log(c,u,'删除知识',i)
    return {'ok':True}

@router.post('/generate')
def generate(b:dict,u=Depends(current)):
    throttle(('gen',u['id']),40,60)
    kind=choice(b.get('kind'),kinds)
    prompt=clean(b.get('prompt'),10000,True)
    opts=b.get('options',{})
    if not isinstance(opts,dict):fail('生成选项格式错误')
    library=clean(opts.get('library'),32) if kind=='knowledge' else ''
    with db() as c:
        if documents.blocked(c,prompt):return documents.restricted()
        docs=documents.for_usage(c,u,kind,library=library)
        if kind=='sales':
            import sales_assist
            original_prompt,original_opts=prompt,opts
            prompt,docs,opts = sales_assist.prepare_sales(c,u,prompt,docs,opts)
            lead_id=original_opts.get('lead_id')
            if lead_id is not None:agent_id=sales_assist.assigned(c,lead_id)
        inputs=[prompt]+[v for k,v in opts.items() if k in ('product','tone','agent','goal','platform') and isinstance(v,str)]
        if documents.blocked(c,*inputs):return documents.restricted()
    if not model_slots.acquire(False):fail('生成队列已满，请稍后再试',429)
    try:answer=intelligence.generate(kind,prompt,docs,opts)
    finally:model_slots.release()
    with db(True) as c:
        if documents.blocked(c,*inputs,answer.get('text','')):return documents.restricted()
        member=get(c,'users',u['id'])
        if not member['active'] or member['role']!=u['role']:fail('账号权限已变更',403)
        if kind=='sales' and lead_id is not None:
            refreshed=sales_assist.prepare_sales(c,u,original_prompt,documents.for_usage(c,u,kind),original_opts)
            if agent_id!=sales_assist.assigned(c,lead_id) or refreshed!=(prompt,docs,opts):
                fail('客户、销售员工或知识范围已变化，请重新生成。',409)
        if not documents.references_current(c,docs,answer,u,kind):
            fail('引用资料或权限已变化，请重新提问',409)
        log(c,u,'生成 '+kind,answer['model'])
        if kind=='knowledge' and not answer.get('sources'):documents.gap(c,u,prompt)
    return {**answer,'blocked':False}

@router.get('/drafts')
def drafts(u=Depends(current)):
    with db() as c:return allrows(c,'SELECT * FROM drafts WHERE author=? ORDER BY id DESC LIMIT 500',u['id'])
@router.post('/drafts')
def save_draft(b:dict,u=Depends(current)):
    with db(True) as c:
        i=c.execute('INSERT INTO drafts(kind,title,body,author,created) VALUES(?,?,?,?,?)',
            (choice(b.get('kind'),kinds),clean(b.get('title'),500,True),clean(b.get('body'),40000,True),u['id'],now())).lastrowid
        log(c,u,'保存文稿',i)
        return {'id':i}
@router.delete('/drafts/{i}')
def del_draft(i:int,u=Depends(current)):
    with db(True) as c:
        c.execute('DELETE FROM drafts WHERE author=? AND id=?',(u['id'],i))
        log(c,u,'删除文稿',i)
    return {'ok':True}

def video_path(i):return ROOT/'videos'/f'{number(i)}.mp4'

def encode(i,folder,sources,title,script,seconds,style,voice,music,tts,rate):
    try:
        with db(True) as c:c.execute("UPDATE videos SET status='running' WHERE id=?",(i,))
        if tts=='1':
            voice=str(folder/'speech.wav')
            media_engine.synthesize_voice(script,voice,rate)
            with wave.open(voice) as audio:seconds=max(seconds,math.ceil(audio.getnframes()/audio.getframerate()+.25))
            if seconds>180:fail('口播超出 180 秒，请精简文稿或提高语速')
        media_engine.render_video(sources,str(video_path(i)),title,script,music,voice,seconds,style)
        with db(True) as c:c.execute("UPDATE videos SET status='done' WHERE id=?",(i,))
    except Exception as exc:
        msg=exc.detail if isinstance(exc,HTTPException) else str(exc) if isinstance(exc,(RuntimeError,ValueError)) else '素材处理失败，请确认文件有效、格式受支持'
        with db(True) as c:c.execute("UPDATE videos SET status='failed',error=? WHERE id=?",(msg[:350],i))
    finally:
        shutil.rmtree(folder,ignore_errors=True)
        media_slots.release()

@router.post('/video')
def create_video(sources:list[UploadFile]=File(...),title:str=Form(''),script:str=Form(''),seconds:int=Form(15),style:str=Form('blue'),
        tts:str=Form('0'),rate:int=Form(0),music:UploadFile|None=None,voice:UploadFile|None=None,u=Depends(current)):
    title=clean(title,500)
    script=clean(script,6000,tts=='1')
    number(seconds,5,180)
    number(rate,-10,10)
    choice(style,['blue','orange','green','dark'])
    if not 1<=len(sources)<=12:fail('请提供 1–12 段素材')
    if not media_slots.acquire(False):fail('视频队列已满，请稍后再试',429)
    folder=Path(tempfile.mkdtemp(prefix='render-',dir=ROOT))
    total=0
    def save(f):
        nonlocal total
        if not f:return None
        path=folder/secrets.token_hex(16)
        with path.open('wb') as out:
            while data:=f.file.read(1024**2):
                total+=len(data)
                if total>100*1024**2 or out.tell()+len(data)>40*1024**2:fail('单个文件上限 40 MB，总计不超过 100 MB')
                out.write(data)
        return str(path)
    try:
        src=[save(s) for s in sources]
        voice_file,music_file=save(voice),save(music)
        with db(True) as c:
            i=c.execute("INSERT INTO videos(title,script,status,author,created) VALUES(?,?,'waiting',?,?)",
                (title,script,u['id'],now())).lastrowid
            log(c,u,'合成视频',i)
        media_pool.submit(encode,i,folder,src,title,script,seconds,style,voice_file,music_file,tts,rate)
        return {'id':i}
    except BaseException:
        shutil.rmtree(folder,ignore_errors=True)
        media_slots.release()
        raise

@router.get('/video')
def videos(u=Depends(current)):
    with db() as c:return allrows(c,'SELECT * FROM videos WHERE author=? ORDER BY id DESC LIMIT 100',u['id'])
@router.get('/video/{i}/file')
def download(i:int,u=Depends(current)):
    with db() as c:check_owner(u,get(c,'videos',i)['author'])
    if not video_path(i).exists():fail('视频尚未生成',404)
    return FileResponse(video_path(i),media_type='video/mp4',filename=f'flow-{i}.mp4',content_disposition_type='inline')

