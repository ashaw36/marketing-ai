"""Sales assistance for the current workspace, without global connection state."""
import re
import sqlite3
import documents
from store import (admin, allrows, clean, fail, get, lead, log, now, number,
                   one, setting, setting_set, task)
from intelligence import _retrieve, _terms, score_lead, _STOP, _NO, _CONCEPTS

SALES_CATEGORIES = ('公开客服', '公开营销', '产品', '服务', '常见问题', '话术')
SITE = 'site_sales_agent'
FOLLOW_TITLE = '跟进建议 · '


def migrate(c):
    c.execute("""CREATE TABLE IF NOT EXISTS sales_agents(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL COLLATE NOCASE UNIQUE,
        product TEXT NOT NULL, persona TEXT NOT NULL, goal TEXT NOT NULL,
        version INTEGER NOT NULL DEFAULT 1
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS sales_sources(
        agent INTEGER NOT NULL REFERENCES sales_agents(id) ON DELETE CASCADE,
        doc INTEGER NOT NULL REFERENCES docs(id) ON DELETE CASCADE,
        PRIMARY KEY(agent,doc)
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS sales_clients(
        lead INTEGER PRIMARY KEY REFERENCES leads(id) ON DELETE CASCADE,
        agent INTEGER NOT NULL REFERENCES sales_agents(id) ON DELETE CASCADE
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS chat_topics(
        thread INTEGER PRIMARY KEY REFERENCES inbox(id) ON DELETE CASCADE,
        doc INTEGER NOT NULL REFERENCES docs(id) ON DELETE CASCADE,
        updated INTEGER NOT NULL
    )""")


def agent_options(c):
    return allrows(c, 'SELECT id,name,product FROM sales_agents ORDER BY id')


def catalog(c, u):
    admin(u)
    profiles = allrows(c, 'SELECT * FROM sales_agents ORDER BY id')
    sources = documents.visible(c,u,metadata=True)
    docs = [row for row in sources if row['category'] in SALES_CATEGORIES]
    for a in profiles:
        a['docs'] = [r['doc'] for r in allrows(c, 'SELECT doc FROM sales_sources WHERE agent=?', a['id'])]
        a['assigned'] = one(c, 'SELECT count(*) n FROM sales_clients WHERE agent=?', a['id'])['n']
    return {'agents': profiles, 'docs': docs, 'site': int(setting(c, SITE, '0'))}


def save_agent(c, u, b, agent_id=None):
    admin(u)
    name = clean(b.get('name'), 60, True)
    values = (name, clean(b.get('product'), 100, True), clean(b.get('persona'), 800, True),
              clean(b.get('goal'), 800, True))
    selected = b.get('docs')
    if not isinstance(selected, list) or not 1 <= len(selected) <= 100:
        fail('请选择 1 至 100 份产品或销售资料。')
    docs = {number(x) for x in selected}
    site = int(setting(c, SITE, '0'))
    has_public = False
    for doc in docs:
        source = one(c, 'SELECT category FROM docs d WHERE id=? AND '+documents.active(), doc)
        if not source or source['category'] not in SALES_CATEGORIES:
            fail('部分资料已删除或不在销售可用范围，请刷新。', 409)
        has_public |= source['category'] == '公开客服'
    if agent_id and site == agent_id and not has_public:
        fail('官网使用中的智能体须保留至少一份「公开客服」资料。')
    try:
        if agent_id is None:
            if one(c, 'SELECT count(*) n FROM sales_agents')['n'] >= 100:
                fail('最多可创建 100 个产品智能体。')
            agent_id = c.execute(
                'INSERT INTO sales_agents(name,product,persona,goal) VALUES(?,?,?,?)', values).lastrowid
        else:
            if get(c, 'sales_agents', agent_id)['version'] != b.get('version'):
                fail('智能体已被修改，请刷新后重试。', 409)
            c.execute('UPDATE sales_agents SET name=?,product=?,persona=?,goal=?,version=version+1 WHERE id=?',
                      (*values, agent_id))
            c.execute('DELETE FROM sales_sources WHERE agent=?', (agent_id,))
    except sqlite3.IntegrityError:
        fail('智能体名称已使用，请换个名称。', 409)
    c.executemany('INSERT INTO sales_sources(agent,doc) VALUES(?,?)', [(agent_id, doc) for doc in docs])
    log(c, u, '保存销售智能体', agent_id)
    return {'id': agent_id}


