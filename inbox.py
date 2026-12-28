"""First-party chat widget. Only explicitly public FAQ excerpts may leave the team."""
from fastapi import APIRouter,Depends,Request
from fastapi.responses import FileResponse
from store import *
from security import current,throttle,digest
from crm import incoming, duplicate, requested_stop
from acquisition import _ACCOUNT, _PHONE
import crm_plus
import sales_assist

router=APIRouter()

@router.get('/api/sales/agents')
def sales_agents(u=Depends(current)):
    with db() as c:return sales_assist.catalog(c,u)

@router.post('/api/sales/agents')
def new_agent(b:dict,u=Depends(current)):
    with db(True) as c:return sales_assist.save_agent(c,u,b)

@router.put('/api/sales/agents/{i}')
def change_agent(i:int,b:dict,u=Depends(current)):
    with db(True) as c:return sales_assist.save_agent(c,u,b,i)

@router.delete('/api/sales/agents/{i}')
def delete_agent(i:int,u=Depends(current)):
    with db(True) as c:return sales_assist.remove_agent(c,u,i)

@router.post('/api/sales/agents/{i}/simulate')
def simulate(i:int,b:dict,u=Depends(current)):
    with db(True) as c:return sales_assist.simulate(c,u,i,b)

@router.put('/api/sales/site')
def choose_site_agent(b:dict,u=Depends(current)):
    with db(True) as c:return sales_assist.website_agent(c,u,b)

@router.get('/api/sales/clients/{i}')
def client_insights(i:int,u=Depends(current)):
    with db() as c:return sales_assist.customer_card(c,u,i)

@router.put('/api/sales/clients/{i}')
def client_assignment(i:int,b:dict,u=Depends(current)):
    with db(True) as c:return sales_assist.bind_agent(c,u,i,b)

@router.post('/api/sales/clients/{i}/task')
def client_followup(i:int,u=Depends(current)):
    with db(True) as c:return sales_assist.schedule(c,u,i)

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
        return dict(**status(c,x),handoff=x['handoff_reason'],
                    insight=sales_assist.insight(c,lead(c,u,x['lead'])))
@router.put('/api/inbox/{i}')
def takeover(i:int,b:dict,u=Depends(current)):
    with db(True) as c:
        by_id(c,u,i)
        if not isinstance(b.get('takeover'),bool):fail('请明确选择接待方式。')
        c.execute('UPDATE inbox SET takeover=?,handoff_reason=? WHERE id=?',
                  (int(b['takeover']),'工作人员主动接管' if b['takeover'] else '',i))
        c.execute('DELETE FROM chat_topics WHERE thread=?',(i,))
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

def register_contact(c, lead_id, text):
    """An unverified visitor cannot overwrite identity or join someone else's record."""
    r = get(c,'leads',lead_id)
    value = sales_assist.contact_text(text)
    if (r['permission']!='待确认' or crm_plus.invalid(c,lead_id) or
            requested_stop(value)):
        return
    phones = {crm_plus.normalize_phone(n) for n in _PHONE.findall(value)}
    accounts = set(_ACCOUNT.findall(value))
    if not phones and not accounts:
        return
    phone = next(iter(phones),'')
    account = next(iter(accounts),'')
    contacts = dict(phone=phone,channel_id=account)
    if (len(phones)>1 or len(accounts)>1 or duplicate(c,contacts,lead_id)
            or (phone and r['phone'] and r['phone']!=phone)
            or (phone and one(c, """SELECT 1 FROM crm_identities WHERE lead=?
                        AND channel IN ('短信','AI 外呼','人工电话') AND target!=?""",lead_id,phone))
            or (account and r['channel_id']!=account and not r['channel_id'].startswith('访客-'))
            or one(c, """SELECT 1 FROM crm_identities WHERE lead=? AND
                   (permission!='待确认' OR verified OR (channel='微信' AND ?!='' AND target!=?))""",
                   lead_id,account,account)):
        event(c,lead_id,'系统','留资待核实','访客同意登记本次留言中的联系方式。资料可能重复或存在冲突，未自动写入，请人工核实。')
        return
    if account and not one(c,"SELECT 1 FROM crm_identities WHERE lead=? AND channel='微信'",lead_id):
        crm_plus.set_identity(c,{'name':'官网访客'},r,dict(
            channel='微信',target=account,permission='待确认',scope='仅处理本次咨询'))
    c.execute('UPDATE leads SET phone=?,channel_id=? WHERE id=?',
              (phone or r['phone'],account or r['channel_id'],lead_id))
    event(c,lead_id,'官网访客','自愿留资','同意登记本条留言中的联系方式，仅处理本次咨询。身份待核实，未授予营销权限。')


@router.post('/api/chat')
def ask(request:Request,b:dict):
    import ipaddress
    client = request.client.host
    if os.getenv('FLOW_LOCAL_PROXY')=='1' and client=='127.0.0.1':
        try:
            client = str(ipaddress.ip_address(request.headers.get('X-JW-Visitor-IP','')))
        except ValueError:
            pass
    throttle(('visitor',client),24,60)
    text=clean(b.get('text'),1000,True)
    tok=request.headers.get('X-Visitor')
    with db(True) as c:
        if not info(c)['enabled']:fail('目前暂未开放在线咨询',403)
        if not tok:
            throttle(('newchat',client),12,600)
            if b.get('consent') is not True:fail('请先阅读并同意咨询记录说明')
            tok=secrets.token_urlsafe(32)
            nick=clean(b.get('name'),30) or '访客 '+secrets.token_hex(2)
            uid=one(c,"SELECT id FROM users WHERE active=1 AND role='admin' ORDER BY id LIMIT 1")['id']
            from crm_plus import next_owner,first_task
            uid=next_owner(c,uid)
            i=c.execute("""INSERT INTO leads(name,company,phone,city,source,note,channel_id,stage,owner,score,reason,created,updated)
               VALUES(?,'','','','官网咨询',?,?,'待联系',?,0,'待分析',?,?)""",(nick,text,'访客-'+secrets.token_hex(6),uid,now(),now())).lastrowid
            sales_assist.initial_agent(c,i)
            first_task(c,i,uid)
            event(c,i,'系统','官网咨询','访客同意保留本次咨询记录。未授予站外营销权限。')
            c.execute('INSERT INTO inbox(lead,visitor,name,updated) VALUES(?,?,?,?)',(i,digest(tok),nick,now()))
        x=by_visitor(c,tok)
        msg(c,x,'visitor',text)
        incoming(c,x['lead'],'官网访客','客户消息',text)
        if b.get('register_contact') is True:
            register_contact(c,x['lead'],text)
        if not x['takeover']:
            answer=sales_assist.public_reply(c,x['id'],text)
            if not answer:
                answer=sales_assist.WAITING
                c.execute('UPDATE inbox SET takeover=1 WHERE id=?',(x['id'],))
                c.execute('DELETE FROM chat_topics WHERE thread=?',(x['id'],))
                r=get(c,'leads',x['lead'])
                if not one(c,"SELECT 1 FROM tasks WHERE lead=? AND title=? AND done=0",x['lead'],'待人工接待 · '+x['name']):
                    task(c,'待人工接待 · '+x['name'],r['owner'],now()+900,x['lead'])
            msg(c,x,'ai',answer)
            event(c,x['lead'],'官网助手','自动接待',answer)
        return dict(token=tok,**status(c,get(c,'inbox',x['id'])))

