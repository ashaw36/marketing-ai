"""Local Playwright publishing bridge with explicit human approval.

This module deliberately keeps browser cookies inside a Playwright persistent
context. Cookie values are never accepted from, returned to, or sent to an LLM.
It creates plans first, then executes only a validated plan after an explicit
confirmation and a live-mode feature flag are both present.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import time
from pathlib import Path
from typing import Any

import httpx

from fastapi import APIRouter, Depends
from security import current
from store import admin, allrows, clean, db, fail, get, log, now, number, one

router = APIRouter(prefix="/api/browser-publish")
PROFILE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
PLATFORMS: dict[str, dict[str, Any]] = {
    "抖音": {
        "key": "douyin",
        "host": "creator.douyin.com",
        "compose": "https://creator.douyin.com/creator-micro/content/upload",
        "capability": "可尝试浏览器上传，平台验证或发布按钮出现时转人工",
    },
    "小红书": {
        "key": "xiaohongshu",
        "host": "creator.xiaohongshu.com",
        "compose": "https://creator.xiaohongshu.com/publish/publish",
        "capability": "可尝试浏览器上传，平台验证或发布按钮出现时转人工",
    },
    "视频号": {
        "key": "channels",
        "host": "channels.weixin.qq.com",
        "compose": "https://channels.weixin.qq.com/platform/post/create",
        "capability": "可尝试浏览器上传，平台验证或发布按钮出现时转人工",
    },
    "快手": {
        "key": "kuaishou",
        "host": "cp.kuaishou.com",
        "compose": "https://cp.kuaishou.com/article/publish/video",
        "capability": "可尝试浏览器上传，平台验证或发布按钮出现时转人工",
    },
}


def migrate(c):
    c.execute("""CREATE TABLE IF NOT EXISTS browser_publish_profiles(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        account INTEGER NOT NULL UNIQUE REFERENCES accounts(id),
        owner INTEGER NOT NULL REFERENCES users(id),
        profile_name TEXT NOT NULL,
        enabled INTEGER NOT NULL DEFAULT 1,
        created INTEGER NOT NULL,
        updated INTEGER NOT NULL
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS browser_publish_runs(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        job INTEGER NOT NULL REFERENCES jobs(id),
        profile INTEGER NOT NULL REFERENCES browser_publish_profiles(id),
        creator INTEGER NOT NULL REFERENCES users(id),
        plan TEXT NOT NULL,
        state TEXT NOT NULL,
        detail TEXT NOT NULL DEFAULT '',
        screenshot TEXT NOT NULL DEFAULT '',
        confirmed INTEGER NOT NULL DEFAULT 0,
        planner TEXT NOT NULL DEFAULT 'rules',
        created INTEGER NOT NULL,
        updated INTEGER NOT NULL,
        UNIQUE(job,profile)
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS browser_publish_steps(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        run INTEGER NOT NULL REFERENCES browser_publish_runs(id) ON DELETE CASCADE,
        step TEXT NOT NULL,
        state TEXT NOT NULL,
        detail TEXT NOT NULL DEFAULT '',
        created INTEGER NOT NULL
    )""")
    c.execute("CREATE INDEX IF NOT EXISTS browser_publish_runs_state ON browser_publish_runs(state,updated)")
    cols = {row['name'] for row in c.execute('PRAGMA table_info(browser_publish_runs)')}
    if 'planner' not in cols:
        c.execute("ALTER TABLE browser_publish_runs ADD COLUMN planner TEXT NOT NULL DEFAULT 'rules'")
    # A pre-fix writeback could leave an attempted run attached to a pending
    # or queued job. Never let the worker resend it after restart/restore.
    note = "浏览器执行记录待核实，请先核对平台作品，勿重复提交"
    c.execute("""UPDATE jobs SET status='uncertain',result=? WHERE kind='publish'
                 AND status IN ('pending','manual','queued','sending') AND id IN
                 (SELECT job FROM browser_publish_runs WHERE confirmed=1 OR state='running')""", (note,))
    c.execute("""UPDATE browser_publish_steps SET state='uncertain', detail=?
                 WHERE state='running' AND run IN
                 (SELECT id FROM browser_publish_runs WHERE state='running')""", (note,))
    c.execute("""UPDATE browser_publish_runs SET state='uncertain',detail=?,updated=?
                 WHERE state='running'""", (note, now()))
    c.execute("""UPDATE browser_publish_runs SET state='cancelled',detail='主任务已变更',updated=?
                 WHERE state='planned' AND job NOT IN
                 (SELECT id FROM jobs WHERE status IN ('pending','manual') AND tries=0)""", (now(),))


def retire_plan(c, job_id):
    """Use the caller's review transaction so route changes invalidate previews."""
    c.execute("""UPDATE browser_publish_runs SET state='cancelled',updated=?,detail='主任务已变更'
                 WHERE job=? AND state='planned'""", (now(), job_id))


def profile_root() -> Path:
    root = Path(os.getenv("BROWSER_PROFILE_ROOT") or (str(__import__("store").ROOT / "browser-profiles"))).resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def profile_dir(profile: dict[str, Any]) -> Path:
    # The profile name is validated at registration. Resolve once more to keep
    # accidental path traversal out even if a database was edited by hand.
    name = profile["profile_name"]
    if not isinstance(name, str) or not PROFILE_NAME.fullmatch(name):
        raise ValueError("浏览器资料名称无效")
    root = profile_root()
    path = (root / name).resolve()
    if not path.is_relative_to(root):
        raise ValueError("浏览器资料路径无效")
    path.mkdir(parents=True, exist_ok=True)
    return path


def platform_for(channel: str) -> dict[str, Any]:
    if channel not in PLATFORMS:
        fail("该平台暂未提供 Playwright 适配器")
    return PLATFORMS[channel]


def _visible_profile(u: dict[str, Any], row: dict[str, Any]) -> bool:
    return u["role"] == "admin" or row["owner"] == u["id"]


def _profile(c, account: int, u: dict[str, Any]) -> dict[str, Any]:
    row = one(c, "SELECT p.*,a.channel,a.name account_name,a.remote_id FROM browser_publish_profiles p JOIN accounts a ON a.id=p.account WHERE p.account=?", account)
    if not row:
        fail("该账号尚未登记本机浏览器资料", 404)
    if not _visible_profile(u, row):
        fail("没有该账号的浏览器资料权限", 403)
    if not row["enabled"] or not get(c, "users", row["owner"])["active"]:
        fail("该浏览器资料或所属成员已停用", 409)
    platform_for(row["channel"])
    return row


def _job(c, job_id: int, u: dict[str, Any]) -> dict[str, Any]:
    row = one(c, "SELECT j.*,a.channel,a.name account_name,a.remote_id FROM jobs j JOIN accounts a ON a.id=j.account WHERE j.id=?", job_id)
    if not row:
        fail("渠道任务不存在", 404)
    if u["role"] != "admin" and row["creator"] != u["id"]:
        fail("没有该发布任务权限", 403)
    if row["kind"] != "publish" or not row["video_id"]:
        fail("浏览器发布需要已完成的发布任务和成片")
    if row["status"] not in ("pending", "manual") or row["tries"]:
        fail("仅未投递的待审批或待人工任务可使用浏览器计划", 409)
    return row


def make_actions(job: dict[str, Any], platform: dict[str, Any]) -> list[dict[str, Any]]:
    # This is the only context that an optional LLM planner may receive. It has
    # no cookie, storage path, browser profile, or credential.
    return [
        {"action": "navigate", "url": platform["compose"]},
        {"action": "upload_video", "video_id": int(job["video_id"])},
        {"action": "fill_title", "value": job["title"][:100]},
        {"action": "fill_body", "value": job["body"][:20000]},
        {"action": "inspect_challenge"},
        {"action": "submit", "requires_confirmation": True},
    ]


def model_plan(job: dict[str, Any], platform: dict[str, Any]) -> tuple[list[dict[str, Any]], str]:
    """Ask the configured text model for a plan without exposing browser data.

    The model receives platform, title, body, video availability and an allow
    list only. Its JSON is always validated by ``validate_plan``. Any provider
    failure or invalid output falls back to deterministic rules.
    """
    fallback = make_actions(job, platform)
    endpoint = os.getenv("AI_BASE_URL", "").strip().rstrip("/")
    model = os.getenv("AI_MODEL", "").strip()
    key = os.getenv("AI_API_KEY", "").strip()
    if not endpoint or not model:
        return fallback, "rules"
    if not endpoint.startswith("https://") and not endpoint.startswith("http://127.0.0.1") and not endpoint.startswith("http://localhost"):
        return fallback, "rules"
    allowed = ["navigate", "upload_video", "fill_title", "fill_body", "inspect_challenge", "submit"]
    context = {
        "platform": job["channel"],
        "title": job["title"][:100],
        "body": job["body"][:20000],
        "has_video": bool(job.get("video_id")),
        "allowed_actions": allowed,
        "compose_url": platform["compose"],
    }
    system = (
        "你是内容发布计划器，只能输出 JSON 数组。你不能访问浏览器、Cookie、账号令牌、"
        "本机路径或文件。只能使用 allowed_actions，必须保留 inspect_challenge 和 submit。"
        "navigate 的 URL 必须等于 compose_url，upload_video 的 video_id 必须是给定值。"
    )
    payload = {"model": model, "messages": [{"role": "system", "content": system},
            {"role": "user", "content": json.dumps({**context, "video_id": int(job["video_id"])}, ensure_ascii=False)}],
               "temperature": 0, "max_tokens": 700, "stream": False}
    try:
        headers = {"Authorization": "Bearer " + key} if key else {}
        with httpx.Client(timeout=httpx.Timeout(30, connect=8), trust_env=False, follow_redirects=False) as client:
            response = client.post(endpoint + "/chat/completions", json=payload, headers=headers)
            response.raise_for_status()
            text = response.json()["choices"][0]["message"]["content"]
        if not isinstance(text, str) or len(text) > 8000 or (key and len(key) >= 8 and key in text):
            raise ValueError
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.I)
        proposed = json.loads(text)
        return _checked_actions(proposed, job, platform), "model"
    except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError, json.JSONDecodeError):
        return fallback, "rules"


