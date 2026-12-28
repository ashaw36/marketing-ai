import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

import browser_publish
import delivery
import publishing
import store


class BrowserPublishTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(store, 'ROOT', self.tmp / 'data'))
        self.enterContext(patch.dict(os.environ, {'BROWSER_PROFILE_ROOT': str(self.tmp / 'profiles'), 'BROWSER_PUBLISH_LIVE': '0'}, clear=False))
        store.initialize()
        with store.db(True) as c:
            c.execute("INSERT INTO users(name,password,role) VALUES('主管','','admin')")
            self.user = store.get(c, 'users', 1)
            c.execute("INSERT INTO accounts(channel,name,remote_id) VALUES('抖音','账号','remote')")
            c.execute("INSERT INTO videos(title,script,status,author,created) VALUES('标题','正文','done',1,1)")
            browser_publish.migrate(c)
            c.execute("INSERT INTO browser_publish_profiles(account,owner,profile_name,created,updated) VALUES(1,1,'douyin-main',1,1)")
            c.execute("INSERT INTO jobs(key,kind,account,title,body,video_id,status,creator,due,created) VALUES('key','publish',1,'标题','正文',1,'pending',1,?,1)", (store.now()+3600,))

    def test_plan_has_no_cookie_or_profile(self):
        job = {'video_id': 1, 'title': '标题', 'body': '正文', 'channel': '抖音'}
        plan = browser_publish.make_actions(job, browser_publish.PLATFORMS['抖音'])
        self.assertTrue(any(x['action'] == 'inspect_challenge' for x in plan))
        self.assertNotIn('cookie', json_keys(plan))
        self.assertNotIn('profile_name', json_keys(plan))

    def test_validate_rejects_foreign_url_and_video(self):
        platform = browser_publish.PLATFORMS['抖音']
        with self.assertRaises(ValueError):
            browser_publish.validate_plan([{'action': 'navigate', 'url': 'https://example.com'}, {'action': 'inspect_challenge'}, {'action': 'submit'}], platform, 1)
        with self.assertRaises(ValueError):
            browser_publish.validate_plan([{'action': 'upload_video', 'video_id': 2}, {'action': 'inspect_challenge'}, {'action': 'submit'}], platform, 1)

    def test_profile_path_is_confined(self):
        with self.assertRaises(ValueError):
            browser_publish.profile_dir({'profile_name': '../outside'})
        path = browser_publish.profile_dir({'profile_name': 'douyin-main'})
        self.assertTrue(path.is_relative_to(self.tmp / 'profiles'))

    def test_live_flag_is_off_by_default(self):
        self.assertFalse(os.getenv('BROWSER_PUBLISH_LIVE') == '1')

    def test_model_planner_falls_back_to_rules_without_provider(self):
        job = {'video_id': 1, 'title': '标题', 'body': '正文', 'channel': '抖音'}
        with patch.dict(os.environ, {'AI_BASE_URL': '', 'AI_MODEL': '', 'AI_API_KEY': ''}, clear=False):
            plan, planner = browser_publish.model_plan(job, browser_publish.PLATFORMS['抖音'])
        self.assertEqual(planner, 'rules')
        self.assertEqual(plan[0]['action'], 'navigate')

    def test_model_planner_invalid_output_falls_back(self):
        job = {'video_id': 1, 'title': '标题', 'body': '正文', 'channel': '抖音'}
        response = type('Response', (), {'raise_for_status': lambda self: None,
            'json': lambda self: {'choices': [{'message': {'content': '[{"action":"navigate","url":"https://evil.example"}]'}}]}})()
        class FakeClient:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def post(self, *args, **kwargs): return response
        with patch.dict(os.environ, {'AI_BASE_URL': 'https://model.example', 'AI_MODEL': 'test', 'AI_API_KEY': 'x'}, clear=False), patch.object(browser_publish.httpx, 'Client', return_value=FakeClient()):
            plan, planner = browser_publish.model_plan(job, browser_publish.PLATFORMS['抖音'])
        self.assertEqual(planner, 'rules')
        self.assertTrue(any(x['action'] == 'inspect_challenge' for x in plan))

    def test_create_plan_persists_planner_without_cookie(self):
        result = browser_publish.create_plan({'job': 1, 'planner': 'rules'}, self.user)
        self.assertEqual(result['planner'], 'rules')
        self.assertNotIn('douyin-main', str(result).lower())
        self.assertNotIn('token', str(result).lower())
        with store.db() as c:
            saved = store.one(c, 'SELECT planner,state,plan FROM browser_publish_runs WHERE id=?', result['id'])
        self.assertEqual(saved['planner'], 'rules')
        self.assertEqual(saved['state'], 'planned')

    def _mock_execution(self):
        # Never open a browser or connect to a real account.
        self.enterContext(patch.dict(os.environ, BROWSER_PUBLISH_LIVE='1', FLOW_PREVIEW='0'))
        return self.enterContext(patch.object(browser_publish, '_run_browser', new_callable=AsyncMock))

    def _plan(self, due=True):
        if due:
            with store.db(True) as c:
                c.execute("UPDATE jobs SET due=1 WHERE id=1")
        return browser_publish.create_plan({'job':1}, self.user)['id']

    def _review(self, action):
        delivery.review({'action':action, 'ids':[1], 'result':'已人工核实'}, self.user)

    def _execute(self, run):
        return browser_publish.execute(run, {'confirmed':True}, self.user)

    def test_cancelled_main_job_retires_stale_plan(self):
        runner = self._mock_execution()
        run = self._plan(due=False)
        self._review('cancel')
        with self.assertRaises(HTTPException):
            self._execute(run)
        runner.assert_not_called()
        self.assertEqual(browser_publish.overview(self.user)['runs'][0]['state'], 'cancelled')
        self.assertEqual(delivery.jobs(self.user)[0]['status'], 'cancelled')

    def test_manual_approval_time_and_live_controls(self):
        runner = self._mock_execution()
        run = self._plan(due=False)
        with self.assertRaises(HTTPException):
            self._execute(run)
        self._review('manual')
        with self.assertRaises(HTTPException):
            self._execute(run)
        with store.db(True) as c:
            c.execute('UPDATE jobs SET due=1')
        with patch.dict(os.environ, FLOW_PREVIEW='1'), self.assertRaises(HTTPException):
            self._execute(run)
        with self.assertRaises(HTTPException):
            browser_publish.execute(run, {'confirmed':False}, self.user)
        with store.db(True) as c:
            c.execute("UPDATE browser_publish_profiles SET enabled=0")
        with self.assertRaises(HTTPException):
            self._execute(run)
        runner.assert_not_called()

    def test_queued_route_is_exclusive_and_unknown_receipts_cannot_replan(self):
        runner = self._mock_execution()
        run = self._plan()
        with patch.object(delivery, 'route', return_value='网关'):
            self._review('approve')
            with self.assertRaises(HTTPException):
                self._execute(run)
            with patch.object(delivery, 'gateway', return_value=('uncertain','待核实')) as gateway:
                delivery.tick()
                delivery.tick()
                gateway.assert_called_once()
        with self.assertRaises(HTTPException):
            self._plan()
        with self.assertRaises(HTTPException):
            self._execute(run)
        runner.assert_not_called()

    def _approved_avatar(self):
        with store.db(True) as c:
            c.execute("INSERT INTO avatar_profiles VALUES(1,'甲','f','v','f1','v1',?,1,1,0)", (store.now()+3600,))
            c.execute("""INSERT INTO avatar_runs(client_id,profile,author,title,script,state,source,
                       budget,provider,video,created,updated) VALUES('a',1,1,'甲','文','approved','local',0,'local',1,1,1)""")

    def test_recheck_avatar_authorization_before_dispatch(self):
        runner = self._mock_execution()
        self._approved_avatar()
        run = self._plan()
        self._review('manual')
        with store.db(True) as c:
            c.execute('UPDATE avatar_profiles SET revoked=1')
        with self.assertRaises(HTTPException):
            self._execute(run)
        runner.assert_not_called()
        self.assertEqual(delivery.jobs(self.user)[0]['tries'], 0)

    def test_pre_submit_recheck_during_preparation(self):
        runner = self._mock_execution()
        self._approved_avatar()
        run = self._plan()
        self._review('manual')
        checked = []
        async def prepare(record, plan, user):
            browser_publish._check_before_submit(record, user)
            checked.append('prepared')
            with store.db(True) as c:
                c.execute('UPDATE avatar_profiles SET revoked=1')
            browser_publish._check_before_submit(record, user)
            checked.append('submitted')
        runner.side_effect = prepare
        self.assertEqual(self._execute(run)['state'], 'uncertain')
        self.assertEqual(checked, ['prepared'])

    def _result_case(self, expected, review):
        runner = self._mock_execution()
        run = self._plan()
        self._review('manual')
        observations = []
        async def execute_once(record, plan, user):
            observations.append(delivery.jobs(user)[0]['status'])
            delivery.tick()
            try:
                self._execute(run)
            except HTTPException:
                observations.append('blocked')
            if expected=='uncertain':
                raise TimeoutError('private diagnostic')
            return {'state':expected, 'detail':'模拟结果'}
        runner.side_effect = execute_once
        result = self._execute(run)
        self.assertEqual(observations, ['sending','blocked'])
        self.assertEqual(result['state'], expected)
        self.assertNotIn('private diagnostic', str(result))
        with store.db() as c:
            self.assertEqual(store.get(c,'browser_publish_runs',run)['state'], expected)
            start = store.one(c,"SELECT state FROM browser_publish_steps WHERE run=? AND step='start'",run)
            self.assertEqual(start['state'], expected)
            job = store.get(c,'jobs',1)
            self.assertEqual((job['status'],job['tries']),('uncertain',1))
        for attempt in [lambda:self._execute(run), self._plan, lambda:browser_publish.cancel(run,self.user)]:
            with self.assertRaises(HTTPException):
                attempt()
        runner.assert_awaited_once()
        self._review(review)
        self.assertEqual(delivery.jobs(self.user)[0]['status'], 'completed' if review=='complete' else 'cancelled')

    def test_posted_requires_explicit_verification(self):
        self._result_case('posted','complete')

    def test_needs_manual_persists_without_blind_retry(self):
        self._result_case('needs_manual','archive')

    def test_timeout_persists_without_blind_retry(self):
        self._result_case('uncertain','archive')

    def test_restart_quarantines_legacy_running_attempt(self):
        run = self._plan()
        with store.db(True) as c:
            c.execute("UPDATE jobs SET status='queued'")
            c.execute("UPDATE browser_publish_runs SET state='running',confirmed=1")
            c.execute("INSERT INTO browser_publish_steps(run,step,state,created) VALUES(?,'start','running',1)", (run,))
        store.initialize()
        store.initialize()
        with store.db() as c:
            for table in ('browser_publish_runs','browser_publish_steps'):
                self.assertEqual(store.get(c, table, 1)['state'], 'uncertain')
            self.assertEqual(store.get(c,'jobs',1)['status'], 'uncertain')
        self._review('archive')
        store.initialize()
        self.assertEqual(delivery.jobs(self.user)[0]['status'], 'cancelled')

    def test_profile_options_are_independent_of_direct_bindings(self):
        with store.db(True) as c:
            c.execute("DELETE FROM browser_publish_profiles")
        for ch in ('小红书','视频号','快手','短信'):
            delivery.new_account(dict(channel=ch,name='演示',remote_id='test'),self.user)
        options = browser_publish.overview(self.user)['accounts']
        self.assertEqual([a['channel'] for a in options], ['抖音','小红书','视频号','快手'])
        self.assertEqual([a['id'] for a in publishing.overview(self.user)['accounts']], [1])
        self.assertEqual(browser_publish.overview({'id':2,'role':'sales'})['accounts'], [])
        browser_publish.register_profile({'account':2,'profile_name':'demo'}, self.user)
        self.assertNotIn(2,[a['id'] for a in browser_publish.overview(self.user)['accounts']])

    def test_only_approved_content_and_one_submission_allowed(self):
        with store.db() as c:
            job = store.get(c,'jobs',1)
        original = browser_publish.make_actions(job, browser_publish.PLATFORMS['抖音'])
        for plan in [original+original[-1:], original[:-2]+original[-2:][::-1],
                     original[:3]+[{'action':'fill_body','value':'已改写'}]+original[4:]]:
            with self.assertRaises(HTTPException):
                browser_publish.create_plan({'job':1,'plan':plan},self.user)


def json_keys(value):
    if isinstance(value, dict):
        return set(value) | set().union(*(json_keys(v) for v in value.values()))
    if isinstance(value, list):
        return set().union(*(json_keys(v) for v in value)) if value else set()
    return set()


if __name__ == '__main__':
    unittest.main()
