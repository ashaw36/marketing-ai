"""Smart storyboard plans and author-scoped asset catalog."""
import json
from collections import Counter

from fastapi import APIRouter, Depends

import projects
from security import current, throttle
from store import db, allrows, one, clean, choice, fail, log, now
from projects import _integer, _mine

router = APIRouter(prefix='/api/remix')


def migrate(c):
    c.execute("""CREATE TABLE IF NOT EXISTS remix_analysis(
        asset INTEGER PRIMARY KEY REFERENCES project_assets(id) ON DELETE CASCADE,
        digest TEXT NOT NULL, report TEXT NOT NULL, labels TEXT, category TEXT, updated INTEGER NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS remix_items(
        id INTEGER PRIMARY KEY AUTOINCREMENT, author INTEGER NOT NULL REFERENCES users(id),
        kind TEXT NOT NULL, name TEXT NOT NULL, text TEXT NOT NULL, created INTEGER NOT NULL)""")
    c.execute("CREATE INDEX IF NOT EXISTS remix_by_author ON remix_items(author, id)")
    c.execute("CREATE INDEX IF NOT EXISTS remix_by_digest ON remix_analysis(digest, asset)")


def _selection(ids, limit=80):
    if not isinstance(ids, list) or not 1 <= len(ids) <= limit:
        fail(f'请选择 1 至 {limit} 项本人的已授权素材')
    return list(dict.fromkeys(_integer(i) for i in ids))


def assets(c, u, ids=None):
    params = [u['id']]
    where = 'a.author=?'
    if ids is not None:
        if not ids:
            return []
        ids = _selection(ids,500)
        where += ' AND a.id IN ('+','.join('?' for _ in ids)+')'
        params += ids
    rows = allrows(c, f"""SELECT a.*,r.report,r.labels,r.category,
        (SELECT min(s.asset) FROM remix_analysis s JOIN project_assets aa ON aa.id=s.asset
         WHERE s.digest=r.digest AND aa.author=a.author AND s.asset<a.id) duplicate
        FROM project_assets a LEFT JOIN remix_analysis r ON r.asset=a.id
        WHERE {where} ORDER BY a.id DESC""",*params)
    result = {}
    for row in rows:
        item = projects._asset(row)
        item['analysis'] = info = json.loads(row['report']) if row['report'] else None
        if info is not None:
            info['duplicate_of'] = row['duplicate']
            info['category'] = row['category'] or info['category']
            if row['labels'] is not None:
                info['tags'] = json.loads(row['labels'])
        result[row['id']] = item
    if ids is None:
        return list(result.values())
    if len(result) != len(ids):
        fail('所选素材已删除或不可用',404)
    return [result[i] for i in ids]


@router.get('')
def overview(u=Depends(current)):
    with db() as c:
        return dict(assets=assets(c,u), items=allrows(c,
            'SELECT id,kind,name,text,created FROM remix_items WHERE author=? ORDER BY id DESC',u['id']))


def _flag(b,name):
    value = b.get(name,False)
    if type(value) is not bool:
        fail('开关参数格式有误')
    return value


def _scan(ids,u,asr=False,ocr=False):
    import remix_analysis
    with db() as c:
        chosen = assets(c,u,ids)
        todo = []
        for a in chosen:
            info = a['analysis']
            if info and not (ocr and a['kind'] != 'audio' and not info['ocr']) and not (
                    asr and (a['kind']=='audio' or a['metadata'].get('audio')) and not info['transcript']):
                continue
            old = one(c,'SELECT report FROM remix_analysis WHERE asset=?',a['id'])
            row = _mine(c,'project_assets',a['id'],u['id'])
            todo.append((row,json.loads(old['report']) if old else None))
    if not todo:
        return chosen
    if not projects.ANALYSIS_SLOTS.acquire(False):
        fail('素材分析繁忙，请稍后重试',429)
    try:
        for row,previous in todo:
            digest, report = remix_analysis.analyze(row,previous,asr,ocr)
            with db(True) as c:
                _mine(c,'project_assets',row['id'],u['id'])
                c.execute("""INSERT INTO remix_analysis(asset,digest,report,updated)
                    VALUES(?,?,?,?) ON CONFLICT(asset) DO UPDATE SET digest=excluded.digest,
                    report=excluded.report,updated=excluded.updated""",
                    (row['id'],digest,json.dumps(report,ensure_ascii=False),now()))
    finally:
        projects.ANALYSIS_SLOTS.release()
    with db() as c:
        return assets(c,u,ids)


@router.post('/analyze')
def analyze(b:dict,u=Depends(current)):
    asr,ocr = _flag(b,'transcribe'),_flag(b,'ocr')
    ids = _selection(b.get('assets'),8 if asr or ocr else 80)
    return dict(assets=_scan(ids,u,asr,ocr))


@router.post('/assets/{i}')
def edit(i:int,b:dict,u=Depends(current)):
    import remix_analysis
    tags = b.get('tags')
    if tags is not None:
        if not isinstance(tags,list) or len(tags)>30:
            fail('请填写不超过 30 个标签')
        tags = list(dict.fromkeys(clean(t,32,True) for t in tags))
    category = b.get('category')
    if category is not None:
        choice(category,remix_analysis.CATEGORIES)
    _scan([i],u)
    with db(True) as c:
        _mine(c,'project_assets',i,u['id'])
        if tags is not None:
            c.execute('UPDATE remix_analysis SET labels=? WHERE asset=?',(json.dumps(tags,ensure_ascii=False),i))
        if category is not None:
            c.execute('UPDATE remix_analysis SET category=? WHERE asset=?',(category,i))
        log(c,u,'修订媒体标签',i)
        return assets(c,u,[i])[0]


