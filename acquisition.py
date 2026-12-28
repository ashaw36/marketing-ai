"""Authorized lead discovery, import and CSV export.

AMAP_KEY is a Web Service key for https://lbs.amap.com/api/webservice/guide/api-advanced/newpoisearch
COMPANY_SEARCH_URL and SOCIAL_SEARCH_URL are operator-controlled HTTPS bridges.
Each requires its corresponding *_SEARCH_TOKEN. These are not vendor credentials.
POST application/json, Authorization: Bearer <token>
    {"region": "成都", "keyword": "汽修", "page": 1, "page_size": 20}
200 application/json
    {"items": [{"company": "示例门店", "city": "成都", "note": "门店地址"}]}
Items use the seven optional string fields in COLUMNS. Use note for an address
or original comment and channel_id for an account identifier. Consent, trust
level and ownership are never imported. No function here contacts a prospect.
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import unicodedata
import zipfile
from contextlib import closing

import httpx
from openpyxl import load_workbook


MAX_FILE = 5 * 1024 * 1024
MAX_ROWS = 1000
MAX_COLS = 64
PAGE_SIZE = 20
MAX_RESPONSE = 1024 * 1024
COLUMNS = {
    "name": ("联系人", "联系人姓名", "客户姓名", "客户名称", "姓名", "称呼", "昵称", "客户", "用户名", "contact"),
    "company": ("企业名称", "企业", "公司名称", "公司", "单位名称", "单位", "店铺", "门店", "门店名称", "商户名称", "organization"),
    "phone": ("联系电话", "电话", "号码", "联系方式", "手机", "手机号", "手机号码", "电话号码", "联系方式(手机)", "mobile", "tel"),
    "city": ("城市", "所在城市", "地区", "区域", "省市", "所在地", "region"),
    "source": ("来源", "客户来源", "线索来源", "渠道", "来源渠道", "平台", "广告渠道", "投放平台", "广告计划名称"),
    "note": ("备注", "评论", "评论内容", "评论原文", "内容", "地址", "需求", "详细地址", "说明", "comment", "address", "notes", "表单留言", "客户留言", "咨询内容"),
    "channel_id": ("社媒账号", "社媒帐号", "社交账号", "微信", "微信号", "企业微信", "抖音号", "账号", "用户ID", "wechat", "account"),
}
_SOURCES = {"amap": "高德地图", "company": "企业查询", "social": "授权社媒"}
_CONTROLS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


class _TableError(ValueError):
    """A validation message safe to show, unlike underlying parser exceptions."""


def _text(value) -> str:
    if value is None or value == []:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, (dict, list, tuple, bool)):
        raise ValueError("字段需为文本或数字")
    return _CONTROLS.sub("", str(value)).strip().strip("\ufeff").strip()


def _lead(values: dict, default_source: str) -> dict:
    lead = {field: _text(values.get(field)) for field in COLUMNS}
    lead["source"] = lead["source"] or default_source
    if not any(lead[k] for k in ("name", "company", "channel_id", "phone", "note")):
        raise ValueError("请提供联系人、企业、电话、社媒账号或备注")
    return lead


def _query(method: str, url: str, label: str, **options) -> dict:
    # AMap mandates a query-string key. Use the transport directly so the
    # high-level client's INFO log cannot include the credential-bearing URL.
    try:
        request = httpx.Request(
            method, url, extensions={"timeout": httpx.Timeout(12, connect=5).as_dict()}, **options
        )
        request.headers["Accept"] = "application/json"
        request.headers["Accept-Encoding"] = "identity"
        with httpx.HTTPTransport(trust_env=False) as transport:
            # No credential forwarding on redirects. Bound the response before decoding.
            with closing(transport.handle_request(request)) as response:
                if response.status_code in (401, 403):
                    raise RuntimeError(f"{label}授权失败，请管理员检查服务开通状态和凭证")
                if response.status_code == 429:
                    raise RuntimeError(f"{label}查询额度不足或请求过于频繁，请稍后再试")
                if response.status_code != 200:
                    raise RuntimeError(f"{label}服务异常（HTTP {response.status_code}），请联系管理员")
                body = bytearray()
                for chunk in response.iter_raw():
                    if len(body) + len(chunk) > MAX_RESPONSE:
                        raise RuntimeError(f"{label}返回内容过大，请缩小搜索范围")
                    body.extend(chunk)
        result = json.loads(body)
        if not isinstance(result, dict):
            raise ValueError
        return result
    except httpx.TimeoutException:
        raise RuntimeError(f"{label}查询超时，请稍后重试") from None
    except (httpx.HTTPError, OSError):
        raise RuntimeError(f"{label}暂时无法连接，请检查网络和服务设置") from None
    except (ValueError, httpx.InvalidURL, RecursionError):
        raise RuntimeError(f"{label}配置或返回内容格式有误，请联系管理员") from None


def _amap_item(item: dict) -> dict:
    business = item.get("business")
    contact = (business.get("tel") if isinstance(business, dict) else None) or item.get("tel")
    numbers = [n.strip() for n in re.split(r"[;,；，]", _text(contact)) if n.strip()]
    address = _text(item.get("address"))
    district = _text(item.get("adname"))
    if district and not address.startswith(district):
        address = district + address
    if len(numbers) > 1:
        address = (address + "\n其他电话：" + "、".join(numbers[1:])).strip()
    return {
        "company": item.get("name"),
        "phone": numbers[0] if numbers else "",
        "city": item.get("cityname"),
        "note": address,
    }


def search(source: str, region: str, keyword: str, page: int = 1, *, industry: str = "") -> list[dict]:
    """Search one explicitly requested page. No third-party request without credentials."""
    if source not in _SOURCES:
        raise ValueError("请选择高德地图、企业查询或授权社媒")
    region, keyword = _text(region), _text(keyword)
    max_keyword, max_page = (80, 10) if source == "amap" else (200, 100)
    if not keyword or len(keyword) > max_keyword:
        raise ValueError(f"请输入 1～{max_keyword} 个字符的关键词")
    if len(region) > 80:
        raise ValueError("地区不能超过 80 个字符")
    if type(page) is not int or not 1 <= page <= max_page:
        raise ValueError(f"页码应在 1～{max_page} 之间")
    label = _SOURCES[source]
    if source == "amap":
        key = os.getenv("AMAP_KEY", "").strip()
        if not key:
            raise RuntimeError("未配置高德 Web 服务密钥 AMAP_KEY，可先导入表格")
        params = dict(key=key, keywords=keyword, page_size=PAGE_SIZE, page_num=page, show_fields="business")
        if region:
            params.update(region=region, city_limit="true")
        payload = _query("GET", "https://restapi.amap.com/v5/place/text", label, params=params)
        if str(payload.get("status")) != "1":
            code = str(payload.get("infocode", ""))
            suffix = f"（代码 {code}）" if re.fullmatch("[0-9]{5}", code) else ""
            tip = {
                "10001": "请检查高德 Web 服务密钥", "10002": "当前密钥未开通该服务",
                "10003": "今日调用额度已用完", "10004": "请求过于频繁，请稍后再试",
                "10005": "请检查服务器的 IP 授权", "10009": "请使用 Web 服务类型的密钥",
                "10021": "请求过于频繁，请稍后再试", "10044": "当前接口调用额度已用完",
            }.get(code, "请检查服务密钥、授权及额度")
            raise RuntimeError(f"高德地图查询失败{suffix}，{tip}")
        items = payload.get("pois")
    else:
        prefix = source.upper() + "_SEARCH"
        url = os.getenv(prefix + "_URL", "").strip()
        token = os.getenv(prefix + "_TOKEN", "").strip()
        if not url or not token:
            raise RuntimeError(f"尚未接入{label}，请管理员配置 {prefix}_URL 和 {prefix}_TOKEN")
        try:
            target = httpx.URL(url)
        except httpx.InvalidURL:
            raise RuntimeError(f"{label}接口地址格式不正确") from None
        if target.scheme != "https" or not target.host or target.userinfo or target.fragment:
            raise RuntimeError(f"{label}需配置有效的 HTTPS 接口地址")
        query = {"region": region, "keyword": keyword, "page": page, "page_size": PAGE_SIZE}
        if source == "company" and industry:
            query["industry"] = _text(industry)
            if not 1 <= len(query["industry"]) <= 80:
                raise ValueError("请输入 1～80 个字符的行业")
        payload = _query(
            "POST", url, label, headers={"Authorization": "Bearer " + token},
            json=query,
        )
        items = payload.get("items")
    if not isinstance(items, list) or len(items) > PAGE_SIZE or not all(isinstance(x, dict) for x in items):
        raise RuntimeError(f"{label}返回格式有误，每页应为最多 {PAGE_SIZE} 条线索的列表")
    try:
        rows = [_lead(_amap_item(item) if source == "amap" else item, label) for item in items]
        if source == "company":
            for row, item in zip(rows, items):
                if type(item.get("can_export")) is bool:
                    row["can_export"] = item["can_export"]
        return rows
    except ValueError:
        raise RuntimeError(f"{label}包含格式不正确的线索，请检查接口返回字段") from None


def _heading(value: str) -> str:
    return re.sub(r"[\s_\-*＊]+", "", unicodedata.normalize("NFKC", value)).casefold()


_ALIASES = {_heading(h): f for f, synonyms in COLUMNS.items() for h in (f, *synonyms)}


def _risky(cell: str) -> bool:
    stripped = unicodedata.normalize("NFKC", cell).lstrip(" \r\t\n\ufeff\u200b")
    return stripped.startswith(("=", "+", "-", "@"))


def _csv_rows(data: bytes):
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = data.decode("utf-16")
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("gb18030")
    if "\x00" in text:
        raise ValueError("文件包含无效内容，请另存为 UTF-8 CSV")
    header = next((line for line in io.StringIO(text) if line.strip()), "")
    delimiter = max((",", "\t", ";"), key=header.count)
    for row in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True):
        # Reverse the text prefix used by our own CSV exporter.
        yield [v[1:] if v.startswith("'") and _risky(v[1:]) else v for v in row]


def _check_archive(data: bytes):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        members = archive.infolist()
        if len(members) > 300 or sum(m.file_size for m in members) > 24 * 1024 * 1024:
            raise _TableError("Excel 文件解压后过大，请拆分或另存为 CSV")
        if "xl/workbook.xml" not in archive.namelist():
            raise _TableError("未找到 Excel 工作簿，请确认是 .xlsx 格式")
        for item in members:
            if item.flag_bits & 1 or item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                raise _TableError("不支持加密或特殊压缩格式的 Excel，请另存为标准 .xlsx")
            if item.file_size > max(1024 * 1024, item.compress_size * 200):
                raise _TableError("Excel 文件压缩比例异常，请另存为 CSV")
            if item.filename.casefold().endswith((".xml", ".rels")):
                xml = archive.read(item).replace(b"\x00", b"").lower()
                if b"<!doctype" in xml or b"<!entity" in xml:
                    raise _TableError("不支持带有外部文档声明的工作簿")


def _sheet_rows(sheet):
    if (sheet.max_column or 0) > MAX_COLS or (sheet.max_row or 0) > MAX_ROWS + 1:
        raise _TableError(f"首张工作表最多 {MAX_ROWS} 行数据、{MAX_COLS} 列，请清理多余空行和列")
    # Do not rely on the dimensions asserted by the uploader.
    sheet.reset_dimensions()
    for row in sheet.iter_rows():
        if any(c.data_type in ("f", "e") for c in row):
            raise _TableError("Excel 含公式或错误单元格，请粘贴为纯值后重新导入")
        yield [cell.value for cell in row]


def _map_rows(rows) -> list[dict]:
    output = []
    columns = None
    for line, row in enumerate(rows, 1):
        if len(row) > MAX_COLS:
            raise _TableError(f"文件最多支持 {MAX_COLS} 列")
        if not any(v is not None and str(v).strip() for v in row):
            continue
        if columns is None:
            columns = [_ALIASES.get(_heading(_text(v))) for v in row]
            if not set(columns).intersection(("company", "name", "phone", "note", "channel_id")):
                raise _TableError("首行需有表头，如联系人、企业名称、联系电话、城市、来源、备注、社媒账号")
            continue
        if len(output) >= MAX_ROWS:
            raise _TableError(f"单次最多导入 {MAX_ROWS} 条线索，请拆分文件")
        values = {}
        if len(row) > len(columns) and any(_text(v) for v in row[len(columns):]):
            raise _TableError(f"第 {line} 行列数多于表头，请检查分隔符或多余列")
        for key, value in zip(columns, row):
            if key is None or not (text := _text(value)):
                continue
            if key not in values:
                values[key] = text
            elif values[key] != text:
                extra = text if key == "note" else f"其他{COLUMNS[key][0]}：{text}"
                values["note"] = (values.get("note", "") + "\n" + extra).strip()
        try:
            output.append(_lead(values, "表格导入"))
        except ValueError as exc:
            raise _TableError(f"第 {line} 行：{exc}") from None
    if not output:
        raise _TableError("文件没有可导入的数据，请检查首张工作表和表头")
    return output


def parse_table(data: bytes, filename: str) -> list[dict]:
    """Accept a UTF-8/GB18030 CSV or the first sheet of a standard XLSX file."""
    if not data or len(data) > MAX_FILE:
        raise ValueError("文件不能为空，大小不能超过 5 MB")
    if filename.lower().endswith(".csv"):
        try:
            return _map_rows(_csv_rows(data))
        except (UnicodeError, csv.Error):
            raise ValueError("CSV 格式或编码异常，请另存为 UTF-8 CSV 后重试") from None
    if not filename.lower().endswith(".xlsx"):
        raise ValueError("只支持 .xlsx 或 .csv 文件，请另存后重试")
    try:
        _check_archive(data)
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=False, keep_links=False)
        with closing(book):
            return _map_rows(_sheet_rows(book.worksheets[0]))
    except _TableError:
        raise
    except Exception:
        # Invalid ZIP, broken OOXML relations, shared-string and schema failures.
        raise ValueError("Excel 文件损坏或格式不兼容，请另存为 .xlsx 或 CSV") from None


_PHONE = re.compile(r"(?<!\d)(?:(?:\+?86[- ]?)?1[3-9]\d[- ]?\d{4}[- ]?\d{4}|0\d{2,3}[- ]?\d{7,8})(?!\d)")
_ACCOUNT = re.compile(
    r"(?<![a-z0-9_])(?:(?:微\s*信|v\s*信|vx|wx(?!id_)|wechat|weixin)"
    r"\s*(?:(?:号码?|账号|帐号|id)\s*)?(?:(?:是|为|叫|is\b)\s*)?(?:[:：=]\s*)?|(?=wxid_))"
    r"([a-z0-9][a-z0-9_.-]{4,31})\b", re.I | re.ASCII)


def parse_comments(text: str, keyword: str = "") -> list[dict]:
    """One comment per line. Author and tab/colon are optional. Match any literal keyword."""
    if not text.strip() or len(text) > 500_000:
        raise ValueError("请粘贴评论，每次最多 50 万字符")
    if len(keyword) > 200:
        raise ValueError("筛选关键词不能超过 200 字")
    tokens = [k.casefold() for k in re.split(r"[\s,，、;；|]+", keyword) if k]
    leads = []
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if len(lines) > MAX_ROWS:
        raise ValueError(f"单次最多导入 {MAX_ROWS} 条评论")
    for raw in lines:
        name, body = "", raw
        match = re.match(r"^([^\t：:\r\n]{1,48})[\t：:]\s*(.+)$", raw)
        if match and not re.search(r"(电话|手机|微信号?|vx|wechat|https?)$", match[1].strip(), re.I):
            name, body = match[1].strip(), match[2].strip()
        if tokens and not any(token in body.casefold() for token in tokens):
            continue
        normalized = unicodedata.normalize("NFKC", body)
        phone = _PHONE.search(normalized)
        account = _ACCOUNT.search(normalized)
        leads.append(_lead({
            "name": name, "note": body,
            "phone": re.sub(r"[- ]", "", phone[0]) if phone else "",
            "channel_id": account[1] if account else (name[1:] if name.startswith("@") else ""),
        }, "社媒评论"))
    return leads


def export_csv(rows: list[dict]) -> bytes:
    """Only export the allowlisted columns; neutralize Excel formula prefixes."""
    output = io.StringIO(newline="")
    writer = csv.writer(output, quoting=csv.QUOTE_ALL)
    writer.writerow(synonyms[0] for synonyms in COLUMNS.values())
    for row in rows:
        values = [_text(row.get(field)) for field in COLUMNS]
        writer.writerow("'" + v if _risky(v) else v for v in values)
    return output.getvalue().encode("utf-8-sig")
