"""Offline Edge acceptance. Run py -3 -X utf8 qa/presenter_flows.py.

Real local packaging uses a checked-in product demo. The commercial branch
has a simulated API to verify cost controls without using any paid service.
"""
from datetime import date, timedelta
import re
import secrets
import struct
import time
import zlib

from playwright.sync_api import expect, sync_playwright
from market_flows import APP, DESKTOP, PHONE, test_service


def graphic():
    def chunk(name, contents):
        return struct.pack('!I',len(contents))+name+contents+struct.pack('!I',zlib.crc32(name+contents))
    data = (b'\x00'+b'\x28\xb3\x87'*256+b'\xff\xdd\x66'*256)*512
    return (b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('!2I5B',512,512,8,2,0,0,0))+
            chunk(b'IDAT',zlib.compress(data))+chunk(b'IEND',b''))


def run(page,url):
    errors=[]
    el=page.locator
    page.set_default_timeout(14000)
    page.on('pageerror',lambda e:errors.append(str(e)))
    page.on('response',lambda r:errors.append(f'{r.status} {r.url}') if r.status>=400 else None)
    page.on('console',lambda m:errors.append(m.text) if m.type=='error' else None)

    def check(tag):
        for size in (DESKTOP,PHONE):
            page.set_viewport_size(size)
            page.evaluate('() => new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)))')
            width,extent=page.evaluate('() => [innerWidth,document.documentElement.scrollWidth]')
            if extent>width+1:
                errors.append(f'{tag} overflow {width} -> {extent}')
        page.set_viewport_size(DESKTOP)

    def click(key,code=''):
        el(f'[data-ps="{key}"]'+(f'[data-id="{code}"]' if code else '')).click()

    def save(url_path):
        with page.expect_response(lambda r:r.url==url+'/api/'+url_path and r.request.method=='POST') as pending:
            el('#ps-modal button[type=submit]').first.click()
        result=pending.value
        assert result.ok,(result.status,result.text()[:250])
        expect(el('.ps-dialog')).not_to_be_visible()
        return result.json()

    def common(name):
        el('#ps-modal [name=name]').fill(name)
        el('#ps-modal [name=proof]').fill('仅限临时自动化验收')
        el('#ps-modal [name=expires]').fill((date.today()+timedelta(days=5)).isoformat())
        el('#ps-modal [name=authorized]').check()

    def upload(kind):
        el(f'[data-slot="{kind}"] [data-ps=upload]').click()
        data=APP/'示例'/'咖啡店试饮.mp4' if kind=='face' else {
            'name':'sample.png','mimeType':'image/png','buffer':graphic()}
        el('#ps-modal [type=file]').set_input_files(data)
        common('测试素材 '+kind)
        check('upload '+kind)
        save('presenter/files')
        expect(el('#ps-'+kind)).not_to_have_value('')

    page.goto(url)
    el('.access [name=org]').fill('数字人验收')
    el('.access [name=name]').fill('测试管理员')
    el('.access [name=password]').fill(secrets.token_urlsafe(20))
    el('.access form button').click()
    expect(el('.hero')).to_be_visible()

    def local():
        el('.nav-item[data-jump=avatars]').click()
        expect(el('.ps-work')).to_be_visible()
        legacy=el('details:has(> [data-old]) > summary')
        legacy.click()
        expect(el('#av-request')).to_be_visible()
        legacy.click()
        expect(el('[data-ps=mode][data-id=pack]')).to_have_attribute('aria-pressed','true')
        expect(el('[data-ps-mode-help]')).to_contain_text('不会生成新口型')
        expect(el('[data-start]')).to_be_disabled()
        check('empty editor')
        upload('face')
        el('#ps-form [name=title]').fill('咖啡店试饮')
        el('#ps-form [name=script]').fill('咖啡店试饮活动介绍。欢迎到店体验。')
        click('options')
        upload('product')
        upload('logo')
        click('cut')
        expect(el('.ps-product')).to_be_visible()
        click('cut')
        expect(el('.ps-product')).not_to_be_visible()
        el('#ps-form [name=highlight]').fill('试饮，体验')
        el('#ps-form [name=ratio]').select_option('16:9')
        el('#ps-form [name=resolution]').select_option('1080')
        expect(el('[data-ps-preview-info]')).to_contain_text('16:9 · 1080p')
        check('brand preview')
        el('#ps-form [name=resolution]').select_option('720')
        el('#ps-form [name=ratio]').select_option('9:16')
        el('.ps-work [name=confirmed]').check()
        with page.expect_response(lambda r:r.url==url+'/api/presenter/jobs' and r.request.method=='POST') as pending:
            el('.ps-work [data-start]').click()
        result=pending.value
        assert result.ok,result.text()[:250]
        assert len(result.json()['ids'])==1
        expect(el('.ps-job').first).to_contain_text('咖啡店试饮')
        print('PASS local files, brand settings and job submission',flush=True)
        expect(el('[data-ps=watch]').first).to_be_visible(timeout=150000)
        expect(el('.ps-job').first).to_contain_text('待审核')
        click('watch')
        expect(el('#ps-modal video')).to_be_visible()
        # Wait for actual media metadata without page-side eval under the app CSP.
        movie=el('#ps-modal video')
        until=time.monotonic()+15
        while movie.evaluate('video=>video.readyState')<1:
            failure=movie.evaluate('video=>video.error?.message')
            if failure or time.monotonic()>=until:
                raise AssertionError(failure or 'No metadata for packaged video')
            time.sleep(.1)
        assert movie.evaluate('video=>video.duration>0 && video.videoWidth>0')
        check('review')
        el('#ps-modal [name=memo]').fill('临时演示素材，仅验证审核界面，不外发。')
        el('#ps-modal [value=approve]').click()
        expect(el('[data-ps=publish]')).to_be_visible()
        click('publish')
        expect(el('#dist-title')).to_have_value('咖啡店试饮')
        expect(el('#dist-body')).to_have_value(re.compile('试饮活动'))
        print('PASS local package, review and prefilled publishing page',flush=True)

    def simulated():
        expires=int(time.time())+86400
        events=[]
        sample={'id':1,'kind':'face','name':'测试图形','active':True,'media':'image',
                'metadata':{'height':512,'width':512,'warnings':[]},'proof':'临时验收','expires':expires}
        recording={**sample,'id':5,'kind':'audio','name':'录音占位','media':'audio','metadata':{'duration':12}}
        reference={**recording,'id':6,'kind':'reference'}
        product={**sample,'id':7,'kind':'product','name':'测试产品图'}
        state={'provider':'bailian','provider_name':'模拟数字人服务','gpu':True,'worker':True,
               'files':[sample,recording,reference,product],'voices':[],'jobs':[],'presets':[{'name':'测试音色','id':'sample_voice'}]}
        def respond(route):
            path=route.request.url.removeprefix(url+'/api/presenter')
            if path in ('/files/1','/files/7'):
                return route.fulfill(content_type='image/png',body=graphic())
            if not path:
                return route.fulfill(json=state)
            if path=='/check':
                return route.fulfill(json={'ready':True,'message':'模拟连接已就绪'})
            body=route.request.post_data_json
            events.append((path,body))
            if path=='/voices':
                oid=len(state['voices'])+2
                state['voices'].append({**body,'id':oid,'active':True})
                return route.fulfill(json={'id':oid})
            if path=='/estimate':
                return route.fulfill(json={'count':len(body['items']),'seconds':10,'total_fen':500,'notes':['仅用于测试']})
            if path=='/jobs':
                state['jobs']=[dict(**x,id=i+1,face=1,voice=2,mode='render',created=int(time.time()),active=True,
                    progress=0,budget=325,estimate=250,remote='demo-remote-'+str(i),state='queued' if i else 'failed')
                    for i,x in enumerate(body['items'])]
                return route.fulfill(json={'ids':[1,2]})
            if path=='/jobs/2/cancel':
                state['jobs'][1]['state']='cancelled'
                return route.fulfill(json={'ok':True})
            if path=='/jobs/1/retry':
                state['jobs'][0]['state']='queued'
                return route.fulfill(json={'ids':[3]})
            errors.append('unexpected simulated request '+path)
            route.abort()
        page.route(url+'/api/presenter**',respond)
        page.goto(url+'/#avatars')
        expect(el('.ps-work')).to_be_visible()
        click('check')
        expect(el('[data-ps-check]')).to_contain_text('模拟连接已就绪')
        el('#ps-face').select_option('1')
        click('mode','drive')
        el('#ps-audio').select_option('5')
        expect(el('[data-ps-batch]')).not_to_be_visible()
        expect(el('#ps-form [name=script]')).to_have_attribute('maxlength','800')
        expect(el('.ps-work [name=photo_resolution]')).to_have_value('480P')
        click('mode','render')
        expect(el('#ps-form [name=script]')).to_have_attribute('maxlength','600')
        click('voice','voice')
        expect(el('[data-voice-type]')).to_contain_text('qwen3-tts-flash')
        el('#ps-modal [name=preset]').select_option('sample_voice')
        common('已授权测试音色')
        save('presenter/voices')
        click('tab','voices')
        el('[data-panel=voices] [data-ps=voice]').click()
        el('#ps-modal [value=personal]').check()
        expect(el('[data-voice-type]')).to_contain_text('cosyvoice-v3.5-flash')
        el('#ps-modal [name=reference]').select_option('6')
        common('测试参考占位')
        save('presenter/voices')
        assert state['voices'][-1]['reference']==6 and not state['voices'][-1]['voice_id']
        click('use','2')
        el('#ps-form [name=title]').fill('第一篇')
        el('#ps-form [name=script]').fill('进入直播间，了解产品详情。')
        click('duplicate')
        el('#ps-form [name=title]').fill('第二篇')
        click('item','0')
        expect(el('#ps-form [name=title]')).to_have_value('第一篇')
        el('.ps-work [name=photo_resolution]').select_option('720P')
        layout=el('#ps-form [name=layout]')
        layout.select_option('insert')
        expect(el('[data-ps=estimate]')).to_be_disabled()
        layout.select_option('voice')
        expect(el('[data-ps-photo]')).not_to_be_visible()
        expect(el('[data-ps-price]')).to_contain_text('只用声音')
        expect(el('[data-ps-mode-help]')).to_contain_text('119 秒')
        expect(el('.ps-scene [data-ps=upload]')).to_have_attribute('data-id','product')
        click('options')
        el('#ps-product').select_option('7')
        expect(el('.ps-scene img')).to_have_attribute('src','/api/presenter/files/7')
        expect(el('[data-ps-cut]')).not_to_be_visible()
        click('estimate')
        expect(el('[data-ps-estimate]')).to_contain_text('5.00')
        quote=next(b for p,b in events if p=='/estimate')
        assert quote['face'] is None and quote['product']==7 and quote['options']['layout']=='voice'
        el('#ps-product').select_option('')
        layout.select_option('full')
        expect(el('.ps-scene img')).to_have_attribute('src','/api/presenter/files/1')
        expect(el('[data-ps-photo]')).to_be_visible()
        expect(el('[data-ps=estimate]')).to_be_enabled()
        el('.ps-work [name=confirmed]').check()
        expect(el('[data-start]')).to_be_disabled()
        click('estimate')
        expect(el('[data-ps-estimate]')).to_contain_text('5.00')
        el('.ps-work [name=budget]').fill('3.25')
        el('.ps-work [name=confirmed]').check()
        check('commercial batch')
        page.once('dialog',lambda d:d.accept())
        el('[data-start]').click()
        expect(el('.ps-job')).to_have_count(2)
        body=next(b for p,b in events if p=='/jobs')
        assert body['budget']==325 and body['confirmed']
        assert body['voice']==2 and body['options']['photo_resolution']=='720P'
        assert body['options']['layout']=='full'
        assert [x['title'] for x in body['items']]==['第一篇','第二篇']
        click('script','1')
        expect(el('#ps-modal')).to_contain_text('demo-remote-0')
        expect(el('#ps-modal')).to_contain_text('2.50')
        click('close')
        page.once('dialog',lambda d:d.accept())
        click('cancel','2')
        expect(el('[data-panel=jobs]')).to_contain_text('已取消')
        click('retry','1')
        el('#ps-modal input[type=checkbox]').check()
        save('presenter/jobs/1/retry')
        expect(el('[data-panel=jobs]')).not_to_contain_text('制作失败')
        check('simulated jobs')
        print('PASS simulated commercial quote, budget, voice preset, batch, cancel and retry',flush=True)

    local()
    simulated()
    if errors:
        raise AssertionError('\n'.join(errors))
    print('PASS desktop and phone widths, no browser errors',flush=True)


def main():
    with test_service() as url, sync_playwright() as playwright:
        browser=playwright.chromium.launch(channel='msedge',headless=True)
        try:
            context=browser.new_context(viewport=DESKTOP,locale='zh-CN',service_workers='block')
            context.route('**/*',lambda route:route.continue_() if route.request.url.startswith(url+'/') else route.abort())
            try:
                run(context.new_page(),url)
            finally:
                context.close()
        finally:
            browser.close()


if __name__=='__main__':
    main()
