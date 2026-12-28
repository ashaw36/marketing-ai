"""Durable, reviewed delivery queue. A timeout never triggers a blind resend."""
from fastapi import APIRouter,Depends,Request
import hmac
from urllib.parse import urlparse
import httpx
import crm_plus
from store import *
from crm import incoming
from security import current
from studio import video_path

router=APIRouter(prefix='/api')
def signature(ts,body):
    secret=os.getenv('FLOW_WEBHOOK_SECRET','')
    if len(secret)<32:fail('请为回执服务设置至少 32 位独立密钥',503)
    return hmac.new(secret.encode(),str(ts).encode()+b'.'+body,hashlib.sha256).hexdigest()
def prepared():
    addr=urlparse(os.getenv('DELIVERY_URL',''))
    return bool(addr.hostname and not addr.username and (addr.scheme=='https' or (addr.scheme=='http' and addr.hostname in ('127.0.0.1','localhost'))) and len(os.getenv('FLOW_WEBHOOK_SECRET',''))>=32)

def route(c,a,kind="publish"):
    if release.LEVEL>=4 and kind=='publish' and a['channel']=='抖音':
        import publishing
        link=publishing.binding(c,a['id'])
        if link:return '抖音直连' if publishing.token(link) else ''
    if release.LEVEL>=5 and a['channel'] in ('短信','AI 外呼') and a['remote_id']=='twilio:main':
        import nurture
        return 'Twilio' if nurture.prepared(a['channel'],a) else ''
    return '网关' if prepared() else ''

@router.post('/accounts')
def new_account(b:dict,u=Depends(current)):
    admin(u)
    with db(True) as c:
        try:
            i=c.execute('INSERT INTO accounts(channel,name,remote_id) VALUES(?,?,?)',(choice(b.get('channel'),CHANNELS),clean(b.get('name'),80,True),clean(b.get('remote_id'),160,True))).lastrowid
        except sqlite3.IntegrityError:fail('该渠道账号已存在')
        log(c,u,'登记渠道账号',i)
    return {'id':i}
@router.get('/jobs')
def jobs(u=Depends(current)):
    with db() as c:
        where,params=('1',[]) if u['role']=='admin' else ('j.creator=? AND (j.lead IS NULL OR l.owner=?)',[u['id'],u['id']])
        rows=allrows(c,f"""SELECT j.*,a.channel,a.name account_name, coalesce(nullif(l.company,''),nullif(l.name,''),l.channel_id) customer,
            ci.scope consent_scope, ci.expires consent_expires, ci.permission consent_state
            FROM jobs j JOIN accounts a ON a.id=j.account LEFT JOIN leads l ON j.lead=l.id
            LEFT JOIN crm_identities ci ON ci.lead=j.lead AND ci.channel=a.channel AND ci.target=j.sent_to
            WHERE {where}
            ORDER BY j.id DESC LIMIT 500""",*params)
        routes={}
        for row in rows:
            key=(row['account'],row['kind'])
            if key not in routes:routes[key]=route(c,get(c,'accounts',key[0]),key[1])
            row['route']=routes[key]
        return rows

@router.post('/jobs')
def create_jobs(b:dict,u=Depends(current)):
    kind=choice(b.get('kind'),['publish','contact','avatar'])
    title=clean(b.get('title'),500,True)
    body=clean(b.get('body'),20000,True)
    accounts=b.get('accounts')
    leads=b.get('leads') if kind=='contact' else [None]
    if not isinstance(accounts,list) or not isinstance(leads,list) or not accounts or not leads or len(accounts)*len(leads)>200:fail('请选中目标，单批最多 200 项')
    accounts=list(dict.fromkeys(number(x) for x in accounts))
    if kind=='contact':
        if len(accounts)!=1:fail('每组触达仅可指定一个账号')
        leads=list(dict.fromkeys(number(x) for x in leads))
    due=number(b.get('due') or now(),1,now()+2*365*86400)
    video_id=b.get('video_id') or None
    result=[]
    with db(True) as c:
        if video_id:
            v=get(c,'videos',video_id)
            check_owner(u,v['author'])
            if v['status']!='done':fail('成片未就绪')
            import avatars
            avatars.check_publish(c,video_id)
        for a in accounts:
            account=get(c,'accounts',a)
            if kind=='avatar' and account['channel']!='数字人':fail('请选择数字人服务账号')
            if kind=='publish' and account['channel'] in ('短信','AI 外呼','数字人'):fail('该账号不支持发布')
            if kind=='contact' and account['channel'] in ('朋友圈','数字人'):fail('该账号不支持客户触达')
            for i in leads:
                target=''
                if i:
                    customer=lead(c,u,i)
                    target=crm_plus.resolve_target(c,customer,account['channel'],due,a)
                    versions=b.get('versions')
                    if versions is not None and (not isinstance(versions,dict) or versions.get(str(i))!=customer['version']):
                        fail('客户资料已变化，请重新选择并核对授权',409)
                result.append(submit(c,u,kind,a,i,title,body,due,target,video_id))
        log(c,u,'提交审核',len(result))
    return {'ids':result}

