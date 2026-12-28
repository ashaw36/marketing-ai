"""Test for the full app against a local fake social feed.

Run with the same interpreter used for requirements.txt, plus Playwright and Edge.
"""
import os,sys,tempfile,time,secrets,threading,socket
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
from market_flows import APP,DESKTOP,PHONE
with tempfile.TemporaryDirectory() as tmp:
    sys.path.insert(0,str(APP))
    os.environ.update(PYTHON_DOTENV_DISABLED='1',FLOW_DATA=tmp,FLOW_WORKER='0',FLOW_LOCAL='0',
        SOCIAL_SEARCH_URL='https://feed.invalid',SOCIAL_SEARCH_TOKEN='fake',
        AI_MODEL='',AI_BASE_URL='',AI_API_KEY='',COOKIE_SECURE='0',SETUP_CODE='',
        DELIVERY_URL='',FLOW_WEBHOOK_SECRET='',WECOM_KF_ENABLED='0',FLOW_BACKUP_DIR='')
    import uvicorn,app,acquisition
    feed=iter([
        dict(type='message',text='想了解价格',channel_id='demo-visitor',external_id='evt1'),
        dict(type='form',text='表单留资',phone='+86 13800000000',channel_id='',external_id='evt2'),
        dict(type='message',text='补充咨询报价',phone='13800000000',channel_id='demo-second',external_id='evt3')
    ])
    def fake(*a,**kw):
        assert a[1]=='https://feed.invalid'
        item=next(feed)
        return dict(mode='own',target='demo',items=[dict(item,
            consent=item['type']=='message',consent_scope='报价咨询',consent_expires=int(time.time())+86400,
            can_store_contact=True,consent_proof='测试许可')],next_cursor=item['external_id'])
    acquisition._query=fake
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        port=sock.getsockname()[1]
    url=f'http://127.0.0.1:{port}'
    server=uvicorn.Server(uvicorn.Config(app.app,host='127.0.0.1',port=port,log_level='warning',access_log=False))
    thread=threading.Thread(target=server.run)
    thread.start()
    try:
        with sync_playwright() as pw:
            browser=pw.chromium.launch(channel='msedge',headless=True)
            ctx=browser.new_context(viewport=DESKTOP,locale='zh-CN',service_workers='block')
            ctx.route('**/*',lambda route:route.continue_() if route.request.url.startswith(url+'/') else route.abort())
            page=ctx.new_page()
            page.set_default_timeout(7000)
            errors=[]
            page.on('pageerror',lambda e:errors.append(str(e)))
            def post(path,data):
                response=page.request.post(url+'/api/'+path,headers={'X-Flow':'1'},data=data)
                assert response.ok,response.text()[:100]
                return response.json()
            el=page.locator
            post('setup',dict(org='隔离验收',name='主管',password=secrets.token_urlsafe(16)))
            post('accounts',dict(channel='抖音',remote_id='demo',name='演示门店'))
            i=post('prospect/plans',dict(mode='own',target='demo',need='自有咨询',source='social',kind='comments',platform='抖音'))['id']
            post(f'prospect/plans/{i}/search',{})
            page.goto(url+'/#prospect')
            el('[data-growth-list=draft]').click()
            el('.gw-result').click()
            expect(el('.gw')).to_contain_text('报价咨询')
            el('[name=dm]').fill('您好，您对设备有什么使用要求？')
            el('[data-gw=analyze]').click()
            expect(el('.gw-analysis')).to_be_visible()
            expect(el('[name=dm]')).to_have_value('您好，您对设备有什么使用要求？')
            page.set_viewport_size(PHONE)
            assert el('.gw').evaluate('d=>d.scrollWidth<=d.clientWidth+1')
            el('[data-gw=submit]').click()
            expect(el('.gw')).to_contain_text('已提交任务')
            el('[data-gw=campaign]').click()
            expect(el('#page')).to_contain_text('社媒私信')
            jobs=page.request.get(url+'/api/jobs').json()
            assert jobs[0]['status']=='pending' and not jobs[0]['tries']
            assert not errors,errors
            print('PASS authorized inbound inquiry, draft editing, review queue, no outgoing call')
            post(f'prospect/plans/{i}/search',{})
            post(f'prospect/plans/{i}/search',{})
            page.goto(url+'/#leads')
            el('[data-growth-list=review]').click()
            el('.gw-result').click()
            expect(el('.gw')).to_contain_text('手机号相同，平台身份待核对')
            expect(el('[name=grant]')).not_to_be_checked()
            el('[name=grant]').check()
            page.once('dialog',lambda dialog:dialog.accept())
            el('[data-gw^=merge-]').click()
            expect(el('.gw')).to_contain_text('报价咨询')
            expect(el('[name=dm]')).to_be_visible()
            assert page.request.get(url+'/api/jobs').json()==jobs
            assert not errors,errors
            print('PASS same-account form and DM linked after separate review, no automatic delivery')
            browser.close()
    finally:
        server.should_exit=True
        thread.join(15)
