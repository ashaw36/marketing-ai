"""Saved acquisition plans, reviewed imports and internal sales playbooks."""
import hashlib
import json
import logging
import os
import re
import unicodedata
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Depends, HTTPException

import acquisition
import crm
import crm_plus
import documents
import prospect_signals as signals
import release
from security import current, throttle
from store import (admin, allrows, check_owner, choice, clean, db, event, fail, get,
                   lead, log, now, number, one, owner, STAGES)

router = APIRouter(prefix='/api/prospect')
SOURCES = {'local': '离线整理', 'qcc': '企查查', 'company': '企业查询', 'social': '授权社媒'}
KINDS = {'comments': '评论', 'works': '作品', 'business': '企业'}


def migrate(c):
    c.execute("""CREATE TABLE IF NOT EXISTS prospect_plans(
        id INTEGER PRIMARY KEY AUTOINCREMENT, owner INTEGER NOT NULL REFERENCES users(id),
        need TEXT NOT NULL, region TEXT NOT NULL, source TEXT NOT NULL, platform TEXT NOT NULL,
        kind TEXT NOT NULL, keywords TEXT NOT NULL, created INTEGER NOT NULL,
        interval_min INTEGER NOT NULL DEFAULT 0, next_run INTEGER NOT NULL DEFAULT 0,
        running INTEGER NOT NULL DEFAULT 0, cursors TEXT NOT NULL DEFAULT '{}')""")
    c.execute("""CREATE TABLE IF NOT EXISTS prospect_candidates(
        id INTEGER PRIMARY KEY AUTOINCREMENT, plan INTEGER NOT NULL REFERENCES prospect_plans(id) ON DELETE CASCADE,
        identity TEXT NOT NULL, data TEXT NOT NULL, turns TEXT NOT NULL, score INTEGER NOT NULL,
        reason TEXT NOT NULL, blocked INTEGER NOT NULL, label TEXT NOT NULL DEFAULT '',
        reviewer INTEGER REFERENCES users(id), imported INTEGER NOT NULL DEFAULT 0,
        lead INTEGER REFERENCES leads(id) ON DELETE SET NULL, updated INTEGER NOT NULL,
        version INTEGER NOT NULL DEFAULT 1, UNIQUE(plan,identity))""")
    c.execute("""CREATE TABLE IF NOT EXISTS prospect_queries(
        id INTEGER PRIMARY KEY AUTOINCREMENT, plan INTEGER REFERENCES prospect_plans(id) ON DELETE SET NULL,
        actor INTEGER NOT NULL REFERENCES users(id), keyword TEXT NOT NULL, page INTEGER NOT NULL,
        created INTEGER NOT NULL, total INTEGER, added INTEGER, updated INTEGER,
        outcome TEXT NOT NULL, matches INTEGER)""")
    c.execute("CREATE INDEX IF NOT EXISTS prospect_day ON prospect_queries(created)")
    c.execute("CREATE INDEX IF NOT EXISTS prospect_runs ON prospect_queries(plan,id)")
    c.execute("""CREATE TABLE IF NOT EXISTS prospect_plays(
        id INTEGER PRIMARY KEY AUTOINCREMENT, lead INTEGER REFERENCES leads(id) ON DELETE CASCADE,
        author INTEGER NOT NULL REFERENCES users(id), proof TEXT NOT NULL, evidence TEXT NOT NULL,
        title TEXT NOT NULL, body TEXT NOT NULL, created INTEGER NOT NULL, status TEXT NOT NULL,
        reviewer INTEGER REFERENCES users(id), reviewed INTEGER, note TEXT NOT NULL DEFAULT '',
        doc INTEGER REFERENCES docs(id) ON DELETE SET NULL)""")
    for table, fields in {
        'prospect_plans': {'industry': '', 'mode': 'keyword', 'target': '', 'intent_words': '[]', 'brief': '{}'},
        'prospect_candidates': {'intent_hits': '[]'},
    }.items():
        existing = {r[1] for r in c.execute(f'PRAGMA table_info({table})')}
        for field, default in fields.items():
            if field not in existing:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {field} TEXT NOT NULL DEFAULT '{default}'")
    c.execute("UPDATE prospect_plans SET running=0 WHERE running!=0")
    c.execute("UPDATE prospect_queries SET outcome='服务中断' WHERE outcome='查询中'")


def encode(x):
    return json.dumps(x, ensure_ascii=False, separators=(',', ':'))


