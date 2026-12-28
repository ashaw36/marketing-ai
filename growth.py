"""Bridge saved searches, the shared CRM and reviewed, consent-bound outreach."""
import json
import logging
import os
import re

from fastapi import APIRouter, Depends, HTTPException

import acquisition
import crm
import crm_plus
import documents
import intelligence
import prospect
from security import current, throttle
from store import (admin, allrows, choice, clean, db, event, fail, get, lead, log,
                   now, number, one, owner)

router = APIRouter(prefix='/api/growth')
encode = prospect.encode
SOCIAL = ('抖音', '小红书', '视频号', '快手')


def migrate(c):
    if 'bound_account' not in [r[1] for r in c.execute('PRAGMA table_info(crm_identities)')]:
        c.execute("ALTER TABLE crm_identities ADD COLUMN bound_account INTEGER REFERENCES accounts(id)")
    c.execute("""CREATE TABLE IF NOT EXISTS growth_marks(
        candidate INTEGER PRIMARY KEY REFERENCES prospect_candidates(id) ON DELETE CASCADE,
        favorite INTEGER NOT NULL DEFAULT 0, target INTEGER NOT NULL DEFAULT 0,
        tags TEXT NOT NULL DEFAULT '[]', restricted INTEGER NOT NULL DEFAULT 0,
        report TEXT NOT NULL DEFAULT '{}', draft TEXT NOT NULL DEFAULT '',
        job INTEGER REFERENCES jobs(id) ON DELETE SET NULL)""")
    if 'writing' not in [r[1] for r in c.execute('PRAGMA table_info(growth_marks)')]:
        c.execute("ALTER TABLE growth_marks ADD COLUMN writing TEXT NOT NULL DEFAULT 'rules'")
    if 'review' not in [r[1] for r in c.execute('PRAGMA table_info(growth_marks)')]:
        c.execute("ALTER TABLE growth_marks ADD COLUMN review TEXT NOT NULL DEFAULT ''")
        # Legacy records retained message text but not the grant proof. Surface
        # them for identity review only. Never reconstruct consent from a phone.
        c.execute("""INSERT INTO growth_marks(candidate,review)
            SELECT r.id,'{"kind":"social"}' FROM prospect_candidates r
            JOIN prospect_plans p ON p.id=r.plan JOIN leads l ON l.phone=json_extract(r.data,'$.phone')
            WHERE r.imported=0 AND p.source='social' AND p.mode='own' AND r.lead IS NULL
            AND l.phone!='' AND l.channel_id='' AND json_extract(r.data,'$.channel_id')!=''
            AND json_extract(r.turns,'$[#-1].type') IN ('message','form')
            ON CONFLICT(candidate) DO UPDATE SET review=excluded.review""")
    c.execute("""CREATE TABLE IF NOT EXISTS growth_records(
        lead INTEGER PRIMARY KEY REFERENCES leads(id) ON DELETE CASCADE,
        restricted INTEGER NOT NULL DEFAULT 0, report TEXT NOT NULL DEFAULT '{}')""")
    c.execute("""CREATE TABLE IF NOT EXISTS growth_receipts(
        token TEXT PRIMARY KEY, lead INTEGER NOT NULL REFERENCES leads(id) ON DELETE CASCADE)""")
    c.execute("CREATE INDEX IF NOT EXISTS growth_receipt_lead ON growth_receipts(lead)")
    c.execute("CREATE INDEX IF NOT EXISTS growth_link ON prospect_candidates(lead)")


def save_map(rows, region, word, page, u):
    """One map history per member. Distinguish identically named stores by location."""
    with db(True) as c:
        plan = one(c, """SELECT * FROM prospect_plans WHERE owner=? AND source='local'
            AND platform='高德地图' AND kind='business' AND need='地图获客'""", u['id'])
        if not plan:
            i = c.execute("""INSERT INTO prospect_plans(owner,need,region,source,platform,kind,keywords,created)
                VALUES(?,'地图获客','','local','高德地图','business','[]',?)""", (u['id'], now())).lastrowid
            plan = get(c, 'prospect_plans', i)
        for row in rows:
            if not row.get('company'):
                continue
            fingerprint = prospect.fingerprint([row['company'],row['city'] or region,row['note'].split('\n')[0] or row['phone']])
            item = {**row, 'external_id': fingerprint}
            identity, _, _ = prospect.prepare(plan, item, word, page)
            prospect.collect(c, plan, [item], word, page)
            entry = one(c, 'SELECT id,version FROM prospect_candidates WHERE plan=? AND identity=?', plan['id'], identity)
            row.update(candidate=entry['id'], version=entry['version'])


def _mark(c, i):
    return one(c,'SELECT * FROM growth_marks WHERE candidate=?',i) or {}


def _restricted(c, r, p):
    if p['platform']=='高德地图' and os.getenv('AMAP_ALLOW_EXPORT')!='1':
        return True
    return bool(_mark(c,r['id']).get('restricted'))


def _restrict_lead(c, i):
    c.execute("""INSERT INTO growth_records(lead,restricted) VALUES(?,1)
                 ON CONFLICT(lead) DO UPDATE SET restricted=1""",(i,))


def check_export(c, items):
    limits = {r['lead'] for r in allrows(c,'SELECT lead FROM growth_records WHERE restricted=1')}
    if os.getenv('AMAP_ALLOW_EXPORT')!='1':
        limits.update(x['lead'] for x in allrows(c,"SELECT lead FROM crm_sources WHERE source='高德地图'"))
    if any(r['id'] in limits or r['permission']=='已拒绝' or crm_plus.invalid(c,r['id'])
           or (r['source']=='高德地图' and os.getenv('AMAP_ALLOW_EXPORT')!='1') for r in items):
        fail('包含来源不允许导出、已拒联或无效的客户，请改选可导出记录',403)


def _merge_tags(c, customer, tags):
    if not tags:
        return
    i = customer['id']
    old = one(c,'SELECT tags FROM crm_profiles WHERE lead=?',i)
    combined = list(dict.fromkeys((json.loads(old['tags']) if old else [])+tags))
    crm_plus.profile(c,i,{'tags':combined},customer['stage'])
    c.execute('UPDATE leads SET version=version+1 WHERE id=?',(i,))


