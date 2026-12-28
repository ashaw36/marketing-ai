"""Run py -3 -B -X utf8 qa/sales_flows.py with Playwright and Edge."""
import secrets
from playwright.sync_api import expect, sync_playwright
from market_flows import DESKTOP, PHONE, test_service


def exercise(browser,url):
    errors=[]
    def new_page(size):
        context=browser.new_context(viewport=size,locale='zh-CN',service_workers='block')
        context.route('**/*', lambda route: route.continue_()
                      if route.request.url.startswith(url+'/') else route.abort())
        page=context.new_page()
        page.set_default_timeout(10000)
        page.on('pageerror',lambda e:errors.append(str(e)))
        page.on('response',lambda r:errors.append(f'{r.status} {r.url}') if r.status>=400 else None)
        page.on('dialog',lambda dialog:dialog.accept())
        return page

    page=new_page(DESKTOP)
    el=page.locator
    headers={'X-Flow':'1'}
    def post(path,body):
        result=page.request.post(url+'/api/'+path,data=body,headers=headers)
        assert result.ok,(path,result.text()[:300])
        return result.json()

    def fit():
        for size in (PHONE,DESKTOP):
            page.set_viewport_size(size)
            actual=page.evaluate('() => document.documentElement.scrollWidth')
            assert actual<=size['width']+1,(actual,size)

    post('setup',dict(name='主管',password=secrets.token_urlsafe(20),org='接待测试'))
    post('docs',dict(library='faq',audience='support',scope='team',
                     title='门店营业时间',body='门店营业时间为早上九点至下午五点。'))
    post('docs',dict(library='sales',audience='internal',scope='team',title='接待流程',body='内部员工参考。'))
    post('docs',dict(library='blocked',audience='internal',scope='admin',title='禁答规则',
                     body='联系门店主管',triggers=['折扣上限']))
    page.goto(url+'/#inbox')
    el('[data-tab="agents"]').click()
    el('.jw-sales-main [name="role"]').select_option('预约接待')
    for key,value in dict(name='试饮顾问',product='试饮',persona='耐心简洁',goal='了解试饮意向',keywords='团购').items():
        el(f'.jw-sales-main [name="{key}"]').fill(value)
    expect(el('[name="doc"]')).to_have_count(2)
    el('[data-library]').select_option('sales')
    el('[name="doc"]:visible').check()
    el('[data-library]').select_option('faq')
    el('[name="doc"]:visible').check()
    expect(el('[data-doc-count]')).to_contain_text('已选 2 份，其中 1 份可用于官网')
    el('[data-doc-search]').fill('接待')
    expect(el('[data-doc-count]')).to_contain_text('未找到匹配资料')
    el('[data-doc-search]').clear()
    el('[name="ask_missing"]').check()
    fit()
    el('.jw-sales-main [type=submit]').first.click()
    expect(el('[data-use]')).to_be_disabled()
    expect(el('[name="doc"]:checked')).to_have_count(2)
    el('[data-library]').select_option('sales')
    el('[data-doc-search]').fill('流程')
    expect(el('[data-edited]')).to_be_empty()
    el('[data-trial] input').fill('门店折扣上限？')
    el('[data-trial] button').click()
    expect(el('[data-report]')).to_contain_text('命中禁止回答规则')
    expect(el('[data-use]')).to_be_disabled()
    el('[data-reset]').click()
    ask='门店几点营业？'
    el('[data-trial] input').fill(ask)
    el('[data-trial] button').click()
    expect(el('.jw-sales-chat')).to_contain_text('早上九点')
    expect(el('[data-use]')).to_be_enabled()
    el('[data-trial] input').fill('咨询团购')
    el('[data-trial] button').click()
    expect(el('[data-report]')).to_contain_text('命中转人工关键词')
    fit()
    el('[data-use]').click()
    expect(el('[data-test-state]')).to_contain_text('已用于官网')
    el('[data-setup]').click()
    el('[name="enabled"]').check()
    el('[data-page=settings] [type=submit]').click()
    expect(el('[data-enabled]')).to_contain_text('已开启')

    visitor=new_page(PHONE)
    visitor.goto(url+'/chat')
    v=visitor.locator
    v('#grant').check()
    v('#text').fill(ask)
    v('[type=submit]').click()
    expect(v('#history')).to_contain_text('早上九点')
    v('#text').fill('团购 20 盒，预算 2000 元，我的微信号 wx_demo123')
    v('#register').check()
    v('[type=submit]').click()
    expect(v('#history')).to_contain_text('等待工作人员接手')
    expect(v('#register')).not_to_be_checked()
    el('[data-tab="messages"]').click()
    el('[data-refresh]').click()
    el('[data-thread]').click()
    expect(el('[data-state]')).to_contain_text('团购')
    expect(el('[data-facts]')).to_be_visible()
    expect(el('[data-facts]')).to_contain_text('2000 元')
    fit()
    items=page.request.get(url+'/api/inbox',headers=headers).json()['items']
    assert len(items)==1
    lead=items[0]['lead']
    record=page.request.get(f'{url}/api/leads/{lead}',headers=headers).json()['lead']
    assert record['channel_id']=='wx_demo123' and record['permission']=='待确认'

    # The test page emulates the two read-only WeCom views. CRM assignment and
    # draft generation still exercise real workspace endpoints, without sending.
    page.route(url+'/api/wecom',lambda route:route.fulfill(json={
        'enabled':True,'worker':True,'missing':[],'accounts':[],
        'items':[dict(id=7,name='试饮客户',lead=lead,account='本地演示',last=ask,updated=1799000000)]}))
    page.route(url+'/api/wecom/threads/7',lambda route:route.fulfill(json={
        'remaining':5,'until':1899000000,'messages':[
            dict(id=1,body=ask,role='customer',created=1799000000,author='试饮客户')]}))
    page.goto(url+'/#wecom')
    el('.kf-item').click()
    el('.kf-detail summary').click()
    select=el('[data-sales-card] select')
    expect(select).to_have_value('1')
    el('[data-sales-memory]').check()
    select.select_option('0')
    expect(select).to_be_enabled()
    expect(select).to_have_value('0')
    expect(el('[data-sales-memory]')).to_be_checked()
    select.select_option('1')
    expect(select).to_be_enabled()
    el('[data-assist]').click()
    expect(el('[data-suggestion] p')).to_contain_text('早上九点')
    expect(el('.kf-editor textarea')).to_have_value('')
    fit()
    assert not errors,errors


if __name__=='__main__':
    with test_service() as address,sync_playwright() as driver:
        edge=driver.chromium.launch(channel='msedge',headless=True)
        try:
            exercise(edge,address)
            print('Sales web flows OK')
        finally:
            edge.close()
