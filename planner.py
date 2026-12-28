"""Durable marketing calendar and reviewed publishing workflow."""
import json
import logging
import os
from datetime import date,timedelta
from fastapi import APIRouter,Depends
import documents,delivery,intelligence,planner_content,planner_references,remix,store
from avatars import check_publish
from security import current,throttle
from store import admin,allrows,check_owner,choice,clean,db,fail,get,log,now,number,one

router=APIRouter(prefix='/api/planner')
CHANNELS=('抖音','小红书','视频号','快手')


def migrate(c):
    c.execute("""CREATE TABLE IF NOT EXISTS creative_plans(
        id INTEGER PRIMARY KEY,author INTEGER NOT NULL REFERENCES users(id),company TEXT NOT NULL,product TEXT NOT NULL,
        audience TEXT NOT NULL,goal TEXT NOT NULL,facts TEXT NOT NULL,action TEXT NOT NULL,start_date TEXT NOT NULL,
        created INTEGER NOT NULL,updated INTEGER NOT NULL,strategy TEXT NOT NULL DEFAULT '[]',
        advice TEXT NOT NULL DEFAULT '',planner_model TEXT NOT NULL DEFAULT '',topics_generated INTEGER NOT NULL DEFAULT 0)""")
    plan_columns={r['name'] for r in c.execute('PRAGMA table_info(creative_plans)').fetchall()}
    for column,definition in (('strategy',"TEXT NOT NULL DEFAULT '[]'"),('advice',"TEXT NOT NULL DEFAULT ''"),
                              ('planner_model',"TEXT NOT NULL DEFAULT ''"),('topics_generated','INTEGER NOT NULL DEFAULT 0')):
        if column not in plan_columns:c.execute(f'ALTER TABLE creative_plans ADD COLUMN {column} {definition}')
    c.execute("""CREATE TABLE IF NOT EXISTS creative_days(
        id INTEGER PRIMARY KEY,plan INTEGER NOT NULL REFERENCES creative_plans(id) ON DELETE CASCADE,
        ordinal INTEGER NOT NULL,day INTEGER NOT NULL,topic TEXT NOT NULL,category TEXT NOT NULL,point TEXT NOT NULL,cue TEXT NOT NULL,
        script TEXT NOT NULL DEFAULT '',post TEXT NOT NULL DEFAULT '',account INTEGER REFERENCES accounts(id),due INTEGER,
        work TEXT NOT NULL DEFAULT 'planned',video INTEGER REFERENCES videos(id) ON DELETE SET NULL,
        delivery_job INTEGER REFERENCES jobs(id),error TEXT NOT NULL DEFAULT '',revision INTEGER NOT NULL DEFAULT 1,
        created INTEGER NOT NULL,updated INTEGER NOT NULL,UNIQUE(plan,ordinal),UNIQUE(plan,day))""")
    c.execute("""CREATE TABLE IF NOT EXISTS creative_references(
        id INTEGER PRIMARY KEY,author INTEGER NOT NULL REFERENCES users(id),plan INTEGER REFERENCES creative_plans(id) ON DELETE CASCADE,
        kind TEXT NOT NULL,name TEXT NOT NULL,url TEXT NOT NULL DEFAULT '',report TEXT NOT NULL,product TEXT NOT NULL,
        evidence TEXT NOT NULL,created INTEGER NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS creative_deliveries(
        id INTEGER PRIMARY KEY,day INTEGER NOT NULL REFERENCES creative_days(id) ON DELETE CASCADE,
        account INTEGER NOT NULL REFERENCES accounts(id),job INTEGER NOT NULL UNIQUE REFERENCES jobs(id),
        due INTEGER NOT NULL,created INTEGER NOT NULL,UNIQUE(day,account))""")
    c.execute("""INSERT OR IGNORE INTO creative_deliveries(day,account,job,due,created)
        SELECT d.id,j.account,j.id,j.due,j.created FROM creative_days d JOIN jobs j ON j.id=d.delivery_job
        WHERE d.delivery_job IS NOT NULL AND j.account IS NOT NULL""")
    c.execute('CREATE INDEX IF NOT EXISTS creative_plan_days ON creative_days(plan,day)')
    c.execute('CREATE INDEX IF NOT EXISTS creative_days_work ON creative_days(work,updated)')
    c.execute("""UPDATE creative_days SET work='review',updated=? WHERE work='rendering'
                 AND video IN (SELECT id FROM videos WHERE status='done')""",(now(),))
    c.execute("""UPDATE creative_days SET work='failed',error='视频合成中断，请检查原工程。',updated=? WHERE work='rendering'
                 AND video IN (SELECT id FROM videos WHERE status='failed')""",(now(),))
    c.execute("""UPDATE creative_days SET work='failed',error='恢复后须核实原任务，未重新投放。',updated=?
                 WHERE work='sending'""",(now(),))


