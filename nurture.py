"""Time bounded customer follow-up plans. External contact always needs another approval."""
import json
import logging
import secrets
import tempfile
from datetime import date
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException, UploadFile
import crm
import crm_plus
import intelligence
import nurture_twilio
from security import current, throttle
from store import (STAGES, admin, allrows, check_owner, choice, clean, db, event, fail, get,
                   lead, log, now, number, one, task)

router = APIRouter(prefix='/api/nurture')
router.include_router(nurture_twilio.router)
dispatch = nurture_twilio.dispatch
prepared = nurture_twilio.prepared
DAY = 86400
MAX_BATCH = 200
ACTIVE = ('pending','active','paused')
KINDS = ('客户消息','短信回复','来电','通话记录')
BASE = """SELECT l.*,p.group_name,p.tags,p.won_at,p.deal_cents,u.name seller,u.active seller_active,
          EXISTS(SELECT 1 FROM crm_pool WHERE lead=l.id) pooled
          FROM leads l JOIN users u ON u.id=l.owner LEFT JOIN crm_profiles p ON p.lead=l.id """


def migrate(c):
    for sql in (
        """CREATE TABLE IF NOT EXISTS nurture_plans(
            id INTEGER PRIMARY KEY AUTOINCREMENT, creator INTEGER NOT NULL REFERENCES users(id),
            title TEXT NOT NULL, body TEXT NOT NULL, account INTEGER REFERENCES accounts(id),
            criteria TEXT NOT NULL, starts INTEGER NOT NULL, ends INTEGER NOT NULL, days INTEGER NOT NULL,
            rounds INTEGER NOT NULL, created INTEGER NOT NULL, status TEXT NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS nurture_targets(
            plan INTEGER NOT NULL REFERENCES nurture_plans(id) ON DELETE CASCADE,
            lead INTEGER NOT NULL REFERENCES leads(id) ON DELETE CASCADE, owner INTEGER NOT NULL,
            stage TEXT NOT NULL, anchor INTEGER NOT NULL, won INTEGER, consent TEXT NOT NULL,
            step INTEGER NOT NULL DEFAULT 0,due INTEGER NOT NULL,state TEXT NOT NULL DEFAULT 'ready',
            reason TEXT NOT NULL DEFAULT '',job INTEGER REFERENCES jobs(id) ON DELETE SET NULL,
            reminder INTEGER REFERENCES tasks(id) ON DELETE SET NULL, PRIMARY KEY(plan,lead))""",
        "CREATE INDEX IF NOT EXISTS nurture_due ON nurture_targets(state,due)",
        "CREATE INDEX IF NOT EXISTS nurture_job ON nurture_targets(job) WHERE job IS NOT NULL",
        """CREATE TABLE IF NOT EXISTS nurture_costs(
            id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT NOT NULL, owner INTEGER NOT NULL REFERENCES users(id),
            spent INTEGER NOT NULL, cents INTEGER NOT NULL, note TEXT NOT NULL, creator INTEGER NOT NULL REFERENCES users(id))""",
        "CREATE INDEX IF NOT EXISTS nurture_spent ON nurture_costs(spent,owner,source)",
        """CREATE TABLE IF NOT EXISTS nurture_calls(
            id INTEGER PRIMARY KEY AUTOINCREMENT, lead INTEGER NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
            author TEXT NOT NULL, created INTEGER NOT NULL, kind TEXT NOT NULL, summary TEXT NOT NULL,
            token TEXT NOT NULL UNIQUE)""",
    ):
        c.execute(sql)
    nurture_twilio.migrate(c)


def _day(s):
    try:
        d = date.fromisoformat(s)
    except (TypeError,ValueError):
        fail('请填写有效日期')
    return (d-date(1970,1,1)).days*DAY - 28800