def validate_plan(plan: Any, platform: dict[str, Any], video_id: int) -> list[dict[str, Any]]:
    if not isinstance(plan, list) or not 1 <= len(plan) <= 12:
        raise ValueError("发布计划步骤数量无效")
    allowed = {"navigate", "upload_video", "fill_title", "fill_body", "inspect_challenge", "submit"}
    out: list[dict[str, Any]] = []
    for item in plan:
        if not isinstance(item, dict) or item.get("action") not in allowed:
            raise ValueError("发布计划包含不允许的动作")
        action = item["action"]
        if action == "navigate":
            url = item.get("url")
            if url != platform["compose"]:
                raise ValueError("发布计划只能访问已登记的平台发布页")
        if action == "upload_video" and number(item.get("video_id")) != video_id:
            raise ValueError("发布计划的成片与任务不一致")
        if action in ("fill_title", "fill_body"):
            item = {**item, "value": clean(item.get("value"), 100 if action == "fill_title" else 20000)}
        out.append({k: v for k, v in item.items() if k in ("action", "url", "video_id", "value", "requires_confirmation")})
    if not any(x["action"] == "inspect_challenge" for x in out):
        raise ValueError("发布计划必须包含风控检查")
    if not any(x["action"] == "submit" for x in out):
        raise ValueError("发布计划缺少提交步骤")
    return out