def link_candidate(c, r, new, u):
    p = get(c,'prospect_plans',r['plan'])
    mark = _mark(c,r['id'])
    customer = get(c,'leads',new)
    if mark.get('review'):
        c.execute("UPDATE growth_marks SET review='' WHERE candidate=?",(r['id'],))
    _merge_tags(c,customer,json.loads(mark.get('tags','[]')))
    if _restricted(c,r,p):
        _restrict_lead(c,new)
    if mark.get('report') and mark['report']!='{}':
        c.execute("""INSERT INTO growth_records(lead,report) VALUES(?,?)
            ON CONFLICT(lead) DO UPDATE SET report=excluded.report WHERE growth_records.report='{}'""",
            (new,mark['report']))
    c.execute("UPDATE prospect_candidates SET lead=?,imported=1,version=version+1 WHERE id=?", (new,r['id']))


def capture_contact(c, i, text='', phone='', wechat=''):
    """Store volunteered details as unverified. Never displace the platform ID or a grant."""
    customer = get(c,'leads',i)
    if customer['permission']=='已拒绝' or crm_plus.invalid(c,i):
        return
    numbers = {crm_plus.normalize_phone(n) for n in acquisition._PHONE.findall(text)}
    accounts = set(acquisition._ACCOUNT.findall(text))
    if phone:
        numbers.add(crm_plus.normalize_phone(phone))
    if wechat:
        accounts.add(wechat)
    changed = []
    if len(numbers)==1 and not customer['phone']:
        value = numbers.pop()
        if re.fullmatch(r'\+?\d{7,18}',value) and not crm.duplicate(c,{**customer,'phone':value},i):
            c.execute('UPDATE leads SET phone=? WHERE id=?',(value,i))
            changed.append('电话')
    if len(accounts)==1:
        value = accounts.pop()
        profile = one(c,'SELECT custom FROM crm_profiles WHERE lead=?',i)
        custom = json.loads(profile['custom']) if profile else {}
        if (re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{4,31}',value) and '微信号' not in custom
                and len(custom)<20 and not crm.duplicate(c,{**customer,'channel_id':value},i)):
            crm_plus.profile(c,i,{'custom':{**custom,'微信号':value}},customer['stage'])
            changed.append('微信号')
    if changed:
        c.execute('UPDATE leads SET version=version+1 WHERE id=?',(i,))
        event(c,i,'系统','主动留资','已补充'+'、'.join(changed)+'，待核实，未增加联系授权')


def _draft(text):
    focus = next((name for name,pattern in intelligence._CONCEPTS.items() if re.search(pattern,text)), '')
    question = {'售价':'方便说下需要的规格和数量吗？','交付':'请问希望在哪个地区、什么时间交付？',
                '试用':'您想优先体验哪个使用场景？','保修':'方便告知产品型号和具体问题吗？'}.get(focus,'可以说说具体的使用场景和需求吗？')
    return '您好，'+('关于您关心的'+focus+'，' if focus else '')+question+'您可以直接在这里回复，也可自愿留下电话或微信，方便后续沟通。'



def _defer(c, i, info):
    c.execute("""INSERT INTO growth_marks(candidate,review) VALUES(?,?)
                 ON CONFLICT(candidate) DO UPDATE SET review=excluded.review""",(i,encode(info)))


def defer_business(c,u,data,row,target,auto,pool):
    """Store a conflicting spreadsheet row as an ordinary, owner-scoped opportunity."""
    plan = one(c,"""SELECT id FROM prospect_plans WHERE owner=? AND source='local'
                    AND platform='线索导入' AND kind='business'""",u['id'])
    pid = plan['id'] if plan else c.execute("""INSERT INTO prospect_plans(owner,need,region,source,platform,kind,keywords,created)
              VALUES(?,'核对客户身份','','local','线索导入','business','[]',?)""",(u['id'],now())).lastrowid
    key = prospect.fingerprint([data[k] for k in crm.fields])
    old = one(c,'SELECT id,imported FROM prospect_candidates WHERE plan=? AND identity=?',pid,key)
    if old:
        return None if old['imported'] else old['id']
    turn = dict(key=key,text=data['note'],ref='',url='',keyword='',page=0,timestamp=now())
    i = c.execute("""INSERT INTO prospect_candidates(plan,identity,data,turns,score,reason,blocked,updated)
             VALUES(?,?,?,?,?,?,0,?)""",(pid,key,encode({k:data[k] for k in crm.fields}),encode([turn]),
             data['score'],data['reason'],now())).lastrowid
    profile = {k:row[k] for k in ('tags','group_name','custom') if k in row}
    _defer(c,i,dict(kind='business',owner=target,auto=auto,pool=pool,profile=profile))
    return i


def _pending_inquiry(c, i, item):
    info = dict(kind='social')
    if item.get('can_store_contact') is True:
        info['can_store_contact'] = True
        if _valid_evidence(item):
            info.update({k:item[k] for k in ('consent','consent_proof','consent_scope','consent_expires')})
    _defer(c,i,info)


def _social_match(c,p,data):
    # A phone match alone cannot establish that the DM is from our original form.
    if (p['mode']!='own' or p['source']!='social' or not data['channel_id']
            or not re.fullmatch(r'\+?[0-9]{7,18}',data['phone'])):
        return None
    i = crm.find_duplicate(c,data)
    if not i:
        return None
    customer = get(c,'leads',i)
    if (customer['phone']!=data['phone'] or customer['channel_id'] or
            customer['source']!=p['platform']+' · 留资表单' or
            one(c,'SELECT 1 FROM crm_pool WHERE lead=?',i) or
            one(c,'SELECT 1 FROM crm_identities WHERE lead=? AND channel=?',i,p['platform']) or
            crm_plus.address_conflict(c,i,p['platform'],data['channel_id'])):
        return None
    form = one(c,"""SELECT 1 FROM prospect_candidates r JOIN prospect_plans p ON r.plan=p.id
                    WHERE r.lead=? AND p.source='social' AND p.mode='own' AND p.platform=? AND p.target=?
                    AND json_extract(r.data,'$.phone')=? AND json_extract(r.data,'$.channel_id')=''
                    AND EXISTS(SELECT 1 FROM json_each(r.turns) WHERE json_extract(value,'$.type')='form')""",
               i,p['platform'],p['target'],data['phone'])
    return ('social',[i]) if form else None