def _plan(c, b):
    start = number(b.get('starts'), now()-600, now()+366*DAY)
    end = number(b.get('ends'),max(start,now())+1,start+366*DAY)
    days = number(b.get('days'),1,180)
    rounds = number(b.get('rounds'),1,12)
    if start+(rounds-1)*days*DAY>=end:
        fail('结束时间需晚于最后一轮预计执行时间')
    account = number(b.get('account')) if b.get('account') else None
    channel = get(c,'accounts',account)['channel'] if account else ''
    if channel:
        choice(channel,crm_plus.CONTACT_CHANNELS)
    criteria = dict(stage=choice(b.get('stage',''),['',*STAGES]),tag=clean(b.get('tag'),30),
                    group=clean(b.get('group'),40),source=clean(b.get('source'),300),
                    owner=number(b.get('owner') or 0,0),minimum=number(b.get('minimum',0),0,100),
                    repurchase=number(b.get('repurchase',0),0,3650))
    if criteria['repurchase'] and criteria['stage'] not in ('已成交',''):
        fail('复购条件仅适用已成交客户')
    return dict(title=clean(b.get('title'),100,True),body=clean(b.get('body'),1000,True),
                criteria=criteria,starts=start,ends=end,days=days,rounds=rounds,account=account,channel=channel)


def _eligible(c, p, r, due):
    f=p['criteria']
    if crm_plus.invalid(c,r['id']):
        fail('客户已标记无效')
    if r['pooled'] or not r['seller_active'] or r['permission']=='已拒绝':
        fail('公海、负责人已停用或客户已退订')
    if (r['score']<f['minimum'] or (f['owner'] and f['owner']!=r['owner']) or
        (f['tag'] and f['tag'] not in json.loads(r['tags'] or '[]')) or
        (f['stage'] and f['stage']!=r['stage']) or (f['source'] and f['source']!=r['source']) or
        (f['group'] and f['group']!=r['group_name'])):
        fail('不再符合分群条件')
    if f['repurchase'] and (r['stage']!='已成交' or not r['won_at'] or r['won_at']+f['repurchase']*DAY>due):
        fail('未到复购期')
    if not p['channel']:
        return {}
    target=crm_plus.resolve_target(c,r,p['channel'],due,p['account'])
    return one(c,"""SELECT target, scope, expires, updated FROM crm_identities
                 WHERE lead=? AND channel=? AND target=?""",r['id'],p['channel'],target)


def _row(c, i):
    return one(c,BASE+' WHERE l.id=?',i)


def _view(r, grant):
    return dict(id=r['id'], version=r['version'], name=r['company'] or r['name'] or ('客户 #'+str(r['id'])),
                source=r['source'],owner=r['seller'],stage=r['stage'],score=r['score'],
                scope=grant.get('scope'),expires=grant.get('expires'))


@router.post('/preview')
def preview(b:dict,u=Depends(current)):
    with db() as c:
        p=_plan(c,b)
        where,args=crm.visible(u,'l.')
        if 'ids' in b:
            ids=b['ids']
            if not isinstance(ids,list) or not 1<=len(ids)<=MAX_BATCH or not p['account']:
                fail('请指定回访账号并选择 1–200 位客户')
            rows,excluded=[],[]
            for i in dict.fromkeys(number(v) for v in ids):
                r=_row(c,i)
                if not r:fail('客户已删除，请重新选择',409)
                check_owner(u,r['owner'])
                try:
                    grant=_eligible(c,p,r,p['starts'])
                    _eligible(c,p,r,p['starts']+(p['rounds']-1)*p['days']*DAY)
                except HTTPException as err:
                    excluded.append(dict(id=i,name=_view(r,{})['name'],reason=err.detail))
                else:
                    rows.append(_view(r,grant))
            return dict(items=rows,excluded=excluded,more=False)
        rows=[]
        for record in c.execute(BASE+' WHERE '+where+' ORDER BY l.id DESC',args):
            r=dict(record)
            try:
                grant=_eligible(c,p,r,p['starts'])
            except HTTPException:
                continue
            rows.append(_view(r,grant))
            if len(rows)>MAX_BATCH:
                break
        return {'items':rows[:MAX_BATCH], 'more':len(rows)>MAX_BATCH}


