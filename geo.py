"""First-party GEO observation journal. No automated search or platform claims."""
import csv
import hashlib
import io
import json
import re
import unicodedata
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends
from fastapi.responses import Response

from security import current
from store import allrows, check_owner, clean, db, fail, get, log, now, number, one

router = APIRouter(prefix='/api/geo')
TZ = timezone(timedelta(hours=8))


def migrate(c):
    c.execute("""CREATE TABLE IF NOT EXISTS geo_brands(
        id INTEGER PRIMARY KEY AUTOINCREMENT, owner INTEGER NOT NULL REFERENCES users(id),
        name TEXT NOT NULL COLLATE NOCASE, aliases TEXT NOT NULL, domains TEXT NOT NULL,
        competitors TEXT NOT NULL, created INTEGER NOT NULL, UNIQUE(owner,name))""")
    c.execute("""CREATE TABLE IF NOT EXISTS geo_questions(
        id INTEGER PRIMARY KEY AUTOINCREMENT, brand INTEGER NOT NULL REFERENCES geo_brands(id) ON DELETE CASCADE,
        question TEXT NOT NULL, topic TEXT NOT NULL, created INTEGER NOT NULL, UNIQUE(brand,question))""")
    c.execute("""CREATE TABLE IF NOT EXISTS geo_observations(
        id INTEGER PRIMARY KEY AUTOINCREMENT, question INTEGER NOT NULL REFERENCES geo_questions(id) ON DELETE CASCADE,
        day TEXT NOT NULL, engine TEXT NOT NULL, answer TEXT NOT NULL, citations TEXT NOT NULL,
        source TEXT NOT NULL, signature TEXT NOT NULL UNIQUE, created INTEGER NOT NULL,
        author INTEGER NOT NULL REFERENCES users(id))""")
    c.execute('CREATE INDEX IF NOT EXISTS geo_by_question ON geo_observations(question,day)')
    c.execute("""CREATE TABLE IF NOT EXISTS geo_posts(
        id INTEGER PRIMARY KEY AUTOINCREMENT, question INTEGER NOT NULL REFERENCES geo_questions(id) ON DELETE CASCADE,
        day TEXT NOT NULL, platform TEXT NOT NULL, title TEXT NOT NULL, url TEXT NOT NULL, created INTEGER NOT NULL,
        author INTEGER NOT NULL REFERENCES users(id), UNIQUE(question,url))""")


def today():
    return datetime.fromtimestamp(now(), TZ).date()


def parse_day(value):
    try:
        parsed = date.fromisoformat(clean(value, 10, True))
    except ValueError:
        fail('请用 YYYY-MM-DD 填写日期')
    if parsed > today() or parsed.year < 2000:
        fail('请核实实际记录日期，不能晚于今天')
    return parsed


def normalize(text):
    return unicodedata.normalize('NFKC', text).casefold()


def tokens(value, max_length=64):
    names = re.split(r'[，,；;、\n]', clean(value, 2000))
    result = list(dict.fromkeys(clean(n, max_length, True) for n in names if n.strip()))
    if len(result) > 12:
        fail('每组最多 12 项')
    return result


def domain(value):
    try:
        host = value.lower().rstrip('.').encode('idna').decode('ascii')
    except UnicodeError:
        fail('域名格式错误')
    if len(host)>253 or not re.fullmatch(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9-]{2,63}', host):
        fail('请填写完整域名，如 example.com，不含协议或路径')
    return host


def url(value, required=False):
    raw = clean(value, 1000, required)
    if not raw:
        return ''
    try:
        parts = urlsplit(raw)
        if (parts.scheme not in ('https', 'http') or not parts.hostname or parts.username is not None
                or parts.password is not None or '\\' in raw or re.search(r'\s',raw)):
            fail('只接受公开网页链接，请检查协议、域名与格式')
        host = domain(parts.hostname)
        port = ':'+str(parts.port) if parts.port else ''
        return parts.scheme+'://'+host+port+parts.path+('?'+parts.query if parts.query else '')
    except ValueError:
        fail('网址格式无效')