def _review_info(c,r,p,u,mark):
    if r['imported'] or r['label']=='无效' or not mark.get('review'):
        return None
    info = json.loads(mark['review'])
    social = info['kind']=='social'
    result = dict(kind=info['kind'],matches=[],evidence=None)
    if u['role']!='admin':
        return result
    data = json.loads(r['data'])
    match = _social_match(c,p,data) if social else crm.business_conflict(c,data)
    if not match:
        return result
    result['kind'],ids = match
    for i in ids:
        customer = get(c,'leads',i)
        blocked = customer['permission']=='已拒绝' or crm_plus.invalid(c,i)
        result['matches'].append(dict(id=i,version=customer['version'],name=customer['name'],
            company=customer['company'],city=customer['city'],note=customer['note'],phone=customer['phone'],
            source=customer['source'],blocked=blocked))
        if (social and not blocked and not r['blocked'] and _valid_evidence(info)
                and json.loads(r['turns'])[-1]['type'] in ('message','form')):
            result['evidence'] = dict(proof=info['consent_proof'],scope=info['consent_scope'],expires=info['consent_expires'])
    return result


def _resolve_business(c,r,p,u,info,review,customer,action):
    row = crm.sanitize(json.loads(r['data']))
    if action=='merge':
        new = customer['id']
        crm.remember_source(c,new,row['source'])
        if customer['permission']!='已拒绝':
            crm.import_refusal(c,u,new,row)
        c.execute("UPDATE leads SET version=version+1,updated=? WHERE id=?",(now(),new))
    else:
        profile = info.get('profile',{})
        if review['kind']=='switchboard':
            custom = profile.setdefault('custom',{})
            if not isinstance(custom,dict) or '共用总机' in custom:
                fail('请核对自定义字段中的共用总机')
            # A shared contact is informational only, never a second live identity.
            custom['共用总机'],row['phone'] = row['phone'],''
        if crm.duplicate(c,row):
            fail('其他身份已属于现有客户，请核实后处理',409)
        new = crm.add(c,u,row,owner(c,u,info['owner']),auto=info['auto'])
        crm_plus.profile(c,new,profile,get(c,'leads',new)['stage'])
        if info['pool']:
            crm_plus.offer(c,new,u)
        else:
            crm_plus.first_task(c,new,get(c,'leads',new)['owner'])
    link_candidate(c,r,new,u)
    event(c,new,u['name'],'核对商机',f"{row['source']} · {row['company']} · 商机 #{r['id']}\n"+row['note'])
    return new


@router.post('/review/{i}')
def resolve_review(i:int,b:dict,u=Depends(current)):
    admin(u)
    action = choice(b.get('action'),('merge','separate'))
    with db(True) as c:
        r,p = _candidate(c,i,u,number(b.get('version')))
        mark = _mark(c,i)
        review = _review_info(c,r,p,u,mark)
        selected = next((m for m in (review or {}).get('matches',[]) if m['id']==b.get('lead')),None)
        if not selected or selected['version']!=b.get('lead_version'):
            fail('客户或商机已变化，请刷新后核对',409)
        info = json.loads(mark['review'])
        new = selected['id']
        customer = get(c,'leads',new)
        if info['kind']=='social':
            if action!='merge':
                fail('同号私信只能确认关联，不能重复建档')
            if b.get('grant') is True and not review['evidence']:
                fail('缺少独立有效的渠道授权，请重新核实',409)
            turns = json.loads(r['turns'])
            data = json.loads(r['data'])
            c.execute('UPDATE leads SET channel_id=?,version=version+1 WHERE id=?',(data['channel_id'],new))
            for t in turns[:-1]:
                token = _token(p,data,t)
                if c.execute('INSERT OR IGNORE INTO growth_receipts VALUES(?,?)',(token,new)).rowcount:
                    crm.incoming(c,new,p['platform'],'客户消息',t['text'] or p['platform'])
            item = dict(info,type=turns[-1]['type'],consent=b.get('grant') is True and bool(review['evidence']))
            sync_inquiry(c,p,i,item)
            if get(c,'prospect_candidates',i)['lead']!=new:
                fail('暂时无法关联，请核对原账号及客户归属',409)
        else:
            new = _resolve_business(c,r,p,u,info,review,customer,action)
        c.execute('UPDATE prospect_candidates SET reviewer=? WHERE id=?',(u['id'],i))
        log(c,u,'确认关联客户' if action=='merge' else '确认保留独立客户',f'商机 #{i} → 客户 #{new}')
    return {'lead':new}


def _valid_evidence(item):
    expires = item.get('consent_expires')
    proof, scope = item.get('consent_proof'), item.get('consent_scope')
    return (item.get('consent') is True and type(expires) is int and now()<expires<=4102444800
            and isinstance(proof,str) and 0<len(proof.strip())<=500
            and isinstance(scope,str) and 0<len(scope.strip())<=160)


def _token(p,data,turn,wechat=''):
    return prospect.fingerprint([p['platform'],p['target'] if p['mode']=='own' else '',
        data['channel_id'] or data['phone'] or wechat,turn['type'],turn['ref'],turn['text']])


def _grant(c, u, p, customer, data, item):
    """Channel grants can only come from the linked first-party message/form feed."""
    if (p['mode']!='own' or item.get('type') not in ('message','form') or item.get('consent') is not True
            or p['platform'] not in SOCIAL or not data['channel_id']
            or customer['channel_id']!=data['channel_id'] or customer['permission']=='已拒绝'
            or crm_plus.invalid(c,customer['id'])):
        return
    if not _valid_evidence(item):
        return
    expires,proof,scope = item['consent_expires'],item['consent_proof'],item['consent_scope']
    if one(c,'SELECT 1 FROM crm_identities WHERE lead=? AND channel=?',customer['id'],p['platform']):
        return
    if crm_plus.address_conflict(c,customer['id'],p['platform'],data['channel_id']):
        return
    crm_plus.set_identity(c,u,customer,dict(channel=p['platform'],target=data['channel_id'],
        permission='已授权',proof=proof,scope=scope,expires=expires))
    c.execute("""UPDATE crm_identities SET bound_account=(SELECT id FROM accounts WHERE channel=? AND remote_id=?)
                 WHERE lead=? AND channel=?""",(p['platform'],p['target'],customer['id'],p['platform']))
    c.execute('UPDATE leads SET version=version+1 WHERE id=?',(customer['id'],))


