"""Local-only browser acceptance tests. Run with py -3 -X utf8 qa/browser_flows.py.

Requires Playwright and Edge on the developer machine. The product itself
does not depend on these tools. No production database or browser profile.
"""
import io
import os
import re
import secrets
import socket
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright, expect

APP = Path(__file__).resolve().parents[1]
PORT = 18768
URL = f"http://127.0.0.1:{PORT}"


def run_flows(page):
    find = page.locator
    password = secrets.token_urlsafe(20)
    problems = []
    page.set_default_timeout(16000)
    page.on("pageerror", lambda error: problems.append(f"JS {error}"))
    page.on("response", lambda response: problems.append(f"HTTP {response.status} {response.url}") if response.status >= 400 else None)
    page.on("console", lambda msg: problems.append("Console " + msg.text) if msg.type == "error" else None)

    def fit(name):
        size = page.evaluate("() => [document.documentElement.scrollWidth,innerWidth]")
        if size[0] > size[1] + 1:
            problems.append(f"{name} horizontal overflow {size}")

    def navigate(name):
        expect(find(".topbar")).to_be_visible()
        if find(".menu-toggle").is_visible():
            find(".menu-toggle").click()
            expect(find("body")).to_have_class(re.compile("show-nav"))
        find(f'.nav-item[data-jump="{name}"]').click()
        expect(find(f'.nav-item.on[data-jump="{name}"]')).to_have_count(1)

    def post(button, api, method="POST"):
        with page.expect_response(lambda response: response.url == URL + "/api/" + api
                                  and response.request.method == method) as pending:
            find(button).click()
        result = pending.value
        assert result.ok, (api, result.status)
        return result.json()

    def register():
        page.goto(URL)
        find('.access [name="org"]').fill("浏览器验收空间")
        find('.access [name="name"]').fill("测试主管")
        find('.access [name="password"]').fill(password)
        post(".access form button", "setup")
        expect(find(".hero")).to_be_visible()
        fit("dashboard")
        navigate("settings")
        find('[data-setting="team"]').click()
        form = '[data-form="new-member"]'
        find(form + ' [name="name"]').fill("本地销售甲")
        for field in ("password", "confirmation"):
            find(form + f' [name="{field}"]').fill(password)
        post(form + ' [type="submit"]', "users")
        expect(find("#page")).to_contain_text("本地销售甲")
        find('[data-setting="accounts"]').click()
        form = '[data-form="account"]'
        for channel in ("视频号", "抖音"):
            find(form + ' [name="channel"]').select_option(label=channel)
            find(form + ' [name="name"]').fill("示例" + channel)
            find(form + ' [name="remote_id"]').fill("local-" + channel)
            post(form + ' [type="submit"]', "accounts")
            expect(find("#page")).to_contain_text("示例" + channel)
        fit("settings")

    def content():
        navigate("create")
        find('textarea[name="prompt"]').fill("面向工厂采购介绍小批量五金加工服务，邀请预约。")
        post('#page form [type="submit"]', "generations")
        expect(find(".writing")).to_have_value(re.compile("【口播】"),timeout=30000)
        find(".draft-title").fill("小批量五金加工")
        post('[data-op="save"]', "drafts")
        find('[data-op="video"]').click()
        expect(find('.vs-work [name="title"]')).to_have_value("小批量五金加工")
        script = find('.vs-work [name="script"]').input_value()
        assert script.strip() and "【分镜】" not in script
        files = []
        for name, color in (("第一幕", "#23584e"), ("第二幕", "#ebbf71")):
            buffer = io.BytesIO()
            Image.new("RGB", (480, 300), color).save(buffer, format="PNG")
            files.append(dict(name=name + ".png", mimeType="image/png", buffer=buffer.getvalue()))
        find('.vs-work [name="sources"]').set_input_files(files)
        find('[data-action="right"]').first.click()
        expect(find(".vs-scene small").first).to_have_text("第二幕.png")
        find('.vs-work [name="seconds"]').fill("5")
        find('.vs-work [name="script"]').fill("示例短片，欢迎预约。")
        fit("video")
        i = post(".vs-render", "video")["id"]
        expect(find("[data-result]")).to_be_visible(timeout=90000)
        expect(find(".vs-finished")).to_have_attribute("src", f"/api/video/{i}/file")
        find('[data-result] [data-action="schedule"]').click()
        expect(find("#dist-video")).to_have_value(str(i))
        expect(find("#dist-body")).to_have_value("示例短片，欢迎预约。")
        expect(find("#dist-title")).to_have_value("小批量五金加工")
        for check in find('#dist-accounts input[type="checkbox"]').all():
            check.check()
        find('[data-dist="submit"]').click()
        ids = post('[data-dist="confirm"]', "jobs")["ids"]
        assert len(ids) == 2
        fit("publish")
        navigate("library")
        expect(find("#page .writing")).to_have_value(re.compile("【口播】"))

    def leads():
        navigate("acquire")
        find('[data-source="comments"]').click()
        find("#aq-text").fill("张工：想了解什么时候发货？\n李经理：定做100个配件，尽快报价，明天下单。")
        result = post('[data-do="run"]', "search")
        assert len(result) == 2
        find('[data-do="all"]').click()
        fit("comments")
        result = post('[data-do="save"]', "leads/batch")
        assert result["added"] == 2
        find('[data-do="leads"]').click()
        find(".crm-name").filter(has_text="张工").click()
        find("#crm-text").fill("客户想了解五金件发货时间。")
        find('[data-crm="log"]').click()
        expect(find(".crm-history")).to_contain_text("五金件发货时间")
        find('[data-crm="task"]').click()
        find('.crm-modal [name="title"]').fill("确认五金件交期")
        task_id = post('.crm-modal [type="submit"]', "tasks")["id"]
        expect(find(".crm-panel")).to_contain_text("确认五金件交期")
        find('.crm-panel [data-crm="close"]').click()
        navigate("tasks")
        post(f'[data-task="{task_id}"]', f"tasks/{task_id}", "PUT")
        fit("tasks")

    def knowledge():
        navigate("knowledge")
        find(".kb-add").click()
        find('.kb-edit [name="title"]').fill("A21 交付政策")
        find("#kb-doc-body").fill("A21 的交期是 10 个工作日，款项确认后发货。")
        post('.kb-edit [type="submit"]', "docs")
        expect(find("#page")).to_contain_text("A21 交付政策")
        find(".kb-ask textarea").fill("A21 的交期多久？")
        answer = post('.kb-ask [type="submit"]', "generate")
        assert answer["sources"]
        expect(find(".kb-answer")).to_contain_text("10 个工作日")
        fit("knowledge")

    def service(tab, body):
        navigate(tab)
        if tab == "hr":
            find(".kb-topic").fill("区域销售经理")
        find("#kb-text").fill(body)
        post(".kb-start", "generate")
        expect(find(".kb-output")).to_have_value(re.compile(".+"))
        post(".kb-save", "drafts")
        fit(tab)

    def pilot():
        navigate("queue")
        expect(find("[data-action=open]")).to_be_visible()
        page.reload()
        find("[data-action=open]").click()
        expect(find(".writing")).to_have_value(re.compile("【口播】"),timeout=30000)
        navigate("ops")
        expect(find("#ops-backup")).to_be_disabled()
        expect(find("#page")).to_contain_text("数据库可读")
        navigate("contacts")
        expect(find("#page")).to_contain_text("WECOM_CONTACT_SECRET")
        expect(find("#page form button[type=submit], #page form button.primary")).to_be_disabled()
        navigate("wecom")
        find("[data-config]").click()
        expect(find("[data-settings]")).to_contain_text("/api/wecom/callback")
        navigate("acquire")
        find('[data-source="amap"]').click()
        expect(find("[data-aq-history]")).to_contain_text("团队已请求")
        expect(find('[data-do="run"]')).to_be_disabled()
        navigate("settings")
        find('nav [data-setting="services"]').click()
        expect(find("#page")).to_contain_text("WECOM_KF_ENABLED")

    def mobile():
        page.set_viewport_size({"width": 390, "height": 844})
        for name, selector in (("home", ".hero"), ("video", ".vs-phone"), ("leads", ".crm-results"),
                               ("knowledge", ".kb-ask"), ("settings", "[data-setting='team']"),
                               ("ops", "#ops-backup"), ("queue", "[data-action=open]"),
                               ("wecom", "[data-config]"), ("contacts", "#page [aria-live]")):
            navigate(name)
            expect(find(selector)).to_be_visible()
            fit(name + " mobile")
        page.set_viewport_size({"width": 1440, "height": 915})

    def login():
        find("#exit").click()
        expect(find(".access h2")).to_have_text("欢迎回来")
        find('.access [name="name"]').fill("本地销售甲")
        find('.access [name="password"]').fill(password)
        post(".access form button", "login")
        expect(find(".person")).to_contain_text("本地销售甲")
        navigate("settings")
        expect(find('[data-form="new-member"]')).to_have_count(0)
        navigate("leads")
        expect(find(".crm-empty")).to_be_visible()

    for name, flow in (("Setup + settings", register), ("Content + MP4 + schedule", content),
                       ("Comments + CRM + task", leads), ("Knowledge", knowledge),
                       ("HR", lambda: service("hr", "负责工业设备销售，要求熟悉企业客户跟进。")),
                       ("Legal", lambda: service("legal", "第九条 未提前书面通知的，本合同自动续约一年。")),
                       ("Pilot tools", pilot), ("Mobile", mobile), ("Sales login", login)):
        try:
            flow()
            print("PASS", name, flush=True)
        except Exception as exc:
            diagnostic = find("#page").inner_text(timeout=1000)[-340:] if find("#page").count() else page.title()
            error = f"{name} {str(exc)[:500]} {diagnostic}"
            problems.append(error)
            print("FAIL", error, flush=True)
            if name == "Setup + settings" or page.is_closed():
                break
            page.set_viewport_size({"width": 1440, "height": 915})
            page.goto(URL)
    if problems:
        raise AssertionError("\n".join(problems))


