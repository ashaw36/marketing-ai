import json
import os
import unittest
from unittest.mock import patch

import httpx

if __package__:
    from .intelligence import generate, score_lead
else:
    from intelligence import generate, score_lead


DOCS = [
    {"id": 1, "title": "产品报价", "body": "B35 型产品价格 3900 元。"},
    {"id": 2, "title": "A21 介绍", "body": "A21 的报价是 900 元。款项确认后 10 个工作日内发货。"},
    {"id": 3, "title": "门店", "body": "门店位于上海市静安区。"},
]


class IntelligenceTest(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"AI_MODEL": "", "AI_BASE_URL": "", "AI_API_KEY": ""})
        env.start()
        self.addCleanup(env.stop)

    def test_intent(self):
        self.assertGreaterEqual(score_lead("尽快给个报价，明天下单")[0], 70)
        self.assertEqual(score_lead("之前问过报价，请不要再联系了")[0], 0)
        self.assertEqual(score_lead("退 订")[0], 0)
        self.assertLess(score_lead("买过了，不考虑下单了")[0], 40)
        self.assertEqual(score_lead("报价") , score_lead("报价 报价 报价"))
        self.assertLessEqual(score_lead("明天下单100件，赶紧联系我安排付款，先寄样")[0], 100)

    def test_local_all(self):
        prompts = {
            "benchmark": "对标字幕：装修选材料前先看这里，三种细节告诉你怎么选。",
            "geo": "A21 户外设备", "keywords": "帮我找东莞的注塑工厂",
            "sales": "A21 多少钱？", "knowledge": "地址在哪？",
            "campaign": "老客户回访，续费提醒", "hr": "岗位：销售经理",
            "legal": "第九条：自动续约一年。", "call": "客户：能否明天联系我？",
            "content": "产品：自动化设备",
        }
        for kind, prompt in prompts.items():
            with self.subTest(kind=kind):
                result = generate(kind, prompt, DOCS, {})
                self.assertEqual(set(result), {"text", "sources", "model", "mode"})
                self.assertEqual(result["mode"], "local")
                self.assertTrue(result["text"])
                for item in result["sources"]:
                    self.assertEqual(set(item), {"id", "title", "snippet"})

    def test_qa(self):
        answer = generate("sales", "A21 交期多久？", DOCS, {})
        self.assertIn("发货", answer["text"])
        self.assertNotIn("报价", answer["text"])
        self.assertEqual(answer["sources"][0]["id"], 2)
        self.assertEqual(generate("sales", "C27 有报价吗？", DOCS, {})["sources"], [])
        self.assertEqual(generate("knowledge", "A21 的退货流程？", DOCS, {})["sources"], [])
        self.assertIn("静安", generate("knowledge", "地址在哪？", DOCS, {})["text"])
        self.assertIn("核实", generate("sales", "能打折吗？", [], {})["text"])
        docs = [{"id": 4, "title": "长文档", "body": "测试无关内容" * 100 + "延长保修至两年。"}]
        self.assertIn("两年", generate("knowledge", "质保政策如何？", docs, {})["text"])

    def test_content(self):
        video = generate("content", "介绍成都工厂", [], {"product": "五金加工", "platform": "抖音"})
        text = video["text"]
        self.assertEqual([s for s in text.splitlines() if s.startswith("【")], ["【标题】", "【口播】", "【分镜】", "【发布文案】"])
        self.assertIn("五金加工", text)
        self.assertIn("抖音", text)
        self.assertNotIn("小红书", text)
        self.assertIn("打样", text)

    def test_review_line_numbers(self):
        result = generate("legal", "合作开发协议\n\n乙方赔偿全部损失。\n到期自动续约。", DOCS, {})
        self.assertIn("第 3 行", result["text"])
        self.assertIn("第 4 行", result["text"])
        self.assertIn("法律专业人士", result["text"])
        self.assertEqual(result["sources"], [])

    def test_job_and_call(self):
        review = generate("hr", "岗位：销售和数据分析\n简历：女，年龄28岁。负责过销售，参与文案创作。", [], {})
        self.assertIn("数据分析", review["text"])
        self.assertNotIn("年龄", review["text"])
        call = generate("call", "销售：建议下单10台。\n客户：有点贵，不要再联系了。", [], {})
        self.assertIn("停止触达", call["text"])
        self.assertNotIn("明确采购", call["text"])

    def test_prompt_errors(self):
        for kind, value in [("unknown", "a"), ("legal", " "), ("hr", "文" * 100001)]:
            with self.assertRaises(ValueError):
                generate(kind, value, [], {})

    @patch("httpx.Client.post")
    def test_model(self, post):
        os.environ.update(AI_BASE_URL="http://127.0.0.1:11434/v1/", AI_MODEL="local-model")
        response = post.return_value
        response.json.return_value = {"choices": [{"message": {"content": "【标题】应用\n【口播】讲解\n【分镜】画面\n【发布文案】产品"}}]}
        result = generate("content", "显示 A21 的价格", DOCS, {"AI_BASE_URL": "https://invalid/"})
        self.assertEqual(result["mode"], "model")
        self.assertIn("【口播】\n讲解", result["text"])
        self.assertEqual(post.call_args.args[0], "http://127.0.0.1:11434/v1/chat/completions")
        request_data = json.loads(post.call_args.kwargs["json"]["messages"][1]["content"])
        self.assertEqual(len(request_data["参考片段"]), 1)
        self.assertNotIn("AI_BASE_URL", request_data["选项"])
        response.json.return_value = {"choices": [{"message": {"content": "价格只要 2999 元，全年免费。"}}]}
        self.assertEqual(generate("sales", "A21 价格", DOCS, {})["mode"], "local")
        self.assertEqual(generate("knowledge", "A21 价格", DOCS, {})["mode"], "local")
        with self.assertRaises(RuntimeError):
            generate("content", "标题", [], {})
        response.json.return_value = {"choices": [{"message": {"content": "依据 [1]，A21 的报价是 900 元。"}}]}
        self.assertEqual(generate("knowledge", "A21 价格", DOCS, {})["mode"], "model")

    @patch("httpx.Client.post")
    def test_no_request_for_unavailable_source(self, post):
        os.environ.update(AI_BASE_URL="https://invalid.example/v1", AI_MODEL="ai", AI_API_KEY="dont_print")
        self.assertIn("没有读取链接", generate("benchmark", "https://example.org/video/9", [], {})["text"])
        self.assertEqual(generate("sales", "我想退订", DOCS, {})["mode"], "local")
        self.assertEqual(generate("knowledge", "不相关活动", DOCS, {})["mode"], "local")
        post.assert_not_called()

    @patch("httpx.Client.post")
    def test_model_failure_and_key_redaction(self, post):
        os.environ.update(AI_BASE_URL="http://remote.example/v1", AI_MODEL="ai", AI_API_KEY="dont_print")
        with self.assertRaises(ValueError):
            generate("hr", "软件研发", [], {})
        post.assert_not_called()
        os.environ["AI_BASE_URL"] = "https://remote.example/v1"
        post.side_effect = httpx.ConnectError("dont_print")
        with self.assertRaises(RuntimeError) as caught:
            generate("hr", "软件研发", [], {})
        self.assertNotIn("dont_print", str(caught.exception))
        self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer dont_print")


if __name__ == "__main__":
    unittest.main()
