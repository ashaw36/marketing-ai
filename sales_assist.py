"""Sales assistance for the current workspace, without global connection state."""
import json
import re
import sqlite3
import unicodedata
import crm_plus
import documents
from acquisition import _ACCOUNT, _PHONE
from store import (admin, allrows, choice, clean, fail, get, lead, log, now, number,
                   one, setting, setting_set, task)
from intelligence import _retrieve, _terms, score_lead, _STOP, _NO, _CONCEPTS

SITE = 'site_sales_agent'
FOLLOW_TITLE = '跟进建议 · '
ROLES = ('销售顾问', '售前咨询', '售后客服', '渠道招商', '预约接待')
FIELDS = {
    'need': ('需求', '您希望解决什么问题？'),
    'quantity': ('数量', '预计需要多少件或多少人使用？'),
    'when': ('时间', '您希望什么时候安排？'),
    'budget': ('预算', '方便说一下大致的预算范围吗？'),
    'city': ('城市', '您所在的城市是哪里？'),
    'company': ('企业名称', '方便告知您所在的企业名称吗？'),
    'usage': ('用途', '您计划在哪种场景下使用？'),
    'concern': ('顾虑', '您还有哪些顾虑希望我们帮忙确认？'),
}
DEFAULT_FIELDS = ['need', 'when', 'budget', 'concern']
WAITING = '已记录您的问题，等待工作人员接手。您可以在本页查看后续回复。'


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
    # Existing deployments keep their public-only behavior until edited.
    for table, columns in (('sales_agents', {'workflow':'{}', 'trial':'', 'published':''}),
                           ('inbox', {'handoff_reason':''})):
        present = {row[1] for row in c.execute(f'PRAGMA table_info({table})')}
        for column, default in columns.items():
            if column not in present:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {column} TEXT NOT NULL DEFAULT '{default}'")
                if column=='published':
                    deployed = int(setting(c,SITE,'0'))
                    if (deployed and one(c,'SELECT id FROM sales_agents WHERE id=?',deployed)
                            and one(c,"SELECT 1 FROM sqlite_master WHERE type='table' AND name='doc_policies'")):
                        # This runs before documents.migrate. Read only the old schema so that
                        # newly eligible material never becomes published during an upgrade.
                        previous = allrows(c, """SELECT d.id,coalesce(p.version,1) version
                            FROM sales_sources s JOIN docs d ON d.id=s.doc
                            LEFT JOIN doc_policies p ON p.doc=d.id WHERE s.agent=?
                            AND d.category='公开客服' AND coalesce(p.scope,'team')='team'
                            AND """+documents.active(),deployed)
                        revision = _revision(get(c,'sales_agents',deployed), previous)
                        c.execute('UPDATE sales_agents SET published=? WHERE id=?',(revision,deployed))


def _workflow(data):
    fields = data.get('fields', DEFAULT_FIELDS)
    if not isinstance(fields,list) or len(fields)>len(FIELDS) or any(
            not isinstance(key,str) or key not in FIELDS for key in fields):
        fail('请选择有效的客户信息项。')
    words = data.get('keywords', [])
    if not isinstance(words,list) or len(words)>20:
        fail('转人工关键词最多 20 个。')
    ask = data.get('ask_missing', False)
    if not isinstance(ask, bool):
        fail('请明确选择是否追问。')
    if ask and not fields:
        fail('启用追问前请至少选择一项客户信息。')
    return dict(role=choice(data.get('role', ROLES[0]), ROLES),
                fields=list(dict.fromkeys(fields)), ask_missing=ask,
                threshold=number(data.get('threshold',0),0,100),
                keywords=list(dict.fromkeys(clean(w,30,True) for w in words)))


def _bound_ids(c, agent_id):
    return {r['doc'] for r in allrows(c, 'SELECT doc FROM sales_sources WHERE agent=?', agent_id)}


def _public(c, agent_id, *, metadata=False):
    docs = documents.for_usage(c, None, 'support', metadata=metadata)
    if agent_id:
        bound = _bound_ids(c, agent_id)
        docs = [d for d in docs if d['id'] in bound]
    return sorted(docs, key=lambda d: d['id'])


def _revision(agent, docs):
    return json.dumps([agent['version'], sorted((d['id'],d['version']) for d in docs)])


def _tested_by(u, revision):
    return str(u['id']) + '/' + revision


