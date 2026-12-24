"""Single-organization WeCom customer service. Official callback and /cgi-bin/kf APIs."""
import base64
import hashlib
import hmac
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass
from xml.etree.ElementTree import ParseError

import acquisition
from Crypto.Cipher import AES
from Crypto.Util.Padding import unpad
from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse

from security import current, throttle
from store import (admin, allrows, clean, db, event, fail, get, lead, log,
                   now, number, one, setting, setting_set, task)

router = APIRouter(prefix="/api/wecom")
CHANNEL = "微信客服"
WINDOW = 48 * 3600
API = "https://qyapi.weixin.qq.com/cgi-bin/"
_FIELDS = ("WECOM_CORP_ID", "WECOM_KF_SECRET", "WECOM_KF_TOKEN", "WECOM_KF_AES_KEY")
# No credentials on disk. The notification token is optional and expires in ten minutes.
_notices = {}
_cache = {}
_token_lock = threading.Lock()


def migrate(c):
    for stmt in (
        """CREATE TABLE IF NOT EXISTS kf_accounts(
            id INTEGER PRIMARY KEY, account TEXT UNIQUE NOT NULL, name TEXT NOT NULL DEFAULT '',
            cursor TEXT NOT NULL DEFAULT '', requested INTEGER NOT NULL DEFAULT 0,
            handled INTEGER NOT NULL DEFAULT 0, due INTEGER NOT NULL DEFAULT 0,
            attempts INTEGER NOT NULL DEFAULT 0, synced INTEGER NOT NULL DEFAULT 0,
            error TEXT NOT NULL DEFAULT '')""",
        """CREATE TABLE IF NOT EXISTS kf_threads(
            id INTEGER PRIMARY KEY AUTOINCREMENT, account TEXT NOT NULL REFERENCES kf_accounts(account),
            external TEXT NOT NULL, lead INTEGER NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
            unread INTEGER NOT NULL DEFAULT 0, updated INTEGER NOT NULL DEFAULT 0,
            last_in INTEGER NOT NULL DEFAULT 0, replies INTEGER NOT NULL DEFAULT 0,
            UNIQUE(account,external))""",
        """CREATE TABLE IF NOT EXISTS kf_messages(
            id INTEGER PRIMARY KEY AUTOINCREMENT, thread INTEGER NOT NULL REFERENCES kf_threads(id) ON DELETE CASCADE,
            msgid TEXT NOT NULL, role TEXT NOT NULL, author TEXT NOT NULL,
            body TEXT NOT NULL, created INTEGER NOT NULL, status TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT '', UNIQUE(thread,msgid))""",
        "CREATE INDEX IF NOT EXISTS kf_by_thread ON kf_messages(thread,id)",
        "CREATE INDEX IF NOT EXISTS kf_lead ON kf_threads(lead)",
        "CREATE TABLE IF NOT EXISTS kf_seen(key TEXT PRIMARY KEY, created INTEGER NOT NULL)",
        "CREATE INDEX IF NOT EXISTS kf_expiry ON kf_seen(created)",
    ):
        c.execute(stmt)
    c.execute("UPDATE kf_messages SET status='uncertain',detail='服务中断，需在平台核实' WHERE status='sending'")


@dataclass(frozen=True, repr=False)
class Config:
    corp: str
    secret: str
    token: str
    key: bytes


def config():
    if os.getenv("WECOM_KF_ENABLED") != "1":
        return None
    corp, secret, token, key = [os.getenv(k, "").strip() for k in _FIELDS]
    if not all([corp, secret, token]) or len(key) != 43:
        return None
    try:
        aes = base64.b64decode(key+"=", validate=True)
    except ValueError:
        return None
    if len(aes) == 32:
        return Config(corp, secret, token, aes)


def _ready():
    cfg = config()
    if not cfg:
        fail("请先由管理员配置并启用微信客服。", 503)
    return cfg


def _pin(c, cfg, bind=False):
    """Avoid mixing contacts if an installation's app credentials are replaced."""
    corp = setting(c, "wecom_kf_corp")
    if corp and corp != cfg.corp:
        fail("企业 ID 与当前数据目录不匹配，请使用原企业的配置。", 409)
    if not corp and bind:
        setting_set(c, "wecom_kf_corp", cfg.corp)


