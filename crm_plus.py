"""Per-channel consent, customer segmentation and sales routing.

Callers provide a connection already in a transaction. A lead-level refusal
overrides all channel grants. No lead-level flag alone permits a send.
"""
import json
import re
import sqlite3
import unicodedata
import release
from store import (CHANNELS, admin, allrows, choice, clean, event, fail, get,
                   log, now, number, one, setting, setting_set, task)

CONTACT_CHANNELS = [x for x in CHANNELS if x not in ('数字人','朋友圈')] + ['人工电话']
PHONE_CHANNELS = ('短信', 'AI 外呼', '人工电话')
WX_SERVICE = '微信客服'
PENDING = "('pending','queued','manual')"


def migrate_leadpool(c):
    c.execute("""CREATE TABLE IF NOT EXISTS crm_sources(
        lead INTEGER NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
        source TEXT NOT NULL, created INTEGER NOT NULL,
        PRIMARY KEY(lead,source))""")
    c.execute("""CREATE TABLE IF NOT EXISTS crm_lifecycle(
        lead INTEGER PRIMARY KEY REFERENCES leads(id) ON DELETE CASCADE,
        customer INTEGER NOT NULL DEFAULT 0, invalid_reason TEXT NOT NULL DEFAULT '')""")
    c.execute("CREATE INDEX IF NOT EXISTS crm_match_phone ON leads(phone COLLATE NOCASE)")
    c.execute("CREATE INDEX IF NOT EXISTS crm_match_channel ON leads(channel_id COLLATE NOCASE)")


def migrate(c):
    if release.LEVEL >= 10:
        migrate_leadpool(c)
    c.execute("""CREATE TABLE IF NOT EXISTS crm_profiles(
        lead INTEGER PRIMARY KEY REFERENCES leads(id) ON DELETE CASCADE,
        group_name TEXT NOT NULL, tags TEXT NOT NULL, custom TEXT NOT NULL,
        deal_cents INTEGER, won_at INTEGER,
        legacy_permission TEXT NOT NULL DEFAULT '',legacy_proof TEXT NOT NULL DEFAULT '')""")
    c.execute("""CREATE TABLE IF NOT EXISTS crm_pool(
        lead INTEGER PRIMARY KEY REFERENCES leads(id) ON DELETE CASCADE,
        offered INTEGER NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS crm_identities(
        lead INTEGER NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
        channel TEXT NOT NULL, target TEXT NOT NULL, permission TEXT NOT NULL,
        scope TEXT NOT NULL DEFAULT '', proof TEXT NOT NULL DEFAULT '',
        expires INTEGER NOT NULL DEFAULT 0, updated INTEGER NOT NULL, verified INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(lead,channel), UNIQUE(channel,target))""")
    c.execute("CREATE INDEX IF NOT EXISTS crm_expiry ON crm_identities(expires) WHERE permission='已授权'")
    c.execute("CREATE INDEX IF NOT EXISTS crm_group ON crm_profiles(group_name)")
    if release.LEVEL>=10:
        c.execute("""CREATE INDEX IF NOT EXISTS crm_profile_wechat
                     ON crm_profiles(json_extract(custom,'$.微信号') COLLATE NOCASE)""")
    c.execute("CREATE INDEX IF NOT EXISTS crm_target ON crm_identities(target COLLATE NOCASE)")
    if setting(c, 'crm_consent_migrated') != '1':
        # v0.1 proofs have no unambiguous channel. Keep them visible for review.
        c.execute("""UPDATE jobs SET status='uncertain',
            result='升级前状态 '||status||' · 已暂停。请复核旧授权和发送状态，登记核实结果后按需重建。'||result
            WHERE lead IS NOT NULL AND status IN """ + PENDING)
        c.execute("""INSERT OR IGNORE INTO crm_profiles(lead,group_name,tags,custom,legacy_permission,legacy_proof)
                  SELECT id,'','[]','{}',permission,proof FROM leads WHERE permission!='待确认' OR proof!=''""")
        setting_set(c, 'crm_consent_migrated', '1')


def next_owner(c, fallback_id):
    if setting(c, 'crm_routing') != 'round_robin':
        return fallback_id
    last = int(setting(c, 'crm_last_owner', '0'))
    target = one(c, """SELECT id FROM users WHERE active=1 AND role='sales'
                       ORDER BY id<=?, id LIMIT 1""", last)
    if not target:
        return fallback_id
    setting_set(c, 'crm_last_owner', str(target['id']))
    return target['id']


