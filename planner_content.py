"""Local planning, optional model enrichment and per-topic production briefs."""
import re

import intelligence
from store import clean, fail

# Every entry has a different customer question, evidence prompt and consultation cue.
DIRECTIONS = [
 ('认识产品','第一次了解{p}，先看哪里','先看使用场景，再看能否满足手边那件事','你最想解决什么问题'),
 ('选购答疑','选{p}前先问清的费用','对比同样的服务范围和数量，再确认报价包含哪些内容','需要核对哪些费用'),
 ('实拍演示','用一个镜头讲清{p}的细节','把关键位置放大，观察操作前后的变化','你想看哪处特写'),
 ('使用场景','{p}适不适合{a}','把使用人数、频率和地点列出来，逐项核对','你的实际使用场景是什么'),
 ('幕后记录','走进{c}，看一次准备过程','从准备工作开始，看看每一步如何影响最后的体验','你最想了解哪一步'),
 ('互动咨询','关于{p}，你最想确认的事','先写下遇到的难题，再带着条件向我们核对','有具体问题欢迎留言'),
 ('认识产品','一句话介绍{p}的用途','从用途出发，想想它能用在日常的哪一个环节','你会在哪个环节用到'),
 ('选购答疑','比较{p}方案，先对齐哪些条件','先明确预算和目标，再逐项看差异，避免漏掉配套要求','你在比较哪些条件'),
 ('实拍演示','{p}从准备到使用的顺序','按准备、使用和检查的顺序看一遍，找出容易遗漏的地方','你卡在哪一步'),
 ('使用场景','忙碌时怎么安排{p}','先标出时间节点和不可推迟的环节，提前沟通可行方案','你计划什么时候用'),
 ('幕后记录','{c}如何确认需求','把需求说具体，确认数量、时间和使用条件，减少返工','你的优先事项是什么'),
 ('互动咨询','{p}常见疑问征集','把不确定的细节写下来，我们按实际情况逐个回应','你还有什么疑问'),
 ('认识产品','拆解{p}的核心区别','对照你最看重的条件，留意实际体验有什么不同','你更在意哪些细节'),
 ('选购答疑','预算有限，{p}如何取舍','把必要条件和锦上添花的需求分开，先满足前者','你有哪些必要条件'),
 ('实拍演示','近距离看{p}的一个环节','跟着画面观察操作顺序，看看哪些步骤需要提前确认','还有哪些操作想看'),
 ('使用场景','{a}如何准备{p}的需求清单','列出使用对象、可用空间和完成时间，带着清单来核对','你打算为谁准备'),
 ('幕后记录','{c}的日常工作视角','沿着工作顺序看一遍，留意画面里容易忽略的细节','你想了解哪项准备'),
 ('互动咨询','想了解{p}，咨询时怎么问','说清楚用途、预计数量和时间，我们才能核对具体安排','请分享你的使用计划'),
 ('认识产品','{p}的使用边界','看清适用条件和限制，再决定是否适合当前情况','哪些限制需要先确认'),
 ('选购答疑','准备{p}时容易忽略的要求','核对使用前提和配套条件，避免只问单项价格','你担心漏掉什么'),
 ('实拍演示','看{p}，用实际画面做判断','把镜头里的过程和你的预期放在一起对照，留意差异','你想看哪种对比'),
 ('使用场景','不同人数使用{p}需要考虑什么','记录人数变化和使用频率，再确认数量与时间安排','预计会有多少人使用'),
 ('幕后记录','{c}的交付检查清单','逐项核实约定内容、实际进度和交接方式，留好记录','你希望怎样交接'),
 ('互动咨询','关于{p}的后续服务','提前问清服务范围、响应方式和需要留存的材料','哪些后续事项最重要'),
 ('认识产品','把{p}讲给身边的人听','先说清楚它解决的实际问题，再展示具体的使用过程','你会推荐给谁了解'),
 ('选购答疑','{p}还需要哪些配套条件','事先列好已有资源，核对需要额外准备的内容','你已经做了哪些准备'),
 ('实拍演示','跟着镜头回顾{p}的关键步骤','从准备到检查再看一遍，用实际画面核对操作要点','你希望哪步讲得更细'),
 ('使用场景','{a}如何规划下一次{p}体验','回顾上次遇到的问题，把想改进的地方记下来','下一次你想改善什么'),
 ('幕后记录','{c}如何收集使用反馈','把具体场景、发生过程和期望结果写在一起，更方便沟通','你愿意分享哪条建议'),
 ('互动咨询','{p}本月答疑与下期选题','回顾这个月的重点，把仍不清楚的问题列出来','下一期你想看什么'),
]