@router.post('/items')
def save_item(b:dict,u=Depends(current)):
    kind = choice(clean(b.get('kind'),16,True),('brand','copy','reference','template'))
    name,text = clean(b.get('name'),100,True),clean(b.get('text'),6000,True)
    with db(True) as c:
        if b.get('id') is not None:
            i = _mine(c,'remix_items',_integer(b['id']),u['id'])['id']
            c.execute('UPDATE remix_items SET kind=?,name=?,text=? WHERE id=?',(kind,name,text,i))
        else:
            if one(c,'SELECT count(*) n FROM remix_items WHERE author=?',u['id'])['n'] >= 500:
                fail('每位成员最多保存 500 条文字素材，请清理后再试')
            i = c.execute('INSERT INTO remix_items(author,kind,name,text,created) VALUES(?,?,?,?,?)',
                          (u['id'],kind,name,text,now())).lastrowid
        log(c,u,'保存文字素材',i)
        return one(c,'SELECT id,kind,name,text,created FROM remix_items WHERE id=?',i)


@router.delete('/items/{i}')
def drop_item(i:int,u=Depends(current)):
    with db(True) as c:
        _mine(c,'remix_items',i,u['id'])
        c.execute('DELETE FROM remix_items WHERE id=?',(i,))
        log(c,u,'删除文字素材',i)
    return {'ok':True}


def _prepared(b,u):
    ids = _selection(b.get('assets'))
    auxiliary = [_integer(b[k]) for k in ('music','voice','logo','intro','outro','anchor') if b.get(k) is not None]
    data = _scan(list(dict.fromkeys(ids+auxiliary)),u)
    return [a for a in data if a['id'] in ids and a['kind']!='audio'], {a['id']:a for a in data}




def enqueue(c,plans,u):
    """Caller owns one write transaction for the batch and any calendar links."""
    if not isinstance(plans,list) or not 1 <= len(plans) <= 30:
        fail('每批限 1 至 30 个方案')
    if one(c,'SELECT count(*) n FROM video_projects WHERE author=?',u['id'])['n'] + len(plans) > 100:
        fail('个人工程总数上限为 100，请清理旧工程后重试')
    if one(c,"""SELECT count(*) n FROM project_exports e JOIN videos v ON v.id=e.video
        WHERE v.status IN ('waiting','running')""")['n'] + len(plans) > 60:
        fail('渲染队列繁忙，请稍后再试',429)
    result = dict(videos=[],projects=[])
    for entry in plans:
        if not isinstance(entry,dict):
            fail('方案格式有误')
        title = clean(entry.get('title'),100,True)
        content = projects._validate(c,u,entry.get('content'))
        if not content.get('remix'):
            fail('缺少混剪配置，请重新生成方案')
        raw = json.dumps(content,ensure_ascii=False)
        if one(c,"""SELECT e.video FROM project_exports e JOIN videos v ON v.id=e.video
                 WHERE e.author=? AND e.content=? AND v.title=? AND v.status IN ('waiting','running')""",
               u['id'],raw,title):
            fail('该混剪方案已排队，请在作品中查看进度',409)
        stamp = now()
        pid = c.execute('INSERT INTO video_projects(author,title,content,created,updated) VALUES(?,?,?,?,?)',
                        (u['id'],title,raw,stamp,stamp)).lastrowid
        vid = c.execute("INSERT INTO videos(title,script,status,author,created) VALUES(?,?,'waiting',?,?)",
                        (title,projects._script(content),u['id'],stamp)).lastrowid
        c.execute('INSERT INTO project_exports(video,project,author,content,created) VALUES(?,?,?,?,?)',
                  (vid,pid,u['id'],raw,stamp))
        log(c,u,'确认混剪并排队',vid)
        result['videos'].append(vid)
        result['projects'].append(pid)
    return result



def _enqueue_external(c,plans,u):
    return enqueue(c,plans,u)


@router.post('/plan')
def plan(b:dict,u=Depends(current)):
    import remix_plan
    if not isinstance(b,dict):
        fail('混剪参数无效')
    choices,library=_prepared(b,u)
    return remix_plan.build(b,choices,library)


@router.post('/rematch')
def rematch(b:dict,u=Depends(current)):
    import remix_plan
    if not isinstance(b,dict) or not isinstance(b.get('plan'),dict):
        fail('请先生成混剪方案')
    entry=b['plan']
    if not isinstance(entry.get('content'),dict):
        fail('混剪方案内容无效')
    content=dict(entry['content'])
    with db() as c:
        validated=projects._validate(c,u,content)
        validated['remix']=True
        if not validated.get('remix'):
            fail('该内容不是混剪方案')
    index=_integer(b.get('index'),0,len(validated['scenes'])-1)
    body={k:v for k,v in validated.items()}
    body['assets']=b.get('assets')
    choices,library=_prepared(body,u)
    return {'scene':remix_plan.replace(validated,index,choices,library)}


@router.post('/exports')
def exports(b:dict,u=Depends(current)):
    if b.get('confirmed') is not True:fail('请核对脚本、生成视频数和素材授权')
    with db(True) as c:
        return enqueue(c,b.get('plans'),u)


@router.post('/queue')
def queue(b:dict,u=Depends(current)):
    return exports(b,u)

