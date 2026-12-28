"""Run py -3 -X utf8 qa/knowledge_flows.py with Playwright and Microsoft Edge.

Uses a disposable workspace and independent admin and sales sessions.
"""
from datetime import datetime, timedelta
from pathlib import Path
import secrets
import sys

from playwright.sync_api import expect, sync_playwright
from market_flows import DESKTOP, PHONE, test_service


def run(browser, url):
    errors = []
    password = secrets.token_urlsafe(20)
    unit = '华南销售'
    title = '海棠标准版交付周期'
    body = '海棠标准版交付周期为七个工作日，客户确认后安排专员交接。'
    updated = '海棠新版交付安排'
    question = '海棠标准版交付周期是多久？'
    private_title = '管理会议纪要'

    def new_page():
        context = browser.new_context(locale='zh-CN', viewport=DESKTOP, service_workers='block')
        context.route('**/*', lambda route: route.continue_()
                      if route.request.url.startswith(url+'/') else route.abort())
        page = context.new_page()
        page.set_default_timeout(12000)
        page.on('pageerror', lambda e: errors.append(f'JS {e}'))
        page.on('console', lambda m: errors.append(f'Console {m.text}') if m.type=='error' else None)
        page.on('response', lambda r: errors.append(f'HTTP {r.status} {r.url}') if r.status>=400 else None)
        page.on('requestfailed', lambda r: errors.append(f'Request {r.url} {r.failure}'))
        return page

    def check(page, tag):
        for size in (DESKTOP, PHONE):
            page.set_viewport_size(size)
            page.evaluate('() => new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))')
            inner, scroll = page.evaluate('() => [innerWidth, document.documentElement.scrollWidth]')
            if scroll>inner+1:
                errors.append(f'{tag}: overflow at {inner}px, width {scroll}px')
        page.set_viewport_size(DESKTOP)

    def navigate(page, key):
        target = page.locator(f'.nav-item[data-jump="{key}"]')
        group = target.locator('xpath=ancestor::details[1]')
        if group.count() and not group.evaluate('(el) => el.open'):
            group.locator('summary').click()
        target.click()
        expect(page.locator(f'.nav-item.on[data-jump="{key}"]')).to_be_visible()
        anchor={'knowledge':'.kb-ask','documents':'.jw-documents','hr':'.kb-work-form','legal':'.kb-work-form'}
        expect(page.locator(anchor[key])).to_be_visible()
        page.wait_for_load_state('networkidle')

    def request(page, path, method='GET', body=None, expected=200):
        response = page.request.fetch(url+'/api/'+path,method=method,headers={'X-Flow':'1'},data=body)
        assert response.status==expected, (path,response.status,response.text()[:350])
        return response.json()

    def click_result(page, selector, path, method='POST'):
        with page.expect_response(lambda r:r.url==url+'/api/'+path and r.request.method==method) as pending:
            page.locator(selector).click()
        result=pending.value
        assert result.ok,(path,result.status,result.text()[:350])
        return result.json()

    def register():
        page = new_page()
        el = page.locator
        page.goto(url)
        el('.access [name=org]').fill('知识库测试')
        el('.access [name=name]').fill('资料主管')
        el('.access [name=password]').fill(secrets.token_urlsafe(20))
        el('.access form button').click()
        expect(el('.hero')).to_be_visible()
        request(page,'users','POST',{'name':'销售甲','role':'sales','password':password})
        page.reload()
        expect(el('.hero')).to_be_visible()
        return page

    admin=register()
    member=new_page()
    el=admin.locator
    sales=member.locator
    member.goto(url)
    sales('.access [name=name]').fill('销售甲')
    sales('.access [name=password]').fill(password)
    sales('.access form button').click()
    expect(sales('.hero')).to_be_visible()

    def create(name,text,scope):
        el('.kb-add').click()
        el('.kb-edit [name=title]').fill(name)
        if scope=='admin':
            el('.kb-edit [name=library]').select_option('policy')
            expect(el('.kb-edit [name=scope]')).to_have_value('admin')
            expect(el('.kb-edit [name=audience]')).to_be_disabled()
        else:
            expect(el('.kb-edit [name=library]')).to_have_value('product')
        el('.kb-edit [name=scope]').select_option(scope)
        if scope=='unit':
            el('.kb-edit [name=unit]').fill(unit)
        el('#kb-doc-body').fill(text)
        check(admin, 'new document')
        result=click_result(admin,'.kb-edit [type=submit]','docs')
        expect(el('.kb-item').filter(has_text=name)).to_be_visible()
        return result['id']

    navigate(admin,'knowledge')
    expect(el('.kb-group')).to_have_count(13)
    for lib in request(admin,'documents/libraries')['libraries']:
        group=el(f'.kb-group[data-library="{lib["id"]}"]')
        expect(group).to_contain_text(lib['name'])
        expect(group).to_contain_text(lib['description'])
    private_id=create(private_title,'内部管理备忘，供管理员核对。','admin')
    doc_id=create(title,body,'unit')
    item=f'[data-doc="{doc_id}"]'
    first=next(d for d in request(admin,'docs') if d['id']==doc_id)
    assert (first['version'],first['scope'],first['unit'])==(1,'unit',unit)
    navigate(member,'knowledge')
    expect(sales('.kb-add')).to_have_count(0)
    expect(sales('.kb-item')).to_have_count(0)
    assert not request(member,'docs')
    assert not request(member,'documents')['items']
    print('PASS first save with restricted scope',flush=True)

    navigate(admin,'documents')
    el('[data-unit] [name=unit]').fill(unit)
    click_result(admin,'[data-unit] button','documents/units')
    expect(el('[data-unit] [name=unit]')).to_have_value(unit)
    navigate(member,'documents')
    expect(sales(item)).to_contain_text(title)
    expect(sales(f'[data-doc="{private_id}"]')).to_have_count(0)
    expect(sales('.history, [data-unit], [name=scope]')).to_have_count(0)
    assert not request(member,'documents')['units']
    navigate(member,'knowledge')
    expect(sales('.kb-item')).to_have_count(1)
    expect(sales('.kb-item')).to_contain_text(body)
    sales('.kb-item').click()
    expect(sales('.kb-modify, .kb-delete')).to_have_count(0)
    sales('.kb-close').click()
    sales('.kb-ask textarea').fill(question)
    answer=click_result(member,'.kb-ask [type=submit]','generate')
    assert [s['id'] for s in answer['sources']]==[doc_id],answer
    expect(sales('.kb-ref')).to_contain_text(title)
    sales('.kb-ref').click()
    expect(sales('.kb-dialog .kb-body')).to_have_text(body)
    sales('.kb-close').click()
    check(member,'member knowledge')
    for path,method in [('docs','POST'),('docs/'+str(doc_id),'PUT'),('docs/'+str(doc_id),'DELETE'),
                        ('documents/policy','POST'),('documents/units','POST'),('documents/resolve','POST'),
                        ('documents/rollback','POST'),('documents/history/'+str(doc_id),'GET')]:
        request(member,path,method,{} if method in ('POST','PUT') else None,403)
    print('PASS member access, cited Q&A, admin controls',flush=True)

    navigate(admin,'knowledge')
    el('.kb-item').filter(has_text=title).click()
    el('.kb-modify').click()
    expect(el('.kb-edit [name=scope]')).to_have_value('unit')
    expect(el('.kb-edit [name=unit]')).to_have_value(unit)
    el('.kb-edit [name=title]').fill(updated)
    el('.kb-edit [name=library]').select_option('aftercare')
    el('#kb-doc-body').fill('新版交付试行两周。')
    result=click_result(admin,'.kb-edit [type=submit]','docs/'+str(doc_id),'PUT')
    assert result['version']==2
    expect(el('.kb-item').filter(has_text=updated)).to_be_visible()
    expect(el('.kb-group[data-library="aftercare"] .kb-num')).to_have_text('1')
    request(admin,'documents/policy','POST',dict(id=doc_id,scope='team',unit='',expires=0,version=1),409)
    navigate(admin,'documents')
    el('.doc-search').fill('新版')
    expect(el(f'[data-doc="{private_id}"]')).to_be_hidden()
    el('.doc-search').fill('')
    el(item+' > summary').click()
    el(item+' .history').click()
    expect(el(item+' .doc-revs article')).to_have_text(body)
    expect(el(item+' .doc-revs summary')).to_contain_text(unit)
    el(item+' .doc-revs summary').click()
    check(admin,'version history')
    admin.once('dialog',lambda d:d.accept())
    result=click_result(admin,item+' [data-rev]','documents/rollback')
    assert result['version']==3
    expect(el(item+' > summary')).to_contain_text(title)
    restored=next(d for d in request(admin,'docs') if d['id']==doc_id)
    assert (restored['title'],restored['body'],restored['category'])==(title,body,'服务')
    assert (restored['scope'],restored['unit'])==('unit',unit)
    history=request(admin,'documents/history/'+str(doc_id))
    assert [(r['version'],r['title']) for r in history]==[(2,updated),(1,title)]
    print('PASS version history, stale edits, rollback preserves current policy and category',flush=True)

    el(item+' > summary').click()
    past=(datetime.now()-timedelta(days=1)).strftime('%Y-%m-%dT%H:%M')
    el(item+' [name=expires]').fill(past)
    result=click_result(admin,item+' button.primary','documents/policy')
    assert result['version']==4
    expect(el(item+' > summary')).to_contain_text('已下架')
    check(admin,'expired catalog')
    navigate(member,'documents')
    expect(sales(item)).to_have_count(0)
    navigate(member,'knowledge')
    expect(sales('.kb-item')).to_have_count(0)
    for p in (admin,member):
        assert not any(d['id']==doc_id for d in request(p,'docs'))
        answer=request(p,'generate','POST',dict(kind='knowledge',prompt=question))
        assert not any(s['id']==doc_id for s in answer['sources'])
        assert '七个工作日' not in answer['text']
    print('PASS expired content hidden from knowledge and retrieval',flush=True)

    navigate(admin,'documents')
    expect(el('[data-resolve]').first).to_be_visible()
    before=len(request(admin,'documents')['gaps'])
    el('[data-resolve]').first.click()
    expect(el('[data-resolve]')).to_have_count(before-1)
    el(item+' > summary').click()
    el(item+' [name=expires]').fill('')
    click_result(admin,item+' button.primary','documents/policy')
    expect(el(item+' > summary')).not_to_contain_text('已下架')
    assert [d['id'] for d in request(member,'docs')]==[doc_id]
    el('[data-unit] [name=unit]').fill('华南销售二组')
    click_result(admin,'[data-unit] button','documents/units')
    assert not request(member,'docs')
    print('PASS gap resolution, reactivation and exact department matching',flush=True)

    def choose(key):
        group=el(f'.kb-group[data-library="{key}"]')
        if not group.is_visible():
            el('.kb-toggle').click()
        group.click()
        expect(group).to_have_attribute('aria-pressed','true')

    navigate(admin,'knowledge')
    choose('faq')
    el('.kb-add').click()
    expect(el('[name=library]')).to_have_value('faq')
    el('.kb-edit [name=title]').fill('海棠交付答疑')
    el('[name=audience]').select_option('support')
    el('.kb-template summary').click()
    el('[data-field="客户常见问题"]').fill(question)
    el('[data-field="标准答案"]').fill(body)
    check(admin,'FAQ template')
    el('.kb-apply').click()
    expect(el('#kb-doc-body')).to_have_value('客户常见问题：'+question+'\n标准答案：'+body)
    faq=click_result(admin,'.kb-edit [type=submit]','docs')['id']
    expect(el('.kb-item')).to_contain_text('公开客服')
    el('.kb-ask textarea').fill(question)
    answer=click_result(admin,'.kb-ask [type=submit]','generate')
    assert [s['id'] for s in answer['sources']]==[faq],answer
    expect(el('.kb-ref')).to_contain_text('海棠交付答疑')
    choose('aftercare')
    expect(el('.kb-ref')).to_have_count(0)
    el('.kb-ask textarea').fill(question)
    answer=click_result(admin,'.kb-ask [type=submit]','generate')
    assert [s['id'] for s in answer['sources']]==[doc_id],answer
    choose('faq')
    el('.kb-item').click()
    el('.kb-modify').click()
    expect(el('[name=audience]')).to_have_value('support')
    el('[name=library]').select_option('product')
    expect(el('[name=audience]')).to_have_value('internal')
    expect(el('.kb-template')).to_contain_text('产品名称、参数、规格、功能')
    click_result(admin,'.kb-edit [type=submit]',f'docs/{faq}','PUT')
    expect(el('[data-library=product]')).to_have_attribute('aria-pressed','true')
    expect(el('[data-library=faq] .kb-num')).to_have_text('0')
    assert next(d for d in request(admin,'docs') if d['id']==faq)['audience']=='internal'
    print('PASS template, isolated citations, move to another library resets public use',flush=True)

    admin.set_viewport_size(PHONE)
    choose('blocked')
    expect(el('.kb-chat')).to_contain_text('规则测试')
    el('.kb-add').click()
    expect(el('.kb-edit [name=scope]')).to_have_value('admin')
    expect(el('.kb-edit [name=scope]')).to_be_disabled()
    el('.kb-edit [name=title]').fill('限制承诺收益')
    el('.kb-edit [name=triggers]').fill('保证收益、固定收益，保证收益')
    el('#kb-doc-body').fill('请交由负责人核实。')
    rule=click_result(admin,'.kb-edit [type=submit]','docs')['id']
    expect(el('.kb-item')).to_contain_text('保证收益、固定收益')
    check(admin,'rule testing')
    el('.kb-ask textarea').fill('能保证 收益吗？')
    hits=click_result(admin,'.kb-ask [type=submit]','documents/check')
    assert hits['blocked'] and hits['matches']==[dict(id=rule,title='限制承诺收益')]
    el('.kb-ref').click()
    el('.kb-modify').click()
    el('.kb-edit [name=triggers]').fill('稳赚不赔')
    click_result(admin,'.kb-edit [type=submit]',f'docs/{rule}','PUT')
    expect(el('.kb-item')).to_contain_text('稳赚不赔')
    navigate(admin,'documents')
    el('.doc-library').select_option('blocked')
    expect(el('[data-doc]:visible')).to_have_count(1)
    row=f'[data-doc="{rule}"]'
    el(row+' > summary').click()
    expect(el(row+' [name=scope]')).to_be_disabled()
    el(row+' .history').click()
    el(row+' .doc-revs summary').click()
    expect(el(row+' .doc-revs')).to_contain_text('保证收益、固定收益')
    admin.once('dialog',lambda d:d.accept())
    click_result(admin,row+' [data-rev]','documents/rollback')
    expect(el(row+' > summary')).to_contain_text('v3')
    el(row+' > summary').click()
    el(row+' [data-jump=knowledge]').click()
    expect(el('.kb-dialog .kb-triggers')).to_contain_text('保证收益')
    el('.kb-close').click()
    navigate(member,'knowledge')
    expect(sales('[data-library=blocked]')).to_be_disabled()
    expect(sales('[data-library=blocked] .kb-num')).to_have_count(0)
    expect(sales('.kb-shell')).not_to_contain_text('限制承诺收益')
    request(member,'documents/check','POST',{'question':'保证收益'},403)
    sales('.kb-ask textarea').fill('能保证收益吗？')
    blocked=click_result(member,'.kb-ask [type=submit]','generate')
    assert blocked['blocked'] and not blocked['sources']
    expect(sales('.kb-answer')).to_contain_text('已拦截')
    expect(sales('.kb-answer')).not_to_contain_text('请交由负责人核实')
    print('PASS mobile rule editor, admin check, trigger rollback and redaction for members',flush=True)

    for key,lib,topic,description in [
        ('hr','hiring','区域销售经理','区域销售经理需要熟悉工业品渠道。'),
        ('legal','contract','交付违约金','交付违约金应以双方确认的条款为准。')
    ]:
        request(admin,'docs','POST',dict(title=topic,body=description,library=lib))
        navigate(admin,key)
        if key=='hr':
            el('.kb-topic').fill(topic)
        el('#kb-text').fill(description)
        answer=click_result(admin,'.kb-start','generate')
        assert answer['sources'] and answer['sources'][0]['title']==topic,answer
        el('.kb-sources summary').click()
        el('.kb-sources .kb-ref').first.click()
        expect(el('.kb-dialog .kb-body')).to_contain_text(description)
        expect(el('.kb-dialog .kb-modify')).to_have_count(0)
        el('.kb-close').click()
        check(admin,'workspace '+key)
    print('PASS hiring and contract workspaces show the cited documents',flush=True)

    if '--screenshots' in sys.argv:
        for lib,name,description in [
            ('company','海棠科技企业介绍','公司介绍：为制造企业提供数字化交付与培训服务。'),
            ('sales','售前沟通要点','先了解客户团队规模、现有流程及期望交付时间。'),
            ('faq','试用与开通','客户常见问题：试用期结束后如何开通？\n标准答案：请联系客户经理确认。'),
            ('product','海棠标准版产品手册','产品名称：海棠标准版\n功能：订单进度、团队协同和交付提醒。'),
        ]:
            request(admin,'docs','POST',dict(title=name,body=description,library=lib))
        navigate(admin,'knowledge')
        expect(el('#notices .notice')).to_have_count(0)
        for width,height,device in [(1440,1000,'desktop'),(390,844,'phone')]:
            admin.set_viewport_size({'width':width,'height':height})
            admin.evaluate('window.scrollTo(0,0)')
            admin.screenshot(path=Path(__file__).with_name('knowledge-'+device+'.png'),full_page=True,animations='disabled')
        el('.kb-toggle').click()
        admin.screenshot(path=Path(__file__).with_name('knowledge-phone-directory.png'),full_page=True,animations='disabled')
    if errors:
        raise AssertionError('\n'.join(errors))
    print('PASS desktop and mobile layout without browser errors',flush=True)


def main():
    with test_service() as url, sync_playwright() as playwright:
        browser=playwright.chromium.launch(channel='msedge',headless=True)
        try:
            run(browser,url)
        finally:
            for context in browser.contexts:
                context.close()
            browser.close()


if __name__=='__main__':
    main()
