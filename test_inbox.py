"""Website inquiry tests. All records and credentials live only in a temporary workspace."""
import importlib
import os
from pathlib import Path
import secrets
import sys
import tempfile
import unittest
from collections import defaultdict, deque
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient


class InboxTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = cls.enterClassContext(tempfile.TemporaryDirectory(prefix="flow-inbox-"))
        cls.base = Path(folder).resolve()
        cls.enterClassContext(patch.dict(os.environ, {
            "FLOW_DATA": folder, "FLOW_LOCAL": "0", "FLOW_WORKER": "0",
            "FLOW_HOSTS": "", "SETUP_CODE": "", "COOKIE_SECURE": "0",
            "AI_MODEL": "", "AI_API_KEY": "", "AI_BASE_URL": "", "AMAP_KEY": "",
            "COMPANY_SEARCH_URL": "", "COMPANY_SEARCH_TOKEN": "",
            "SOCIAL_SEARCH_URL": "", "SOCIAL_SEARCH_TOKEN": "",
            "DELIVERY_URL": "", "FLOW_WEBHOOK_SECRET": "", "CHAT_FRAME_ORIGIN": "",
            "PYTHON_DOTENV_DISABLED": "1",
        }))
        directory = str(Path(__file__).resolve().parent)
        if directory not in sys.path:
            sys.path.insert(0, directory)
            cls.addClassCleanup(sys.path.remove, directory)
        names = ("app", "inbox", "crm", "security", "studio", "delivery", "store", "local_model")
        imports = names + ("operations","amap","generations","wecom","contacts","sales_assist","crm_plus")
        imports += tuple('prospect projects publishing nurture nurture_twilio avatars geo services documents knowledge_policy presenter presenter_media presenter_provider planner planner_content planner_references remix browser_publish growth'.split())
        originals = {name:sys.modules.pop(name) for name in imports if name in sys.modules}

        def restore():
            for name in imports:
                sys.modules.pop(name, None)
            sys.modules.update(originals)

        cls.addClassCleanup(restore)
        cls.backend = importlib.import_module("app")
        cls.modules = [sys.modules[name] for name in names]
        if any(m.ROOT != cls.base for m in cls.modules):
            raise AssertionError("Test data roots must be isolated from existing workspaces")

    def setUp(self):
        folder = self.base / self._testMethodName
        self.enterContext(patch.dict(os.environ, {"FLOW_DATA":str(folder)}))
        for mod in self.modules:
            self.enterContext(patch.object(mod, "ROOT", folder))
        self.enterContext(patch.object(self.backend.security, "attempts", defaultdict(deque)))
        self.enterContext(patch.object(httpx.HTTPTransport, "handle_request",
                                       side_effect=AssertionError("External HTTP is disabled in this test")))
        self.staff = self.enterContext(TestClient(self.backend.app, headers={"X-Flow":"1"}))
        # Separate cookie stores, with a single application lifespan.
        self.visitor = TestClient(self.backend.app, headers={"X-Flow":"1"})
        self.addCleanup(self.visitor.close)
        self.check(self.staff.post("/api/setup", json={
            "name":"客服管理员", "password":secrets.token_urlsafe(18), "org":"隔离测试"
        }))

    def check(self, response, code=200):
        self.assertEqual(response.status_code, code, response.text)
        return response.json()

    def enable(self, enabled=True, code=200, client=None):
        return self.check((client or self.staff).put("/api/inbox", json={
            "enabled":enabled, "welcome":"欢迎咨询测试门店。"
        }), code)

    def docs(self, category="公开客服", title="门店营业时间", body="门店营业时间为早上九点至下午五点。"):
        return self.check(self.staff.post("/api/docs", json={
            "category":category,"title":title,"body":body
        }))["id"]

    def ask(self, text, token="", name="小林", consent=True, code=200):
        return self.check(self.visitor.post("/api/chat", json={"name":name,"text":text,"consent":consent},
                                            headers={"X-Visitor":token} if token else {}), code)

    def public(self, token="", code=200):
        return self.check(self.visitor.get("/api/chat", headers={"X-Visitor":token} if token else {}), code)

    def items(self, client=None):
        return self.check((client or self.staff).get("/api/inbox"))["items"]

    def test_disabled_by_default_consent_and_pause(self):
        self.assertFalse(self.public()["enabled"])
        self.assertNotIn("agent", self.public())
        self.ask("可以咨询吗？", code=403)
        self.assertEqual(self.items(), [])
        self.enable()
        self.assertEqual(self.public()["welcome"], "欢迎咨询测试门店。")
        self.ask("未同意", consent=False, code=400)
        self.ask("问"*1001, code=400)
        self.assertEqual(self.items(), [])
        thread = self.ask("转人工")
        lead_id = self.items()[0]["lead"]
        crm = self.check(self.staff.get(f"/api/leads/{lead_id}"))
        self.assertEqual(crm["lead"]["permission"], "待确认")
        self.assertEqual(crm["lead"]["source"], "官网咨询")
        self.assertTrue(any("未授予站外营销权限" in event["body"] for event in crm["events"]))
        self.enable(False)
        self.assertFalse(self.public()["enabled"])
        self.assertNotIn("messages", self.public(thread["token"]))
        self.ask("接着咨询", token=thread["token"], code=403)
        self.assertEqual(len(self.items()), 1)
        self.enable()
        self.assertEqual(self.public(thread["token"])["messages"], thread["messages"])

    def test_only_exact_public_category_is_visible(self):
        self.enable()
        for category in ("产品", "常见问题", "内部规定", "公开客服材料", "公开"):
            self.docs(category, "门店营业时间", "内部口令-不对外。门店营业时间为深夜十二点。")
        hidden = self.ask("门店营业时间是什么？")
        self.assertTrue(hidden["takeover"])
        self.assertNotIn("内部口令", str(hidden))
        self.assertNotIn("深夜十二点", str(hidden))
        published = self.docs()
        answer = self.ask("门店营业时间是什么？", name="小刘")
        self.assertFalse(answer["takeover"])
        self.assertEqual([m["role"] for m in answer["messages"]], ["visitor","ai"])
        self.assertIn("早上九点", answer["messages"][-1]["text"])
        self.assertNotIn("内部口令", str(answer))
        self.assertNotIn("深夜十二点", str(answer))
        self.check(self.staff.put(f"/api/docs/{published}", json={
            "category":"产品", "title":"门店营业时间", "body":"门店营业时间为早上九点。"
        }))
        no_longer_public = self.ask("门店营业时间", answer["token"])
        self.assertTrue(no_longer_public["takeover"])
        self.assertNotIn("早上九点", no_longer_public["messages"][-1]["text"])

    def test_takeover_staff_reply_and_return_to_auto(self):
        self.enable()
        self.docs()
        token = self.ask("门店几点营业？")["token"]
        item = self.items()[0]
        self.assertEqual(item["unread"], 1)
        route = "/api/inbox/"+str(item["id"])
        status = self.check(self.staff.get(route))
        self.assertFalse(status["takeover"])
        self.assertEqual(self.items()[0]["unread"], 0)
        self.check(self.staff.post(route, json={"text":"暂未接手"}), 400)
        handoff = self.ask("请转人工客服，想了解营业时间", token)
        self.assertTrue(handoff["takeover"])
        self.assertIn("接手", handoff["messages"][-1]["text"])
        self.assertEqual(self.ask("继续咨询", token)["messages"][-1]["role"], "visitor")
        self.check(self.staff.post(route, json={"text":"已接手，您方便周几到店？"}))
        messages = self.public(token)["messages"]
        self.assertEqual(messages[-1]["role"], "staff")
        self.assertIn("到店", messages[-1]["text"])
        customer = self.check(self.staff.get("/api/leads/"+str(item["lead"])))
        self.assertTrue(any(t["title"].startswith("待人工接待") for t in customer["tasks"]))
        self.assertTrue(any(e["kind"]=="已人工回复" for e in customer["events"]))
        self.check(self.staff.put(route, json={"takeover":False}))
        reply = self.ask("门店营业时间", token)
        self.assertFalse(reply["takeover"])
        self.assertIn("早上九点", reply["messages"][-1]["text"])
        self.check(self.staff.put(route, json={"takeover":True}))
        self.assertTrue(self.public(token)["takeover"])

    def test_visitor_threads_are_isolated(self):
        self.enable()
        a = self.ask("请转人工。咨询代号：红色窗帘")
        b = self.ask("请转人工。咨询代号：蓝色椅子")
        self.assertNotEqual(a["token"], b["token"])
        self.assertEqual(len(self.items()), 2)
        self.assertNotIn(a["token"], str(self.items()))
        self.assertNotIn("messages", self.public())
        self.assertNotIn("蓝色椅子", str(self.public(a["token"])))
        self.assertNotIn("红色窗帘", str(self.public(b["token"])))
        self.public("not-a-visitor-id", 401)
        self.ask("错误会话", token="not-a-visitor-id", code=401)
        self.assertEqual(len(self.items()), 2)
        self.check(self.visitor.get("/api/inbox"), 401)
        self.check(self.visitor.get("/api/inbox/1", headers={"X-Visitor":a["token"]}), 401)
        self.check(self.visitor.get("/api/leads/1"), 401)

    def test_crm_ownership_controls_staff_actions(self):
        self.enable()
        token = self.ask("请转人工")["token"]
        item = self.items()[0]
        route, crm = "/api/inbox/"+str(item["id"]), "/api/leads/"+str(item["lead"])
        login = {"name":"客服乙","password":secrets.token_urlsafe(18)}
        self.check(self.staff.post("/api/users", json={**login, "role":"sales"}))
        rep = TestClient(self.backend.app, headers={"X-Flow":"1"})
        self.addCleanup(rep.close)
        self.check(rep.post("/api/login", json=login))
        uid = self.check(rep.get("/api/session"))["user"]["id"]
        self.assertEqual(self.items(rep), [])
        self.enable(False, code=403, client=rep)
        self.check(rep.get(route), 403)
        self.check(rep.post(route,json={"text":"无权限"}), 403)
        self.check(rep.put(route,json={"takeover":False}), 403)
        self.check(rep.get(crm), 403)
        lead = self.check(self.staff.get(crm))["lead"]
        self.check(self.staff.put(crm, json={"owner":uid, "version":lead["version"]}))
        self.assertEqual([i["id"] for i in self.items(rep)], [item["id"]])
        self.check(rep.get(crm))
        self.check(rep.get(route))
        self.check(rep.post(route, json={"text":"已收到您的咨询。"}))
        self.assertEqual(self.public(token)["messages"][-1]["text"], "已收到您的咨询。")
        self.check(self.staff.delete(crm))
        self.assertEqual(self.items(), [])
        self.public(token, 401)


if __name__ == "__main__":
    unittest.main()
