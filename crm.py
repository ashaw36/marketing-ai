"""Lead ownership, imports, conversations and follow-up tasks."""
import re
from fastapi import APIRouter, Depends, UploadFile
from fastapi.responses import Response
import acquisition
import crm_plus as extra
from intelligence import score_lead
from sales_assist import intent_for_update
from store import *
from security import current

router=APIRouter(prefix='/api')
fields=('name','company','phone','channel_id','city','source','note')
def sanitize(b):
    if not isinstance(b,dict):fail('请检查线索数据')
    r={k:clean(b.get(k),6000 if k=='note' else 300) for k in fields}
    r['source']=r['source'] or '手工录入'
    if not any(r[k] for k in ('name','company','phone','channel_id','note')): fail('缺少客户信息')
    r['phone']=re.sub(r'[\s()（）-]','',r['phone'])
    if r['phone'].startswith('+86') and len(r['phone'])==14:r['phone']=r['phone'][3:]
    r['score'],r['reason']=score_lead(r['note'])
    return r

def duplicate(c,r,exclude=0):
    for k in ('phone','channel_id'):
        if r[k] and '*' not in r[k] and one(c,f'SELECT id FROM leads WHERE {k}=? COLLATE NOCASE AND id!=?',r[k],exclude):return True
        if r[k] and '*' not in r[k] and one(c, """SELECT 1 FROM crm_identities
                WHERE target=? COLLATE NOCASE AND channel!='微信客服' AND lead!=?""", r[k],exclude):
            return True
    return not r['phone'] and not r['channel_id'] and one(c,'SELECT id FROM leads WHERE id!=? AND name=? AND company=? AND note=? AND city=?',exclude,r['name'],r['company'],r['note'],r['city'])

def add(c,u,r,user,auto=False):
    if duplicate(c,r):return None
    if auto:user=extra.next_owner(c,user)
    i=c.execute('INSERT INTO leads(name,company,phone,channel_id,city,source,note,score,reason,owner,stage,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
        (*(r[k] for k in fields),r['score'],r['reason'],user,STAGES[0],now(),now())).lastrowid
    event(c,i,u['name'],'新建',r['source']+' · '+(r['note'] or '新线索'))
    return i

def visible(u,alias=''):
    return ('1',[]) if u['role']=='admin' else (alias+'owner=?',[u['id']])

@router.post('/search')
def search(b:dict,u=Depends(current)):
    source=choice(b.get('source'),['company','social','amap','comments'])
    if source=='amap':
        import amap
        return amap.search(b,u)
    keyword=clean(b.get('keyword'),300)
    items=acquisition.parse_comments(clean(b.get('text'),400000,True),keyword) if source=='comments' else acquisition.search(source,clean(b.get('region')),keyword,number(b.get('page',1)))
    return list(map(sanitize,items))

@router.post('/import')
def preview(file:UploadFile,u=Depends(current)):
    return list(map(sanitize,acquisition.parse_table(file.file.read(5*1024**2+1),file.filename or '')))

def csv_response(rows):
    return Response(acquisition.export_csv(rows),media_type='text/csv',headers={'Content-Disposition':'attachment; filename="flow-leads.csv"'})
@router.get('/template')
def template(u=Depends(current)):
    return csv_response([dict(name='示例联系人（请替换）',company='示例企业',phone='',city='成都',source='展会',note='下周希望安排演示',channel_id='')])
@router.get('/export')
def export(u=Depends(current)):
    scope,args=visible(u)
    with db(True) as c:
        items=allrows(c,'SELECT * FROM leads WHERE '+scope,*args)
        log(c,u,'导出线索',len(items))
    return csv_response(items)

@router.post('/leads/batch')
def batch(b:dict,u=Depends(current)):
    rows=b.get('rows')
    if not isinstance(rows,list) or not 1<=len(rows)<=1000:fail('单次导入 1–1000 条')
    with db(True) as c:
        pool=b.get('pool') is True
        if pool:admin(u)
        auto=u['role']=='admin' and not b.get('owner') and not pool
        target=owner(c,u,b.get('owner'))
        ids=[]
        for row in rows:
            i=add(c,u,sanitize(row),target,auto)
            if not i:continue
            extra.profile(c,i,row,STAGES[0])
            if pool:extra.offer(c,i,u)
            else:extra.first_task(c,i,get(c,'leads',i)['owner'])
            ids.append(i)
        log(c,u,'导入线索',len(ids))
    return dict(added=len(ids),skipped=len(rows)-len(ids),ids=ids)