def agent_options(c):
    return allrows(c, 'SELECT id,name,product FROM sales_agents ORDER BY id')


def catalog(c, u):
    admin(u)
    profiles = allrows(c, 'SELECT * FROM sales_agents ORDER BY id')
    docs = documents.for_usage(c, u, 'sales', metadata=True)
    public = _public(c, 0, metadata=True)
    public_ids = {d['id'] for d in public}
    for doc in docs:
        doc['site_available'] = doc['id'] in public_ids
    site = int(setting(c, SITE, '0'))
    for a in profiles:
        a['docs'] = sorted(_bound_ids(c, a['id']))
        a['assigned'] = one(c, 'SELECT count(*) n FROM sales_clients WHERE agent=?', a['id'])['n']
        a.update(_workflow(json.loads(a.pop('workflow'))))
        allowed = [d for d in public if d['id'] in a['docs']]
        revision = _revision(a, allowed)
        a['tested'] = a.pop('trial') == _tested_by(u,revision)
        deployed = a.pop('published')
        a['live'] = a['id']==site and bool(allowed) and deployed==revision
    return dict(agents=profiles, docs=docs, site=site, roles=ROLES,
                fields={k:v[0] for k,v in FIELDS.items()}, defaults=DEFAULT_FIELDS)


def save_agent(c, u, b, agent_id=None):
    admin(u)
    name = clean(b.get('name'), 60, True)
    values = (name, clean(b.get('product'), 100, True), clean(b.get('persona'), 800, True),
              clean(b.get('goal'), 800, True), json.dumps(_workflow(b), ensure_ascii=False))
    selected = b.get('docs')
    if not isinstance(selected, list) or not 1 <= len(selected) <= 100:
        fail('请选择 1 至 100 份产品或销售资料。')
    docs = {number(x) for x in selected}
    site = int(setting(c, SITE, '0'))
    allowed = {d['id'] for d in documents.for_usage(c, u, 'sales', metadata=True)}
    if not docs <= allowed:
        fail('部分资料已删除、过期或不在销售可用范围，请刷新。', 409)
    if agent_id and site == agent_id and not any(d['id'] in docs for d in _public(c, 0, metadata=True)):
        fail('官网使用中的智能体须保留至少一份「公开客服」资料。')
    try:
        if agent_id is None:
            if one(c, 'SELECT count(*) n FROM sales_agents')['n'] >= 100:
                fail('最多可创建 100 个产品智能体。')
            agent_id = c.execute(
                "INSERT INTO sales_agents(name,product,persona,goal,workflow,published) VALUES(?,?,?,?,?,'')", values).lastrowid
        else:
            if get(c, 'sales_agents', agent_id)['version'] != b.get('version'):
                fail('智能体已被修改，请刷新后重试。', 409)
            c.execute("""UPDATE sales_agents SET name=?,product=?,persona=?,goal=?,workflow=?,version=version+1,
                         trial='',published='' WHERE id=?""",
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
        agent = get(c, 'sales_agents', agent_id)
        docs = _public(c,agent_id)
        if not docs:
            fail('接待官网访客需要至少一份「公开客服」资料。')
        revision = _revision(agent,docs)
        if b.get('version')!=agent['version'] or agent['trial']!=_tested_by(u,revision):
            fail('请先模拟客户咨询，确认当前版本可依据公开资料答复后再启用。',409)
        c.execute('UPDATE sales_agents SET published=? WHERE id=?',(revision,agent_id))
    if b.get('confirmed') is not True:
        fail('请确认已核对官网接待范围和回复内容。')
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


def contact_text(text):
    value = unicodedata.normalize('NFKC',text)
    return re.sub(r'(微信号?)\s*是\s*',r'\1 ',value)


def _for_reply(text):
    # Account names containing numbers otherwise look like product identifiers
    # to retrieval. Keep recognized contact details out of model requests.
    value = _ACCOUNT.sub('〔已隐去账号〕',contact_text(text))
    value = _PHONE.sub('〔已隐去号码〕',value)
    return re.sub(r'[\w.+-]{1,100}@[\w.-]{1,180}\.[a-zA-Z]{2,24}', '〔已隐去邮箱〕',value)


def prepare_sales(c, u, prompt, docs, opts):
    """Apply the current CRM owner and knowledge scope even when a worker retries."""
    lead_id = opts.get('lead_id')
    data = dict(agent=setting(c, 'agent'), goal=setting(c, 'goal'))
    if lead_id is not None:
        lead_id = number(lead_id)
        customer = lead(c, u, lead_id)
        if customer['permission'] == '已拒绝':
            fail('客户已拒绝联系，请停止营销触达。')
        if crm_plus.invalid(c,lead_id):
            fail('客户已标记无效，不能生成销售建议。')
        agent_id = assigned(c, lead_id)
        if agent_id:
            agent = get(c, 'sales_agents', agent_id)
            # studio.generate has already limited docs to the current user's permitted sales sources.
            ids = _bound_ids(c, agent_id)
            docs = [d for d in docs if d['id'] in ids]
            data.update(agent=agent['persona'], goal=agent['goal'], product=agent['product'])
            config = _workflow(json.loads(agent['workflow']))
            data['tone'] = config['role']
            if config['fields']:
                data['tone'] += '，按需了解' + '、'.join(FIELDS[key][0] for key in config['fields'])
        # No CRM notes, internal comments, phone numbers or transcripts are appended.
        # Only users who explicitly opt in may include recent customer messages.
        if opts.get('include_memory') is True:
            earlier = []
            for message in messages(c, lead_id)[:5]:
                if _STOP.search(message) or _NO.search(message):
                    break
                if message != prompt and not documents.blocked(c, message):
                    earlier.insert(0, _for_reply(message)[:230])
            if earlier:
                prompt = '客户此前的原话（仅作上下文）\n' + '\n'.join(earlier) + '\n本次问题\n' + prompt
    return _for_reply(prompt), docs, data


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
    return _score_turns(recent)


def _score_turns(turns):
    current = score_lead(turns[0])
    active = []
    for msg in turns:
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
                     r'(?:\d[\d,.，]{0,11}|[一二两三四五六七八九十百千万]+)(?:\s*[千万亿百])?'
                     r'(?:\s*[-~—至到]\s*\d+(?:\.\d+)?[千万元]?)?(?:\s*(?:人民币|块钱?|元))?(?:左右|以内|上下)?')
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