def _checked_actions(plan, job, platform):
    """A planner can reorder the two form fields, never change the approved copy."""
    actions = validate_plan(plan, platform, job["video_id"])
    expected = make_actions(job, platform)
    swapped = [*expected[:2], expected[3], expected[2], *expected[4:]]
    if actions != expected and actions != swapped:
        raise ValueError("发布计划步骤或内容与审核任务不符")
    return actions


def _live_enabled():
    return os.getenv("FLOW_PREVIEW") != "1" and os.getenv("BROWSER_PUBLISH_LIVE") == "1"


@router.get("")
def overview(u=Depends(current)):
    with db() as c:
        rows = allrows(c, """SELECT p.id,p.account,p.owner,p.profile_name,p.enabled,p.created,p.updated,
            a.channel,a.name account_name,a.remote_id FROM browser_publish_profiles p
            JOIN accounts a ON a.id=p.account WHERE p.owner=? OR ? ORDER BY p.id DESC""", u["id"], u["role"] == "admin")
        runs = allrows(c, """SELECT r.id,r.job,r.profile,r.state,r.detail,r.screenshot,r.confirmed,r.created,r.updated,
            j.title,j.status,j.due,j.tries,r.planner,a.channel,a.name account_name,
            (p.enabled AND p.account=j.account AND j.due<=? AND j.status='manual' AND j.tries=0
             AND r.state='planned' AND r.confirmed=0) AS ready FROM browser_publish_runs r
            JOIN jobs j ON j.id=r.job JOIN browser_publish_profiles p ON p.id=r.profile
            JOIN accounts a ON a.id=j.account WHERE r.creator=? OR ? ORDER BY r.updated DESC LIMIT 100""", now(), u["id"], u["role"] == "admin")
        for row in rows:
            row["platform"] = platform_for(row["channel"])
            row["has_browser_profile"] = profile_dir(row).exists()
            row.pop("profile_name", None)
        accounts = []
        if u["role"] == "admin":
            # Browser registration supports four platforms. Direct token
            # bindings in /publishing are intentionally Douyin-only.
            slots = ",".join("?" for _ in PLATFORMS)
            accounts = allrows(c, f"""SELECT a.id,a.name,a.channel FROM accounts a
                WHERE a.channel IN ({slots}) AND NOT EXISTS
                (SELECT 1 FROM browser_publish_profiles p WHERE p.account=a.id)
                ORDER BY a.id""", *PLATFORMS)
        return {"platforms": PLATFORMS, "profiles": rows, "runs": runs, "accounts": accounts,
                "live": _live_enabled()}


