from collections import defaultdict,deque
from threading import Lock
from fastapi import Depends,Request,APIRouter,Response
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from store import *

hasher=PasswordHasher()
router=APIRouter(prefix='/api')
guard=Lock()
attempts=defaultdict(deque)
cookie='flow_preview' if os.getenv('FLOW_PREVIEW')=='1' else 'flow_sid'
def throttle(key,limit,seconds):
    with guard:
        if len(attempts)>=4096:
            cutoff=now()-600
            for k in list(attempts):
                if not attempts[k] or attempts[k][-1]<cutoff:del attempts[k]
            if len(attempts)>=8192 and key not in attempts:fail('访问繁忙，请稍后再试',429)
        q=attempts[key]
        while q and q[0]<now()-seconds:q.popleft()
        if len(q)>=limit:fail('操作频繁，请稍后再试',429)
        q.append(now())
def password(b):
    p=b.get('password')
    if not isinstance(p,str) or not 10<=len(p)<=128 or not p.strip():fail('密码长度需在 10–128 位之间')
    return hasher.hash(p)
def digest(s):return hashlib.sha256(s.encode()).hexdigest()
def current(request:Request):
    with db() as c:
        u=one(c,'SELECT u.id,u.name,u.role FROM users u JOIN sessions s ON s.user=u.id WHERE s.token=? AND s.expires>? AND u.active=1',digest(request.cookies.get(cookie,'')),now())
    if not u:fail('请先登录',401)
    return u
def login_session(c,u,response):
    sid=secrets.token_urlsafe(32)
    c.execute('DELETE FROM sessions WHERE expires<=?',(now(),))
    c.execute('INSERT INTO sessions VALUES(?,?,?)',(digest(sid),u['id'],now()+43200))
    response.set_cookie(cookie,sid,max_age=43200,httponly=True,secure=os.getenv('COOKIE_SECURE')=='1',samesite='strict')
    log(c,u,'登录')
    return {'ok':True}

@router.get('/session')
def session(request:Request):
    with db() as c:
        setup=not one(c,'SELECT id FROM users LIMIT 1')
        result=dict(preview=os.getenv('FLOW_PREVIEW')=='1',setup=setup,require_code=setup and bool(os.getenv('SETUP_CODE')),org=setting(c,'org'),user=None)
        if not setup:
            try:u=current(request)
            except HTTPException:return result
            result.update(version=release.VERSION,release=release.LEVEL,user=u,users=allrows(c,'SELECT id,name,active,role FROM users ORDER BY id'),
                agent=setting(c,'agent'),goal=setting(c,'goal'),model=os.getenv('AI_MODEL') or '本地检索与规则',
                accounts=allrows(c,'SELECT * FROM accounts ORDER BY id'),
                channels=CHANNELS,stages=STAGES,
                config=dict(kf=os.getenv('WECOM_KF_ENABLED')=='1' and all(os.getenv(k) for k in ('WECOM_CORP_ID','WECOM_KF_SECRET','WECOM_KF_TOKEN','WECOM_KF_AES_KEY')),
                    contacts=bool(os.getenv('WECOM_CORP_ID') and os.getenv('WECOM_CONTACT_SECRET')),amap=bool(os.getenv('AMAP_KEY')),company=bool(os.getenv('COMPANY_SEARCH_URL') and os.getenv('COMPANY_SEARCH_TOKEN')),
                    social=bool(os.getenv('SOCIAL_SEARCH_URL') and os.getenv('SOCIAL_SEARCH_TOKEN')),
                    gateway=bool(os.getenv('DELIVERY_URL') and os.getenv('FLOW_WEBHOOK_SECRET')),
                    incoming=bool(os.getenv('FLOW_WEBHOOK_SECRET')),model=bool(os.getenv('AI_MODEL'))))
        return result