@router.post('/plans')
def create(b:dict,u=Depends(current)):
    throttle(('plan',u['id']),20,60)
    picks=b.get('picks')
    if not isinstance(picks,list) or not 1<=len(picks)<=MAX_BATCH or not all(isinstance(x,dict) for x in picks):
        fail('请选择 1–200 位客户')
    with db(True) as c:
        p=_plan(c,b)
        i=c.execute("""INSERT INTO nurture_plans(creator,title,body,account,criteria,starts,ends,days,rounds,created,status)
                     VALUES(?,?,?,?,?,?,?,?,?,?,'pending')""",(u['id'],p['title'],p['body'],p['account'],
                     json.dumps(p['criteria'],ensure_ascii=False),p['starts'],p['ends'],p['days'],p['rounds'],now())).lastrowid
        ids=set()
        for pick in picks:
            lid=number(pick.get('id'))
            if lid in ids:
                fail('请勿重复选择同一客户')
            ids.add(lid)
            r=_row(c,lid)
            if not r or r['version']!=pick.get('version'):
                fail('名单已变化，请重新预览',409)
            check_owner(u,r['owner'])
            grant=_eligible(c,p,r,p['starts'])
            if b.get('ids') is not None:
                _eligible(c,p,r,p['starts']+(p['rounds']-1)*p['days']*DAY)
            anchor=one(c,'SELECT coalesce(max(id),0) n FROM events WHERE lead=?',lid)['n']
            c.execute("""INSERT INTO nurture_targets(plan,lead,owner,stage,anchor,won,consent,due)
                         VALUES(?,?,?,?,?,?,?,?)""",(i,lid,r['owner'],r['stage'],anchor,r['won_at'],
                         json.dumps(grant,sort_keys=True),p['starts']))
        log(c,u,'提交运营计划',i)
        return {'id':i}


def _load(c,i):
    p=get(c,'nurture_plans',i)
    p['channel']=get(c,'accounts',p['account'])['channel'] if p['account'] else ''
    p['criteria']=json.loads(p['criteria'])
    return p


@router.get('/plans')
def plans(u=Depends(current)):
    with db() as c:
        return allrows(c,"""SELECT p.*,a.channel,a.name account_name,u.name creator_name,
            (SELECT count(*) FROM nurture_targets t WHERE t.plan=p.id) total,
            (SELECT count(*) FROM nurture_targets t WHERE t.plan=p.id AND t.state IN ('ready','hold')) remain,
            (SELECT count(*) FROM nurture_targets t WHERE t.plan=p.id AND t.state='done') completed
            FROM nurture_plans p JOIN users u ON u.id=p.creator LEFT JOIN accounts a ON a.id=p.account
            WHERE p.creator=? OR ? ORDER BY p.id DESC LIMIT 100""",u['id'],int(u['role']=='admin'))


@router.get('/plans/{i}')
def targets(i:int,u=Depends(current)):
    with db() as c:
        p=_load(c,i)
        check_owner(u,p['creator'])
        where,args=crm.visible(u,'l.')
        return dict(plan=p,items=allrows(c,"""SELECT t.lead id, t.step,t.state,t.reason,t.due,
              coalesce(nullif(l.company,''),nullif(l.name,''),'客户 #' || l.id) name,
              u.name owner,j.status delivery,t.reminder,ci.scope,ci.expires
              FROM nurture_targets t JOIN leads l ON l.id=t.lead JOIN users u ON u.id=l.owner
              LEFT JOIN jobs j ON j.id=t.job LEFT JOIN crm_identities ci ON ci.lead=t.lead AND ci.channel=?
              WHERE t.plan=? AND """+where+' ORDER BY t.lead',p['channel'],i,*args))


def _valid(c,p,t):
    if p['status']!='active' or p['ends']<=now():
        fail('计划已暂停或已到期')
    if not get(c,'users',p['creator'])['active']:
        fail('计划创建人已停用')
    r=_row(c,t['lead'])
    if r['owner']!=t['owner'] or r['stage']!=t['stage'] or r['won_at']!=t['won']:
        fail('负责人、销售阶段或最近成交已变化')
    if one(c,"SELECT id FROM events WHERE lead=? AND id>? AND kind IN (?,?,?,?)",t['lead'],t['anchor'],*KINDS):
        fail('客户已回复或已通话')
    grant=_eligible(c,p,r,max(t['due'],now()))
    if json.dumps(grant,sort_keys=True)!=t['consent']:
        fail('渠道授权内容已变化')
    return r,grant


def verify_job(c,j):
    if not j['lead']:
        return
    a=get(c,'accounts',j['account'])
    if a['remote_id']=='twilio:main' and a['channel'] in ('短信','AI 外呼'):
        if not prepared(a['channel']):
            fail('该账号需要已配置的 Twilio 服务')
        nurture_twilio.validate(j,a)
    t=one(c,"SELECT * FROM nurture_targets WHERE job=?",j['id'])
    if t:
        _valid(c,_load(c,t['plan']),t)