def first_task(c, i, owner_id):
    hours = int(setting(c, 'crm_follow_hours', '0'))
    if hours and get(c,'leads',i)['permission']!='已拒绝' and not invalid(c,i):
        task(c, '首次跟进 · 确认需求与联系授权', owner_id, now() + hours*3600, i)


def find_identity(c, channel, target):
    row = one(c, "SELECT lead FROM crm_identities WHERE channel=? AND target=? AND verified=1",
              channel, target)
    return row['lead'] if row else None


def bind_identity(c, lead_id, channel, target):
    """Bind the immutable customer identity supplied by the verified service."""
    choice(channel, [WX_SERVICE,'企业微信'])
    target = clean(target, 300, True)
    if find_identity(c, channel, target) == lead_id:
        return
    try:
        c.execute("""INSERT INTO crm_identities(lead,channel,target,permission,updated,verified)
                     VALUES(?,?,?,'待确认',?,1)""", (lead_id, channel, target, now()))
    except sqlite3.IntegrityError:
        fail('客服身份关联冲突，请核实归属', 409)
    c.execute('UPDATE leads SET version=version+1 WHERE id=?', (lead_id,))


def stop_contact(c, i, channel=None, reason='客户授权、联系人或负责人发生变更'):
    sql = "UPDATE jobs SET status='cancelled',result=? WHERE lead=? AND status IN " + PENDING
    args = [reason, i]
    if channel:
        sql += ' AND account IN (SELECT id FROM accounts WHERE channel=?)'
        args.append(channel)
    c.execute(sql, args)


def discard_drafts(c, i):
    if release.LEVEL >= 10 and c.execute('PRAGMA user_version').fetchone()[0]>=10:
        c.execute("""UPDATE growth_marks SET draft='' WHERE job IS NULL AND candidate IN
                     (SELECT id FROM prospect_candidates WHERE lead=?)""", (i,))


def deny_all(c, i, proof):
    stop_contact(c, i, reason='客户已拒绝联系')
    discard_drafts(c, i)
    c.execute("""UPDATE crm_identities SET permission='已拒绝', updated=?
        WHERE lead=? AND channel!=?""", (now(), i, WX_SERVICE))
    c.execute("UPDATE leads SET permission='已拒绝',proof=? WHERE id=?", (proof, i))


def normalize_phone(value):
    value = re.sub(r'[\s()-]', '', unicodedata.normalize('NFKC', value))
    return re.sub(r'^(?:\+?86|0086)(?=1[3-9][0-9]{9}$)', '', value)


def invalid(c, lead_id):
    if release.LEVEL < 10:
        return False
    return bool(one(c, "SELECT 1 FROM crm_lifecycle WHERE lead=? AND invalid_reason!=''", lead_id))


def lifecycle(c, r, action, proof=''):
    """Formal customers keep their sales stage. Restoring never reinstates grants."""
    i = r['id']
    before = one(c, 'SELECT * FROM crm_lifecycle WHERE lead=?', i) or {}
    customer = int(before.get('customer') or r['stage'] == '已成交')
    reason = before.get('invalid_reason', '')
    if action == 'invalidate':
        if reason:
            fail('已包含无效客户，请刷新筛选后重试', 409)
        reason = clean(proof, 500, True)
        stop_contact(c, i, reason='客户已标记无效')
        discard_drafts(c, i)
        c.execute("""UPDATE crm_identities SET permission='待确认',updated=?
                     WHERE lead=? AND permission='已授权'""", (now(), i))
        refresh_summary(c, i)
        c.execute('DELETE FROM crm_pool WHERE lead=?', (i,))
    elif action == 'restore':
        if not reason:
            fail('仅可恢复无效客户', 409)
        reason = ''
    elif action == 'customer':
        if reason:
            fail('请先恢复无效客户')
        customer = 1
    c.execute("""INSERT INTO crm_lifecycle(lead,customer,invalid_reason) VALUES(?,?,?)
                 ON CONFLICT(lead) DO UPDATE SET customer=excluded.customer,
                 invalid_reason=excluded.invalid_reason""", (i, customer, reason))