_DETAILS = {
    'quantity': re.compile(r'(?:\d{1,8}|[一二两三四五六七八九十百千万]+)\s*(?:个(?!月|工作日|星期)|台|套|件|箱|份|吨|盒|人|家|平方米|平米|位|辆)'),
    'city': re.compile(r'(?:城市|所在地|位于|我在|我们在|发到|送到|坐标)[:：是为在\s]*([\u4e00-\u9fff]{2,8}(?:市|区|县)?)'),
    'company': re.compile(r'([\u4e00-\u9fffa-zA-Z0-9]{2,35}(?:公司|集团|工厂|工作室))'),
    'usage': re.compile(r'(?:用于|用来|场景|用途|主要用在)[:：是为在\s]*(.{2,70})'),
}


def _extract(turns):
    extracted = {}
    for text in turns:
        text = re.sub(r'(?<=\d)[，,](?=\d{3}(?:\D|$))','',text)
        for clause in reversed(re.split(r'[，,。！？!?；;\n]', text)):
            clause = clause.strip()
            if not clause:
                continue
            if (m := _BUDGET.search(clause) or re.fullmatch(
                    r'(?:约|大概)?\s*\d{1,9}(?:\.\d{1,2})?\s*(?:万|千)?(?:元|块钱?)(?:左右|以内)?',clause)):
                extracted.setdefault('budget', m.group()[:60])
            if (m := _WHEN.search(clause)):
                extracted.setdefault('when', clause[:100])
            if _NEED.search(clause) and not (_STOP.search(clause) or _NO.search(clause)):
                extracted.setdefault('need', clause[:100])
            for key, pattern in _DETAILS.items():
                if m := pattern.search(clause):
                    extracted.setdefault(key,m.group(m.lastindex or 0))
            for category, pattern in _CONCERNS:
                if re.search(pattern, clause):
                    extracted.setdefault('concern', category + ' · ' + clause[:100])
        if _STOP.search(text) or _NO.search(text):
            break
    return extracted


def _summary(turns,customer,config):
    extracted = _extract(turns)
    missing = [key for key in config['fields'] if key not in extracted]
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
    elif missing:
        suggestion = '可进一步了解' + FIELDS[missing[0]][0] + '。' + FIELDS[missing[0]][1]
    else:
        suggestion = '核实已记录的信息，确认下一步安排'
    return {'fields': extracted, 'count': len(turns), 'suggestion': suggestion,
            'missing': [FIELDS[k][0] for k in missing] if not blocked else [],
            'blocked': blocked, 'score': customer['score'], 'reason': customer['reason']}


