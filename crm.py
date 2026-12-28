"""Lead ownership, imports, conversations and follow-up tasks."""
import re
import unicodedata
import json
import release
from fastapi import APIRouter, Depends, UploadFile
from fastapi.responses import Response
import acquisition
import crm_plus as extra
from intelligence import score_lead, _STOP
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
    r['phone']=extra.normalize_phone(r['phone'])
    r['score'],r['reason']=score_lead(r['note'])
    return r

def _matches(c,r,exclude=0):
    matches=set()
    for k in ('phone','channel_id'):
        if not r[k] or '*' in r[k]:continue
        hits=allrows(c, f"""SELECT id FROM leads WHERE {k}=? COLLATE NOCASE AND id!=?
                UNION SELECT lead FROM crm_identities WHERE target=? COLLATE NOCASE
                AND channel!='微信客服' AND lead!=? LIMIT 2""", r[k],exclude,r[k],exclude)
        matches.update(row['id'] for row in hits)
        if k=='channel_id' and release.LEVEL>=10:
            matches.update(row['lead'] for row in extra.wechat_matches(c,r[k],exclude))
    if not r['phone'] and not r['channel_id']:
        hits=allrows(c,"""SELECT id FROM leads WHERE id!=? AND name=? AND company=? AND note=?
                          AND city=? LIMIT 2""",exclude,r['name'],r['company'],r['note'],r['city'])
        matches.update(row['id'] for row in hits)
    return matches

def business_conflict(c,r):
    """Weak identifiers need a human decision, never an automatic CRM merge."""
    if not r['company']:
        return None
    if not r['phone'] and not r['channel_id'] and r['city']:
        if _matches(c,r):
            return None
        matches=allrows(c,"""SELECT id FROM leads WHERE company=? COLLATE NOCASE AND city=? COLLATE NOCASE
                            ORDER BY id LIMIT 20""",r['company'],r['city'])
        if matches:
            return 'company',[m['id'] for m in matches]
    elif r['phone'] and '*' not in r['phone']:
        matches=_matches(c,r)
        if len(matches)==1:
            old=get(c,'leads',next(iter(matches)))
            if old['company'] and (old['company'].casefold()!=r['company'].casefold() or
                    (old['city'] and r['city'] and old['city']!=r['city'])) and (
                    old['phone']==r['phone'] or one(c,"""SELECT 1 FROM crm_identities WHERE lead=? AND target=?
                    AND channel IN ('短信','AI 外呼','人工电话')""",old['id'],r['phone'])):
                return 'switchboard',[old['id']]
    return None


def duplicate(c,r,exclude=0):
    return bool(_matches(c,r,exclude))

def find_duplicate(c,r,exclude=0):
    """Ambiguous matches never reveal an arbitrary lead. Caller must check ownership."""
    matches=_matches(c,r,exclude)
    return next(iter(matches)) if len(matches)==1 else None

def remember_source(c,i,source):
    if release.LEVEL<10:return False
    return c.execute('INSERT OR IGNORE INTO crm_sources(lead,source,created) VALUES(?,?,?)',
                     (i,source,now())).rowcount

def requested_stop(body):
    text=unicodedata.normalize('NFKC',body)
    return bool(_STOP.search(text) or _STOP.search(re.sub(r'\s+','',text)))

def import_refusal(c,u,i,r,existing=False):
    if not requested_stop(r['note']):return
    proof=f"{r['source']} · 导入内容含拒绝联系或退订指令"
    extra.deny_all(c,i,proof)
    c.execute("UPDATE leads SET score=0,reason='客户已退订',version=version+? WHERE id=?",(int(existing),i))
    event(c,i,u['name'],'拒绝联系',proof)
    log(c,u,'导入时登记拒联',i)

def add(c,u,r,user,auto=False):
    matches=_matches(c,r)
    if matches:
        if len(matches)==1:
            old=get(c,'leads',next(iter(matches)))
            if u['role']=='admin' or old['owner']==u['id']:
                if r['source']!=old['source'] and remember_source(c,old['id'],r['source']):
                    event(c,old['id'],u['name'],'补充来源',r['source'])
                if old['permission']!='已拒绝':import_refusal(c,u,old['id'],r,existing=True)
        return None
    if auto:user=extra.next_owner(c,user)
    i=c.execute('INSERT INTO leads(name,company,phone,channel_id,city,source,note,score,reason,owner,stage,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
        (*(r[k] for k in fields),r['score'],r['reason'],user,STAGES[0],now(),now())).lastrowid
    event(c,i,u['name'],'新建',r['source']+' · '+(r['note'] or '新线索'))
    import_refusal(c,u,i,r)
    return i

