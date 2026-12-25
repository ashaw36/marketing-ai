"""Evidence from user samples, optional public share pages, or a trusted parser."""
from collections import Counter
from datetime import date
from html.parser import HTMLParser
import json
import os
import re
from urllib.parse import urljoin, urlsplit

import httpx

import projects
from store import clean, choice, fail, number

# Use specific share/page hosts only. We never send cookies, credentials, or
# per-user headers, run scripts, or follow a redirect to an arbitrary host.
PAGES = {'v.douyin.com','www.douyin.com','douyin.com','www.iesdouyin.com',
         'www.xiaohongshu.com','xiaohongshu.com','xhslink.com','www.xhslink.com',
         'v.kuaishou.com','www.kuaishou.com','kuaishou.com','channels.weixin.qq.com',
         'mp.weixin.qq.com'}
FOLLOW = {301,302,303,307,308}


def public_url(value):
    raw = clean(value, 1500, True)
    try:
        uri = urlsplit(raw)
        ok = (uri.scheme == 'https' and uri.hostname in PAGES and uri.port in (None,443)
              and not uri.username and not uri.password and '\\' not in raw
              and not re.search(r'\s|[\x00-\x1f]',raw))
    except ValueError:
        ok = False
    if not ok:
        fail('请填写抖音、小红书、快手或视频号的 HTTPS 分享链接，也可直接上传授权作品。')
    return raw


def enabled():
    return os.getenv('FLOW_PREVIEW')!='1' and os.getenv('FLOW_WORKER','1')!='0'


def adapter():
    return enabled() and bool(os.getenv('PLANNER_REFERENCE_URL') and os.getenv('PLANNER_REFERENCE_TOKEN'))


class Metadata(HTMLParser):
    def __init__(self):
        super().__init__()
        self.values = {}
        self.title = False

    def handle_starttag(self, tag, attrs):
        if tag == 'title':
            self.title = True
        if tag == 'meta':
            data = dict(attrs)
            field = (data.get('property') or data.get('name') or '').lower()
            if field in ('og:title','og:description','description','og:video:duration'):
                self.values[field] = (data.get('content') or '').strip()[:800]

    def handle_endtag(self, tag):
        if tag == 'title':
            self.title = False

    def handle_data(self, data):
        if self.title:
            self.values['title'] = data.strip()[:200]


def read_limited(response):
    data = bytearray()
    for part in response.iter_bytes(32768):
        data.extend(part)
        if len(data)>1024**2:
            fail('参考页过大，请上传已授权视频或粘贴作品信息。')
    return bytes(data)


def fetch(kind, url, name):
    if not enabled():
        fail('当前空间关闭外部读取，请提供视频、口播文字或作品样本。')
    try:
        with httpx.Client(timeout=httpx.Timeout(12,connect=6),trust_env=False,follow_redirects=False) as client:
            if adapter():
                endpoint = os.environ['PLANNER_REFERENCE_URL']
                uri = urlsplit(endpoint)
                if uri.scheme!='https' or not uri.hostname or uri.username or uri.password or uri.fragment or uri.query:
                    fail('授权解析地址配置有误，请联系管理员。')
                token = os.environ['PLANNER_REFERENCE_TOKEN']
                with client.stream('POST',endpoint,headers={'Authorization':'Bearer '+token},
                                   json={'kind':kind,'url':url,'account':name}) as r:
                    r.raise_for_status()
                    raw = read_limited(r).decode('utf8')
                    if len(token)>=8 and token in raw:
                        fail('授权服务返回的内容无效。')
                    result = json.loads(raw)
                    if not isinstance(result,dict):
                        fail('授权服务未返回作品信息。')
                    validated={}
                    for field,limit in (('title',200),('description',1000),('transcript',10000),
                                        ('comments',5000),('account',120)):
                        value=result.get(field,'')
                        if not isinstance(value,str):
                            fail('授权服务返回的文本格式有误。')
                        validated[field]=clean(value,limit)
                    if result.get('seconds') not in (None,''):
                        validated['seconds']=number(result['seconds'],1,86400)
                    samples=result.get('samples',[])
                    if not isinstance(samples,list) or len(samples)>100 or any(not isinstance(x,(dict,str)) for x in samples):
                        fail('授权服务返回的作品样本格式有误。')
                    validated['samples']=samples
                    return validated,'授权解析接口'
            if not url:
                fail('按账号查询需配置授权解析接口。也可直接填写作品样本。')
            for _ in range(4):
                with client.stream('GET',public_url(url),headers={'Accept':'text/html'}) as r:
                    if r.status_code in FOLLOW:
                        url = urljoin(url,r.headers.get('location',''))
                        continue
                    r.raise_for_status()
                    if 'text/html' not in r.headers.get('content-type','').lower():
                        fail('参考链接未提供公开页面，请上传获授权的视频。')
                    info = Metadata()
                    info.feed(read_limited(r).decode('utf-8','replace'))
                    meta = info.values
                    title = (meta.get('og:title') or meta.get('title') or '')[:180]
                    desc = meta.get('og:description') or meta.get('description') or ''
                    duration = meta.get('og:video:duration','')
                    if (not title and not desc) or re.search('验证码|安全验证|请登录|登录后|captcha|访问受限',title+desc,re.I):
                        fail('公开页面没有可用信息。请补充授权作品或导出样本，不会尝试登录。')
                    return dict(title=title,description=desc,seconds=duration if re.fullmatch(r'\d{1,5}',duration) else ''),'公开页标题与简介'
    except (httpx.HTTPError,ValueError,UnicodeError):
        fail('读取失败，请检查链接与权限，或提供已授权作品或导出样本。',502)
    fail('分享链接跳转过多，请粘贴作品页链接或上传原文件。')