@router.get('/crm/routing')
def routing(u=Depends(current)):
    with db() as c:
        return dict(mode=setting(c,'crm_routing','manual'),hours=int(setting(c,'crm_follow_hours','0')),
                    pool=one(c,'SELECT COUNT(*) n FROM crm_pool')['n'],channels=extra.CONTACT_CHANNELS)

@router.put('/crm/routing')
def configure(b:dict,u=Depends(current)):
    admin(u)
    mode=choice(b.get('mode'),['round_robin','manual'])
    hours=number(b.get('hours'),0,720)
    with db(True) as c:
        setting_set(c,'crm_routing',mode)
        setting_set(c,'crm_follow_hours',str(hours))
        log(c,u,'修改客户分配规则',f'{mode} / {hours}h')
    return {'ok':True}

@router.post('/crm/claim')
def claim(u=Depends(current)):
    with db(True) as c:return {'id':extra.claim(c,u)}

@router.post('/leads/{i}/pool')
def pool(i:int,b:dict,u=Depends(current)):
    admin(u)
    with db(True) as c:
        r=lead(c,u,i)
        if r['version']!=b.get('version'):fail('客户资料已变化，请刷新',409)
        extra.offer(c,i,u)
    return {'ok':True}

@router.put('/leads/{i}/identity')
def identity(i:int,b:dict,u=Depends(current)):
    with db(True) as c:
        r=lead(c,u,i)
        if r['version']!=b.get('version'):fail('客户资料已变化，请刷新',409)
        extra.set_identity(c,u,r,b)
        c.execute('UPDATE leads SET version=version+1 WHERE id=?',(i,))
    return {'ok':True}

@router.get('/leads')
def items(q:str='',stage:str='',high:bool=False,page:int=1,limit:int=30,permission:str='',assignee:int=0,
          channel:str='',overdue:bool=False,pool:bool=False,u=Depends(current)):
    clause,args=visible(u)
    if q:
        clause+=""" AND (instr(lower(name||company||phone||channel_id||note||city||source),lower(?))>0
               OR EXISTS (SELECT 1 FROM crm_profiles p WHERE p.lead=leads.id AND
                   instr(lower(p.group_name||p.tags||p.custom),lower(?))>0)
               OR EXISTS (SELECT 1 FROM crm_identities ci WHERE ci.lead=leads.id AND
                   instr(lower(ci.target),lower(?))>0))"""
        args.extend([clean(q,180)]*3)
    if high:clause+=' AND score>=70'
    if overdue:
        clause+=' AND EXISTS(SELECT 1 FROM tasks t WHERE t.lead=leads.id AND t.done=0 AND t.due<?)'
        args.append(now())
    if pool:
        admin(u)
        clause+=' AND EXISTS(SELECT 1 FROM crm_pool p WHERE p.lead=leads.id)'
    if permission=='已拒绝':
        clause+=" AND permission='已拒绝'"
    elif permission or channel:
        if permission:choice(permission,['已授权','待确认'])
        clause+=" AND permission!='已拒绝' AND "
        if permission=='待确认':clause+='NOT '
        clause+="""EXISTS(SELECT 1 FROM crm_identities ci WHERE ci.lead=leads.id
                    AND ci.permission='已授权' AND ci.expires>?"""
        args.append(now())
        if channel:
            clause+=' AND ci.channel=?'
            args.append(choice(channel, extra.CONTACT_CHANNELS))
        clause+=')'
        if channel:clause+=' AND NOT EXISTS(SELECT 1 FROM crm_pool p WHERE p.lead=leads.id)'
    for key,val in [('stage',stage),('owner',assignee)]:
        if val:
            clause+=f' AND {key}=?'
            args.append(val)
    page=number(page,1,1000000)
    limit=number(limit,1,500)
    with db() as c:
        total=one(c,'SELECT COUNT(*) n FROM leads WHERE '+clause,*args)['n']
        rows=allrows(c,'SELECT * FROM leads WHERE '+clause+' ORDER BY updated DESC,id DESC LIMIT ? OFFSET ?',*args,limit,(page-1)*limit)
        extra.enrich(c,rows)
        return dict(total=total,items=rows)

@router.get('/leads/{i}')
def detail(i:int,u=Depends(current)):
    with db() as c:
        r=lead(c,u,i)
        extra.enrich(c,[r])
        return dict(lead=r,events=allrows(c,'SELECT * FROM events WHERE lead=? ORDER BY id DESC LIMIT 300',i),
            tasks=allrows(c,'SELECT * FROM tasks WHERE lead=? ORDER BY due',i))

def stop_jobs(c,i):
    extra.stop_contact(c,i)