def visible_brand(c, i, u):
    item = get(c, 'geo_brands', i)
    check_owner(u, item['owner'])
    for key in ('aliases', 'domains', 'competitors'):
        item[key] = json.loads(item[key])
    return item


def question(c, i, u):
    item = get(c, 'geo_questions', i)
    visible_brand(c, item['brand'], u)
    return item


@router.get('')
def index(u=Depends(current)):
    with db() as c:
        return dict(today=today().isoformat(), brands=allrows(c, """SELECT b.id,b.name,b.owner,u.name creator
            FROM geo_brands b JOIN users u ON b.owner=u.id WHERE b.owner=? OR ? ORDER BY b.id DESC""",
            u['id'], int(u['role']=='admin')))


@router.post('/brands')
def create_brand(b: dict, u=Depends(current)):
    name = clean(b.get('name'), 64, True)
    aliases = tokens(b.get('aliases'))
    competitors = tokens(b.get('competitors'))
    names = [name]+aliases+competitors
    if len({normalize(x) for x in names}) != len(names):
        fail('主品牌、别名与竞品请勿重复')
    domains = [domain(x) for x in tokens(b.get('domains'), 253)]
    with db(True) as c:
        if one(c, 'SELECT id FROM geo_brands WHERE name=? AND owner=?', name, u['id']):
            fail('已经创建过该品牌', 409)
        i = c.execute('INSERT INTO geo_brands(owner,name,aliases,domains,competitors,created) VALUES(?,?,?,?,?,?)',
                      (u['id'], name, json.dumps(aliases),json.dumps(domains),json.dumps(competitors),now())).lastrowid
        log(c,u,'新建品牌追踪',i)
    return {'id':i}


@router.post('/brands/{i}/questions')
def add_questions(i: int, b: dict, u=Depends(current)):
    lines = clean(b.get('text'), 20000, True).splitlines()
    if len(lines) > 100:
        fail('每次最多添加 100 个问题')
    topic = clean(b.get('topic'), 64) or '通用'
    with db(True) as c:
        visible_brand(c, i, u)
        added = 0
        for line in lines:
            if line.strip():
                added += c.execute("""INSERT OR IGNORE INTO geo_questions(brand,question,topic,created) VALUES(?,?,?,?)""",
                                  (i, clean(line, 300, True), topic, now())).rowcount
        log(c, u, '添加品牌问题', f'{i} / {added}')
        return {'added':added}


@router.post('/questions/{i}/posts')
def post(i: int, b: dict, u=Depends(current)):
    day = parse_day(b.get('day')).isoformat()
    target = url(b.get('url'), True)
    with db(True) as c:
        question(c, i, u)
        if one(c,'SELECT id FROM geo_posts WHERE question=? AND url=?',i,target):
            fail('该问题已登记此链接',409)
        pid = c.execute('INSERT INTO geo_posts(question,day,platform,title,url,author,created) VALUES(?,?,?,?,?,?,?)',
            (i,day,clean(b.get('platform'),64,True),clean(b.get('title'),180,True),target,u['id'],now())).lastrowid
        log(c,u,'登记已发布内容',pid)
        return {'id':pid}


def rows_from_csv(text):
    try:
        reader = csv.DictReader(io.StringIO(text.lstrip('\ufeff'), newline=''), strict=True)
        if not {'日期','平台','回答原文'}.issubset(reader.fieldnames or []):
            fail('CSV 表头须含日期、平台、回答原文，可选引用链接、样本链接')
        rows = []
        for row in reader:
            if None in row:
                fail('CSV 列数异常，请用双引号包围含英文逗号的长文本')
            rows.append(dict(day=row['日期'],engine=row['平台'],answer=row['回答原文'],
                             citations=row.get('引用链接'),source=row.get('样本链接')))
            if len(rows)>200:
                fail('一次最多导入 200 条样本')
        return rows
    except csv.Error:
        fail('CSV 格式错误')