def configured():
    def has(*keys):
        return os.getenv('FLOW_PREVIEW') != '1' and all(os.getenv(key, '').strip() for key in keys)
    return dict(local=True, qcc=has('QCC_APP_KEY', 'QCC_SECRET_KEY'),
                social=has('SOCIAL_SEARCH_URL', 'SOCIAL_SEARCH_TOKEN'),
                company=has('COMPANY_SEARCH_URL', 'COMPANY_SEARCH_TOKEN'),
                model=has('AI_BASE_URL', 'AI_MODEL'))


def quota(c):
    start = (now()+28800)//86400*86400-28800
    limit = number(os.getenv('PROSPECT_DAILY_LIMIT') or '80', 0, 1000000)
    used = one(c, 'SELECT count(*) n FROM prospect_queries WHERE created>=?', start)['n']
    return dict(used=used, limit=limit, remaining=max(0, limit-used))


def unpack(p):
    for field in ('keywords', 'intent_words', 'brief'):
        p[field] = json.loads(p[field])
    p.pop('cursors', None)
    return p


def fetch_plan(c, i, u):
    plan = get(c, 'prospect_plans', i)
    check_owner(u, plan['owner'])
    return plan


@router.get('')
def overview(u=Depends(current)):
    scope, args = crm.visible(u, 'p.')
    with db() as c:
        plans = allrows(c, """SELECT p.*, u.name creator,
          (SELECT count(*) FROM prospect_candidates WHERE plan=p.id) count
          FROM prospect_plans p JOIN users u ON u.id=p.owner WHERE
          NOT (p.source='local' AND p.platform IN ('高德地图','线索导入') AND p.kind='business') AND ("""+scope+") ORDER BY p.id DESC", *args)
        return dict(plans=list(map(unpack, plans)), configured=configured(), quota=quota(c))


@router.post('/suggest')
def suggest(b: dict, u=Depends(current)):
    txt = clean(b.get('need'), 240, True)
    region = clean(b.get('region'), 40)
    kind = choice(b.get('kind', 'comments'), KINDS)
    use_model = b.get('use_model') is True
    if use_model:
        throttle(('prospect-plan', u['id']), 10, 60)
    industry = clean(b.get('industry'), 80)
    if release.LEVEL>=11:
        with db() as c:
            if documents.blocked(c,txt,region,industry):fail(documents.RESTRICTED)
    result = signals.suggest(txt,region,industry,kind,use_model)
    if release.LEVEL>=11:
        with db() as c:
            values = [s for v in result.values() for s in (v if isinstance(v,list) else [v]) if isinstance(s,str)]
            if documents.blocked(c,txt,region,industry,*values):fail(documents.RESTRICTED)
    return result


def social_target(mode, value):
    if mode == 'keyword':
        return ''
    if mode == 'video':
        from planner_references import public_url
        uri = urlsplit(public_url(value))
        if not uri.path.strip('/'):
            fail('请填写包含作品路径的视频分享链接')
        return uri._replace(query='', fragment='').geturl()
    account = clean(value, 160, True)
    if re.search(r'[\s/?#\\:]', account):
        fail('请填写平台账号 ID，勿粘贴网页或登录信息')
    return account


def check_account(c, platform, target):
    if platform not in ('抖音', '快手', '视频号', '小红书') or not one(
            c, 'SELECT id FROM accounts WHERE channel=? AND remote_id=?', platform, target):
        fail('请先在账号管理中登记该平台的自有账号')


