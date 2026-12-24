"""Current access rules are applied at retrieval time, including queued work and web chat."""
from fastapi import APIRouter,Depends
from security import current
from store import admin,allrows,choice,clean,db,fail,get,log,now,number,one

router=APIRouter(prefix='/api/documents')


def migrate(c):
    c.execute("""CREATE TABLE IF NOT EXISTS org_units(
        user INTEGER PRIMARY KEY REFERENCES users(id),unit TEXT NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS doc_policies(
        doc INTEGER PRIMARY KEY REFERENCES docs(id) ON DELETE CASCADE,
        scope TEXT NOT NULL,unit TEXT NOT NULL,expires INTEGER NOT NULL,version INTEGER NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS doc_history(
        id INTEGER PRIMARY KEY,doc INTEGER NOT NULL REFERENCES docs(id) ON DELETE CASCADE,
        title TEXT NOT NULL,category TEXT NOT NULL,body TEXT NOT NULL,version INTEGER NOT NULL,
        actor TEXT NOT NULL,created INTEGER NOT NULL, UNIQUE(doc,version))""")
    c.execute("""CREATE TABLE IF NOT EXISTS doc_gaps(
        id INTEGER PRIMARY KEY,author INTEGER NOT NULL REFERENCES users(id),question TEXT NOT NULL,
        hits INTEGER NOT NULL,created INTEGER NOT NULL,resolved INTEGER NOT NULL DEFAULT 0)""")
    c.execute('CREATE INDEX IF NOT EXISTS gap_by_user ON doc_gaps(author,resolved)')


def active(alias='d'):
    return f"""NOT EXISTS (SELECT 1 FROM doc_policies p WHERE p.doc={alias}.id
        AND p.expires>0 AND p.expires<=unixepoch())"""


def visible(c,u=None,categories=None,*,manage=False,metadata=False):
    fields='d.id,d.title,d.category,d.author,d.created' if metadata else 'd.*'
    args=[]
    cond=[]
    if not (manage and u and u['role']=='admin'):cond.append(active())
    if not u:
        cond.append("coalesce(p.scope,'team')='team' AND d.category IN ('公开营销','公开客服')")
    elif u['role']!='admin':
        cond.append("""(coalesce(p.scope,'team')='team' OR
            (p.scope='unit' AND p.unit=(SELECT unit FROM org_units WHERE user=?)))""")
        args.append(u['id'])
    if categories:
        cond.append('d.category IN ('+','.join('?' for _ in categories)+')')
        args.extend(categories)
    sql=f"""SELECT {fields},coalesce(p.scope,'team') scope,coalesce(p.unit,'') unit,
            coalesce(p.expires,0) expires,coalesce(p.version,1) version
            FROM docs d LEFT JOIN doc_policies p ON d.id=p.doc"""
    return allrows(c,sql+' WHERE '+(' AND '.join(cond) or '1')+' ORDER BY d.id DESC',*args)


def policy(c,i):
    return one(c,'SELECT * FROM doc_policies WHERE doc=?',i) or dict(scope='team',unit='',expires=0,version=1)


def save(c,i,b,u):
    prior=get(c,'docs',i) if i else None
    old=policy(c,i) if prior else {}
    if prior and 'version' in b and old['version']!=number(b['version']):
        fail('资料已被修改，刷新后重新核对',409)
    title=clean(b.get('title'),100,True)
    body=clean(b.get('body'),50000,True)
    category=clean(b.get('category'),24) or '其他'
    scope=choice(b.get('scope',old.get('scope','team')),('team','admin','unit'))
    unit=clean(b.get('unit',old.get('unit')),40,True) if scope=='unit' else ''
    expires=number(b.get('expires',old.get('expires',0)),0,4102444800)
    if category in ('公开客服','公开营销') and scope!='team':fail('公开资料必须允许全员查阅，请先更换分类')
    version=old.get('version',0)+1
    values=(title,body,category,u['name'],now())
    if prior:
        c.execute("""INSERT INTO doc_history(doc,title,category,body,version,actor,created)
            VALUES(?,?,?,?,?,?,?)""",(i,prior['title'],prior['category'],prior['body'],old['version'],prior['author'],prior['created']))
        c.execute('UPDATE docs SET title=?,body=?,category=?,author=?,created=? WHERE id=?',(*values,i))
    else:
        i=c.execute('INSERT INTO docs(title,body,category,author,created) VALUES(?,?,?,?,?)',values).lastrowid
    c.execute('INSERT OR REPLACE INTO doc_policies VALUES(?,?,?,?,?)',(i,scope,unit,expires,version))
    if one(c,'SELECT sum(length(body)) n FROM docs')['n']>3000000:fail('本地知识库容量为 300 万字，请归档过期文档')
    log(c,u,'保存知识版本 '+str(version),i)
    return {'id':i,'version':version}


def gap(c,u,question):
    question=question[:300]
    match=one(c,'SELECT id FROM doc_gaps WHERE resolved=0 AND author=? AND question=?',u['id'],question)
    if match:c.execute('UPDATE doc_gaps SET hits=hits+1,created=? WHERE id=?',(now(),match['id']))
    else:c.execute('INSERT INTO doc_gaps(author,question,hits,created) VALUES(?,?,1,?)',(u['id'],question,now()))


@router.get('')
def catalog(u=Depends(current)):
    with db() as c:
        managed=u['role']=='admin'
        return dict(items=visible(c,u,manage=managed,metadata=True),
            units=allrows(c,'SELECT * FROM org_units') if managed else [],
            gaps=allrows(c,"""SELECT * FROM doc_gaps WHERE resolved=0 AND (author=? OR ?)
                ORDER BY hits DESC,created DESC LIMIT 150""",u['id'],managed))


@router.post('/units')
def assign(b:dict,u=Depends(current)):
    admin(u)
    with db(True) as c:
        member=get(c,'users',b.get('user'))['id']
        unit=clean(b.get('unit'),40)
        c.execute('INSERT OR REPLACE INTO org_units VALUES(?,?)',(member,unit))
        log(c,u,'设置成员资料权限',member)
    return {'ok':True}


@router.post('/resolve')
def resolve(b:dict,u=Depends(current)):
    admin(u)
    with db(True) as c:
        i=get(c,'doc_gaps',b.get('id'))['id']
        c.execute('UPDATE doc_gaps SET resolved=? WHERE id=?',(now(),i))
        log(c,u,'完成缺口复核',i)
    return {'ok':True}


@router.post('/policy')
def update(b:dict,u=Depends(current)):
    admin(u)
    with db(True) as c:
        d=get(c,'docs',b.get('id'))
        return save(c,d['id'],{**d,**{k:b.get(k) for k in ('scope','unit','expires','version')}},u)


@router.get('/history/{i}')
def history(i:int,u=Depends(current)):
    admin(u)
    with db() as c:
        return allrows(c,'SELECT * FROM doc_history WHERE doc=? ORDER BY version DESC LIMIT 60',i)


@router.post('/rollback')
def rollback(b:dict,u=Depends(current)):
    admin(u)
    with db(True) as c:
        row=get(c,'doc_history',b.get('history'))
        d=get(c,'docs',row['doc'])
        # Never publish an older internal passage as a public answer by rolling back.
        if d['category']!=row['category'] and d['category'] in ('公开客服','公开营销'):
            fail('请先将资料调整为内部分类再恢复旧正文')
        return save(c,d['id'],{**d,'title':row['title'],'body':row['body'],'version':b.get('version')},u)