def _same_platform(c, customer, p, raw):
    if p['source']!='social':
        return True
    target = raw['channel_id']
    if customer['channel_id']!=target or (not target and customer['phone']!=raw['phone']):
        return False
    if not (customer['source'].split(' · ')[0]==p['platform'] or
            one(c,'SELECT 1 FROM crm_identities WHERE lead=? AND channel=? AND target=?',
                customer['id'],p['platform'],target)):
        return False
    if p['mode']=='own':
        bound = one(c,"""SELECT a.remote_id FROM crm_identities g JOIN accounts a ON a.id=g.bound_account
                      WHERE g.lead=? AND g.channel=?""",customer['id'],p['platform'])
        if bound and bound['remote_id']!=p['target']:
            return False
    return True


def sync_inquiry(c, p, row_id, item):
    r = get(c,'prospect_candidates',row_id)
    if item.get('can_export') is False or (p['source'] in ('company','social','qcc') and item.get('can_export') is not True
            and os.getenv('PROSPECT_ALLOW_EXPORT')!='1'):
        c.execute("""INSERT INTO growth_marks(candidate,restricted) VALUES(?,1)
                     ON CONFLICT(candidate) DO UPDATE SET restricted=1""",(row_id,))
        if r['lead']:
            _restrict_lead(c,r['lead'])
    if p['source']!='social' or p['kind']!='comments':
        return
    data = json.loads(r['data'])
    turns = json.loads(r['turns'])
    turn = turns[-1]
    own = p['mode']=='own'
    if own:
        prospect.check_account(c,p['platform'],p['target'])
    direct = own and item.get('type') in ('message','form')
    if p['mode']=='followers':
        # Only a pre-existing grant on a verified target can support a draft.
        existing = one(c,"""SELECT l.* FROM leads l JOIN crm_identities g ON g.lead=l.id
            WHERE g.channel=? AND g.target=? AND g.permission='已授权' AND g.expires>?
            AND l.permission!='已拒绝' AND NOT EXISTS(SELECT 1 FROM crm_pool WHERE lead=l.id)""",
            p['platform'],data['channel_id'],now())
        actor=get(c,'users',p['owner'])
        if (not existing or r['blocked'] or not actor['active'] or crm_plus.invalid(c,existing['id'])
              or (actor['role']!='admin' and existing['owner']!=actor['id'])):
            return
        if not r['imported']:
            link_candidate(c,r,existing['id'],actor)
        if r['lead']==existing['id'] or not r['imported']:
            c.execute("""INSERT INTO growth_marks(candidate,draft) VALUES(?,?)
                ON CONFLICT(candidate) DO UPDATE SET draft=excluded.draft WHERE growth_marks.job IS NULL""",
                (row_id,'您好，请问您希望了解哪些产品信息？可以直接在这里回复。'))
        return
    if not (direct or r['blocked'] or r['lead'] or (r['score']>=10 and (json.loads(r['intent_hits']) or r['score']>=70))):
        return
    u = get(c,'users',p['owner'])
    if not u['active']:
        return
    raw = crm.sanitize(data)
    wechat = data.get('wechat','') if direct and item.get('can_store_contact') is True else ''
    wx_only = not raw['channel_id'] and not raw['phone'] and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{4,31}',wechat)
    if not raw['channel_id'] and not (direct and raw['phone']) and not wx_only:
        return
    raw['source'] = p['platform']+' · '+({'message':'私信','form':'留资表单'}.get(item.get('type'),'自有评论') if own else '社媒意向')
    token = _token(p,raw,turn,wechat)
    receipt = one(c,'SELECT lead FROM growth_receipts WHERE token=?',token)
    lookup = {**raw,'channel_id':wechat} if wx_only else raw
    i = r['lead'] or (receipt or {}).get('lead') or crm.find_duplicate(c,lookup)
    if (direct and raw['channel_id'] and raw['phone'] and not r['imported']
            and ((i and not _same_platform(c,get(c,'leads',i),p,raw)) or
                 (not i and crm.duplicate(c,lookup)))):
        _pending_inquiry(c,row_id,item)
        return
    if wx_only:
        if not i and crm.duplicate(c,lookup):
            return
        if i and not one(c,"""SELECT 1 FROM crm_profiles WHERE lead=?
            AND json_extract(custom,'$.微信号')=? COLLATE NOCASE""",i,wechat):
            return
        if not i:
            # Include the validated handle for stable, distinct first-inquiry deduplication.
            raw['note']=(raw['note'][:5900]+'\n微信号 '+wechat).strip()
    if i:
        customer = get(c,'leads',i)
        # Updates to a linked, phone-only form still belong to it after the
        # administrator associates the customer's later platform identity.
        known_form = (direct and item.get('type')=='form' and r['lead']==i and not raw['channel_id']
                      and raw['phone'] and raw['phone']==customer['phone'])
        if not known_form and not _same_platform(c,customer,p,raw):
            return
        if u['role']!='admin' and customer['owner']!=u['id']:
            if r['blocked']:
                crm_plus.deny_all(c,i,'授权社媒收到退订')
                event(c,i,'系统','拒绝联系','授权社媒收到退订')
                log(c,'系统','社媒退订',i)
                c.execute('UPDATE leads SET version=version+1 WHERE id=?',(i,))
            return
        crm.remember_source(c,i,raw['source'])
    else:
        if r['imported']:
            return
        i = crm.add(c,u,raw,u['id'],auto=u['role']=='admin')
        if not i:
            return
        customer = get(c,'leads',i)
        if not r['blocked'] and customer['permission']!='已拒绝':
            crm_plus.first_task(c,i,customer['owner'])
    if not r['lead']:
        link_candidate(c,r,i,u)
        event(c,i,u['name'],'商机来源',f"{raw['source']} · 方案 #{p['id']} · 商机 #{row_id}")
    if receipt and not r['blocked']:
        # A supplier may refresh consent metadata without adding a new message.
        if item.get('can_store_contact') is True:
            capture_contact(c,i,turn['text'],data['phone'],data.get('wechat',''))
        _grant(c,u,p,customer,data,item)
        return
    c.execute('INSERT OR IGNORE INTO growth_receipts VALUES(?,?)',(token,i))
    crm.incoming(c,i,p['platform'],'客户消息',turn['text'] or raw['source'])
    customer = get(c,'leads',i)
    if r['blocked'] or customer['permission']=='已拒绝':
        crm_plus.deny_all(c,i,'授权社媒收到退订')
        c.execute("UPDATE leads SET score=0,reason='客户已退订' WHERE id=?",(i,))
        log(c,'系统','社媒收到拒联或保持原拒联',i)
        c.execute("UPDATE growth_marks SET draft='' WHERE candidate IN (SELECT id FROM prospect_candidates WHERE lead=?)",(i,))
        return
    if crm_plus.invalid(c,i):
        return
    if item.get('can_store_contact') is True:
        capture_contact(c,i,turn['text'],data['phone'],data.get('wechat',''))
    _grant(c,u,p,customer,data,item)
    if not raw['channel_id']:
        return
    # A newer message supersedes unreviewed drafts and unsent scheduled outreach.
    c.execute("""UPDATE jobs SET status='cancelled',result='客户有新消息，请重新核对'
        WHERE id IN (SELECT job FROM growth_marks m JOIN prospect_candidates r ON r.id=m.candidate
             JOIN prospect_plans p ON p.id=r.plan WHERE r.lead=? AND p.platform=?)
        AND status IN ('pending','queued','manual')""",(i,p['platform']))
    c.execute("""UPDATE growth_marks SET draft='' WHERE job IS NULL AND candidate IN
        (SELECT r.id FROM prospect_candidates r JOIN prospect_plans p ON p.id=r.plan
         WHERE r.lead=? AND p.platform=?)""",(i,p['platform']))
    draft = _draft(turn['text'])
    if documents.blocked(c,turn['text'],draft):
        return
    writing = 'waiting' if _auto_model() and one(c,"""SELECT 1 FROM crm_identities
           WHERE lead=? AND channel=? AND target=? AND permission='已授权' AND expires>?""",
           i,p['platform'],raw['channel_id'],now()) else 'rules'
    c.execute("""INSERT INTO growth_marks(candidate,draft,writing) VALUES(?,?,?)
        ON CONFLICT(candidate) DO UPDATE SET draft=excluded.draft,writing=excluded.writing,job=NULL""",
        (row_id,draft,writing))


