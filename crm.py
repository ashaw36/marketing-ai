"""Lead ownership, imports, conversations and follow-up tasks."""
import re
from fastapi import APIRouter, Depends, UploadFile
from fastapi.responses import Response
import acquisition
from intelligence import score_lead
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
    return not r['phone'] and not r['channel_id'] and one(c,'SELECT id FROM leads WHERE id!=? AND name=? AND company=? AND note=? AND city=?',exclude,r['name'],r['company'],r['note'],r['city'])

def add(c,u,r,user):
    if duplicate(c,r):return None
    i=c.execute('INSERT INTO leads(name,company,phone,channel_id,city,source,note,score,reason,owner,stage,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
        (*(r[k] for k in fields),r['score'],r['reason'],user,STAGES[0],now(),now())).lastrowid
    event(c,i,u['name'],'新建',r['source']+' · '+(r['note'] or '新线索'))
    return i

def visible(u,alias=''):
    return ('1',[]) if u['role']=='admin' else (alias+'owner=?',[u['id']])

@router.post('/search')
def search(b:dict,u=Depends(current)):
    source=choice(b.get('source'),['company','social','amap','comments'])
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
        target=owner(c,u,b.get('owner'))
        ids=[i for row in rows if (i:=add(c,u,sanitize(row),target))]
        log(c,u,'导入线索',len(ids))
    return dict(added=len(ids),skipped=len(rows)-len(ids),ids=ids)

@router.get('/leads')
def items(q:str='',stage:str='',high:bool=False,page:int=1,limit:int=30,permission:str='',assignee:int=0,u=Depends(current)):
    clause,args=visible(u)
    if q:
        clause+=' AND instr(lower(name||company||phone||channel_id||note||city||source),lower(?))>0'
        args.append(clean(q,180))
    if high:clause+=' AND score>=70'
    for key,val in [('stage',stage),('permission',permission),('owner',assignee)]:
        if val:
            clause+=f' AND {key}=?'
            args.append(val)
    page=number(page,1,1000000)
    limit=number(limit,1,500)
    with db() as c:
        total=one(c,'SELECT COUNT(*) n FROM leads WHERE '+clause,*args)['n']
        rows=allrows(c,'SELECT * FROM leads WHERE '+clause+' ORDER BY updated DESC,id DESC LIMIT ? OFFSET ?',*args,limit,(page-1)*limit)
        return dict(total=total,items=rows)

@router.get('/leads/{i}')
def detail(i:int,u=Depends(current)):
    with db() as c:
        r=lead(c,u,i)
        return dict(lead=r,events=allrows(c,'SELECT * FROM events WHERE lead=? ORDER BY id DESC LIMIT 300',i),
            tasks=allrows(c,'SELECT * FROM tasks WHERE lead=? ORDER BY due',i))

def stop_jobs(c,i):
    c.execute("UPDATE jobs SET status='cancelled',result='客户授权、联系人或负责人发生变更' WHERE lead=? AND status IN ('pending','queued','manual')",(i,))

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
        permit=choice(v['permission'],['待确认','已授权','已拒绝'])
        proof=clean(v['proof'],500)
        changed=any(r[k]!=old[k] for k in ('channel_id','phone'))
        if changed and permit=='已授权' and proof==old['proof']:
            permit='待确认'
            proof=''
        if old['permission']=='已拒绝' and permit!='已拒绝':
            admin(u)
            if permit!='已授权' or not proof or proof==old['proof']:fail('请登记客户重新授权的依据')
        if permit=='已授权' and (not proof or not (r['phone'] or r['channel_id'])):fail('请填写可联系的号码或账号及客户授权依据')
        if changed or user!=old['owner'] or permit!=old['permission']:stop_jobs(c,i)
        c.execute('UPDATE leads SET name=?,company=?,phone=?,channel_id=?,city=?,source=?,note=?,stage=?,owner=?,permission=?,proof=?,updated=?,version=version+1 WHERE id=?',
            (*(r[k] for k in fields),stage,user,permit,proof,now(),i))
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
        score,reason=score_lead(body)
        if re.search(r'退订|别再联系|不要再联系|拒绝营销|不要联系|请勿联系|^STOP$',body,re.I):
            stop_jobs(c,i)
            c.execute("UPDATE leads SET permission='已拒绝',proof='客户退订',version=version+1 WHERE id=?",(i,))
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

