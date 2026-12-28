"""Planning suggestions and explicit intent evidence. Never schedule or contact customers."""
import json
import os
import re
import unicodedata

from fastapi import HTTPException

import intelligence
from store import choice, clean, fail


MODES = ('keyword', 'benchmark', 'video', 'followers', 'own')
CHANNELS = ('amap', 'company', 'social')
CHAINS = (
    ('咖啡', '餐饮', ['烘焙工厂', '咖啡设备供应商'], ['咖啡店', '西餐厅', '烘焙店']),
    ('奶茶|餐饮|食材|餐厅|火锅|烘焙', '餐饮', ['食品加工厂', '冷链物流'], ['餐饮连锁', '餐厅', '酒店']),
    ('汽配|汽车配件|润滑油|轮胎|汽修|养车', '汽车服务', ['汽配制造厂', '区域经销商'], ['汽修厂', '汽车养护店', '车队']),
    ('包装|纸箱|印刷', '食品制造', ['原纸厂', '印刷耗材商'], ['食品厂', '电商仓库', '礼品公司']),
    ('电子元件|芯片|电路板', '电子制造', ['半导体厂', '元件代理商'], ['电子厂', '设备制造商', '家电厂']),
    ('自动化|机器人|数控|机床|模具|工业|机械|生产线', '制造业', ['控制系统供应商', '零部件厂'], ['机械加工厂', '制造企业', '系统集成商']),
    ('建材|门窗|装修|全屋|五金', '建筑装饰', ['材料加工厂', '五金供应商'], ['装修公司', '工程承包商', '建材门店']),
    ('软件|数字化|SaaS|CRM|营销系统|智能体', '', ['云服务商', '软件开发商'], ['连锁企业', '服务公司', '经销商']),
)


def word_list(values, count, size, required=False):
    if not isinstance(values, list) or len(values) > count or (required and not values):
        fail(f'请填写{"1 至 " if required else "不超过 "}{count} 项内容')
    return list(dict.fromkeys(clean(v, size, True) for v in values))


def brief(data):
    if not isinstance(data, dict):
        fail('请检查获客建议格式')
    if not data:
        return {}
    channels = word_list(data.get('channels'), 3, 20, True)
    return dict(upstream=word_list(data.get('upstream'), 6, 60, True),
                downstream=word_list(data.get('downstream'), 6, 60, True),
                channels=[choice(k, CHANNELS) for k in channels],
                origin=choice(clean(data.get('origin', 'local')), ('local', 'model')))


def _local(txt, region, industry, kind):
    if not region:
        match = re.search(r'北京|上海|广州|深圳|杭州|成都|重庆|武汉|南京|西安|苏州|东莞|佛山|长沙|郑州|天津|厦门|青岛|宁波|合肥|福州|珠海|无锡|济南|昆明|南宁|沈阳|大连|南昌|贵阳|哈尔滨', txt)
        if match:
            region = match[0]
    query = txt.replace(region, '') if region else txt
    parts = re.split(r'[\s、，,;；。！!？?和与或]+|以及|附近|意向|排除|面向|准备|需要|希望|采购|想买|提供|正在|有需求的|的', query)
    terms = []
    for token in parts:
        token = re.sub(r'^(?:请|帮我|我想|想要|想|寻找|找出|找|获取|筛选|一些|有|在|潜在|本地|市|做|对|关注|经营|要|拓展|开拓|一家|我们|我|卖|销售|主营)+', '', token)
        token = re.sub(r'(?:老板|负责人|客户|人群|人|用户|商家|企业|公司|名单|线索|商机|感兴趣|需求)$', '', token)
        if len(token) >= 2 and token[:32] not in terms:
            terms.append(token[:32])
    terms = terms or [txt[:32]]
    buyer, _, *intent = intelligence._sector(txt)
    upstream, downstream = [terms[0]+'供应商', terms[0]+'服务商'], [buyer, *terms[1:4]]
    for pattern, sector, suppliers, buyers in CHAINS:
        if re.search(pattern, txt, re.I):
            industry, upstream, downstream = industry or sector, suppliers, buyers
            break
    physical = re.search('店|馆|门市|餐厅|汽修|美容|健身|诊所|商超|便利|零售', txt + ''.join(downstream))
    channels = ['amap', 'company', 'social'] if physical else ['company', 'social']
    if re.search(r'评论|粉丝|社媒|短视频|抖音|快手|小红书|视频号', txt):
        channels.remove('social')
        channels.insert(0, 'social')
    extra = ['供应链', '商贸'] if kind == 'business' else [' 报价', ' 采购', ' 求推荐']
    # Use an explicitly named buyer before product names when handing off the
    # first term to a map lookup (e.g. coffee shops for a coffee machine).
    explicit = [w for w in downstream if w in txt]
    targets = [w for w in terms if re.search('店|厂|餐厅|门市|诊所|车队|商场|超市|酒店|连锁|经销商|汽修|烘焙', w)]
    keywords = list(dict.fromkeys(explicit + targets + terms[:4] + [w for w in downstream if w != buyer]
                                  + [terms[0]+s for s in extra]))[:6]
    return dict(origin='local', region=region, industry=industry, keywords=keywords,
                intent_words=list(dict.fromkeys(['多少钱', '报价', '采购', '求推荐', '预约', '咨询', *intent])),
                channels=channels, upstream=upstream, downstream=downstream)


