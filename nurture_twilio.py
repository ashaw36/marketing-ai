"""Reviewed contacts via Twilio's REST API and signed status/TwiML callbacks."""
import os
import re
import secrets
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET

import httpx
from fastapi import APIRouter, Request, Response
from twilio.request_validator import RequestValidator

import crm
from crm_plus import normalize_phone
from store import clean, db, event, fail, log, now, one

router = APIRouter()
PHONE = re.compile(r'\+[1-9][0-9]{7,14}')
CHANNELS = ('短信', 'AI 外呼')


def migrate(c):
    c.execute("""CREATE TABLE IF NOT EXISTS nurture_routes(
        job INTEGER PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
        path TEXT NOT NULL UNIQUE, sid TEXT UNIQUE, created INTEGER NOT NULL)""")


def _env(key):
    return os.getenv('TWILIO_'+key, '').strip()


def prepared(channel=None, account=None):
    if isinstance(account, dict):
        account = account.get('remote_id')
    if _env('ENABLED') != '1' or channel not in (*CHANNELS, None) or account not in ('twilio:main', None):
        return False
    try:
        base = urlsplit(_env('CALLBACK_BASE'))
        return bool(base.scheme == 'https' and base.hostname and not base.username and
                    not base.query and not base.fragment and
                    re.fullmatch(r'AC[a-fA-F0-9]{32}', _env('ACCOUNT_SID')) and len(_env('AUTH_TOKEN')) >= 24 and
                    PHONE.fullmatch(_env('FROM')) and (not _env('TRANSFER_TO') or PHONE.fullmatch(_env('TRANSFER_TO'))))
    except ValueError:
        return False


def destination(value):
    """CRM stores mainland mobiles without +86. Never guess other local prefixes."""
    target = normalize_phone(value or '')
    if re.fullmatch(r'1[3-9][0-9]{9}', target):
        return '+86'+target
    if PHONE.fullmatch(target) and not re.match(r'\+86(?:86)?1[3-9]', target):
        return target
    return ''


def validate(j, a):
    target = destination(j['sent_to'])
    if not target or _env('FROM') == target:
        fail('请填写 11 位中国大陆手机号或带 + 和国家码的国际号码，且不能是主叫号码')
    if j.get('video_id') or len(j['body'].encode('utf-16-le')) > (1000 if a['channel']=='AI 外呼' else 3200):
        fail('Twilio 仅支持纯文本，外呼最多 500 字，短信最多 1600 字')
    return target


def _url(kind, path):
    return _env('CALLBACK_BASE').rstrip('/')+'/api/nurture/twilio?kind='+kind+'&path='+path


def _say(parent, text):
    ET.SubElement(parent, 'Say', language='zh-CN', voice='alice').text=text


def _xml(root):
    return ET.tostring(root, encoding='unicode')


def _twiml(text, path):
    response = ET.Element('Response')
    gather = ET.SubElement(response, 'Gather', input='speech dtmf', numDigits='1', language='zh-CN',
                           speechTimeout='auto', action=_url('gather', path), method='POST')
    _say(gather, '您好，这是一通智能语音回访，您的回复会转成文字用于服务跟进。'+text+
         '。需要人工请按一，退订请按九，也可以直接说出您的需求。')
    _say(response, '感谢您的时间，再见。')
    return _xml(response)


def dispatch(j, a, payload):
    if a['remote_id'] != 'twilio:main' or a['channel'] not in CHANNELS:
        return None
    if not prepared(a['channel'], a):
        return 'failed','Twilio 服务未配置'
    target = validate(j,a)
    path = secrets.token_hex(16)
    sms = a['channel']=='短信'
    data = {'From': _env('FROM'), 'To': target, 'StatusCallback': _url('status', path)}
    if sms:
        data.update(Body=j['body'])
    else:
        data.update(Twiml=_twiml(j['body'], path), Timeout=30)
    with db(True) as c:
        if not c.execute("INSERT OR IGNORE INTO nurture_routes(job,path,created) VALUES(?,?,?)",
                         (j['id'],path,now())).rowcount:
            return 'uncertain','Twilio 已有提交记录，请人工核验'
    sid = _env('ACCOUNT_SID')
    url = 'https://api.twilio.com/2010-04-01/Accounts/'+sid+('/Messages.json' if sms else '/Calls.json')
    try:
        with httpx.Client(timeout=20, trust_env=False, follow_redirects=False) as client:
            res = client.post(url, data=data, auth=(sid,_env('AUTH_TOKEN')))
        if res.status_code in (200,201,202):
            receipt = res.json().get('sid','')
            if isinstance(receipt,str) and _valid_sid(sms,receipt):
                with db(True) as c:
                    if c.execute("""UPDATE nurture_routes SET sid=? WHERE job=? AND (sid IS NULL OR sid=?)""",
                                 (receipt,j['id'],receipt)).rowcount:
                        return 'accepted','Twilio 已受理，等待最终回执'
        if 400<=res.status_code<500 and res.status_code!=408:
            return 'failed',f'Twilio 拒绝请求（HTTP {res.status_code}）'
    except (httpx.HTTPError,ValueError,OSError,AttributeError):
        pass
    return 'uncertain','Twilio 受理状态未知，请人工核对，系统不会重发'


def _valid_sid(sms, sid):
    return re.fullmatch(('(?:SM|MM)' if sms else 'CA')+r'[a-fA-F0-9]{32}',sid)


