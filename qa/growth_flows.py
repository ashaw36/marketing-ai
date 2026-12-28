"""Isolated UI test. No data provider, real phone number or messaging gateway."""
import secrets
import time
from playwright.sync_api import expect, sync_playwright
from market_flows import DESKTOP, PHONE, test_service


def exercise(browser,url):
    context = browser.new_context(viewport=DESKTOP,locale='zh-CN',service_workers='block')
    context.route('**/*',lambda route: route.continue_() if route.request.url.startswith(url+'/') else route.abort())
    page=context.new_page()
    errors=[]
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.on('response', lambda r: errors.append(f'{r.status} {r.url}') if r.status>=400 else None)
    page.set_default_timeout(10000)
    el=page.locator

    def request(path,data,verb='POST'):
        r=page.request.fetch(url+'/api/'+path,method=verb,headers={'X-Flow':'1'},data=data)
        assert r.ok, (path,r.status,r.text()[:180])
        return r.json()

    request('setup',dict(org='获客验收',name='测试主管',password=secrets.token_urlsafe(16)))
    account=request('accounts',dict(channel='抖音',name='示例账号',remote_id='demo-shop'))['id']
    page.goto(url+'/#prospect')
    el('[data-pro=example]').click()
    el('[data-pro=use-amap]').click()
    expect(el('[data-source=amap]')).to_have_attribute('aria-pressed','true')
    expect(el('#aq-keyword')).not_to_have_value('')
    expect(el('#aq-prompt')).not_to_have_value('')
    el('[data-growth-list=map]').click()
    expect(el('.gw')).to_contain_text('暂无记录')
    el('[data-gw=close]').click()
    plan=request('prospect/plans',dict(source='local',kind='business',need='寻找门店',region='成都',
            industry='餐饮',keywords=['咖啡店']))['id']
    request(f'prospect/plans/{plan}/local',dict(rows=[dict(company='咖啡演示店',note='虚构企业资料',channel_id='demo-buyer')]))
    page.goto(url+'/#prospect')
    el('[data-growth-id]').first.click()
    el('.gw [name=favorite]').check()
    el('.gw [name=target]').check()
    el('.gw [name=tags]').fill('咖啡，门店')
    el('[data-gw=mark]').click()
    expect(el('.gw')).to_contain_text('已保存收藏')
    el('[data-gw=saved]').click()
    el('[data-gw=filter-target]').click()
    expect(el('.gw-result')).to_contain_text('咖啡演示店')
    el('.gw-result').click()
    el('.gw [name=product]').fill('商用咖啡机')
    el('[data-gw=analyze]').click()
    expect(el('.gw-analysis b')).to_have_count(6)
    page.set_viewport_size(PHONE)
    assert el('.gw').evaluate('d=>d.scrollWidth<=d.clientWidth+1')
    el('[data-gw=import]').click()
    expect(el('[data-gw=crm]')).to_contain_text('客户档案')
    el('[data-gw=plan]').click()
    el('[data-gw=preview]').click()
    expect(el('.gw-preview')).to_contain_text('排除 1 位')
    expect(el('[data-gw=confirm]')).to_be_disabled()
    r=page.request.get(url+'/api/leads/1').json()['lead']
    assert r['tags']==['咖啡','门店']
    request('leads/1/identity',dict(channel='抖音',target='demo-buyer',permission='已授权',scope='测试回访',
              proof='虚构授权',expires=int(time.time())+86400*5,version=r['version']),'PUT')
    el('[data-gw=preview]').click()
    expect(el('.gw-preview')).to_contain_text('测试回访')
    el('.gw [name=rounds]').fill('2')
    expect(el('[data-gw=confirm]')).to_have_count(0)
    el('[data-gw=preview]').click()
    expect(el('.gw-preview')).to_contain_text('排除 1 位')
    el('.gw [name=rounds]').fill('1')
    el('[data-gw=preview]').click()
    el('[data-gw=confirm]').click()
    expect(page).to_have_url(url+'/#nurture')
    saved=page.request.get(url+'/api/nurture/plans').json()[0]
    assert saved['account']==account and saved['status']=='pending'
    assert page.request.get(url+'/api/jobs').json()==[]
    result=request('leads/batch',dict(rows=[
        dict(company='测试同名店',city='成都',note='展会咨询',source='展会'),
        dict(company='测试同名店',city='成都',note='供应商咨询',source='广告'),
        dict(company='测试甲店',phone='02800000000',source='展会'),
        dict(company='测试乙店',phone='02800000000',source='广告')]))
    assert result['added']==2 and len(result['reviews'])==2
    page.goto(url+'/#leads')
    page.on('dialog',lambda d:d.accept())
    el('[data-growth-list=review]').click()
    el('.gw-result').filter(has_text='测试乙店').click()
    expect(el('.gw')).to_contain_text('不同企业共用电话')
    el('[data-gw=separate]').click()
    expect(el('[data-gw=crm]')).to_contain_text('客户档案')
    el('[data-gw=back]').click()
    el('.gw-result').filter(has_text='测试同名店').click()
    expect(el('.gw')).to_contain_text('同城同名企业')
    el('[data-gw^=merge-]').click()
    expect(el('[data-gw=crm]')).to_contain_text('客户档案')
    el('[data-gw=back]').click()
    expect(el('.gw')).to_contain_text('暂无待核对身份')
    merged=page.request.get(url+'/api/leads/'+str(result['ids'][0])).json()['lead']
    assert set(merged['sources'])=={'展会','广告'}
    assert not errors,errors
    context.close()
    print('PASS prospect to map, shortlist, report, CRM, consent and pending follow-up')


if __name__=='__main__':
    with test_service() as url, sync_playwright() as pw:
        browser=pw.chromium.launch(channel='msedge',headless=True)
        try:
            exercise(browser,url)
        finally:
            browser.close()
