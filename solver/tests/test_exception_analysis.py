"""例外の調査は仮の入力で行い、表・希望・通常作成の判定に書き戻さない。"""
from copy import deepcopy
import unittest
from unittest.mock import patch

from solver.service import dispatch
from solver.tests.test_monthly_allocation import exchange_fixture
from solver.validator import validate


def example():
    raw, rows = exchange_fixture()
    raw.update(requiredStaff=[1, 0, 1], dailyRequiredStaff={'4': [3, 2, 2], '8': [3, 2, 2]},
               overtimeGapTiers=True, partWeeklyLimit=False)
    for st in raw['staff']:
        st['fixedDaysOff'] = True
    return raw, rows


class InspectionTests(unittest.TestCase):
    def test_surplus_not_a_violation(self):
        raw, rows = example()
        payload = dict(action='inspect', input=raw, assignments=rows, issue=dict(code='surplus', day=8, time=600))
        saved = deepcopy(payload)
        self.assertEqual(validate(raw, rows), [])
        with patch('solver.engine.solve', side_effect=AssertionError):
            result = dispatch(payload)
        self.assertIn('少なくとも1人分', ''.join(result['notes']))
        self.assertEqual(payload, saved)
        self.assertEqual(dispatch(dict(payload, issue=dict(code='surplus', day=4, time=600)))['status'], 'INVALID_INPUT')
        self.assertEqual(dispatch(dict(payload, action='validate'))['status'], 'VALID')

    def test_two_cells_and_independent_check(self):
        raw, rows = example()
        rows['s0']['8'] = 'late'
        rows['s1']['8'] = 'off'
        raw['staff'][1]['monthlyDaysOff'] += 1
        rows['pt'] = dict.fromkeys(rows['s0'], 'off')
        rows['pt']['8'] = 'part'
        raw['staff'].append(dict(id='pt', type='part', monthlyDaysOff=27, fixedDaysOff=True,
                                 startTime='07:00', endTime='14:00', nightShiftType='none'))
        payload = dict(action='inspect', input=raw, assignments=rows, issue=dict(code='surplus', day=8, time=600))
        result = dispatch(payload)
        option = result['options'][0]
        self.assertIn('27日以上', option['label'])
        self.assertIn('残業合計 1→2', option['effects'])
        self.assertEqual(len(option['changes']), 2)
        self.assertEqual(rows['pt']['8'], 'part')
        raw['staff'][-1]['fixedDaysOff'] = False
        for cell in option['changes']:
            rows[cell['staff']][str(cell['day'])] = cell['after']
        self.assertFalse(validate(raw, rows))

    def test_isolation_and_whole_roster(self):
        raw, rows = example()
        raw['staff'].append(dict(id='p', type='part', monthlyDaysOff=10, fixedDaysOff=True,
                                 startTime='12:00', endTime='16:00', nightShiftType='none',
                                 noConsecutiveRest=True, avoidIsolatedWork=True, maxConsecutive=3))
        raw['requests'] = {'p': [7, 9]}
        rows['p'] = {str(i): 'off' if i in (1,4,7,9,12,15,18,21,24,28) else 'part' for i in range(1,29)}
        issue = dict(code='isolated_work', day=8, staff='p')
        payload = dict(action='inspect', input=raw, assignments=rows, issue=issue)
        self.assertIn('3日ごと', ''.join(dispatch(payload)['notes']))
        result = dispatch(dict(payload, stage='search'))
        self.assertEqual(result['trials'][0]['outcome'], 'INFEASIBLE')
        self.assertTrue(any('2月24日' in opt['label'] for opt in result['options']), result)
        self.assertEqual(raw['requests']['p'], [7, 9])

    def test_incomplete_and_timeout(self):
        raw, rows = example()
        payload = dict(action='inspect', input=raw, assignments=rows, issue=dict(code='surplus', day=8, time=600))
        self.assertEqual(dispatch(dict(payload, assignments={}))['status'], 'INVALID_INPUT')
        self.assertEqual(dispatch(dict(payload, stage='other'))['status'], 'INVALID_INPUT')
        with patch('solver.exception_analysis.candidate', return_value={'status': 'UNKNOWN'}):
            result = dispatch(dict(payload, stage='pairs'))
        self.assertTrue(result['trials'])
        self.assertTrue(all(t['outcome'] == 'UNKNOWN' for t in result['trials']))
        self.assertFalse(result['options'])

    def test_shortage_and_quality_are_checked_against_rows(self):
        raw, rows = example()
        raw['dailyRequiredStaff']['8'] = [4, 3, 2]
        body = dict(action='inspect', input=raw, assignments=rows)
        issue = dict(code='coverage', day=8, time=420)
        result = dispatch(dict(body, issue=issue))
        self.assertEqual(result['status'], 'INSPECTED')
        self.assertTrue(result['more'])
        self.assertIn('勤務者', result['notes'][0])
        self.assertEqual(dispatch(dict(body, issue=dict(issue, day=4)))['status'], 'INVALID_INPUT')
        self.assertEqual(dispatch(dict(body, issue=dict(code='gap', staff='s0', day=8)))['status'], 'INVALID_INPUT')
        self.assertTrue(dispatch(dict(body, issue=dict(code='overtimeBalance')))['done'])

    def test_search_retains_current_input_and_limits_each_request(self):
        raw, rows = example()
        body = dict(action='inspect', input=raw, assignments=rows, stage='search',
                    issue=dict(code='surplus', day=8, time=600))
        saved = deepcopy(body)
        expired = dispatch(body, _deadline=1)
        self.assertEqual(expired['next'], 0)
        self.assertFalse(expired['options'])
        with patch('solver.exception_analysis.candidate', return_value=dict(status='FOUND', rows=rows)):
            result = dispatch(body)
        self.assertFalse(result['options'])
        self.assertEqual(body, saved)