@router.post("/profiles")
def register_profile(b: dict, u=Depends(current)):
    admin(u)
    account = number(b.get("account"))
    name = clean(b.get("profile_name"), 64, True)
    if not PROFILE_NAME.fullmatch(name):
        fail("浏览器资料名称只能包含字母、数字、点、下划线和短横线")
    with db(True) as c:
        a = get(c, "accounts", account)
        platform_for(a["channel"])
        existing = one(c, "SELECT * FROM browser_publish_profiles WHERE account=?", account)
        if existing:
            fail("该账号已有浏览器资料，请先停用或更换", 409)
        if one(c, "SELECT 1 FROM browser_publish_profiles WHERE profile_name=?", name):
            fail("该浏览器资料名称已被占用，请换一个名称", 409)
        i = c.execute("INSERT INTO browser_publish_profiles(account,owner,profile_name,created,updated) VALUES(?,?,?,?,?)", (account, u["id"], name, now(), now())).lastrowid
        log(c, u, "登记本机浏览器发布资料", i)
    profile_dir({"profile_name": name})
    return {"id": i, "profile_name": name, "message": "请用本机登录助手完成平台登录，Cookie 只保存在该浏览器资料目录"}


@router.post("/plans")
def create_plan(b: dict, u=Depends(current)):
    job_id = number(b.get("job"))
    with db() as c:
        job = _job(c, job_id, u)
        profile = _profile(c, job["account"], u)
        platform = platform_for(job["channel"])
        planner = clean(b.get("planner") or "rules", 12).lower()
        if planner not in ("rules", "model"):
            fail("计划方式只能是 rules 或 model")
    if planner == "model":
        plan, planner = model_plan(job, platform)
    else:
        plan = b.get("plan", make_actions(job, platform))
    with db(True) as c:
        # Re-read the account and job before insertion in case an admin changed
        # the route while a remote model was planning.
        job = _job(c, job_id, u)
        profile = _profile(c, job["account"], u)
        platform = platform_for(job["channel"])
        try:
            plan = _checked_actions(plan, job, platform)
        except (TypeError, ValueError):
            fail("计划必须使用审核任务中的成片、标题和正文，且只能提交一次")
        existing = one(c, "SELECT * FROM browser_publish_runs WHERE job=? AND profile=?", job_id, profile["id"])
        if existing and (existing["state"] != "cancelled" or existing["confirmed"]):
            fail("该任务已有计划或执行记录，请先核实状态", 409)
        if existing:
            c.execute("DELETE FROM browser_publish_runs WHERE id=?", (existing["id"],))
        run = c.execute("""INSERT INTO browser_publish_runs(job,profile,creator,plan,state,planner,created,updated)
            VALUES(?,?,?,?,?,?,?,?)""", (job_id, profile["id"], u["id"], json.dumps(plan, ensure_ascii=False), "planned", planner, now(), now())).lastrowid
        log(c, u, "创建浏览器发布计划", run)
    return {"id": run, "state": "planned", "planner": planner, "platform": platform, "actions": plan,
            "llm_context": {"platform": job["channel"], "title": job["title"], "body": job["body"], "has_video": True,
                            "warning": "不要读取、请求或输出浏览器 Cookie。发布前必须人工确认。"}}