def visible(u,alias=''):
    return ('1',[]) if u['role']=='admin' else (alias+'owner=?',[u['id']])

@router.post('/search')
def search(b:dict,u=Depends(current)):
    source=choice(b.get('source'),['company','social','amap','comments'])
    if release.LEVEL>=10 and source in ('social','company'):
        fail('企业和社媒检索已迁至获客任务，请从智能获客创建方案，以保留数据来源和授权限制',410)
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

def selection(ids):
    raw=ids.split(',')
    if len(raw)>1000 or any(not x.isascii() or not x.isdigit() for x in raw):
        fail('请提供 1–1000 个客户编号')
    return list(dict.fromkeys(number(x) for x in raw))

@router.get('/export')
def export(u=Depends(current),ids:str|None=None):
    scope,args=visible(u)
    selected=selection(ids) if ids is not None else []
    if selected:
        scope+=' AND id IN ('+','.join('?' for _ in selected)+')'
        args.extend(selected)
    with db(True) as c:
        items=allrows(c,'SELECT * FROM leads WHERE '+scope,*args)
        if selected and len(items)!=len(selected):fail('所选客户已变化或不可访问，请重新选择',403)
        if release.LEVEL>=10:
            import growth
            growth.check_export(c,items)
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
        pending=[]
        for row in rows:
            data=sanitize(row)
            if release.LEVEL>=10 and business_conflict(c,data):
                import growth
                key=growth.defer_business(c,u,data,row,target,auto,pool)
                if key:pending.append(key)
                continue
            i=add(c,u,data,target,auto)
            if not i:continue
            extra.profile(c,i,row,STAGES[0])
            if pool:extra.offer(c,i,u)
            else:extra.first_task(c,i,get(c,'leads',i)['owner'])
            ids.append(i)
        log(c,u,'导入线索',len(ids))
    result=dict(added=len(ids),skipped=len(rows)-len(ids),ids=ids)
    if pending:result['reviews']=pending
    return result

BULK_ACTIONS={
    'assign':'分配负责人','pool':'转入公海','segment':'分组与标签','follow':'新建跟进',
    'visit':'新建拜访','customer':'转为正式客户','invalidate':'标记无效',
    'restore':'恢复客户','deny':'拒绝联系',
}