def _xml(raw):
    try:
        return ElementTree.fromstring(raw, forbid_dtd=True)
    except (ParseError, DefusedXmlException, ValueError, LookupError):
        fail("微信客服回调格式无效", 400)


def _decrypt(cfg, query, encrypted):
    # WeCom's mandated envelope. Verify the signature before library decryption.
    ts, nonce, sig = [query.get(k, "") for k in ("timestamp", "nonce", "msg_signature")]
    try:
        if not encrypted or not nonce or not re.fullmatch(r"\d{10}", ts) or abs(now()-int(ts)) > 300:
            raise ValueError
        signed = "".join(sorted([cfg.token, ts, nonce, encrypted])).encode()
        expected = hashlib.sha1(signed).hexdigest()
        if not hmac.compare_digest(expected.encode(), sig.encode()):
            raise ValueError
        aes = AES.new(cfg.key, AES.MODE_CBC, iv=cfg.key[:16])
        data = unpad(aes.decrypt(base64.b64decode(encrypted, validate=True)), 32)
        size = int.from_bytes(data[16:20], "big")
        if size < 1 or data[20+size:] != cfg.corp.encode():
            raise ValueError
        return data[20:20+size].decode()
    except ValueError:
        fail("微信客服回调校验失败", 403)


@router.get("/callback", response_class=PlainTextResponse)
def verify(request: Request):
    cfg = _ready()
    params = request.query_params
    with db() as c:
        _pin(c, cfg)
    return _decrypt(cfg, params, params.get("echostr", ""))


def _first(c, key):
    return c.execute("INSERT OR IGNORE INTO kf_seen VALUES(?,?)",
                     (hashlib.sha256(key.encode()).hexdigest(), now())).rowcount == 1


def _valid_id(value):
    return isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", value)


@router.post("/callback", response_class=PlainTextResponse)
async def callback(request: Request):
    cfg = _ready()
    raw = await request.body()
    if len(raw) > 65536:
        fail("回调数据过大", 413)
    encrypted = _xml(raw).findtext("Encrypt")
    data = _xml(_decrypt(cfg, request.query_params, encrypted))
    if data.findtext("ToUserName") != cfg.corp:
        fail("微信客服回调校验失败", 403)
    if data.findtext("MsgType") != "event" or data.findtext("Event") != "kf_msg_or_event":
        return "success"
    account, ticket = data.findtext("OpenKfId"), data.findtext("Token")
    if not _valid_id(account):
        fail("微信客服账号标识无效")
    with db(True) as c:
        _pin(c, cfg, True)
        c.execute("DELETE FROM kf_seen WHERE created<?", (now()-4*86400,))
        if _first(c, "notice:"+encrypted):
            c.execute("INSERT OR IGNORE INTO kf_accounts(account) VALUES(?)", (account,))
            c.execute("UPDATE kf_accounts SET requested=requested+1 WHERE account=?", (account,))
            if ticket and len(ticket.encode()) <= 128:
                _notices[(cfg.corp, account)] = (now()+540, ticket)
    return "success"


class ServiceError(Exception):
    def __init__(self, message, *, uncertain=False):
        super().__init__(message)
        self.uncertain = uncertain


def _request(path, params, payload=None):
    """Return provider data only after bounded decoding. Never surface secret-bearing URLs."""
    try:
        result = acquisition._query("POST" if payload is not None else "GET", API+path,
                                    "微信客服", params=params,
                                    **({"json":payload} if payload is not None else {}))
        if type(result.get("errcode")) is not int:
            raise ValueError
        return result
    except (RuntimeError, ValueError):
        raise ServiceError("平台请求异常，未获取有效结果。请核对网络和微信客服后台。", uncertain=True) from None


def _check(data):
    code = data["errcode"]
    if code:
        hints = {
            40001: "请检查应用 Secret", 40013: "请检查企业 ID",
            40014: "访问凭证失效", 42001: "访问凭证已过期", 45009: "调用额度已用完",
            48002: "请检查应用权限", 60020: "请检查企业微信可信 IP",
        }
        raise ServiceError(f"企业微信错误 {code}，"+hints.get(code, "请核对应用权限、客服账号和会话状态"))
    return data


