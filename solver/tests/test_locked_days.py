import json
import unittest
from copy import deepcopy

from api.schedule import handler
from solver.app_server import AppHandler
from solver.input_data import normalize
from solver.service import dispatch
from solver.tests.http_fixtures import request
from solver.tests.test_night_fairness import six_staff


class LockedDayTests(unittest.TestCase):
    def test_duplicate_days_are_rejected_before_any_calculation(self):
        for row in ({'04': 'late', '4': 'early'}, {'4': 'early', '04': 'late'},
                    {'04': 'early', '004': 'early'}):
            raw = dict(six_staff(), locked={'s0': row})
            before = deepcopy(raw)
            for action in ('validate', 'adjust', 'solve'):
                payload = dict(input=raw, action=action)
                for endpoint in (handler, AppHandler):
                    status, body = request(endpoint, '/api/schedule', json.dumps(payload),
                                           {'Content-Type': 'application/json'})
                    self.assertEqual(status, 200)
                    result = json.loads(body)
                    self.assertEqual(result['status'], 'INVALID_INPUT')
                    self.assertIn('4日目の固定勤務が重複', result['errors'][0])
            self.assertEqual(raw, before)

    def test_single_legacy_days_and_separate_staff(self):
        raw = dict(six_staff(), locked={'s0': {'04': 'early'}, 's1': {4: 'late'}})
        self.assertEqual(normalize(raw)['locked'], {'s0': {4: 'early'}, 's1': {4: 'late'}})
        self.assertEqual(raw['locked']['s0'], {'04': 'early'})
        for row in ({4: 'early', '4': 'late'}, {'0': 'off'}, {'31': 'off'},
                    {'4.0': 'early'}, {'4': []}, {True: 'late'}):
            self.assertEqual(dispatch(dict(input=dict(raw, locked={'s0': row})))['status'], 'INVALID_INPUT')
