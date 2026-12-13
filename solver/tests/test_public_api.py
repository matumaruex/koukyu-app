"""公開する窓口が不正入力や未検査の表を通さないことを確認する。"""
import json
import unittest
from api.schedule import handler
from solver.app_server import AppHandler
from solver.benchmark import cases
from solver.service import dispatch
from solver.tests.http_fixtures import request


class PublicApiTests(unittest.TestCase):
    def request(self, path, body=None, headers=None):
        return request(AppHandler, path, body, headers)

    def test_health_and_no_private_data(self):
        status, body = self.request('/api/schedule')
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)['ready'])
        self.assertEqual(self.request('/user_data.json')[0], 404)
        self.assertEqual(self.request('/roster-storage.js?v=32')[0], 200)
        self.assertEqual(self.request('/creation-workflow.js?v=34')[0], 200)
        for script in ('consecutive-rest.js', 'overtime-cycles.js', 'auto-holiday-policy.js', 'auto-creation-workflow.js', 'auto-roster-ui.js'):
            self.assertEqual(self.request('/' + script + '?v=41')[0], 200)

    def test_app_version_matches_footer_and_legacy_api_version_is_preserved(self):
        html = self.request('/')[1].decode('utf-8')
        for endpoint in (handler, AppHandler):
            status, body = request(endpoint, '/api/schedule')
            self.assertEqual(status, 200)
            health = json.loads(body)
            self.assertEqual(health['version'], '3.103')
            self.assertEqual(health['apiVersion'], health['version'])
            self.assertIn(f"<footer>公休表 {health['appVersion']}</footer>", html)

    def test_cross_origin_and_invalid_json(self):
        self.assertEqual(self.request('/api/schedule', '{}', {'Origin': 'https://example.com', 'Content-Type': 'application/json'})[0], 403)
        self.assertEqual(self.request('/api/schedule', '{', {'Content-Type': 'application/json'})[0], 400)

    def test_time_limit_cannot_be_removed(self):
        raw = next(cases())[1]
        for seconds in (0, 61, True, '60'):
            self.assertEqual(dispatch({'input': raw, 'seconds': seconds})['status'], 'INVALID_INPUT')

    def test_empty_table_cannot_pass_validation(self):
        result = dispatch({'action': 'validate', 'input': next(cases())[1], 'assignments': {}})
        self.assertEqual(result['status'], 'INVALID')
        self.assertTrue(result['validationErrors'])

