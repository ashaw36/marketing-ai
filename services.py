"""Private recruitment and contract records. Every transition is human initiated."""
import csv
import json
import re
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends

import acquisition
import intelligence
from security import current
from store import admin, allrows, choice, clean, db, fail, get, log, now, number, one

router = APIRouter(prefix='/api/services')
CST = timezone(timedelta(hours=8))
INITIAL = {'role':'招聘中','candidate':'待沟通','law':'已登记','contract':'待初审'}
SIZES = {'role':6000,'candidate':16000,'law':16000,'contract':60000}
STEPS = {
    'role':('招聘中','暂停招聘','已关闭'),
    'candidate':('待沟通','沟通中','已预约','面试完成','待反馈','已归档'),
    'law':('已登记','已撤回'),
    'contract':('待初审','待复核','需补充','复核已记录'),
}


def migrate(c):
    c.execute("""CREATE TABLE IF NOT EXISTS service_cases(
        id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL,
        parent INTEGER REFERENCES service_cases(id), external TEXT NOT NULL DEFAULT '',
        title TEXT NOT NULL, body TEXT NOT NULL, meta TEXT NOT NULL, status TEXT NOT NULL,
        creator INTEGER NOT NULL REFERENCES users(id), version INTEGER NOT NULL DEFAULT 1,
        due INTEGER, created INTEGER NOT NULL, updated INTEGER NOT NULL)""")
    c.execute("""CREATE UNIQUE INDEX IF NOT EXISTS service_external
              ON service_cases(parent,external) WHERE external!=''""")
    c.execute("CREATE INDEX IF NOT EXISTS service_kind ON service_cases(kind,updated)")
    c.execute("""CREATE TABLE IF NOT EXISTS service_events(
        id INTEGER PRIMARY KEY AUTOINCREMENT, item INTEGER NOT NULL REFERENCES service_cases(id) ON DELETE CASCADE,
        author INTEGER NOT NULL REFERENCES users(id), kind TEXT NOT NULL, body TEXT NOT NULL,
        meta TEXT NOT NULL, created INTEGER NOT NULL)""")
    c.execute("CREATE INDEX IF NOT EXISTS service_timeline ON service_events(item,id)")


def _admin(u=Depends(current)):
    admin(u)
    return u


def _date(value):
    try:
        return date.fromisoformat(clean(value,10,True)).isoformat()
    except ValueError:
        fail('请填写有效的日期')


def _applicable(r):
    m=r['meta']
    today=datetime.now(CST).date().isoformat()
    if r['status']=='已撤回':
        return '已撤回'
    if m['effective']>today:
        return '未生效'
    if m['until'] and m['until']<today:
        return '已过期'
    return '登记有效期内'


def _load(c,i,kind=None):
    r=get(c,'service_cases',i)
    if kind and r['kind']!=kind:
        fail('引用记录的类型不正确')
    r['meta']=json.loads(r['meta'])
    if r['kind']=='law':
        r['validity']=_applicable(r)
    return r


def _add(c,u,i,kind,body,meta=None):
    c.execute("""INSERT INTO service_events(item,author,kind,body,meta,created)
              VALUES(?,?,?,?,?,?)""",(i,u['id'],kind,body,json.dumps(meta or {},ensure_ascii=False),now()))
    log(c,u,'企业服务 · '+kind,i)


def _proof(b):
    if b.get('authorized') is not True:
        fail('请先确认拥有处理这批资料的权限，且已移除无关个人信息')
    return clean(b.get('proof'),240,True)


def _law(b):
    url=clean(b.get('source'),1000,True)
    try:
        parsed=urlsplit(url)
        valid=parsed.scheme=='https' and parsed.hostname and not parsed.username and not re.search(r'\s|\\',url)
    except ValueError:
        valid=False
    if not valid:
        fail('请填写可供核对的 HTTPS 法规来源页面')
    start=_date(b.get('effective'))
    end=_date(b.get('until')) if b.get('until') else ''
    if end and end<start:
        fail('最后有效日不可早于生效日')
    return dict(source=url,article=clean(b.get('article'),150,True),region=clean(b.get('region'),100,True),
                effective=start,until=end)


def _create(c,u,kind,title,body,meta,parent=None,external=''):
    i=c.execute("""INSERT INTO service_cases(kind,parent,external,title,body,meta,status,creator,created,updated)
              VALUES(?,?,?,?,?,?,?,?,?,?)""",(kind,parent,external,title,body,json.dumps(meta,ensure_ascii=False),
                                             INITIAL[kind],u['id'],now(),now())).lastrowid
    _add(c,u,i,'建立档案',INITIAL[kind])
    return i


def _role(c,i):
    role=_load(c,i,'role')
    if role['status']!='招聘中':
        fail('请先恢复岗位招聘')
    return role['id']