@router.post('/questions/{i}/observations')
def add_observations(i: int, b: dict, u=Depends(current)):
    rows = rows_from_csv(clean(b['csv'], 300000, True)) if 'csv' in b else [b]
    if not rows:
        fail('没有可导入的样本')
    with db(True) as c:
        question(c, i, u)
        added = 0
        for row in rows:
            day = parse_day(row.get('day')).isoformat()
            engine = clean(row.get('engine'),64,True)
            answer = clean(row.get('answer'),16000,True)
            source = url(row.get('source'))
            citations = sorted({url(x,True) for x in re.split(r'[\s;；]+', clean(row.get('citations'),12000)) if x})
            if len(citations)>30:
                fail('每条样本最多 30 个引用')
            key = json.dumps([i,day,normalize(engine),normalize(answer),citations])
            signature = hashlib.sha256(key.encode()).hexdigest()
            added += c.execute("""INSERT OR IGNORE INTO geo_observations
                (question,day,engine,answer,citations,source,signature,created,author) VALUES(?,?,?,?,?,?,?,?,?)""",
                (i,day,engine,answer,json.dumps(citations),source,signature,now(),u['id'])).rowcount
        log(c,u,'记录品牌问答样本',f'{i} / {added}')
        return dict(added=added, skipped=len(rows)-added)


@router.delete('/{resource}/{i}')
def remove(resource: str, i: int, u=Depends(current)):
    tables = {'observations':'geo_observations','posts':'geo_posts','brands':'geo_brands','questions':'geo_questions'}
    if resource not in tables:
        fail('未知记录类型',404)
    table=tables[resource]
    with db(True) as c:
        if resource=='brands':
            visible_brand(c,i,u)
        elif resource=='questions':
            question(c,i,u)
        else:
            question(c,get(c,table,i)['question'],u)
        c.execute(f'DELETE FROM {table} WHERE id=?',(i,))
        log(c,u,'删除品牌追踪记录',f'{resource} / {i}')
    return {'ok':True}


def measured(r, brand):
    r['citations'] = json.loads(r['citations'])
    text = normalize(re.sub(r'https?://[^\s]+',' ', r['answer'],flags=re.I))
    def mentions(name):
        term = normalize(name)
        if term.isascii():
            return re.search(r'(?<![a-z0-9])'+re.escape(term)+r'(?![a-z0-9])',text) is not None
        return term in text
    r['mentions'] = [x for x in [brand['name']]+brand['aliases'] if mentions(x)]
    r['competitors'] = [x for x in brand['competitors'] if mentions(x)]
    r['owned'] = []
    for link in r['citations']:
        host = urlsplit(link).hostname
        if any(host==d or host.endswith('.'+d) for d in brand['domains']):
            r['owned'].append(link)
    return r


def bucket(brand):
    return dict(count=0, mentions=0, citations=0, competitors=dict.fromkeys(brand['competitors'],0))


def accumulate(group,r):
    group['count']+=1
    group['mentions']+=int(bool(r['mentions']))
    group['citations']+=int(bool(r['owned']))
    for name in r['competitors']:
        group['competitors'][name]+=1


def csv_file(rows):
    out=io.StringIO(newline='')
    writer=csv.writer(out,quoting=csv.QUOTE_ALL)
    for row in rows:
        writer.writerow("'"+str(v) if normalize(str(v)).lstrip(' \t\n\r\ufeff\u200b').startswith(('=','+','-','@')) else v for v in row)
    return Response(out.getvalue().encode('utf-8-sig'), media_type='text/csv',
                    headers={'Content-Disposition':'attachment; filename="geo-report.csv"'})