def _call(cfg, path, payload):
    key = (cfg.corp, cfg.secret)
    for attempt in (1, 2):
        with _token_lock:
            expiry, token = _cache.get(key, (0, None))
            if expiry <= time.monotonic():
                data = _check(_request("gettoken", {"corpid":cfg.corp, "corpsecret":cfg.secret}))
                token = data.get("access_token")
                ttl = data.get("expires_in")
                if not token or not isinstance(token, str) or type(ttl) is not int or ttl < 1:
                    raise ServiceError("无法取得企业微信访问凭证。")
                _cache[key] = (time.monotonic()+max(0, ttl-120), token)
        data = _request("kf/"+path, {"access_token":token}, payload)
        # Only an explicit invalid-token response can safely be retried on a write.
        if data["errcode"] not in (40014, 42001) or attempt == 2:
            return _check(data)
        with _token_lock:
            if _cache.get(key, (None, None))[1] == token:
                _cache.pop(key, None)

def verified_lead(c, corp_id, external_userid):
    import crm_plus
    if not corp_id or setting(c,"wecom_kf_corp") != corp_id:
        return None
    i = crm_plus.find_identity(c, CHANNEL, external_userid)
    if i and one(c,"SELECT 1 FROM kf_threads WHERE lead=? AND external=? AND last_in>0",
                 i, external_userid):
        return i
    return None


def _conversation(c, account, external):
    import crm_plus
    import contacts
    corp = setting(c, "wecom_kf_corp")
    thread = one(c, "SELECT * FROM kf_threads WHERE account=? AND external=?", account, external)
    i = crm_plus.find_identity(c, CHANNEL, external)
    if thread:
        if thread["lead"] != i:
            raise ServiceError("微信客服对应客户已变更，请核对身份关联。")
        return thread
    if not i:
        i = contacts.verified_lead(c, corp, external)
        if not i:
            fallback = one(c, "SELECT id FROM users WHERE active=1 AND role='admin' ORDER BY id LIMIT 1")
            if not fallback:
                raise ServiceError("请先初始化工作台管理员。")
            owner = crm_plus.next_owner(c, fallback["id"])
            i = c.execute("""INSERT INTO leads(name,company,phone,city,source,note,channel_id,
                stage,owner,score,reason,created,updated)
                VALUES(?,'','','','微信客服','','','待联系',?,0,'待分析',?,?)""",
                ("微信访客 "+external[-5:], owner, now(), now())).lastrowid
        crm_plus.bind_identity(c, i, CHANNEL, external)
        event(c, i, CHANNEL, "新咨询", "仅限回复当前咨询，未授予站外营销权限。")
    c.execute("INSERT INTO kf_threads(account,external,lead) VALUES(?,?,?)", (account,external,i))
    return one(c, "SELECT * FROM kf_threads WHERE account=? AND external=?", account, external)


def _failed(c, account, obj):
    """Match failure events to the original outbound message, including late callbacks."""
    if obj.get("event_type") != "msg_send_fail" or obj.get("open_kfid") != account:
        return
    msg = one(c, """SELECT m.id,t.lead,m.status FROM kf_messages m JOIN kf_threads t ON t.id=m.thread
            WHERE t.account=? AND t.external=? AND m.msgid=? AND m.role='agent'""",
            account, obj.get("external_userid"), obj.get("fail_msgid"))
    if not msg or msg["status"] == "failed":
        return
    reason = {1:"客服账号已删除", 2:"应用已关闭", 4:"超过 48 小时", 5:"会话已关闭",
              6:"超过 5 条", 8:"企业主体未验证", 10:"用户拒收", 13:"平台安全限制"}.get(
                  obj.get("fail_type"), "请在企业微信核对")
    c.execute("UPDATE kf_messages SET status='failed',detail=? WHERE id=?", (reason,msg["id"]))
    event(c, msg["lead"], CHANNEL, "微信客服发送失败", reason)