def main():
    with socket.socket() as check:
        check.bind(("127.0.0.1", PORT))
    with tempfile.TemporaryDirectory(prefix="flow-edge-") as tmp:
        env = dict(os.environ, FLOW_DATA=tmp, FLOW_LOCAL="0", FLOW_WORKER="0", PORT=str(PORT),
                   AI_BASE_URL="", AI_API_KEY="", AI_MODEL="", SETUP_CODE="", COOKIE_SECURE="0",
                   DELIVERY_URL="", FLOW_WEBHOOK_SECRET="", AMAP_KEY="", SOCIAL_SEARCH_URL="",
                   SOCIAL_SEARCH_TOKEN="", COMPANY_SEARCH_URL="", COMPANY_SEARCH_TOKEN="",
                   WECOM_KF_ENABLED="0", WECOM_CORP_ID="", WECOM_CONTACT_SECRET="", FLOW_BACKUP_DIR="",
                   PYTHON_DOTENV_DISABLED="1")
        python = APP / "runtime/python.exe"
        if not python.is_file():
            python = APP / ".venv/Scripts/python.exe"
        service = subprocess.Popen([str(python), "-B", "-X", "utf8", "launch.py", "--no-open"],
                                   cwd=APP, env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            local = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            for _ in range(100):
                if service.poll() is not None:
                    raise RuntimeError("Temporary service exited")
                try:
                    with local.open(URL + "/health", timeout=1) as response:
                        if response.status == 200 and (Path(tmp) / "flow.sqlite3").is_file():
                            break
                except OSError:
                    time.sleep(.25)
            else:
                raise RuntimeError("Temporary service not ready")
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(channel="msedge", headless=True)
                try:
                    context = browser.new_context(viewport={"width": 1440, "height": 915}, locale="zh-CN",
                                                  service_workers="block")
                    context.route("**/*", lambda route: route.continue_()
                                  if route.request.url.startswith(URL + "/") else route.abort())
                    run_flows(context.new_page())
                finally:
                    browser.close()
        finally:
            (Path(tmp) / "shutdown.request").touch()
            try:
                service.wait(timeout=10)
            except subprocess.TimeoutExpired:
                service.kill()
                service.wait()


if __name__ == "__main__":
    main()
