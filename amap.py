"""Account-scoped map search history and a shared daily query budget."""
import os
from fastapi import APIRouter, Depends
from store import allrows, clean, db, fail, now, number, one
from security import current, throttle
import acquisition
import crm

router = APIRouter(prefix='/api/amap')


def migrate(c):
    c.execute("""CREATE TABLE IF NOT EXISTS map_history(
        id INTEGER PRIMARY KEY, owner INTEGER NOT NULL REFERENCES users(id),
        region TEXT NOT NULL, keyword TEXT NOT NULL, page INTEGER NOT NULL,
        requested INTEGER NOT NULL, count INTEGER, outcome TEXT NOT NULL)""")
    c.execute("CREATE INDEX IF NOT EXISTS map_day ON map_history(requested)")
    c.execute("CREATE INDEX IF NOT EXISTS map_owner ON map_history(owner, id)")
    c.execute("UPDATE map_history SET outcome='中断' WHERE outcome='查询中'")


def quota(c):
    start = (now()+28800)//86400*86400-28800
    used = one(c,"SELECT count(*) AS n FROM map_history WHERE requested>=?",start)['n']
    cap = number(os.getenv('AMAP_DAILY_LIMIT') or '0',0,1000000)
    return dict(used=used,limit=cap,remaining=max(0,cap-used) if cap else None)


@router.get('/history')
def history(u=Depends(current)):
    with db() as c:
        recent = allrows(c, """SELECT keyword,region,page,requested,count,outcome FROM map_history
                         WHERE owner=? AND requested>=? ORDER BY id DESC LIMIT 12""",u['id'],now()-30*86400)
        return dict(recent=recent, **quota(c))


@router.post('/search')
def search(b:dict, u=Depends(current)):
    region = clean(b.get('region'),80)
    word = clean(b.get('keyword'),80,True)
    page = number(b.get('page',1),1,10)
    if not os.getenv('AMAP_KEY','').strip():
        fail('需先配置高德 Web 服务密钥 AMAP_KEY。',503)
    throttle(('map',u['id']),30,60)
    with db(True) as c:
        if quota(c)['remaining'] == 0:
            fail('已达到本工作台今日高德查询上限，请明天再试。',429)
        c.execute('DELETE FROM map_history WHERE requested<?',(now()-30*86400,))
        i = c.execute("""INSERT INTO map_history(owner,region,keyword,page,requested,outcome)
                         VALUES(?,?,?,?,?,'查询中')""",(u['id'],region,word,page,now())).lastrowid
    count, outcome = None, '查询失败'
    try:
        rows = [crm.sanitize(x) for x in acquisition.search('amap',region,word,page)]
        if b.get('save_results') is True and rows:
            import growth
            growth.save_map(rows,region,word,page,u)
        count, outcome = len(rows), '成功'
        return rows
    finally:
        with db(True) as c:
            c.execute('UPDATE map_history SET count=?,outcome=? WHERE id=?',(count,outcome,i))