def submit(c,u,kind,account,lead_id,title,body,due,target,video_id=None):
    """Enqueue a validated, immutable draft in the caller's write transaction."""
    return c.execute("""INSERT INTO jobs(key,kind,account,lead,title,body,video_id,status,creator,due,created,sent_to)
        VALUES(?,?,?,?,?,?,?,'pending',?,?,?,?)""",(secrets.token_hex(16),kind,account,lead_id,title,body,
        video_id,u['id'],due,now(),target)).lastrowid

def verify_job(c,j):
    if j['video_id']:
        import avatars
        avatars.check_publish(c,j['video_id'])
    if not get(c,'users',j['creator'])['active']:fail('创建人已停用')
    if release.LEVEL>=5:
        import nurture
        nurture.verify_job(c,j)
    if j['lead']:
        r=get(c,'leads',j['lead'])
        channel=get(c,'accounts',j['account'])['channel']
        if crm_plus.resolve_target(c,r,channel,j['due'],j['account'])!=j['sent_to']:fail('联系信息已变更')

@router.post('/jobs/review')
def review(b:dict,u=Depends(current)):
    action=choice(b.get('action'),['approve','manual','cancel','complete','archive'])
    ids=b.get('ids')
    if not isinstance(ids,list) or not 1<=len(ids)<=200:fail('请选择 1–200 项任务')
    if action!='cancel':admin(u)
    with db(True) as c:
        for i in ids:
            j=get(c,'jobs',i)
            if action=='cancel':
                check_owner(u,j['creator'])
                if j['status'] not in ('pending','queued','manual'):fail('该任务无法撤回')
                status,msg='cancelled','已取消'
            elif action=='archive':
                if j['status']!='uncertain':fail('仅可归档待核实的任务')
                status='cancelled'
                msg=j['result']+' · 核实未执行 '+clean(b.get('result'),1000,True)
                if j['lead']:event(c,j['lead'],u['name'],'人工核实',msg)
            elif action=='complete':
                if j['status'] not in ('manual','uncertain'):fail('请先转为人工处理')
                if j['status']=='manual':verify_job(c,j)
                status,msg='completed',clean(b.get('result'),1000,True)
                if j['result'].startswith('升级前状态'):
                    msg=j['result']+' · 核实结果 '+msg
            else:
                if j['status']!='pending':fail('任务状态已变化，请刷新后重试')
                verify_job(c,j)
                if action=='approve':
                    if not route(c,get(c,'accounts',j['account']),j['kind']):fail('未配置可用的投递渠道，请选择人工处理')
                    if release.LEVEL>=4 and j['kind']=='publish':
                        import publishing
                        publishing.verify_job(c,j)
                    status,msg='queued','等待到期提交'
                else:status,msg='manual','等待人工执行'
            c.execute('UPDATE jobs SET status=?,result=? WHERE id=?',(status,msg,i))
            if release.LEVEL>=9 and j['kind']=='publish' and status!='manual':
                import browser_publish
                browser_publish.retire_plan(c,j['id'])
            if j['lead'] and status=='completed':
                kind='人工核实' if j['status']=='uncertain' else '已人工回复'
                event(c,j['lead'],u['name'],kind,j['body']+'\n'+msg)
            log(c,u,'渠道任务 '+status,i)
    return {'ok':True}

