"""Run 'py -3 -X utf8 qa/market_flows.py' with Playwright and Edge.

Exercises the installed source release, with its standard startup and migrations.
No model, production data directory, platform account or external request needed.
"""
from contextlib import contextmanager
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import tempfile
import time
import urllib.request

from playwright.sync_api import expect, sync_playwright

APP = Path(__file__).resolve().parents[1]
DESKTOP = {'width': 1366, 'height': 900}
PHONE = {'width': 390, 'height': 825}


@contextmanager
def _workspace():
    """Wait for Windows to release recently closed SQLite and video handles."""
    folder = tempfile.TemporaryDirectory(prefix='jianwei-market-')
    try:
        yield folder.name
    finally:
        deadline = time.monotonic()+20
        while True:
            try:
                folder.cleanup()
                break
            except PermissionError as exc:
                if getattr(exc,'winerror',None) not in (5,32,33) or time.monotonic()>=deadline:
                    raise
                time.sleep(.25)


def _stop_service(service, folder):
    """Only stop the subprocess created by this test, including its venv redirector."""
    if service.poll() is None:
        (Path(folder)/'shutdown.request').touch()
    try:
        # Uvicorn drains connections, then the app joins workers individually.
        status=service.wait(timeout=75)
    except subprocess.TimeoutExpired:
        if os.name=='nt' and service.poll() is None:
            # Killing just Scripts/python.exe can orphan the actual interpreter.
            subprocess.run(['taskkill.exe','/PID',str(service.pid),'/T','/F'],
                           creationflags=subprocess.CREATE_NO_WINDOW,timeout=30,check=True)
        elif service.poll() is None:
            service.kill()
        service.wait(timeout=30)
        raise RuntimeError('Temporary workspace did not shut down gracefully') from None
    if status:
        raise RuntimeError(f'Temporary workspace exited with code {status}')


@contextmanager
def test_service():
    # Prefer the installed runtime, which hosts the service directly on Windows.
    python = next((APP / name for name in ('runtime/python.exe', '.venv/Scripts/python.exe', '.venv/bin/python')
                   if (APP / name).is_file()), None)
    if not python:
        raise RuntimeError('Install product dependencies in .venv first')
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    url = f'http://127.0.0.1:{port}'
    with _workspace() as tmp:
        keep = {'SYSTEMROOT', 'SYSTEMDRIVE', 'WINDIR', 'COMSPEC', 'PATH', 'PATHEXT', 'TEMP', 'TMP',
                'USERPROFILE', 'LOCALAPPDATA', 'APPDATA', 'PROGRAMFILES', 'PROGRAMFILES(X86)', 'HOME'}
        env = {k:v for k,v in os.environ.items() if k.upper() in keep}
        env.update(FLOW_DATA=tmp, FLOW_LOCAL='0', FLOW_WORKER='0', PORT=str(port), COOKIE_SECURE='0',
                   PYTHON_DOTENV_DISABLED='1', WECOM_KF_ENABLED='0', TWILIO_ENABLED='0')
        cmd = [str(python), '-B', '-X', 'utf8', 'launch.py', '--no-open']
        with subprocess.Popen(cmd, cwd=APP, env=env, creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)) as service:
            local = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            try:
                for _ in range(240):
                    if service.poll() is not None:
                        raise RuntimeError('Temporary service exited before startup')
                    try:
                        with local.open(url+'/health', timeout=1) as response:
                            response.read()
                            if response.status==200 and (Path(tmp)/'flow.sqlite3').is_file():
                                break
                    except OSError:
                        pass
                    time.sleep(.25)
                else:
                    raise RuntimeError('Temporary service not ready')
                yield url
            finally:
                _stop_service(service,tmp)