def _verify_delivery(c, run, job, u):
    import delivery
    if not _live_enabled():
        fail("当前仅预览，不能执行发布", 409)
    if job["kind"] != "publish" or not job["video_id"] or job["due"] > now():
        fail("发布任务未到期或成片无效", 409)
    profile = _profile(c, job["account"], u)
    if profile["id"] != run["profile"] or profile["profile_name"] != run["profile_name"]:
        fail("发布账号或浏览器资料已变化，请重新核对", 409)
    if get(c, "videos", job["video_id"])["status"] != "done":
        fail("发布成片未就绪", 409)
    if not get(c, "users", u["id"])["active"]:
        fail("执行成员已停用", 409)
    delivery.verify_job(c, job)
    try:
        return _checked_actions(json.loads(run["plan"]), job, platform_for(profile["channel"]))
    except (TypeError, ValueError):
        fail("当前计划与审核任务不匹配，请重新核对", 409)


def _check_before_submit(run, u):
    # Preparing the page can take minutes. Recheck rights at the final
    # boundary without holding a database write lock over external I/O.
    with db() as c:
        job = get(c, "jobs", run["job"])
        current_run = get(c, "browser_publish_runs", run["id"])
        if (job["status"] != "sending" or job["tries"] != 1 or
                current_run["state"] != "running" or not current_run["confirmed"]):
            fail("执行状态已变化，停止提交", 409)
        _verify_delivery(c, run, job, u)


@router.post("/runs/{run_id}/execute")
def execute(run_id: int, b: dict, u=Depends(current)):
    admin(u)
    if b.get("confirmed") is not True:
        fail("真正执行浏览器发布前需要明确确认", 409)
    if not _live_enabled():
        fail("浏览器发布处于预览模式，不能执行", 503)
    with db(True) as c:
        run_id = number(run_id)
        run = one(c, """SELECT r.*,p.profile_name,j.video_id,a.channel FROM browser_publish_runs r
                  JOIN browser_publish_profiles p ON p.id=r.profile JOIN jobs j ON j.id=r.job
                  JOIN accounts a ON a.id=j.account WHERE r.id=?""", run_id)
        if not run:
            fail("浏览器发布任务不存在", 404)
        if run["state"] != "planned" or run["confirmed"]:
            fail("当前计划已失效或已执行，不能重复提交", 409)
        job = _job(c, run["job"], u)
        if job["status"] != "manual":
            fail("请先在矩阵发布中审核并转人工处理。直连和网关排期不能同时执行浏览器发布", 409)
        plan = _verify_delivery(c, run, job, u)
        # Claim the SAME durable job used by delivery.tick. The write
        # transaction serializes cancellation, approval and competing requests.
        if not c.execute("""UPDATE jobs SET status='sending',tries=tries+1,result='浏览器执行中'
                            WHERE id=? AND status='manual' AND due<=? AND tries=0""",
                         (job["id"], now())).rowcount:
            fail("发布状态已变化，停止提交", 409)
        c.execute("UPDATE browser_publish_runs SET state='running',confirmed=1,detail='',updated=? WHERE id=?", (now(), run_id))
        start_id = c.execute("INSERT INTO browser_publish_steps(run,step,state,created) VALUES(?,?,?,?)",
                             (run_id, "start", "running", now())).lastrowid
        log(c, u, "确认浏览器执行", run_id)
    try:
        result = asyncio.run(_run_browser(run, plan, u))
        state = result["state"]
        if state not in ("posted", "needs_manual", "failed", "uncertain"):
            raise ValueError("unknown browser result")
        detail = clean(result.get("detail"), 500)
        screenshot = clean(result.get("screenshot"), 300)
    except Exception as exc:
        state, detail, screenshot = "uncertain", "浏览器执行中断，结果未知。", ""
        # Exception details can contain platform data or paths. Keep them out
        # of the user-facing database and logs.
        _record_step(run_id, "execute", "failed", type(exc).__name__)
    # Even a successful click is not a platform receipt. Require explicit
    # reconciliation through the existing complete/archive workflow.
    note = "浏览器发布待核实，请先查平台，勿重复提交。" + detail
    with db(True) as c:
        if not c.execute("""UPDATE browser_publish_runs SET state=?,detail=?,screenshot=?,updated=?
                            WHERE id=? AND state='running'""", (state, detail, screenshot, now(), run_id)).rowcount:
            fail("浏览器状态已由其他操作更新，请核实平台结果", 409)
        c.execute("UPDATE browser_publish_steps SET state=?,detail=? WHERE id=?", (state, detail, start_id))
        c.execute("""UPDATE browser_publish_steps SET state=?,detail=?
                     WHERE run=? AND state='running'""", (state, detail, run_id))
        c.execute("UPDATE jobs SET status='uncertain',result=? WHERE id=? AND status='sending'", (note, run["job"]))
        log(c, u, "执行浏览器发布", run_id)
    return {"id": run_id, "state": state, "detail": note}