def _record(c, account, msg):
    from crm import incoming
    if not isinstance(msg, dict):
        raise ServiceError("微信客服消息格式异常，已暂停更新游标。")
    if msg.get("msgtype") == "event":
        _failed(c, account, msg.get("event") or {})
        return
    origin = msg.get("origin")
    if origin not in (3, 5):
        return
    external, msgid, stamp = msg.get("external_userid"), msg.get("msgid"), msg.get("send_time")
    if (msg.get("open_kfid") != account or not _valid_id(external)
            or not isinstance(msgid, str) or not 0 < len(msgid) <= 512
            or type(stamp) is not int or not 0 < stamp <= now()+300):
        raise ServiceError("微信客服消息标识或时间异常，已暂停更新游标。")
    if not _first(c, "msg:"+account+":"+msgid):
        return
    if origin == 3:
        thread = _conversation(c, account, external)
    else:
        thread = one(c, "SELECT * FROM kf_threads WHERE account=? AND external=?",account,external)
        if not thread:
            return  # Never open the reply window on an employee's own message.
    i = thread["id"]
    body = (msg.get("text") or {}).get("content", "") if msg.get("msgtype") == "text" else ""
    body = (body or "").replace("\0","").strip()[:8192]
    if not body:
        kind = {"image":"图片","voice":"语音","video":"视频","file":"文件",
                "location":"位置","link":"链接","miniprogram":"小程序"}.get(msg.get("msgtype"),"非文本")
        body = f"【{kind}消息，请在企业微信查看原件】"
    role, author = ("customer","客户") if origin == 3 else ("staff","企业微信接待人员")
    if not c.execute("""INSERT OR IGNORE INTO kf_messages(thread,msgid,role,author,body,created,status)
            VALUES(?,?,?,?,?,?,'received')""", (i,msgid,role,author,body,stamp)).rowcount:
        return
    c.execute("UPDATE kf_threads SET updated=max(updated,?),unread=unread+? WHERE id=?",
              (stamp, int(origin == 3),i))
    if origin == 3:
        if stamp >= thread["last_in"]:
            c.execute("UPDATE kf_threads SET last_in=?,replies=0 WHERE id=?", (stamp,i))
        incoming(c, thread["lead"], "微信客服 · 客户", "客户消息", body)
        r = get(c, "leads", thread["lead"])
        if (r["permission"] != "已拒绝" and stamp+WINDOW > now() and
            not one(c, "SELECT id FROM tasks WHERE lead=? AND title=? AND done=0",
                    thread["lead"],"微信客服 · 查看并回复咨询")):
            task(c, "微信客服 · 查看并回复咨询", r["owner"], now()+900, thread["lead"])
    else:
        event(c, thread["lead"], author, "已人工回复", body)


def _pull(cfg, row):
    account = row["account"]
    body = {"open_kfid": account, "limit": 100}
    if row["cursor"]:
        body["cursor"] = row["cursor"]
    expires, token = _notices.get((cfg.corp,account),(0,None))
    if expires > now():
        body["token"] = token
    data = _call(cfg, "sync_msg", body)
    cursor, more, items = data.get("next_cursor"), data.get("has_more"), data.get("msg_list", [])
    if (not isinstance(cursor, str) or not cursor or more not in (0,1)
            or not isinstance(items,list) or len(items)>100 or (more and cursor==row["cursor"])):
        raise ServiceError("微信客服游标或消息列表无效，保留上一次同步位置。")
    with db(True) as c:
        _pin(c, cfg)
        for msg in items:
            _record(c, account, msg)
        # Even an empty page can have more data. A notice during a fetch stays pending.
        c.execute("""UPDATE kf_accounts SET cursor=?,handled=?,synced=?,attempts=0,error='',due=?
            WHERE id=?""", (cursor,row["handled"] if more else row["requested"], now(),
                            now()+1 if more else 0, row["id"]))


def tick(cfg):
    with db() as c:
        _pin(c, cfg)
        row = one(c, """SELECT * FROM kf_accounts WHERE requested>handled AND due<=?
                        ORDER BY synced,id LIMIT 1""",now())
    if not row:
        return
    try:
        _pull(cfg, row)
    except (ServiceError, HTTPException, sqlite3.Error, TypeError, ValueError, AttributeError) as exc:
        reason = str(exc) if isinstance(exc, ServiceError) else "消息写入未完成，保留原同步位置。"
        with db(True) as c:
            delay = min(600,5*2**min(row["attempts"],7))
            c.execute("UPDATE kf_accounts SET error=?,attempts=attempts+1,due=? WHERE id=?",
                      (reason,now()+delay,row["id"]))