def _stop(c,t,reason):
    if t['job']:
        c.execute("""UPDATE jobs SET status='cancelled',result=? WHERE id=?
                  AND status IN ('pending','manual','queued')""",(reason,t['job']))
    c.execute("UPDATE nurture_targets SET state='stopped',reason=? WHERE lead=? AND plan=?",
              (reason,t['lead'],t['plan']))


def _advance(c,p,t):
    try:
        r,grant=_valid(c,p,t)
    except HTTPException as ex:
        _stop(c,t,str(ex.detail))
        return
    if t['state']=='hold':
        if t['job']:
            status=get(c,'jobs',t['job'])['status']
            if status in ('cancelled','failed','uncertain'):
                _stop(c,t,'上轮任务未确认成功，停止后续触达')
                return
            ready=status in ('delivered','completed')
        else:
            ready=t['reminder'] and get(c,'tasks',t['reminder'])['done']
        if not ready:
            c.execute('UPDATE nurture_targets SET due=? WHERE plan=? AND lead=?',(now()+60,p['id'],r['id']))
            return
        due=now()+p['days']*DAY
        state='done' if t['step']>=p['rounds'] or due>=p['ends'] else 'ready'
        c.execute('UPDATE nurture_targets SET state=?,due=? WHERE plan=? AND lead=?',(state,due,p['id'],r['id']))
        return
    job=reminder=None
    if p['account']:
        job=c.execute("""INSERT INTO jobs(key,kind,account,lead,title,body,status,creator,due,created,sent_to)
                   VALUES(?,'contact',?,?,?,?,'pending',?,?,?,?)""",
                   (secrets.token_hex(16),p['account'],r['id'],p['title'],p['body'],p['creator'],now(),now(),grant['target'])).lastrowid
    else:
        reminder=task(c,'回访提醒 · '+p['title'],r['owner'],now()+3600,r['id'])
        event(c,r['id'],'运营计划','回访提示',p['body'])
    c.execute("""UPDATE nurture_targets SET step=step+1,job=?,reminder=?,state='hold',due=?
                  WHERE lead=? AND plan=?""",(job,reminder,now()+30,r['id'],p['id']))


def _tick(c,i):
    p=_load(c,i)
    if p['status']!='active':
        return
    for t in allrows(c,"""SELECT * FROM nurture_targets WHERE plan=? AND state IN ('ready','hold')
                     AND (due<=? OR ?<=?) ORDER BY due,lead LIMIT 100""",i,now(),p['ends'],now()):
        _advance(c,p,t)
    if not one(c,"SELECT 1 FROM nurture_targets WHERE plan=? AND state IN ('ready','hold')",i):
        c.execute("UPDATE nurture_plans SET status='finished' WHERE id=?",(i,))


@router.post('/plans/{i}/{action}')
def act(i:int,action:str,u=Depends(current)):
    with db(True) as c:
        p=_load(c,i)
        check_owner(u,p['creator'])
        if action in ('pause','end'):
            if p['status'] not in ACTIVE or action=='pause' and p['status']!='active':
                fail('计划状态已变化',409)
            state='paused' if action=='pause' else 'finished'
            for t in allrows(c,"SELECT * FROM nurture_targets WHERE plan=? AND state IN ('ready','hold')",i):
                if action=='end' or t['job'] and get(c,'jobs',t['job'])['status'] in ('pending','manual','queued'):
                    _stop(c,t,'计划已暂停或结束，请复核后重新安排')
        elif action in ('approve','resume'):
            admin(u)
            if (action=='approve' and p['status']!='pending') or (action=='resume' and p['status']!='paused'):
                fail('计划状态已变化',409)
            if p['ends']<=now():
                fail('计划已到期')
            state='active'
        elif action=='run':
            admin(u)
            if p['status']!='active':
                fail('请先审核并启用计划')
            _tick(c,i)
            return {'ok':True}
        else:
            fail('不支持的操作')
        c.execute("UPDATE nurture_plans SET status=? WHERE id=?",(state,i))
        log(c,u,'运营计划 '+action,i)
        if state=='active':
            _tick(c,i)
        return {'ok':True}


def tick():
    with db() as c:
        due=allrows(c,"""SELECT p.id FROM nurture_plans p WHERE p.status='active'
               AND (p.ends<=? OR EXISTS(SELECT 1 FROM nurture_targets t WHERE t.plan=p.id
               AND t.state IN ('ready','hold') AND t.due<=?)) ORDER BY p.ends LIMIT 10""",now(),now())
    for p in due:
        with db(True) as c:
            _tick(c,p['id'])