def wechat_matches(c, target, exclude):
    return allrows(c, """SELECT lead FROM crm_profiles WHERE json_extract(custom,'$.微信号')=? COLLATE NOCASE
                         AND lead!=? LIMIT 2""",target,exclude)


def address_conflict(c, i, channel, target):
    if channel in PHONE_CHANNELS:
        return (one(c, 'SELECT 1 FROM leads WHERE id!=? AND phone=?', i, target)
                or one(c, """SELECT 1 FROM crm_identities WHERE lead!=? AND target=?
                          AND channel IN ('短信','AI 外呼','人工电话')""", i, target))
    return ((release.LEVEL>=10 and channel in ('微信','企业微信') and wechat_matches(c,target,i))
            or one(c, 'SELECT 1 FROM leads WHERE id!=? AND channel_id=? COLLATE NOCASE', i, target)
            or one(c, """SELECT 1 FROM crm_identities WHERE lead!=? AND channel=?
                      AND target=? COLLATE NOCASE""", i, channel, target))


def set_identity(c, u, r, data):
    """Update a single channel under the same write lock used by delivery.tick."""
    i = r['id']
    channel = choice(data.get('channel'), CONTACT_CHANNELS)
    previous = one(c, 'SELECT * FROM crm_identities WHERE lead=? AND channel=?', i, channel)
    permit = choice(data.get('permission'), ['待确认','已授权','已拒绝'])
    if permit == '已授权' and invalid(c, i):
        fail('客户已标记无效，请先恢复后再登记授权')
    scope = clean(data.get('scope'), 160, permit == '已授权')
    proof = clean(data.get('proof'), 500, permit == '已授权')
    target = clean(data.get('target'), 300, True)
    if previous and previous['verified'] and previous['target']!=target:
        fail('平台核实的身份不可手工覆盖',409)
    if channel in PHONE_CHANNELS:
        target = normalize_phone(target)
        if not re.fullmatch(r'\+?[0-9]{5,18}', target):
            fail('请填写有效的电话号码')
    if address_conflict(c, i, channel, target):
        fail('联系方式已关联其他客户，请核实归属', 409)
    expires = number(data.get('expires'), now()+1, 4102444800) if permit == '已授权' else 0
    blocked = r['permission']=='已拒绝' or (previous and previous['permission']=='已拒绝')
    if blocked and permit != '已拒绝':
        admin(u)
        if permit!='已授权' or proof in (r['proof'], (previous or {}).get('proof')):
            fail('客户已拒绝，请登记新的授权依据')
    if previous and previous['target'] != target and permit == '已授权' and proof == previous['proof']:
        fail('联系方式已变更，请登记新的授权依据')
    if previous and previous['permission']=='已授权' and permit=='已授权' and proof==previous['proof']:
        if expires > previous['expires'] or scope != previous['scope']:
            fail('扩大期限或修改范围需登记新的授权依据')
    stop_contact(c, i, channel)
    c.execute("""INSERT INTO crm_identities(lead,channel,target,permission,scope,proof,expires,updated)
                 VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(lead,channel) DO UPDATE SET
                 target=excluded.target,permission=excluded.permission,scope=excluded.scope,
                 proof=excluded.proof,expires=excluded.expires,updated=excluded.updated""",
              (i, channel, target, permit, scope, proof, expires, now()))
    # A fresh admin grant re-opens this channel only. Refused rows stay blocked.
    if r['permission']=='已拒绝' and permit=='已授权':
        c.execute("UPDATE leads SET permission='待确认',proof='' WHERE id=?", (i,))
    refresh_summary(c, i)
    event(c, i, u['name'], '渠道授权', f'{channel} · {permit}' + (f' · {scope}' if scope else ''))
    log(c, u, f'更新{channel}授权 · {permit}', i)


def refresh_summary(c, i):
    grant = one(c, """SELECT proof FROM crm_identities WHERE lead=? AND permission='已授权'
                       AND expires>? ORDER BY updated DESC,channel LIMIT 1""", i, now())
    c.execute("""UPDATE leads SET permission=?, proof=? WHERE id=? AND permission!='已拒绝'""",
              ('已授权' if grant else '待确认', grant['proof'] if grant else '', i))


