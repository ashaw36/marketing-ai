"""Admin-initiated WeCom customer contact sync. Read only, never messages a contact."""
import os
import re
import threading
import time
from fastapi import APIRouter, Depends
import acquisition
import crm_plus
from security import current, throttle
from store import admin, allrows, clean, db, event, fail, log, now, one, setting, setting_set

router = APIRouter(prefix='/api/contacts')
BASE = 'https://qyapi.weixin.qq.com/cgi-bin/'
_token_lock = threading.Lock()
_cache = {}
_ID = re.compile(r'[A-Za-z0-9_.@+=:-]{1,160}\Z')


def migrate(c):
    c.execute("""CREATE TABLE IF NOT EXISTS verified_contacts(
        corp TEXT NOT NULL, external_id TEXT NOT NULL,
        lead INTEGER NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
        staff TEXT NOT NULL, updated INTEGER NOT NULL,
        PRIMARY KEY(corp,external_id), UNIQUE(lead,corp))""")


def verified_lead(c, corp_id, external_userid):
    row = one(c, 'SELECT lead FROM verified_contacts WHERE corp=? AND external_id=?',
              corp_id, external_userid)
    if row and crm_plus.find_identity(c, '企业微信', external_userid) == row['lead']:
        return row['lead']


def config():
    return tuple(os.getenv(k, '').strip() for k in ('WECOM_CORP_ID', 'WECOM_CONTACT_SECRET'))


def fetch(path, **params):
    # Transport avoids logging URLs containing the enterprise secret or token.
    method = params.pop('_method','GET')
    body = params.pop('_body',None)
    return acquisition._query(method, BASE + path, '企微客户联系', params=params, **({'json':body} if body else {}))


def token(corp, secret, stale=None):
    with _token_lock:
        if _cache.get('config') == (corp, secret) and _cache['expiry'] > time.monotonic() and _cache['token'] != stale:
            return _cache['token']
        data = fetch('gettoken', corpid=corp, corpsecret=secret)
        key = data.get('access_token')
        if data.get('errcode', 0) != 0 or not isinstance(key, str) or not key:
            fail('客户联系授权失败，请核对企业 ID、客户联系凭据与可信 IP。', 503)
        ttl = data.get('expires_in', 0)
        _cache.update(config=(corp, secret), expiry=time.monotonic() + max(0, ttl-180 if type(ttl) is int else 0), token=key)
        return key


def request(path, **params):
    corp, secret = config()
    if not corp or not secret:
        fail('请为客户联系单独配置企业 ID 和客户联系授权。', 503)
    key = token(corp, secret)
    result = fetch('externalcontact/' + path, access_token=key, **params)
    if result.get('errcode') in (42001, 40014):
        result = fetch('externalcontact/' + path, access_token=token(corp, secret, key), **params)
    code = result.get('errcode')
    if code != 0:
        if code == 45009:
            fail('企业微信访问过于频繁，请稍后重试。', 429)
        fail('读取客户联系失败，请检查应用可见范围和接口权限。' + (f'错误码 {code}' if type(code) is int else ''), 502)
    return result


@router.get('')
def info(u=Depends(current)):
    admin(u)
    with db() as c:
        rows = allrows(c, """SELECT l.id,l.name,l.company,v.updated,v.staff FROM verified_contacts v
                      JOIN leads l ON l.id=v.lead WHERE v.corp=? ORDER BY v.updated DESC LIMIT 20""", config()[0])
    return {'enabled': all(config()), 'recent': rows}


@router.post('/sync')
def sync(b:dict, u=Depends(current)):
    admin(u)
    throttle(('contact-sync',u['id']), 10, 60)
    staff = clean(b.get('staff'), 160, True)
    if not _ID.fullmatch(staff):
        fail('请填写企业微信成员的 UserID。')
    cursor = clean(b.get('cursor'), 2048)
    corp = config()[0]
    with db() as c:
        if setting(c,'wecom_kf_corp',corp)!=corp:
            fail('当前数据目录已绑定其他企业。',409)
    data = request('batch/get_by_user', _method='POST', _body={'userid_list':[staff], 'cursor':cursor, 'limit':50})
    items = data.get('external_contact_list')
    if not isinstance(items,list) or len(items)>50:
        fail('客户联系返回的数据格式异常。', 502)
    next_cursor = clean(data.get('next_cursor'),2048)
    added = linked = skipped = 0
    from wecom import verified_lead as kf_lead
    with db(True) as c:
        if not one(c, "SELECT id FROM users WHERE id=? AND active=1 AND role='admin'", u['id']):
            fail('账号已停用。',403)
        if setting(c,'wecom_kf_corp',corp)!=corp:
            fail('当前数据目录已绑定其他企业。',409)
        setting_set(c,'wecom_kf_corp',corp)
        for record in items:
            item = record.get('external_contact') if isinstance(record,dict) else None
            if not isinstance(item,dict):
                fail('企业微信返回信息不完整，本页未导入。',502)
            external = clean(item.get('external_userid'),160,True)
            if not _ID.fullmatch(external):
                fail('企业微信客户标识格式不正确。',502)
            if verified_lead(c,corp,external):
                skipped += 1
                continue
            target = kf_lead(c,corp,external)
            if one(c, "SELECT 1 FROM crm_identities WHERE channel='企业微信' AND (target=? OR lead=?)", external,target):
                # Never associate a manually entered identifier to an official identity.
                skipped += 1
                continue
            if target:
                linked += 1
            else:
                owner = crm_plus.next_owner(c,u['id'])
                target = c.execute("""INSERT INTO leads(name,company,phone,city,source,note,channel_id,
                    stage,owner,score,reason,created,updated) VALUES(?,?,'','','企业微信客户联系','','','待联系',?,0,'待分析',?,?)""",
                    (clean(item.get('name'),300) or '企微客户',clean(item.get('corp_name'),300),owner,now(),now())).lastrowid
                crm_plus.first_task(c,target,owner)
                added += 1
            crm_plus.bind_identity(c,target,'企业微信',external)
            c.execute('INSERT INTO verified_contacts VALUES(?,?,?,?,?)',(corp,external,target,staff,now()))
            event(c,target,u['name'],'企微同步','来自企业微信客户联系，未授予营销权限。')
        log(c,u,'同步企微客户联系',f'新增 {added} · 关联 {linked} · 跳过 {skipped}')
    return dict(added=added,linked=linked,skipped=skipped,cursor=next_cursor)