def suggest(txt, region, industry, kind, use_model):
    local = _local(txt, region, industry, kind)
    if not use_model:
        return local
    if os.getenv('FLOW_PREVIEW') == '1':
        return dict(local, notice='预览环境只使用本机规则')
    prompt = ('为以下获客需求分析上下游，站在卖方角度找潜在采购方。只输出一个 JSON 对象。'
              'region 和 industry 分别为目标地区、下游行业字符串，未知留空。'
              'upstream 和 downstream 各为 1～6 个业态名，keywords 为 1～6 个下游检索词，'
              'intent_words 为 1～20 个潜在买家在评论区会说的短语，'
              'channels 从 amap（实体店）、company（企业）、social（社媒）中按适配度排序。'
              '以上列表均为字符串数组。只提供建议，不包含个人联系方式。')
    try:
        config = intelligence._config()
        if not config:
            return dict(local, notice='尚未配置模型，已使用本机规则')
        request = json.dumps(dict(need=txt, region=region, industry=industry, kind=kind), ensure_ascii=False)
        result = intelligence._request_model(config, 'keywords', request, {}, [], instruction=prompt)
        data = json.loads(re.sub(r'^\x60{3}(?:json)?\s*|\s*\x60{3}$', '', result.strip(), flags=re.I))
        if not isinstance(data, dict):
            raise ValueError
        return dict(brief({**data, 'origin': 'model'}),
                    region=region or clean(data.get('region'), 40) or local['region'],
                    industry=industry or clean(data.get('industry'), 80),
                    keywords=word_list(data.get('keywords'), 6, 80, True),
                    intent_words=word_list(data.get('intent_words'), 20, 40, True))
    except (RuntimeError, TypeError, KeyError, ValueError, HTTPException):
        return dict(local, notice='模型不可用或建议格式不符，已使用本机规则')


def normalize(text):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', text)).casefold()


def analyze(turns, kind, blocked, mode, words):
    if kind == 'business':
        return 0, '企业登记资料，待人工判断', False, []
    if kind == 'works':
        return 0, '作者发布内容，待核对实际需求', False, []
    if blocked or any(intelligence._STOP.search(normalize(t['text'])) for t in turns):
        return 0, '拒绝联系，不可转入客户', True, []
    if mode == 'followers':
        return 0, '关注不代表有采购需求或同意联系', False, []
    window = []
    for t in reversed(turns[-12:]):
        score, reason = intelligence.score_lead(t['text'])
        if score < 10:
            if not window:
                return score, reason, False, []
            break
        window.append(t['text'])
    score, reason = intelligence.score_lead('。'.join(reversed(window)))
    evidence = [normalize(t) for t in window]
    matched = [w for w in words if any(normalize(w) in t for t in evidence)]
    return score, f'近 {len(window)} 条 · {reason}', False, matched