def plan_access(c,u,pid):
    p=get(c,'creative_plans',number(pid));check_owner(u,p['author']);return p


def day_access(c,u,i):
    d=get(c,'creative_days',number(i));plan_access(c,u,d['plan']);return d


def view_plan(c,p):
    rows=allrows(c,'SELECT * FROM creative_days WHERE plan=? ORDER BY ordinal',p['id'])
    for d in rows:
        d['deliveries']=allrows(c,"""SELECT cd.id,cd.account,cd.due,cd.job,j.title,j.status,j.result,a.channel,a.name
            FROM creative_deliveries cd JOIN jobs j ON j.id=cd.job JOIN accounts a ON a.id=cd.account
            WHERE cd.day=? ORDER BY cd.id""",d['id'])
        d['delivery']=one(c,'SELECT id,account,title,status,due,result FROM jobs WHERE id=?',d['delivery_job']) if d['delivery_job'] else None
        d['video_record']=one(c,'SELECT id,title,status,error FROM videos WHERE id=?',d['video']) if d['video'] else None
        d['calendar_date']=(date.fromisoformat(p['start_date'])+timedelta(days=d['ordinal'])).isoformat()
    return dict(p,strategy=json.loads(p['strategy'] or '[]'),days=rows)


@router.get('/accounts')
def accounts(u=Depends(current)):
    with db() as c:
        rows=[]
        for a in allrows(c,'SELECT id,channel,name,remote_id FROM accounts ORDER BY channel,name'):
            if a['channel'] not in CHANNELS:continue
            try:r=delivery.route(c,a)
            except Exception:r=''
            rows.append(dict(id=a['id'],channel=a['channel'],name=a['name'],route=r or '待核实接入'))
    return dict(accounts=rows,writable=u['role']=='admin',channels=CHANNELS)


@router.get('')
def listing(u=Depends(current)):
    clause,args=('1',[]) if u['role']=='admin' else ('author=?',[u['id']])
    with db() as c:
        plans=[view_plan(c,p) for p in allrows(c,f'SELECT * FROM creative_plans WHERE {clause} ORDER BY updated DESC,id DESC',*args)]
        videos=allrows(c,"SELECT id,title,script,status,error,created FROM videos WHERE author=? ORDER BY id DESC LIMIT 100",u['id'])
    return dict(plans=plans,videos=videos)