def _candidate(c, i, u, version=None):
    r = get(c,'prospect_candidates',i)
    p = prospect.fetch_plan(c,r['plan'],u)
    if version is not None and r['version']!=version:
        fail('商机已更新，请重新查看后操作',409)
    return r,p


def _linked(c, r, u):
    if r['lead']:
        customer = get(c,'leads',r['lead'])
        if u['role']=='admin' or u['id']==customer['owner']:
            return customer


@router.get('/list')
def listing(mode:str='all', page:int=1, q:str='', u=Depends(current)):
    filters = {'all':'(m.favorite=1 OR m.target=1 OR m.tags!="[]")',
               'favorite':'m.favorite=1','target':'m.target=1',
               'review':"m.review!='' AND r.imported=0 AND r.label!='无效'",
               'map':"p.platform='高德地图' AND p.source='local'",
               'draft':"m.draft!='' AND m.job IS NULL AND r.blocked=0 AND r.label!='无效' AND l.permission!='已拒绝' AND coalesce(x.invalid_reason,'')=''"}
    scope,args = crm.visible(u,'p.')
    clause = filters[choice(mode,filters)]
    if mode=='draft':
        scope,args = crm.visible(u,'l.')
    base = """ FROM prospect_candidates r JOIN prospect_plans p ON p.id=r.plan
       LEFT JOIN growth_marks m ON m.candidate=r.id LEFT JOIN leads l ON l.id=r.lead
       LEFT JOIN crm_lifecycle x ON x.lead=r.lead WHERE """+scope+' AND '+clause
    if q:
        base += " AND instr(lower(r.data||coalesce(m.tags,'')),lower(?))>0"
        args.append(clean(q,100))
    with db() as c:
        rows = allrows(c,"""SELECT r.id,r.score,r.updated,r.data,r.blocked,r.imported,p.platform,m.tags,
                       m.favorite,m.target"""+base+' ORDER BY r.updated DESC,r.id DESC LIMIT 21 OFFSET ?',
                       *args,(number(page)-1)*20)
        for r in rows:
            data = json.loads(r.pop('data'))
            r['name'] = data['company'] or data['name'] or data['channel_id'] or '商机 #'+str(r['id'])
            r['note'] = data['note'][:100]
            r['tags'] = json.loads(r['tags'] or '[]')
        return dict(items=rows[:20],more=len(rows)>20)


def _read(c, kind, i, u):
    info = _read_record(c,kind,i,u)
    if info['blocked'] and info['report'].get('fields'):
        info['report']['fields'].update(推荐沟通内容='停止联系',跟进优先级='已拒联或无效，不得触达')
    return info