def tick():
    with db() as c:expired=crm_plus.expired(c)
    if expired:
        with db(True) as c:crm_plus.retire_expired(c)
    with db() as c:
        if not one(c,"SELECT id FROM jobs WHERE status='queued' AND due<=? LIMIT 1",now()):return
    with db(True) as c:
        j=one(c,"SELECT * FROM jobs WHERE status='queued' AND due<=? ORDER BY due,id LIMIT 1",now())
        if not j:return
        try:
            verify_job(c,j)
            if release.LEVEL>=4 and j['kind']=='publish':
                import publishing
                publishing.verify_job(c,j)
            if not route(c,get(c,'accounts',j['account']),j['kind']):fail('渠道配置失效，未投递')
        except HTTPException as e:
            c.execute("UPDATE jobs SET status='cancelled',result=? WHERE id=?",(str(e.detail)[:260],j['id']))
            return
        a=get(c,'accounts',j['account'])
        c.execute("UPDATE jobs SET status='sending',tries=tries+1 WHERE id=?",(j['id'],))
    status,msg='uncertain','渠道未确认，请人工核对，不会自动重复发送'
    try:
        payload=dict(job_id=j['key'],kind=j['kind'],channel=a['channel'],account=a['remote_id'],target=j['sent_to'],
            title=j['title'],body=j['body'],has_video=bool(j['video_id']))
        direct=None
        if release.LEVEL>=4 and j['kind']=='publish':
            import publishing
            direct=publishing.dispatch(j,a,payload)
        if release.LEVEL>=5 and direct is None:
            import nurture
            direct=nurture.dispatch(j,a,payload)
        status,msg=direct if direct is not None else gateway(j,payload)
    except (httpx.HTTPError,ValueError,AttributeError,OSError,HTTPException,KeyError):pass
    with db(True) as c:
        c.execute("UPDATE jobs SET status=?,result=? WHERE id=? AND status='sending'",(status,msg,j['id']))
        log(c,'系统','渠道提交 '+status,j['id'])

def gateway(j,payload):
        status,msg='uncertain','渠道未确认，请人工核对，不会自动重复发送'
        data=json.dumps(payload,ensure_ascii=False,separators=(',',':')).encode()
        ts=str(now())
        headers={'X-Flow-Time':ts,'X-Flow-Signature':signature(ts,data),'Idempotency-Key':j['key']}
        with httpx.Client(timeout=60,trust_env=False) as client:
            if j['video_id']:
                with video_path(j['video_id']).open('rb') as f:
                    r=client.post(os.environ['DELIVERY_URL'],files={'payload':(None,data,'application/json'),'media':('video.mp4',f,'video/mp4')},headers=headers)
            else:
                r=client.post(os.environ['DELIVERY_URL'],content=data,headers={**headers,'Content-Type':'application/json'})
        if r.status_code in (200,201,202) and r.json().get('accepted') is True:
            status,msg='accepted','网关已接收，等待最终回执'
        elif 400<=r.status_code<500:status,msg='failed',f'网关拒绝请求（HTTP {r.status_code}）'
        return status,msg

@router.post('/webhook')
async def webhook(request:Request):
    data=await request.body()
    if len(data)>65536:fail('回执过长',413)
    ts=number(request.headers.get('X-Flow-Time'))
    if abs(now()-ts)>300 or not hmac.compare_digest(signature(ts,data).encode(),request.headers.get('X-Flow-Signature','').encode()):fail('回执校验失败',403)
    try:b=json.loads(data)
    except Exception:fail('回执格式无效')
    if not isinstance(b,dict):fail('回执格式无效')
    receipt=clean(b.get('event_id'),140,True)
    kind=choice(b.get('type'),['delivered','failed','reply','call','unsubscribe'])
    msg=clean(b.get('text'),16000,kind in ('reply','call','failed'))
    with db(True) as c:
        if not c.execute('INSERT OR IGNORE INTO receipts VALUES(?,?)',(receipt,now())).rowcount:return {'duplicate':True}
        j=one(c,'SELECT * FROM jobs WHERE key=?',clean(b.get('job_id'),64,True))
        if not j or not j['tries']:fail('未找到渠道请求',404)
        if release.LEVEL>=9 and j['kind']=='publish' and one(c,
                "SELECT 1 FROM browser_publish_runs WHERE job=? AND confirmed=1",j['id']):
            fail('浏览器发布需要人工核实，不能用网关回执确认',409)
        if kind in ('delivered','failed'):
            if j['status'] not in ('sending','accepted','uncertain'):fail('回执状态冲突',409)
            c.execute('UPDATE jobs SET status=?,result=? WHERE id=?',(kind,msg[:500] or '渠道确认成功',j['id']))
            if j['lead'] and kind=='delivered':event(c,j['lead'],get(c,'accounts',j['account'])['channel'],'渠道送达',j['body'])
        elif j['lead']:
            channel=get(c,'accounts',j['account'])['channel']
            incoming(c,j['lead'],channel,'通话记录' if kind=='call' else '客户消息','退订' if kind=='unsubscribe' else msg)
            if release.LEVEL>=10 and kind=='reply' and b.get('can_store_contact') is True:
                import growth
                growth.capture_contact(c,j['lead'],msg)
        else:fail('此任务无关联客户')
        log(c,'渠道','回执 '+kind,j['id'])
    return {'ok':True}