def worker(stop):
    while not stop.wait(15):
        try:
            tick()
        except Exception as ex:
            logging.error('Follow-up scheduler issue: %s',type(ex).__name__)


def capture(c, i, author, kind, body, handoff, token):
    prior=one(c,'SELECT id,lead FROM nurture_calls WHERE token=?',token)
    if prior:
        if prior['lead']!=i:
            fail('该请求已处理',409)
        return {'id':prior['id'],'duplicate':True}
    crm.incoming(c,i,author,'通话记录',body)
    r=_row(c,i)
    refused=r['permission']=='已拒绝'
    summary=intelligence._call(body)
    ticket=None
    if handoff and not refused and not r['pooled'] and r['seller_active']:
        ticket=task(c,'通话转人工 · 核实客户诉求及处理结果',r['owner'],now()+1800,i)
    oid=c.execute("""INSERT INTO nurture_calls(lead,author,created,kind,summary,token) VALUES(?,?,?,?,?,?)""",
                  (i,author,now(),kind,summary,token)).lastrowid
    event(c,i,author,'通话摘要',summary)
    log(c,author,'通话入档'+('并转人工' if ticket else ''),oid)
    return {'id':oid,'summary':summary,'task':ticket,'refused':refused}


@router.post('/calls')
def save_call(b:dict,u=Depends(current)):
    i=number(b.get('lead'))
    kind=choice(b.get('kind'),['客户来电','人工回访','录音转写'])
    body=clean(b.get('text'),16000,True)
    token='manual:'+str(u['id'])+':'+clean(b.get('token'),64,True)
    with db(True) as c:
        r=lead(c,u,i)
        if r['version']!=b.get('version') and not one(c,'SELECT 1 FROM nurture_calls WHERE token=?',token):
            fail('客户资料已变化，请重新选择',409)
        return capture(c,i,u['name'],kind,body,b.get('handoff') is True,token)


@router.get('/calls')
def history(lead_id:int=0,u=Depends(current)):
    with db() as c:
        where,args=crm.visible(u,'l.')
        if lead_id:
            lead(c,u,lead_id)
            where+=' AND l.id=?'
            args.append(lead_id)
        return allrows(c,"""SELECT a.id,a.lead,a.kind,a.summary,a.created,a.author,
               coalesce(nullif(l.company,''),nullif(l.name,''),'客户 #' || l.id) name
               FROM nurture_calls a JOIN leads l ON l.id=a.lead WHERE """+where+
               ' ORDER BY a.id DESC LIMIT 40',*args)


@router.post('/transcribe')
def transcribe(file:UploadFile,lead_id:int,consent:bool=False,u=Depends(current)):
    if not consent:
        fail('请先确认录音和转写授权')
    with db() as c:
        lead(c,u,lead_id)
    suffix=Path(file.filename or '').suffix.lower()
    if suffix not in ('.mp3','.m4a','.mp4','.wav','.ogg','.webm','.flac'):
        fail('请选择受支持的音频文件')
    throttle(('nurture-asr',u['id']),8,60)
    with tempfile.TemporaryDirectory(prefix='jw-asr-') as tmp:
        path=Path(tmp)/('call'+suffix)
        size=0
        with path.open('wb') as output:
            while block:=file.file.read(1024*256):
                size+=len(block)
                if size>25*1024*1024:
                    fail('录音不能超过 25 MB',413)
                output.write(block)
        if not size:
            fail('录音文件为空')
        import transcript
        try:
            text=clean(transcript.transcribe(path),16000,True)
        except (RuntimeError,ValueError):
            fail('转写失败，请检查录音格式、15 分钟时长限制及转写服务配置',422)
    with db(True) as c:
        lead(c,u,lead_id)
        log(c,u,'已确认授权并转写录音',lead_id)
    return {'text':text}


@router.post('/costs')
def add_cost(b:dict,u=Depends(current)):
    admin(u)
    cents=number(b.get('cents'),1,10000000000)
    if b.get('cents')!=cents:
        fail('金额需以整数分提交')
    day=_day(b.get('date'))
    if day>now() or day<0:
        fail('请选择实际支出日期')
    with db(True) as c:
        seller=get(c,'users',b.get('owner'))['id']
        oid=c.execute('INSERT INTO nurture_costs(source,owner,spent,cents,note,creator) VALUES(?,?,?,?,?,?)',
                      (clean(b.get('source'),300,True),seller,day,cents,clean(b.get('note'),120),u['id'])).lastrowid
        log(c,u,'新增营销支出（分）'+str(cents),oid)
    return {'id':oid}