def samples(raw):
    rows=[]
    if not isinstance(raw,list) or len(raw)>100:
        fail('每次最多分析 100 条作品样本。')
    for obj in raw:
        if isinstance(obj,str):
            parts=[x.strip() for x in obj.split('|')]
            if len(parts)>5:
                fail('请按 标题 | 秒数 | 发布日期 | 互动量 | 出镜方式 的顺序填写。')
            obj=dict(zip(('title','seconds','date','engagement','face'),parts))
        if not isinstance(obj,dict):
            fail('作品样本格式有误。')
        day=clean(obj.get('date'),10)
        if day:
            try:
                day=date.fromisoformat(day).isoformat()
            except ValueError:
                fail('日期请填写为 2026-06-01 这样的格式。')
        rows.append(dict(title=clean(obj.get('title'),200,True),date=day,
                         seconds=number(obj['seconds'],1,86400) if obj.get('seconds') else None,
                         engagement=number(obj['engagement'],0) if obj.get('engagement') not in ('',None) else None,
                         face=clean(obj.get('face'),40)))
    return rows


NEEDS = [('价格预算','价格|费用|多少钱|报价|贵|成本|预算'),('交付时间','时间|发货|预约|交付|多久|几天'),
         ('购买方式','怎么买|在哪|地址|门店|链接|购买|下单|联系'),('适用条件','能否|可不可以|适合|适用|要求|可以吗'),
         ('产品效果','效果|怎么样|区别|体验|试用|试喝|对比'),('售后保障','售后|保修|维护|退货|退款')]


def summary(pairs,missing='未提供样本'):
    return '、'.join(f'{k} {v} 条' for k,v in pairs) or missing


