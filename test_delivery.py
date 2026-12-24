"""Test the actual app and durable queue without accessing a channel or production database."""
from collections import defaultdict, deque
from email import policy
from email.parser import BytesParser
import hmac
import json
import os
from pathlib import Path
import secrets
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

import app
import delivery
import security
import store
import studio


class DeliveryTest(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="flow-test-")))
        self.secret = secrets.token_hex(32)
        self.endpoint = "https://gateway.example.invalid/marketing"
        self.enterContext(patch.dict(os.environ, {
            "FLOW_DATA": str(folder), "FLOW_LOCAL": "0", "FLOW_WORKER": "0",
            "SETUP_CODE": "", "COOKIE_SECURE": "0", "DELIVERY_URL": self.endpoint,
            "FLOW_WEBHOOK_SECRET": self.secret,
        }))
        for module in (store, app, studio, delivery, security, app.crm):
            self.enterContext(patch.object(module, "ROOT", folder))
        self.enterContext(patch.object(security, "attempts", defaultdict(deque)))
        self.requests = []
        self.response_code = 202

        def gateway(request):
            self.requests.append(request)
            if self.response_code == "timeout":
                raise httpx.ReadTimeout("simulated")
            return httpx.Response(self.response_code, json={"accepted": True})

        def fake_client(**kwargs):
            return httpx.Client(transport=httpx.MockTransport(gateway), **kwargs)

        # Patch only this module. The ASGI test client continues to use its own
        # in-process transport. An accidental real HTTP request fails the test.
        self.enterContext(patch.object(httpx.HTTPTransport, "handle_request",
                                       side_effect=AssertionError("Network I/O disabled")))
        self.enterContext(patch.object(delivery, "httpx",
                                       SimpleNamespace(Client=fake_client, HTTPError=httpx.HTTPError)))
        self.client = self.enterContext(TestClient(app.app))
        self.post("/setup", {"name":"管理员", "org":"测试企业", "password":secrets.token_hex(16)})
        self.admin = self.client.cookies[security.cookie]
        self.account = self.channel("短信", "sender-01")

    def post(self, path, data, expected=200):
        response = self.client.post("/api"+path, json=data, headers={"X-Flow":"1"})
        self.assertEqual(response.status_code, expected, response.text)
        return response.json()

    def channel(self, channel, remote):
        return self.post("/accounts", {"channel":channel, "name":"测试 "+channel, "remote_id":remote})["id"]

    def record(self, phone="00000000001", authorized=True, owner=None):
        lead = self.post("/leads/batch", {"rows":[{"name":"测试", "phone":phone,
                                                  "channel_id":"chat-"+phone}], "owner":owner})["ids"][0]
        if authorized:
            r = self.client.put(f"/api/leads/{lead}/identity", headers={"X-Flow":"1"},
                json=dict(version=1, channel="短信", target=phone, permission="已授权",
                          proof="模拟回访申请", scope="预约回访", expires=store.now()+86400))
            self.assertEqual(r.status_code, 200, r.text)
        return lead

    def detail(self, lead):
        return self.client.get(f"/api/leads/{lead}").json()

    def change(self, lead, code=200, **changes):
        body = {"version": self.detail(lead)["lead"]["version"], **changes}
        r = self.client.put(f"/api/leads/{lead}", json=body, headers={"X-Flow":"1"})
        self.assertEqual(r.status_code, code, r.text)

    def job(self, lead, **overrides):
        payload = {"kind":"contact", "accounts":[self.account], "leads":[lead],
                   "title":"预约", "body":"您的预约已登记。", **overrides}
        return self.post("/jobs", payload)["ids"][0]

    def review(self, job, action="approve", code=200, **extra):
        return self.post("/jobs/review", {"action":action, "ids":[job], **extra}, code)

    def get_job(self, job):
        return next(j for j in self.client.get("/api/jobs").json() if j["id"] == job)

    def digest(self, ts, raw):
        return hmac.digest(self.secret.encode(), str(ts).encode()+b"."+raw, "sha256").hex()

    def callback(self, key, event, kind="delivered", text="", expected=200, stale=False, incorrect=False):
        raw = json.dumps({"event_id":event, "job_id":key, "type":kind, "text":text},
                         ensure_ascii=False, indent=1).encode()
        ts = str(store.now() - (360 if stale else 0))
        sig = self.digest(ts, raw + (b"." if incorrect else b""))
        response = self.client.post("/api/webhook", content=raw,
                                    headers={"Content-Type":"application/json", "X-Flow-Time":ts,
                                             "X-Flow-Signature":sig})
        self.assertEqual(response.status_code, expected, response.text)
        return response.json()

    def test_queue_signature_and_callback(self):
        lead = self.record()
        job = self.job(lead)
        key = self.get_job(job)["key"]
        self.callback(key, "too-early", expected=404)
        delivery.tick()
        self.assertFalse(self.requests)
        self.review(job)
        self.assertEqual(self.get_job(job)["status"], "queued")
        self.review(job, code=400)
        delivery.tick()
        delivery.tick()
        self.assertEqual(len(self.requests), 1)
        request = self.requests[0]
        self.assertEqual(str(request.url), self.endpoint)
        self.assertEqual(request.method, "POST")
        self.assertEqual(request.headers["Idempotency-Key"], key)
        self.assertEqual(request.headers["X-Flow-Signature"],
                         self.digest(request.headers["X-Flow-Time"], request.content))
        body = json.loads(request.content)
        self.assertEqual(body["job_id"], key)
        self.assertEqual(body["account"], "sender-01")
        self.assertEqual(body["target"], "00000000001")
        self.assertEqual(body["channel"], "短信")
        self.assertFalse(body["has_video"])
        self.assertEqual(self.get_job(job)["status"], "accepted")
        self.callback(key, "done", stale=True, expected=403)
        self.callback(key, "done", incorrect=True, expected=403)
        self.assertEqual(self.get_job(job)["status"], "accepted")
        self.assertEqual(self.callback(key, "done"), {"ok":True})
        self.assertEqual(self.callback(key, "done"), {"duplicate":True})
        self.callback(key, "conflict", "failed", "超时", expected=409)
        self.assertEqual(self.get_job(job)["status"], "delivered")
        self.assertEqual(sum(v["kind"] == "渠道送达" for v in self.detail(lead)["events"]), 1)

    def test_unauthorized_targets_and_atomic_batch(self):
        permitted = self.record()
        other = self.record("00000000002", authorized=False)
        base = {"kind":"contact", "accounts":[self.account], "leads":[permitted,other],
                "title":"模拟任务", "body":"测试文本"}
        self.post("/jobs", base, 400)
        self.assertEqual(self.client.get("/api/jobs").json(), [])
        self.change(other, code=400, permission="已授权", proof="")
        self.post("/jobs", {**base, "leads":[permitted]*201}, 400)
        self.post("/jobs", {**base, "kind":"publish"}, 400)
        self.post("/jobs", {**base, "kind":"avatar"}, 400)
        ids = self.post("/jobs", {**base, "leads":[permitted, permitted]})["ids"]
        self.assertEqual(len(ids), 1)
        self.review(ids[0])
        self.change(permitted, phone="00000000003")
        self.assertEqual(self.detail(permitted)["lead"]["permission"], "待确认")
        self.assertEqual(self.get_job(ids[0])["status"], "cancelled")
        delivery.tick()
        self.assertFalse(self.requests)

    def test_user_scope_and_review(self):
        outsider = self.record()
        credentials = {"name":"销售甲", "password":secrets.token_hex(16)}
        self.post("/users", {**credentials, "role":"sales"})
        sales_id = next(u["id"] for u in self.client.get("/api/session").json()["users"] if u["role"] == "sales")
        lead = self.record("00000000002", owner=sales_id)
        admin_job = self.job(outsider)
        self.post("/login", credentials)
        self.post("/accounts", {"channel":"短信","remote_id":"sender-02","name":"测试"}, 403)
        self.post("/jobs", {"kind":"contact", "title":"测试", "body":"测试",
                            "accounts":[self.account], "leads":[outsider]}, 403)
        self.review(admin_job, "cancel", 403)
        job = self.job(lead)
        self.assertEqual([j["id"] for j in self.client.get("/api/jobs").json()], [job])
        for action in ("approve","manual","complete"):
            self.review(job, action, 403)
        self.review(job, "cancel")
        job2 = self.job(lead)
        self.client.cookies.clear()
        self.client.cookies.set(security.cookie, self.admin)
        self.review(job2)
        response = self.client.put(f"/api/users/{sales_id}", headers={"X-Flow":"1"}, json={"active":False})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.get_job(job2)["status"], "cancelled")
        delivery.tick()
        self.assertFalse(self.requests)

    def test_offline_manual_execution(self):
        lead = self.record()
        job = self.job(lead)
        with patch.dict(os.environ, {"DELIVERY_URL":"", "FLOW_WEBHOOK_SECRET":""}):
            self.review(job, code=400)
            self.review(job, "manual")
            self.review(job, "complete", 400, result="")
            self.review(job, "complete", result="已人工确认")
            delivery.tick()
        self.assertEqual(self.get_job(job)["status"], "completed")
        self.assertEqual(self.detail(lead)["events"][0]["kind"], "已人工回复")
        self.assertFalse(self.requests)

    def test_future_and_uncertain_never_blindly_retry(self):
        lead = self.record()
        future = self.job(lead, due=store.now()+3600)
        self.review(future)
        delivery.tick()
        self.assertFalse(self.requests)
        for code, expected in [("timeout","uncertain"), (500,"uncertain"), (409,"failed")]:
            self.response_code = code
            job = self.job(lead)
            self.review(job)
            delivery.tick()
            delivery.tick()
            self.assertEqual(self.get_job(job)["status"], expected)
            self.assertEqual(self.get_job(job)["tries"], 1)
            if expected == "uncertain":
                self.callback(self.get_job(job)["key"], f"late-{job}", "failed", "服务拒绝")
                self.assertEqual(self.get_job(job)["status"], "failed")
        self.assertEqual(len(self.requests), 3)
        self.assertEqual(self.get_job(future)["status"], "queued")

    def test_reply_and_unsubscribe(self):
        lead = self.record()
        sent = self.job(lead)
        self.review(sent)
        delivery.tick()
        key = self.get_job(sent)["key"]
        self.callback(key, "reply-1", "reply", "下周准备采购，安排演示")
        self.assertTrue(self.callback(key, "reply-1", "reply", "下周准备采购，安排演示")["duplicate"])
        self.assertEqual(len(self.detail(lead)["tasks"]), 1)
        self.callback(key, "call-1", "call", "已收到反馈")
        self.assertEqual(self.detail(lead)["events"][0]["kind"], "通话记录")
        for expected_status in ["pending","queued","manual"]:
            new_job = self.job(lead)
            if expected_status != "pending":
                self.review(new_job, "manual" if expected_status == "manual" else "approve")
            self.assertEqual(self.get_job(new_job)["status"], expected_status)
        self.callback(key, "stop", "unsubscribe")
        self.assertTrue(self.callback(key, "stop", "unsubscribe")["duplicate"])
        self.assertEqual(self.detail(lead)["lead"]["permission"], "已拒绝")
        self.assertEqual(self.detail(lead)["lead"]["score"], 0)
        self.assertEqual(sum(j["status"] == "cancelled" for j in self.client.get("/api/jobs").json()), 3)
        delivery.tick()
        self.assertEqual(len(self.requests), 1)
        self.post("/jobs", {"kind":"contact","accounts":[self.account],"leads":[lead],
                            "title":"测试","body":"不应受理"}, 400)

    def test_video_multipart_and_publication(self):
        channel = self.channel("视频号", "video-channel")
        avatar = self.channel("数字人", "avatar-01")
        with store.db(True) as c:
            vid = c.execute("INSERT INTO videos(title,script,status,author,created) VALUES(?,?,?,?,?)",
                            ("测试","字幕","done",1,store.now())).lastrowid
        media = b"mock-media"
        studio.video_path(vid).write_bytes(media)
        video_job = self.job(None, kind="publish", accounts=[channel], video_id=vid)
        self.review(video_job)
        delivery.tick()
        req = self.requests[0]
        msg = BytesParser(policy=policy.default).parsebytes(
            b"Content-Type: "+req.headers["Content-Type"].encode()+b"\r\n\r\n"+req.content)
        parts = {p.get_param("name", header="content-disposition"):p.get_payload(decode=True)
                 for p in msg.iter_parts()}
        self.assertEqual(parts["media"], media)
        self.assertEqual(req.headers["X-Flow-Signature"], self.digest(req.headers["X-Flow-Time"], parts["payload"]))
        payload = json.loads(parts["payload"])
        self.assertTrue(payload["has_video"])
        self.assertEqual(payload["target"], "")
        self.callback(payload["job_id"], "no-target", "reply", "不适用", 400)
        self.callback(payload["job_id"], "ok")
        avatar_job = self.job(None, kind="avatar", accounts=[avatar])
        self.review(avatar_job)
        delivery.tick()
        self.assertEqual(json.loads(self.requests[1].content)["kind"], "avatar")


if __name__ == "__main__":
    unittest.main()