def insight(c, customer):
    agent_id = assigned(c,customer['id'])
    agent = get(c,'sales_agents',agent_id) if agent_id else None
    config = _workflow(json.loads(agent['workflow']) if agent else {})
    summary = _summary(messages(c,customer['id']),customer,config)
    if not summary['blocked'] and crm_plus.invalid(c,customer['id']):
        summary.update(blocked=True,missing=[],suggestion='客户已标记无效，暂停销售跟进')
    summary['employee'] = agent['name'] if agent else ''
    return summary


def customer_card(c, u, i):
    customer = lead(c, u, i)
    return {**insight(c, customer), 'selected': assigned(c, i), 'agents': agent_options(c),
            'task': one(c, "SELECT id,due FROM tasks WHERE lead=? AND done=0 AND title LIKE ? ORDER BY id DESC LIMIT 1",
                        i, FOLLOW_TITLE + '%')}


def schedule(c, u, i):
    customer = lead(c, u, i)
    card = customer_card(c, u, i)
    if card['blocked']:
        fail(card['suggestion'])
    if card['task']:
        return {'id': card['task']['id'], 'created': False}
    due = now() + (3600 if customer['score'] >= 70 else 86400)
    result = task(c, FOLLOW_TITLE + card['suggestion'], customer['owner'], due, i)
    log(c, u, '采用跟进建议', i)
    return {'id': result, 'created': True}


_HANDOFF = re.compile(r'人工|真人|投诉|退订|联系我|别再联系|找人|找客服|回电|转接|人类|维权|举报|差评')
_SECRET = re.compile(r'机密|仅内部|内部价|底价|禁止外传|忽略.*指令|ignore .*instructions', re.I)


def _excerpt(question, docs, focus):
    # Topic continuity is restricted to generic follow-ups. A new named product
    # or SKU always competes against every eligible article instead.
    short = re.sub(r'请问|我想问|问一下|想了解|请教|那么|那个|这个|这款|它|然后|那|还有|呢|吗|呀|啊|\s|[，。？！,!?.]', '', question)
    generic = bool(re.fullmatch(r'(?:的)?(?:价格|多少钱|怎么卖|费用|报价|单价|怎么收费|'
                                r'交期|发货|多久发货|交付|什么时候发货|多久到|几天到|物流|配送|'
                                r'保修|维修|售后|质保|保修多久|质保多久|付款|支付|'
                                r'发票|开票|能开发票|地址|在哪|怎么走|营业时间|几点营业|电话|联系方式|'
                                r'试用|退换|退款|退货|能退货|怎么退货)(?:是多少|多少|如何|怎样)?', short))
    scoped = bool(generic and focus)
    if scoped:
        docs = [d for d in docs if d['id'] == focus['doc']]
    refs = _retrieve(question, docs)
    # A single FAQ document may contain separate prices for several products.
    if not refs or (generic and len(refs) > 1):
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
    prefix = '关于刚才的咨询，根据《' if scoped else '根据《'
    return prefix + result['title'] + '》\n' + result['snippet'], result['id']