def resolve_target(c, r, channel, due=0, account_id=None):
    if invalid(c, r['id']):
        fail('客户已标记无效，不能主动触达')
    if r['permission']=='已拒绝' or one(c, 'SELECT 1 FROM crm_pool WHERE lead=?', r['id']):
        fail('该客户已拒绝联系或正在等待领取')
    grant = one(c, """SELECT * FROM crm_identities WHERE lead=? AND channel=?
          AND permission='已授权' AND expires>?""", r['id'], channel, max(now(), due))
    if not grant or not grant['proof'] or not grant['scope']:
        fail('该渠道缺少有效授权，或排期已超出授权期限')
    if grant.get('bound_account') and grant['bound_account']!=account_id:
        fail('该授权仅适用于原咨询账号，请切换账号')
    return grant['target']



def legacy_consent(c, u, before, data):
    """Allow withdrawal, but never authorize a send using an unscoped flag."""
    i = before['id']
    if data.get('permission') == '已拒绝':
        deny_all(c, i, clean(data.get('proof'), 500) or '客户已拒绝')
        return
    if data.get('permission') == '待确认':
        if before['permission'] == '已拒绝':
            fail('请由管理员登记新的渠道授权依据')
        stop_contact(c, i)
        c.execute("""UPDATE crm_identities SET permission='待确认',updated=?
                     WHERE lead=? AND permission='已授权'""", (now(), i))
    elif data.get('permission') == '已授权':
        if before['permission']=='已拒绝':admin(u)
        fail('请在渠道授权中指定联系方式、范围及有效期')
    if before['permission']!='已拒绝':
        refresh_summary(c, i)


def invalidate_changed(c, before, new):
    for key in ('phone','channel_id'):
        if new[key] != before[key] and before[key]:
            c.execute("""UPDATE crm_identities SET permission='待确认',updated=?
                         WHERE lead=? AND target=? AND permission='已授权'""",
                      (now(), before['id'], before[key]))


def expired(c):
    return one(c, """SELECT 1 FROM crm_identities WHERE permission='已授权'
                      AND expires<=? LIMIT 1""", now())


def retire_expired(c):
    rows = allrows(c, """SELECT lead,channel FROM crm_identities
                       WHERE permission='已授权' AND expires<=? LIMIT 500""", now())
    for row in rows:
        i, channel = row['lead'], row['channel']
        c.execute("""UPDATE crm_identities SET permission='已过期',updated=?
                     WHERE lead=? AND channel=?""", (now(), i, channel))
        stop_contact(c, i, channel, '渠道授权已过期')
        refresh_summary(c, i)
        c.execute('UPDATE leads SET version=version+1 WHERE id=?', (i,))
        event(c, i, '系统', '授权到期', channel+' · 等待任务已取消')
        log(c, '系统', channel+'授权到期', i)


def profile(c, i, data, stage):
    """Fields are optional on partial update. Store money in fen, not floats."""
    prior = one(c, 'SELECT * FROM crm_profiles WHERE lead=?', i) or {}
    group = clean(data.get('group_name', prior.get('group_name')), 40)
    tags = data.get('tags', json.loads(prior.get('tags', '[]')))
    if not isinstance(tags, list) or len(tags) > 20:
        fail('每位客户最多 20 个标签')
    tags = list(dict.fromkeys(clean(t, 30, True) for t in tags))
    custom = data.get('custom', json.loads(prior.get('custom', '{}')))
    if not isinstance(custom, dict) or len(custom)>20:
        fail('最多登记 20 个自定义字段')
    normalized = {}
    for key, value in custom.items():
        key = clean(key, 40, True)
        if key in normalized or key in ('__proto__','prototype','constructor'):
            fail('自定义字段名重复或不可用')
        normalized[key] = clean(value, 500, True)
    cents = data.get('deal_cents', prior.get('deal_cents'))
    when = data.get('won_at', prior.get('won_at'))
    if stage == '已成交':
        if cents is not None and (type(cents) is not int or not 0<=cents<=999999999999):
            fail('请检查成交金额，最多保留两位小数')
        when = number(when or now(), 1, now())
    else:
        cents = when = None
    if not any([group,tags,custom,when,prior]):
        return
    c.execute("""INSERT INTO crm_profiles(lead,group_name,tags,custom,deal_cents,won_at)
                 VALUES(?,?,?,?,?,?) ON CONFLICT(lead) DO UPDATE SET group_name=excluded.group_name,
                 tags=excluded.tags,custom=excluded.custom,deal_cents=excluded.deal_cents,
                 won_at=excluded.won_at""", (i, group, json.dumps(tags, ensure_ascii=False),
                 json.dumps(normalized,ensure_ascii=False), cents, when))


