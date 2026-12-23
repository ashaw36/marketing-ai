"""Run locally with python -m unittest test_acquisition. All HTTP calls are mocked."""

import csv
import io
import json
import os
import unittest
import zipfile
from contextlib import closing
from unittest.mock import patch

import httpx
from openpyxl import Workbook

if __package__:
    from . import acquisition as aq
else:
    import acquisition as aq


def _workbook(rows):
    stream = io.BytesIO()
    with closing(Workbook()) as book:
        for values in rows:
            book.active.append(values)
        book.save(stream)
    return stream.getvalue()


class ImportTests(unittest.TestCase):
    def test_gbk_csv_aliases_and_untrusted_fields(self):
        text = '姓名,公司,手机号,所在城市,渠道,微信号,备注,已同意,owner\n朱总,春华,01012345678,成都,展会,zhu123,"意向, 询价",是,admin\n'
        rows = aq.parse_table(text.encode("gbk"), "leads.CSV")
        self.assertEqual(rows, [{
            "name": "朱总", "company": "春华", "phone": "01012345678",
            "city": "成都", "source": "展会", "channel_id": "zhu123", "note": "意向, 询价",
        }])

    def test_utf16_and_missing_fields(self):
        rows = aq.parse_table("company\tchannel_id\n星星工厂\t\n\t001\n".encode("utf-16"), "a.csv")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["name"], "")
        self.assertEqual(rows[0]["source"], "表格导入")
        self.assertEqual(rows[1]["channel_id"], "001")
        self.assertEqual(set(rows[1]), set(aq.COLUMNS))

    def test_real_xlsx_including_address_and_multicell_phone(self):
        rows = [["企业", "联系电话", "手机", "地址", "备注", "允许联系"],
                ["晨星", "028-10000000", 13800000000, "成都一环路", "上门咨询", "是"]]
        lead = aq.parse_table(_workbook(rows), "测试.xlsx")[0]
        self.assertEqual(lead["phone"], "028-10000000")
        for text in ("成都一环路", "上门咨询", "13800000000"):
            self.assertIn(text, lead["note"])
        self.assertNotIn("允许联系", lead)
        self.assertTrue(all(isinstance(v, str) for v in lead.values()))

    def test_malformed_files_not_silently_truncated(self):
        cases = [
            (b"broken", "test.xlsx"), (b"", "test.csv"),
            (b"invalid", "test.xls"), (b"x" * (aq.MAX_FILE + 1), "test.csv"),
            (b"name\nx,y", "a.csv"), (b'name\n"unfinished', "a.csv"),
            (b"name,city\n,nanjing", "a.csv"), (b"id,owner\nfake,admin", "a.csv"),
            (b"name\n" + b"x\n" * 1001, "a.csv"), (b"name," * 65, "a.csv"),
        ]
        for data, name in cases:
            with self.subTest(name=name, size=len(data)):
                with self.assertRaises(ValueError):
                    aq.parse_table(data, name)
        self.assertEqual(len(aq.parse_table(b"name\n" + b"x\n" * 1000, "1.csv")), 1000)

    def test_reject_formulas_and_compression_bomb(self):
        with self.assertRaisesRegex(ValueError, "公式"):
            aq.parse_table(_workbook([["联系人"], ["=1+1"]]), "公式.xlsx")
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as f:
            f.writestr("xl/workbook.xml", b"A" * (2 * 1024 * 1024))
        with self.assertRaisesRegex(ValueError, "压缩比例"):
            aq.parse_table(stream.getvalue(), "compressed.xlsx")

    def test_export_neutralizes_formula_cells_and_round_trips(self):
        row = dict(name="=1+1", company="－ABC", phone="+8613800000000", city="@成都",
                   source="第一行\n第二行", note='商品 A, "问价"', channel_id="-X")
        data = aq.export_csv([{**row, "consent": True, "private": "hidden"}])
        self.assertTrue(data.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"hidden", data)
        csv_row = list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))[1]
        for idx in (0, 1, 2, 3, 6):
            self.assertTrue(csv_row[idx].startswith("'"))
        self.assertEqual(aq.parse_table(data, "重导.csv"), [row])

    def test_comments_filter_contacts_and_unidentified(self):
        comments = (
            "张总：想询价，电话 138-0000-0000，加微信 abc_123。\n"
            "小李\t有售后吗\n@abc123：想拿样\n门店报价单有吗？"
        )
        rows = aq.parse_comments(comments, "询价，拿样 报价")
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["name"], "张总")
        self.assertEqual(rows[0]["channel_id"], "abc_123")
        self.assertEqual(rows[0]["phone"], "13800000000")
        self.assertEqual(rows[1]["channel_id"], "abc123")
        self.assertEqual(rows[2]["note"], "门店报价单有吗？")
        self.assertEqual(rows[2]["name"], "")
        self.assertEqual(aq.parse_comments("微信：wx123", "")[0]["channel_id"], "wx123")
        self.assertEqual(aq.parse_comments("张老板：太贵了", "便宜"), [])
        with self.assertRaises(ValueError):
            aq.parse_comments("有人吗\n" * 1001)


class SearchTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {
            "AMAP_KEY": "demo", "COMPANY_SEARCH_URL": "https://bridge.example/company",
            "COMPANY_SEARCH_TOKEN": "demo", "SOCIAL_SEARCH_URL": "https://bridge.example/comments",
            "SOCIAL_SEARCH_TOKEN": "demo",
        })
        env.start()
        self.addCleanup(env.stop)
        self.requests = []
        self.reply = {}
        self.status = 200

        def fake_request(request):
            self.requests.append(request)
            data = self.reply if isinstance(self.reply, bytes) else json.dumps(self.reply).encode()
            return httpx.Response(self.status, stream=httpx.ByteStream(data))

        mock = patch.object(aq.httpx, "HTTPTransport", side_effect=lambda **opts: httpx.MockTransport(fake_request))
        mock.start()
        self.addCleanup(mock.stop)

    def test_missing_credentials_do_not_request(self):
        for source, missing in [("amap", "AMAP_KEY"), ("company", "COMPANY_SEARCH_TOKEN"),
                                ("social", "SOCIAL_SEARCH_URL")]:
            os.environ.pop(missing)
            with self.assertRaisesRegex(RuntimeError, missing):
                aq.search(source, "", "关键词")
        self.assertEqual(self.requests, [])

    def test_invalid_arguments(self):
        for args in [("amap", "", "", 1), ("amap", "", "x", 11), ("company", "", "x", 0),
                     ("other", "", "x", 1), ("amap", "", "a"*81, 1), ("amap", "", "x", True)]:
            with self.assertRaises(ValueError):
                aq.search(*args)
        os.environ["SOCIAL_SEARCH_URL"] = "http://bridge.example"
        with self.assertRaisesRegex(RuntimeError, "HTTPS"):
            aq.search("social", "", "新线索")
        self.assertEqual(self.requests, [])

    def test_amap_v5(self):
        self.reply = {"status": "1", "pois": [
            {"name": "样例店铺", "cityname": "成都市", "adname": "青羊区", "address": "文创街",
             "business": {"tel": "028-10000000;028-20000000"}},
            {"name": "无电话门店", "cityname": "成都市", "business": [], "address": []},
        ]}
        result = aq.search("amap", "成都", "汽修", 2)
        self.assertEqual(str(self.requests[0].url).split("?")[0], "https://restapi.amap.com/v5/place/text")
        self.assertEqual(dict(self.requests[0].url.params), dict(
            key="demo", keywords="汽修", region="成都", city_limit="true",
            page_size="20", page_num="2", show_fields="business",
        ))
        self.assertEqual(result[0]["company"], "样例店铺")
        self.assertEqual(result[0]["phone"], "028-10000000")
        self.assertEqual(result[0]["source"], "高德地图")
        self.assertIn("青羊区文创街", result[0]["note"])
        self.assertIn("028-20000000", result[0]["note"])
        self.assertEqual(result[1]["phone"], "")

    def test_bridge_contract(self):
        self.reply = {"items": [{"name": "李女士", "phone": 13800000000, "consent": True}]}
        for source in ("social", "company"):
            result = aq.search(source, "成都", "食品")
            req = self.requests[-1]
            self.assertEqual(req.method, "POST")
            self.assertEqual(req.headers["Authorization"], "Bearer demo")
            self.assertEqual(json.loads(req.content), dict(region="成都", keyword="食品", page=1, page_size=20))
            self.assertNotIn("consent", result[0])
            self.assertEqual(result[0]["phone"], "13800000000")
            self.assertEqual(result[0]["source"], "授权社媒" if source == "social" else "企业查询")

    def test_provider_errors_redacted_no_redirects(self):
        for source, status, payload in (
            ("amap", 200, {"status": "0", "infocode": "10001", "info": "demo"}),
            ("company", 200, {"message": "demo"}), ("social", 200, {"items": [{"note": ["demo"]}]}),
            ("company", 301, b"demo"), ("company", 401, b"demo"),
            ("social", 200, b"demo" * aq.MAX_RESPONSE), ("amap", 200, b"demo"),
        ):
            self.status, self.reply = status, payload
            with self.assertRaises(RuntimeError) as cm:
                aq.search(source, "", "询价")
            self.assertNotIn("demo", str(cm.exception))
        self.assertEqual(len(self.requests), 7)


if __name__ == "__main__":
    unittest.main()
