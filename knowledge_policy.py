"""Knowledge directory, legacy category compatibility, and local phrase rules."""
import json
import unicodedata
from fastapi import APIRouter, Depends
from security import current
from store import admin, allrows, choice, clean, db, fail, one

router = APIRouter(prefix='/api/documents')
PUBLIC = {'company','product','faq','case','aftercare','marketing'}
SALES = {'company','product','faq','case','aftercare','sales'}
PRIVATE = {'price','policy','contract','hiring','blocked'}
AUDIENCES = {'support':'公开客服', 'marketing':'公开营销'}
DIRECTORY = (
    ('company','企业','building-2','公司介绍、发展历程、企业优势'),
    ('product','产品','package','产品名称、参数、规格、功能'),
    ('price','价格','tags','产品价格、报价规则、优惠权限'),
    ('sales','销售','messages-square','销售话术、谈判经验、异议处理'),
    ('faq','FAQ','circle-help','客户常见问题、标准答案'),
    ('case','案例','book-open-check','客户案例、应用效果'),
    ('aftercare','售后','headset','售后流程、退换货、质保规则'),
    ('marketing','内容营销','megaphone','品牌定位、内容风格、宣传要求'),
    ('hiring','招聘','user-round-search','公司岗位、招聘条件、薪酬范围'),
    ('policy','制度','clipboard-list','员工制度、内部流程'),
    ('contract','合同','file-text','合同模板、企业标准条款'),
    ('blocked','禁止回答','shield-alert','商业机密、禁止承诺、敏感信息'),
)
LIBRARIES = {k:dict(id=k, name=name+'知识库', description=description, fields=description.split('、'),
                    icon=icon, public=k in PUBLIC, sales=k in SALES)
             for k,name,icon,description in DIRECTORY}
CATEGORIES = {k:name for k,name,_,_ in DIRECTORY}
CATEGORIES.update(aftercare='服务', sales='话术', faq='常见问题')
LEGACY = {v:k for k,v in CATEGORIES.items()}
LEGACY.update({item['name']:k for k,item in LIBRARIES.items()})
LEGACY.update({'公司':'company','售后':'aftercare','销售':'sales','销售话术':'sales','FAQ':'faq',
               '公开客服':'faq','公开营销':'marketing','禁止回答':'blocked','报价':'price'})
RESTRICTED = '该问题涉及受限信息，请联系有权限的负责人。'


def migrate(c):
    c.execute("""CREATE TABLE IF NOT EXISTS doc_libraries(
        doc INTEGER PRIMARY KEY REFERENCES docs(id) ON DELETE CASCADE,
        library TEXT NOT NULL, triggers TEXT NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS doc_library_history(
        history INTEGER PRIMARY KEY REFERENCES doc_history(id) ON DELETE CASCADE,
        library TEXT NOT NULL, triggers TEXT NOT NULL, scope TEXT NOT NULL, unit TEXT NOT NULL)""")
    c.execute('CREATE INDEX IF NOT EXISTS library_lookup ON doc_libraries(library)')
    # Unstructured legacy rule notes are admin-only and inert until explicitly configured.
    for category,library in LEGACY.items():
        if library == 'blocked':
            c.execute("""INSERT OR IGNORE INTO doc_libraries SELECT id,'blocked','[]'
                         FROM docs WHERE category=?""",(category,))
    c.execute("""INSERT INTO doc_policies(doc,scope,unit,expires,version)
                 SELECT doc,'admin','',0,1 FROM doc_libraries WHERE library='blocked'
                 ON CONFLICT(doc) DO UPDATE SET scope='admin',unit='' WHERE scope!='admin'""")


def enrich(row):
    row['library'] = row.get('library') or LEGACY.get(row['category'],'other')
    row['audience'] = next((k for k,v in AUDIENCES.items() if v==row['category']), 'internal')
    row['triggers'] = json.loads(row.get('triggers') or '[]') if row['library']=='blocked' else []
    return row


def prior(c, doc):
    if not doc:
        return {}
    return enrich({**doc, **(one(c,'SELECT library,triggers FROM doc_libraries WHERE doc=?',doc['id']) or {})})


def normalize(text):
    # Keep letters and digits, ignoring punctuation, full-width variants and invisible separators.
    return ''.join(ch for ch in unicodedata.normalize('NFKC',text).casefold() if ch.isalnum())


def classify(b, previous):
    category = clean(b.get('category', previous.get('category')),24) or '其他'
    # Old clients write category alone. An unchanged legacy category must preserve the
    # precise new library, in particular when multiple libraries support public answers.
    legacy = category != previous.get('category') and 'library' not in b
    library = LEGACY.get(category,'other') if legacy else b.get('library',previous.get('library'))
    if not isinstance(library,str) or library not in (*LIBRARIES,'other'):
        fail('请选择有效知识库')
    if legacy and previous.get('library') in PRIVATE and category in AUDIENCES.values():
        fail('受限资料不能直接发布，请先核对知识库和正文')
    if previous and (library=='blocked') != (previous['library']=='blocked'):
        fail('禁止回答规则与普通资料不可相互转换')
    if legacy:
        audience = next((k for k,v in AUDIENCES.items() if category==v),'internal')
    else:
        default = previous.get('audience','internal') if library==previous.get('library') else 'internal'
        audience = choice(b.get('audience',default), ('internal',*AUDIENCES))
    if audience!='internal' and library not in PUBLIC:
        fail('这类资料仅供内部使用，不可公开')
    if library=='other' and category in LEGACY:
        fail('请选择原自定义分类或指定知识库')
    if not legacy and (library!=previous.get('library') or audience!=previous.get('audience')):
        category = AUDIENCES.get(audience,CATEGORIES.get(library,category))
    elif not legacy and library!='other':
        category = previous['category']
    triggers = b.get('triggers',previous.get('triggers',[]))
    if library=='blocked':
        if previous and not previous['triggers'] and 'triggers' not in b and category==previous['category']:
            return library,category,'[]'
        if not isinstance(triggers,list) or not 1<=len(triggers)<=40:
            fail('请设置 1 至 40 个触发词')
        unique = {}
        for raw in triggers:
            word = clean(raw,60,True)
            token = normalize(word)
            if len(token)<2 or len(word)<2:
                fail('每项触发词至少包含两个文字或数字')
            unique.setdefault(token,word)
        triggers = list(unique.values())
    elif triggers:
        fail('仅禁止回答知识库可设置触发词')
    return library,category,json.dumps(triggers,ensure_ascii=False)


def rules(c):
    rows = allrows(c,"""SELECT d.id,d.title,k.triggers FROM doc_libraries k
        JOIN docs d ON d.id=k.doc LEFT JOIN doc_policies p ON p.doc=d.id
        WHERE k.library='blocked' AND (coalesce(p.expires,0)=0 OR p.expires>unixepoch())
        ORDER BY d.id DESC""")
    return [(r['id'],r['title'],[normalize(word) for word in json.loads(r['triggers'])]) for r in rows]


def matches(active, text):
    if not active or not text:
        return []
    value = normalize(text)
    return [dict(id=i,title=title) for i,title,words in active if any(w and w in value for w in words)]


def blocked(c, *texts):
    active = rules(c)
    return any(matches(active, text) for text in texts)


@router.get('/libraries')
def libraries(u=Depends(current)):
    return dict(libraries=list(LIBRARIES.values()),admin=u['role']=='admin')


@router.post('/check')
def check(b:dict,u=Depends(current)):
    admin(u)
    with db() as c:
        hits = matches(rules(c),clean(b.get('question'),10000,True))
        return dict(blocked=bool(hits),matches=hits)