def analyze(b,u):
    if b.get('authorized') is not True:
        fail('请确认有权使用并分析这些参考资料。')
    kind=choice(b.get('kind'),('video','account'))
    name=clean(b.get('name'),120)
    url=public_url(b['url']) if b.get('url') else ''
    evidence=[]
    source={}
    if b.get('read_online') is True:
        source,how=fetch(kind,url,name)
        evidence.append(how)
    bio=clean(b.get('bio'),1000) or clean(source.get('description'),1000)
    text=clean(b.get('text'),10000) or clean(source.get('transcript'),10000)
    if text:
        evidence.append('口播文本')
    comments=clean(b.get('comments'),5000) or clean(source.get('comments'),5000)
    if comments:
        evidence.append('评论样本')
    name=name or clean(source.get('account'),120)
    title=clean(source.get('title'),200)
    rows=samples([s for s in clean(b.get('samples'),22000).splitlines() if s.strip()]+
                 (source['samples'] if isinstance(source.get('samples'),list) else []))
    if rows:
        evidence.append(f'{len(rows)} 条作品样本')
    elif title and kind=='video':
        rows=samples([dict(title=title,seconds=source.get('seconds'))])
    footage=None
    if b.get('asset'):
        asset=number(b['asset'])
        footage=projects.analyze({'authorized':True,'product':clean(b.get('product'),80,True),
                                  'asset':asset,'text':text,'transcribe':not text},u)
        text=text or footage['text']
        evidence.append('已上传视频及镜头检测')
    if not (bio or rows or text or comments or footage):
        fail('仅凭账号名或链接无法判断账号表现。请勾选在线读取，或补充作品、口播或账号简介。')
    if bio:
        evidence.append('简介')
    topics=Counter(projects._category(r['title']) for r in rows)
    durations=Counter('30 秒以内' if r['seconds']<=30 else '31–60 秒' if r['seconds']<=60 else '60 秒以上'
                      for r in rows if r['seconds'])
    dates=sorted(date.fromisoformat(r['date']) for r in rows if r['date'])
    cadence='需要至少两个不同发布日期'
    if dates and dates[-1]!=dates[0]:
        span=(dates[-1]-dates[0]).days+1
        cadence=f'{span} 天内记录 {len(dates)} 条，折合每周 {len(dates)*7/span:.1f} 条'
    faces=Counter(r['face'] for r in rows if r['face'])
    ranked=sorted([r for r in rows if r['engagement'] is not None],key=lambda r:-r['engagement'])[:4]
    titles=' '.join(r['title'] for r in rows)
    needs=[(k,sum(bool(re.search(pattern,line)) for line in comments.splitlines())) for k,pattern in NEEDS]
    needs=sorted([(k,n) for k,n in needs if n],key=lambda x:-x[1])
    ctas=[k for k,pat in [('评论互动','留言|评论|扣[0-9]'),('到店','预约|到店|进店'),
                           ('咨询','咨询|私信|联系'),('关注','关注|收藏'),('购买','下单|链接|购买')] if re.search(pat,text+bio+titles)]
    hooks=[x.strip() for x in re.split(r'(?<=[。！？!?])|\n+',text) if x.strip()]
    angle=next((k for k,n in topics.most_common() if k!='其他'),projects._category(text+bio))
    focus=needs[0][0] if needs else (angle if angle!='其他' else '实际使用场景')
    people=re.search(r'(?:专为|面向|适合|服务于)([^，。！、\n]{2,22})',bio+text)
    style='问答讲解' if re.search(r'[？?]|如何|为什么|怎么',titles+text) else ('实测演示' if re.search('测评|演示|对比|试用',titles+text) else '样本不足，需核对画面')
    report=[
        ['账号名称',name or (title if kind=='account' else '') or '未提供'],
        ['账号简介',bio or '未提供'],
        ['定位线索',f'从样本看，重点是{angle}' if angle!='其他' else '未能归类，请补充简介与作品'],
        ['目标客户线索',people[1] if people else '未明确说明，不能据此判断真实受众'],
        ['内容类型',summary(topics.most_common(6))],
        ['互动较高的选题','\n'.join(f'{r["title"]} · {r["engagement"]} 次互动' for r in ranked) or '未提供互动量，未推断热度'],
        ['视频风格线索',style],['时长分布',summary(durations.items(),'未提供作品时长')],
        ['更新频率',cadence],['人物出镜方式',summary(faces.most_common(5),'未标记出镜方式')],
        ['转化方式','、'.join(ctas) or '未发现明确的行动引导'],['评论需求',summary(needs,'暂无可归类的评论样本')]]
    if kind=='video':
        hook='问题开场' if hooks and re.search('怎么|为什么|如何|[?？]',hooks[0]) else '陈述开场'
        proof='举例说明' if re.search('比如|案例|举例',text) else '对比论证' if re.search('比较|对比|不同|更适合',text) else '补充信息'
        report=([['作品标题',title or (rows[0]['title'] if rows else '未提供')]]+
                ([['镜头节奏',footage['report']]] if footage else [])+
                ([['开场 · '+hook,hooks[0][:140]],
                  ['展开 · '+proof,' '.join(hooks[1:-1])[:440] or '没有可独立拆解的中段'],
                  ['收尾',hooks[-1][:140] if len(hooks)>1 else '未识别单独结尾'],
                  ['营销逻辑',f'{hook} → {proof} → '+('、'.join(ctas) or '缺少明确行动。可在结尾邀请客户描述需求')]]
                  if hooks else [['口播结构','缺少口播，上传带音轨的授权视频或补充文字后再拆解。']])+
                [report[i] for i in (6,7,10,11)])
    return dict(kind=kind,name=name,url=url,asset=number(b['asset']) if b.get('asset') else None,
                evidence=evidence,report=report,text=text,focus=focus,style=style,
                cuts=footage['cuts'] if footage else [],samples=rows)
