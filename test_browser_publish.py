import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import browser_publish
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


def json_keys(value):
    if isinstance(value, dict):
        return set(value) | set().union(*(json_keys(v) for v in value.values()))
    if isinstance(value, list):
        return set().union(*(json_keys(v) for v in value)) if value else set()
    return set()


if __name__ == '__main__':
    unittest.main()