@router.delete('/costs/{i}')
def delete_cost(i:int,u=Depends(current)):
    admin(u)
    with db(True) as c:
        row=get(c,'nurture_costs',i)
        c.execute('DELETE FROM nurture_costs WHERE id=?',(i,))
        log(c,u,'撤销营销支出（分）'+str(row['cents']),i)
    return {'ok':True}


METRICS=('total','valid','high','won','priced','revenue','cost')
FILTERS={'all':'1','valid':"l.permission!='已拒绝' AND (l.phone!='' OR l.channel_id!='' OR EXISTS(SELECT 1 FROM crm_identities WHERE lead=l.id AND target!=''))",
         'high':'l.score>=70','won':"l.stage='已成交'"}


def _rollup(rows,field):
    groups={}
    for r in rows:
        key=r[field]
        if key not in groups:
            groups[key]=dict.fromkeys(METRICS,0)
            groups[key].update(id=key,name=r['seller'] if field=='owner' else key)
        for col in METRICS:
            groups[key][col]+=r.get(col,0) or 0
    for g in groups.values():
        g['conversion']=round(100*g['won']/g['total'],1) if g['total'] else None
        g['per_valid']=round(g['cost']/g['valid']) if g['cost'] and g['valid'] else None
    return sorted(groups.values(),key=lambda g:(-g['total'],-g['cost'],g['name']))


@router.get('/report')
def report(start:str,end:str,source:str='',owner:int=0,metric:str='all',page:int=1,u=Depends(current)):
    lo,hi=_day(start),_day(end)+DAY
    if hi<=lo or hi-lo>366*DAY:
        fail('请选择起止顺序正确、最多 366 天的日期范围')
    offset=30*(number(page,1,1000000)-1)
    condition=FILTERS[choice(metric,FILTERS)]
    where,args=crm.visible(u,'l.')
    if owner:
        check_owner(u,owner)
        where+=' AND l.owner=?'
        args.append(owner)
    if source:
        where+=' AND l.source=?'
        args.append(clean(source,300,True))
    args.extend([lo,hi])
    cost_where=where+' AND l.spent>=? AND l.spent<?'
    cohort=BASE.split('FROM leads',1)[1]
    tail=' FROM leads'+cohort+' WHERE '+where+' AND l.created>=? AND l.created<?'
    with db() as c:
        counts=allrows(c,f"""SELECT l.source,l.owner,u.name seller,count(*) total,
            sum({FILTERS['valid']}) valid,sum(l.score>=70) high,sum(l.stage='已成交') won,
            count(CASE WHEN l.stage='已成交' THEN p.deal_cents END) priced,
            sum(CASE WHEN l.stage='已成交' THEN p.deal_cents ELSE 0 END) revenue
            """+tail+' GROUP BY l.source,l.owner',*args)
        cost_tail=' FROM nurture_costs l JOIN users u ON u.id=l.owner WHERE '+cost_where
        costs=allrows(c,'SELECT l.source,l.owner,u.name seller,sum(l.cents) cost'+cost_tail+
                      ' GROUP BY l.source,l.owner',*args)
        details=allrows(c,"""SELECT l.id,l.source,l.stage,l.score,l.created,u.name owner,
                        coalesce(nullif(l.company,''),nullif(l.name,''),'客户 #' || l.id) name,
                        CASE WHEN l.stage='已成交' THEN p.deal_cents END revenue"""+tail+
                        ' AND ('+condition+') ORDER BY l.created DESC,l.id DESC LIMIT 30 OFFSET ?',*args,offset)
        expenses=allrows(c,'SELECT l.id,l.source,u.name owner,l.spent,l.cents,l.note'+cost_tail+
                         ' ORDER BY l.id DESC LIMIT 50',*args)
    combined=counts+costs
    total=_rollup([{'label':'合计',**r} for r in combined] or [{'label':'合计'}],'label')[0]
    return {'total':total,'by_source':_rollup(combined,'source'),'by_owner':_rollup(combined,'owner'),
            'details':details,'expenses':expenses,'matched':total['total' if metric=='all' else metric]}