def _read_record(c, kind, i, u):
    if kind=='lead':
        customer = lead(c,u,i)
        report = one(c,'SELECT report FROM growth_records WHERE lead=?',i)
        return dict(data={k:customer[k] for k in crm.fields},version=customer['version'],
                    report=json.loads(report['report']) if report else {},score=customer['score'],
                    reason=customer['reason'],lead=customer['id'],lead_version=customer['version'],
                    blocked=customer['permission']=='已拒绝' or crm_plus.invalid(c,i))
    r = get(c,'prospect_candidates',i)
    p = get(c,'prospect_plans',r['plan'])
    customer = _linked(c,r,u)
    mark = _mark(c,i)
    if not (customer and mark.get('draft')):
        prospect.fetch_plan(c,r['plan'],u)
    blocked = bool(r['label']=='无效' or r['blocked'] or (customer and (customer['permission']=='已拒绝' or crm_plus.invalid(c,r['lead']))))
    data = json.loads(r['data'])
    grant = None
    if customer and not blocked:
        grant = one(c,"""SELECT scope,expires,bound_account FROM crm_identities WHERE lead=? AND channel=?
            AND target=? AND expires>? AND permission='已授权'""",customer['id'],p['platform'],data['channel_id'],now())
    return dict(data=data,score=r['score'],reason=r['reason'],version=r['version'],blocked=blocked,
                review=_review_info(c,r,p,u,mark),
                imported=r['imported'],label=r['label'],lead=customer and customer['id'],
                lead_version=customer and customer['version'],kind=p['kind'],platform=p['platform'],
                account=p['target'] if p['mode']=='own' else '',industry=p['industry'],need=p['need'],
                favorite=bool(mark.get('favorite')),target=bool(mark.get('target')),tags=json.loads(mark.get('tags','[]')),
                report=json.loads(mark.get('report','{}')),draft=mark.get('draft') if customer and not blocked else '',
                writing=mark.get('writing','rules'),can_edit=u['role']=='admin' or u['id']==p['owner'],job=mark.get('job'),grant=grant,
                exportable=not (blocked or _restricted(c,r,p) or (r['imported'] and not customer)))


@router.get('/detail/{kind}/{i}')
def detail(kind:str, i:int, u=Depends(current)):
    with db() as c:
        info = _read(c,choice(kind,('lead','candidate')),i,u)
        info['products'] = [x['product'] for x in allrows(c,"SELECT DISTINCT product FROM sales_agents WHERE product!='' LIMIT 100")]
        return info


@router.post('/mark/{i}')
def mark(i:int, b:dict, u=Depends(current)):
    tags = b.get('tags')
    if not isinstance(tags,list) or len(tags)>20:
        fail('每条商机最多 20 个标签')
    tags = list(dict.fromkeys(clean(v,30,True) for v in tags))
    with db(True) as c:
        r,_ = _candidate(c,i,u,number(b.get('version')))
        c.execute("""INSERT INTO growth_marks(candidate,favorite,target,tags) VALUES(?,?,?,?)
            ON CONFLICT(candidate) DO UPDATE SET favorite=excluded.favorite,target=excluded.target,tags=excluded.tags""",
            (i,int(b.get('favorite') is True),int(b.get('target') is True),encode(tags)))
        customer = _linked(c,r,u)
        if customer:
            _merge_tags(c,customer,tags)
        c.execute('UPDATE prospect_candidates SET version=version+1 WHERE id=?',(i,))
        log(c,u,'更新收藏、标签与目标名单',i)
    return {'ok':True}


@router.get('/export/{i}')
def export(i:int, u=Depends(current)):
    with db(True) as c:
        r,p = _candidate(c,i,u)
        data = json.loads(r['data'])
        if _restricted(c,r,p) or r['blocked'] or r['label']=='无效':
            fail('此商机不可导出',403)
        duplicate = r['lead'] or crm.find_duplicate(c,crm.sanitize(data))
        if duplicate:
            check_export(c,[lead(c,u,duplicate)])
        elif r['imported'] or crm.duplicate(c,crm.sanitize(data)):
            fail('请先核对关联客户',403)
        log(c,u,'导出商机',i)
        return crm.csv_response([{**data,'score':r['score'],'reason':r['reason']}])


def import_candidate(c,r,p,u,target,b,pool=False,pending=None):
    data = json.loads(r['data'])
    if p['kind']=='comments':
        data['note'] = '\n'.join(dict.fromkeys(t['text'] for t in json.loads(r['turns'])))[-6000:]
    row = crm.sanitize(data)
    row.update(score=r['score'],reason=r['reason'])
    held = _mark(c,r['id']).get('review')
    if held or (p['kind']=='business' and crm.business_conflict(c,row)):
        if not held:
            _defer(c,r['id'],dict(kind='business',owner=target,auto=u['role']=='admin' and not b.get('owner') and not pool,pool=pool))
        if pending is not None:pending.append(r['id'])
        return None
    if p['source']=='social':
        match = crm.find_duplicate(c,row)
        if match and not _same_platform(c,get(c,'leads',match),p,row):
            return None
    new = crm.add(c,u,row,target,auto=u['role']=='admin' and not b.get('owner') and not pool)
    if not new:
        match = crm.find_duplicate(c,row)
        if match:
            existing = get(c,'leads',match)
            if (u['role']=='admin' or existing['owner']==u['id']) and not crm_plus.invalid(c,match) and existing['permission']!='已拒绝':
                link_candidate(c,r,match,u)
        return None
    link_candidate(c,r,new,u)
    if data.get('wechat'):
        capture_contact(c,new,wechat=data['wechat'])
    if pool:
        crm_plus.offer(c,new,u)
    else:
        crm_plus.first_task(c,new,get(c,'leads',new)['owner'])
    event(c,new,u['name'],'商机来源',f"{data['source']} · 方案 #{p['id']} · 商机 #{r['id']}")
    c.execute("UPDATE prospect_candidates SET label='有效',reviewer=? WHERE id=?",(u['id'],r['id']))
    return new


@router.post('/import')
def save(b:dict, u=Depends(current)):
    items = b.get('items')
    if not isinstance(items,list) or not 1<=len(items)<=200 or not all(isinstance(x,dict) for x in items):
        fail('请选择 1–200 条商机')
    pool = b.get('pool') is True
    if pool:
        admin(u)
    ids, pending = [], []
    with db(True) as c:
        target = owner(c,u,b.get('owner'))
        for item in items:
            r,p = _candidate(c,item.get('id'),u,number(item.get('version')))
            if r['imported']:
                continue
            if r['blocked'] or r['label']=='无效' or (p['kind']!='business' and r['label']!='有效'):
                fail('请先核实商机并标注有效，拒联或无效的记录不可转入')
            new = import_candidate(c,r,p,u,target,b,pool,pending)
            if not new:
                continue
            ids.append(new)
        log(c,u,'复核商机并入池',len(ids))
    result = dict(added=len(ids),ids=ids,skipped=len(items)-len(ids))
    if pending:result['reviews']=pending
    return result