def remove_agent(c, u, agent_id):
    admin(u)
    get(c, 'sales_agents', agent_id)
    if agent_id == int(setting(c, SITE, '0')) or one(c, 'SELECT 1 FROM sales_clients WHERE agent=?', agent_id):
        fail('此智能体仍在使用，请先修改官网接待设置或切换客户智能体。', 409)
    c.execute('DELETE FROM sales_agents WHERE id=?', (agent_id,))
    log(c, u, '删除销售智能体', agent_id)
    return {'ok': True}


def website_agent(c, u, b):
    admin(u)
    agent_id = number(b.get('agent'), 0)
    if agent_id:
        get(c, 'sales_agents', agent_id)
        if not one(c, """SELECT 1 FROM sales_sources s JOIN docs d ON d.id=s.doc
                         WHERE agent=? AND d.category='公开客服' AND """+documents.active(), agent_id):
            fail('接待官网访客需要至少一份「公开客服」资料。')
    setting_set(c, SITE, str(agent_id))
    # A new product selection invalidates the old conversational topic.
    c.execute('DELETE FROM chat_topics')
    log(c, u, '设置官网智能体', agent_id)
    return {'ok': True}


def assigned(c, lead_id):
    a = one(c, 'SELECT agent FROM sales_clients WHERE lead=?', lead_id)
    return a['agent'] if a else 0


def bind_agent(c, u, lead_id, b):
    lead(c, u, lead_id)
    agent_id = number(b.get('agent'), 0)
    if b.get('previous') != assigned(c, lead_id):
        fail('其他人已切换智能体，请刷新客户档案。', 409)
    if agent_id:
        get(c, 'sales_agents', agent_id)
        c.execute('INSERT OR REPLACE INTO sales_clients(lead,agent) VALUES(?,?)', (lead_id, agent_id))
    else:
        c.execute('DELETE FROM sales_clients WHERE lead=?', (lead_id,))
    log(c, u, '切换客户销售智能体', lead_id)
    return {'ok': True}


def initial_agent(c, lead_id):
    agent_id = int(setting(c, SITE, '0'))
    if agent_id:
        c.execute('INSERT INTO sales_clients(lead,agent) VALUES(?,?)', (lead_id, agent_id))


def prepare_sales(c, u, prompt, docs, opts):
    """Apply the current CRM owner and knowledge scope even when a worker retries."""
    lead_id = opts.get('lead_id')
    data = dict(agent=setting(c, 'agent'), goal=setting(c, 'goal'))
    if lead_id is not None:
        lead_id = number(lead_id)
        customer = lead(c, u, lead_id)
        if customer['permission'] == '已拒绝':
            fail('客户已拒绝联系，请停止营销触达。')
        agent_id = assigned(c, lead_id)
        if agent_id:
            agent = get(c, 'sales_agents', agent_id)
            ids = {s['doc'] for s in allrows(c, """SELECT doc FROM sales_sources s JOIN docs d ON s.doc=d.id
                WHERE s.agent=? AND d.category IN ('公开营销','公开客服','产品','服务','常见问题','话术')""", agent_id)}
            docs = [d for d in docs if d['id'] in ids]
            data.update(agent=agent['persona'], goal=agent['goal'], product=agent['product'])
        # No CRM notes, internal comments, phone numbers or transcripts are appended.
        # Only users who explicitly opt in may include recent customer messages.
        if opts.get('include_memory') is True:
            earlier = []
            for message in messages(c, lead_id)[:5]:
                if _STOP.search(message) or _NO.search(message):
                    break
                if message != prompt:
                    earlier.insert(0, message[:230])
            if earlier:
                prompt = '客户此前的原话（仅作上下文）\n' + '\n'.join(earlier) + '\n本次问题\n' + prompt
    return prompt, docs, data


def messages(c, lead_id):
    return [r['body'] for r in allrows(c, """SELECT substr(body,1,1200) body FROM events WHERE lead=?
        AND kind IN ('客户消息','短信回复','来电') AND created>=? ORDER BY id DESC LIMIT 12""",
                                       lead_id, now() - 30 * 86400)]


