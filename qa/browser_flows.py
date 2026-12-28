"""Local-only browser acceptance tests. Run with py -3 -X utf8 qa/browser_flows.py.

Requires Playwright and Edge on the developer machine. The product itself
does not depend on these tools. No production database or browser profile.
"""
import io
import re
import secrets

from PIL import Image
from playwright.sync_api import sync_playwright, expect

from market_flows import test_service


def run_flows(page, URL):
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
        target = find(f'.nav-item[data-jump="{name}"]')
        group = target.locator('xpath=ancestor::details[1]')
        if group.count() and not group.evaluate('(el) => el.open'):
            group.locator('summary').click()
        target.click()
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
        for library,audience,title in (('marketing','marketing','公开加工说明'),('price','internal','内部加工报价')):
            r=page.request.post(URL+'/api/docs',headers={'X-Flow':'1'},
                data=dict(library=library,audience=audience,title=title,body='支持工厂小批量五金加工。'))
            assert r.ok,r.text[:200]
        navigate("create")
        find('#jw-product').fill("我们为工厂采购提供小批量五金加工服务，按确认的图纸加工，可先沟通材料与交付时间。")
        find('#jw-audience').fill("需要小批量定制件的工厂采购")
        find('#jw-action').fill("私信预约看样")
        post('#page form [type="submit"]', "generations")
        expect(find('#jw-script')).to_have_value(re.compile(r".+"),timeout=30000)
        expect(find('[data-script] details')).to_contain_text('公开加工说明')
        expect(find('[data-script] details')).not_to_contain_text('内部加工报价')
        find('#jw-title').fill("小批量五金加工")
        find('#jw-script').fill("我们为工厂采购提供小批量五金加工服务。欢迎私信沟通图纸、材料和交付要求。")
        find('#jw-body').fill("小批量五金加工，按图纸沟通材料与交付要求。欢迎私信了解。")
        find('[data-confirm]').click()
        post('[data-save]', "drafts")
        find('[data-video]').click()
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
        expect(find("#page .writing")).to_have_value(re.compile("小批量五金加工"))

    def navigation():
        navigate("create")
        find('.jw-find input').fill("混剪")
        expect(find('.nav-item[data-jump="remix"]')).to_be_visible()
        expect(find('.jw-group:not([hidden])')).to_have_count(1)
        find('.jw-find input').fill("")
        find('.jw-star[data-pin="create"]').click()
        expect(find('.jw-pin[data-jump="create"]')).to_be_visible()
        find('.jw-star[data-pin="create"]').click()
        expect(find('.jw-pin[data-jump="create"]')).to_have_count(0)
        fit("navigation")

    def remix_flow():
        navigate("projects")
        find('#prj-authorized').check()
        files = []
        for name, color in (("混剪场景", "#24634e"), ("混剪产品", "#d7a85d")):
            buffer = io.BytesIO()
            Image.new("RGB", (720, 1280), color).save(buffer, format="PNG")
            files.append(dict(name=name + ".png", mimeType="image/png", buffer=buffer.getvalue()))
        find('#prj-input').set_input_files(files)
        expect(find('#prj-assets')).to_contain_text("混剪产品", timeout=30000)
        navigate("remix")
        expect(find(".jw-remix")).to_be_visible()
        find('[data-title-input]').fill("五金加工生产过程")
        find('[data-script]').fill("走进小批量加工现场。看看五金产品的表面和结构。欢迎私信沟通图纸与材料。")
        checks = find('[data-asset-check]').all()
        assert len(checks) == 2
        for check in checks:
            check.check()
        with page.expect_response(lambda r: r.url == URL + "/api/remix/analyze") as pending:
            find('[data-analyze-selected]').click()
        assert pending.value.ok, pending.value.text()
        find('[data-mode]').select_option('template')
        with page.expect_response(lambda r: r.url == URL + "/api/remix/plan") as plan_response:
            find('[data-plan]').click()
        if not plan_response.value.ok:
            raise AssertionError("remix plan HTTP %s: %s" % (plan_response.value.status, plan_response.value.text()))
        expect(find('[data-plan="0"]')).to_be_visible(timeout=30000)
        expect(find('[data-plan="0"] .jw-scene')).to_have_count(3)
        # The API-level isolation test covers exact single-scene rematching. The browser check
        # verifies the control is present while keeping the end-to-end run deterministic.
        expect(find('[data-plan="0"] [data-rematch="0"]')).to_be_visible()
        page.once("dialog", lambda dialog: dialog.accept())
        with page.expect_response(lambda r: r.url == URL + "/api/remix/exports") as pending:
            find('[data-export]').click()
        assert pending.value.ok, pending.value.text()
        expect(find(".jw-works")).to_be_visible()
        page.wait_for_timeout(18000)
        navigate("works")
        expect(find(".jw-works")).to_contain_text("预览 / 下载", timeout=30000)
        fit("remix")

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
        expect(find("#jw-script")).to_have_value(re.compile(".+"),timeout=30000)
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

    for name, flow in (("Setup + settings", register), ("Menu search and favorites", navigation),
                       ("Content + MP4 + schedule", content), ("Smart remix + local render", remix_flow),
                       ("Comments + CRM + task", leads), ("Knowledge", knowledge),
                       ("HR", lambda: service("hr", "负责工业设备销售，要求熟悉企业客户跟进。")),
                       ("Legal", lambda: service("legal", "第九条 未提前书面通知的，本合同自动续约一年。")),
                       ("Pilot tools", pilot), ("Mobile", mobile), ("Sales login", login)):
        try:
            flow()
            print("PASS", name, flush=True)
        except Exception as exc:
            diagnostic = find("#page").inner_text(timeout=1000)[-340:] if find("#page").count() else page.title()
            if find("#notices").count(): diagnostic += "\nNOTICES: " + find("#notices").inner_text()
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
    with test_service() as url, sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge", headless=True)
        try:
            context = browser.new_context(viewport={"width": 1440, "height": 915}, locale="zh-CN",
                                          service_workers="block")
            context.route("**/*", lambda route: route.continue_()
                          if route.request.url.startswith(url + "/") else route.abort())
            try:
                run_flows(context.new_page(), url)
            finally:
                context.close()
        finally:
            browser.close()


if __name__ == "__main__":
    main()