@router.post('')
def create(b:dict,u=Depends(current)):
    admin(u);biz=planner_content.business(b,'')
    throttle(('planner',u['id']),12,60)
    start=clean(b.get('start_date') or date.today().isoformat(),10,True)
    try:dt=date.fromisoformat(start)
    except ValueError:fail('开始日期请填写 YYYY-MM-DD。')
    if not date.today()<=dt<=date.today()+timedelta(days=365):fail('计划开始日须在今天至一年内。')
    source=None
    if b.get('benchmark'):
        with db() as c:
            r=get(c,'creative_references',number(b['benchmark']));check_owner(u,r['author']);source=json.loads(r['report'])
    rows=planner_content.calendar(biz,source)
    strategy=planner_content.strategy(biz,source)
    advice={'model':'本地规则','advice':'按已填写资料规划，缺少依据的价格及宣传承诺请人工补充。','topics_generated':False}
    inputs=[*biz.values(),str(source or {})[:2600]]
    if b.get('ai') is True:
        with db() as c:
            if documents.blocked(c,*inputs):fail(documents.RESTRICTED)
        advice=planner_content.improve(biz,source or {},rows)
    with db(True) as c:
        if documents.blocked(c,*inputs,advice['advice'],*(r['topic'] for r in rows)):
            fail(documents.RESTRICTED)
        i=c.execute("""INSERT INTO creative_plans(author,company,product,audience,goal,facts,action,start_date,created,updated,
                       strategy,advice,planner_model,topics_generated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (u['id'],biz['company'],biz['product'],biz['audience'],biz['goal'],biz['facts'],biz['action'],start,now(),now(),
                     json.dumps(strategy,ensure_ascii=False),advice['advice'],advice['model'],int(advice['topics_generated']))).lastrowid
        for n,r in enumerate(rows):
            c.execute("""INSERT INTO creative_days(plan,ordinal,day,topic,category,point,cue,created,updated)
                         VALUES(?,?,?,?,?,?,?,?,?)""",(i,n,n+1,r['topic'],r['category'],r['point'],r['cue'],now(),now()))
        log(c,u,'创建30天内容计划',i)
        return dict(plan=view_plan(c,get(c,'creative_plans',i)),**advice)


@router.get('/references')
def refs(u=Depends(current)):
    clause,args=('1',[]) if u['role']=='admin' else ('r.author=?',[u['id']])
    with db() as c:
        return [dict(r,report=json.loads(r['report']),evidence=json.loads(r['evidence']))
                for r in allrows(c,f'SELECT r.* FROM creative_references r WHERE {clause} ORDER BY id DESC LIMIT 100',*args)]


@router.post('/references')
def reference(b:dict,u=Depends(current)):
    admin(u);r=planner_references.analyze(b,u)
    with db(True) as c:
        pid=number(b['plan']) if b.get('plan') else None
        if pid:plan_access(c,u,pid)
        i=c.execute("""INSERT INTO creative_references(author,plan,kind,name,url,report,product,evidence,created)
                       VALUES(?,?,?,?,?,?,?,?,?)""",(u['id'],pid,r['kind'],r['name'],r['url'],
            json.dumps({k:r[k] for k in ('report','focus','style','samples','cuts')},ensure_ascii=False),
            clean(b.get('product'),80,True),json.dumps(r['evidence'],ensure_ascii=False),now())).lastrowid
        log(c,u,'保存授权参考分析',i)
    return dict(r,id=i)


@router.post('/{i}/topic')
def topic(i:int,b:dict,u=Depends(current)):
    title=clean(b.get('topic'),180,True)
    with db(True) as c:
        d=day_access(c,u,i)
        if d['work']!='planned':fail('已进入制作或发布流程，不能直接改写。',409)
        c.execute('UPDATE creative_days SET topic=?,revision=revision+1,updated=? WHERE id=?',(title,now(),i))
    return {'ok':True}


@router.post('/{i}/script')
def script(i:int,b:dict,u=Depends(current)):
    mode=choice(b.get('mode','rules'),('rules','model'))
    platform=clean(b.get('platform'),24) or '通用'
    tone=clean(b.get('tone'),80)
    with db() as c:
        d=dict(day_access(c,u,i));p=plan_access(c,u,d['plan'])
        biz={k:p[k] for k in ('company','product','audience','goal','facts','action')}
        brief=planner_content.brief(biz,d)
        if documents.blocked(c,brief,platform,tone):fail(documents.RESTRICTED)
        if mode=='model':docs=documents.for_usage(c,None,'content')
    if mode=='model':
        out=intelligence.generate('content',brief,docs,{'platform':platform,'tone':tone})
        text,post=planner_content.extract(out['text']);maker=out['model']
    else:
        text=planner_content.script(biz,d);post=f'{d["topic"]}。围绕{biz["product"]}分享实际经验。{biz["action"]}。';maker='本地规则'
    with db(True) as c:
        if documents.blocked(c,brief,platform,tone,text,post):fail(documents.RESTRICTED)
        if mode=='model' and not documents.references_current(c,docs,out,None,'content'):
            fail('引用资料已变化，请重新生成。',409)
        cur=day_access(c,u,i)
        if cur['revision']!=d['revision'] or cur['work'] not in ('planned','failed'):fail('生成过程中日历已变化，请重试。',409)
        c.execute("UPDATE creative_days SET script=?,post=?,work='planned',error='',revision=revision+1,updated=? WHERE id=?",
                  (clean(text,1200,True),clean(post,1500),now(),i))
    return dict(script=text,post=post,model=maker)


@router.post('/{i}/save')
def save(i:int,b:dict,u=Depends(current)):
    admin(u)
    with db(True) as c:
        d=day_access(c,u,i)
        if d['work'] not in ('planned','failed'):fail('该选题已进入制作或发布流程。',409)
        title=clean(b.get('topic'),180,True);text=clean(b.get('script'),1200,True);post=clean(b.get('post'),1500)
        aid=number(b['account']) if b.get('account') else None
        if aid and get(c,'accounts',aid)['channel'] not in CHANNELS:fail('账号须属于四大平台。')
        due=number(b['due'],now(),now()+365*86400) if b.get('due') else None
        c.execute("""UPDATE creative_days SET topic=?,script=?,post=?,account=?,due=?,work='planned',
                     video=NULL,delivery_job=NULL,error='',revision=revision+1,updated=? WHERE id=?""",
                  (title,text,post,aid,due,now(),i))
    return {'ok':True}


def mode_choices():
    return ('semantic','product','template','beat','presenter','avatar','custom')


@router.post('/render')
def render(b:dict,u=Depends(current)):
    admin(u)
    items=b.get('items')
    if not isinstance(items,list) or not 1<=len(items)<=10:fail('每批最多生成十条视频。')
    modes=b.get('modes') or {}
    if not isinstance(modes,dict):fail('混剪方式参数有误。')
    if b.get('confirmed') is not True:fail('请确认脚本、素材授权与服务费用。')
    try:
        import remix_plan  # noqa: F401
    except ImportError:
        fail('混剪服务尚未就绪，请稍后重试。',503)
    ids=[number(x.get('day')) for x in items if isinstance(x,dict)]
    if len(ids)!=len(items) or len(set(ids))!=len(ids):fail('选题编号重复或无效。')
    throttle(('planner-render',u['id']),10,60)
    requests=[]
    with db() as c:
        active=one(c,"SELECT count(*) n FROM creative_days WHERE work='rendering'")['n']
        if active+len(ids)>10:fail('制作队列最多 10 条，请分批。',429)
        for did in ids:
            d=day_access(c,u,did);plan=plan_access(c,u,d['plan'])
            if d['work'] not in ('planned','failed') or not d['script']:fail('每个选题都要先写好口播。')
            raw=(b.get('assets') or {}).get(str(did),[]) if isinstance(b.get('assets') or {},dict) else (b.get('assets') or [])
            chosen=remix.assets(c,u,list(dict.fromkeys(number(x) for x in raw)))
            chosen=[a for a in chosen if a['kind'] in ('image','video')]
            if not chosen:fail('请选择本人拥有的图片或视频素材。')
            music=number(b['music']) if b.get('music') else None
            if music and remix.assets(c,u,[music])[0]['kind']!='audio':fail('背景音乐必须是本人上传的音频素材。')
            mode=choice(modes.get(str(did),'semantic'),mode_choices())
            audible={a['id'] for a in chosen if a['kind']=='video' and a['metadata'].get('audio') is True}
            requests.append((d,dict(assets=[a['id'] for a in chosen],music=music,title=d['topic'],script=d['script'],
                                    seconds=3,mode=mode,count=1,original=bool(audible)),audible))
    # Analysis can write its cache. Finish the read transaction before planning.
    entries=[]
    for d,request,audible in requests:
        result=remix.plan(request,u)
        if len(result.get('plans',[]))!=1:fail('此日历操作一次制作一个视频。')
        planned=result['plans'][0]
        content=planned['content']
        # A mixed library can yield a storyboard with only stills or silent shots.
        content['original']=any(s['asset'] in audible for s in content['scenes'])
        entries.append((d,planned))
    created=[]
    with db(True) as c:
        for d,planned in entries:
            fresh=day_access(c,u,d['id'])
            if fresh['revision']!=d['revision'] or fresh['work'] not in ('planned','failed'):fail('计划已变化，请刷新。',409)
            result=remix.enqueue(c,[planned],u);vid=result['videos'][0]
            c.execute("UPDATE creative_days SET work='rendering',video=?,delivery_job=NULL,error='',revision=revision+1,updated=? WHERE id=?",
                      (vid,now(),d['id']))
            created.append({'day':d['id'],'video':vid})
        log(c,u,'提交日历视频',','.join(str(r['video']) for r in created))
    return {'items':created}


@router.post('/{i}/approve')
def approve(i:int,b:dict,u=Depends(current)):
    admin(u)
    if b.get('confirmed') is not True:fail('请完整预览并核对事实与素材授权。')
    with db(True) as c:
        d=day_access(c,u,i)
        if d['work'] not in ('review','approved'):fail('视频尚未完成。')
        p=plan_access(c,u,d['plan'])
        v=get(c,'videos',number(b.get('video') or d['video']))
        if v['author'] not in (p['author'],u['id']) or v['id']!=d['video'] or v['status']!='done':fail('请选择这条日历对应的本人已完成视频。')
        check_publish(c,v['id'])
        c.execute("UPDATE creative_days SET work='approved',error='',updated=? WHERE id=?",(now(),i))
    return {'ok':True}


@router.post('/publish')
def publish(b:dict,u=Depends(current)):
    admin(u)
    items=b.get('items')
    if b.get('confirmed') is not True:fail('请核对账号、发布文案和时间。')
    if not isinstance(items,list) or not 1<=len(items)<=30:fail('每次最多提审30个账号任务。')
    with db(True) as c:
        rows=[]
        pairs=set()
        for x in items:
            if not isinstance(x,dict):fail('提交项无效。')
            d=day_access(c,u,number(x.get('day')))
            if d['work']!='approved':
                if d['work']=='queued':fail('该内容已提交发布审核，未创建重复任务。',409)
                fail('仅已审核成片可提审。',409)
            p=plan_access(c,u,d['plan'])
            video=get(c,'videos',number(x.get('video') or d['video']))
            if video['id']!=d['video'] or video['author'] not in (p['author'],u['id']) or video['status']!='done':fail('成片不匹配。')
            check_publish(c,video['id'])
            a=get(c,'accounts',number(x.get('account')))
            if a['channel'] not in CHANNELS:fail('账号仅支持四大平台。')
            pair=(d['id'],a['id'])
            if pair in pairs or one(c,'SELECT id FROM creative_deliveries WHERE day=? AND account=?',*pair):
                fail('同一内容不能重复提交给同一账号。',409)
            pairs.add(pair)
            due=number(x.get('due') or now(),now(),now()+365*86400)
            rows.append((d,video,a,due))
        busy=one(c,"SELECT count(*) n FROM jobs WHERE status IN ('pending','approved','scheduled','sending')")['n']
        if busy+len(rows)>200:fail('发布审核队列繁忙。',429)
        jobs=[]
        for d,v,a,due in rows:
            jid=c.execute("""INSERT INTO jobs(key,kind,account,lead,title,body,video_id,status,creator,due,created,sent_to)
                            VALUES(?,'publish',?,NULL,?,?,?,'pending',?,?,?,'')""",
                         (os.urandom(16).hex(),a['id'],d['topic'],d['post'] or d['script'],v['id'],u['id'],due,now())).lastrowid
            c.execute('INSERT INTO creative_deliveries(day,account,job,due,created) VALUES(?,?,?,?,?)',
                      (d['id'],a['id'],jid,due,now()))
            c.execute("UPDATE creative_days SET work='queued',account=?,due=?,delivery_job=?,updated=? WHERE id=?",
                      (a['id'],due,jid,now(),d['id']))
            jobs.append(jid)
        log(c,u,'日历视频提审',','.join(map(str,jobs)))
    return {'jobs':jobs}


@router.delete('/{i}')
def remove(i:int,u=Depends(current)):
    admin(u)
    with db(True) as c:
        d=day_access(c,u,i)
        if d['work'] not in ('planned','failed'):fail('只允许删除未提交或失败的内容。')
        c.execute("UPDATE creative_days SET work='cancelled',updated=? WHERE id=?",(now(),i))
    return {'ok':True}


def tick():
    with db(True) as c:
        rows=allrows(c,"SELECT d.id,v.status,v.error FROM creative_days d JOIN videos v ON v.id=d.video WHERE d.work='rendering' LIMIT 50")
        for r in rows:
            if r['status']=='done':
                c.execute("UPDATE creative_days SET work='review',error='',updated=? WHERE id=? AND work='rendering'",(now(),r['id']))
            elif r['status']=='failed':
                c.execute("UPDATE creative_days SET work='failed',error=?,updated=? WHERE id=? AND work='rendering'",
                          ((r['error'] or '视频合成失败。')[:240],now(),r['id']))
        return bool(rows)


def worker(stop):
    while not stop.wait(5):
        try:tick()
        except Exception:logging.exception('Planner worker error')