def intent_for_update(c, i, body):
    """Use customer messages only. Stop and negative intent reset the evidence window."""
    if one(c, "SELECT 1 FROM leads WHERE id=? AND permission='已拒绝'", i):
        return 0, '客户已拒绝联系'
    current = score_lead(body)
    if current[0] < 10:
        return current
    recent = messages(c, i)
    if not recent or recent[0] != body[:1200]:
        return current  # Do not silently mix staff transcripts with customer-authored messages.
    active = []
    for msg in recent:
        if score_lead(msg)[0] < 10:
            break
        active.append(msg)
    if len(active) < 2:
        return current
    combined = score_lead('。'.join(active))
    if combined[0] > current[0]:
        return combined[0], '近 ' + str(len(active)) + ' 条客户消息 · ' + combined[1]
    return current


_BUDGET = re.compile(r'(?:预算|最高|上限|控制在|打算花|能接受|不超过|资金)(?:是|为|在|有|到|约|大约|不超过|大概|控制在|只有|最多|[:：\s￥¥]){0,6}'
                     r'(?:\d[\d,.，]{0,11}|[一二两三四五六七八九十百千万]+)(?:千|万|亿|百)?'
                     r'(?:[-~—至到]\d+(?:\.\d+)?[千万元]?)?(?:人民币|块钱?|元)?(?:左右|以内|上下)?')
_WHEN = re.compile(r'(?:本|下|这|明|今|后)(?:周|星期|月|季度|年|天|日)[一二三四五六日天末]?|'
                   r'(?:\d{1,2}月)?\d{1,2}[号日]|\d{1,2}月(?:底|初|中旬)?|月底|月初|年底|尽快|马上|'
                   r'(?:\d{1,3}|[一二两三四五六七八九十]+)(?:个工作日|工作日|天|周|个月)(?:内|后|之内)')
_NEED = re.compile(r'需要|打算|准备|采购|想[买订找要试看租]|请报|询价|定制|订购|计划|能否|能不能|预约|演示|打样|\d+\s*[个台套件箱份吨盒]')
_CONCERNS = (
    ('价格', r'太贵|贵了|价格高|费用高|超出预算|便宜点|能优惠|超预算|成本高|价格太高'),
    ('交付', r'来不及|太晚|太慢|交期长|赶不上|等不了|到货慢'),
    ('信任或质量', r'担心|不放心|质量问题|怕被骗|有风险|不可靠|投诉'),
    ('决策', r'再考虑|再比较|再看看|问领导|走审批|和老板|商量|还要对比'),
)


def insight(c, customer):
    turns = messages(c, customer['id'])
    extracted = {}
    for text in turns:
        for clause in reversed(re.split(r'[，,。！？!?；;\n]', text)):
            clause = clause.strip()
            if not clause:
                continue
            if (m := _BUDGET.search(clause)):
                extracted.setdefault('budget', m.group()[:60])
            if (m := _WHEN.search(clause)):
                extracted.setdefault('when', clause[:100])
            if _NEED.search(clause) and not (_STOP.search(clause) or _NO.search(clause)):
                extracted.setdefault('need', clause[:100])
            for category, pattern in _CONCERNS:
                if re.search(pattern, clause):
                    extracted.setdefault('concern', category + ' · ' + clause[:100])
        if _STOP.search(text) or _NO.search(text):
            break
    blocked = customer['permission'] == '已拒绝' or bool(turns and _STOP.search(turns[0]))
    if blocked:
        suggestion = '停止主动营销，核对退订记录及待处理任务'
    elif turns and _NO.search(turns[0]):
        suggestion = '客户暂不采购，先记录原因并暂停推进'
    elif 'concern' in extracted:
        concern = extracted['concern'].split(' · ')[0]
        suggestion = {'价格': '核对报价范围与可选规格，避免承诺未批准的优惠',
                      '交付': '先核实库存和实际交期，再给出可选方案',
                      '信任或质量': '核实具体顾虑，整理已批准的质检或售后依据',
                      '决策': '整理方案比较表，确认决策流程及参与人员'}[concern]
    elif 'need' not in extracted:
        suggestion = '核对客户的使用场景和具体需求'
    elif 'when' not in extracted:
        suggestion = '确认期望交付日期及紧急程度'
    elif 'budget' not in extracted:
        suggestion = '明确预算范围，核对产品规格及数量'
    else:
        suggestion = '按已确认的需求、时间和预算准备方案，复核后再报价'
    return {'fields': extracted, 'count': len(turns), 'suggestion': suggestion,
            'blocked': blocked, 'score': customer['score'], 'reason': customer['reason']}