@router.post('/cases')
def create(b:dict,u=Depends(_admin)):
    kind=choice(b.get('kind'),list(INITIAL))
    title=clean(b.get('title'),120,True)
    body=clean(b.get('body'),SIZES[kind],True)
    parent=None
    meta={}
    with db(True) as c:
        if kind=='candidate':
            parent=_role(c,b.get('parent'))
            meta={'proof':_proof(b),'source':clean(b.get('source'),100,True)}
        if kind=='contract':
            meta={'proof':_proof(b),'reference':clean(b.get('reference'),120,True)}
        if kind=='law':
            meta=_law(b)
        i=_create(c,u,kind,title,body,meta,parent)
    return {'id':i}


def _ats(text):
    aliases={'姓名':'title','候选人':'title','name':'title','候选人姓名':'title','title':'title',
             '外部编号':'external','候选人编号':'external','candidate_id':'external','id':'external',
             '简历':'body','经历':'body','工作经历':'body','resume':'body','简历摘要':'body'}
    result=[]
    seen=set()
    headers=None
    try:
        for row in acquisition._csv_rows(text.encode('utf-8')):
            if not any(x.strip() for x in row):
                continue
            if headers is None:
                parsed=[aliases.get(col.strip().lower()) for col in row]
                if any(parsed.count(k)!=1 for k in ('title','external','body')):
                    fail('CSV 表头需包含且只包含一组候选人编号、姓名、简历')
                headers=parsed
                continue
            if len(row)!=len(headers):
                fail('CSV 列数不一致，请检查引号和换行')
            data=dict(zip(headers,row))
            code=clean(data.get('external'),100,True)
            if code in seen:
                fail('同一表格内存在重复候选人编号，请先核对')
            seen.add(code)
            result.append(dict(external=code,title=clean(data.get('title'),120,True),
                               body=clean(data.get('body'),SIZES['candidate'],True)))
            if len(result)>100:
                fail('单次最多 100 位候选人，请拆分后导入')
    except (ValueError,csv.Error):
        fail('CSV 格式无效，请使用 UTF-8 编码并检查分隔符')
    if not result:
        fail('没有找到可导入的候选人')
    return result


@router.post('/ats')
def import_ats(b:dict,u=Depends(_admin)):
    proof=_proof(b)
    source=clean(b.get('source'),60,True)
    records=_ats(clean(b.get('csv'),200000,True))
    commit=b.get('confirm') is True
    with db(commit) as c:
        parent=_role(c,b.get('parent'))
        result=[]
        for row in records:
            external=json.dumps([source,row['external']],ensure_ascii=False)
            exists=one(c,'SELECT id FROM service_cases WHERE parent=? AND external=?',parent,external)
            created=None
            if commit and not exists:
                created=_create(c,u,'candidate',row['title'],row['body'],
                                {'proof':proof,'source':source,'code':row['external']},parent,external)
            result.append(dict(title=row['title'],code=row['external'],duplicate=bool(exists),id=created))
    return {'items':result,'created':sum(r['id'] is not None for r in result)}


@router.get('/cases')
def cases(kind:str,q:str='',parent:int=0,status:str='',page:int=1,u=Depends(_admin)):
    choice(kind,list(INITIAL))
    where='a.kind=?'
    args=[kind]
    if parent:
        where+=' AND a.parent=?'
        args.append(number(parent))
    if status:
        where+=' AND a.status=?'
        args.append(choice(status,STEPS[kind]))
    if q:
        where+=' AND instr(lower(a.title||a.body||a.meta),lower(?))>0'
        args.append(clean(q,120))
    with db() as c:
        total=one(c,'SELECT count(*) n FROM service_cases a WHERE '+where,*args)['n']
        rows=allrows(c,"""SELECT a.id,a.title,a.status,a.updated,a.due,a.parent,p.title role,a.version,
                     CASE WHEN a.kind='law' THEN a.meta END meta
                     FROM service_cases a LEFT JOIN service_cases p ON p.id=a.parent WHERE """+where+
                     " ORDER BY a.due IS NULL,a.due,a.updated DESC,a.id DESC LIMIT 50 OFFSET ?",
                     *args,(number(page,1,1000000)-1)*50)
        for r in rows:
            if kind=='law':
                r['meta']=json.loads(r['meta'])
                r['validity']=_applicable(r)
    return dict(items=rows,total=total,statuses=STEPS[kind])


