"""Run one worker for each isolated company data directory."""
import threading
import logging
from contextlib import asynccontextmanager
from urllib.parse import urlparse
from fastapi import FastAPI,Depends,Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.exceptions import RequestValidationError
from starlette.middleware.trustedhost import TrustedHostMiddleware
from store import *
import documents
import local_model,security,crm,studio,delivery,inbox,re
import wecom, contacts, amap, generations, operations, planner

def run_queue(stop):
    while not stop.wait(1):
        try:delivery.tick()
        except Exception:logging.exception('Delivery queue error')
@asynccontextmanager
async def lifespan(app):
    ROOT.mkdir(exist_ok=True,parents=True)
    lock=sqlite3.connect(ROOT/'instance.lock',timeout=0)
    try:lock.execute('BEGIN EXCLUSIVE')
    except sqlite3.OperationalError:
        lock.close()
        raise RuntimeError('一个数据目录只能启动一个服务实例') from None
    try:
        initialize()
        p=local_model.launch()
    except BaseException:
        lock.close()
        raise
    stop=threading.Event()
    targets = [generations.worker, operations.worker]
    if os.getenv('FLOW_WORKER','1')!='0':
        targets.extend([run_queue, wecom.worker])
    for module in release.modules():
        if hasattr(module,'worker') and (module.__name__ in ('projects','presenter','planner') or os.getenv('FLOW_WORKER','1')!='0'):
            targets.append(module.worker)
    threads = [threading.Thread(target=f,args=(stop,),daemon=True,name=f.__module__+'.'+f.__name__) for f in targets]
    for t in threads:t.start()
    try:yield
    finally:
        stop.set()
        generations.wake.set()
        for t in threads:
            if t.is_alive():t.join(5)
        local_model.stop(p)
        lock.close()

app=FastAPI(title='见微 · 营销工作台',lifespan=lifespan,docs_url=None,redoc_url=None,openapi_url=None)
hosts=['localhost','127.0.0.1','testserver']+[h.strip() for h in os.getenv('FLOW_HOSTS','').split(',') if h.strip()]
app.add_middleware(TrustedHostMiddleware,allowed_hosts=hosts)
def error(msg,code=400):return JSONResponse({'detail':msg},status_code=code)
@app.middleware('http')
async def guard(request:Request,call_next):
    path=request.url.path
    if request.method not in ('GET','HEAD','OPTIONS'):
        if path not in ('/api/webhook','/api/wecom/callback','/api/nurture/twilio'):
            if request.headers.get('X-Flow')!='1':return error('缺少请求标识',403)
            origin=request.headers.get('origin')
            if origin and urlparse(origin).netloc!=request.headers.get('host'):return error('来源校验失败',403)
        size=request.headers.get('content-length','')
        if not size and request.method=='DELETE' and not request.headers.get('transfer-encoding'):size='0'
        if not size.isdigit():return error('需要内容长度',411)
        if path in ('/api/wecom/callback','/api/webhook','/api/nurture/twilio') and int(size)>65536:return error('回调过大',413)
        limit={'/api/presenter/files':102,'/api/projects/assets':42,'/api/nurture/transcribe':26,'/api/avatars/import':102,'/api/video':102,'/api/extract':9,'/api/import':6,'/api/leads/batch':10,'/api/search':3}.get(path,1)
        if int(size)>limit*1024**2:return error('上传内容过大，请拆分文件',413)
        if path in ('/api/presenter/files','/api/video','/api/import','/api/extract','/api/projects/assets','/api/nurture/transcribe','/api/avatars/import'):
            try:security.current(request)
            except HTTPException:return error('请先登录',401)
    r=await call_next(request)
    r.headers.update({'Content-Security-Policy':"default-src 'self'; object-src 'none'; img-src 'self' blob: data:; media-src 'self' blob:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
        'X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer',
        'Cache-Control':'no-store' if path.startswith('/api/') else 'no-cache'})
    origin=os.getenv('CHAT_FRAME_ORIGIN','')
    if path=='/chat' and re.fullmatch(r'https://[A-Za-z0-9.-]+(:[0-9]{2,5})?',origin):
        r.headers['Content-Security-Policy']=r.headers['Content-Security-Policy'].replace("frame-ancestors 'none'","frame-ancestors "+origin)
    return r