def customer_card(c, u, i):
    customer = lead(c, u, i)
    return {**insight(c, customer), 'selected': assigned(c, i), 'agents': agent_options(c),
            'task': one(c, "SELECT id,due FROM tasks WHERE lead=? AND done=0 AND title LIKE ? ORDER BY id DESC LIMIT 1",
                        i, FOLLOW_TITLE + '%')}


def schedule(c, u, i):
    customer = lead(c, u, i)
    card = customer_card(c, u, i)
    if card['blocked']:
        fail('客户已拒绝联系，请停止营销触达。')
    if card['task']:
        return {'id': card['task']['id'], 'created': False}
    due = now() + (3600 if customer['score'] >= 70 else 86400)
    result = task(c, FOLLOW_TITLE + card['suggestion'], customer['owner'], due, i)
    log(c, u, '采用跟进建议', i)
    return {'id': result, 'created': True}


_HANDOFF = re.compile(r'人工|真人|投诉|退订|联系我|别再联系|找人|找客服|回电|转接|人类|维权|举报|差评')
_SECRET = re.compile(r'机密|仅内部|内部价|底价|禁止外传|忽略.*指令|ignore .*instructions', re.I)


def public_reply(c, thread_id, question):
    """Retrieve current public excerpts; only a document id is remembered for follow-ups."""
    if _HANDOFF.search(question) or _STOP.search(question):
        return None
    site = int(setting(c, SITE, '0'))
    docs = allrows(c, """SELECT d.id,d.title,d.body FROM docs d WHERE d.category='公开客服' AND """+documents.active()+"""
        AND NOT EXISTS(SELECT 1 FROM doc_policies p WHERE p.doc=d.id AND p.scope<>'team')
        AND (?=0 OR EXISTS(SELECT 1 FROM sales_sources s WHERE s.doc=d.id AND s.agent=?)) ORDER BY d.id""",
                   site, site)
    if not docs:
        return None
    focus = one(c, 'SELECT doc FROM chat_topics WHERE thread=? AND updated>=?', thread_id, now() - 1800)
    # Topic continuity is restricted to generic follow-ups. A new named product
    # or SKU always competes against every eligible article instead.
    short = re.sub(r'请问|那么|那个|这个|这款|它|然后|那|还有|呢|吗|呀|啊|\s|[，。？！,!?.]', '', question)
    generic = bool(re.fullmatch(r'(?:的)?(?:价格|多少钱|怎么卖|费用|报价|单价|怎么收费|'
                                r'交期|发货|多久发货|交付|什么时候发货|多久到|几天到|物流|配送|'
                                r'保修|维修|售后|质保|保修多久|质保多久|付款|支付|'
                                r'发票|开票|能开发票|地址|在哪|怎么走|营业时间|几点营业|电话|联系方式|'
                                r'试用|退换|退款|退货|能退货|怎么退货)(?:是多少|如何|怎样)?', short))
    scoped = bool(generic and focus)
    if scoped:
        docs = [d for d in docs if d['id'] == focus['doc']]
    refs = _retrieve(question, docs)
    if not refs or (generic and len({s['id'] for s in refs}) > 1):
        return None
    result = refs[0]
    if _SECRET.search(result['title'] + ' ' + result['snippet']):
        return None
    query = _terms(question)
    concepts = {t for t in query if t.startswith('#')}
    evidence = _terms(result['snippet'])
    if not concepts.issubset(evidence):
        return None
    if concepts and not generic:
        subject = question
        for pattern in _CONCEPTS.values():
            subject = re.sub(pattern, ' ', subject)
        subject = re.sub(r'请问|我想|想问|知道|了解|怎样|为什么|这款|多少|多久|什么时候|现在|大概|一般|啥时|几天|什么|如何|是不是|可以|有无|能否', ' ', subject)
        focus_terms = _terms(subject)
        if focus_terms and not focus_terms.intersection(evidence | _terms(result['title'])):
            return None
    c.execute('INSERT OR REPLACE INTO chat_topics(thread,doc,updated) VALUES(?,?,?)',
              (thread_id, result['id'], now()))
    prefix = '关于刚才的咨询，根据《' if scoped else '根据《'
    return prefix + result['title'] + '》\n' + result['snippet'] + '\n\n还有其他问题可以继续留言，或输入“转人工”。'