def enrich(c, rows):
    """Batched reads per page. Never return contacts from other owners."""
    if not rows:
        return
    by_id = {r['id']: r for r in rows}
    marks = ','.join('?' for _ in rows)
    for r in rows:
        r.update(group_name='',tags=[],custom={},deal_cents=None,won_at=None,
                 identities=[],in_pool=False,overdue=0,sources=[r['source']],invalid_reason='',
                 lifecycle='customer' if r['stage']=='已成交' else 'lead')
    if release.LEVEL >= 10:
        for p in allrows(c, f'SELECT * FROM crm_lifecycle WHERE lead IN ({marks})', *by_id):
            r = by_id[p['lead']]
            r['invalid_reason'] = p['invalid_reason']
            if p['invalid_reason']:
                r['lifecycle'] = 'invalid'
            elif p['customer']:
                r['lifecycle'] = 'customer'
        for p in allrows(c, f'SELECT * FROM crm_sources WHERE lead IN ({marks}) ORDER BY created,source', *by_id):
            r = by_id[p['lead']]
            if p['source'] != r['source']:
                r['sources'].append(p['source'])
    for p in allrows(c, f'SELECT * FROM crm_profiles WHERE lead IN ({marks})', *by_id):
        p['tags'] = json.loads(p['tags'])
        p['custom'] = json.loads(p['custom'])
        by_id[p.pop('lead')].update(p)
    for p in allrows(c, f'SELECT lead FROM crm_pool WHERE lead IN ({marks})', *by_id):
        by_id[p['lead']]['in_pool'] = True
    for p in allrows(c, f"""SELECT lead,COUNT(*) n FROM tasks WHERE lead IN ({marks})
                               AND done=0 AND due<? GROUP BY lead""", *by_id, now()):
        by_id[p['lead']]['overdue'] = p['n']
    for ident in allrows(c, f'SELECT * FROM crm_identities WHERE lead IN ({marks}) ORDER BY channel', *by_id):
        if ident['permission']=='已授权' and ident['expires']<=now():
            ident['permission']='已过期'
        by_id[ident.pop('lead')]['identities'].append(ident)
    for r in rows:
        if r['permission']!='已拒绝':
            r['permission']='已授权' if any(x['permission']=='已授权' for x in r['identities']) else '待确认'


def transfer(c, i, user_id):
    stop_contact(c, i)
    c.execute('UPDATE leads SET owner=?,version=version+1 WHERE id=?', (user_id,i))
    c.execute('UPDATE tasks SET owner=? WHERE lead=? AND done=0', (user_id,i))


def offer(c, i, u):
    admin(u)
    if invalid(c, i):
        fail('无效客户不能转入公海')
    if one(c, 'SELECT 1 FROM crm_pool WHERE lead=?', i):
        fail('该客户已在公海',409)
    if one(c, "SELECT 1 FROM jobs WHERE lead=? AND status='sending'", i):
        fail('仍有执行中的触达任务，请稍后再试')
    transfer(c, i, u['id'])
    c.execute('INSERT INTO crm_pool(lead,offered) VALUES(?,?)',(i, now()))
    event(c,i,u['name'],'转入公海','待销售领取')
    log(c,u,'转入公海',i)


def claim(c, u):
    # Caller holds BEGIN IMMEDIATE. Before a successful claim, the only
    # publicly visible value is the number of available records.
    row = one(c, 'SELECT lead FROM crm_pool ORDER BY offered,lead LIMIT 1')
    if not row:
        fail('暂无可领取的客户',409)
    i = row['lead']
    c.execute('DELETE FROM crm_pool WHERE lead=?', (i,))
    transfer(c, i, u['id'])
    if not one(c, "SELECT id FROM tasks WHERE lead=? AND done=0", i):
        first_task(c, i, u['id'])
    event(c, i, u['name'], '领取客户', '已从公海领取')
    log(c,u,'领取客户',i)
    return i