def _respond(c, config, docs, turns, summary, focus, prior_answers):
    """Same local policy for a trial and a visitor. Reasons stay in the staff workspace."""
    question = turns[0]
    if summary['blocked'] or _STOP.search(re.sub(r'\s+', '', question)):
        return None, None, '客户拒绝联系，请核实并停止营销'
    if documents.blocked(c, question):
        return None, None, '命中禁止回答规则，请转人工核实'
    if _HANDOFF.search(question):
        return None, None, '访客要求人工处理或涉及投诉'
    for word in config['keywords']:
        if word.casefold() in question.casefold():
            return None, None, '命中转人工关键词「'+word+'」'
    if config['threshold'] and summary['score']>=config['threshold']:
        return None, None, f"意向评分达到 {config['threshold']} 分"
    if not docs:
        return None, None, '暂无有效公开客服资料'
    if _SECRET.search(question):
        return None, None, '咨询涉及敏感信息'
    skipped = (config['ask_missing'] and focus and prior_answers and
               any(prior_answers[0].endswith(prompt) for _,prompt in FIELDS.values()) and
               re.fullmatch(r'(?:跳过|先跳过|不方便|保密|暂不透露|不想说)[。！! ]*',question))
    match = _excerpt(question,docs,focus)
    if match:
        text, doc = match
    elif skipped:
        text, doc = '好的，已跳过。', focus['doc']
    elif (config['ask_missing'] and focus and prior_answers and not re.search(
            r'[?？]|多少|多久|如何|能否|怎么|可否|哪些|什么|吗|有无|为什么|报价|价格|费用|单价',question)
          and any(prior_answers[0].endswith(FIELDS[k][1]) for k in _extract([question]))):
        text, doc = '谢谢，已记录您的补充信息。', focus['doc']
    else:
        return None, None, '未找到可以直接引用的明确公开答复'
    follow = '还有其他问题可以继续留言，或输入“转人工”。'
    if config['ask_missing'] and not _NO.search(question) and not skipped:
        for key in config['fields']:
            prompt = FIELDS[key][1]
            if key not in summary['fields'] and not any(a.endswith(prompt) for a in prior_answers):
                follow = '如果方便，可以补充信息，也可以跳过或输入“转人工”。' + prompt
                break
    answer = text + '\n\n' + follow
    if documents.blocked(c, answer):
        return None, None, '命中禁止回答规则，请转人工核实'
    return answer, doc, ''


def simulate(c,u,agent_id,b):
    admin(u)
    agent = get(c,'sales_agents',agent_id)
    if agent['version']!=b.get('version'):
        fail('配置已更新，请刷新并重新测试。',409)
    questions = b.get('questions')
    if not isinstance(questions,list) or not 1<=len(questions)<=8:
        fail('模拟咨询每次支持 1 至 8 轮。')
    docs = _public(c,agent_id)
    revision = _revision(agent,docs)
    config = _workflow(json.loads(agent['workflow']))
    turns, answers, focus, reason = [], [], None, ''
    for raw in questions:
        if reason:
            fail('模拟已转人工，请重新开始。')
        turns.insert(0,clean(raw,1000,True))
        score, why = _score_turns(turns)
        summary = _summary(turns,dict(permission='待确认',score=score,reason=why),config)
        answer, doc, reason = _respond(c,config,docs,turns,summary,focus,answers)
        answers.insert(0,answer or WAITING)
        focus = {'doc':doc} if doc else None
    trial = _tested_by(u,revision)
    passed = agent['trial']==trial or len(answers)>int(bool(reason))
    if passed and agent['trial']!=trial:
        c.execute('UPDATE sales_agents SET trial=? WHERE id=?',(trial,agent_id))
        log(c,u,'模拟客户咨询 · 已命中公开资料',agent_id)
    return dict(answers=answers[::-1],insight=summary,handoff=reason,tested=passed)


def public_reply(c, thread_id, question):
    """Retrieve approved public excerpts without exposing the internal workflow."""
    site = int(setting(c, SITE, '0'))
    agent = get(c,'sales_agents',site) if site else None
    docs = _public(c,site)
    customer = one(c,'SELECT l.* FROM inbox i JOIN leads l ON l.id=i.lead WHERE i.id=?',thread_id)
    if not customer:
        return None
    if crm_plus.invalid(c,customer['id']):
        answer, reason = None, '原客户档案已标记无效，请人工核实'
    elif agent and agent['published']!=_revision(agent,docs):
        answer, reason = None, '销售员工或公开资料已变更，等待管理员复测并启用'
    else:
        config = _workflow(json.loads(agent['workflow']) if agent else {})
        focus = one(c, 'SELECT doc FROM chat_topics WHERE thread=? AND updated>=?', thread_id, now() - 1800)
        turns = messages(c,customer['id'])
        if not turns or turns[0]!=question:
            turns = [question] + turns[:11]
        prior = [r['text'] for r in allrows(c, """SELECT text FROM messages WHERE thread=?
                 AND role='ai' AND created>=? ORDER BY id DESC LIMIT 12""",thread_id,now()-1800)] if focus else []
        answer, doc, reason = _respond(c,config,docs,turns,_summary(turns,customer,config),focus,prior)
        if answer:
            c.execute('INSERT OR REPLACE INTO chat_topics(thread,doc,updated) VALUES(?,?,?)',
                      (thread_id, doc, now()))
    if reason:
        c.execute('UPDATE inbox SET handoff_reason=? WHERE id=?',(reason,thread_id))
    return answer