def run(page, url):
    el = page.locator
    errors = []
    page.set_default_timeout(15000)
    page.on('pageerror', lambda e: errors.append(f'JavaScript: {e}'))
    page.on('console', lambda m: errors.append(f'Console: {m.text}') if m.type == 'error' else None)
    page.on('requestfailed', lambda r: errors.append(f'Request: {r.url} {r.failure}'))
    page.on('response', lambda r: errors.append(f'HTTP {r.status} {r.url}') if r.status >= 400 else None)

    def navigate(name):
        expect(el('.topbar')).to_be_visible()
        if el('.menu-toggle').is_visible():
            el('.menu-toggle').click()
            expect(el('body')).to_have_class(re.compile('show-nav'))
        target = el(f'.nav-item[data-jump="{name}"]')
        group = target.locator('xpath=ancestor::details[1]')
        if group.count() and not group.evaluate('(el) => el.open'):
            group.locator('summary').click()
        target.click()
        expect(el(f'.nav-item.on[data-jump="{name}"]')).to_have_count(1)
        expect(el('#page .card').first).to_be_visible()
        page.wait_for_load_state('networkidle')
        expect(el('#page')).not_to_contain_text('重新加载')
        expect(el('#page')).not_to_contain_text('当前服务未启用此功能')
        expect(el('link[data-feature="'+name+'"]')).to_have_count(1)

    def fit(name):
        for size in (DESKTOP, PHONE):
            page.set_viewport_size(size)
            expect(el('#page .card').first).to_be_visible()
            page.evaluate('() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))')
            inner, scroll = page.evaluate('() => [innerWidth, document.documentElement.scrollWidth]')
            if scroll > inner+1:
                errors.append(f'{name}: overflow on {inner}px, page width {scroll}px')
        page.set_viewport_size(DESKTOP)

    def register():
        page.goto(url)
        el('.access [name=org]').fill('品牌测试')
        el('.access [name=name]').fill('测试主管')
        el('.access [name=password]').fill(secrets.token_urlsafe(16))
        el('.access form button').click()
        # First login includes password hashing and the initial dashboard query.
        expect(el('.hero')).to_be_visible(timeout=30000)

    def prospect():
        navigate('prospect')
        el('[data-pro=example]').click()
        expect(el('[name=words]')).to_have_value(re.compile('咖啡机'))
        expect(el('#prospect-brief')).to_contain_text('咖啡店')
        expect(el('[name=intent]')).to_have_value(re.compile('报价'))
        el('[data-pro=use-amap]').click()
        expect(el('#aq-region')).to_have_value('成都')
        expect(el('#aq-keyword')).to_have_value('咖啡店')
        el('[data-source=company]').click()
        expect(el('[name=region]')).to_have_value('成都')
        expect(el('[name=words]')).to_have_value('咖啡店')
        el('[data-pro=example]').click()
        el('[data-pro=use-company]').click()
        expect(el('[name=industry]')).to_have_value('餐饮')
        el('[data-pro=use-social]').click()
        el('[name=mode]').select_option('benchmark')
        expect(el('#prospect-target-label')).to_have_text('对标账号 ID')
        el('[name=mode]').select_option('video')
        expect(el('[name=target]')).to_be_visible()
        expect(el('[name=words]')).to_be_hidden()
        el('[name=mode]').select_option('followers')
        expect(el('[name=intent]')).to_be_hidden()
        el('[name=mode]').select_option('own')
        expect(el('[name=account]')).to_be_visible()
        fit('prospect-new')
        el('[data-pro=example]').click()
        expect(el('[name=words]')).to_be_visible()
        el('[data-pro=save]').click()
        el('[data-pro=collect]').click()
        expect(el('[data-candidate]')).to_have_count(4)
        expect(el('#prospect-list [data-growth-id]')).to_have_count(4)
        el('#prospect-mode').select_option('matched')
        el('[data-pro=filter]').click()
        expect(el('[data-candidate]')).to_have_count(2)
        el('#prospect-mode').select_option('')
        el('[data-pro=filter]').click()
        expect(el('[data-candidate]')).to_have_count(4)
        el('#prospect-list [data-growth-id]').first.click()
        el('dialog.gw [name=favorite]').check()
        el('dialog.gw [name=target]').check()
        el('dialog.gw [name=tags]').fill('演示标签')
        el('[data-gw=mark]').click()
        expect(el('dialog.gw .gw-body')).not_to_have_attribute('inert','')
        el('[data-gw=close]').click()
        el('[data-growth-list=all]').click()
        expect(el('dialog.gw .gw-list')).to_contain_text('演示标签')
        el('[data-gw=close]').click()
        el('#prospect-owner').select_option(label='测试主管')
        el('#prospect-all').check()
        el('[data-pro=有效]').click()
        expect(el('[data-pro=入库]')).to_contain_text('3')
        expect(el('#prospect-owner')).to_have_value('1')
        el('[data-pro=入库]').click()
        expect(el('#prospect-list [data-jump=leads]')).to_have_count(3)
        expect(el('#prospect-list')).to_contain_text('拒绝联系')
        fit('prospect')

    def geo():
        navigate('geo')
        el('#brand-form [name=name]').fill('咖啡馆')
        el('[name=domains]').fill('demo.invalid')
        el('[name=competitors]').fill('其他店铺')
        el('[data-geo=create]').click()
        el('#geo-questions textarea').fill('如何找到咖啡馆？')
        el('[data-geo=questions]').click()
        el('#geo-tab0 [name=engine]').fill('演示平台')
        el('#geo-tab0 [name=answer]').fill('咖啡馆可以选择其他店铺。')
        el('#geo-tab0 [name=citations]').fill('https://demo.invalid/')
        el('[data-geo=record]').click()
        expect(el('.geo-rate').first).to_have_text('100.0%')
        expect(el('.geo-rate').nth(1)).to_have_text('100.0%')
        el('[data-geo=tab2]').click()
        el('#geo-tab2 [name=platform]').fill('官网')
        el('#geo-tab2 [name=title]').fill('店铺')
        el('#geo-tab2 [name=url]').fill('https://demo.invalid/')
        el('[data-geo=post]').click()
        expect(el('#page')).to_contain_text('引用 1 次')
        fit('geo')
        el('[data-geo=write]').click()
        expect(el('[name=prompt]')).to_have_value(re.compile('如何找到'))

    def publishing():
        created = {}
        for channel in ('抖音','小红书','视频号','快手','短信'):
            r = page.request.post(url+'/api/accounts',headers={'X-Flow':'1'},
                                  data={'channel':channel,'name':'测试'+channel,'remote_id':'demo-'+channel})
            assert r.ok, r.status
            created[channel] = str(r.json()['id'])
        navigate('publishing')
        form = el('[data-browser-profile]')
        expect(form.locator('option')).to_have_count(5)
        for channel in ('抖音','小红书','视频号','快手'):
            form.locator('select').select_option(label=channel+' · 测试'+channel)
            expect(form.locator('select')).to_have_value(created[channel])
        expect(el('.jw-publishing form[data-id]')).to_have_count(1)
        expect(el('.jw-publishing form[data-id]')).to_have_attribute('data-id',created['抖音'])
        form.locator('input').fill('demo-ks')
        form.locator('button').click()
        expect(form.locator('option')).to_have_count(4)
        expect(form.locator('select')).not_to_contain_text('快手')
        expect(el('.jw-publishing')).to_contain_text('快手 · 测试快手')
        expect(el('[data-browser-run]')).to_have_count(0)
        fit('publishing')

    def load_only(name):
        navigate(name)
        fit(name)

    register()
    tests = [('prospect', prospect), ('geo', geo)]
    tests.append(('publishing', publishing))
    for name in ('avatars','projects','services','nurture','documents'):
        tests.append((name, lambda page_name=name: load_only(page_name)))
    for name, test in tests:
        before = len(errors)
        try:
            test()
        except Exception as exc:
            details = el('#page').inner_text(timeout=1000)[-300:] if el('#page').count() else ''
            errors.append(f'{name}: {str(exc)[:500]} {details}')
            page.set_viewport_size(DESKTOP)
            page.goto(url)
            expect(el('.hero')).to_be_visible()
        print('PASS' if len(errors)==before else 'FAIL', name, flush=True)
    if errors:
        raise AssertionError('\n'.join(errors))


def main():
    with test_service() as url, sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel='msedge', headless=True)
        try:
            context = browser.new_context(locale='zh-CN', viewport=DESKTOP, service_workers='block')
            context.route('**/*', lambda route: route.continue_()
                          if route.request.url.startswith(url+'/') else route.abort())
            try:
                run(context.new_page(), url)
            finally:
                context.close()
        finally:
            browser.close()


if __name__=='__main__':
    main()
