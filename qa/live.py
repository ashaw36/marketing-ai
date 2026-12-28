"""Windows release acceptance. Loopback only, throwaway instance, no external accounts."""
from pathlib import Path
import os,time,tempfile,secrets,sys,subprocess,socket
import requests
from playwright.sync_api import sync_playwright,expect
base=Path(__file__).resolve().parents[1]
url='http://127.0.0.1:18774'
def exercise(browser):
    c=browser.new_context(viewport={'width':1400,'height':945},locale='zh-CN')
    c.route('**/*',lambda route:route.continue_() if route.request.url.startswith(url+'/') else route.abort())
    p=c.new_page()
    p.on('pageerror',lambda e:print('ERR',str(e)))
    p.set_default_timeout(18000)
    p.goto(url)
    for f,v in [('org','见微体验空间'),('name','测试经理'),('password',secrets.token_urlsafe(16))]:
        p.fill('.access [name='+f+']',v)
    p.click('.access form button')
    p.wait_for_selector('.hero')
    print('Model',p.locator('.model-pill').inner_text())
    assert 'Qwen3-4B' in p.locator('.model-pill').inner_text()
    def submit(path,data,method='POST'):
        r=p.request.fetch(url+'/api/'+path,headers={'X-Flow':'1'},method=method,data=data)
        assert r.ok, r.text()
        return r.json()
    submit('docs',dict(title='山野咖啡到店试饮',category='公开客服',body='山野咖啡提供工作日到店试饮。请提前两天预约。'))
    submit('docs',dict(title='山野咖啡内部员工',category='制度',body='山野咖啡试饮需要内部测试工号，绝对不得公开。'))
    submit('docs',dict(title='渠道定价',library='price',body='山野咖啡渠道报价 830 元。'))
    submit('docs',dict(title='内部规则',library='blocked',triggers=['内部底价'],body='转经理核对'))
    protected=submit('generate',dict(kind='knowledge',options={'library':'price'},prompt='山野咖啡渠道报价多少？'))
    assert protected['mode']=='local' and '830' in protected['text']
    restricted=submit('generate',dict(kind='sales',prompt='请问内部底价是多少？'))
    assert restricted['blocked'] and not restricted['sources']
    print('PASS local price retrieval and restricted terms with a real model configured')
    p.goto(url+'/#inbox')
    p.click('[data-tab=settings]')
    p.check('input[name=enabled]')
    p.once('dialog',lambda d:d.accept() if '开启访客接待' in d.message else d.dismiss())
    p.click('[data-page=settings] form button[type=submit]')
    expect(p.locator('[data-enabled]')).to_contain_text('已开启')
    p.click('[data-tab=messages]')
    visitor=c.new_page()
    visitor.set_viewport_size({'width':390,'height':844})
    visitor.goto(url+'/chat')
    visitor.fill('#name','试饮预约')
    visitor.check('#grant')
    visitor.fill('#text','山野咖啡到店试饮怎么预约？')
    visitor.click('button[type=submit]')
    expect(visitor.locator('#history')).to_contain_text('提前两天')
    assert '内部测试' not in visitor.locator('#history').inner_text()
    visitor.click('#handoff')
    expect(visitor.locator('#history')).to_contain_text('工作人员')
    p.click('[data-refresh]')
    p.click('[data-thread]')
    p.fill('.jw-ib-compose textarea','已收到，会在今天下班前确认余位。')
    p.click('.jw-ib-compose button')
    expect(visitor.locator('#history')).to_contain_text('下班前',timeout=16000)
    visitor.screenshot(path=str(base/'qa/chat.png'))
    print('PASS visitor, public FAQ, CRM, staff takeover, read reply')
    p.goto(url+'/#create')
    p.fill('#jw-product','为成都山野咖啡写一段15秒的短视频文案，邀请社区居民预约工作日到店试饮。不要杜撰产品功效。')
    start=time.time()
    with p.expect_response('**/api/generations',timeout=60000) as pending:
        p.click('#jw-brief [type=submit]')
    i=pending.value.json()['id']
    expect(p.locator('[data-save]')).to_be_visible(timeout=955000)
    data=p.request.get(url+'/api/generations/'+str(i)).json()['result']
    print('model',data['model'],round(time.time()-start,1),'sec')
    assert data['mode']=='model'
    assert '工号' not in data['text'] and '830' not in data['text'] and [x['title'] for x in data['sources']]==['山野咖啡到店试饮']
    p.click('[data-confirm]')
    p.click('[data-save]')
    expect(p.locator('#notices')).to_contain_text('已保存')
    p.screenshot(path=str(base/'qa/model.png'))
    p.click('[data-video]')
    print('PASS real LLM + save + video handoff',p.locator('[name=script]').input_value()[:130])
    c.close()
if __name__=='__main__':
    with socket.socket() as sock:sock.bind(('127.0.0.1',18774))
    with tempfile.TemporaryDirectory() as temp:
        env={**os.environ,'PYTHON_DOTENV_DISABLED':'1','FLOW_LOCAL':'1','PORT':'18774','FLOW_WORKER':'0','FLOW_DATA':temp,'AI_MODEL':'','AI_BASE_URL':'','AI_API_KEY':'','SETUP_CODE':'','COOKIE_SECURE':'0'}
        proc=subprocess.Popen([str(base/'runtime/python.exe'),'-B','-X','utf8','app.py'],env=env,cwd=base,creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
        try:
            for _ in range(120):
                try:
                    if requests.get(url+'/health',timeout=1).ok:break
                except Exception:time.sleep(.5)
            with sync_playwright() as pl:
                browser=pl.chromium.launch(channel='msedge',headless=True)
                try:exercise(browser)
                finally:browser.close()
        finally:
            import signal
            if proc.poll() is None:
                try:proc.send_signal(signal.CTRL_BREAK_EVENT);proc.wait(timeout=12)
                except Exception:proc.terminate();proc.wait()

