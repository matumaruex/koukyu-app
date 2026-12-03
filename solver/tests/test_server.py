"""画面からの入力が不正な場合にも表を返さないことを確認する。"""
import json
import unittest
from solver.server import Handler
from solver.tests.http_fixtures import request


class ServerTests(unittest.TestCase):
    def request(self, path='/', body=None, headers=None):
        return request(Handler, path, body, headers)

    def test_screen_and_cases(self):
        code, body = self.request()
        self.assertEqual(code, 200)
        self.assertIn('公休表 検証室', body.decode())
        code, body = self.request('/cases')
        self.assertEqual(code, 200)
        self.assertEqual(len(json.loads(body)), 12)

    def test_other_origin_rejected(self):
        code, _ = self.request('/solve', '{}', {'Content-Type': 'application/json', 'Origin': 'https://example.com'})
        self.assertEqual(code, 403)

    def test_invalid_json_rejected(self):
        code, _ = self.request('/solve', '{', {'Content-Type': 'application/json'})
        self.assertEqual(code, 400)

    def test_invalid_conditions_never_return_table(self):
        code, body = self.request('/solve', json.dumps({'input': {'staff': []}}), {'Content-Type': 'application/json'})
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)['status'], 'INVALID_INPUT')
        self.assertNotIn('assignments', json.loads(body))

    def test_external_host_rejected(self):
        code, _ = self.request(headers={'Host': 'example.com'})
        self.assertEqual(code, 403)

    def test_non_json_rejected(self):
        code, _ = self.request('/solve', 'data=test', {'Content-Type': 'application/x-www-form-urlencoded'})
        self.assertEqual(code, 415)
