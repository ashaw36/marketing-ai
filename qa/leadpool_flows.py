"""Run py -3 -B -X utf8 qa/leadpool_flows.py with Playwright and Edge."""
import secrets

from playwright.sync_api import expect, sync_playwright
from market_flows import DESKTOP, PHONE, test_service


def exercise(browser, url):
    errors = []
    context = browser.new_context(viewport=DESKTOP, locale='zh-CN', service_workers='block')
    context.route('**/*', lambda route: route.continue_() if route.request.url.startswith(url+'/') else route.abort())
    page = context.new_page()
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.on('response', lambda r: errors.append(f'{r.status} {r.url}') if r.status>=400 else None)
    page.set_default_timeout(12000)
    el = page.locator

    def post(path, data):
        result = page.request.post(url+'/api/'+path, headers={'X-Flow':'1'}, data=data)
        assert result.ok, (path,result.status,result.text()[:300])
        return result.json()

    post('setup', dict(org='线索池测试',name='管理员',password=secrets.token_urlsafe(20)))
    post('leads/batch', dict(rows=[dict(name='甲方'),dict(name='乙方')]))
    page.goto(url+'/#leads')
    expect(el('[data-pick]')).to_have_count(2)
    el('[data-check-page]').check()
    expect(el('[data-growth-batch]')).to_have_attribute('data-growth-batch','2,1')
    el('[data-growth-batch]').click()
    expect(el('.gw')).to_contain_text('授权回访 · 2 位客户')
    el('[data-gw=close]').click()
    el('[data-crm=bulk]').click()
    el('.crm-modal [name=tags]').fill('试用，外地')
    el('.crm-modal button[type=submit]').click()
    expect(el('.crm-segment')).to_have_count(2)

    # The CRM drawer must see updates made in the nested analysis dialog.
    el('[data-open] .crm-name').first.click()
    el('[data-growth-lead]').click()
    el('.gw [name=product]').fill('试用产品')
    el('[data-gw=analyze]').click()
    expect(el('.gw-analysis b')).to_have_count(6)
    el('[data-gw=visit]').click()
    el('[data-gw=create]').click()
    expect(el('.crm-tasks')).to_contain_text('拜访')
    el('[data-gw=close]').click()
    el('[data-crm=bulk-customer]').click()
    el('.crm-modal button[type=submit]').click()
    expect(el('.crm-profile')).to_contain_text('正式客户')
    el('.crm-panel [data-crm=close]').click()
    el('[name=lifecycle]').select_option('customer')
    expect(el('[data-pick]')).to_have_count(1)

    el('[data-crm=import]').click()
    el('#aq-file').set_input_files(dict(name='ads.csv',mimeType='text/csv',
                                       buffer='客户姓名,投放平台,咨询内容\n王女士,示例媒体,能否发报价'.encode()))
    el('#aq-campaign').fill('春季活动')
    el('[data-do=run]').click()
    expect(el('.aq-preview')).to_contain_text('广告投放 · 春季活动 · 示例媒体')
    el('[data-do=all]').click()
    el('[data-do=save]').click()
    el('[data-do=leads]').click()
    expect(el('[data-pick]')).to_have_count(1)
    expect(el('[data-check-page]')).to_be_checked()
    with page.expect_download() as download:
        el('[data-crm=export-chosen]').click()
    csv = download.value.path().read_text(encoding='utf-8-sig')
    assert '王女士' in csv and '甲方' not in csv and '乙方' not in csv
    el('[data-batch-filter] button').click()
    expect(el('[data-pick]')).to_have_count(3)

    page.set_viewport_size(PHONE)
    el('[data-check-page]').check()
    expect(el('.crm-bulk [data-selected]')).to_be_visible()
    assert page.evaluate('document.documentElement.scrollWidth')<=PHONE['width']+1
    el('.crm-bulk select').select_option('invalidate')
    el('[data-crm=bulk]').click()
    el('.crm-modal [name=proof]').fill('资料待核实')
    el('.crm-modal button[type=submit]').click()
    expect(el('.crm-results .crm-tag.red')).to_have_count(3)
    assert not errors, errors
    context.close()


if __name__=='__main__':
    with test_service() as address,sync_playwright() as driver:
        edge = driver.chromium.launch(channel='msedge',headless=True)
        try:
            exercise(edge,address)
            print('Lead pool web flows OK')
        finally:
            edge.close()