@router.post('/plans')
def create(b: dict, u=Depends(current)):
    need = clean(b.get('need'), 240, True)
    source = choice(clean(b.get('source')), SOURCES)
    kind = choice(clean(b.get('kind')), KINDS)
    if source != 'local' and (kind == 'business') != (source in ('qcc', 'company')):
        fail('请为当前数据源选择匹配的检索类型')
    platform = clean(b.get('platform'), 40, source == 'social') if kind != 'business' else ''
    region = clean(b.get('region'), 40)
    industry = clean(b.get('industry'), 80) if kind == 'business' else ''
    mode = choice(clean(b.get('mode', 'keyword')), signals.MODES)
    if mode != 'keyword' and kind != 'comments':
        fail('指定社媒目标请使用评论或咨询记录')
    target = social_target(mode, b.get('target'))
    words = signals.word_list(b.get('keywords', []), 6, 80, required=not target)
    intent = signals.word_list(b.get('intent_words', []), 20, 40) if kind == 'comments' and mode != 'followers' else []
    brief = signals.brief(b.get('brief', {}))
    with db(True) as c:
        if source == 'social' and mode == 'own':
            check_account(c, platform, target)
        i = c.execute("""INSERT INTO prospect_plans(owner,need,source,platform,region,kind,keywords,created,
                         industry,mode,target,intent_words,brief) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                      (u['id'], need, source, platform, region, kind, encode(words), now(),
                       industry, mode, target, encode(intent), encode(brief))).lastrowid
        log(c, u, '保存商机方案', i)
    return {'id': i}


@router.delete('/plans/{i}')
def remove(i: int, u=Depends(current)):
    with db(True) as c:
        if fetch_plan(c, i, u)['running']:
            fail('检索中，请稍后再删除', 409)
        # The budget ledger must outlive any deleted plan. Remove all search terms.
        c.execute("UPDATE prospect_queries SET keyword='' WHERE plan=?", (i,))
        c.execute("DELETE FROM prospect_plans WHERE id=?", (i,))
        log(c, u, '删除方案及未归档商机', i)
    return {'ok': True}


def qcc(p, word, page):
    key = os.environ['QCC_APP_KEY'].strip()
    stamp = str(now())
    # This digest is mandated by the QCC OpenAPI request header contract.
    digest = hashlib.md5((key+stamp+os.environ['QCC_SECRET_KEY'].strip()).encode()).hexdigest().upper()
    term = ' '.join(filter(None, [p['region'], p.get('industry'), word]))
    response = acquisition._query('GET', 'https://api.qichacha.com/FuzzySearch/GetList', '企查查',
        headers={'Timespan': stamp, 'Token': digest},
        params={'key': key, 'searchKey': term, 'pageIndex': page, 'pageSize': 10})
    code = str(response.get('Status'))
    if code == '201':
        return [], None, 0
    if code != '200':
        fail('企查查查询失败，请核对服务开通、调用额度与签名配置'+
             (f'（代码 {code}）' if re.fullmatch(r'\d{3,6}', code) else ''), 502)
    items = response.get('Result')
    if not isinstance(items, list) or len(items) > 10:
        fail('企查查返回格式不符合模糊搜索接口', 502)
    rows = []
    for item in items:
        if not isinstance(item, dict) or not item.get('Name'):
            fail('企查查缺少企业名称', 502)
        note = '\n'.join(f'{label} · {acquisition._text(item[k])}' for k, label in (
            ('CreditCode', '信用代码'), ('OperName', '法定代表人'), ('StartDate', '成立日期'),
            ('Status', '状态'), ('Address', '地址')) if item.get(k))
        rows.append(dict(company=item['Name'], note=note, city=item.get('City') or '',
                         phone=item.get('ContactNumber') or item.get('PhoneNumber') or '',
                         external_id=item.get('CreditCode') or item.get('KeyNo') or ''))
    paging = response.get('Paging')
    count = paging.get('TotalRecords') if isinstance(paging, dict) else None
    return rows, None, int(count) if re.fullmatch(r'\d{1,12}', str(count)) else None


def request_page(p, word, page, incremental):
    if p['source'] == 'qcc':
        return qcc(p, word, page)
    if p['source'] == 'company':
        return acquisition.search('company', p['region'], word, page, industry=p.get('industry', '')), None, None
    url = os.environ['SOCIAL_SEARCH_URL'].strip()
    try:
        target = httpx.URL(url)
    except httpx.InvalidURL:
        fail('请核对社媒接口地址')
    if target.scheme != 'https' or not target.host or target.userinfo or target.fragment:
        fail('社媒接口需要合法的 HTTPS 地址')
    payload = dict(region=p['region'], keyword=word, page=page, page_size=20,
                   kind=p['kind'], platform=p['platform'])
    targeted = p['mode'] != 'keyword'
    if targeted:
        payload.update(mode=p['mode'], target=p['target'], keyword='', keywords=json.loads(p['keywords']))
    if p['mode'] == 'own':
        payload['types'] = ['comment', 'message', 'form']
    if p['mode'] == 'followers':
        payload['types'] = ['follower']
    if p['intent_words'] != '[]':
        payload['intent_words'] = json.loads(p['intent_words'])
    if incremental:
        payload['cursor'] = json.loads(p['cursors']).get(word, '')
    result = acquisition._query('POST', url, '授权社媒', json=payload,
        headers={'Authorization': 'Bearer '+os.environ['SOCIAL_SEARCH_TOKEN'].strip()})
    if targeted and (result.get('mode') != p['mode'] or result.get('target') != p['target']):
        fail('社媒服务未确认获客方式与目标，请检查授权和服务协议', 502)
    rows = result.get('items')
    if not isinstance(rows, list) or len(rows) > 20 or not all(isinstance(r, dict) for r in rows):
        fail('授权社媒接口每页应返回不超过 20 条记录', 502)
    if p['kind'] == 'comments' and p['mode'] != 'followers':
        rows = flatten_comments(rows)
    cursor = clean(result.get('next_cursor'), 512) if incremental else ''
    return rows, cursor, None


def flatten_comments(rows):
    """A bridge may return individual comments or a work with its comment list."""
    items = []
    for row in rows:
        if 'comments' not in row:
            items.append(row)
            continue
        thread = acquisition._text(row.get('external_id') or row.get('id'))
        comments = row['comments']
        if not thread or not isinstance(comments, list) or len(comments) > 20:
            fail('作品缺少编号或评论列表格式有误', 502)
        for comment in comments:
            if not isinstance(comment, dict):
                fail('评论格式有误', 502)
            item = dict(comment, thread_id=thread, type='comment')
            item.setdefault('url', row.get('url'))
            if row.get('can_export') is False:
                item['can_export'] = False
            items.append(item)
    if len(items) > 20:
        fail('每页作品下的评论合计不能超过 20 条', 502)
    return items


def social_record(p, item):
    default = 'follower' if p['mode'] == 'followers' else 'work' if p['kind'] == 'works' else 'comment'
    allowed = ['comment', 'message', 'form'] if p['mode'] == 'own' else [default]
    row = dict(item, type=choice(clean(item.get('type', default)), allowed))
    if row['type'] == 'follower' and not row.get('channel_id'):
        fail('粉丝记录需要稳定的平台账号', 502)
    # Only an authorized feed may supply retainable contact details. A public
    # comment, a follow, or the presence of a phone number is not permission.
    if row.get('can_store_contact') is not True:
        def normalized(value):
            return re.sub(r'[\u200b-\u200f\u2060\ufeff]', '',
                          unicodedata.normalize('NFKC', acquisition._text(value)))
        private = {normalized(row.pop(k, None)) for k in ('phone', 'wechat')}
        refs = ('channel_id', 'external_id', 'id', 'thread_id', 'url')
        for k in ('name', 'company', 'note', 'text', 'title', 'city', *refs):
            if not row.get(k):
                continue
            text = normalized(row[k])
            safe = acquisition._ACCOUNT.sub('［微信号已隐藏］', acquisition._PHONE.sub('［电话已隐藏］', text))
            for value in private:
                if 4 <= len(value) <= 80:
                    safe = re.sub(re.escape(value), '［已隐藏］', safe, flags=re.I)
            row[k] = '' if k in refs and safe != text else safe
        row.pop('consent_proof', None)
        row['consent'] = False
    return row


def fingerprint(parts):
    return hashlib.sha256(encode(parts).casefold().encode()).hexdigest()


def prepare(p, item, keyword, page):
    if not isinstance(item, dict):
        fail('记录格式错误')
    incoming = {k: acquisition._text(item.get(k)) for k in crm.fields}
    incoming['note'] = incoming['note'] or clean(item.get('text'), 6000) or clean(item.get('title'), 6000)
    wechat = ''
    if p['kind'] == 'comments' and p.get('mode') != 'followers' and (
            p['source'] == 'local' or item.get('can_store_contact') is True):
        normalized = unicodedata.normalize('NFKC', incoming['note'])
        phone = acquisition._PHONE.search(normalized)
        account = acquisition._ACCOUNT.search(normalized)
        incoming['phone'] = incoming['phone'] or (phone[0] if phone else '')
        wechat = clean(item.get('wechat'), 80) or (account[1] if account else '')
        if p['source'] == 'local':
            incoming['channel_id'] = incoming['channel_id'] or wechat
        elif wechat and not any(incoming[k] for k in ('name','company','phone','channel_id','note')):
            incoming['note'] = '自愿留资，微信号待核实'
    source = p['platform'] or incoming['source'] or '离线整理'
    if p['source'] in ('company', 'qcc'):
        source = SOURCES[p['source']]
    incoming['source'] = source
    row = crm.sanitize(incoming)
    if wechat:
        row['wechat'] = wechat
    for field in ('score', 'reason'):
        row.pop(field)
    ref = clean(acquisition._text(item.get('external_id') or item.get('id')), 150)
    thread = clean(acquisition._text(item.get('thread_id')), 150)
    url = clean(item.get('url'), 600)
    if url:
        try:
            parts = urlsplit(url)
            if parts.scheme != 'https' or not parts.hostname or parts.username or parts.password:
                fail('来源链接需为 HTTPS')
            url = parts._replace(query='', fragment='').geturl()
        except ValueError:
            fail('来源链接无效')
    if p['kind'] == 'business':
        if not row['company']:
            fail('企业记录必须包含企业名称')
        who = ref or row['company']
    elif p['kind'] == 'works':
        who = ref or fingerprint(row)
    else:
        # Display names may collide. Only group messages by an explicit account.
        who = row['channel_id'] or ref or wechat or fingerprint(row)
    identity = fingerprint([source, who, thread])
    evidence = [ref, row['note']]
    if p['source'] in ('company', 'social'):
        evidence.extend([row['phone'], wechat])
        evidence.extend(item.get(k) for k in ('type', 'can_store_contact', 'can_export', 'opt_out',
                                              'consent', 'consent_proof', 'consent_scope', 'consent_expires'))
    turn = dict(ref=ref, url=url, keyword=keyword, page=page, text=row['note'], timestamp=now(),
                key=fingerprint(evidence))
    if p['source'] == 'social':
        turn['type'] = item['type']
        turn['opt_out'] = item.get('opt_out') is True
    return identity, row, turn


def collect(c, p, rows, keyword='', page=0):
    added = updated = 0
    intent_words = json.loads(p.get('intent_words', '[]'))
    for item in rows:
        if p['source'] == 'social':
            item = social_record(p, item)
        identity, data, turn = prepare(p, item, keyword, page)
        old = one(c, 'SELECT * FROM prospect_candidates WHERE plan=? AND identity=?', p['id'], identity)
        turns = json.loads(old['turns']) if old else []
        if any(x['key'] == turn['key'] for x in turns):
            continue
        # Explicit opt-outs are sticky even when old messages leave the preview.
        turns = turns[-19:] + [turn]
        score, reason, blocked, hits = signals.analyze(
            turns, p['kind'], turn.get('opt_out') or (old and old['blocked']), p.get('mode', 'keyword'), intent_words)
        if old:
            prior = json.loads(old['data'])
            data = {k: data.get(k) or prior.get(k, '') for k in prior.keys() | data.keys()}
            row_id = old['id']
            c.execute("""UPDATE prospect_candidates SET data=?,turns=?,score=?,reason=?,blocked=?,
                         intent_hits=?,label='',reviewer=NULL,updated=?,version=version+1 WHERE id=?""",
                      (encode(data), encode(turns), score, reason, blocked, encode(hits), now(), row_id))
            updated += 1
        else:
            row_id = c.execute("""INSERT INTO prospect_candidates(plan,identity,data,turns,score,reason,blocked,updated,intent_hits)
                         VALUES(?,?,?,?,?,?,?,?,?)""", (p['id'], identity, encode(data), encode(turns), score,
                                                        reason, blocked, now(), encode(hits))).lastrowid
            added += 1
        if release.LEVEL >= 10:
            import growth
            growth.sync_inquiry(c, p, row_id, item)
    return dict(added=added, updated=updated, total=len(rows), skipped=len(rows)-added-updated)


@router.post('/plans/{i}/local')
def local(i: int, b: dict, u=Depends(current)):
    rows = b.get('rows')
    if rows is None:
        rows = acquisition.parse_comments(clean(b.get('text'), 200000, True))
        for row in rows:
            if row['name'].startswith('@'):
                row['channel_id'] = row['name'][1:]
    if not isinstance(rows, list) or not 1 <= len(rows) <= 1000:
        fail('每次请整理 1 至 1000 条记录')
    with db(True) as c:
        p = fetch_plan(c, i, u)
        if p['source'] != 'local':
            fail('粘贴和表格导入仅适用于离线方案')
        result = collect(c, p, rows)
        log(c, u, '离线整理商机', i)
        return result


@router.put('/plans/{i}/schedule')
def schedule(i: int, b: dict, u=Depends(current)):
    admin(u)
    interval = choice(number(b.get('interval_min'), 0), [0, 30, 60, 180, 360, 1440])
    with db(True) as c:
        p = fetch_plan(c, i, u)
        if interval:
            if p['source'] != 'social' or not configured()['social'] or os.getenv('FLOW_WORKER') == '0':
                fail('需要已配置的社媒授权接口及后台服务')
            if p['owner'] != u['id']:
                fail('只能启用自己的检索计划', 403)
        c.execute('UPDATE prospect_plans SET interval_min=?,next_run=? WHERE id=?', (interval, now()+60*interval, i))
        log(c, u, '设置社媒检索间隔', f'{i} / {interval}')
    return {'ok': True}


def run_plan(i, b, u, scheduled=False):
    page = number(b.get('page', 1), 1, 100)
    keyword = clean(b.get('keyword'), 80)
    with db(True) as c:
        p = fetch_plan(c, i, u)
        if p['running']:
            fail('此方案正在检索，请稍后刷新', 409)
        if scheduled and (p['next_run'] > now() or not p['interval_min']):
            return
        if p['source'] == 'local' or not configured()[p['source']]:
            fail('请先配置对应的数据授权，或选择离线整理', 503)
        if p['mode'] == 'own':
            check_account(c, p['platform'], p['target'])
        words = [p['mode']] if p['target'] else json.loads(p['keywords'])
        if keyword:
            words = [choice(keyword, words)]
        if len(words) > quota(c)['remaining']:
            fail('商机检索今日预算不足，请缩小关键词范围或明日再试', 429)
        c.execute("UPDATE prospect_plans SET running=1 WHERE id=?", (i,))
    incremental = p['source'] == 'social' and page == 1
    totals = dict(added=0, total=0, skipped=0, updated=0)
    try:
        for word in words:
            with db(True) as c:
                active = get(c, 'prospect_plans', i)
                if scheduled and not active['interval_min']:
                    break
                if not get(c, 'users', p['owner'])['active']:
                    fail('方案创建人已停用', 403)
                if not quota(c)['remaining']:
                    fail('商机检索今日预算不足，已保留成功页', 429)
                q = c.execute("""INSERT INTO prospect_queries(plan,actor,keyword,page,created,outcome)
                              VALUES(?,?,?,?,?,'查询中')""", (i, u['id'], word, page, now())).lastrowid
            try:
                rows, cursor, matches = request_page(p, word, page, incremental)
                with db(True) as c:
                    stats = collect(c, p, rows, word, page)
                    if cursor:
                        cursors = json.loads(p['cursors'])
                        cursors[word] = cursor
                        p['cursors'] = encode(cursors)
                        c.execute("UPDATE prospect_plans SET cursors=? WHERE id=?", (p['cursors'], i))
                    c.execute("""UPDATE prospect_queries SET total=?,added=?,updated=?,outcome='成功',matches=?
                              WHERE id=?""", (len(rows), stats['added'], stats['updated'], matches, q))
                    for key in totals:
                        totals[key] += stats[key]
            except Exception:
                with db(True) as c:
                    c.execute("UPDATE prospect_queries SET outcome='查询失败' WHERE id=?", (q,))
                raise
    finally:
        with db(True) as c:
            c.execute('UPDATE prospect_plans SET running=0 WHERE id=?', (i,))
    return totals


@router.post('/plans/{i}/search')
def search(i: int, b: dict, u=Depends(current)):
    throttle(('prospect', u['id']), 30, 60)
    return run_plan(i, b, u)


def tick():
    with db() as c:
        p = one(c, """SELECT id,owner FROM prospect_plans WHERE interval_min>0 AND running=0
                      AND next_run<=? ORDER BY next_run LIMIT 1""", now())
        if not p:
            return
        u = get(c, 'users', p['owner'])
    try:
        if not u['active'] or u['role'] != 'admin':
            fail('成员已停用', 403)
        run_plan(p['id'], {}, u, scheduled=True)
    except (RuntimeError, ValueError, HTTPException):
        with db(True) as c:
            c.execute("UPDATE prospect_plans SET interval_min=0 WHERE id=?", (p['id'],))
            log(c, '系统', '社媒检索失败，已暂停，请核对授权及预算', p['id'])
    finally:
        with db(True) as c:
            c.execute("UPDATE prospect_plans SET next_run=?+interval_min*60 WHERE id=?", (now(), p['id']))


def worker(stop):
    while not stop.wait(20):
        try:
            tick()
        except Exception:
            logging.error('Scheduled prospect lookup failed')


@router.get('/plans/{i}')
def details(i: int, page: int = 1, q: str = '', mode: str = '', u=Depends(current)):
    filters = {'': '1', 'hot': 'score>=70', 'new': "label='' AND imported=0", 'yes': "label='有效'",
               'no': "label='无效'", 'imported': 'imported=1', 'blocked': 'blocked=1', 'matched': "intent_hits!='[]'",
               'errors': "(label='有效' AND score<70) OR (label='无效' AND score>=70)"}
    clause = 'plan=? AND ('+filters[choice(mode, filters)]+')'
    args = [i]
    if q:
        clause += " AND instr(lower(data||turns),lower(?))>0"
        args.append(clean(q, 120))
    with db() as c:
        p = unpack(fetch_plan(c, i, u))
        total = one(c, 'SELECT count(*) n FROM prospect_candidates WHERE '+clause, *args)['n']
        items = allrows(c, 'SELECT * FROM prospect_candidates WHERE '+clause+
                        ' ORDER BY score DESC,id DESC LIMIT 20 OFFSET ?', *args, (number(page)-1)*20)
        for r in items:
            r['data'] = json.loads(r['data'])
            r['turns'] = json.loads(r['turns'])
            r['intent_hits'] = json.loads(r['intent_hits'])
            for t in r['turns']:
                del t['key']
            if r['lead'] and u['role'] != 'admin' and get(c, 'leads', r['lead'])['owner'] != u['id']:
                r['lead'] = None
        stats = one(c, """SELECT count(*) n, count(*) FILTER(WHERE score>=70) hot,
            count(*) FILTER(WHERE intent_hits!='[]') matched,
            count(*) FILTER(WHERE label='有效' AND score>=70) tp, count(*) FILTER(WHERE label='无效' AND score>=70) fp,
            count(*) FILTER(WHERE label='有效' AND score<70) fn, count(*) FILTER(WHERE label='无效' AND score<70) tn
            FROM prospect_candidates WHERE plan=?""", i)
        history = allrows(c, 'SELECT * FROM prospect_queries WHERE plan=? ORDER BY id DESC LIMIT 25', i)
        return dict(plan=p, items=items, total=total, stats=stats, history=history, quota=quota(c))


@router.post('/plans/{i}/review')
def review(i: int, b: dict, u=Depends(current)):
    items = b.get('items')
    if not isinstance(items, list) or not 1 <= len(items) <= 100:
        fail('请勾选要处理的商机')
    action = choice(b.get('action'), ['有效', '无效', '清除', '入库'])
    added, pending = [], []
    with db(True) as c:
        p = fetch_plan(c, i, u)
        rejected = 0
        for ref in items:
            if not isinstance(ref, dict):
                fail('记录格式错误')
            r = get(c, 'prospect_candidates', ref.get('id'))
            if r['plan'] != i or r['version'] != ref.get('version'):
                fail('商机记录已变化，请重新核对', 409)
            if action != '入库':
                if release.LEVEL>=10 and action=='无效':
                    c.execute("""UPDATE jobs SET status='cancelled',result='原商机标记无效'
                        WHERE id=(SELECT job FROM growth_marks WHERE candidate=?) AND status IN ('pending','manual','queued')""",(r['id'],))
                    c.execute("UPDATE growth_marks SET draft='' WHERE candidate=?",(r['id'],))
                if action == '有效' and r['blocked']:
                    rejected += 1
                    continue
                c.execute("""UPDATE prospect_candidates SET label=?,reviewer=?,version=version+1 WHERE id=?""",
                          ('' if action == '清除' else action, u['id'], r['id']))
                continue
            if r['imported']:
                continue
            if r['blocked'] or r['label'] != '有效':
                fail('请先标注有效，拒绝联系的记录不可入库')
            if release.LEVEL >= 10:
                import growth
                new = growth.import_candidate(c,r,p,u,owner(c,u,b.get('owner')),b,pending=pending)
                if new:
                    added.append(new)
                continue
            data = json.loads(r['data'])
            turns = json.loads(r['turns'])
            data['note'] = '\n'.join(dict.fromkeys(t['text'] for t in turns))[-6000:]
            row = crm.sanitize(data)
            row.update(score=r['score'], reason=r['reason'])
            if row['company'] and one(c, 'SELECT id FROM leads WHERE company=? COLLATE NOCASE', row['company']):
                continue
            target = owner(c, u, b.get('owner'))
            new = crm.add(c, u, row, target, auto=u['role'] == 'admin' and not b.get('owner'))
            if new:
                crm_plus.profile(c, new, {}, STAGES[0])
                crm_plus.first_task(c, new, get(c, 'leads', new)['owner'])
                last = turns[-1]
                event(c, new, u['name'], '商机来源', f"{SOURCES[p['source']]} · 方案 #{i} · 商机 #{r['id']}\n"+
                      ' · '.join(filter(None, [last['keyword'], last['ref'], last['url']])))
                c.execute('UPDATE prospect_candidates SET lead=?,imported=1,version=version+1 WHERE id=?', (new, r['id']))
                added.append(new)
        log(c, u, '商机复核 · '+action, f'{i} / {len(items)}')
    result = dict(added=len(added), skipped=len(items)-len(added) if action == '入库' else rejected, ids=added)
    if pending:result['reviews']=pending
    return result


def mask(text, customer):
    for value in sorted([customer[k] for k in ('name','company','channel_id','phone')], key=len, reverse=True):
        if value:
            text = re.sub(re.escape(value), '［客户］', text, flags=re.I)
    text = unicodedata.normalize('NFKC', text)
    return re.sub(r'https?://\S+|[\w.+-]+@[\w.-]+|(?:微信号?|电话|手机|住址|地址|姓名|身份证|联系我|邮箱|vx|wechat)\s*[:：=]?\s*[^，。；\n,]{1,80}|'
                  r'(?:\+?\d[ \-()]*){5,}[xX]?|@[A-Za-z0-9_.-]+', '［已隐藏］', text, flags=re.I)


@router.get('/plays')
def plays(u=Depends(current)):
    scope, args = crm.visible(u, 'l.')
    with db() as c:
        return allrows(c, """SELECT p.* FROM prospect_plays p JOIN leads l ON l.id=p.lead
                       WHERE """+scope+' ORDER BY p.id DESC LIMIT 100', *args)


@router.post('/plays')
def extract(b: dict, u=Depends(current)):
    if b.get('authorized') is not True:
        fail('请确认已获授权，可在企业内部复用脱敏经验')
    with db(True) as c:
        customer = lead(c, u, b.get('lead'))
        if customer['stage'] != '已成交' or customer['permission'] == '已拒绝':
            fail('请选择未拒绝联系的已成交客户')
        proof = mask(clean(b.get('proof'), 200, True), customer)
        rows = allrows(c, """SELECT id,kind,body FROM events WHERE lead=?
                        AND kind IN ('客户消息','已人工回复','短信回复','来电') ORDER BY id DESC LIMIT 50""", customer['id'])
        pairs, question = [], None
        for e in reversed(rows):
            if e['kind'] != '已人工回复':
                question = e
            elif question:
                pairs.append((question, e))
                question = None
        if not pairs:
            fail('缺少对话，请先在客户档案记录客户消息和对应的已人工回复')
        evidence, lines = [], []
        for q, a in pairs[-5:]:
            topic = next((label for label, pattern in [('价格异议','价格|预算|报价|优惠|贵|多少钱'), ('交付安排','时间|交期|发货|配送|到货'),
                          ('售后保障','售后|保修|退换'), ('体验预约','预约|试用|演示')] if re.search(pattern, q['body'])), '需求确认')
            lines.append(f"【{topic}】\n客户关切 · {mask(q['body'],customer)[:300]}\n回复参考 · {mask(a['body'],customer)[:500]}")
            evidence.append([q['id'], a['id']])
        title = f'成交经验 · {topic}'
        body = '\n\n'.join(lines)+'\n\n报价、优惠和交期仅适用于原案例，复用前请重新确认。'
        i = c.execute("""INSERT INTO prospect_plays(lead,author,proof,evidence,title,body,created,status)
                       VALUES(?,?,?,?,?,?,?,'待审核')""", (customer['id'], u['id'], proof, encode(evidence), title, body, now())).lastrowid
        log(c, u, '提炼授权成交话术', i)
        return {'id': i}


@router.put('/plays/{i}')
def approve(i: int, b: dict, u=Depends(current)):
    admin(u)
    action = choice(b.get('action'), ['通过', '驳回'])
    with db(True) as c:
        play = get(c, 'prospect_plays', i)
        if play['status'] != '待审核':
            fail('此记录已处理', 409)
        customer = lead(c, u, play['lead'])
        doc = None
        title, body = play['title'], play['body']
        if action == '通过':
            if b.get('checked') is not True or customer['stage'] != '已成交' or customer['permission'] == '已拒绝':
                fail('请核对成交阶段、授权和脱敏内容')
            title = mask(clean(b.get('title'), 100, True), customer)[:100]
            body = mask(clean(b.get('body'), 6000, True), customer)
            doc = c.execute("INSERT INTO docs(title,body,category,author,created) VALUES(?,?,'话术',?,?)",
                            (title, body, u['name'], now())).lastrowid
            if one(c, 'SELECT sum(length(body)) n FROM docs')['n'] > 3_000_000:
                fail('知识库容量已满，请先清理过期资料')
        c.execute("""UPDATE prospect_plays SET status=?,reviewer=?,reviewed=?,doc=?,title=?,body=?,note=? WHERE id=?""",
                  (action, u['id'], now(), doc, title, body, clean(b.get('note'), 240, action == '驳回'), i))
        log(c, u, '话术审核 · '+action, i)
    return {'doc': doc}
