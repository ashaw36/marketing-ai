"""First-party chat widget. Only explicitly public FAQ excerpts may leave the team."""
from fastapi import APIRouter,Depends,Request
from fastapi.responses import FileResponse
from store import *
from security import current,throttle,digest
from crm import incoming
from intelligence import _retrieve,score_lead
import re

router=APIRouter()
def info(c):
    return dict(enabled=setting(c,'chat_enabled')=='1',welcome=setting(c,'welcome','您好！请告诉我想了解的产品和需求，也可以输入“转人工”。'),org=setting(c,'org'))
def status(c,thread):
    return {'takeover':bool(thread['takeover']),'messages':list(reversed(allrows(c,'SELECT role,text,created FROM messages WHERE thread=? ORDER BY id DESC LIMIT 150',thread['id'])))}
def by_id(c,u,i):
    x=get(c,'inbox',i)
    lead(c,u,x['lead'])
    return x
def by_visitor(c,tok):
    if not info(c)['enabled']:fail('目前暂未开放在线咨询',403)
    x=one(c,'SELECT * FROM inbox WHERE visitor=?',digest(clean(tok,120,True)))
    if not x:fail('访客会话已失效',401)
    return x
def msg(c,x,role,text):
    c.execute('INSERT INTO messages(thread,role,text,created) VALUES(?,?,?,?)',(x['id'],role,text,now()))
    c.execute('UPDATE inbox SET updated=?,unread=unread+? WHERE id=?',(now(),int(role=='visitor'),x['id']))

@router.get('/api/inbox')
def listing(u=Depends(current)):
    with db() as c:
        return dict(**info(c),agent=setting(c,'agent'),link='/chat',
            items=allrows(c,"""SELECT i.id,i.lead,i.name,i.unread,i.updated,i.takeover,
                (SELECT text FROM messages WHERE thread=i.id ORDER BY id DESC LIMIT 1) last
                FROM inbox i JOIN leads l ON l.id=i.lead WHERE (l.owner=? OR ?) ORDER BY i.updated DESC,i.id DESC LIMIT 500""",u['id'],int(u['role']=='admin')))
@router.put('/api/inbox')
def enable(b:dict,u=Depends(current)):
    admin(u)
    with db(True) as c:
        setting_set(c,'chat_enabled','1' if b.get('enabled') is True else '0')
        setting_set(c,'welcome',clean(b.get('welcome'),500,True))
        log(c,u,'开启在线咨询' if b.get('enabled') else '关闭在线咨询')
    return {'ok':True}
@router.get('/api/inbox/{i}')
def read(i:int,u=Depends(current)):
    with db(True) as c:
        x=by_id(c,u,i)
        if x['unread']:c.execute('UPDATE inbox SET unread=0 WHERE id=?',(i,))
        return status(c,x)
@router.put('/api/inbox/{i}')
def takeover(i:int,b:dict,u=Depends(current)):
    with db(True) as c:
        by_id(c,u,i)
        c.execute('UPDATE inbox SET takeover=? WHERE id=?',(int(bool(b.get('takeover'))),i))
        log(c,u,'切换人工接待',i)
    return {'ok':True}
@router.post('/api/inbox/{i}')
def reply(i:int,b:dict,u=Depends(current)):
    with db(True) as c:
        x=by_id(c,u,i)
        if not x['takeover']:fail('请先接管会话')
        text=clean(b.get('text'),3000,True)
        msg(c,x,'staff',text)
        event(c,x['lead'],u['name'],'已人工回复',text)
        log(c,u,'客服回复',i)
    return {'ok':True}

@router.get('/chat')
def chat():return FileResponse(BASE/'static'/'chat.html')
@router.get('/api/chat')
def public(request:Request):
    with db() as c:
        b=info(c)
        tok=request.headers.get('X-Visitor')
        if tok and b['enabled']:b.update(status(c,by_visitor(c,tok)))
        return b

@router.post('/api/chat')
def ask(request:Request,b:dict):
    throttle(('visitor',request.client.host),24,60)
    text=clean(b.get('text'),1000,True)
    tok=request.headers.get('X-Visitor')
    with db(True) as c:
        if not info(c)['enabled']:fail('目前暂未开放在线咨询',403)
        if not tok:
            throttle(('newchat',request.client.host),12,600)
            if b.get('consent') is not True:fail('请先阅读并同意咨询记录说明')
            tok=secrets.token_urlsafe(32)
            nick=clean(b.get('name'),30) or '访客 '+secrets.token_hex(2)
            uid=one(c,"SELECT id FROM users WHERE active=1 AND role='admin' ORDER BY id LIMIT 1")['id']
            i=c.execute("""INSERT INTO leads(name,company,phone,city,source,note,channel_id,stage,owner,score,reason,created,updated)
               VALUES(?,'','','','官网咨询',?,?,'待联系',?,0,'待分析',?,?)""",(nick,text,'访客-'+secrets.token_hex(6),uid,now(),now())).lastrowid
            event(c,i,'系统','官网咨询','访客同意保留本次咨询记录。未授予站外营销权限。')
            c.execute('INSERT INTO inbox(lead,visitor,name,updated) VALUES(?,?,?,?)',(i,digest(tok),nick,now()))
        x=by_visitor(c,tok)
        msg(c,x,'visitor',text)
        incoming(c,x['lead'],'官网访客','客户消息',text)
        if not x['takeover']:
            if re.search('转人工|人工客服|真人|投诉|退订|联系我|别再联系',text):
                refs=[]
            else:
                docs=allrows(c,"SELECT id,title,body FROM docs WHERE category='公开客服'")
                refs=_retrieve(text,docs)
            if refs:
                answer='根据《'+refs[0]['title']+'》\n'+refs[0]['snippet']+'\n\n还有其他问题可以继续留言，或输入“转人工”。'
            else:
                answer='已记录您的问题，等待工作人员接手。您可以在本页查看后续回复。'
                c.execute('UPDATE inbox SET takeover=1 WHERE id=?',(x['id'],))
                r=get(c,'leads',x['lead'])
                task(c,'待人工接待 · '+x['name'],r['owner'],now()+900,x['lead'])
            msg(c,x,'ai',answer)
            event(c,x['lead'],'官网助手','自动接待',answer)
        return dict(token=tok,**status(c,get(c,'inbox',x['id'])))