@router.post('/setup')
def setup(b:dict,request:Request,response:Response):
    throttle(('init',request.client.host),10,300)
    code=os.getenv('SETUP_CODE')
    if code:
        if not secrets.compare_digest(code.encode(),clean(b.get('code')).encode()):fail('初始化码不正确',403)
    elif request.client.host not in ['127.0.0.1','::1','testclient']:fail('请从服务器本机初始化，或设置 SETUP_CODE',403)
    with db(True) as c:
        if one(c,'SELECT id FROM users'):fail('已经完成初始化',409)
        setting_set(c,'org',clean(b.get('org'),60,True))
        c.execute("INSERT INTO users(name,password,role) VALUES(?,?,'admin')",(clean(b.get('name'),32,True),password(b)))
        return login_session(c,one(c,'SELECT * FROM users'),response)

@router.post('/login')
def login(b:dict,request:Request,response:Response):
    throttle(('login',request.client.host),15,300)
    name=clean(b.get('name'),32,True)
    with db() as c:u=one(c,'SELECT * FROM users WHERE name=? AND active=1',name)
    p=b.get('password')
    try:
        if not isinstance(p,str) or len(p)>128 or not u or not hasher.verify(u['password'],p):raise VerifyMismatchError
    except VerifyMismatchError:fail('账号或密码错误',401)
    with db(True) as c:
        if not one(c,'SELECT id FROM users WHERE id=? AND active=1 AND password=?',u['id'],u['password']):fail('请重新登录',401)
        return login_session(c,u,response)
@router.post('/logout')
def logout(request:Request,response:Response):
    with db(True) as c:c.execute('DELETE FROM sessions WHERE token=?',(digest(request.cookies.get(cookie,'')),))
    response.delete_cookie(cookie)
    return {'ok':True}

@router.put('/settings')
def settings(b:dict,u=Depends(current)):
    admin(u)
    with db(True) as c:
        for k in ['agent','goal','org']:setting_set(c,k,clean(b.get(k),60 if k=='org' else 1200,True))
        log(c,u,'修改组织与销售助手')
    return {'ok':True}
@router.post('/users')
def member(b:dict,u=Depends(current)):
    admin(u)
    with db(True) as c:
        name=clean(b.get('name'),32,True)
        if one(c,'SELECT id FROM users WHERE name=?',name):fail('成员名已存在')
        c.execute('INSERT INTO users(name,password,role) VALUES(?,?,?)',(name,password(b),choice(b.get('role'),['admin','sales'])))
        log(c,u,'创建成员',name)
    return {'ok':True}
@router.put('/users/{i}')
def update_member(i:int,b:dict,u=Depends(current)):
    with db(True) as c:
        r=get(c,'users',i)
        if i!=u['id']:admin(u)
        if 'active' in b:
            admin(u)
            if i==u['id']:fail('不能停用当前账号')
            c.execute('UPDATE users SET active=? WHERE id=?',(int(bool(b['active'])),i))
            if not b['active']:
                c.execute("UPDATE jobs SET status='cancelled',result='成员停用' WHERE creator=? AND status IN ('pending','queued','manual')",(i,))
                if release.LEVEL>=9:
                    c.execute("""UPDATE browser_publish_runs SET state='cancelled',detail='成员已停用',updated=?
                        WHERE state='planned' AND job IN (SELECT id FROM jobs WHERE creator=? AND status='cancelled')""",(now(),i))
        if 'password' in b:
            if i==u['id']:
                try:hasher.verify(r['password'],clean(b.get('old'),128,True))
                except VerifyMismatchError:fail('旧密码有误')
            c.execute('UPDATE users SET password=? WHERE id=?',(password(b),i))
        c.execute('DELETE FROM sessions WHERE user=?',(i,))
        log(c,u,'更新成员',i)
    return {'ok':True}
@router.get('/audit')
def audit(u=Depends(current)):
    admin(u)
    with db() as c:return allrows(c,'SELECT * FROM audit ORDER BY id DESC LIMIT 150')

