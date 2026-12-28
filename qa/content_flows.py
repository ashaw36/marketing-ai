"""CT02. Run py -3 -B -X utf8 qa/content_flows.py with Playwright and Edge."""
import re
import secrets

from playwright.sync_api import expect, sync_playwright
from market_flows import DESKTOP, PHONE, test_service


def exercise(browser, url):
    errors = []
    context = browser.new_context(viewport=DESKTOP, locale='zh-CN', service_workers='block')
    context.route('**/*', lambda route: route.continue_()
                  if route.request.url.startswith(url+'/') else route.abort())
    page = context.new_page()
    page.set_default_timeout(30000)
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.on('response', lambda r: errors.append(f'{r.status} {r.url}') if r.status >= 400 else None)
    el = page.locator
    prompt, platform, tone = (el('#page [name="'+field+'"]') for field in ('prompt', 'platform', 'tone'))
    title, body = el('.draft-title'), el('.studio-result .writing')

    def post(path, data):
        r = page.request.post(url+'/api/'+path, headers={'X-Flow': '1'}, data=data)
        assert r.ok, (path, r.text()[:300])
        return r.json()

    def submit(selector, path):
        with page.expect_response(lambda r: r.request.method == 'POST' and r.url == url+'/api/'+path) as pending:
            el(selector).click()
        r = pending.value
        assert r.ok, (path, r.text()[:300])
        return r.json()['id']

    def check_writer(kind):
        expect(page).to_have_url(url+'/#writing')
        expect(el('.tabs-flow .on[data-k]')).to_have_attribute('data-k', kind)
        expect(el('#jw-script')).to_have_count(0)

    def select(kind):
        el(f'.tabs-flow [data-k="{kind}"]').click()
        check_writer(kind)

    def reopen(i):
        page.goto(url+'/#queue')
        page.reload()  # Check persistence independently of the editor's in-memory state.
        with page.expect_response(url+f'/api/generations/{i}') as pending:
            el(f'[data-gid="{i}"][data-action="open"]').click()
        response = pending.value
        assert response.ok, (i, response.text()[:300])
        return response.json()

    def open_draft(i):
        page.goto(url+'/#works')
        el('.jw-tabs [data-kind="drafts"]').click()
        el(f'[data-draft="{i}"]').click()

    post('setup', dict(name='创作验收', password=secrets.token_urlsafe(20), org='临时创作空间'))
    post('docs', dict(library='marketing', audience='marketing', scope='team',
                      title='试饮说明', body='山野咖啡到店试饮请提前两天预约。'))
    # The editor route is not content, so it must not be matched by a blocked term.
    post('docs', dict(library='blocked', audience='internal', scope='admin',
                      title='禁答规则', body='联系主管', triggers=['writing']))
    page.goto(url+'/#writing')
    check_writer('content')
    tasks = {}
    for kind, channel, style, question in (
            ('geo', '企业官网', '知识科普', '山野咖啡到店试饮需要提前预约吗？'),
            ('campaign', '企业微信', '简短直接', '山野咖啡到店试饮，邀请已授权老客预约。'),
            ('benchmark', '快手', '故事叙述', '参考视频先展示山野咖啡果实，再邀请到店试饮。'),
            ('content', '小红书', '轻松自然', '介绍山野咖啡到店试饮流程，提示提前预约。')):
        select(kind)
        expect(prompt).to_have_value('')
        prompt.fill(question)
        platform.select_option(channel)
        tone.select_option(style)
        i = submit('#page form [type=submit]', 'generations')
        expect(body).to_have_value(re.compile('.+'), timeout=30000)
        tasks[kind] = (i, question, channel, style, title.input_value(), body.input_value())
        if kind == 'geo':
            expect(el('.studio-result details')).to_contain_text('试饮说明')
            title.fill('编辑中的问答')
            body.fill('临时草稿，尚未保存')
            prompt.fill('补充试饮说明')

    page.set_viewport_size(PHONE)
    select('geo')
    expect(title).to_have_value('编辑中的问答')
    expect(body).to_have_value('临时草稿，尚未保存')
    expect(prompt).to_have_value('补充试饮说明')
    expect(platform).to_have_value('企业官网')
    expect(tone).to_have_value('知识科普')
    page.set_viewport_size(DESKTOP)

    for kind, (i, question, channel, style, result_title, result_body) in tasks.items():
        task = reopen(i)
        assert task['kind'] == kind
        if kind == 'content':
            assert task['options']['editor'] == 'writing'
        check_writer(kind)
        expect(prompt).to_have_value(question)
        expect(platform).to_have_value(channel)
        expect(tone).to_have_value(style)
        expect(title).to_have_value(result_title)
        expect(body).to_have_value(result_body)
        if kind == 'geo':
            expect(el('.studio-result details')).to_contain_text('试饮说明')
            title.fill('问答修订版')
            geo = submit('[data-op="save"]', 'drafts')
    print('CT02 writing tabs and four persisted jobs OK')

    # Explicit composition keeps title, spoken script and publish copy separate.
    title.fill('试饮预约')
    body.fill('【口播】\n欢迎到店试饮。\n【分镜】\n门店外观\n【发布文案】\n请提前两天预约。')
    el('[data-op="compose"]').click()
    expect(el('#jw-title')).to_have_value('试饮预约')
    expect(el('#jw-script')).to_have_value('欢迎到店试饮。')
    expect(el('#jw-body')).to_have_value('请提前两天预约。')
    expect(el('#jw-platform')).to_have_value('小红书')
    saved = submit('[data-save]', 'drafts')
    open_draft(saved)
    check_writer('content')
    expect(body).to_have_value('欢迎到店试饮。\n\n【发布文案】\n请提前两天预约。')
    el('[data-op="compose"]').click()
    expect(el('#jw-script')).to_have_value('欢迎到店试饮。')
    expect(el('#jw-body')).to_have_value('请提前两天预约。')

    page.reload()
    expect(el('#jw-script')).to_have_count(0)
    el('#jw-product').fill('山野咖啡到店试饮请提前两天预约。')
    el('#jw-platform').select_option('快手')
    i = submit('#jw-brief [type=submit]', 'generations')
    expect(el('#jw-script')).to_have_value(re.compile('.+'), timeout=30000)
    script = el('#jw-script').input_value()
    assert 'editor' not in reopen(i)['options']
    expect(page).to_have_url(url+'/#create')
    expect(el('#jw-script')).to_have_value(script)
    expect(el('#jw-platform')).to_have_value('快手')
    expect(el('[data-script] details')).to_contain_text('试饮说明')
    print('CT02 one-click composition, saved script and queue reopen OK')

    open_draft(geo)
    check_writer('geo')
    expect(title).to_have_value('问答修订版')
    expect(body).to_have_value(tasks['geo'][-1])
    expect(prompt).to_have_value('')
    expect(el('.studio-result details')).to_have_count(0)
    hr = post('drafts', dict(kind='hr', title='招聘安排', body='本周安排面试。'))['id']
    post('drafts', dict(kind='content', title='新标题', body='另存的正文。'))
    open_draft(hr)
    expect(page).to_have_url(url+'/#library')
    expect(el('#dt')).to_have_value('招聘安排')
    expect(el('#page .writing')).to_have_value('本周安排面试。')
    el(f'#page button[data-id="{geo}"]').click()
    el('#dt').fill('未保存的标题')
    el('#page .writing').fill('文稿库编辑中的正文。')
    el('[data-act="write"]').click()
    check_writer('geo')
    expect(title).to_have_value('未保存的标题')
    expect(body).to_have_value('文稿库编辑中的正文。')
    for route, kind in (('campaign', 'campaign'), ('publish', 'content')):
        page.goto(url+'/#'+route)
        el('#dist-title').fill('草稿标题')
        el('#dist-body').fill('保留这段内容。')
        el('[data-dist="write"]').click()
        check_writer(kind)
        expect(title).to_have_value('草稿标题')
        expect(body).to_have_value('保留这段内容。')
    assert not errors, errors
    print('CT02 works, library, campaign and publishing entry points OK')
    context.close()


if __name__ == '__main__':
    expect.set_options(timeout=15000)
    with test_service() as address, sync_playwright() as driver:
        edge = driver.chromium.launch(channel='msedge', headless=True)
        try:
            exercise(edge, address)
        finally:
            edge.close()