def worker(stop):
    cfg = config()
    if not cfg or os.getenv("FLOW_WORKER") == "0":
        return
    while not stop.wait(1):
        try:
            tick(cfg)
        except HTTPException:
            logging.warning("微信客服企业配置不匹配，请核对接入企业")
            return
        except Exception:
            logging.warning("微信客服后台处理延迟，稍后重试")
            stop.wait(10)


@router.get("")
def overview(u=Depends(current)):
    cfg = config()
    with db() as c:
        mismatch = bool(cfg and setting(c, "wecom_kf_corp", cfg.corp) != cfg.corp)
        result = {
            "enabled": bool(cfg) and not mismatch, "worker":os.getenv("FLOW_WORKER") != "0",
            "items": allrows(c, """SELECT t.id,t.lead,t.updated,t.unread,
                coalesce(nullif(a.name,''),'客服 '||substr(t.account,-5)) account,
                coalesce(nullif(l.company,''),nullif(l.name,''),'微信访客') name,
                (SELECT substr(body,1,140) FROM kf_messages WHERE thread=t.id ORDER BY id DESC LIMIT 1) last
                FROM kf_threads t JOIN leads l ON l.id=t.lead JOIN kf_accounts a ON a.account=t.account
                WHERE ? OR l.owner=? ORDER BY t.updated DESC,t.id DESC LIMIT 500""",
                int(u["role"]=="admin"), u["id"]),
        }
        if u["role"] == "admin":
            result["accounts"] = allrows(c, """SELECT id,coalesce(nullif(name,''),'客服 '||substr(account,-5)) name,
                    synced,error,requested>handled pending FROM kf_accounts ORDER BY id""")
            result["missing"] = [k for k in _FIELDS if not os.getenv(k,"").strip()]
            result["mismatch"] = mismatch
        return result


@router.post("/discover")
def discover(u=Depends(current)):
    admin(u)
    cfg = _ready()
    throttle(("kf-list",u["id"]), 6, 60)
    with db() as c:
        _pin(c,cfg)
    try:
        accounts = _call(cfg, "account/list", {"offset":0, "limit":100}).get("account_list",[])
    except ServiceError as exc:
        fail(str(exc), 502)
    if not isinstance(accounts,list):
        fail("微信客服账号列表返回异常。",502)
    with db(True) as c:
        _pin(c,cfg,True)
        for row in accounts:
            if not isinstance(row,dict) or not _valid_id(row.get("open_kfid")):
                fail("微信客服账号列表返回异常。",502)
            c.execute("""INSERT INTO kf_accounts(account,name) VALUES(?,?)
                         ON CONFLICT(account) DO UPDATE SET name=excluded.name""",
                         (row["open_kfid"], clean(row.get("name"),120)))
        log(c,u,"微信客服读取账号",len(accounts))
    return {"count":len(accounts)}


@router.post("/sync")
def resync(b:dict,u=Depends(current)):
    admin(u)
    cfg = _ready()
    if os.getenv("FLOW_WORKER") == "0":
        fail("请先开启后台任务。",409)
    throttle(("kf-sync",u["id"]), 6, 60)
    with db(True) as c:
        _pin(c,cfg,True)
        a = get(c, "kf_accounts", b.get("id"))
        c.execute("UPDATE kf_accounts SET requested=requested+1,due=0 WHERE id=?", (a["id"],))
        log(c,u,"微信客服手动同步",a["id"])
    return {"ok":True}


def _blocked(c, t, r):
    import crm_plus
    cfg = config()
    if not cfg or os.getenv("FLOW_WORKER") == "0":
        return "微信客服或后台同步未启用。"
    if setting(c,"wecom_kf_corp") != cfg.corp:
        return "请管理员核对接入的企业。"
    if crm_plus.find_identity(c, CHANNEL, t["external"]) != t["lead"]:
        return "客户身份已变化，请核对客户资料。"
    if r["permission"] == "已拒绝":
        return "客户已拒绝联系。"
    if now() >= t["last_in"] + WINDOW:
        return "客户最近的咨询已超过 48 小时，等待客户再次发来消息。"
    if t["replies"] >= 5:
        return "本轮已提交 5 条消息，等待客户再次发来消息。"
    if one(c,"SELECT 1 FROM kf_messages WHERE thread=? AND status='sending'",t["id"]):
        return "该会话有正在提交的回复。"
    return ""