def _first(c, key):
    return c.execute("INSERT OR IGNORE INTO receipts VALUES(?,?)",('twilio:'+key, now())).rowcount


def _inbound(c, form):
    sid = form.get('MessageSid','')
    if not _valid_sid(True,sid) or form.get('To')!=_env('FROM') or not PHONE.fullmatch(form.get('From','')):
        fail('短信回执无效',403)
    # Match both the authorized address and the actual destination, including
    # old +86 rows. A reply with multiple owners must not land on the last sender.
    c.create_function('twilio_target', 1, destination, deterministic=True)
    matches = c.execute("""SELECT DISTINCT ci.lead FROM crm_identities ci JOIN jobs j ON j.lead=ci.lead
              JOIN nurture_routes r ON r.job=j.id JOIN accounts a ON a.id=j.account AND a.channel=ci.channel
              WHERE ci.channel='短信' AND twilio_target(ci.target)=? AND twilio_target(j.sent_to)=?
              AND a.remote_id='twilio:main' AND r.sid IS NOT NULL LIMIT 2""",(form['From'],form['From'])).fetchall()
    if not matches:
        fail('无匹配客户',404)
    if len(matches)!=1:
        fail('号码对应多个客户，请人工核对',409)
    match = matches[0]
    if _first(c,'reply:'+sid):
        body = clean(form.get('Body'),16000,True)
        if form.get('OptOutType')=='STOP' or body.upper() in ('STOP','STOPALL','UNSUBSCRIBE','CANCEL','END','QUIT','REVOKE','OPTOUT'):
            body = '退订'
        crm.incoming(c,match['lead'],'Twilio','短信回复',body)
        log(c,'Twilio','客户短信',match['lead'])


def _gather(c, form, job, sid, root):
    import nurture
    if job['created_at'] < now()-3600 or not _first(c,'gather:'+sid):
        return
    digits=form.get('Digits')
    speech = clean(form.get('SpeechResult'),16000)
    body = {'9':'退订','1':'转人工'}.get(digits, speech or '未识别有效回复')
    handoff = bool(re.search('人工|客服|回电|打给我',body))
    saved = nurture.capture(c, job['lead'], 'Twilio', 'AI 外呼', body, handoff, 'twilio:'+sid)
    if saved['refused']:
        _say(root,'已停止后续营销联系，再见。')
    elif saved['task'] and _env('TRANSFER_TO'):
        _say(root,'正在为您转接人工服务。')
        ET.SubElement(root,'Dial',timeout='20',callerId=_env('FROM')).text=_env('TRANSFER_TO')
    else:
        _say(root,'已记录您的需求，感谢您的时间。')


def _status(c, form, job, sms):
    state = form.get('MessageStatus' if sms else 'CallStatus')
    if state in ('failed','undelivered','busy','canceled','no-answer'):
        status, msg = 'failed','Twilio 未送达 · '+state
    elif state==('delivered' if sms else 'completed'):
        status, msg = 'delivered',('短信已送达' if sms else '通话已接通并结束，可能为语音信箱')
    else:
        return
    if c.execute("""UPDATE jobs SET status=?,result=? WHERE id=? AND status IN ('sending','accepted','uncertain')""",
                 (status,msg,job['id'])).rowcount:
        event(c,job['lead'],job['channel'],msg,job['body'])
        log(c,'Twilio','渠道回执 '+status,job['id'])


@router.post('/twilio')
async def callback(request: Request, kind: str='sms', path: str=''):
    if not prepared() or request.headers.get('content-type','').split(';')[0].strip()!='application/x-www-form-urlencoded':
        fail('回调未启用或格式无效',403)
    if len(await request.body())>65536:
        fail('回调过长',413)
    params = await request.form()
    form = dict(params)
    if len(params.multi_items())!=len(form) or kind not in ('sms','gather','status'):
        fail('回调格式无效')
    url = _env('CALLBACK_BASE').rstrip('/')+'/api/nurture/twilio'
    if kind != 'sms':
        if not re.fullmatch('[a-f0-9]{32}',path):
            fail('回调路径无效')
        url = _url(kind,path)
    if request.url.query!=urlsplit(url).query or form.get('AccountSid')!=_env('ACCOUNT_SID') or not RequestValidator(
            _env('AUTH_TOKEN')).validate(url,form,request.headers.get('X-Twilio-Signature','')):
        fail('回调校验失败',403)
    response = ET.Element('Response')
    with db(True) as c:
        if kind=='sms':
            _inbound(c,form)
        else:
            j = one(c,"""SELECT j.*,a.channel,r.sid,r.created created_at FROM nurture_routes r
                 JOIN jobs j ON j.id=r.job JOIN accounts a ON a.id=j.account
                 WHERE r.path=? AND j.tries>0 AND a.remote_id='twilio:main'""",path)
            if not j or not PHONE.fullmatch(form.get('To','')) or form['To']!=destination(j['sent_to']) or form.get('From')!=_env('FROM'):
                fail('外呼或短信号码不匹配',403)
            sms = j['channel']=='短信'
            sid = form.get('MessageSid' if sms else 'CallSid','')
            if not _valid_sid(sms,sid) or (j['sid'] and j['sid']!=sid) or (kind=='gather' and sms):
                fail('回执任务不匹配',403)
            if not j['sid']:
                c.execute("UPDATE nurture_routes SET sid=? WHERE job=?",(sid,j['id']))
            if kind=='gather':
                _gather(c,form,j,sid,response)
            else:
                _status(c,form,j,sms)
    return Response(_xml(response),media_type='application/xml')
