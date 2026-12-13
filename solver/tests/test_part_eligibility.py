import json
import unittest

from api.schedule import handler
from solver.app_server import AppHandler
from solver.tests.http_fixtures import request


class PartEligibilityTests(unittest.TestCase):
    def test_full_time_p_is_reported_and_does_not_cover_any_checkpoint(self):
        for times in ({}, dict(startTime='06:00', endTime='19:00'),
                      dict(startTime=123, endTime='bad')):
            full = dict(id='f', type='full', monthlyDaysOff=9, nightShiftType='all', **times)
            part = dict(id='p', type='part', monthlyDaysOff=9, startTime='10:00', endTime='17:45')
            raw = dict(year=2026, month=2, staff=[full, part], requiredStaff=[0, 0, 0],
                       dailyRequiredStaff={'1': [2, 2, 2]}, maxReducedSundays=0)
            rows = {sid: {str(d): 'part' if d == 1 else 'off' for d in range(1, 29)}
                    for sid in ('f', 'p')}
            rows['f']['28'] = 'part'
            body = json.dumps(dict(action='validate', input=raw, assignments=rows))
            for endpoint in (handler, AppHandler):
                with self.subTest(endpoint=endpoint, times=times):
                    status, data = request(endpoint, '/api/schedule', body, {'Content-Type': 'application/json'})
                    self.assertEqual(status, 200)
                    result = json.loads(data)
                    self.assertEqual(result['status'], 'INVALID')
                    errors = result['validationErrors']
                    self.assertEqual([(e['staff'], e['day'], e['actual']) for e in errors
                                      if e['code'] == 'eligibility'], [('f', 1, 'part'), ('f', 28, 'part')])
                    self.assertEqual([(e['time'], e['actual']) for e in errors
                                      if e['code'] == 'coverage'], [(420, 0), (600, 1), (1065, 0)])
                    self.assertTrue(any(e['code'] == 'night_coverage' and e['day'] == 28 for e in errors))