@router.get("/threads/{i}")
def details(i:int,u=Depends(current)):
    with db(True) as c:
        t = get(c,"kf_threads",i)
        r = lead(c,u,t["lead"])
        if t["unread"]:
            c.execute("UPDATE kf_threads SET unread=0 WHERE id=?", (i,))
        messages = allrows(c, """SELECT id,role,author,body,created,status,detail
            FROM kf_messages WHERE thread=? ORDER BY id DESC LIMIT 150""",i)
        return {"messages":messages[::-1], "blocked":_blocked(c,t,r),
                "until":t["last_in"]+WINDOW, "remaining":max(0,5-t["replies"])}


def _check_reply(c,cfg,i,u,version):
    _pin(c,cfg)
    t = get(c,"kf_threads",i)
    r = lead(c,u,t["lead"])
    if not get(c,"users",u["id"])["active"]:
        fail("接待成员已停用",403)
    if reason := _blocked(c,t,r):
        fail(reason,409)
    if one(c,"SELECT max(id) n FROM kf_messages WHERE thread=?",i)["n"] != version:
        fail("会话已更新，请重新确认回复内容。",409)
    return t


@router.post("/threads/{i}/reply")
def reply(i:int,b:dict,u=Depends(current)):
    cfg = _ready()
    throttle(("kf-send",u["id"]),20,60)
    text = clean(b.get("text"),2048,True)
    version = number(b.get("version"))
    if b.get("confirm") is not True:
        fail("请人工确认消息后再发送。")
    if len(text.encode())>2048:
        fail("回复超过微信客服允许的 2048 字节。")
    with db() as c:
        t = _check_reply(c,cfg,i,u,version)
    try:
        state = _call(cfg, "service_state/get",
                      {"open_kfid":t["account"], "external_userid":t["external"]})
    except ServiceError as exc:
        fail(str(exc),502)
    if state.get("service_state") not in (0,1):
        fail("平台会话已转接、排队或结束。请在企业微信客户端核实后处理。",409)
    msgid = secrets.token_hex(16)
    with db(True) as c:
        t = _check_reply(c,cfg,i,u,version)
        c.execute("""INSERT INTO kf_messages(thread,msgid,role,author,body,created,status)
                  VALUES(?,?,'agent',?,?,?,'sending')""",(i,msgid,u["name"],text,now()))
        c.execute("UPDATE kf_threads SET replies=replies+1,updated=? WHERE id=?",(now(),i))
        log(c,u,"人工确认微信客服回复",i)
    status, detail = "uncertain", "请在平台核实，避免重复发送。"
    try:
        data = _call(cfg,"send_msg",{"touser":t["external"],"open_kfid":t["account"],
                     "msgid":msgid,"msgtype":"text","text":{"content":text}})
        if data.get("msgid") == msgid:
            status, detail = "accepted", "接口已受理，留意后续失败通知。"
    except ServiceError as exc:
        if not exc.uncertain:
            status, detail = "failed", str(exc)
    with db(True) as c:
        updated = c.execute("""UPDATE kf_messages SET status=?,detail=?
                          WHERE thread=? AND msgid=? AND status='sending'""",
                          (status,detail,i,msgid)).rowcount
        if updated:
            if status == "failed" and one(c,"SELECT last_in FROM kf_threads WHERE id=?",i)["last_in"] == t["last_in"]:
                c.execute("UPDATE kf_threads SET replies=max(0,replies-1) WHERE id=?",(i,))
            labels = {"accepted":"微信客服已受理","uncertain":"微信客服待核实","failed":"微信客服提交失败"}
            event(c,t["lead"],u["name"],labels[status],text+"\n"+detail)
        else:
            msg = one(c,"SELECT status,detail FROM kf_messages WHERE thread=? AND msgid=?",i,msgid)
            if msg:
                return msg
    return {"status":status,"detail":detail}