@router.post("/runs/{run_id}/cancel")
def cancel(run_id: int, u=Depends(current)):
    admin(u)
    with db(True) as c:
        row = one(c, "SELECT * FROM browser_publish_runs WHERE id=?", number(run_id))
        if not row:
            fail("浏览器发布任务不存在", 404)
        if row["state"] != "planned" or row["confirmed"]:
            fail("只能取消尚未执行的计划，已执行任务请核实平台结果", 409)
        c.execute("UPDATE browser_publish_runs SET state='cancelled',updated=? WHERE id=?", (now(), run_id))
        log(c, u, "取消浏览器发布计划", run_id)
    return {"ok": True}


def _record_step(run_id: int, step: str, state: str, detail: str = ""):
    try:
        with db(True) as c:
            if state == "done" and c.execute("""UPDATE browser_publish_steps SET state='done'
                    WHERE run=? AND step=? AND state='running'""", (run_id, step)).rowcount:
                return
            c.execute("INSERT INTO browser_publish_steps(run,step,state,detail,created) VALUES(?,?,?,?,?)", (run_id, step, state, clean(detail, 500), now()))
    except Exception:
        pass


async def _run_browser(run: dict[str, Any], plan: list[dict[str, Any]], u: dict[str, Any]) -> dict[str, Any]:
    """Run only approved actions in a local persistent context.

    The Playwright package is optional. If it is absent, the plan is preserved
    and the user receives an actionable setup message. A challenge, login wall,
    or selector mismatch always returns needs_manual and never tries to bypass it.
    """
    try:
        from playwright.async_api import async_playwright, TimeoutError as PlaywrightTimeoutError
    except ImportError:
        return {"state": "needs_manual", "detail": "未安装 Playwright。请安装并运行登录助手后再执行。"}
    from studio import video_path
    platform = platform_for(run["channel"])
    pdir = profile_dir(run)
    screenshot = ""
    async with async_playwright() as p:
        context = await p.chromium.launch_persistent_context(str(pdir), headless=True)
        try:
            page = await context.new_page()
            for item in plan:
                action = item["action"]
                _record_step(run["id"], action, "running")
                if action == "navigate":
                    await page.goto(platform["compose"], wait_until="domcontentloaded", timeout=45000)
                elif action == "inspect_challenge":
                    body = (await page.locator("body").inner_text())[:12000]
                    if any(x in body for x in ("验证码", "滑块", "安全验证", "登录过期", "扫码登录", "请先登录", "未登录", "登录")):
                        screenshot = str(pdir / f"challenge-{run['id']}.png")
                        await page.screenshot(path=screenshot, full_page=False)
                        return {"state": "needs_manual", "detail": "平台要求人工验证，请先核实本次提交状态。", "screenshot": screenshot}
                elif action == "upload_video":
                    await page.locator("input[type=file]").first.set_input_files(str(video_path(run["video_id"])))
                elif action == "fill_title":
                    locator = page.locator("input[placeholder*='标题'], textarea[placeholder*='标题'], input[aria-label*='标题']").first
                    await locator.fill(item.get("value", ""))
                elif action == "fill_body":
                    locator = page.locator("textarea").first
                    await locator.fill(item.get("value", ""))
                elif action == "submit":
                    # The final click is intentionally disabled unless the
                    # feature flag and explicit API confirmation are present.
                    candidates = page.get_by_role("button", name=re.compile("发布|发表|提交"))
                    if await candidates.count() == 0:
                        return {"state": "needs_manual", "detail": "已完成页面准备，但没有找到稳定的发布按钮，请人工检查。", "screenshot": screenshot}
                    _check_before_submit(run, u)
                    await candidates.first.click()
                _record_step(run["id"], action, "done")
            return {"state": "posted", "detail": "已执行发布按钮，请到平台核对公开状态。", "screenshot": screenshot}
        except PlaywrightTimeoutError:
            screenshot = str(pdir / f"selector-{run['id']}.png")
            try:
                await page.screenshot(path=screenshot, full_page=False)
            except Exception:
                screenshot = ""
            return {"state": "uncertain", "detail": "平台操作超时，请核实作品状态。", "screenshot": screenshot}
        finally:
            await context.close()