@router.get('/cases/{i}')
def detail(i:int,u=Depends(_admin)):
    with db() as c:
        r=_load(c,i)
        r['events']=allrows(c,"""SELECT e.kind,e.body,e.meta,e.created,u.name author FROM service_events e
                           JOIN users u ON u.id=e.author WHERE e.item=? ORDER BY e.id DESC""",i)
        for ev in r['events']:
            ev['meta']=json.loads(ev['meta'])
            if ev['kind']=='条款依据':
                ev['validity']=_load(c,ev['meta']['law'],'law')['validity']
        if r['kind']=='candidate':
            role=_load(c,r['parent'],'role')
            r['role']=role['title']
            r['analysis']=intelligence._hr(role['body']+'\n简历：'+r['body'],role['title'])
            r['draft']=f"您好，我们正在招聘{r['role']}。您方便介绍一次与岗位相关的项目经历，以及您本人承担的工作吗？如有意向，也欢迎告知近期方便交流的时间。"
        if r['kind']=='role':
            r['analysis']=intelligence._hr(r['body'],r['title'])
            r['candidates']=one(c,'SELECT count(*) n FROM service_cases WHERE parent=?',i)['n']
        if r['kind']=='contract':
            r['analysis']=intelligence._legal(r['body'])
        r['statuses']=STEPS[r['kind']]
    return r


def _evidence(c,r,b):
    law=_load(c,b.get('law'),'law')
    if law['validity']!='登记有效期内':
        fail('依据已撤回或不在登记有效期内，请重新核实')
    quote=clean(b.get('quote'),1600,True)
    if quote not in r['body']:
        fail('未在合同中找到该条款，请从原文中直接选取')
    citation=clean(b.get('citation'),1600,True)
    if citation not in law['body']:
        fail('引用条文必须出自对应法规原文')
    return {'law':law['id'],'title':law['title'],'quote':quote,'citation':citation,
            'line':r['body'][:r['body'].index(quote)].count('\n')+1,**law['meta']}


def _review(c,r,b):
    if r['status']!='待复核':
        fail('请先提交含条款证据的复核申请')
    decision=choice(b.get('decision'),['需补充','复核已记录'])
    if decision=='复核已记录':
        events=allrows(c,"""SELECT kind,meta FROM service_events WHERE item=?
                       AND kind IN ('条款依据','复核意见') ORDER BY id DESC""",r['id'])
        for ev in events:
            if ev['kind']=='复核意见':
                break
            law=_load(c,json.loads(ev['meta'])['law'],'law')
            if law['validity']!='登记有效期内':
                fail('本轮依据已失效，请退回补充并重新登记有效依据')
    return decision


@router.post('/cases/{i}/progress')
def progress(i:int,b:dict,u=Depends(_admin)):
    action=choice(b.get('action'),['note','draft','appointment','status','evidence','review'])
    body=clean(b.get('body'),4000,True)
    if action not in ('note','draft') and b.get('confirm') is not True:
        fail('请由经办人核实后确认')
    with db(True) as c:
        r=_load(c,i)
        if r['version']!=b.get('version'):
            fail('已有人更新此记录，请刷新后重试',409)
        k=r['kind']
        status,due=r['status'],r['due']
        meta={}
        if action=='note':
            kind='工作记录'
        elif action=='draft' and k=='candidate' and status!='已归档':
            kind='沟通草稿'
        elif action=='appointment' and k=='candidate' and status!='已归档':
            _role(c,r['parent'])
            due=number(b.get('due'),now()+1,now()+366*86400)
            if one(c,"SELECT id FROM service_cases WHERE due=? AND id!=?",due,i):
                fail('此时间已有其他面试预约，请核对排期')
            status,kind='已预约','面试预约'
            meta={'due':due}
        elif action=='status' and k!='contract':
            status=choice(b.get('status'),list(STEPS[k]))
            if status==r['status'] or status=='已预约' or (k=='law' and r['status']=='已撤回'):
                fail('状态不可用，请核对操作')
            if k=='role' and status!='招聘中' and one(c,"SELECT 1 FROM service_cases WHERE parent=? AND due IS NOT NULL",i):
                fail('该岗位仍有预约，请先处理预约')
            kind='进度变更'
            due=None
        elif action=='evidence' and k=='contract':
            meta=_evidence(c,r,b)
            kind,status='条款依据','待复核'
        elif action=='review' and k=='contract':
            status=_review(c,r,b)
            kind='复核意见'
        else:
            fail('当前档案无法执行该操作')
        if status!=r['status']:
            meta.update(before=r['status'],after=status)
        c.execute("UPDATE service_cases SET status=?,due=?,updated=?,version=version+1 WHERE id=?",
                  (status,due,now(),i))
        _add(c,u,i,kind,body,meta)
    return {'id':i,'status':status}


@router.delete('/cases/{i}')
def erase_candidate(i:int,version:int,u=Depends(_admin)):
    with db(True) as c:
        r=_load(c,i,'candidate')
        if r['version']!=version:
            fail('资料已更新，请重新确认',409)
        if r['status']!='已归档':
            fail('请先确认归档并处理未完成预约')
        c.execute("DELETE FROM service_cases WHERE id=?",(i,))
        log(c,u,'企业服务 · 删除已归档候选人',i)
    return {'ok':True}