@router.post('/submit/{i}')
def submit(i:int, b:dict, u=Depends(current)):
    import delivery
    due = number(b.get('due'),now(),now()+366*86400)
    body = clean(b.get('body'),1000,True)
    with db(True) as c:
        r = _read(c,'candidate',i,u)
        if not r['draft'] or r['job'] or r['version']!=b.get('version') or r['lead_version']!=b.get('lead_version'):
            fail('草稿或客户资料已变化，请重新核对',409)
        if documents.blocked(c,r['data']['note'],body):fail(documents.RESTRICTED)
        account = get(c,'accounts',b.get('account'))
        if (account['channel'] not in SOCIAL or account['channel']!=r['platform']
                or (r['account'] and account['remote_id']!=r['account'])):
            fail('请选择对应的已登记社媒账号')
        customer = lead(c,u,r['lead'])
        target = crm_plus.resolve_target(c,customer,r['platform'],due,account['id'])
        if not target or target!=r['data']['channel_id']:
            fail('授权与当前社媒账号不符')
        if one(c,"""SELECT 1 FROM jobs j JOIN accounts a ON a.id=j.account WHERE j.lead=?
                AND a.channel=? AND j.status IN ('pending','queued','sending','accepted','manual','uncertain')""",
                r['lead'],r['platform']):
            fail('该客户在此渠道已有未完结任务，请先核对',409)
        job = delivery.submit(c,u,'contact',account['id'],r['lead'],'社媒私信 · 商机 #'+str(i),body,due,target)
        c.execute('UPDATE growth_marks SET job=?,draft=? WHERE candidate=?',(job,body,i))
        c.execute('UPDATE prospect_candidates SET version=version+1 WHERE id=?',(i,))
        log(c,u,'社媒私信提交管理员审核',job)
        return dict(id=job)


FIELDS = ('潜在需求','匹配产品','推荐切入点','推荐沟通内容','潜在决策岗位','跟进优先级')


def _local_analysis(r, product):
    data = r['data']
    retail = re.search('店|餐厅|商场|咖啡|商超|酒店|门市',data['company']+r.get('industry',''))
    tasks = '门店使用量、补货周期和售后响应' if retail else '现有方案、采购规模和交付要求'
    roles = '店长、运营负责人、采购负责人' if retail else '业务负责人、采购经理、技术负责人'
    focus = [n for n,pat in intelligence._CONCEPTS.items() if re.search(pat,data['note'])] if r.get('kind')!='business' else []
    offer = product or '待补充产品资料'
    message = _draft(data['note']) if focus else f"您好，想了解一下贵方近期是否在评估{product or '新的供应方案'}？"
    priority = '优先核实' if r['score']>=70 else '正常跟进' if r['score']>=40 else '先核实需求'
    topic = '、'.join(focus) if focus else tasks
    evidence = [name for _,name,pattern in intelligence._SIGNALS if re.search(pattern,data['note'])]
    if r.get('kind') in ('business','works'):
        evidence = []
    need = '建议核实'+topic+'，现有资料不足以确认采购意向'
    if evidence:
        need = '原文有'+'、'.join(evidence[:3])+'信号，待核实'+topic
    angle = '先询问'+tasks+'，再根据实际情况提供对比资料'
    if '交付' in focus:
        angle = '先确认收货地和最晚到货时间，向供应端核实库存与运输周期后再回复'
    elif '售价' in focus:
        angle = '确认规格、用量和是否含运费，按相同口径提供报价'
    elif '试用' in focus:
        angle = '先确认试用场景和期望时间，再核实可用名额'
    fit = '核对门店规模、使用频次与预算' if retail else '核对使用场景、规格与采购预算'
    if r.get('kind') not in ('business','works') and intelligence._NO.search(data['note']):
        need,priority,angle,message = '客户暂时没有采购意向','暂缓跟进','等待客户主动提出新需求','暂不建议主动联系'
    return dict(zip(FIELDS,[need,offer+' · '+fit,angle,message,roles+'，需核实实际分工',
                            priority+' · '+r['reason'][:150]]))


def _model_analysis(r, product):
    if os.getenv('FLOW_PREVIEW')=='1':
        fail('验收模式不调用外部模型')
    config = intelligence._config()
    if not config:
        fail('请先配置 AI 模型',503)
    prompt = prospect.mask(r['data']['note'][:1200],r['data'])
    prompt = acquisition._ACCOUNT.sub('［已隐藏］',acquisition._PHONE.sub('［已隐藏］',prompt))
    rule = '仅返回一个 JSON 对象，每个值是非空短文本，字段为'+ '、'.join(FIELDS)+'。区分证据和推测，岗位只可推测职能。推荐沟通内容限定为一个以请问开头的需求确认问句，勿声称能交付或演示。不要编造联系方式、价格或承诺。'
    text = intelligence._request_model(config,'campaign',prompt,
        dict(产品=product,行业=r.get('industry',''),意向分=r['score']),[],instruction=rule)
    try:
        obj = json.loads(re.sub(r'^```(?:json)?\s*|\s*```$','',text).strip())
        if not isinstance(obj,dict) or any(not isinstance(obj.get(k),str) or not 1<=len(obj[k].strip())<=500 for k in FIELDS):
            raise ValueError
    except (ValueError,TypeError):
        fail('模型未返回完整的六项分析，请重试或选择本地分析',502)
    result = {k:obj[k].strip() for k in FIELDS}
    result['推荐沟通内容'] = _normalize_question(result['推荐沟通内容'])
    if not _safe_question(result['推荐沟通内容']):
        result['推荐沟通内容'] = _local_analysis(r,product)['推荐沟通内容']
    return result