@router.post('/crm/bulk')
def bulk(b:dict,u=Depends(current)):
    if release.LEVEL<10:fail('请先升级工作区',409)
    action=choice(b.get('action'),list(BULK_ACTIONS))
    rows=b.get('items')
    if not isinstance(rows,list) or not 1<=len(rows)<=500:
        fail('单次请选择 1–500 位客户')
    versions={}
    for row in rows:
        if not isinstance(row,dict) or type(row.get('id')) is not int or type(row.get('version')) is not int:
            fail('请提供客户编号和版本号')
        i,v=number(row['id']),number(row['version'])
        if versions.setdefault(i,v)!=v:fail('客户版本冲突，请刷新后重试',409)
    if action in ('assign','pool'):admin(u)
    if action=='segment':
        group=clean(b.get('group_name'),40)
        tags=b.get('tags',[])
        if not isinstance(tags,list) or len(tags)>20:fail('最多 20 个标签')
        tags=[clean(t,30,True) for t in tags]
        if not group and not tags:fail('请填写分组或要追加的标签')
    if action in ('invalidate','deny'):
        proof=clean(b.get('proof'),500,True)
    if action in ('follow','visit'):
        title=('拜访 · ' if action=='visit' else '')+clean(b.get('title'),230,True)
        due=number(b.get('due'),now()+1,4102444800)
    task_ids=[]
    with db(True) as c:
        if action=='assign':
            target=owner(c,u,number(b.get('owner')))
            member=get(c,'users',target)['name']
        for i,v in versions.items():
            r=lead(c,u,i)
            if r['version']!=v:fail('客户资料已变化，本次操作未执行，请刷新后重试',409)
            message=BULK_ACTIONS[action]
            if action=='pool':
                extra.offer(c,i,u)
                continue
            if action=='assign':
                if one(c,"SELECT 1 FROM jobs WHERE lead=? AND status='sending'",i):
                    fail('仍有执行中的触达任务，请稍后再试')
                if r['owner']!=target or one(c,'SELECT 1 FROM crm_pool WHERE lead=?',i):
                    extra.transfer(c,i,target)
                    c.execute('DELETE FROM crm_pool WHERE lead=?',(i,))
                else:
                    continue
                message=member
            elif action=='segment':
                prior=one(c,'SELECT tags FROM crm_profiles WHERE lead=?',i)
                data={'tags':list(dict.fromkeys((json.loads(prior['tags']) if prior else [])+tags))}
                if group:data['group_name']=group
                extra.profile(c,i,data,r['stage'])
                message=' · '.join(t for t in [group,*tags] if t)
            elif action in ('follow','visit'):
                if (extra.invalid(c,i) or r['permission']=='已拒绝'
                        or one(c,'SELECT 1 FROM crm_pool WHERE lead=?',i)):
                    fail('所选客户中有无效、已拒绝联系或待领取的记录，请重新选择')
                task_ids.append(task(c,title,r['owner'],due,i))
                message=title
            elif action=='deny':
                extra.deny_all(c,i,proof)
                message=proof
            else:
                if action=='invalidate':message=proof
                extra.lifecycle(c,r,action,message)
            if action!='assign':
                c.execute('UPDATE leads SET version=version+1 WHERE id=?',(i,))
            event(c,i,u['name'],BULK_ACTIONS[action],message)
            log(c,u,BULK_ACTIONS[action],i)
    return dict(count=len(versions),ids=list(versions),task_ids=task_ids)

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
          channel:str='',overdue:bool=False,pool:bool=False,u=Depends(current),
          ids:str|None=None,lifecycle:str='',source:str='',sort:str='updated'):
    clause,args=visible(u)
    if release.LEVEL<10 and (source or lifecycle):fail('请先升级工作区',409)
    if ids is not None:
        selected=selection(ids)
        clause+=' AND id IN ('+','.join('?' for _ in selected)+')'
        args.extend(selected)
    if lifecycle:
        clause+=""" AND CASE
            WHEN EXISTS(SELECT 1 FROM crm_lifecycle l WHERE l.lead=leads.id AND l.invalid_reason!='') THEN 'invalid'
            WHEN stage='已成交' OR EXISTS(SELECT 1 FROM crm_lifecycle l WHERE l.lead=leads.id AND l.customer=1)
            THEN 'customer' ELSE 'lead' END=?"""
        args.append(choice(lifecycle,['customer','lead','invalid']))
    if source:
        clause+=""" AND (instr(lower(source),lower(?))>0 OR EXISTS(
            SELECT 1 FROM crm_sources s WHERE s.lead=leads.id AND instr(lower(s.source),lower(?))>0))"""
        args.extend([clean(source,300,True)]*2)
    if q:
        clause+=""" AND (instr(lower(name||company||phone||channel_id||note||city||source),lower(?))>0
               OR EXISTS (SELECT 1 FROM crm_profiles p WHERE p.lead=leads.id AND
                   instr(lower(p.group_name||p.tags||p.custom),lower(?))>0)
               OR EXISTS (SELECT 1 FROM crm_identities ci WHERE ci.lead=leads.id AND
                   instr(lower(ci.target),lower(?))>0)"""
        args.extend([clean(q,180)]*3)
        if release.LEVEL>=10:
            clause+=" OR EXISTS (SELECT 1 FROM crm_sources s WHERE s.lead=leads.id AND instr(lower(s.source),lower(?))>0)"
            args.append(clean(q,180))
        clause+=')'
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
    order=choice(sort,['updated','score','created'])
    with db() as c:
        total=one(c,'SELECT COUNT(*) n FROM leads WHERE '+clause,*args)['n']
        rows=allrows(c,'SELECT * FROM leads WHERE '+clause+f' ORDER BY {order} DESC,id DESC LIMIT ? OFFSET ?',*args,limit,(page-1)*limit)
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
        if r['source']!=old['source']:remember_source(c,i,old['source'])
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
        if requested_stop(body):
            extra.deny_all(c,i,'客户退订')
            score,reason=0,'客户已退订'
        if score>=70 and r['score']<70 and r['permission']!='已拒绝' and not extra.invalid(c,i):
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