@router.get('/brands/{i}')
def report(i: int, start: str='', end: str='', engine: str='', qid: int=0,
           page: int=1, export: bool=False, u=Depends(current)):
    last = parse_day(end) if end else today()
    first = parse_day(start) if start else last-timedelta(days=29)
    length=(last-first).days+1
    if not 1 <= length <= 366:
        fail('请选择连续 1 至 366 天')
    prior=first-timedelta(days=length)
    engine=clean(engine,64)
    offset=(number(page,1,1000000)-1)*20
    with db() as c:
        brand=visible_brand(c,i,u)
        questions=allrows(c,'SELECT * FROM geo_questions WHERE brand=? ORDER BY id DESC',i)
        if qid and not any(q['id']==qid for q in questions):
            fail('请选择本品牌的问题')
        engines=allrows(c,"""SELECT DISTINCT engine FROM geo_observations o JOIN geo_questions q ON o.question=q.id
                      WHERE q.brand=? ORDER BY engine""",i)
        posts=allrows(c,"""SELECT p.*,q.question text FROM geo_posts p JOIN geo_questions q ON p.question=q.id
                      WHERE q.brand=? AND (?=0 OR p.question=?) ORDER BY day DESC,p.id DESC""",i,qid,qid)
        rows=c.execute("""SELECT o.id,o.question,o.answer,o.engine,o.day,o.citations,o.source,q.question text,u.name author
                     FROM geo_observations o JOIN geo_questions q ON o.question=q.id JOIN users u ON o.author=u.id
                     WHERE q.brand=? AND o.day BETWEEN ? AND ? AND (?='' OR o.engine=?) AND (?=0 OR o.question=?)
                     ORDER BY o.day DESC,o.id DESC""",(i,prior.isoformat(),last.isoformat(),engine,engine,qid,qid))
        summary={'current':bucket(brand),'previous':bucket(brand)}
        by_url={}
        for post in posts:
            post['matches']=0
            by_url.setdefault(post['url'],[]).append(post)
        details, csv_rows=[], []
        total=0
        for row in rows:
            r=measured(dict(row),brand)
            period='current' if r['day']>=first.isoformat() else 'previous'
            accumulate(summary[period],r)
            r['period']=period
            if period=='current':
                for link in r['citations']:
                    for post in by_url.get(link,[]):
                        if post['question']==r['question'] and post['day']<=r['day']:
                            post['matches']+=1
            if offset<=total<offset+20:
                details.append(r)
            if export:
                if total>=2000:
                    fail('导出最多 2000 条，请缩短日期范围或筛选平台')
                csv_rows.append(['本期' if period=='current' else '上期',r['day'],r['engine'],r['text'],r['answer'],
                              '、'.join(r['mentions']),'、'.join(r['competitors']),'\n'.join(r['citations']),
                              '\n'.join(r['owned']),r['source'],r['author']])
            total+=1
        dates=dict(start=first.isoformat(),end=last.isoformat(),previous=prior.isoformat(),
                   previous_end=(first-timedelta(days=1)).isoformat())
        if export:
            head=[['品牌',brand['name'],'平台',engine or '全部','问题编号',qid or '全部'],
                  ['区间','开始','结束','样本数','品牌提及样本数','官网引用样本数']+brand['competitors']]
            for key,label,begin,finish in [('current','本期',dates['start'],dates['end']),
                                           ('previous','上期',dates['previous'],dates['previous_end'])]:
                s=summary[key]
                head.append([label,begin,finish,s['count'],s['mentions'],s['citations'],*s['competitors'].values()])
            return csv_file(head+[[],['区间','日期','平台','问题','回答原文','品牌提及','竞品提及','引用链接','官网引用','样本链接','记录人']]+csv_rows)
        return dict(brand=brand,questions=questions,engines=[r['engine'] for r in engines],posts=posts,
                    summary=summary,details=details,total=total,dates=dates)