def business(body,org):
    return dict(company=clean(body.get('company'),60) or org or '本店',
                product=clean(body.get('product'),80,True),
                audience=clean(body.get('audience'),100) or '初次了解的顾客',
                facts=clean(body.get('facts'),1600),goal=clean(body.get('goal'),160) or '引导有需求的客户主动咨询',
                action=clean(body.get('action'),100) or '欢迎留言告诉我们你的情况')


def strategy(biz,source=None):
    p,a,c=(biz[k] for k in ('product','audience','company'))
    focus=(source or {}).get('focus') or '实际使用场景'
    caption=f'{c}，和{a}聊聊{p}。每周分享实拍细节与选购答疑。{biz["action"]}。'
    return [
        ['账号定位',f'面向{a}，讲清{p}的{focus}，用演示和答疑建立信任。'],
        ['名称建议',f'{c} · {p}实用指南'],
        ['头像与背景图',f'头像选清晰的品牌标志或授权出镜人正面照。背景用{p}实景，留白处放一句用途说明。'],
        ['账号简介',caption],
        ['人设定位',f'{c}的一线讲解人，从真实工作场景回答客户问题。'],
        ['目标客户',f'{a}。先确认使用条件，再讨论选择、时间和预算。'],
        ['核心栏目','认识产品、选购答疑、实拍演示、使用场景、幕后记录、互动咨询。'],
        ['视频风格',f'先问一个有关{focus}的问题，用特写或过程实拍展示证据，最后留一个便于回答的问题。'],
        ['转化目标',biz['goal']],['咨询引导',biz['action']],
    ]


def calendar(biz,source=None):
    slots=[]
    for pos,(category,headline,point,cue) in enumerate(DIRECTIONS):
        topic=headline.format(p=biz['product'],a=biz['audience'],c=biz['company'])
        if source and pos in (0,7,14,21,28):
            topic=f'{source["focus"]} · '+topic
        slots.append(dict(topic=topic[:180],category=category,point=point,cue=cue))
    return slots


def script(biz,day,reference=None):
    facts=[s.strip() for s in re.split(r'[。\n！？]+',biz['facts']) if s.strip()]
    evidence=(facts[day['ordinal']%len(facts)][:82]+'。') if facts else ''
    opening=day['topic'].rstrip('？?。！')
    if reference and reference['focus'] not in opening:
        opening=f'聊聊{biz["product"]}的{reference["focus"]}'
    ending=biz['action'].rstrip('。！？?')
    return f'{opening}。{evidence}{day["point"]}。{day["cue"]}？{ending}。'


def brief(biz,day):
    return (f'企业 {biz["company"]}\n产品 {biz["product"]}\n客户 {biz["audience"]}\n'
            f'事实材料 {biz["facts"]}\n营销目标 {biz["goal"]}\n'
            f'选题 {day["topic"]}\n内容方向 {day["point"]}\n'
            f'咨询引导 {biz["action"]}。只使用已知的企业事实。')


def extract(text):
    sections=re.split(r'【(?:标题|口播|分镜|发布文案)】',text)
    if len(sections)!=5 or not sections[2].strip():
        fail('生成结果缺少口播，请重试或手工填写。')
    return sections[2].strip()[:1200], sections[4].strip()[:1500]


def improve(biz,report,rows):
    """Consult the same configured writer used by the marketing studio."""
    if not intelligence._config():
        fail('尚未启用文案模型，可先使用本地策划。')
    prompt=('为本企业分析营销定位、受众、栏目、证据和咨询路径。若有对标样本，请结合线索指出值得借鉴的叙述结构及风险。'
            '最后单独一行写【选题库】，接着输出恰好30行原创选题，每行一个，保持栏目顺序。每条18字以内，不加序号。'
            f'\n企业材料 {biz}\n对标线索 {str(report)[:2600]}\n建议顺序 '+ ' / '.join(r['category'] for r in rows))
    result=intelligence.generate('benchmark',prompt,[],{})
    text=result['text']
    intro,sep,titles=text.partition('【选题库】')
    titles=[re.sub(r'^(?:[-*#\s]|[0-9]+[.、)） ])+','',s).strip() for s in titles.splitlines() if s.strip()]
    applied=bool(sep and len(titles)==30 and len(set(titles))==30 and all(0<len(t)<=120 for t in titles))
    if applied:
        for row,title in zip(rows,titles):
            row['topic']=title
    return {'model':result['model'],'advice':intro.strip()[:3500],'topics_generated':applied}