@app.exception_handler(RequestValidationError)
async def invalid(request,exc):return error('请检查必填项、数据类型和上传格式',422)
@app.exception_handler(ValueError)
async def val(request,exc):return error(str(exc)[:320] or '输入错误')
@app.exception_handler(RuntimeError)
async def runtime(request,exc):return error(str(exc)[:320] or '服务暂时不可用',503)
@app.exception_handler(sqlite3.Error)
async def database_error(request,exc):
    logging.error('SQLite error %s',getattr(exc,'sqlite_errorname','unknown'))
    return error('数据存储异常，请检查可用空间后重试',503)

for r in (security.router,crm.router,studio.router,delivery.router,inbox.router,
          wecom.router,contacts.router,amap.router,generations.router,operations.router):app.include_router(r)
for module in release.modules():
    app.include_router(module.router)
@app.get('/api/overview')
def overview(u=Depends(security.current)):
    clause,args=crm.visible(u)
    day=86400
    start=(now()+28800)//day*day-28800
    with db() as c:
        total=one(c,"SELECT count(*) total,count(*) FILTER (WHERE score>=70) hot,count(*) FILTER (WHERE stage='已成交') won FROM leads WHERE "+clause,*args)
        chart=[0]*7
        for d in allrows(c,'SELECT (created+28800)/86400 d,count(*) n FROM leads WHERE '+clause+' AND created>=? GROUP BY d',*args,start-day*6):
            pos=d['d']-(start+28800)//day+6
            if 0<=pos<7:chart[pos]=d['n']
        tasks=allrows(c,'SELECT * FROM tasks WHERE '+clause+' AND done=0 ORDER BY due LIMIT 6',*args)
        chats=one(c,"""WITH conversations AS (
          SELECT i.id, min(CASE WHEN m.role='visitor' THEN m.created END) started,
              min(CASE WHEN m.role='staff' THEN m.created END) replied
          FROM inbox i JOIN leads ON leads.id=i.lead JOIN messages m ON m.thread=i.id
          WHERE """+clause+""" GROUP BY i.id)
          SELECT count(*) n, count(replied) handled, count(*) FILTER(WHERE replied-started<=300) fast
          FROM conversations WHERE started>=?""",*args,start-day*6)
        return {**total,'chart':chart,'tasks':tasks,
          'chats':chats,
          'todo':one(c,'SELECT count(*) n FROM tasks WHERE '+clause+' AND done=0',*args)['n'],
          'stages':[one(c,'SELECT count(*) n FROM leads WHERE '+clause+' AND stage=?',*args,s)['n'] for s in STAGES],
          'recent':allrows(c,'SELECT * FROM leads WHERE '+clause+' ORDER BY updated DESC,id DESC LIMIT 5',*args),
          'drafts':one(c,'SELECT count(*) n FROM drafts WHERE author=?',u['id'])['n'],
          'videos':one(c,"SELECT count(*) n FROM videos WHERE status='done' AND author=?",u['id'])['n'],
          'docs':len(documents.visible(c,u,metadata=True)),
          'pending':one(c,"SELECT count(*) n FROM jobs WHERE status='pending' AND (creator=? OR ?)",u['id'],int(u['role']=='admin'))['n']}
@app.get('/health')
def health():
    with db() as c:c.execute('SELECT 1')
    return {'ok':True,'app':'jianwei','version':release.VERSION}
@app.get('/')
def index():return FileResponse(BASE/'static'/'index.html')
app.mount('/static',StaticFiles(directory=BASE/'static'),name='static')
if __name__=='__main__':
    import uvicorn
    uvicorn.run(app,host='127.0.0.1',port=int(os.getenv('PORT','8765')),proxy_headers=False,access_log=False)