@router.post('/analyze/{kind}/{i}')
def analyze(kind:str, i:int, b:dict, u=Depends(current)):
    choice(kind,('lead','candidate'))
    throttle(('growth-analysis',u['id']),30,60)
    with db() as c:
        r = _read(c,kind,i,u)
        if r['version']!=b.get('version') or not r.get('can_edit',True):
            fail('资料已变化或无权编辑，请重新查看',409)
        product = clean(b.get('product'),160)
        if documents.blocked(c,r['data']['note'],product,r.get('industry','')):fail(documents.RESTRICTED)
    use_model = b.get('model') is True
    fields = _model_analysis(r,product) if use_model else _local_analysis(r,product)
    if r['blocked']:
        fields.update(推荐沟通内容='停止联系',跟进优先级='已拒联或无效，不得触达')
    report = dict(fields=fields,product=product,model=use_model,created=now())
    with db(True) as c:
        if documents.blocked(c,r['data']['note'],product,*fields.values()):fail(documents.RESTRICTED)
        latest = _read(c,kind,i,u)
        if latest['version']!=r['version'] or latest['blocked']!=r['blocked'] or not latest.get('can_edit',True):
            fail('资料在分析期间发生了变化，请重新分析',409)
        if kind=='candidate':
            c.execute("""INSERT INTO growth_marks(candidate,report) VALUES(?,?)
                         ON CONFLICT(candidate) DO UPDATE SET report=excluded.report""",(i,encode(report)))
            c.execute('UPDATE prospect_candidates SET version=version+1 WHERE id=?',(i,))
        else:
            c.execute("""INSERT INTO growth_records(lead,report) VALUES(?,?)
                         ON CONFLICT(lead) DO UPDATE SET report=excluded.report""",(i,encode(report)))
            c.execute('UPDATE leads SET version=version+1 WHERE id=?',(i,))
        log(c,u,'分析'+('客户' if kind=='lead' else '商机'),i)
    return report


def _auto_model():
    mode = os.getenv('SOCIAL_DRAFT_MODEL','local')
    if os.getenv('FLOW_PREVIEW')=='1' or mode not in ('local','enabled'):
        return False
    try:
        config = intelligence._config()
    except ValueError:
        return False
    if not config:
        return False
    from urllib.parse import urlsplit
    return mode=='enabled' or urlsplit(config[0]).hostname in ('127.0.0.1','localhost','::1')


def _rewrite(r):
    if os.getenv('FLOW_PREVIEW')=='1':
        fail('验收环境不调用外部模型')
    config = intelligence._config()
    if not config:
        fail('请先配置模型',503)
    with db() as c:
        if documents.blocked(c,r['data']['note']):fail(documents.RESTRICTED)
    text = prospect.mask(r['data']['note'][:800],r['data'])
    instruction = ('只输出一个以“请问”开头、以“？”结束的短问句，向咨询者核实一个具体使用需求。'
                   '只提问，不加称呼、解释、联系方式或任何关于卖方能力和安排的陈述。')
    body = intelligence._request_model(config,'sales',text or '用户主动留资，具体需求待确认',{},[],instruction=instruction)
    body = _normalize_question(body)
    if not _safe_question(body):
        fail('模型草稿含未核实的内容，请检查本地草稿',502)
    reply = '您好，'+body+'您可以直接在这里回复，也可自愿留下电话或微信，方便后续沟通。'
    with db() as c:
        if documents.blocked(c,r['data']['note'],reply):fail(documents.RESTRICTED)
    return reply


def _normalize_question(text):
    return re.sub(r'[?？]+$','？',(text or '').strip(' “”"\n'))


def _safe_question(text):
    if not text or not re.fullmatch(r'请问[^。！？?!；;\n]{3,90}？',text):
        return False
    return not re.search(r'我们|本公司|我司|可以提供|安排好|承诺|保证|优惠|现货|免费|特价|电话|微信|网址|https?|www\.|［|[0-9]{5}',text,re.I)


@router.post('/rewrite/{i}')
def rewrite(i:int,b:dict,u=Depends(current)):
    throttle(('growth-write',u['id']),20,60)
    with db() as c:
        r = _read(c,'candidate',i,u)
        if r['version']!=b.get('version') or not r['draft'] or r['job']:
            fail('草稿已变化，请刷新后重试',409)
    return dict(body=_rewrite(r))


def draft_tick():
    # A single worker, one bounded call per eligible inquiry. The original
    # local draft remains usable if the model is slow or rejects an input.
    with db() as c:
        task = one(c,"""SELECT r.id,l.owner FROM growth_marks m JOIN prospect_candidates r ON r.id=m.candidate
             JOIN prospect_plans p ON p.id=r.plan JOIN leads l ON r.lead=l.id
             JOIN users u ON u.id=l.owner AND u.active=1
             JOIN crm_identities g ON g.lead=l.id AND g.channel=p.platform
             WHERE m.writing='waiting' AND m.draft!='' AND m.job IS NULL AND r.blocked=0 AND r.label!='无效'
             AND g.permission='已授权' AND g.expires>? AND l.permission!='已拒绝'
             AND NOT EXISTS(SELECT 1 FROM crm_pool WHERE lead=l.id) ORDER BY r.updated LIMIT 1""",now())
        if not task:
            return
        i = task['id']
        r = _read(c,'candidate',i,get(c,'users',task['owner']))
    body, status = r['draft'] or '', 'rules'
    if r['grant'] and body:
        try:
            body, status = _rewrite(r), 'model'
        except (RuntimeError,ValueError,HTTPException):
            status = 'failed'
    with db(True) as c:
        if documents.blocked(c,r['data']['note'],body):
            body,status = '','failed'
        c.execute("""UPDATE growth_marks SET writing=?,draft=? WHERE candidate=? AND job IS NULL AND draft!=''
                 AND writing='waiting' AND EXISTS(SELECT 1 FROM prospect_candidates r JOIN leads l ON l.id=r.lead
                    WHERE r.id=? AND r.version=? AND l.version=? AND l.permission!='已拒绝')""",
                  (status,body,i,i,r['version'],r['lead_version']))


def worker(stop):
    while not stop.wait(8):
        if _auto_model():
            try:
                draft_tick()
            except Exception:
                logging.exception('Social draft worker failed')
