"""Douyin user-authorized posting. Tokens live only in the operator environment."""
import os
import re

import httpx
from fastapi import APIRouter, Depends
from security import current
from store import admin, allrows, clean, db, fail, get, log, now, number, one

router=APIRouter(prefix='/api/publishing')
HOST='https://open.douyin.com'


def migrate(c):
    c.execute("""CREATE TABLE IF NOT EXISTS publish_bindings(
        account INTEGER PRIMARY KEY REFERENCES accounts(id), slot TEXT NOT NULL,
        expires INTEGER NOT NULL, updated INTEGER NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS publish_results(
        job INTEGER PRIMARY KEY REFERENCES jobs(id), media TEXT, item TEXT,
        detail TEXT NOT NULL, updated INTEGER NOT NULL)""")


def token(binding):
    if binding and binding['expires']>now() and re.fullmatch('[A-Z][A-Z0-9_]{0,30}',binding['slot']):
        return os.getenv('DOUYIN_TOKEN_'+binding['slot'],'').strip()
    return ''


def binding(c,account):
    return one(c,'SELECT * FROM publish_bindings WHERE account=?',account)


@router.get('')
def overview(u=Depends(current)):
    with db() as c:
        accounts=allrows(c,"""SELECT a.id,a.name,b.slot,b.expires FROM accounts a
            LEFT JOIN publish_bindings b ON b.account=a.id WHERE a.channel='抖音' ORDER BY a.id""")
        for row in accounts:
            row['ready']=bool(row['slot'] and token(row))
            if u['role']!='admin':row['slot']='已绑定' if row['slot'] else ''
        results=allrows(c,"""SELECT r.*,j.title,j.status,a.name FROM publish_results r
            JOIN jobs j ON r.job=j.id JOIN accounts a ON a.id=j.account
            WHERE j.creator=? OR ? ORDER BY updated DESC LIMIT 200""",u['id'],u['role']=='admin')
        return dict(accounts=accounts,results=results)


@router.post('')
def bind(b:dict,u=Depends(current)):
    admin(u)
    account=number(b.get('account'))
    slot=clean(b.get('slot'),31).upper()
    expires=number(b.get('expires'),now()+1,4102444800) if slot else 0
    if slot and not re.fullmatch('[A-Z][A-Z0-9_]{0,30}',slot):fail('别名需以英文字母开头，仅支持大写字母、数字和下划线')
    with db(True) as c:
        if get(c,'accounts',account)['channel']!='抖音':fail('仅支持抖音账号')
        if one(c,"SELECT 1 FROM jobs WHERE account=? AND status IN ('sending','queued')",account):
            fail('请先撤回排期或等待当前提交结束，再更改路由',409)
        if slot:
            c.execute('INSERT OR REPLACE INTO publish_bindings VALUES(?,?,?,?)',(account,slot,expires,now()))
        else:
            c.execute('DELETE FROM publish_bindings WHERE account=?',(account,))
        log(c,u,'更新抖音授权绑定' if slot else '解除抖音直连',account)
    return {'ok':True}


def verify_job(c,j):
    if binding(c,j['account']):
        if j['kind']!='publish' or not j['video_id']:fail('抖音直连需要选择已完成的成片')
        if len(j['body'])>2200:fail('请将抖音作品正文缩短至 2200 字以内')
        if binding(c,j['account'])['expires']<=max(now(),j['due']):fail('授权无法覆盖发布时间，请先续期')


def _record(j,media,item,detail):
    with db(True) as c:
        c.execute('INSERT OR REPLACE INTO publish_results VALUES(?,?,?,?,?)',
                  (j['id'],media,item,detail,now()))


def _response(response,key):
    if 400<=response.status_code<500 and response.status_code!=408:
        return None, f'平台拒绝请求（HTTP {response.status_code}）'
    response.raise_for_status()
    body=response.json()
    data=body.get('data') or {}
    err=data.get('error_code',body.get('err_no'))
    if err not in (0,'0',None):
        return None, '开放平台错误码 '+str(err)[:32]+'，请检查权限、额度及素材规格'
    value=data.get(key)
    if not isinstance(value,str) or not 1<=len(value)<=1024:raise ValueError('平台响应不完整')
    return value,''


def dispatch(j,a,payload):
    from studio import video_path
    with db() as c:
        link=binding(c,a['id'])
    if not link:return None
    access=token(link)
    if not access:return 'failed','直连授权无效，未上传成片'
    media=item=None
    stage='上传'
    try:
        with httpx.Client(base_url=HOST,headers={'access-token':access},
                          params={'open_id':a['remote_id']},timeout=90,trust_env=False) as client:
            with video_path(j['video_id']).open('rb') as f:
                media,error=_response(client.post('/video/upload/',files={'video':('video.mp4',f,'video/mp4')}),'video_id')
            if error:
                _record(j,None,None,error)
                return 'failed',error
            _record(j,media,None,'已上传，正在提交作品')
            stage='创建'
            item,error=_response(client.post('/video/create/',json={'video_id':media,'text':j['body']}),'item_id')
            if error:
                _record(j,media,None,error)
                return 'failed',error
        detail='平台返回作品 ID，待核对审核和公开状态'
        _record(j,media,item,detail)
        return 'accepted',detail+' · '+item[:150]
    except (httpx.HTTPError,ValueError,OSError,AttributeError,TypeError):
        detail=stage+'结果不明，请到创作者后台核对，系统不会自动重发'
        _record(j,media,item,detail)
        return 'uncertain',detail


@router.post('/check')
def check(b:dict,u=Depends(current)):
    admin(u)
    job=number(b.get('job'))
    outcome=b.get('published')
    if type(outcome)!=bool:fail('请选择核验结果')
    evidence=clean(b.get('evidence'),400,True)
    with db(True) as c:
        r=one(c,'SELECT * FROM publish_results WHERE job=?',job)
        if not r or not r['item'] or get(c,'jobs',job)['status']!='accepted':
            fail('只能核验平台已返回作品编号的待确认记录',409)
        detail='人工核验 · '+evidence
        c.execute('UPDATE jobs SET status=?,result=? WHERE id=?',('completed' if outcome else 'failed',detail,job))
        c.execute('UPDATE publish_results SET detail=?,updated=? WHERE job=?',(detail,now(),job))
        log(c,u,'核验抖音作品',job)
    return {'ok':True}
