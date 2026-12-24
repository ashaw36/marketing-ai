"""Offline, isolated contracts for WeCom's encrypted callback and customer service protocol."""
import base64
import hashlib
import importlib
import json
import os
from pathlib import Path
import secrets
import sys
import tempfile
import unittest
from unittest.mock import patch

import httpx
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad
from fastapi import FastAPI
from fastapi.testclient import TestClient


class WeComTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = cls.enterClassContext(tempfile.TemporaryDirectory(prefix="flow-wecom-"))
        cls.base = Path(folder)
        cls.enterClassContext(patch.dict(os.environ, {
            "FLOW_DATA": folder, "FLOW_LOCAL":"0", "FLOW_WORKER":"1",
            "PYTHON_DOTENV_DISABLED":"1", "WECOM_KF_ENABLED":"1",
            "WECOM_CORP_ID":"wwTest", "WECOM_KF_TOKEN":secrets.token_hex(12),
            "WECOM_KF_SECRET":secrets.token_hex(24),
            "WECOM_KF_AES_KEY":base64.b64encode(secrets.token_bytes(32)).decode()[:-1],
        }))
        names = ("wecom","store","crm","contacts","crm_plus","security","acquisition","intelligence")
        original = {k:sys.modules.pop(k) for k in names if k in sys.modules}
        def restore():
            for name in names:
                sys.modules.pop(name,None)
            sys.modules.update(original)
        cls.addClassCleanup(restore)
        for name in names:
            setattr(cls, name, importlib.import_module(name))
        cls.app = FastAPI()
        cls.app.include_router(cls.wecom.router)

    def setUp(self):
        self.enterContext(patch.object(self.store, "ROOT", self.base/self._testMethodName))
        self.enterContext(patch.object(self.wecom,"_cache",{}))
        self.enterContext(patch.object(self.wecom,"_notices",{}))
        self.enterContext(patch.object(self.security,"throttle"))
        self.enterContext(patch.object(self.wecom,"throttle"))
        self.enterContext(patch.object(httpx.HTTPTransport,"handle_request",side_effect=self.upstream))
        self.store.initialize()
        self.user = {"id":1, "role":"admin","name":"测试"}
        self.app.dependency_overrides[self.security.current] = lambda:self.user
        self.client = self.enterContext(TestClient(self.app))
        self.cfg = self.wecom.config()
        self.calls, self.pages = [], []
        self.state = 0
        self.timeout = False
        self.code = 0
        with self.store.db(True) as c:
            self.wecom.migrate(c)
            self.contacts.migrate(c)
            self.crm_plus.migrate(c)
            for uid,role in ((1,"admin"), (2,"sales")):
                c.execute("INSERT INTO users VALUES(?,?,?, ?,1)",(uid, str(uid),'test',role))

    def upstream(self, req):
        self.assertEqual(req.url.host,"qyapi.weixin.qq.com")
        route = req.url.path.split("/cgi-bin/")[1]
        self.calls.append(route)
        body = json.loads(req.content or b'{}')
        if self.code and route!="gettoken":
            data={"errcode":self.code,"errmsg":"do not leak upstream text"}
            self.code = 0
        elif route=="gettoken":
            data={"access_token":"temporary-access","expires_in":7200}
        elif route=="kf/account/list":
            data={"account_list":[{"name":"门店咨询","open_kfid":"wk001"}]}
        elif route=="kf/sync_msg":
            self.assertEqual(body["open_kfid"],"wk001")
            self.last_body = body
            data=self.pages.pop(0)
        elif route=="kf/service_state/get":
            self.assertEqual(body["external_userid"],"wm001")
            data={"service_state":self.state}
        elif route=="kf/send_msg":
            if self.timeout:
                raise httpx.ReadTimeout("test")
            self.outbound = body
            data={"msgid":body["msgid"]}
        else:
            raise AssertionError(route)
        return httpx.Response(200,stream=httpx.ByteStream(json.dumps({"errcode":0,**data}).encode()))

    def envelope(self, content):
        cfg = self.cfg
        plain = secrets.token_bytes(16)+len(content).to_bytes(4,"big")+content+cfg.corp.encode()
        aes = AES.new(cfg.key, AES.MODE_CBC, iv=cfg.key[:16])
        value = base64.b64encode(aes.encrypt(pad(plain,32))).decode()
        stamp = str(self.store.now())
        nonce = secrets.token_hex(6)
        signed = hashlib.sha1("".join(sorted([cfg.token, stamp, nonce, value])).encode()).hexdigest()
        return dict(timestamp=stamp,nonce=nonce,msg_signature=signed),value

    def notice(self):
        q, val = self.envelope(b"<xml><ToUserName>wwTest</ToUserName><MsgType>event</MsgType>"
                            b"<Event>kf_msg_or_event</Event><OpenKfId>wk001</OpenKfId>"
                            b"<Token>temporary-notice</Token></xml>")
        data = "<xml><Encrypt><![CDATA["+val+"]]></Encrypt></xml>"
        for _ in range(2):
            r=self.client.post("/api/wecom/callback",params=q,content=data)
            self.assertEqual((r.status_code,r.text),(200,"success"))

    def message(self, **kwargs):
        return dict({"open_kfid":"wk001","external_userid":"wm001","origin":3,
                    "send_time":self.store.now(),"msgtype":"text","text":{"content":"询价"},
                    "msgid":"in-1"},**kwargs)

    def seed(self, **kwargs):
        self.notice()
        self.pages.append({"msg_list":[self.message(**kwargs)]*2,"has_more":0,"next_cursor":"A"})
        self.wecom.tick(self.cfg)
        self.assertEqual(self.last_body["token"], "temporary-notice")
        items=self.client.get("/api/wecom").json()["items"]
        self.assertEqual(len(items),1)
        self.assertEqual(items[0]["unread"],1)
        return items[0]

    def details(self):
        return self.client.get("/api/wecom/threads/1")

    def send(self, text="您好", version=1, confirm=True):
        return self.client.post("/api/wecom/threads/1/reply",
            json={"text":text,"version":version,"confirm":confirm})

    def test_default_closed_and_non_secret_diagnostics(self):
        with patch.dict(os.environ, WECOM_KF_ENABLED="0"):
            status = self.client.get("/api/wecom").json()
            self.assertFalse(status["enabled"])
            self.assertEqual(self.client.post("/api/wecom/discover").status_code,503)
            self.assertEqual(self.client.post("/api/wecom/callback").status_code,503)
        self.assertNotIn(self.cfg.token, str(status))
        self.assertNotIn(self.cfg.secret, str(status))
        self.assertFalse(self.calls)

    def test_url_check_callback_dedupe_and_department_scope(self):
        q, val = self.envelope(b"example challenge")
        q["echostr"] = val
        self.assertEqual(self.client.get("/api/wecom/callback",params=q).text,"example challenge")
        self.notice()
        with self.store.db() as c:
            self.assertEqual(self.store.one(c,"SELECT requested FROM kf_accounts")["requested"],1)
        self.assertFalse(self.calls)
        self.user={"id":2,"name":"B","role":"sales"}
        self.assertEqual(self.client.post("/api/wecom/discover").status_code,403)
        self.assertNotIn("accounts",self.client.get("/api/wecom").json())

    def test_identification_and_manual_reply(self):
        self.assertEqual(self.client.post("/api/wecom/discover").json()["count"],1)
        item=self.seed()
        self.assertEqual(item["account"],"门店咨询")
        with self.store.db() as c:
            i = self.wecom.verified_lead(c,"wwTest","wm001")
            self.assertEqual(i,item["lead"])
            self.assertIsNone(self.wecom.verified_lead(c,"other","wm001"))
            self.assertEqual(self.store.get(c,"leads",i)["permission"],"待确认")
        self.assertEqual(self.send(confirm=False).status_code,400)
        self.assertEqual(self.send("中"*683).status_code,400)
        self.assertEqual(self.send().json()["status"],"accepted")
        self.assertEqual(self.send().status_code,409)
        self.assertEqual(self.outbound["text"]["content"],"您好")
        self.assertEqual(self.calls.count("kf/send_msg"),1)
        self.assertEqual(self.calls.count("gettoken"),1)
        self.assertEqual(self.details().json()["remaining"],4)
        self.user={"id":2,"name":"B","role":"sales"}
        self.assertEqual(self.client.get("/api/wecom").json()["items"],[])
        self.assertEqual(self.details().status_code,403)
        self.assertEqual(self.send(version=2).status_code,403)

    def test_delivery_failure_and_uncertain_send(self):
        self.seed()
        self.send()
        with self.store.db(True) as c:
            obj = {"event_type":"msg_send_fail","open_kfid":"wk001",
                   "external_userid":"wm001","fail_msgid":self.outbound["msgid"],"fail_type":4}
            self.wecom._record(c,"wk001",{"msgtype":"event","event":obj})
        self.assertEqual(self.details().json()["messages"][-1]["status"],"failed")
        self.timeout=True
        self.assertEqual(self.send(version=2).json()["status"],"uncertain")
        self.assertEqual(self.send(version=2).status_code,409)
        self.assertEqual(self.calls.count("kf/send_msg"),2)

    def test_inbound_pagination_retry_and_atomic_cursor(self):
        self.notice()
        self.code=40014
        self.pages=[{"next_cursor":"A","has_more":1,"msg_list":[]},
                   {"next_cursor":"B","has_more":0,"msg_list":[self.message(),self.message(open_kfid="other")]}]
        self.wecom.tick(self.cfg)
        self.assertEqual(self.calls.count("gettoken"),2)
        with self.store.db(True) as c:
            c.execute("UPDATE kf_accounts SET due=0")
        self.wecom.tick(self.cfg)
        self.assertEqual(self.last_body["cursor"],"A")
        status = self.client.get("/api/wecom").json()
        self.assertFalse(status["items"])
        self.assertTrue(status["accounts"][0]["error"])
        self.client.post("/api/wecom/sync",json={"id":1})
        self.pages=[{"next_cursor":"B","has_more":0,"msg_list":[self.message()]}]
        self.wecom.tick(self.cfg)
        self.assertEqual(self.last_body["cursor"],"A")
        self.assertEqual(len(self.client.get("/api/wecom").json()["items"]),1)

    def test_session_stop_and_limits(self):
        self.seed()
        self.state=3
        self.assertEqual(self.send().status_code,409)
        self.assertNotIn("kf/send_msg",self.calls)
        self.state=1
        for version in range(1,6):
            self.assertEqual(self.send(version=version).status_code,200)
        self.assertEqual(self.send(version=6).status_code,409)
        with self.store.db(True) as c:
            self.wecom._record(c,"wk001",self.message(msgid="later",text={"content":"请勿联系"}))
        self.assertIn("拒绝",self.details().json()["blocked"])
        self.assertEqual(self.send(version=7).status_code,409)

    def test_old_inquiry(self):
        self.seed(send_time=self.store.now()-49*3600)
        self.assertEqual(self.send().status_code,409)
        self.assertNotIn("kf/send_msg",self.calls)

    def test_unverified_application_change_is_blocked(self):
        self.seed()
        with patch.dict(os.environ,WECOM_CORP_ID="wwOther"):
            self.assertEqual(self.send().status_code,409)
            self.assertEqual(self.client.post("/api/wecom/discover").status_code,409)
            self.assertTrue(self.client.get("/api/wecom").json()["mismatch"])

    def test_link_verified_contact(self):
        with self.store.db(True) as c:
            c.execute("""INSERT INTO leads(name,company,phone,city,source,note,channel_id,
                stage,owner,score,reason,created,updated)
                VALUES('客户A','','','','企业微信','','','待联系',2,0,'待分析',1,1)""")
            self.crm_plus.bind_identity(c,1,"企业微信","wm001")
            c.execute("INSERT INTO verified_contacts VALUES('wwTest','wm001',1,'userA',1)")
        item = self.seed()
        self.assertEqual(item["lead"],1)
        self.assertEqual(item["name"],"客户A")


if __name__=="__main__":
    unittest.main()

