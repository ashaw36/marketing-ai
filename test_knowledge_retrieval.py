"""Offline checks for passage selection, citations and local-only material."""
import json
import os
import unittest
from unittest.mock import patch

if __package__:
    from .intelligence import generate
else:
    from intelligence import generate


def article(i, library, title, body):
    return dict(id=i, library=library, title=title, body=body)


class KnowledgeRetrievalTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, AI_MODEL="", AI_BASE_URL="", AI_API_KEY=""))
        self.post = self.enterContext(patch("httpx.Client.post"))

    def model(self, text):
        os.environ.update(AI_BASE_URL="http://127.0.0.1:11434/v1", AI_MODEL="test")
        self.post.return_value.json.return_value = {"choices": [{"message": {"content": text}}]}

    def test_faq_pairs_keep_question_and_answer_together(self):
        docs = [article(1, "faq", "常见咨询",
                        "客户常见问题：A21 多少钱？\n标准答案：基础款 900 元。\n"
                        "问：A21 多久发货？\n答：三个工作日内。\n"
                        "Q: B35 的报价是多少？ A: 每台 3900 元。\n"
                        "问题：C37 价格？\n标准答案：")]
        for prompt, wanted, rejected in (
            ("A21 价格", "900 元", ("3900", "发货", "C37")),
            ("Ａ２１ 交期多久", "三个工作日", ("900", "B35", "C37")),
            ("B35 多少钱", "3900 元", ("A21", "发货", "C37")),
        ):
            with self.subTest(prompt=prompt):
                result = generate("knowledge", prompt, docs, {})
                self.assertEqual(len(result["sources"]), 1)
                self.assertIn("[1] 常见咨询", result["text"])
                self.assertIn(wanted, result["sources"][0]["snippet"])
                self.assertFalse(any(other in result["text"] for other in rejected))
                sales = generate("sales", prompt, docs, {})["text"]
                self.assertIn(wanted, sales)
                self.assertNotIn("？", sales.split("。")[0])
        self.assertFalse(generate("knowledge", "C37 报价", docs, {})["sources"])

    def test_sku_and_subject_are_required_in_addition_to_price(self):
        docs = [
            article(1, "price", "A21、B35 价格", "A21 报价 900 元。B35 报价 3900 元。"),
            article(2, "product", "A21 产品规格", "A21 机身为铝合金。"),
            article(3, "case", "客户案例", "A21 帮助青山团队节省每周核算时间。"),
            article(4, "price", "A21 价格", "请保留收据。"),
        ]
        for question, wanted in (("A21 多少钱", 1), ("A21 规格", 2), ("A21 客户案例", 3)):
            with self.subTest(question=question):
                result = generate("knowledge", question, docs, {})
                self.assertEqual([s["id"] for s in result["sources"]], [wanted])
                self.assertNotIn("3900", result["text"])
        for unknown in ("C37 价格", "B35 案例", "A21 功耗", "A21 打折吗", "香蕉多少钱"):
            self.assertFalse(generate("knowledge", unknown, docs, {})["sources"], unknown)

    def test_chinese_product_names_and_unlabelled_faq(self):
        docs = [article(1, "faq", "礼包咨询", "青苹果礼包多少钱？每盒 79 元。\n"
                        "香梨礼包多少钱？每盒 39 元。")]
        result = generate("knowledge", "香梨礼包售价", docs, {})
        self.assertIn("39 元", result["text"])
        self.assertNotIn("79 元", result["text"])
        self.assertFalse(generate("knowledge", "香蕉礼包价格", docs, {})["sources"])

    def test_specific_aftercare_question_does_not_quote_adjacent_policies(self):
        docs = [article(1, "aftercare", "售后说明",
                        "问：A21 售后如何联系？答：提交工单。\n问：A21 质保期？答：一年。\n"
                        "问：A21 换货期限？答：七天。\n问：A21 退款周期？答：三个工作日。")]
        for query, value in (("A21 保修多久", "一年"), ("A21 换货", "七天"), ("A21 退费", "三个工作日")):
            answer = generate("knowledge", query, docs, {})
            self.assertEqual(len(answer["sources"]), 1)
            self.assertIn(value, answer["text"])

    def test_long_answer_and_adjacent_model_numbers(self):
        docs = [article(1, "faq", "产品报价", "Q1: A21 价格？\nA1: 899 元。" + "保养事项" * 100 +
                        "\nQ2: B36 价格？ A2: 1000 元。")]
        answer = generate("sales", "A21 价格", docs, {})
        self.assertIn("899 元", answer["text"])
        self.assertNotIn("A1:", answer["text"])
        self.assertLessEqual(len(answer["sources"][0]["snippet"]), 245)
        self.assertNotIn("1000 元", str(answer))
        docs[0]["body"] = "A21 报价 899 元，B36 报价 1000 元。"
        self.assertNotIn("899 元", str(generate("sales", "B36 价格", docs, {})))

    def test_unambiguous_sales_follow_up_only(self):
        docs = [article(1, "faq", "产品咨询", "问：B36 价格？ 答：1000 元。\n问：A21 价格？ 答：899 元。")]
        self.assertFalse(generate("sales", "多少钱", docs, {})["sources"])
        context = "客户此前的原话（仅作上下文）\nA21 交付时间\n我希望月底前收到货\n本次问题\n"
        follow_up = generate("sales", context + "价格如何？", docs, {})
        self.assertIn("899 元", follow_up["text"])
        self.assertNotIn("1000 元", str(follow_up))
        changed = generate("sales", context + "B36 报价？", docs, {"product": "A21"})
        self.assertIn("1000 元", changed["text"])
        self.assertNotIn("899 元", str(changed))

    def test_assistants_only_quote_the_applicable_library(self):
        docs = [
            article(1, "hiring", "销售顾问岗位", "销售顾问需具备商务谈判经验。"),
            article(2, "contract", "续约条款", "不接受自动续约，需双方书面确认。"),
            article(3, "policy", "销售顾问", "销售顾问的自动续约审批流程。"),
            article(4, "hiring", "财务岗位", "财务岗位需具备会计经验。"),
        ]
        self.model("不应调用")
        hr = generate("hr", "岗位：销售顾问\n简历：负责财务工作。", docs, {})
        self.assertEqual([s["id"] for s in hr["sources"]], [1])
        self.assertIn("暂无可自动摘取的经历", hr["text"])
        self.assertIn("[1] 销售顾问岗位", hr["text"])
        legal = generate("legal", "采购协议\n到期自动续约。", docs, {})
        self.assertEqual([s["id"] for s in legal["sources"]], [2])
        self.assertIn("第 2 行", legal["text"])
        self.assertIn("[1] 续约条款", legal["text"])
        self.assertIn("法律专业人士", legal["text"])
        for kind in ("legal", "hr"):
            result = generate(kind, "销售顾问", [], {}, local_only=True)
            self.assertFalse(result["sources"])
            self.assertNotIn("[1]", result["text"])
        self.post.assert_not_called()

    def test_private_matches_never_leave_local_process(self):
        self.model("不应调用")
        for lib in ("price", "hiring", "policy", "contract", "other", "custom"):
            result = generate("knowledge", "海棠项目", [article(1, lib, "海棠项目", "海棠项目内部参考。")], {})
            self.assertEqual(result["mode"], "local")
            self.assertEqual(len(result["sources"]), 1)
        blocked = [article(2, "blocked", "海棠项目", "禁止回答原文")]
        hidden = generate("knowledge", "海棠项目", blocked, {})
        self.assertFalse(hidden["sources"])
        self.assertNotIn("禁止回答原文", hidden["text"])
        self.post.assert_not_called()

    def test_public_citations_remain_separate_from_publishable_copy(self):
        docs = [article(1, "marketing", "海棠品牌定位", "海棠品牌定位为便捷食品。"),
                article(2, "blocked", "海棠品牌定位", "隐藏文字")]
        for kind in ("content", "campaign", "geo"):
            result = generate(kind, "海棠品牌定位", docs, {})
            self.assertEqual([s["id"] for s in result["sources"]], [1])
            self.assertNotIn("隐藏文字", result["text"])
            if kind == "content":
                self.assertEqual(result["text"].count("【"), 4)
        self.model("海棠品牌定位为便捷食品。[1]")
        result = generate("knowledge", "海棠品牌定位", docs, {})
        self.assertEqual(result["mode"], "model")
        payload = json.loads(self.post.call_args.kwargs["json"]["messages"][1]["content"])
        self.assertEqual([r["序号"] for r in payload["参考片段"]], [1])
        self.assertNotIn("隐藏文字", str(payload))

    def test_invalid_citation_or_unsupported_price_returns_excerpts(self):
        docs = [article(1, "faq", "产品报价", "A21 售价为 3900 元。")]
        for invalid in ("[2] A21 售价为 3900 元。", "[1] A21 仅售 900 元。", "[1] A21 免费。", "[1] B21 售价为 3900 元。"):
            self.model(invalid)
            result = generate("knowledge", "A21 价格", docs, {})
            self.assertEqual(result["mode"], "local")
            self.assertIn("3900 元", result["text"])
        self.model("A21 仅售 900 元。")
        self.assertEqual(generate("sales", "A21 价格", docs, {})["mode"], "local")


if __name__ == "__main__":
    unittest.main()
