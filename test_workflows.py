"""End-to-end, offline product tests. Run from marketingai with python -m unittest test_workflows."""

import importlib
import io
import os
import secrets
import sys
import tempfile
import time
import unittest
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image


class WorkflowTests(unittest.TestCase):
    """Use the real ASGI routes, session cookies, SQLite transactions and FFmpeg worker."""

    @classmethod
    def setUpClass(cls):
        # The configuration must already be in place at the first store import.
        # Never initialize, inspect or reset an existing organization's database.
        base = cls.enterClassContext(tempfile.TemporaryDirectory(prefix="flow-workflows-"))
        cls.base = Path(base)
        cls.enterClassContext(patch.dict(os.environ, {
            "FLOW_DATA": base, "FLOW_LOCAL": "0", "FLOW_WORKER": "0",
            "FLOW_HOSTS": "", "SETUP_CODE": "", "COOKIE_SECURE": "0",
            "AI_MODEL": "", "AI_API_KEY": "", "AI_BASE_URL": "", "AMAP_KEY": "",
            "COMPANY_SEARCH_URL": "", "COMPANY_SEARCH_TOKEN": "",
            "SOCIAL_SEARCH_URL": "", "SOCIAL_SEARCH_TOKEN": "",
            "DELIVERY_URL": "", "FLOW_WEBHOOK_SECRET": "", "PYTHON_DOTENV_DISABLED": "1",
        }))
        directory = str(Path(__file__).resolve().parent)
        if directory not in sys.path:
            sys.path.insert(0, directory)
            cls.addClassCleanup(sys.path.remove, directory)
        # Reload only the app modules. A test suite that imported them earlier
        # retains its own module references and configuration after the suite.
        names = ("app", "crm", "security", "studio", "delivery", "store", "local_model",
                 "inbox", "wecom", "contacts", "operations", "amap", "generations", "crm_plus", "sales_assist")
        names += tuple('prospect projects publishing nurture nurture_twilio avatars geo services documents knowledge_policy presenter presenter_media presenter_provider planner planner_content planner_references remix browser_publish growth'.split())
        previous = {name: sys.modules.pop(name) for name in names if name in sys.modules}

        def restore_modules():
            for name in names:
                sys.modules.pop(name, None)
            sys.modules.update(previous)

        cls.addClassCleanup(restore_modules)
        cls.backend = importlib.import_module("app")
        cls.store = sys.modules["store"]
        cls.studio = sys.modules["studio"]
        if cls.store.ROOT != cls.base.resolve():
            raise AssertionError("Workflow database was not isolated")

    def setUp(self):
        root = (self.base / self._testMethodName).resolve()
        self.enterContext(patch.dict(os.environ, {"FLOW_DATA": str(root)}))
        for module in (self.store, self.backend, self.studio, self.backend.local_model,
                       self.backend.crm, self.backend.security, self.backend.delivery):
            self.enterContext(patch.object(module, "ROOT", root))
        self.enterContext(patch.object(self.backend.security, "attempts", defaultdict(deque)))
        # Keep output paths patched until all background jobs have fully stopped.
        pool = ThreadPoolExecutor(max_workers=1)
        self.enterContext(patch.object(self.studio, "media_pool", pool))
        self.enterContext(pool)
        self.client = self.enterContext(TestClient(self.backend.app, headers={"X-Flow": "1"}))
        self.admin = {"org": "测试企业", "name": "测试管理员", "password": secrets.token_urlsafe(18)}
        self.sales = {"name": "销售甲", "role": "sales", "password": secrets.token_urlsafe(18)}
        self.assertTrue(self.get("/session")["setup"])
        self.post("/setup", self.admin)
        self.post("/users", self.sales)
        session = self.get("/session")
        self.sales_id = next(x["id"] for x in session["users"] if x["name"] == self.sales["name"])
        self.admin_id = session["user"]["id"]
        self.assertTrue((root / "flow.sqlite3").is_file())
        self.assertFalse(any(session["config"].values()))

    def request(self, method, path, expect=200, **kwargs):
        if method not in ("GET", "HEAD", "OPTIONS") and "data" not in kwargs and "json" not in kwargs and "files" not in kwargs and "content" not in kwargs:
            kwargs["json"] = {}
        response = self.client.request(method, "/api" + path, **kwargs)
        self.assertEqual(response.status_code, expect, (method, path, response.content[:300]))
        return response

    def get(self, path, expect=200):
        return self.request("GET", path, expect).json()

    def post(self, path, data, expect=200):
        return self.request("POST", path, expect, json=data).json()

    def put(self, path, data, expect=200):
        return self.request("PUT", path, expect, json=data).json()

    def switch(self, user):
        self.post("/logout", {})
        self.post("/login", {"name": user["name"], "password": user["password"]})
        self.assertEqual(self.get("/session")["user"]["name"], user["name"])

    def account(self, channel):
        return self.post("/accounts", {"channel": channel, "remote_id": "local-demo-" + channel,
                                       "name": "测试账号 " + channel})["id"]

    def test_setup_roles_and_disable(self):
        self.assertTrue(self.client.get("/health").json()["ok"])
        self.post("/setup", self.admin, 409)
        self.assertFalse(self.get("/session")["setup"])
        self.assertEqual(self.get("/session")["user"]["role"], "admin")
        self.post("/users", self.sales, 400)
        self.put(f"/users/{self.admin_id}", {"active": False}, 400)
        self.switch(self.sales)
        self.post("/users", self.sales, 403)
        self.post("/accounts", {}, 403)
        self.get("/audit", 403)
        self.assertNotIn("password", self.get("/session")["user"])
        # A second logged-in user deactivates the first without restarting the app.
        sales_cookies = dict(self.client.cookies)
        self.client.cookies.clear()
        self.get("/overview", 401)
        self.post("/login", self.admin)
        self.put(f"/users/{self.sales_id}", {"active": False})
        self.client.cookies.clear()
        self.client.cookies.update(sales_cookies)
        self.get("/overview", 401)
        self.post("/login", self.sales, 401)

    def test_import_duplicate_ownership_follow_up_tasks(self):
        source = "联系人,企业名称,联系电话,备注\n张工,甲厂,+86 130-0000-0000,初次了解\n"
        preview = self.request("POST", "/import", files={
            "file": ("客户.csv", source.encode("utf-8-sig"), "text/csv"),
        }).json()
        self.assertEqual(preview[0]["phone"], "13000000000")
        self.assertEqual(self.get("/leads")["total"], 0)
        batch = self.post("/leads/batch", {"owner": self.sales_id, "rows": [
            *preview, {"phone": "13000000000"}, {"channel_id": "demo-abc"}, {"channel_id": "Demo-ABC"},
        ]})
        self.assertEqual((batch["added"], batch["skipped"]), (2, 2))
        i = batch["ids"][0]
        private = self.post("/leads/batch", {"rows": [{"company": "独立客户"}]})["ids"][0]
        self.switch(self.sales)
        self.get(f"/leads/{private}", 403)
        self.post(f"/leads/{private}/events", {"kind": "跟进纪要", "body": "测试"}, 403)
        self.assertEqual(self.get("/leads")["total"], 2)
        self.assertNotIn("独立客户", self.request("GET", "/export").content.decode("utf-8-sig"))
        self.put(f"/leads/{i}", {"version": 1, "owner": self.admin_id}, 403)
        self.put(f"/leads/{i}", {"version": 1, "stage": "接洽中"})
        self.put(f"/leads/{i}", {"version": 1, "stage": "暂缓"}, 409)
        self.post(f"/leads/{i}/events", {"kind": "客户消息", "body": "尽快给个报价，明天下单"})
        detail = self.get(f"/leads/{i}")
        self.assertGreaterEqual(detail["lead"]["score"], 70)
        self.assertEqual(len(detail["tasks"]), 1)
        automatic = detail["tasks"][0]["id"]
        self.put(f"/tasks/{automatic}", {"done": True})
        manual = self.post("/tasks", {"title": "发送方案", "due": int(time.time()) + 86400, "lead": i})["id"]
        self.assertEqual(self.get("/overview")["todo"], 1)
        self.assertIn("已完成", {e["kind"] for e in self.get(f"/leads/{i}")["events"]})
        self.switch(self.admin)
        self.put(f"/leads/{i}", {"owner": self.admin_id, "version": detail["lead"]["version"]})
        self.assertEqual(next(t for t in self.get("/tasks") if t["id"] == manual)["owner"], self.admin_id)
        self.switch(self.sales)
        self.get(f"/leads/{i}", 403)
        self.put(f"/tasks/{manual}", {"done": True}, 403)
        self.assertFalse(any(t["lead"] == i for t in self.get("/tasks")))

    def test_consent_changes_cancel_jobs(self):
        account = self.account("短信")
        self.switch(self.sales)
        i = self.post("/leads/batch", {"rows": [{"phone": "13000000000", "permission": "已授权"}]})["ids"][0]
        path = f"/leads/{i}"
        job = {"kind": "contact", "leads": [i], "accounts": [account], "title": "回访", "body": "请确认交期"}
        self.assertEqual(self.get(path)["lead"]["permission"], "待确认")
        self.post("/jobs", job, 400)
        self.put(path, {"version": 1, "permission": "已授权"}, 400)
        self.put(path, {"version": 1, "permission": "已授权", "proof": "测试回访登记"}, 400)
        grant = {"permission": "已授权", "channel": "短信", "target": "13000000000",
                 "scope": "预约回访", "expires": int(time.time())+86400}
        self.put(path + "/identity", {**grant, "version": 1, "proof": "测试回访登记"})
        first = self.post("/jobs", job)["ids"]
        self.post("/jobs/review", {"action": "manual", "ids": first}, 403)
        self.put(path, {"version": 2, "phone": "13000000001"})
        self.assertEqual(self.get(path)["lead"]["permission"], "待确认")
        self.assertEqual(self.get("/jobs")[0]["status"], "cancelled")
        grant["target"] = "13000000001"
        self.put(path + "/identity", {**grant, "version": 3, "proof": "新号码授权登记"})
        self.post("/jobs", job)
        self.post(path + "/events", {"kind": "短信回复", "body": "退订"})
        lead = self.get(path)["lead"]
        self.assertEqual((lead["permission"], lead["score"]), ("已拒绝", 0))
        self.assertTrue(all(j["status"] == "cancelled" for j in self.get("/jobs")))
        self.post("/jobs", job, 400)
        self.put(path, {"version": lead["version"], "permission": "已授权", "proof": "例子"}, 403)
        self.put(path + "/identity", {**grant, "version": lead["version"], "proof": "例子"}, 403)
        self.switch(self.admin)
        self.put(path, {"version": lead["version"], "permission": "已授权", "proof": lead["proof"]}, 400)
        self.put(path + "/identity", {**grant, "version": lead["version"], "proof": lead["proof"]}, 400)
        self.put(path + "/identity", {**grant, "version": lead["version"], "proof": "另行登记同意回访"})
        self.assertEqual(self.get(path)["lead"]["permission"], "已授权")

    def test_editorial_material_scope(self):
        for cat in ['公开营销','公开客服','制度','产品','仅内部']:
            self.post('/docs',{'title':cat,'category':cat,'body':'A21 的交期是十个工作日。'})
        for task,expected in [('content',{'公开营销','公开客服'}),('sales',{'公开营销','公开客服','产品'}),('geo',{'公开营销','公开客服'}),('campaign',{'公开营销','公开客服'})]:
            with patch.object(self.studio.intelligence,'generate',return_value={'model':'test'}) as fn:
                self.post('/generate',{'kind':task,'prompt':'请介绍 A21 交期'})
                self.assertEqual({d['title'] for d in fn.call_args.args[2]},expected)

    def test_knowledge_sales_and_private_drafts(self):
        body = "A21 的报价是 900 元。款项确认后 10 个工作日内发货。"
        text = self.request("POST", "/extract", files={
            "file": ("交付政策.txt", body.encode(), "text/plain"),
        }).json()["text"]
        self.assertEqual(text, body)
        doc = {"title": "A21 介绍", "category": "产品", "body": text}
        doc_id = self.post("/docs", doc)["id"]
        self.switch(self.sales)
        self.post("/docs", doc, 403)
        self.request("DELETE", f"/docs/{doc_id}", 403)
        self.assertEqual(self.get("/docs")[0]["body"], text)
        answer = self.post("/generate", {"kind": "knowledge", "prompt": "A21 交期多久？"})
        self.assertEqual(answer["mode"], "local")
        self.assertEqual(answer["sources"][0]["id"], doc_id)
        reply = self.post("/generate", {"kind": "sales", "prompt": "A21 交期多久？"})
        self.assertIn("发货", reply["text"])
        creative = self.post("/generate", {"kind": "content", "prompt": "介绍 A21 设备"})
        self.assertIn("【口播】", creative["text"])
        saved = self.post("/drafts", {"kind": "content", "title": "设备", "body": creative["text"]})
        self.assertEqual(self.get("/drafts")[0]["id"], saved["id"])
        self.assertEqual(self.get("/overview")["drafts"], 1)
        self.switch(self.admin)
        self.assertEqual(self.get("/drafts"), [])
        self.assertEqual(self.get("/overview")["docs"], 1)
        self.assertIn("生成 sales", [e["action"] for e in self.get("/audit")])

    def test_actual_mp4_and_multi_account_manual_review(self):
        channels = [self.account(channel) for channel in ("视频号", "抖音")]
        files = []
        for idx, color in enumerate(("#164754", "#995e44")):
            image = io.BytesIO()
            Image.new("RGB", (500, 250), color).save(image, format="PNG")
            files.append(("sources", (f"画面{idx}.png", image.getvalue(), "image/png")))
        body = {"title": "测试新品", "script": "定制生产，按期交付。欢迎预约。", "seconds": "5",
                "style": "green", "tts": "0", "rate": "0"}
        self.request("POST", "/video", 400, data={**body, "seconds": "1"}, files=files)
        i = self.request("POST", "/video", data=body, files=files).json()["id"]
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            video = next(v for v in self.get("/video") if v["id"] == i)
            if video["status"] in ("done", "failed"):
                break
            time.sleep(.3)
        self.assertEqual(video["status"], "done", video["error"])
        file = self.request("GET", f"/video/{i}/file")
        self.assertEqual(file.headers["content-type"], "video/mp4")
        self.assertEqual(file.content[4:8], b"ftyp")
        self.assertIn(b"avc1", file.content)
        self.assertGreater(len(file.content), 1024)
        self.assertEqual(self.get("/overview")["videos"], 1)
        publish = {"kind": "publish", "video_id": i, "title": body["title"], "body": body["script"],
                   "accounts": channels + channels, "due": int(time.time())}
        ids = self.post("/jobs", publish)["ids"]
        self.assertEqual(len(ids), 2)
        self.post("/jobs/review", {"action": "approve", "ids": ids}, 400)
        self.post("/jobs/review", {"action": "complete", "ids": ids, "result": "待复核"}, 400)
        self.post("/jobs/review", {"action": "manual", "ids": ids})
        self.assertEqual({j["status"] for j in self.get("/jobs")}, {"manual"})
        self.post("/jobs/review", {"action": "complete", "ids": ids, "result": "本地测试登记，无外部操作"})
        jobs = self.get("/jobs")
        self.assertEqual({j["account"] for j in jobs}, set(channels))
        self.assertTrue(all(j["status"] == "completed" and j["tries"] == 0 for j in jobs))
        self.switch(self.sales)
        self.assertEqual(self.get("/video"), [])
        self.request("GET", f"/video/{i}/file", 403)
        self.post("/jobs", publish, 403)
        self.assertEqual(self.get("/jobs"), [])


if __name__ == "__main__":
    unittest.main()