@router.put('/leads/{i}')
def change(i:int,b:dict,u=Depends(current)):
    with db(True) as c:
        old=lead(c,u,i)
        if old['version']!=b.get('version'):fail('其他成员已更新此客户，请刷新后重试',409)
        v={**old,**b}
        r=sanitize(v)
        if duplicate(c,r,i):fail('已存在相同的客户或联系方式',409)
        stage=choice(v['stage'],STAGES)
        user=owner(c,u,v['owner'])
        choice(v['permission'],['待确认','已授权','已拒绝'])
        changed=any(r[k]!=old[k] for k in ('channel_id','phone'))
        if changed or user!=old['owner']:stop_jobs(c,i)
        if changed:extra.invalidate_changed(c,old,r)
        if 'permission' in b:extra.legacy_consent(c,u,old,b)
        elif changed and old['permission']!='已拒绝':extra.refresh_summary(c,i)
        extra.profile(c,i,b,stage)
        if user!=old['owner']:c.execute('DELETE FROM crm_pool WHERE lead=?',(i,))
        c.execute('UPDATE leads SET name=?,company=?,phone=?,channel_id=?,city=?,source=?,note=?,stage=?,owner=?,updated=?,version=version+1 WHERE id=?',
            (*(r[k] for k in fields),stage,user,now(),i))
        permit=get(c,'leads',i)['permission']
        if old['note']!=r['note']:
            c.execute('UPDATE leads SET score=?,reason=? WHERE id=?',(r['score'],r['reason'],i))
        if user!=old['owner']:c.execute('UPDATE tasks SET owner=? WHERE lead=? AND done=0',(user,i))
        event(c,i,u['name'],'更新',f"{stage} · {permit} · 负责人 {get(c,'users',user)['name']}")
        log(c,u,'更新客户 '+permit,i)
    return {'ok':True}

@router.delete('/leads/{i}')
def remove(i:int,u=Depends(current)):
    admin(u)
    with db(True) as c:
        r=lead(c,u,i)
        if one(c,"SELECT id FROM jobs WHERE lead=? AND status='sending'",i):fail('仍有执行中的任务，请稍后再试')
        c.execute('DELETE FROM leads WHERE id=?',(i,))
        log(c,u,'删除客户及关联记录',i)
    return {'ok':True}

def incoming(c,i,author,kind,body):
    r=get(c,'leads',i)
    event(c,i,author,kind,body)
    if kind in ('客户消息','来电','通话记录','短信回复'):
        score,reason=intent_for_update(c,i,body)
        if re.search(r'退订|别再联系|不要再联系|拒绝营销|不要联系|请勿联系|^STOP$',body,re.I):
            extra.deny_all(c,i,'客户退订')
            score,reason=0,'客户已退订'
        if score>=70 and r['score']<70 and r['permission']!='已拒绝':
            task(c,'高意向客户 · 确认需求并跟进',r['owner'],now()+3600,i)
        c.execute('UPDATE leads SET score=?,reason=?,version=version+1 WHERE id=?',(score,reason,i))

@router.post('/leads/{i}/events')
def activity(i:int,b:dict,u=Depends(current)):
    with db(True) as c:
        r=lead(c,u,i)
        kind=choice(b.get('kind'),['客户消息','跟进纪要','通话记录','已人工回复','AI 小结','短信回复'])
        incoming(c,i,u['name'],kind,clean(b.get('body'),16000,True))
        log(c,u,kind,i)
    return {'ok':True}

@router.get('/tasks')
def tasks(u=Depends(current)):
    cond,args=visible(u,'t.')
    with db() as c:
        return allrows(c,'SELECT t.*, coalesce(nullif(l.company,""),l.name) customer FROM tasks t LEFT JOIN leads l ON t.lead=l.id WHERE '+cond+' AND (l.id IS NULL OR l.owner=t.owner OR ?=1) ORDER BY t.done,t.due LIMIT 1500',*args,int(u['role']=='admin'))
@router.post('/tasks')
def new_task(b:dict,u=Depends(current)):
    with db(True) as c:
        customer=lead(c,u,b['lead']) if b.get('lead') else None
        user=customer['owner'] if customer else owner(c,u,b.get('owner'))
        i=task(c,b.get('title'),user,b.get('due'),customer and customer['id'])
        log(c,u,'分派任务',i)
        return {'id':i}
@router.put('/tasks/{i}')
def finish(i:int,b:dict,u=Depends(current)):
    with db(True) as c:
        t=get(c,'tasks',i)
        check_owner(u,t['owner'])
        done=bool(b.get('done'))
        c.execute('UPDATE tasks SET done=? WHERE id=?',(int(done),i))
        if t['lead']:event(c,t['lead'],u['name'],'已完成' if done else '重新开启',t['title'])
        log(c,u,'完成任务' if done else '重新开启任务',i)
    return {'ok':True}

